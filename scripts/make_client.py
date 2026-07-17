#!/usr/bin/env python3
"""Build import-ready n8n workflows from the templates + your config files.

Usage:
    python scripts/make_client.py <client-slug>      # build one client + refresh shared workflow
    python scripts/make_client.py --all              # rebuild every client + shared workflow

Reads:
    agency.conf                      shared, agency-wide settings (copy agency.conf.example)
    clients/<slug>/client.conf       per-client settings (copy from clients/_template/)
    clients/<slug>/context.md        per-client business context for the AI drafter
    prompts/system_prompt.md         the drafting prompt scaffold
    workflows/*.template.json        the two workflow templates

Writes (gitignored - these contain your real tokens):
    build/<slug>-reply-handler.json          import/deploy per client
    build/slack-interactivity.json           import/deploy ONCE, re-deploy when clients change

Python 3.8+, standard library only. Windows/macOS/Linux.
"""
import json
import re
import sys
import io
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build"

# Force UTF-8 output on Windows consoles so emoji in messages never crash the script.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

REQUIRED_AGENCY = ["SLACK_BOT_TOKEN", "SLACK_TEAM_ID", "LLM_PROVIDER", "LLM_MODEL", "LLM_KEY"]
REQUIRED_CLIENT = ["CLIENT_NAME", "BISON_BASE", "BISON_TOKEN", "SLACK_CHANNEL_ID"]


def die(msg):
    print(f"ERROR: {msg}")
    sys.exit(1)


def read_conf(path):
    """Parse a simple KEY=VALUE file. Ignores blank lines and # comments."""
    if not path.exists():
        die(f"missing config file: {path}\n  (copy the matching .example / _template file and fill it in)")
    conf = {}
    for i, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            die(f"{path}:{i}: expected KEY=VALUE, got: {line}")
        k, _, v = line.partition("=")
        conf[k.strip()] = v.strip().strip('"').strip("'")
    return conf


def check_required(conf, keys, path):
    missing = [k for k in keys if not conf.get(k)]
    if missing:
        die(f"{path}: missing required value(s): {', '.join(missing)}")
    stale = [k for k in keys if "REPLACE" in conf.get(k, "").upper()]
    if stale:
        die(f"{path}: these values are still the template placeholders: {', '.join(stale)}. "
            "Fill in your real values first.")


def validate_agency(a):
    if a["LLM_PROVIDER"] not in ("anthropic", "openrouter"):
        die("agency.conf: LLM_PROVIDER must be 'anthropic' or 'openrouter'")
    if not a["SLACK_BOT_TOKEN"].startswith("xoxb-"):
        die("agency.conf: SLACK_BOT_TOKEN should start with 'xoxb-' (Bot User OAuth Token, "
            "from your Slack app's OAuth & Permissions page)")
    if not a["SLACK_TEAM_ID"].startswith("T"):
        die("agency.conf: SLACK_TEAM_ID should start with 'T' (find it: open Slack in a browser, "
            "the URL contains /client/TXXXXXXX/...)")


def validate_client(c, slug, path):
    if not re.fullmatch(r"[a-z0-9-]{2,30}", slug):
        die(f"client folder name '{slug}' must be lowercase letters/digits/hyphens (2-30 chars); "
            "it becomes part of a webhook URL")
    if not c["BISON_BASE"].startswith("https://") or c["BISON_BASE"].rstrip("/").count("/") != 2:
        die(f"{path}: BISON_BASE must be just the instance origin, e.g. https://app.yourbison.com "
            f"(no path, no trailing slash) - got: {c['BISON_BASE']}")
    if not c["SLACK_CHANNEL_ID"].startswith("C"):
        die(f"{path}: SLACK_CHANNEL_ID should start with 'C'. In Slack: right-click the channel -> "
            "View channel details -> the Channel ID is at the bottom of the About tab.")


def build_system_prompt(client_name, context_md):
    scaffold = (ROOT / "prompts" / "system_prompt.md").read_text(encoding="utf-8")
    scaffold = re.sub(r"<!--.*?-->\s*", "", scaffold, flags=re.S)  # strip authoring comments
    if "{{CLIENT_CONTEXT}}" not in scaffold:
        die("prompts/system_prompt.md no longer contains {{CLIENT_CONTEXT}} - restore it")
    return (scaffold
            .replace("{{CLIENT_NAME}}", client_name)
            .replace("{{CLIENT_CONTEXT}}", context_md.strip()))


def fill(obj, mapping):
    """Deep-replace placeholder substrings in every string of a JSON tree."""
    if isinstance(obj, dict):
        return {k: fill(v, mapping) for k, v in obj.items()}
    if isinstance(obj, list):
        return [fill(v, mapping) for v in obj]
    if isinstance(obj, str):
        for k, v in mapping.items():
            if k in obj:
                obj = obj.replace(k, v)
        return obj
    return obj


def assert_no_placeholders(obj, label):
    txt = json.dumps(obj)
    leftovers = sorted(set(re.findall(r"__[A-Z][A-Z_]+__", txt)))
    if leftovers:
        die(f"{label}: unresolved placeholders remain: {leftovers} (template/config mismatch)")


def load_template(name):
    return json.loads((ROOT / "workflows" / name).read_text(encoding="utf-8"))


def api_safe(wf):
    """n8n's public API rejects read-only/unknown top-level keys (e.g. 'active', 'id')."""
    return {k: wf[k] for k in ("name", "nodes", "connections", "settings") if k in wf}


