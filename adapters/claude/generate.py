#!/usr/bin/env python3
"""Generate dist/claude (the Claude Code plugin) from src/, core/ and packs/.

  generate.py [--check] [--models FILE] [--out DIR]

--check regenerates in memory and exits 1 when dist/claude differs from disk.
--models FILE builds with that models.json (per-user pinning); the committed dist uses defaults.
--out DIR writes there instead of dist/claude.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import common  # noqa: E402
from common import ROOT, VERSION, comparable, on_disk, option, read, split_front  # noqa: E402,F401
import ljs_models  # noqa: E402

OUT = os.path.join(ROOT, "dist", "claude")
SNIPPETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "snippets")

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
    "{{path:project_skills}}": ".claude/skills",
    "{{block:models}}": read(os.path.join(SNIPPETS, "models.md")).rstrip("\n"),
}
HOOKS = {"hooks": {"PreToolUse": [{
    "matcher": "Edit|Write|MultiEdit|NotebookEdit",
    "hooks": [{"type": "command",
               "command": '"${CLAUDE_PLUGIN_ROOT}/bin/ljs-guard" check --stdin-json --auto-session'}],
}]}}


def render(text):
    return common.render(text, PLACEHOLDERS)


def agent(text, roles):
    meta, body = split_front(text)
    role = common.role_of(meta)
    model, effort = roles[role]["model"], roles[role]["effort"]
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


def build(cfg=None):
    """Return {relative path: (content, executable)} for dist/claude; cfg is a models config."""
    files = {}
    roles = ljs_models.resolve("claude", cfg)
    plugin = {"name": "lj-stack", "version": VERSION,
              "description": "Provider-agnostic verified agent loop: ljs CLI, code/qa/reviewer roles, edit guard.",
              "author": {"name": "lj-stack"}}
    files[".claude-plugin/plugin.json"] = (json.dumps(plugin, indent=2) + "\n", False)
    for name, path in common.src_files("agents"):
        files["agents/" + name] = (agent(read(path), roles), False)
    for name, path in common.src_files("commands"):
        meta, body = split_front(read(path))
        front = "---\n" + "\n".join(f"{k}: {v}" for k, v in meta.items() if k != "name") + "\n---\n"
        files["commands/" + name] = (render(front + body), False)
    for rel, src in common.skill_tree():
        files["skills/" + rel] = (render(read(src)), False)
    files["NOTICE"] = (common.notice(), False)
    files["LICENSE"] = (common.license_text(), False)
    files["hooks/hooks.json"] = (json.dumps(HOOKS, indent=2) + "\n", False)
    files.update(common.runtime_files())
    return files


def main(argv):
    return common.run(argv, build, OUT, "dist/claude", "claude")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
