"""MAINTAINER TOOL - regenerates workflows/*.template.json from source.

Only needed when changing the workflow logic itself. Normal setup never touches
this: edit prompts/system_prompt.md or clients/<slug>/context.md and re-run
scripts/make_client.py instead.

Ported from a battle-tested production reply bot, stripped of anything
company-specific. Placeholders (__LIKE_THIS__) are filled by scripts/make_client.py.

Run:  python scripts/dev_regen_templates.py
"""
import json
import uuid
import os

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # repo root
OUT = os.path.join(REPO, "workflows")

def nid():
    return str(uuid.uuid4())

def node(name, ntype, tv, params, pos, extra=None):
    n = {"parameters": params, "id": nid(), "name": name, "type": ntype,
         "typeVersion": tv, "position": pos}
    if extra:
        n.update(extra)
    return n

def sticky(text, pos, w=600, h=120, color=4):
    return {"parameters": {"content": text, "height": h, "width": w, "color": color},
            "id": nid(), "name": "Note " + nid()[:6], "type": "n8n-nodes-base.stickyNote",
            "typeVersion": 1, "position": pos}

def asg(name, value, typ="string"):
    return {"id": nid(), "name": name, "type": typ, "value": value}

def set_node(name, assignments, pos, extra=None):
    return node(name, "n8n-nodes-base.set", 3.4,
                {"assignments": {"assignments": assignments}, "options": {}}, pos, extra=extra)

def bool_if(name, expr_bool, pos):
    return node(name, "n8n-nodes-base.if", 2.2, {
        "conditions": {"options": {"caseSensitive": True, "leftValue": "", "typeValidation": "loose", "version": 2},
                       "conditions": [{"id": nid(), "leftValue": expr_bool, "rightValue": "",
                                       "operator": {"type": "boolean", "operation": "true", "singleValue": True}}],
                       "combinator": "and"}, "options": {}}, pos)

def eq_if(name, left_expr, right_value, pos):
    return node(name, "n8n-nodes-base.if", 2.2, {
        "conditions": {"options": {"caseSensitive": True, "leftValue": "", "typeValidation": "loose", "version": 2},
                       "conditions": [{"id": nid(), "leftValue": left_expr, "rightValue": right_value,
                                       "operator": {"type": "string", "operation": "equals"}}],
                       "combinator": "and"}, "options": {}}, pos)

def linker():
    conns = {}
    def link(src, dst, out_index=0):
        conns.setdefault(src, {"main": []})
        m = conns[src]["main"]
        while len(m) <= out_index:
            m.append([])
        m[out_index].append({"node": dst, "type": "main", "index": 0})
    return conns, link

SLACK_HDRS = [{"name": "Authorization", "value": "Bearer __SLACK_BOT_TOKEN__"},
              {"name": "Content-Type", "value": "application/json"}]
BISON_HDRS = [{"name": "Authorization", "value": "Bearer __BISON_TOKEN__"},
              {"name": "Accept", "value": "application/json"},
              {"name": "Content-Type", "value": "application/json"}]

def http_post(name, url, body_expr, headers, pos, on_error=None, never_error=False):
    params = {"method": "POST", "url": url, "sendHeaders": True,
              "headerParameters": {"parameters": headers},
              "sendBody": True, "specifyBody": "json", "jsonBody": body_expr,
              "options": ({"response": {"response": {"neverError": True}}} if never_error else {})}
    extra = {"onError": on_error} if on_error else None
    return node(name, "n8n-nodes-base.httpRequest", 4.4, params, pos, extra=extra)


# ===================================================================
# WORKFLOW A — per-client reply handler (template)
# ===================================================================

# Bison webhook body is FLAT: {event:{...}, data:{...}} (verified from live executions).
D = "$json.body?.data"
E = "$json.body?.event"

# Junk filter: drop automated replies, OOO/bounce/unsubscribe noise, and Bison's own
# "Cody's Team" sample-payload fixture (what POST /api/webhook-events/test-event sends).
JUNK = (r"/(out of office|out-of-office|automatic reply|auto-reply|autoreply|away from (the |my )?"
        r"(office|desk)|on (vacation|leave|holiday|annual leave|maternity|paternity|parental leave)|"
        r"delivery (has )?failed|undeliverable|mailer-daemon|mail delivery (failed|subsystem)|"
        r"returned to sender|no longer (with|at)|has left|unsubscribe|remove me|opt[- ]?out|stop emailing)/i")
