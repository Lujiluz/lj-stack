#!/usr/bin/env python3
"""Generate dist/opencode (agents, commands, skills, guard plugin, runtime, installer).

  generate.py [--check] [--models FILE] [--out DIR]

--check regenerates in memory and exits 1 when dist/opencode differs from disk.
--models FILE pins models from that models-opencode.json into the agent frontmatter.
--out DIR writes there instead of dist/opencode.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import common  # noqa: E402
from common import ROOT, VERSION, read, split_front  # noqa: E402
import ljs_models  # noqa: E402

OUT = os.path.join(ROOT, "dist", "opencode")
ALLOWED_KEYS = ("description", "mode", "model", "permissions")

PLACEHOLDERS = {
    "{{cli}}": "ljs",
    "{{guard}}": "ljs-guard",
    "{{tool:spawn}}": "the `subagent` tool",
    "{{tool:ask}}": "the `question` tool",
    "{{tool:read}}": "the `read` tool",
    "{{tool:codegraph}}": "the codegraph explore tool when available",
    "{{path:skills}}": "skills",
    "{{path:project_skills}}": ".opencode/skills",
    "{{block:models}}": read(os.path.join(HERE, "snippets", "models.md")).rstrip("\n"),
}
DENY = {
    "read-write": [],
    "read-exec": ["edit"],
    "read-only": ["edit", "shell"],
}


def render(text):
    return common.render(text, PLACEHOLDERS)


def permissions(access):
    actions = ["subagent"] + DENY[access]
    lines = ["permissions:"]
    for a in actions:
        lines += [f"  - action: {a}", '    resource: "*"', "    effect: deny"]
    return lines


def agent(text, roles):
    meta, body = split_front(text)
    role = common.role_of(meta)
    model = roles[role]["model"]
    lines = ["---", f"description: {json.dumps(meta['description'], ensure_ascii=False)}", "mode: subagent"]
    if model != ljs_models.INHERIT:
        lines.append(f"model: {model}")
    lines += permissions(meta["access"]) + ["---"]
    return render("\n".join(lines) + "\n" + body)


def build(cfg=None):
    """Return {relative path: (content, executable)} for dist/opencode; cfg is a models config."""
    files = {}
    roles = ljs_models.resolve("opencode", cfg)
    for name, path in common.src_files("agents"):
        files["agents/" + name] = (agent(read(path), roles), False)
    for name, path in common.src_files("commands"):
        meta, body = split_front(read(path))
        front = "---\n" + f"description: {json.dumps(meta['description'], ensure_ascii=False)}" + "\n---\n"
        files["commands/" + name] = (render(front + body), False)
    for rel, src in common.skill_tree():
        files["skills/" + rel] = (render(read(src)), False)
    files["NOTICE"] = (common.notice(), False)
    files["LICENSE"] = (common.license_text(), False)
    files["plugins/lj-stack-guard.js"] = (read(os.path.join(HERE, "guard-plugin.js")), False)
    files["install.py"] = (read(os.path.join(HERE, "install.py")), True)
    files["VERSION"] = (VERSION + "\n", False)
    files.update(common.runtime_files(common.LINK_WRAPPER))
    return files


def main(argv):
    return common.run(argv, build, OUT, "dist/opencode", "opencode")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
