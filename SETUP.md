# Setup Guide

This is the master setup document for the reply bot. Follow the steps in order. Each step ends with a check so you always know where you stand.

If you opened this repo in Claude Code, you can simply ask Claude to walk you through this file. Claude can run the build script, deploy to n8n, and register webhooks for you. Every step also works fully by hand.

What you are building: when a prospect replies to one of your EmailBison campaigns, an n8n workflow classifies the reply, drafts a response with an LLM grounded in that client's context file, and posts a card into that client's Slack channel with Send, Edit, and Skip buttons. Nothing is ever emailed without a human clicking Send.

**Step map**

| Step | What happens |
|---|---|
| 0 | Check you have everything you need |
| 1 | Get the repo, check Python |
| 2 | Get an n8n instance with a public HTTPS URL |
| 3 | Create the Slack app, fill `agency.conf` |
| 4 | Get an LLM key |
| 5 | Add your first client and build the workflows |
| 6 | Deploy the workflows to n8n |
| 7 | Register the EmailBison webhook |
| 8 | End-to-end test |
| 9 | Add the next client |
| 10 | Day-2 operations |

---

## Step 0 - What you need

Check every box before starting:

- [ ] **An EmailBison instance** (your agency's white-label URL, e.g. `https://app.youragency.com`) with at least one client workspace, and admin access to that workspace so you can create an API token.
- [ ] **A Slack workspace you administer** (you need permission to create and install a Slack app).
- [ ] **An n8n instance reachable over public HTTPS**, or the ability to create one (an n8n Cloud account, or any small VPS). Step 2 covers all paths.
- [ ] **An LLM API key**: OpenRouter or Anthropic. Step 4 covers this.
- [ ] **Python 3.8 or newer** on the machine where you will run the build script (your laptop is fine; the script only writes local files).
- [ ] **Git** (optional; you can also download the repo as a zip).

**You know it worked when** every box above is checked.

---

## Step 1 - Get the repo and check Python

Clone or download the repo, then open a terminal in the repo root (the folder containing this `SETUP.md`).

Check Python:

```powershell
# Windows PowerShell
python --version
# if that fails, try:
py --version
```

```bash
# macOS / Linux
python3 --version
```

You need 3.8 or newer. The build script uses only the standard library; there is nothing to `pip install`.

Then confirm the script runs:

```powershell
# Windows
python scripts/make_client.py --help
```

```bash
# macOS / Linux
python3 scripts/make_client.py --help
```

Note for the rest of this guide: commands say `python`; on macOS/Linux use `python3` if `python` is not found.

**You know it worked when** `python scripts/make_client.py --help` prints the usage text without errors.

---

## Step 2 - Your n8n instance

The bot runs as two workflows inside n8n. n8n must be reachable over **public HTTPS**, because EmailBison and Slack both need to POST webhooks to it. Pick ONE of the three paths below.

### Path A: you already run n8n

You are done if your instance has a public HTTPS URL (for example `https://n8n.youragency.com`). One check: if it is self-hosted, make sure the `WEBHOOK_URL` environment variable is set to that public HTTPS origin. If it is not, n8n will display wrong webhook URLs in the editor and the URLs you register later will not match reality.

### Path B: n8n Cloud (easiest)

1. Go to [n8n.io](https://n8n.io) and create an n8n Cloud account (it is a paid product; see their pricing page).
2. Pick a subdomain. Your instance URL will be `https://<subdomain>.app.n8n.cloud`.

That URL is already HTTPS and public. Nothing else to configure.

### Path C: self-host on a VPS (Docker)

Works on any small VPS (Ubuntu/Debian assumed below). You need a domain or subdomain you control, e.g. `n8n.youragency.com`.

**1. Run n8n in Docker:**

```bash
docker volume create n8n_data

docker run -d --name n8n --restart unless-stopped \
  -p 5678:5678 \
  -e N8N_HOST=n8n.youragency.com \
  -e WEBHOOK_URL=https://n8n.youragency.com/ \
  -v n8n_data:/home/node/.n8n \
  docker.n8n.io/n8nio/n8n
```

`WEBHOOK_URL` must be the public HTTPS origin. If you skip it, n8n shows wrong webhook URLs.

**2. Put HTTPS in front of it.** Choose ONE:

**Option C1: Caddy (simplest).** Point a DNS A record for `n8n.youragency.com` at the VPS, then:

```bash
sudo apt install -y debian-keyring debian-archive-keyring apt-transport-https curl
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | sudo tee /etc/apt/sources.list.d/caddy-stable.list
sudo apt update && sudo apt install -y caddy
```

(Those are Caddy's official install steps for Debian/Ubuntu; `caddy version` should print a version afterwards. Other distros: see the install page at caddyserver.com.)

Edit `/etc/caddy/Caddyfile` so it contains:

```
n8n.youragency.com {
	reverse_proxy localhost:5678
}
```

Then:

```bash
sudo systemctl reload caddy
```

Caddy fetches and renews the TLS certificate automatically.

**Option C2: Cloudflare Tunnel** (no open ports, domain must be on Cloudflare). Install `cloudflared` (see Cloudflare's install docs for your OS), then:

```bash
cloudflared tunnel login
cloudflared tunnel create n8n
cloudflared tunnel route dns n8n n8n.youragency.com
```

`tunnel create` prints the tunnel's UUID and writes a credentials file (`~/.cloudflared/<UUID>.json`). Create `/etc/cloudflared/config.yml` pointing at them:

```yaml
tunnel: <UUID>
credentials-file: /root/.cloudflared/<UUID>.json
ingress:
  - hostname: n8n.youragency.com
    service: http://localhost:5678
  - service: http_status:404
```

Then install and start it as a service so it survives reboots and logouts:

```bash
sudo cloudflared service install
sudo systemctl start cloudflared && sudo systemctl enable cloudflared
```

**3. First visit:** open `https://n8n.youragency.com`, create the owner account.

### End state for all paths

You have an n8n URL like `https://n8n.youragency.com` or `https://<subdomain>.app.n8n.cloud`. Everywhere this guide says `YOUR-N8N-HOST`, substitute that host.

**You know it worked when** `https://YOUR-N8N-HOST` opens the n8n editor in your browser over HTTPS (padlock, no certificate warning).

---

## Step 3 - Create the Slack app

One Slack app serves all your clients. You create it once, in YOUR agency workspace, from the manifest file in this repo.

1. Open [slack/app-manifest.json](slack/app-manifest.json) in an editor. Replace `YOUR-N8N-HOST` with your real n8n host from Step 2 (for example `n8n.youragency.com`). Copy the whole JSON.
2. Go to [https://api.slack.com/apps](https://api.slack.com/apps) and click **Create New App** -> **From a manifest**.
3. Pick your agency workspace, paste the JSON, click through, and **Create**.
4. On the app page, go to **Install App** (or **OAuth & Permissions**) and click **Install to Workspace**, then approve.
5. On **OAuth & Permissions**, copy the **Bot User OAuth Token**. It starts with `xoxb-`.
6. Find your Slack **team ID**: open Slack in a web browser. The URL looks like `https://app.slack.com/client/T0XXXXXXX/...`. The part starting with `T` is your team ID.
7. In the repo root, copy `agency.conf.example` to `agency.conf`:

```powershell
# Windows PowerShell
Copy-Item agency.conf.example agency.conf
```

```bash
# macOS / Linux
cp agency.conf.example agency.conf
```

8. Edit `agency.conf` and fill in `SLACK_BOT_TOKEN` (the `xoxb-` token) and `SLACK_TEAM_ID` (the `T...` id). Leave the LLM lines for Step 4.

`agency.conf` is gitignored because it holds secrets. Never commit it.

Notes:
- The manifest already contains the right bot scopes (`chat:write`, `channels:history`, `groups:history`) and points Interactivity at `https://YOUR-N8N-HOST/webhook/slack-actions`. That URL will go live in Step 6; Slack does not ping it when you save the manifest, so creating the app first is fine.
- The bot's display name is **Reply Copilot**. You will `/invite` it into each client channel in Step 5.

**You know it worked when** the app shows as installed in your workspace and `agency.conf` exists with a real `xoxb-` token and a real `T...` team ID.

---

## Step 4 - LLM key

The bot drafts replies with an LLM. You need one API key. Two supported providers:

**Option 1: OpenRouter** (one key, access to many models)
- Create a key at [https://openrouter.ai/keys](https://openrouter.ai/keys). It starts with `sk-or-`.
- In `agency.conf` set:

```
LLM_PROVIDER=openrouter
LLM_MODEL=anthropic/claude-sonnet-5
LLM_KEY=sk-or-...
```

- Higher quality option: `LLM_MODEL=anthropic/claude-opus-4.8`.

**Option 2: Anthropic direct**
- Create a key at [https://console.anthropic.com/](https://console.anthropic.com/). It starts with `sk-ant-`.
- In `agency.conf` set:

```
LLM_PROVIDER=anthropic
LLM_MODEL=claude-sonnet-5
LLM_KEY=sk-ant-...
```

For costs, check the provider's own pricing page. These are the agency-wide defaults; any client can override them later in its own `client.conf`.

**You know it worked when** all five values in `agency.conf` are filled in with real values (no `REPLACE-ME` or `REPLACEME` placeholders left; the build script refuses any value still containing `REPLACE`).

---

## Step 5 - Add your first client

Each client gets a folder under `clients/`, a Slack channel, and its own EmailBison workspace token. There is a filled fictional example in `clients/example-inc/` you can peek at any time.

### 5.1 Create the client folder

Pick a **slug**: lowercase letters, digits, and hyphens only, 2 to 30 characters (example: `acme`). It becomes part of a webhook URL, so keep it short and stable. Then copy the template:

```powershell
# Windows PowerShell
Copy-Item -Recurse clients/_template clients/acme
```

```bash
# macOS / Linux
cp -r clients/_template clients/acme
```

Real client folders are gitignored (they hold tokens and private context).

### 5.2 Get the client's EmailBison token

Tokens are **workspace-scoped**: each client workspace has its own.

1. Log in to your EmailBison instance.
2. Use the workspace switcher (top-left) to select **that client's workspace**. This matters; a token made in the wrong workspace sees the wrong campaigns.
3. Go to **Settings -> API** and create/copy the API token.

### 5.3 Create the Slack channel

1. In your agency workspace, create a channel for this client, e.g. `#acme-replies`.
2. Optional but recommended: share it with the client via **Slack Connect** so client-side people can see and approve drafts. Open the channel details -> invite -> invite via email / share channel, and invite the client org. Details and caveats: [docs/SLACK_CONNECT.md](docs/SLACK_CONNECT.md).
3. **Add the bot to the channel.** In the channel, type: `/invite @Reply Copilot`. Without this the card posts will fail.
4. Get the **channel ID**: right-click the channel name -> **View channel details** -> **About** tab -> the Channel ID is at the bottom (starts with `C`).

### 5.4 Fill in client.conf

Edit `clients/acme/client.conf`:

- `CLIENT_NAME` - display name, e.g. `Acme Inc`.
- `BISON_BASE` - your EmailBison instance origin only, e.g. `https://app.youragency.com`. No path, no trailing slash.
- `BISON_TOKEN` - the token from 5.2.
- `SLACK_CHANNEL_ID` - the `C...` id from 5.3.
- The optional `LLM_*` lines override the agency defaults for this client only; most people leave them commented out.

### 5.5 Fill in context.md THOROUGHLY

Edit `clients/acme/context.md`. **This file is where draft quality comes from.** The AI knows exactly what this file says about the client and nothing more. The prompt forbids inventing facts, so an empty section means the AI will say "let me get you that" instead of making something up. That is by design, but it also means a thin file produces thin drafts.

Fill every section with real, client-approved material:

- What the company sells and to whom.
- Proof points the AI may quote verbatim (only verified, sign-off-level claims).
- Every objection the client actually hears, answered the way their best rep answers it.
- Voice notes and sign-off rules.
- CTA policy, including the exact booking link if one should ever be sent.
- Things the AI must never say.

Shorter and concrete beats long and vague. The build script refuses files under 200 characters, but a good file is usually a page or two.

### 5.6 Build

Windows (PowerShell):

```powershell
python scripts/make_client.py acme
```

macOS/Linux:

```bash
python3 scripts/make_client.py acme
```

The script validates both config files (it fails with a specific message if something is missing or malformed) and writes two import-ready files:

- `build/acme-reply-handler.json` - the per-client workflow.
- `build/slack-interactivity.json` - the shared button-click workflow, containing a registry of ALL clients. It is regenerated on every build.

`build/` is gitignored: those files contain your real tokens.

**You know it worked when** the script prints `Built:` followed by both file paths and the webhook path `bison-reply-acme`.

---

## Step 6 - Deploy to n8n

You deploy two workflows: the client's reply handler and the shared interactivity workflow. Pick either path. (If Claude is driving, it should use Path 2, the API.)

### Path 1: UI import

For each of the two files in `build/`:

1. In n8n, create a new workflow (Workflows -> Add workflow).
2. Open the **...** menu (top-right of the canvas) -> **Import from File...** and pick the file. In some n8n versions this menu lives on the workflow list's three-dot menu instead.
3. Click **Save**.
4. **Activate** the workflow with the toggle at the top-right. A webhook is only live while its workflow is Active.

### Path 2: n8n API

First create an API key in n8n: **Settings -> n8n API** -> create key.

Create the workflows:

```bash
# macOS / Linux
curl -X POST "https://YOUR-N8N-HOST/api/v1/workflows" \
  -H "X-N8N-API-KEY: YOUR-N8N-API-KEY" \
  -H "Content-Type: application/json" \
  --data-binary @build/acme-reply-handler.json

curl -X POST "https://YOUR-N8N-HOST/api/v1/workflows" \
  -H "X-N8N-API-KEY: YOUR-N8N-API-KEY" \
  -H "Content-Type: application/json" \
  --data-binary @build/slack-interactivity.json
```

```powershell
# Windows PowerShell
Invoke-RestMethod -Method Post -Uri "https://YOUR-N8N-HOST/api/v1/workflows" `
  -Headers @{ "X-N8N-API-KEY" = "YOUR-N8N-API-KEY" } `
  -ContentType "application/json" -InFile "build\acme-reply-handler.json"

Invoke-RestMethod -Method Post -Uri "https://YOUR-N8N-HOST/api/v1/workflows" `
  -Headers @{ "X-N8N-API-KEY" = "YOUR-N8N-API-KEY" } `
  -ContentType "application/json" -InFile "build\slack-interactivity.json"
```

Each create call returns JSON containing an `"id"`. Note both ids, then **activate** both workflows:

```bash
# macOS / Linux
curl -X POST "https://YOUR-N8N-HOST/api/v1/workflows/WORKFLOW-ID/activate" \
  -H "X-N8N-API-KEY: YOUR-N8N-API-KEY"
```

```powershell
# Windows PowerShell
Invoke-RestMethod -Method Post -Uri "https://YOUR-N8N-HOST/api/v1/workflows/WORKFLOW-ID/activate" `
  -Headers @{ "X-N8N-API-KEY" = "YOUR-N8N-API-KEY" }
```

Useful extras: `GET /api/v1/workflows` lists workflows (to find ids); `PUT /api/v1/workflows/{id}` updates an existing one in place.

### Warning: duplicate webhook paths when re-deploying

Two ACTIVE workflows must never listen on the same webhook path. This bites when you re-deploy:

- The shared workflow always listens on `/webhook/slack-actions`. When you re-deploy `build/slack-interactivity.json`, either update the EXISTING workflow in place with the API (`PUT /api/v1/workflows/{id}`), or deactivate/delete the old copy BEFORE importing and activating the new one (a UI import always creates a new workflow; it never updates the existing one).
- Same rule for a client's reply handler (`/webhook/bison-reply-<slug>`): update in place, or remove the old copy first.

**You know it worked when** both workflows show as **Active** in n8n: one named after your client (it starts with "Reply Bot") and one named "Reply Bot" plus "Slack Interactivity (shared)".

---

## Step 7 - Register the EmailBison webhook

Tell EmailBison to POST every campaign reply for this client to the per-client n8n webhook. Use the SAME workspace token from Step 5.2, and your own values for the placeholders.

The per-client URL is: `https://YOUR-N8N-HOST/webhook/bison-reply-<slug>`

```bash
# macOS / Linux
curl -X POST "https://app.youragency.com/api/webhook-url" \
  -H "Authorization: Bearer YOUR-BISON-TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"name":"Reply bot (acme)","url":"https://YOUR-N8N-HOST/webhook/bison-reply-acme","events":["lead_replied"]}'
```

```powershell
# Windows PowerShell
$body = @{
  name   = "Reply bot (acme)"
  url    = "https://YOUR-N8N-HOST/webhook/bison-reply-acme"
  events = @("lead_replied")
} | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri "https://app.youragency.com/api/webhook-url" `
  -Headers @{ Authorization = "Bearer YOUR-BISON-TOKEN" } `
  -ContentType "application/json" -Body $body
```

A response containing a `data` object means it worked (Bison responses have no `success` field; a truthy `data` IS the success signal). Subscribe ONLY to `lead_replied`. Do not add `untracked_reply_received`: warmup traffic floods it. More Bison API detail: [docs/BISON_NOTES.md](docs/BISON_NOTES.md).

### Fire a test delivery

```bash
# macOS / Linux
curl -X POST "https://app.youragency.com/api/webhook-events/test-event" \
  -H "Authorization: Bearer YOUR-BISON-TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"event_type":"lead_replied","url":"https://YOUR-N8N-HOST/webhook/bison-reply-acme"}'
```

```powershell
# Windows PowerShell
$body = @{
  event_type = "lead_replied"
  url        = "https://YOUR-N8N-HOST/webhook/bison-reply-acme"
} | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri "https://app.youragency.com/api/webhook-events/test-event" `
  -Headers @{ Authorization = "Bearer YOUR-BISON-TOKEN" } `
  -ContentType "application/json" -Body $body
```

**Important, read before you panic:** the test event sends a sample fixture from a workspace called "Cody's Team". The workflow's junk filter drops that fixture BY DESIGN (it is not a real prospect reply). So a successful test shows up as a new execution in n8n (**Executions** list, left sidebar) but does NOT create a Slack card. That is the expected result. The real end-to-end proof is Step 8.

### Optional: do this via the EmailBison MCP instead

If you are working in Claude Code, you can add EmailBison's hosted MCP server and let Claude register and verify the webhook with its own tools:

```
claude mcp add --transport http emailbison https://mcp.emailbison.com/mcp --header "Authorization: Bearer YOUR-BISON-TOKEN" --header "Instance-URL: https://app.youragency.com"
```

The token is workspace-scoped, so the MCP sees one client workspace at a time. It is handy for checks like "does this token work" and "show me the latest replies". The runtime workflows use the REST API directly and never need the MCP.

**You know it worked when** the test-event call returns a `data` object AND a new execution appears in n8n's Executions list for the client's reply-handler workflow (with no Slack card, which is correct).

---

## Step 8 - End-to-end test

Now prove the whole loop with a real reply.

1. In the client's Bison workspace, create a small test campaign (or reuse a sandbox one) and add YOURSELF as a lead, using an inbox you control.
2. Let the campaign send you the first email, then **reply to it** from your inbox with something a prospect might say ("What does this cost?" works well: it exercises the objection handling).
3. Within a minute or so, a card should appear in the client's Slack channel: intent tag, summary, the drafted reply, and the Send / Edit / Skip buttons.
4. Test the buttons in this order:
   - **Skip** first (safe): the buttons disappear and a status line appears on the card.
   - Reply to the campaign email again to get a fresh card, then **Edit**: a modal opens pre-filled with the draft. Change a word and submit: the edited text is what gets sent.
   - On a fresh card, **Send**: the reply goes out via EmailBison.
5. Check your test inbox: the reply should arrive **threaded** in the same conversation, sent from the same campaign mailbox that emailed you, with the prior thread quoted below it.
6. If the card says "Reply NOT sent", Bison rejected the send; the card tells you, and nothing retries silently. See [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md).

### Slack Connect external-user test (do this once per client)

If you shared the channel via Slack Connect, have a **client-side** (external) user click a button once:

- Send and Skip: expected to work for external members.
- **Edit**: Slack's docs do not guarantee the Edit modal opens for an external member's click. Have a client-side user click Edit ONCE. If the modal does not open for them, use the working fallback: client-side users click Send / Skip, and agency-side users handle the edits. Full detail: [docs/SLACK_CONNECT.md](docs/SLACK_CONNECT.md).

**You know it worked when** your reply produced a Slack card, all three buttons behaved as described, and the sent reply landed threaded in your test inbox from the campaign mailbox.

---

## Step 9 - Add the next client

The short version of Steps 5 to 8:

1. Copy `clients/_template/` to `clients/<new-slug>/`.
2. Switch to the new client's workspace in Bison, create its API token (Settings -> API).
3. Create the client's Slack channel, optionally share via Slack Connect, and `/invite @Reply Copilot`.
4. Fill `client.conf` and a THOROUGH `context.md`.
5. Run `python scripts/make_client.py <new-slug>`. (Once your first REAL client works, delete the fictional `clients/example-inc/` folder so it stops being baked into the shared registry; the script warns while it is still there.)
6. Deploy `build/<new-slug>-reply-handler.json` to n8n and activate it.
7. **Also re-deploy `build/slack-interactivity.json`**: the client registry inside it changed, and the old deployed copy does not know the new client. Update the existing shared workflow in place (or deactivate the old one first; see the Step 6 warning). Buttons for the new client will not work until you do this.
8. Register the Bison webhook for the new slug (Step 7) and run the end-to-end test (Step 8).

**You know it worked when** a test reply in the NEW client's campaign produces a card in the NEW client's channel and its Send button delivers the email.

---

## Step 10 - Day-2 operations

### Editing a client's context

When the client's positioning, proof points, or objection answers change:

1. Edit `clients/<slug>/context.md`.
2. Rebuild: `python scripts/make_client.py <slug>`.
3. Re-deploy ONLY that client's `build/<slug>-reply-handler.json` (update the existing workflow in place, per the Step 6 warning). The shared workflow does not need a re-deploy for a context change; the registry only contains Bison base, token, and channel.

If you changed `client.conf` (token, channel, Bison base) rather than `context.md`, re-deploy BOTH files: the registry inside `slack-interactivity.json` changed too.

### Rotating tokens and keys

- **Slack bot token**: it is baked into every built workflow. Rebuild everything (`python scripts/make_client.py --all`) and re-deploy all workflows.
- **A client's Bison token**: update `clients/<slug>/client.conf`, rebuild that slug, re-deploy that client's handler AND the shared workflow.
- **LLM key**: update `agency.conf` (or the per-client override), rebuild affected clients, re-deploy their handlers.

### Removing a client

1. Delete the Bison webhook: `GET /api/webhook-url` (with that client's token) to find its id, then `DELETE /api/webhook-url/{id}`.
2. Delete the client's workflow in n8n.
3. Delete `clients/<slug>/`.
4. Rebuild the shared workflow (`python scripts/make_client.py --all`, which needs at least one remaining client) and re-deploy it so the registry no longer contains the removed client.

### Where secrets live

- `agency.conf` - Slack bot token, LLM key.
- `clients/<slug>/client.conf` - each client's Bison token.
- `build/` - the compiled workflows, which contain ALL of the above in plain text.

All three are gitignored. **Never commit `agency.conf`, real `clients/` folders, or `build/`.** If you fork or mirror this repo, check your `.gitignore` survived. Treat `build/` files like passwords when sharing or backing up.

### When something misbehaves

Start with [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md). The n8n **Executions** list (per workflow) shows every webhook delivery and where it stopped, which answers most "where did my card go" questions in one look.

**You know it worked when** an edit to a client's `context.md`, followed by a rebuild and a re-deploy of that client's workflow, visibly changes the next drafted reply.
