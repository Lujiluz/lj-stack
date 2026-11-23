#!/usr/bin/env python3
"""Generate dist/claude (the Claude Code plugin) from src/, core/ and packs/.

  generate.py [--check]

--check regenerates in memory and exits 1 when dist/claude differs from disk.
"""
import json
import os
import re
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUT = os.path.join(ROOT, "dist", "claude")
VERSION = "0.2.0"

TIERS = {
    "deep": ("opus", "high"),
    "build": ("sonnet", "medium"),
    "check": ("sonnet", "medium"),
    "judge": ("opus", "medium"),
    "fast": ("haiku", "low"),
}
TOOLS = {
    "read": ["Read"],
    "search": ["Grep", "Glob"],
    "edit": ["Edit", "Write", "NotebookEdit"],
    "shell": ["Bash"],
    "codegraph": ["mcp__codegraph__codegraph_explore"],
}
PLACEHOLDERS = {
    "{{cli}}": "ljs",
    "{{guard}}": "ljs-guard",
    "{{tool:spawn}}": "the Agent tool",
    "{{tool:ask}}": "AskUserQuestion",
    "{{tool:read}}": "the Read tool",
    "{{tool:codegraph}}": "`codegraph_explore` when available",
    "{{path:skills}}": "skills",
}
HOOKS = {"hooks": {"PreToolUse": [{
    "matcher": "Edit|Write|MultiEdit|NotebookEdit",
    "hooks": [{"type": "command",
               "command": '"${CLAUDE_PLUGIN_ROOT}/bin/ljs-guard" check --stdin-json --auto-session'}],
}]}}
WRAPPER = '#!/bin/sh\nexec python3 "$(dirname "$0")/../core/{}" "$@"\n'


def render(text):
    for k, v in PLACEHOLDERS.items():
        text = text.replace(k, v)
    left = re.findall(r"\{\{[^}]*\}\}", text)
    if left:
        raise SystemExit(f"unresolved placeholders: {sorted(set(left))}")
    return text


def split_front(text):
    m = re.match(r"---\n(.*?)\n---\n(.*)", text, re.S)
    if not m:
        raise SystemExit("missing frontmatter")
    meta = {}
    for line in m.group(1).splitlines():
        k, _, v = line.partition(":")
        meta[k.strip()] = v.strip()
    return meta, m.group(2)


def agent(text):
    meta, body = split_front(text)
    model, effort = TIERS[meta["tier"]]
    names = [t.strip() for t in meta["tools"].strip("[]").split(",")]
    allowed = {"read-only": {"read", "search"}, "read-exec": {"read", "search", "shell"},
               "read-write": {"read", "search", "edit", "shell"}}[meta["access"]]
    tools = []
    for n in names:
        key = n.rstrip("?")
        if key in allowed or (key == "codegraph" and n.endswith("?")):
            tools += TOOLS[key]
    desc = meta["description"].replace('"', '\\"')
    front = (f'---\nname: {meta["name"]}\ndescription: "{desc}"\nmodel: {model}\neffort: {effort}\n'
             f'tools: {", ".join(tools)}\n---\n')
    return render(front + body)


def read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def build():
    """Return {relative path: (content, executable)} for dist/claude."""
    files = {}
    plugin = {"name": "lj-stack", "version": VERSION,
              "description": "Provider-agnostic verified agent loop: ljs CLI, code/qa/reviewer roles, edit guard.",
              "author": {"name": "lj-stack"}}
    files[".claude-plugin/plugin.json"] = (json.dumps(plugin, indent=2) + "\n", False)
    src = os.path.join(ROOT, "src")
    for name in sorted(os.listdir(os.path.join(src, "agents"))):
        if name.endswith(".md"):
            files["agents/" + name] = (agent(read(os.path.join(src, "agents", name))), False)
    for name in sorted(os.listdir(os.path.join(src, "commands"))):
        if name.endswith(".md"):
            meta, body = split_front(read(os.path.join(src, "commands", name)))
            front = "---\n" + "\n".join(f"{k}: {v}" for k, v in meta.items() if k != "name") + "\n---\n"
            files["commands/" + name] = (render(front + body), False)
    for d in sorted(os.listdir(os.path.join(src, "skills"))):
        sk = os.path.join(src, "skills", d, "SKILL.md")
        if os.path.isfile(sk):
            files[f"skills/{d}/SKILL.md"] = (render(read(sk)), False)
    files["hooks/hooks.json"] = (json.dumps(HOOKS, indent=2) + "\n", False)
    files["bin/ljs"] = (WRAPPER.format("ljs.py"), True)
    files["bin/ljs-guard"] = (WRAPPER.format("guard.py"), True)
    for top in ("core", "packs"):
        for dp, dns, fns in os.walk(os.path.join(ROOT, top)):
            dns[:] = sorted(d for d in dns if d != "__pycache__")
            for fn in sorted(fns):
                if fn.endswith(".pyc") or fn == ".gitkeep":
                    continue
                full = os.path.join(dp, fn)
                rel = os.path.relpath(full, ROOT).replace(os.sep, "/")
                files[rel] = (read(full), os.access(full, os.X_OK))
    return files


def on_disk():
    found = {}
    for dp, dns, fns in os.walk(OUT):
        dns[:] = [d for d in dns if d != "__pycache__"]
        for fn in fns:
            full = os.path.join(dp, fn)
            found[os.path.relpath(full, OUT).replace(os.sep, "/")] = (read(full), os.access(full, os.X_OK))
    return found


def main(argv):
    want = build()
    if "--check" in argv:
        have = on_disk() if os.path.isdir(OUT) else {}
        bad = sorted(k for k in set(want) | set(have) if want.get(k) != have.get(k))
        for k in bad:
            print(f"drift: dist/claude/{k}", file=sys.stderr)
        return 1 if bad else 0
    shutil.rmtree(OUT, ignore_errors=True)
    for rel, (content, exe) in want.items():
        path = os.path.join(OUT, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.chmod(path, 0o755 if exe else 0o644)
    print(f"generated {len(want)} files in dist/claude")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
