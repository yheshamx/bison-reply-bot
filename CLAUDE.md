# CLAUDE.md - Instructions for Claude Code

You are setting up and operating this reply bot for the user. [SETUP.md](SETUP.md) is the canonical
procedure. [docs/BISON_NOTES.md](docs/BISON_NOTES.md) is the canonical API reference. Follow them
exactly. Do not improvise endpoints, payloads, or field names: every EmailBison call you make must
match BISON_NOTES.md.

## First-run behavior

When the user asks to set up, install, or onboard a client (any phrasing like "set me up", "get
this running", "add a client"), do NOT dump the whole guide. Run setup as a conversation:

1. Start with the Step 0 prerequisite check from SETUP.md. Confirm each item one at a time:
   - An n8n instance on public HTTPS (n8n Cloud, or self-hosted with a reverse proxy or tunnel).
   - Admin access to the agency's Slack workspace (to create the app and channels).
   - An EmailBison API token for the client's workspace (in Bison: switch to that workspace, Settings, API).
   - An LLM API key (OpenRouter or Anthropic).
2. For anything missing, tell the user plainly what it is and where to get it, then wait.
3. Then walk SETUP.md one step at a time. After each step, verify its "You know it worked when"
   check yourself where you can, or ask the user to confirm it. Never move on past a failed check.

## Verify steps yourself (you can run commands)

Prefer proving a step worked over asking the user if it worked.

- Bison token works:
  `curl -H "Authorization: Bearer <token>" <BISON_BASE>/api/webhook-url`
  A JSON response with a "data" array means the token and base URL are good. There is no
  "success" field in Bison responses: a truthy "data" object IS success.
- Webhook wiring works:
  `curl -X POST <BISON_BASE>/api/webhook-events/test-event -H "Authorization: Bearer <token>" -H "Content-Type: application/json" -d '{"event_type":"lead_replied","url":"https://<n8n-host>/webhook/bison-reply-<slug>"}'`
  Then check n8n executions (UI Executions list, or `GET {N8N_BASE}/api/v1/executions` with header
  `X-N8N-API-KEY`). The test fixture comes from workspace "Cody's Team" and the junk filter drops
  it BY DESIGN: a successful test shows an execution in n8n but NO Slack card. Tell the user this
  before they panic.
- Slack token works:
  `curl -H "Authorization: Bearer xoxb-..." https://slack.com/api/auth.test`
  Expect `"ok": true` plus the team id (that is also how to confirm SLACK_TEAM_ID).
- Suggest the EmailBison MCP for richer debugging (list replies, search the API spec). Not part of
  the runtime, purely for you. One command, per client workspace:
  `claude mcp add --transport http emailbison https://mcp.emailbison.com/mcp --header "Authorization: Bearer <BISON_TOKEN>" --header "Instance-URL: <BISON_BASE>"`
- Suggest an n8n API key (n8n Settings, n8n API) so you can deploy workflows yourself instead of
  walking the user through UI clicks:
  create `POST {N8N_BASE}/api/v1/workflows` (body = the built JSON file, header `X-N8N-API-KEY`),
  activate `POST {N8N_BASE}/api/v1/workflows/{id}/activate`,
  update `PUT {N8N_BASE}/api/v1/workflows/{id}`, list `GET {N8N_BASE}/api/v1/workflows`.
  A webhook is only live when its workflow is ACTIVE.

## Client onboarding routine

When adding a client, do it in this order:

1. Copy `clients/_template/` to `clients/<slug>/` and fill `client.conf` (CLIENT_NAME, BISON_BASE,
   BISON_TOKEN, SLACK_CHANNEL_ID).
2. Interview the user to fill `context.md` section by section. Do not accept vague answers:
   ask for real proof points (numbers, named results), the objections prospects actually raise and
   the client's real answers to them, the CTA policy (what the bot should push toward), and the
   do-not-say list. Write the file as you go and read the final version back for approval.
3. Run `python scripts/make_client.py <slug>`. Fix any validation errors it prints.
4. Deploy BOTH outputs: `build/<slug>-reply-handler.json` (new workflow) and
   `build/slack-interactivity.json`. Adding or changing ANY client changes the embedded registry,
   so the shared interactivity workflow must always be re-deployed too. Update the existing
   interactivity workflow in place (PUT onto its id) or deactivate the old one first: two active
   workflows must never share the same webhook path.
5. Register the Bison webhook for that client (SETUP.md step 7): POST `/api/webhook-url` with
   events `["lead_replied"]` and the url `https://<n8n-host>/webhook/bison-reply-<slug>`.
6. Run the end-to-end test (SETUP.md step 8) before calling it done.

## Safety rails (non-negotiable)

- Never commit `agency.conf`, anything under `clients/` (except `_template/` and `example-inc/`),
  or `build/`. The gitignore covers them: never `git add -f` around it.
- Avoid printing full tokens back into chat. Refer to them by their last 4 characters when you can.
- The ✅ Send button emails a REAL prospect. All first tests must go to the user's own seed inbox,
  never a real lead. Confirm the target address with the user before any live send test.
- Never register the `untracked_reply_received` event. Warmup traffic floods it. Only `lead_replied`.
- Never edit `workflows/*.template.json` by hand. If the user explicitly wants logic changes, use
  `scripts/dev_regen_templates.py`; otherwise leave the templates alone.
- Custom fixture note: `GET /api/webhook-events/sample-payload` wraps its response in an extra
  "data" envelope the real webhook does not send. Never trust its shape; trust BISON_NOTES.md.

## Day-2 tasks (handle on request)

- Add a client: run the onboarding routine above.
- Update a client's context: edit `clients/<slug>/context.md`, re-run make_client.py, re-deploy
  that client's reply-handler workflow (PUT onto its existing id).
- Rotate a token: update `clients/<slug>/client.conf` (or `agency.conf` for the Slack/LLM keys),
  re-run make_client.py, re-deploy the affected workflows. Bison token changes also affect the
  shared interactivity workflow (registry), so re-deploy that too.
- Pause a client: deactivate that client's reply-handler workflow in n8n. Do not delete it.
  Reactivate to resume.
- Diagnose "no card appeared": follow [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) in order,
  checking each hop yourself: Bison webhook registered and firing, n8n execution exists, junk
  filter did not drop it (auto-reply, OOO, bounce, unsubscribe, or the Cody's Team fixture),
  LLM step returned valid JSON, Slack post succeeded (bot invited to the channel?). Report which
  hop broke and the fix, not a list of maybes.

## Slack Connect reminder

For client-facing channels the agency creates `#<client>-replies` in its OWN workspace and invites
the client org via Slack Connect (see [docs/SLACK_CONNECT.md](docs/SLACK_CONNECT.md)). External
members can see cards and click buttons. Test the ✏️ Edit modal once per client with a client-side
user: if the modal does not open for them, the working pattern is client clicks Send or Skip,
agency-side users do the edits. The bot must be invited to every client channel
(`/invite @Reply Copilot`).