FILTER_EXPR = (
    "={{ (() => { const w = " + E + "?.workspace_name || '';"
    " if (w === \"Cody's Team\") return false;"
    " const d = (" + D + ") || {}; const r = d.reply || {};"
    " if (r.automated_reply === true) return false;"
    " const cut = s => String(s || '').split(/\\r?\\nOn .{0,120}wrote:/)[0]"
    ".split(/\\r?\\n/).filter(l => !l.trim().startsWith('>')).join(' ');"
    " const t = (cut(r.text_body) + ' ' + (r.email_subject || '')).toLowerCase();"
    " const junk = " + JUNK + ";"
    " return t.trim().length > 0 && !junk.test(t); })() }}")

CLEAN_BODY = ("={{ (() => { const t = String(" + D + "?.reply?.text_body || '');"
              " const cut = t.split(/\\r?\\nOn .{0,120}wrote:/)[0];"
              " return cut.split(/\\r?\\n/).filter(l => !l.trim().startsWith('>')).join('\\n')"
              ".replace(/\\s+/g, ' ').trim(); })() }}")

NORMALIZE_ASGS = [
    asg("leadEmail",     f"={{{{ {D}?.lead?.email || {D}?.reply?.from_email_address || '' }}}}"),
    asg("leadName",      f"={{{{ ((({D}?.lead?.first_name || '') + ' ' + ({D}?.lead?.last_name || '')).trim()) || {D}?.reply?.from_name || 'there' }}}}"),
    asg("leadFirstName", f"={{{{ {D}?.lead?.first_name || (({D}?.reply?.from_name || '').trim().split(' ')[0]) || 'there' }}}}"),
    asg("subject",       f"={{{{ {D}?.reply?.email_subject || '' }}}}"),
    asg("replyBody",     CLEAN_BODY),
    asg("campaignName",  f"={{{{ {D}?.campaign?.name || 'Unknown campaign' }}}}"),
    asg("fromAccount",   f"={{{{ {D}?.reply?.primary_to_email_address || {D}?.sender_email?.email || '' }}}}"),
    asg("senderFirstName", ("={{ (() => { const se = " + D + "?.sender_email || {};"
                            " const n = (se.name || '').trim().split(' ')[0]; if (n) return n;"
                            " const lp = ((se.email || '').split('@')[0] || '').split(/[._-]/)[0];"
                            " return lp ? lp.charAt(0).toUpperCase() + lp.slice(1) : 'Team'; })() }}")),
    asg("companyDomain", f"={{{{ (({D}?.lead?.email || '').split('@')[1] || '').toLowerCase() }}}}"),
    asg("replyId",       f"={{{{ String({D}?.reply?.id || '') }}}}"),
    asg("senderEmailId", f"={{{{ String({D}?.sender_email?.id || '') }}}}"),
]

FORMAT_THREAD_CODE = r"""
// Bison GET /api/replies/{id}/conversation-thread — parsed defensively (fallback: the raw reply).
const res = $json || {};
const d = res.data !== undefined ? res.data : res;
let msgs = [];
const push = m => { if (m && typeof m === 'object' && (m.text_body || m.html_body || m.email_body)) msgs.push(m); };
if (Array.isArray(d)) d.forEach(push);
else if (d && typeof d === 'object') {
  for (const k of ['previous_messages','older_messages','newer_messages','messages','thread','replies','data']) {
    if (Array.isArray(d[k])) d[k].forEach(push);
  }
  push(d.current_reply);
  push(d);
}
const strip = s => String(s || '')
  .replace(/<[^>]*>/g, ' ').replace(/&nbsp;/g, ' ').replace(/&amp;/g, '&')
  .replace(/&#39;/g, "'").replace(/&quot;/g, '"').replace(/&lt;/g, '<').replace(/&gt;/g, '>')
  .replace(/\s+/g, ' ').trim();
const unquote = s => String(s || '').split(/\r?\nOn .{0,120}wrote:/)[0]
  .split(/\r?\n/).filter(l => !l.trim().startsWith('>')).join('\n');
msgs.sort((a, b) => String(a.date_received || a.created_at || '').localeCompare(String(b.date_received || b.created_at || '')));
const lines = msgs.slice(-8).map(m => {
  const sent = String(m.folder || '').toLowerCase() === 'sent';
  const who = sent ? 'US (our team)' : 'THEM (prospect)';
  const when = String(m.date_received || m.created_at || '').slice(0, 10);
  return who + ' — ' + when + ': ' + strip(unquote(m.text_body || '') || m.html_body || m.email_body).slice(0, 700);
});
const N = $('Normalize').item.json;
if (!lines.length) {
  return [{ json: { threadText: 'THEM (prospect): ' + String(N.replyBody || '').slice(0, 700), threadCount: 1 } }];
}
return [{ json: { threadText: lines.join('\n\n'), threadCount: msgs.length } }];
""".strip()

