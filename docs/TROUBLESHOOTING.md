# Troubleshooting

Every problem in this system lives somewhere along one pipeline:

```
Bison webhook -> n8n reply-handler workflow -> junk filter -> LLM draft -> Slack card
   -> button click -> shared interactivity workflow -> verification -> send via Bison
```

Work through the symptoms below in that order. Each section is: symptom, then the diagnosis chain (check things in order, stop at the first one that fails), then the fix.

## Symptom index

| Symptom | Section |
|---|---|
| n8n webhook returns 404 | [1](#1-n8n-webhook-returns-404) |
| Prospect replied but no Slack card | [2](#2-prospect-replied-but-no-slack-card) |
| Bison test-event worked but no card appeared | [3](#3-test-event-worked-but-no-card) |
| Two cards for the same reply | [4](#4-duplicate-cards) |
| Card appeared in the wrong channel | [5](#5-card-appeared-in-the-wrong-channel) |
| LLM output not JSON, or drafts are generic and weird | [6](#6-llm-output-not-json--weird-drafts) |
| Buttons do nothing | [7](#7-buttons-do-nothing) |
| "Slack verification failed" in executions | [8](#8-slack-verification-failed-error-in-executions) |
| Edit modal does not open | [9](#9-edit-modal-doesnt-open) |
| Send failed, card says "Reply NOT sent" | [10](#10-send-failed--card-says-reply-not-sent) |
| Workflow import created a second copy | [11](#11-workflow-import-created-a-second-copy) |

Before anything else, learn to read the execution logs. Almost every diagnosis below starts there.

## How to read n8n execution logs

1. In n8n, open **Executions** (left sidebar, or the Executions tab inside a workflow). You can filter by workflow and by status (success / error).
2. Click an execution. n8n shows the workflow canvas with the data that actually flowed through it on that run. Nodes that ran are marked; a failed node is marked red.
3. Click any node to inspect its **input** and **output** panels. This is the ground truth: you can see exactly what Bison sent, what the junk filter decided, what the LLM returned, and what Slack answered.
4. For a failed node, the error message is shown on the node itself. Read the whole message: provider errors (Slack, Bison, the LLM API) are passed through and usually name the exact cause, like `channel_not_found` or a 422 validation error.

Two workflows produce executions:

- **the per-client workflow**, named "Reply Bot" plus the client's name: everything from webhook receipt to the posted card.
- **the shared interactivity workflow**, named "Reply Bot" plus "Slack Interactivity (shared)": every button click and modal submit, for all clients.

## 1. n8n webhook returns 404

**Symptom:** Bison's webhook test fails, or `curl` to `https://<n8n-host>/webhook/...` returns 404.

**Diagnosis chain:**

1. Is the workflow **ACTIVE**? Open it in n8n and check the toggle at the top right. A webhook is only live when its workflow is active. This is the cause in most cases.
2. Are you using the **production** URL? The production URL is `https://<n8n-host>/webhook/<path>`. The Test URL (it contains `webhook-test`) only works while you have the editor open and are actively listening. Bison and Slack must always be given the production URL.
3. Self-hosted only: is `WEBHOOK_URL` set on the container? If not, n8n displays wrong webhook URLs in the editor and you may have copied a bad one. Set `WEBHOOK_URL=https://<host>/` and restart (see [../SETUP.md](../SETUP.md)).

**Fix:** activate the workflow, use the production URL, and on self-host make sure `WEBHOOK_URL` points at your public HTTPS origin.

## 2. Prospect replied but no Slack card

This is the big one. Walk the pipeline from the top and stop at the first broken link.

**Diagnosis chain:**

1. **Is the reply-handler workflow ACTIVE?** Open the client's "Reply Bot" workflow in n8n and check the toggle. If it is off, nothing downstream can happen. Turn it on and you are done.

2. **Did Bison fire the webhook?** Two checks:
   - Confirm the webhook is registered. With the client's token:
     ```
     curl -H "Authorization: Bearer <BISON_TOKEN>" <BISON_BASE>/api/webhook-url
     ```
     You should see an entry whose `url` is exactly `https://<n8n-host>/webhook/bison-reply-<slug>` with the `lead_replied` event. If it is missing, register it ([../SETUP.md](../SETUP.md) step 7).
   - Check n8n **Executions** for the client workflow around the time of the reply. Webhook registered but no execution: verify the URL matches character for character, the workflow is active, and your n8n host is reachable over public HTTPS.
   - Important: `lead_replied` fires **only** for replies to campaign-scheduled emails. If the prospect replied to a one-off email someone sent outside a campaign, Bison never fires this event at all, so there is no execution and no card. That is expected. (Do not subscribe to `untracked_reply_received` to catch these; warmup traffic floods it. See [BISON_NOTES.md](BISON_NOTES.md).)

3. **Did the junk filter drop it?** Open the execution and look at the junk-filter node's output. The filter silently drops:
   - auto-replies, out-of-office replies, bounces, and unsubscribe-type text
   - anything from Bison's "Cody's Team" test workspace (that is the test fixture, see [section 3](#3-test-event-worked-but-no-card))

   If the execution ends at the filter, the bot decided this reply does not deserve a card. Read the reply body in the node input to confirm the call was right. Also note: even past the filter, the LLM classifies each reply, and drafts classified as `out_of_office` or `unsubscribe` are dropped silently later in the flow, so a successful execution with no card can also mean the LLM tagged it as one of those.

4. **Did the LLM call fail?** Provider-level failures (bad or expired API key, out of credits, wrong model id, provider outage) fail red at the **Draft Reply (LLM)** node with the provider's HTTP error. A red **Parse AI Reply** node means the provider answered but the content was unusable (the node error includes what came back). Fix the key or model in `agency.conf` (or the client's `LLM_*` overrides), rebuild with `python scripts/make_client.py <slug>`, and redeploy. See [section 6](#6-llm-output-not-json--weird-drafts) for switching providers.

5. **Did the Slack post fail?** Slack's API returns HTTP 200 even on failure, so the **Post to Slack** node stays green: open that node in the execution and check its OUTPUT panel for `"ok": false` and an `error` field:
   - `channel_not_found` or `not_in_channel`: the bot is not a member of the channel, or the channel id is wrong. Fix: in the client's channel, type `/invite @Reply Copilot`. If the bot is already in the channel, check `SLACK_CHANNEL_ID` in `clients/<slug>/client.conf` ([section 5](#5-card-appeared-in-the-wrong-channel)).
   - `invalid_auth` or `token_revoked`: the bot token in `agency.conf` is wrong or was reinstalled. Copy the current "Bot User OAuth Token" from the Slack app's OAuth & Permissions page, rebuild, redeploy.

Tip: if you have the EmailBison MCP attached (see [BISON_NOTES.md](BISON_NOTES.md)), you can ask Claude to "show me the latest replies" to confirm Bison actually recorded the prospect's reply before you blame the webhook.

## 3. test-event worked but no card

**Symptom:** you sent `POST /api/webhook-events/test-event`, n8n shows an execution, but nothing appeared in Slack.

**This is correct behavior, by design.** Bison's test event sends a sample fixture from a workspace called "Cody's Team", and the junk filter drops that fixture on purpose so test noise never reaches a client channel. A successful test looks like this:

- an execution appears in the client workflow's Executions list (proves the webhook path, HTTPS, and workflow activation all work)
- the execution ends at the junk filter
- no Slack card

If you want to see a real card end to end, send yourself a campaign email from the client's Bison workspace and reply to it (the end-to-end test in [../SETUP.md](../SETUP.md) step 8).

## 4. Duplicate cards

**Symptom:** every reply produces two identical cards.

**Diagnosis chain:**

1. List the client workspace's webhooks:
   ```
   curl -H "Authorization: Bearer <BISON_TOKEN>" <BISON_BASE>/api/webhook-url
   ```
2. Look for two (or more) entries pointing at the same `bison-reply-<slug>` URL with the `lead_replied` event. This happens when the registration step was run twice.
3. Also check n8n: if two copies of the same client workflow are active on the same webhook path, you get the same effect ([section 11](#11-workflow-import-created-a-second-copy)).

**Fix:** delete the extra Bison webhook:
```
curl -X DELETE -H "Authorization: Bearer <BISON_TOKEN>" <BISON_BASE>/api/webhook-url/<id>
```
and/or deactivate the duplicate n8n workflow. One webhook registration, one active workflow per client.

## 5. Card appeared in the wrong channel

**Symptom:** Client A's replies show up in Client B's channel, or in some unrelated channel.

**Diagnosis:** `SLACK_CHANNEL_ID` is wrong in that client's `clients/<slug>/client.conf`. The channel id is baked into the built workflow at build time, so editing the conf file alone changes nothing.

**Fix:**

1. Get the correct channel id: right-click the channel in Slack, View channel details, About tab, Channel ID at the bottom.
2. Put it in `clients/<slug>/client.conf`.
3. Rebuild: `python scripts/make_client.py <slug>`.
4. Redeploy **both** built files: the client's reply-handler workflow and `build/slack-interactivity.json` (the channel id also lives in the shared workflow's client registry, where it is used to verify clicks). Use the API PUT flow so you update the existing workflows in place ([section 11](#11-workflow-import-created-a-second-copy)).

## 6. LLM output not JSON / weird drafts

**Symptom:** executions fail at Parse AI Reply with a JSON parse error, or the cards appear but the drafts are generic, off-topic, or ignore the client's business.

**Diagnosis chain:**

1. **Model too small.** Small or heavily quantized models often cannot hold the strict JSON output format (`intent`, `summary`, `suggested_reply`). Use the recommended models: `anthropic/claude-sonnet-5` on OpenRouter, or `claude-sonnet-5` direct on Anthropic. For higher draft quality use `anthropic/claude-opus-4.8`.
2. **Thin `context.md`.** The build script refuses to build if `clients/<slug>/context.md` is under 200 characters, but a file that barely clears that bar still produces generic drafts. The LLM only knows what that file tells it. Fill it in properly: what the client sells, who they sell to, how they handle common objections, tone. Then rebuild and redeploy.
3. **Provider outage.** Check the provider's status page. Provider errors fail the Draft Reply (LLM) node and its error message names the cause, so read the execution first.

**How to switch provider:** edit `agency.conf` (`LLM_PROVIDER`, `LLM_MODEL`, `LLM_KEY`), or set per-client `LLM_*` overrides in that client's `client.conf`. Then rebuild the affected clients (`python scripts/make_client.py --all` rebuilds everything) and redeploy the reply-handler workflows. The shared interactivity workflow does not call the LLM, so it does not need a redeploy for an LLM change.

## 7. Buttons do nothing

**Symptom:** clicking Send / Edit / Skip has no effect. Often Slack shows a small warning triangle next to the message after the click, which means Slack could not deliver the click to your URL.

**Diagnosis chain:**

1. **Is the Interactivity Request URL right?** In the Slack app settings, Interactivity & Shortcuts, the Request URL must be exactly `https://<n8n-host>/webhook/slack-actions`, over HTTPS. A typo here means no click ever reaches n8n.
2. **Is the shared workflow active?** Open the shared "Slack Interactivity" workflow in n8n and check the toggle. Inactive workflow = dead webhook = warning triangle.
3. **Check the shared workflow's executions.** If executions ARE appearing, Slack is reaching n8n and the problem is inside the workflow. Open the failed execution and read the error:
   - **"Unknown client slug"** means the client registry embedded in the shared workflow is stale: it does not know the client whose card was clicked. This happens when you added a client but only deployed their reply-handler, not the regenerated shared workflow. Fix: re-run `python scripts/make_client.py <slug>` (any build regenerates `build/slack-interactivity.json` with ALL clients) and redeploy the shared workflow.
   - A Bison error on the send step: see [section 10](#10-send-failed--card-says-reply-not-sent).
   - A verification error: see [section 8](#8-slack-verification-failed-error-in-executions).

Remember the standing rule: any time a client is added or a `client.conf` changes, the shared workflow must be rebuilt and redeployed too.

## 8. "Slack verification failed" error in executions

**Symptom:** the shared workflow shows executions that fail with a verification error when someone clicks a button.

**What verification does:** a click is accepted if it comes from your own Slack workspace (the team id matches `SLACK_TEAM_ID` in `agency.conf`), OR if it comes from a Slack Connect external member clicking inside that client's registered channel. This is intentional so client-side users can approve drafts. Anything else is rejected.

**Diagnosis chain:**

1. **Who clicked, and where?** Open the failed execution and inspect the webhook node's input: it contains the clicker's team and the channel.
2. **Legit client user rejected:** the channel they clicked in does not match the channel in the registry for that client. Usually the channel was recreated, or `SLACK_CHANNEL_ID` in `clients/<slug>/client.conf` is outdated. Fix: correct the channel id, re-run `python scripts/make_client.py <slug>`, redeploy the shared workflow.
3. **Unknown team, unknown channel:** that is forged or stray traffic hitting your public webhook URL. Rejecting it is the system working. No action needed.

For hardening options (Slack signing-secret verification on self-hosted n8n), see the advanced note in [SLACK_CONNECT.md](SLACK_CONNECT.md).

## 9. Edit modal doesn't open

**Symptom:** clicking ✏️ Edit does nothing, while ✅ Send and ⏭️ Skip work fine.

**Two separate causes. Check who is clicking first.**

**A. The clicker is an external (Slack Connect) member.** Slack's documentation does not guarantee that modals open for an external member's click in a shared channel. This is a Slack platform limitation, not a bug in the bot. Test it once per client: have a client-side user click Edit. If the modal does not open for them, use the working pattern: client-side users click ✅ Send or ⏭️ Skip, and agency-side users handle any edits. This caveat and the test are covered in [SLACK_CONNECT.md](SLACK_CONNECT.md).

**B. It fails for everyone, including agency members.** Slack's `trigger_id` (the token that authorizes opening a modal) expires **3 seconds** after the click. If n8n takes longer than that to respond, Slack refuses to open the modal.

- **n8n Cloud:** some plans and trials let an idle instance sleep, and the first request after a sleep easily blows the 3-second budget. Telltale sign: the first Edit click fails, a second click right after works. Consider a higher tier that keeps the instance warm, or self-host.
- **Self-hosted:** check server load (CPU, memory, disk swap on the VPS). A box that is under load answers slowly and misses the window.

Confirm the diagnosis in the shared workflow's executions: the click arrives, but the modal-open call is rejected by Slack because the trigger id expired.

## 10. Send failed / card says "Reply NOT sent"

**Symptom:** someone clicked ✅ Send (or submitted an edit) and the card updated to "Reply NOT sent". Nothing retries silently; the email did not go out.

**Diagnosis chain:** open the shared workflow's execution for that click and read the Bison send node's response.

1. **422 validation error mentioning `to_emails`.** Bison requires `to_emails` to be an array of **objects**: `[{"name": "...", "email_address": "..."}]`. Plain strings get a 422. The built workflow already sends the correct shape, so a 422 here almost always means someone hand-edited the node. Restore it by rebuilding and redeploying, and see [BISON_NOTES.md](BISON_NOTES.md) for the full request shape.
2. **Dead `sender_email_id`.** The reply is sent from the mailbox that sent the original campaign email; its id arrives in the webhook payload. If that mailbox has since been removed or disconnected in Bison, the send fails. Fix: reconnect or restore the mailbox in Bison, or handle that one reply manually in the Bison UI.
3. **Token is for the wrong workspace.** Bison tokens are workspace-scoped: each client workspace has its own. If `BISON_TOKEN` in the client's conf belongs to a different workspace, the reply id will not exist there and the call fails. Verify:
   ```
   curl -H "Authorization: Bearer <BISON_TOKEN>" <BISON_BASE>/api/webhook-url
   ```
   run from the token you think is the client's; you should see the client's own webhook. Or, with the EmailBison MCP attached, ask Claude to validate the workspace key. Fix: switch to the client's workspace in Bison, Settings, API, copy the right token, rebuild, redeploy both workflows.
4. **`BISON_BASE` wrong.** It must be the client's instance origin, like `https://app.youragency.com`, with no trailing path. A wrong base gives 404s or connection errors on every Bison call, not just sends.

When testing Bison calls by hand, note that raw API responses have no `success` field: a response with a truthy `data` object IS the success signal.

## 11. Workflow import created a second copy

**Symptom:** after re-importing an updated workflow, n8n now shows two workflows with the same name; behavior is flaky or duplicated.

**Why:** importing a workflow file in n8n always creates a **new** workflow. It never updates the existing one. If both copies end up active, two workflows share one webhook path, which n8n does not allow cleanly and which produces missed or duplicated events.

**Fix, pick one:**

- **UI route:** deactivate and delete the old copy first, then import the new file and activate it. Never leave two active workflows on the same webhook path.
- **API route (preferred, keeps the same workflow id):** update the existing workflow in place:
  ```
  PUT {N8N_BASE}/api/v1/workflows/{id}
  ```
  with header `X-N8N-API-KEY: <key>` and the built JSON file as the body. Find the id with `GET {N8N_BASE}/api/v1/workflows`. This is the recommended way to redeploy the shared interactivity workflow every time the client registry changes.

## Still stuck?

- Re-run the end-to-end test in [../SETUP.md](../SETUP.md) step 8 and note exactly which pipeline stage breaks.
- Check the Bison-side details in [BISON_NOTES.md](BISON_NOTES.md) (webhook payload shape, test fixture, send endpoint) and the Slack Connect specifics in [SLACK_CONNECT.md](SLACK_CONNECT.md).
- Open the repo in Claude Code: [../CLAUDE.md](../CLAUDE.md) gives Claude the context to debug this system with you, and the optional EmailBison MCP lets it inspect replies and validate tokens directly.
