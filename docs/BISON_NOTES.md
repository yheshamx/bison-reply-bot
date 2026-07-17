# EmailBison API notes

This is the authoritative EmailBison API reference for this repo. Everything the two workflows ([reply-handler](../workflows/reply-handler.template.json) and [slack-interactivity](../workflows/slack-interactivity.template.json)) do against EmailBison is documented here, with the exact requests and payloads. If a Bison call misbehaves, check this file first, then [TROUBLESHOOTING.md](TROUBLESHOOTING.md).

Conventions used below:

- `BISON_BASE` is the client's EmailBison instance origin, for example `https://app.youragency.com`. It comes from `clients/<slug>/client.conf`. There is no shared central API host: every request goes to the client's own instance.
- `BISON_TOKEN` is that client's API token (see next section).
- Example IDs (`48213`, `512`) are placeholders. Substitute real ones.

## Authentication and workspace-scoped tokens

Every request carries a bearer token:

```
Authorization: Bearer <BISON_TOKEN>
```

Tokens are **workspace-scoped**. Each client workspace in Bison has its own token, and a token only sees that one workspace's campaigns, replies, leads, and webhooks. To get a client's token: in Bison, switch into the client's workspace, then go to Settings > API.

Practical consequences:

- One token per client. Put it in that client's `clients/<slug>/client.conf` as `BISON_TOKEN`.
- If a request returns data for the wrong client, you are holding the wrong workspace's token. There is no cross-workspace access to debug around; swap the token.

Quick token sanity check (any authenticated GET works, webhook list is a convenient one):

```bash
curl "https://app.youragency.com/api/webhook-url" \
  -H "Authorization: Bearer $BISON_TOKEN"
```

A `200` with a JSON body means the token is valid for that instance. A `401` means the token is wrong, revoked, or from a different instance.

## Webhooks: register, list, update, delete

The bot subscribes to exactly one event per client: `lead_replied`, pointed at that client's n8n webhook path.

Register:

```bash
curl -X POST "https://app.youragency.com/api/webhook-url" \
  -H "Authorization: Bearer $BISON_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "Reply bot (acme)",
    "url": "https://YOUR-N8N-HOST/webhook/bison-reply-acme",
    "events": ["lead_replied"]
  }'
```