USER_PROMPT = (
    "=A prospect replied on an email thread. Read the FULL thread below, classify their LATEST message, and draft the response we should send.\n\n"
    "FULL EMAIL THREAD SO FAR (oldest first - 'US' = our team, 'THEM' = the prospect):\n"
    "{{ $('Format Thread').item.json.threadText || '(prior thread unavailable - base your reply on the latest message)' }}\n\n"
    "THE LATEST MESSAGE FROM THE PROSPECT (this is the one you are replying to)\n"
    "From: {{ $('Normalize').item.json.leadName }} <{{ $('Normalize').item.json.leadEmail }}>\n"
    "First name: {{ $('Normalize').item.json.leadFirstName }}\n"
    "Company domain: {{ $('Normalize').item.json.companyDomain }}\n"
    "Campaign: {{ $('Normalize').item.json.campaignName }}\n"
    "Subject: {{ $('Normalize').item.json.subject }}\n"
    "Message:\n{{ $('Normalize').item.json.replyBody }}\n\n"
    "OUR SENDING INBOX: {{ $('Normalize').item.json.fromAccount }}\n"
    "senderFirstName (sign the reply with this): {{ $('Normalize').item.json.senderFirstName }}\n\n"
    'Return STRICT JSON only: {"intent": "...", "summary": "...", "suggested_reply": "..."}'
)

# Provider-agnostic LLM call: this Code node builds the URL + request body for either
# Anthropic (native /v1/messages) or OpenRouter (OpenAI-style /chat/completions).
BUILD_LLM_CALL_CODE = r"""
const provider = '__LLM_PROVIDER__';   // 'anthropic' or 'openrouter'
const model = '__LLM_MODEL__';
const sys = $json.systemPrompt;
const usr = $json.userPrompt;
let url, body;
if (provider === 'anthropic') {
  url = 'https://api.anthropic.com/v1/messages';
  body = { model: model, max_tokens: 1024, system: sys, messages: [ { role: 'user', content: usr } ] };
} else if (provider === 'openrouter') {
  url = 'https://openrouter.ai/api/v1/chat/completions';
  body = { model: model, max_tokens: 1024, messages: [ { role: 'system', content: sys }, { role: 'user', content: usr } ] };
} else {
  throw new Error('LLM_PROVIDER must be "anthropic" or "openrouter", got: ' + provider);
}
return [{ json: { llmUrl: url, llmBody: JSON.stringify(body) } }];
""".strip()

# Parses BOTH response shapes (Anthropic content[0].text / OpenRouter choices[0].message.content)
# and applies the mechanical de-dash sanitizer (em/en dashes are the #1 AI tell).
PARSE_AI_CODE = r"""
const raw = (($json.choices && $json.choices[0] && $json.choices[0].message && $json.choices[0].message.content) || ($json.content && $json.content[0] && $json.content[0].text) || $json.text || '').toString();
if (!raw && ($json.error || $json.message)) {
  throw new Error('LLM call failed: ' + JSON.stringify($json.error || $json.message).slice(0, 300));
}
let p; try { p = JSON.parse(raw); } catch (e) {
  const m = raw.match(/\{[\s\S]*\}/); p = m ? JSON.parse(m[0]) : { intent: 'other', summary: 'parse failed', suggested_reply: raw }; }
const deDash = s => String(s || '')
  .replace(/(\d)\s*[–—]\s*(\d)/g, '$1-$2')
  .replace(/\s*[—–]\s*/g, ', ')
  .replace(/(\s)--(\s)/g, ', ');
return [{ json: { intent: p.intent || 'other', summary: deDash(p.summary || ''), suggested_reply: deDash(p.suggested_reply || '') } }];
""".strip()

