# Slack Connect: one app, many clients

This bot uses a single Slack app that lives in YOUR workspace. You never install anything in a client's workspace. Each client gets one channel in your workspace, and the client's team joins that channel through Slack Connect. This page explains how that works, how to set it up, and what to tell clients when they ask about privacy.

## The topology

```
YOUR Slack workspace
├── Slack app "Reply Copilot"   (installed once, serves every client)
├── #acme-replies               (shared with Acme via Slack Connect)
├── #globex-replies             (shared with Globex via Slack Connect)
└── #initech-replies            (shared with Initech via Slack Connect)
```

Key points:

- **One Slack app.** You create it once from [`slack/app-manifest.json`](../slack/app-manifest.json) and install it to your workspace. Every client channel uses the same app and the same bot token.
- **One channel per client, in YOUR workspace.** You own the channel. The client's people join it as external members via Slack Connect.
- **The client installs nothing.** They accept a channel invite. That is the whole footprint on their side.
- **All button clicks land on one URL.** The app has a single Interactivity Request URL (`https://<your-n8n-host>/webhook/slack-actions`), handled by the shared interactivity workflow. The card itself carries the client slug, so the workflow knows which client's Bison workspace to send from.

Why this shape: you keep full control (channels, app, token, history live with you), clients get zero setup, and adding a client is just a new channel plus a new config folder. See [`SETUP.md`](../SETUP.md) for the full install flow.

## Channel naming

Use a consistent pattern so channels sort together and are obvious at a glance:

```
#<client>-replies
```

Examples: `#acme-replies`, `#globex-replies`. Any name works, but a predictable pattern saves you time once you have ten clients.

## Step-by-step: set up a client channel

Do this once per client, in your own workspace.

1. **Create the channel.** In Slack: Create channel, name it `#<client>-replies`. Private is fine; the bot's scopes cover both public and private channels.
2. **Invite the bot.** In the channel, type:

   ```
   /invite @Reply Copilot
   ```

   (Use whatever name you gave the bot in the manifest.) The bot must be a member of every client channel or `chat.postMessage` will fail.
3. **Get the Channel ID.** Right-click the channel in the sidebar, choose View channel details, open the About tab. The Channel ID is at the bottom (it looks like `C0123456789`). Put it in that client's `client.conf` as `SLACK_CHANNEL_ID`.
4. **Share the channel with the client via Slack Connect.** Open the channel details, choose the invite option, and pick "invite via email" (or share the channel with their organization). Enter the email addresses of the client-side people who should approve replies. They accept the invite and appear in the channel as external members.
5. **Run the external-member test** described below before you tell the client the channel is live.

That is it on the Slack side. The rest of the client setup (config, build, deploy, Bison webhook) is in [`SETUP.md`](../SETUP.md).

## What external members can and cannot do

Per Slack's own behavior for shared channels:

- **They see the bot's cards.** Messages posted by an app are visible to everyone in a Slack Connect channel, external members included.
- **They can click every button.** Send, Edit, and Skip all reach your interactivity webhook regardless of which side of the Connect boundary the clicker sits on.
- **Slash commands would NOT work for them.** External members cannot use another workspace's slash commands. This bot deliberately uses none, so nothing is lost.

## The Edit-modal caveat (test this once per client)

Slack's documentation does not guarantee that a modal (the popup dialog) opens for an external member's button click. Send and Skip do not use a modal, so they are safe. Edit does.

So run this one-time test with every new client:

1. Wait for a real card (or trigger a test reply).
2. Have a **client-side** user click the Edit button.
3. If the modal opens and they can submit an edited draft: done, everything works for them.
4. If the modal does not open for them, use this fallback pattern: **the client clicks Send or Skip, and your agency-side users handle any edits.** Agency-side users are in your home workspace, where the modal always works.

Either way the approval loop stays human. Nothing is emailed without someone clicking Send.

## How the bot verifies clicks

Every button click hits the shared interactivity workflow. Before acting, it checks who clicked and where:

- **Users from your home workspace are always accepted.** The click's team ID must match the `SLACK_TEAM_ID` in your `agency.conf`.
- **External (Slack Connect) users are accepted only inside that client's registered channel.** A click from an external user counts only if it happens in the exact channel registered for that client (the `SLACK_CHANNEL_ID` in their `client.conf`). This is deliberate: it is what lets client-side people approve drafts.

What this protects against:

- A random workspace pointing clicks at your webhook and triggering sends. Unknown team IDs in unknown channels are rejected.
- An external member of client A's channel acting on client B's cards. Their clicks only count in the channel they were invited to, and each channel maps to exactly one client.

What it does not protect against:

- Anyone you (or the client) invited into the channel can click the buttons. Membership is the permission. If someone should not be able to approve sends, do not put them in the channel.
- It is an application-level check on the payload Slack sends, not a cryptographic proof that the request came from Slack. For that, see the hardening note below.

## Optional hardening: Slack signing-secret verification

Slack signs every request with your app's signing secret. Verifying that signature (an HMAC over the raw request body) proves the request really came from Slack.

This bot does **not** verify the signature by default, on purpose:

- Signature verification needs access to the **raw, unparsed request body** plus a crypto step. That is only practical on **self-hosted n8n**, where you can configure raw-body webhooks and run Node's `crypto` in a Code node. n8n Cloud does not give you what you need for this.
- The default check (team ID plus registered channel) already blocks the realistic misuse cases for a URL nobody knows.

If you self-host n8n and want the extra layer, add it: capture the raw body on the webhook node, compute the HMAC-SHA256 of `v0:<timestamp>:<raw body>` with your signing secret, and compare it to the `X-Slack-Signature` header. Reject on mismatch or if the timestamp is older than five minutes.

Whether or not you add signature checks: **treat the interactivity URL as private.** Do not publish it, do not put it in client-facing docs, and do not reuse the path for anything else.

## Privacy answers for clients

Questions clients actually ask, and the honest answers:

**"Can other clients see our channel or our replies?"**
No. Each client is invited to exactly one channel. Slack Connect members see only the channels they are invited to. They cannot see your other channels, your workspace directory, or anything about other clients.

**"Does the AI mix our data with other clients'?"**
No. Each client has their own reply-handler workflow, bound to one Bison workspace (their own API token) and one Slack channel (theirs). The draft for client A is generated from client A's context file and posted only to client A's channel. There is no shared pool the drafts read from or write to.

**"Who can send an email on our behalf?"**
Only a human clicking Send on a card, in your channel. The bot never sends anything on its own. Replies go out through the client's own Bison mailbox, threaded on the original conversation.

**"What happens if we leave?"**
You archive their channel, remove their client folder, and rebuild the shared workflow. Their Bison token stops being used. The Slack Connect link is severed when the channel is archived or un-shared.

## Related docs

- [`SETUP.md`](../SETUP.md): full install, per-client onboarding, end-to-end test
- [`BISON_NOTES.md`](./BISON_NOTES.md): EmailBison webhook and API details
- [`TROUBLESHOOTING.md`](./TROUBLESHOOTING.md): cards not appearing, buttons not working, and other failure modes