List (to find an existing webhook's `id`):

```bash
curl "https://app.youragency.com/api/webhook-url" \
  -H "Authorization: Bearer $BISON_TOKEN"
```

Update (same body shape as register):

```bash
curl -X PUT "https://app.youragency.com/api/webhook-url/123" \
  -H "Authorization: Bearer $BISON_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "Reply bot (acme)",
    "url": "https://YOUR-N8N-HOST/webhook/bison-reply-acme",
    "events": ["lead_replied"]
  }'
```

Delete:

```bash
curl -X DELETE "https://app.youragency.com/api/webhook-url/123" \
  -H "Authorization: Bearer $BISON_TOKEN"
```

Because tokens are workspace-scoped, this webhook only fires for replies inside that client's workspace. Register one webhook per client, each pointing at that client's own `bison-reply-<slug>` path.

## Test event (and why it never becomes a Slack card)

Bison can push a sample event to any URL:

```bash
curl -X POST "https://app.youragency.com/api/webhook-events/test-event" \
  -H "Authorization: Bearer $BISON_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "event_type": "lead_replied",
    "url": "https://YOUR-N8N-HOST/webhook/bison-reply-acme"
  }'
```

The test fixture Bison sends comes from a workspace named **"Cody's Team"**. The reply handler's junk filter drops that fixture **by design**, the same way it drops auto-replies and bounces, so test data never reaches a real client channel.

So a successful test looks like this:

- In n8n: a new entry appears in the workflow's Executions list. That is the pass signal.
- In Slack: nothing. No card. This is correct behavior, not a bug.

If you need to see a real card end to end, send an actual reply to a campaign email (SETUP step 8 in [SETUP.md](../SETUP.md) walks through this). If the test event produces no n8n execution at all, the webhook URL is wrong or the workflow is not active; see [TROUBLESHOOTING.md](TROUBLESHOOTING.md).

## The real webhook body (flat), and the sample-payload trap

The real `lead_replied` webhook body is **flat**: a top-level `event` object and a top-level `data` object. Here is an example trimmed to the fields the bot actually reads:

```json
{
  "event": {
    "type": "lead_replied",
    "workspace_name": "Acme Inc"
  },
  "data": {
    "reply": {
      "id": 48213,
      "text_body": "Thanks for reaching out. What does onboarding look like?",
      "email_subject": "Re: quick question",
      "from_email_address": "jane@prospect.com",
      "from_name": "Jane Doe",
      "automated_reply": false
    },
    "lead": {
      "email": "jane@prospect.com",
      "first_name": "Jane",
      "last_name": "Doe"
    },
    "campaign": {
      "name": "Acme Outbound Q3"
    },
    "sender_email": {
      "id": 512,
      "email": "alex@try-acme.com",
      "name": "Alex Smith"
    }
  }
}
```

What each field is used for:

| Field | Used for |
|---|---|
| `event.type` | Which event fired. The workflow only handles `lead_replied`. |
| `event.workspace_name` | Junk filter: `"Cody's Team"` marks Bison's test fixture and is dropped. |
| `data.reply.id` | The reply ID. Used in the conversation-thread GET and as `{replyId}` in the send-reply POST. |
| `data.reply.text_body` | The prospect's reply text. This is what the LLM classifies and drafts against. |
| `data.reply.email_subject` | Shown on the Slack card. |
| `data.reply.from_email_address` | Who actually wrote the reply. Can differ from the lead (an assistant, a colleague). |
| `data.reply.from_name` | Display name of the actual sender. Shown on the card. |
| `data.reply.automated_reply` | `true` means Bison flagged it as an auto-reply. The junk filter drops these. |
| `data.lead.email` | The campaign lead's address. Used to build `to_emails` on send. |
| `data.lead.first_name`, `data.lead.last_name` | Lead name for the card; only the first name is reused as `to_emails[].name` on send-back. |
| `data.reply.primary_to_email_address` | The inbox the prospect wrote to; used as the card's "our sending inbox" line (falls back to `data.sender_email.email`). |
| `data.campaign.name` | Shown on the card so the rep knows which campaign the reply belongs to. |
| `data.sender_email.id` | The mailbox the original email went out from. Passed as `sender_email_id` on send, so the reply is threaded from the right inbox with **no extra lookup**. |
| `data.sender_email.email`, `data.sender_email.name` | Shown on the card for context. |

**The sample-payload trap.** Bison also has an endpoint that returns an example payload:

```bash
curl "https://app.youragency.com/api/webhook-events/sample-payload" \
  -H "Authorization: Bearer $BISON_TOKEN"
```

Its **response** wraps everything in an extra `"data"` envelope that the real webhook does **not** send. If you build or debug field paths against the sample-payload response, everything will be one level too deep and every extraction will come back empty. Never trust its shape. Trust the flat body above, or capture a real delivery in n8n (open an execution and inspect the webhook node's output).

## lead_replied vs untracked_reply_received

- `lead_replied` fires **only** for replies to campaign-scheduled emails. This is the event the bot subscribes to.
- `untracked_reply_received` fires for everything else that lands in a connected mailbox, including one-off mail and warmup traffic. **Do not subscribe to it.** Warmup alone will flood the workflow with junk executions.

If you see events arriving that are not campaign replies, list the webhooks (GET `/api/webhook-url`) and check the `events` array. It should contain `lead_replied` and nothing else.

## Conversation thread

Before drafting, the reply handler tries to pull the full thread for context:

```bash
curl "https://app.youragency.com/api/replies/48213/conversation-thread" \
  -H "Authorization: Bearer $BISON_TOKEN"
```

Two things to know:

- **The shape varies.** Do not assume a fixed structure for the messages inside. The workflow parses it defensively and treats whatever it can extract as best-effort context.
- **The original sequence email may be absent** from the thread. The LLM prompt accounts for this; do not "fix" a missing first message, it is a known property of the endpoint.

If this call fails, the workflow continues without thread context rather than dying. A reply card with a thin summary is better than no card.

## Send a reply

This is what fires when someone clicks Send (or submits an Edit) on the Slack card. The reply goes out threaded, from the original sending mailbox:

```bash
curl -X POST "https://app.youragency.com/api/replies/48213/reply" \
  -H "Authorization: Bearer $BISON_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "message": "<p>Happy to walk you through it. Does Thursday afternoon work?</p>",
    "content_type": "html",
    "sender_email_id": 512,
    "to_emails": [
      { "name": "Jane Doe", "email_address": "jane@prospect.com" }
    ],
    "reply_all": false,
    "inject_previous_email_body": true
  }'
```

Field notes:

- `message`: HTML body of the reply.
- `content_type`: `"html"`.
- `sender_email_id`: `data.sender_email.id` from the webhook payload. This makes the reply leave from the same mailbox that sent the campaign email.
- `to_emails`: **must be an array of objects**, each with `name` and `email_address`. Passing plain strings (`"to_emails": ["jane@prospect.com"]`) returns a **422**. This is the single most common send failure.
- `reply_all`: `false`. The bot replies to the lead only.
- `inject_previous_email_body`: `true` quotes the prior thread under the reply, the way a normal mail client does. Without it the reply arrives context-free.

If Bison rejects the send (422 or any error), the Slack card is updated to say the reply was NOT sent. Nothing retries silently.

## The "no success field" convention

Raw Bison API responses have **no** `success` boolean. The convention across endpoints: a truthy top-level `data` object in the response body **is** the success signal. When checking whether a call worked, test for `data`, plus the HTTP status. Do not write checks against `response.success`; the field does not exist and the check will always fail.

## Pagination

List endpoints elsewhere in the API paginate with query parameters:

```
GET /api/<resource>?per_page=100&page=2
```

None of the runtime calls in this bot paginate (webhook payloads arrive pushed, and the thread and send endpoints are single-resource). You will only need this when exploring the API, for example listing replies or leads while debugging.

## Extending the bot: finding more endpoints

Two places to look when you need an endpoint this file does not cover:

1. **The instance's own API docs.** Check whether your instance exposes interactive API documentation (ask your EmailBison contact, or look for an API docs link in the app). If it does, that is the complete endpoint list for your exact version.

2. **The EmailBison MCP** (for Claude during setup and ops, not part of the runtime). It gives Claude tools to list campaigns, replies, and leads, run test operations, and, most usefully here, a `search_api_spec` tool that searches the full API specification by keyword. Add it per client workspace:

```bash
claude mcp add --transport http emailbison https://mcp.emailbison.com/mcp --header "Authorization: Bearer <BISON_TOKEN>" --header "Instance-URL: <BISON_BASE>"
```

Because the token is workspace-scoped, the MCP sees one client workspace at a time. It is handy for verifying a token works and for questions like "show me the latest replies" while debugging. The deployed workflows call the REST API directly and never need the MCP.