# The interactive Slack card. The button `value` blob is the ONLY state that travels
# with the card - it must stay small (Slack cap: 2000 chars) and must NEVER contain
# secrets (external orgs in a Slack Connect channel can read message payloads).
BUILD_BLOCKS_CODE = r"""
const N = $('Normalize').item.json;
const AI = $('Parse AI Reply').item.json;
const cut = (s, n) => String(s || '').slice(0, n);
const ids = JSON.stringify({ cl: '__CLIENT_SLUG__', e: cut(N.leadEmail, 254), f: cut(N.leadFirstName, 40), n: cut(N.campaignName, 100), i: AI.intent, su: cut(AI.summary, 150), r: N.replyId, si: N.senderEmailId });
const payload = {
  channel: '__SLACK_CHANNEL_ID__',
  text: 'New reply from ' + (N.leadName || N.leadEmail),
  unfurl_links: false,
  blocks: [
    { type: 'section', text: { type: 'mrkdwn', text: '📩 *New email reply — ' + cut(N.campaignName, 150) + '*\n*From:* ' + cut(N.leadName, 80) + ' (' + N.leadEmail + ')\n*Subject:* ' + cut(N.subject, 200) } },
    { type: 'section', text: { type: 'mrkdwn', text: '> ' + cut((N.replyBody || '').replace(/\n/g, '\n> '), 2800) } },
    { type: 'section', block_id: 'ob_draft', text: { type: 'mrkdwn', text: '*Suggested reply:*\n' + cut(AI.suggested_reply, 2800) } },
    { type: 'context', elements: [{ type: 'mrkdwn', text: 'intent: `' + AI.intent + '` · ' + cut(AI.summary, 140) }] },
    { type: 'actions', block_id: 'ob_actions', elements: [
      { type: 'button', action_id: 'ob_send', style: 'primary', text: { type: 'plain_text', text: '✅ Send', emoji: true }, value: ids },
      { type: 'button', action_id: 'ob_edit', text: { type: 'plain_text', text: '✏️ Edit', emoji: true }, value: ids },
      { type: 'button', action_id: 'ob_skip', style: 'danger', text: { type: 'plain_text', text: '⏭️ Skip', emoji: true }, value: ids }
    ] }
  ]
};
return [{ json: { payload } }];
""".strip()

nodes_a = []
nodes_a.append(node("Bison Reply Webhook", "n8n-nodes-base.webhook", 2.1,
                    {"httpMethod": "POST", "path": "bison-reply-__CLIENT_SLUG__", "options": {}},
                    [-1300, 0], extra={"webhookId": nid()}))
nodes_a.append(node("Only Human Replies", "n8n-nodes-base.filter", 2.2, {
    "conditions": {"options": {"caseSensitive": True, "leftValue": "", "typeValidation": "loose", "version": 2},
                   "conditions": [{"id": nid(), "leftValue": FILTER_EXPR, "rightValue": "",
                                   "operator": {"type": "boolean", "operation": "true", "singleValue": True}}],
                   "combinator": "and"}, "options": {}}, [-1100, 0]))
nodes_a.append(set_node("Normalize", NORMALIZE_ASGS, [-900, 0]))
nodes_a.append(node("Fetch Thread", "n8n-nodes-base.httpRequest", 4.4, {
    "method": "GET",
    "url": "={{ '__BISON_BASE__/api/replies/' + $('Normalize').item.json.replyId + '/conversation-thread' }}",
    "sendHeaders": True, "headerParameters": {"parameters": BISON_HDRS},
    "options": {"response": {"response": {"neverError": True}}}},
    [-700, 0], extra={"onError": "continueRegularOutput", "alwaysOutputData": True}))
nodes_a.append(node("Format Thread", "n8n-nodes-base.code", 2, {"jsCode": FORMAT_THREAD_CODE},
                    [-500, 0], extra={"alwaysOutputData": True}))
nodes_a.append(set_node("Build AI Request", [
    asg("systemPrompt", "__SYSTEM_PROMPT__"), asg("userPrompt", USER_PROMPT)], [-300, 0]))
nodes_a.append(node("Build LLM Call", "n8n-nodes-base.code", 2, {"jsCode": BUILD_LLM_CALL_CODE}, [-100, 0]))
nodes_a.append(node("Draft Reply (LLM)", "n8n-nodes-base.httpRequest", 4.4, {
    "method": "POST", "url": "={{ $json.llmUrl }}",
    "sendHeaders": True, "headerParameters": {"parameters": [
        {"name": "Authorization", "value": "Bearer __LLM_KEY__"},
        {"name": "x-api-key", "value": "__LLM_KEY__"},
        {"name": "anthropic-version", "value": "2023-06-01"},
        {"name": "Content-Type", "value": "application/json"}]},
    "sendBody": True, "specifyBody": "json", "jsonBody": "={{ $json.llmBody }}",
    "options": {}}, [100, 0]))