def client_slugs():
    out = []
    for p in sorted((ROOT / "clients").iterdir()):
        if p.is_dir() and not p.name.startswith("_") and (p / "client.conf").exists():
            out.append(p.name)
    return out


def build_client(slug, agency):
    cdir = ROOT / "clients" / slug
    conf_path = cdir / "client.conf"
    c = read_conf(conf_path)
    check_required(c, REQUIRED_CLIENT, conf_path)
    validate_client(c, slug, conf_path)
    context_path = cdir / "context.md"
    if not context_path.exists():
        die(f"missing {context_path} - the drafter needs the client's business context. "
            "Copy clients/_template/context.md and fill it in.")
    context = context_path.read_text(encoding="utf-8")
    # HTML comments are authoring instructions, not client knowledge - never send them to the LLM.
    context = re.sub(r"<!--.*?-->\s*", "", context, flags=re.S)
    if "<CLIENT NAME>" in context or "What the company does, for whom, and the single most important" in context:
        die(f"{context_path} still contains the unfilled template text. The draft quality "
            "comes from this file - replace every section with the client's real facts.")
    if len(context.strip()) < 200:
        die(f"{context_path} is nearly empty ({len(context.strip())} chars after removing comments). "
            "The draft quality comes from this file - fill in the template sections before building.")

    wf = load_template("reply-handler.template.json")
    wf = fill(wf, {
        "__CLIENT_SLUG__": slug,
        "__CLIENT_NAME__": c["CLIENT_NAME"],
        "__BISON_BASE__": c["BISON_BASE"].rstrip("/"),
        "__BISON_TOKEN__": c["BISON_TOKEN"],
        "__SLACK_BOT_TOKEN__": agency["SLACK_BOT_TOKEN"],
        "__SLACK_CHANNEL_ID__": c["SLACK_CHANNEL_ID"],
        "__LLM_PROVIDER__": c.get("LLM_PROVIDER", agency["LLM_PROVIDER"]),
        "__LLM_MODEL__": c.get("LLM_MODEL", agency["LLM_MODEL"]),
        "__LLM_KEY__": c.get("LLM_KEY", agency["LLM_KEY"]),
        "__SYSTEM_PROMPT__": build_system_prompt(c["CLIENT_NAME"], context),
    })
    wf = api_safe(wf)
    assert_no_placeholders(wf, f"{slug} reply handler")
    out = BUILD / f"{slug}-reply-handler.json"
    out.write_text(json.dumps(wf, indent=1, ensure_ascii=False), encoding="utf-8")
    return out, c


def build_interactivity(agency):
    registry = {}
    for slug in client_slugs():
        c = read_conf(ROOT / "clients" / slug / "client.conf")
        check_required(c, REQUIRED_CLIENT, ROOT / "clients" / slug / "client.conf")
        registry[slug] = {"base": c["BISON_BASE"].rstrip("/"), "token": c["BISON_TOKEN"],
                          "channel": c["SLACK_CHANNEL_ID"]}
    if not registry:
        die("no client folders found under clients/ - create one from clients/_template/ first")
    if "example-inc" in registry and len(registry) > 1:
        print("WARNING: clients/example-inc/ (the fictional demo client) is still present and is "
              "being baked into the shared workflow's registry. Delete that folder once your real "
              "clients work, then re-run this script.")
    wf = load_template("slack-interactivity.template.json")
    wf = fill(wf, {
        "__CLIENT_REGISTRY__": json.dumps(registry),
        "__SLACK_TEAM_ID__": agency["SLACK_TEAM_ID"],
        "__SLACK_BOT_TOKEN__": agency["SLACK_BOT_TOKEN"],
    })
    wf = api_safe(wf)
    assert_no_placeholders(wf, "slack interactivity")
    out = BUILD / "slack-interactivity.json"
    out.write_text(json.dumps(wf, indent=1, ensure_ascii=False), encoding="utf-8")
    return out, sorted(registry)


def main():
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help"):
        print(__doc__)
        sys.exit(0)

    agency_path = ROOT / "agency.conf"
    agency = read_conf(agency_path)
    check_required(agency, REQUIRED_AGENCY, agency_path)
    validate_agency(agency)
    BUILD.mkdir(exist_ok=True)

    slugs = client_slugs() if args[0] == "--all" else [args[0].strip("/").split("/")[-1]]
    built = []
    for slug in slugs:
        if not (ROOT / "clients" / slug).is_dir():
            die(f"clients/{slug}/ does not exist. Known clients: {', '.join(client_slugs()) or '(none)'}")
        out, c = build_client(slug, agency)
        built.append((slug, out))

    inter_out, registered = build_interactivity(agency)

    print("Built:")
    for slug, out in built:
        print(f"  {out.relative_to(ROOT)}   (webhook path: bison-reply-{slug})")
    print(f"  {inter_out.relative_to(ROOT)}   (registry: {', '.join(registered)})")
    print()
    print("Next steps:")
    print("  1. Deploy/refresh the workflows in n8n (see SETUP.md step 6, or let Claude do it")
    print("     via the n8n API).")
    print("  2. If this was a NEW client: also re-deploy slack-interactivity.json (its client")
    print("     registry changed), then register the Bison webhook (SETUP.md step 7).")
    print("  3. Activate both workflows in n8n and run the end-to-end test (SETUP.md step 8).")


if __name__ == "__main__":
    main()