nodes_a.append(node("Parse AI Reply", "n8n-nodes-base.code", 2, {"jsCode": PARSE_AI_CODE}, [300, 0]))
nodes_a.append(bool_if("Drop OOO / Unsubscribe?",
                       "={{ ['out_of_office','unsubscribe'].includes($json.intent) }}", [500, 0]))
nodes_a.append(node("Dropped (no card)", "n8n-nodes-base.noOp", 1, {}, [700, -160]))
nodes_a.append(node("Build Slack Blocks", "n8n-nodes-base.code", 2, {"jsCode": BUILD_BLOCKS_CODE}, [700, 120]))
nodes_a.append(http_post("Post to Slack", "https://slack.com/api/chat.postMessage",
                         "={{ JSON.stringify($json.payload) }}", SLACK_HDRS, [900, 120]))

nodes_a.append(sticky("1️⃣ Receive & clean — EmailBison fires this webhook on lead_replied. Drop auto-replies / OOO / bounces / unsubscribes, then normalize the fields we need. The webhook body is FLAT: { event, data } — see docs/BISON_NOTES.md.", [-1360, -300], 660, 140, 4))
nodes_a.append(sticky("2️⃣ Ground & draft — fetch the full Bison conversation thread (best-effort), then the LLM classifies the reply's intent and drafts a response grounded in the thread + this client's context file. Provider (Anthropic or OpenRouter) comes from agency.conf, with an optional per-client override in client.conf.", [-660, -300], 660, 140, 5))
nodes_a.append(sticky("3️⃣ Human approval — OOO/unsubscribe are dropped silently; every real reply becomes a Slack card with ✅ Send / ✏️ Edit / ⏭️ Skip buttons in this client's channel. Nothing is ever sent without a human click.", [40, -300], 620, 140, 6))

conns_a, link_a = linker()
link_a("Bison Reply Webhook", "Only Human Replies")
link_a("Only Human Replies", "Normalize")
link_a("Normalize", "Fetch Thread")
link_a("Fetch Thread", "Format Thread")
link_a("Format Thread", "Build AI Request")
link_a("Build AI Request", "Build LLM Call")
link_a("Build LLM Call", "Draft Reply (LLM)")
link_a("Draft Reply (LLM)", "Parse AI Reply")
link_a("Parse AI Reply", "Drop OOO / Unsubscribe?")
link_a("Drop OOO / Unsubscribe?", "Dropped (no card)", 0)
link_a("Drop OOO / Unsubscribe?", "Build Slack Blocks", 1)
link_a("Build Slack Blocks", "Post to Slack")

# NOTE: no top-level "active" key — n8n's public API (POST /api/v1/workflows) rejects
# read-only properties; freshly created workflows are inactive by default anyway.
workflow_a = {"name": "Reply Bot — __CLIENT_NAME__", "nodes": nodes_a,
              "connections": conns_a, "settings": {"executionOrder": "v1"}}


# ===================================================================
# WORKFLOW B — shared Slack interactivity (template)
# ===================================================================

PARSE_VERIFY_CODE = r"""
// One shared endpoint for every client's buttons. The card's value-blob carries the
// client slug (cl); this node resolves it to that client's Bison instance + token via
// the registry below. The registry is (re)generated by scripts/make_client.py — when
// you add a client, re-run the script and re-deploy THIS workflow too.
const REGISTRY = __CLIENT_REGISTRY__;
const body = $json.body || {};
let payload; try { payload = JSON.parse(body.payload); } catch (e) { payload = body.payload || {}; }
const out = { route: 'ignore', respBody: '' };
function reg(cl) {
  const r = REGISTRY[cl];
  if (!r) throw new Error('Unknown client slug "' + cl + '". Known: ' + Object.keys(REGISTRY).join(', ') + '. Run make_client.py and re-deploy this workflow.');
  return r;
}
// Verification. In a Slack Connect channel an EXTERNAL member's click carries THEIR
// team id, not ours - so we accept: (a) anyone from our own workspace, or (b) a click
// that happened inside the exact channel registered for that client. Forged requests
// would need to know both a client slug and its private channel id.
const team = (payload.team && payload.team.id) || '';
const userTeam = (payload.user && payload.user.team_id) || '';
const fromHome = (team === '__SLACK_TEAM_ID__' || userTeam === '__SLACK_TEAM_ID__');
function verify(cl, channelId) {
  if (fromHome) return;
  const r = REGISTRY[cl];
  if (!(r && channelId && r.channel === channelId)) {
    throw new Error('Slack verification failed (team=' + team + ', channel=' + channelId + ')');
  }
}
function draftFromBlocks(msg) { try { const b = (msg.blocks || []).find(x => x.block_id === 'ob_draft'); let t = (b && b.text && b.text.text) || ''; return t.replace(/^\*Suggested reply:\*\n?/, ''); } catch (e) { return ''; } }
function keepBlocks(msg, status) { let bl = ((msg && msg.blocks) || []).filter(b => b.block_id !== 'ob_actions'); bl.push({ type: 'context', elements: [{ type: 'mrkdwn', text: status }] }); return bl; }
if (payload.type === 'block_actions') {
  const a = (payload.actions || [])[0] || {};
  let v = {}; try { v = JSON.parse(a.value || '{}'); } catch (e) {}
  const channel = (payload.channel || {}).id; const ts = (payload.message || {}).ts;
  verify(v.cl, channel);
  const user = (payload.user || {}).username || (payload.user || {}).name || 'someone';
  const userId = (payload.user || {}).id || '';
  out.channel = channel; out.ts = ts; out.user = user; out.userId = userId;
  if (a.action_id === 'ob_skip') {
    out.route = 'skip'; out.statusText = '⏭️ *Draft skipped by* <@' + userId + '>';
    out.updatedBlocks = keepBlocks(payload.message, out.statusText);
  } else if (a.action_id === 'ob_send') {
    const r = reg(v.cl);
    out.route = 'send'; out.client = v.cl; out.bisonBase = r.base; out.bisonToken = r.token;
    out.leadEmail = v.e; out.leadFirstName = v.f; out.campaignName = v.n || '';
    out.intent = v.i || ''; out.summary = v.su || ''; out.replyId = v.r || ''; out.senderEmailId = v.si || '';
    out.draft = draftFromBlocks(payload.message);
    if (!out.draft.trim()) throw new Error('Could not read the draft text from the card. Nothing was sent.');
    out.statusText = '✅ *Draft approved and sent by* <@' + userId + '>';
    out.aiDraft = out.draft; out.finalReply = out.draft; out.wasEdited = 'no';
  } else if (a.action_id === 'ob_edit') {
    reg(v.cl);
    out.route = 'edit'; out.trigger_id = payload.trigger_id;
    out.draft = draftFromBlocks(payload.message);
    out.private_metadata = JSON.stringify({ cl: v.cl, e: v.e, f: v.f, n: v.n, i: v.i, su: v.su, r: v.r, si: v.si, d: out.draft, ch: channel, ts: ts });
  }
} else if (payload.type === 'view_submission') {
  const meta = JSON.parse((payload.view && payload.view.private_metadata) || '{}');
  verify(meta.cl, meta.ch);
  let edited = ''; try { edited = payload.view.state.values.ob_edit_block.ob_edit_input.value; } catch (e) {}
  if (!String(edited || '').trim()) throw new Error('Edited reply was empty. Nothing was sent.');
  const r = reg(meta.cl);
  out.route = 'send'; out.client = meta.cl; out.bisonBase = r.base; out.bisonToken = r.token;
  out.channel = meta.ch; out.ts = meta.ts;
  out.user = (payload.user || {}).username || 'someone'; out.userId = (payload.user || {}).id || '';
  out.statusText = '✏️ *Draft edited and sent by* <@' + out.userId + '>';
  out.leadEmail = meta.e; out.leadFirstName = meta.f; out.campaignName = meta.n || '';
  out.intent = meta.i || ''; out.summary = meta.su || ''; out.replyId = meta.r || ''; out.senderEmailId = meta.si || '';
  out.aiDraft = meta.d || ''; out.draft = edited; out.finalReply = edited;
  out.wasEdited = (String(meta.d || '') === String(edited) ? 'no' : 'yes');
}
// Rep-approved text ships as simple HTML (Bison expects content_type html).
out.emailHtml = '<div>' + String(out.draft || '').trim().replace(/\r\n/g, '\n').replace(/\n{3,}/g, '\n\n').replace(/\n/g, '<br>') + '</div>';
return [{ json: out }];
""".strip()

VIEWS_OPEN_BODY = ('={{ JSON.stringify({ trigger_id: $("Parse & Verify").item.json.trigger_id, view: { '
                   'type: "modal", callback_id: "ob_edit_modal", '
                   'private_metadata: $("Parse & Verify").item.json.private_metadata, '
                   'title: { type: "plain_text", text: "Edit reply" }, '
                   'submit: { type: "plain_text", text: "Send" }, close: { type: "plain_text", text: "Cancel" }, '
                   'blocks: [ { type: "input", block_id: "ob_edit_block", label: { type: "plain_text", text: "Reply" }, '
                   'element: { type: "plain_text_input", action_id: "ob_edit_input", multiline: true, '
                   'initial_value: $("Parse & Verify").item.json.draft } } ] } }) }}')

SEND_BISON_BODY = ('={{ JSON.stringify({ message: $("Parse & Verify").item.json.emailHtml, '
                   'content_type: "html", '
                   'sender_email_id: Number($("Parse & Verify").item.json.senderEmailId), '
                   'to_emails: [{ name: ($("Parse & Verify").item.json.leadFirstName || ""), email_address: $("Parse & Verify").item.json.leadEmail }], '
                   'reply_all: false, inject_previous_email_body: true }) }}')

UPDATE_SENT_BODY = ('={{ JSON.stringify({ channel: $("Parse & Verify").item.json.channel, ts: $("Parse & Verify").item.json.ts, '
                    'text: "Reply sent", blocks: $("Build Sent Blocks").item.json.blocks }) }}')
UPDATE_SKIP_BODY = ('={{ JSON.stringify({ channel: $("Parse & Verify").item.json.channel, ts: $("Parse & Verify").item.json.ts, '
                    'text: "Skipped", blocks: $("Parse & Verify").item.json.updatedBlocks }) }}')

BUILD_SENT_BLOCKS_CODE = r"""
const msg = ($json.messages && $json.messages[0]) || {};
const P = $('Parse & Verify').item.json;
let ok = false, err = '';
try {
  const r = $('Send via Bison').item.json || {};
  // Bison's raw API has NO "success" field — a truthy data object IS the success signal.
  ok = !!(r.data && (r.data.success === true || r.data.reply || Object.keys(r.data).length));
  err = (r.error && (r.error.message || r.error)) || (!ok && r.message) || '';
} catch (e) {}
const status = ok ? P.statusText
  : ('⚠️ *Reply NOT sent* — Bison rejected the send for ' + P.leadEmail
     + (err ? ' — ' + String(err).slice(0, 200) : '') + '. Nothing was sent.');
let bl = ((msg.blocks) || []).filter(b => b.block_id !== 'ob_actions');
bl.push({ type: 'context', elements: [{ type: 'mrkdwn', text: status }] });
return [{ json: { blocks: bl } }];
""".strip()

def slack_get(name, url, query, pos):
    return node(name, "n8n-nodes-base.httpRequest", 4.4, {
        "method": "GET", "url": url,
        "sendHeaders": True, "headerParameters": {"parameters": [
            {"name": "Authorization", "value": "Bearer __SLACK_BOT_TOKEN__"}]},
        "sendQuery": True, "queryParameters": {"parameters": query},
        "options": {}}, pos)

nodes_b = []
nodes_b.append(node("Slack Interactivity Webhook", "n8n-nodes-base.webhook", 2.1,
                    {"httpMethod": "POST", "path": "slack-actions", "responseMode": "responseNode", "options": {}},
                    [-1000, 0], extra={"webhookId": nid()}))
nodes_b.append(node("Parse & Verify", "n8n-nodes-base.code", 2, {"jsCode": PARSE_VERIFY_CODE}, [-800, 0]))
nodes_b.append(node("Ack 200", "n8n-nodes-base.respondToWebhook", 1.1,
                    {"respondWith": "text", "responseBody": "={{ $json.respBody }}", "options": {"responseCode": 200}},
                    [-600, 0]))
nodes_b.append(eq_if("Is Skip?", "={{ $json.route }}", "skip", [-400, 0]))
nodes_b.append(http_post("Update: Skipped", "https://slack.com/api/chat.update", UPDATE_SKIP_BODY, SLACK_HDRS, [-200, -180]))
nodes_b.append(eq_if("Is Edit?", "={{ $json.route }}", "edit", [-200, 60]))
nodes_b.append(http_post("Open Edit Modal", "https://slack.com/api/views.open", VIEWS_OPEN_BODY, SLACK_HDRS, [0, -120]))
nodes_b.append(eq_if("Is Send?", "={{ $json.route }}", "send", [0, 180]))
nodes_b.append(node("Send via Bison", "n8n-nodes-base.httpRequest", 4.4, {
    "method": "POST",
    "url": "={{ $('Parse & Verify').item.json.bisonBase + '/api/replies/' + $('Parse & Verify').item.json.replyId + '/reply' }}",
    "sendHeaders": True, "headerParameters": {"parameters": [
        {"name": "Authorization", "value": "={{ 'Bearer ' + $('Parse & Verify').item.json.bisonToken }}"},
        {"name": "Accept", "value": "application/json"},
        {"name": "Content-Type", "value": "application/json"}]},
    "sendBody": True, "specifyBody": "json", "jsonBody": SEND_BISON_BODY,
    "options": {"response": {"response": {"neverError": True}}}}, [200, 120]))
nodes_b.append(slack_get("Fetch Msg", "https://slack.com/api/conversations.history", [
    {"name": "channel", "value": "={{ $('Parse & Verify').item.json.channel }}"},
    {"name": "latest", "value": "={{ $('Parse & Verify').item.json.ts }}"},
    {"name": "inclusive", "value": "true"},
    {"name": "limit", "value": "1"}], [400, 120]))
nodes_b.append(node("Build Sent Blocks", "n8n-nodes-base.code", 2, {"jsCode": BUILD_SENT_BLOCKS_CODE}, [600, 120]))
nodes_b.append(http_post("Update: Sent", "https://slack.com/api/chat.update", UPDATE_SENT_BODY, SLACK_HDRS, [800, 120]))
nodes_b.append(node("Ignore", "n8n-nodes-base.noOp", 1, {}, [200, 300]))

nodes_b.append(sticky("This ONE workflow serves every client. Slack sends all button clicks + edit-modal submits here (the app's single Interactivity Request URL → /webhook/slack-actions). The card's value-blob carries the client slug; Parse & Verify maps it to that client's Bison token via the embedded registry. ⚠️ When you add a client: re-run make_client.py and re-deploy this workflow so the registry includes them.", [-1060, -320], 760, 170, 4))
nodes_b.append(sticky("Send path — the approved (or edited) text is read back from the card itself, sent through the client's Bison instance as a threaded reply, and the card is updated: buttons removed, status line appended. If Bison rejects the send, the card says so and nothing is retried silently.", [160, -100], 640, 150, 6))

conns_b, link_b = linker()
link_b("Slack Interactivity Webhook", "Parse & Verify")
link_b("Parse & Verify", "Ack 200")
link_b("Ack 200", "Is Skip?")
link_b("Is Skip?", "Update: Skipped", 0)
link_b("Is Skip?", "Is Edit?", 1)
link_b("Is Edit?", "Open Edit Modal", 0)
link_b("Is Edit?", "Is Send?", 1)
link_b("Is Send?", "Send via Bison", 0)
link_b("Is Send?", "Ignore", 1)
link_b("Send via Bison", "Fetch Msg")
link_b("Fetch Msg", "Build Sent Blocks")
link_b("Build Sent Blocks", "Update: Sent")

workflow_b = {"name": "Reply Bot — Slack Interactivity (shared)", "nodes": nodes_b,
              "connections": conns_b, "settings": {"executionOrder": "v1"}}

os.makedirs(OUT, exist_ok=True)
with open(os.path.join(OUT, "reply-handler.template.json"), "w", encoding="utf-8") as f:
    json.dump(workflow_a, f, indent=1, ensure_ascii=False)
with open(os.path.join(OUT, "slack-interactivity.template.json"), "w", encoding="utf-8") as f:
    json.dump(workflow_b, f, indent=1, ensure_ascii=False)

# quick self-check: every connection references an existing node
for wf, label in ((workflow_a, "A"), (workflow_b, "B")):
    names = {n["name"] for n in wf["nodes"]}
    for src, outs in wf["connections"].items():
        assert src in names, f"{label}: connection source missing: {src}"
        for br in outs["main"]:
            for t in br:
                assert t["node"] in names, f"{label}: connection target missing: {t['node']}"
print("wrote", OUT)
print("A nodes:", len(workflow_a["nodes"]), "| B nodes:", len(workflow_b["nodes"]))
