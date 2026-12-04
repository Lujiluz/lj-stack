#!/usr/bin/env python3
"""lj-stack edit guard, called from each provider's pre-edit hook.

  guard.py check [--main-session | --auto-session] [--stdin-json] <path>...

Exit 2 with `BLOCKED <path>: reason` lines on stderr when an edit is not allowed,
exit 0 otherwise. --stdin-json reads a hook payload and takes paths from
tool_input.{file_path,notebook_path,path}. --auto-session treats the payload as
the main session when it has no agent_id (Claude Code sets it only inside subagents). Outside an lj-stack project it allows.
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ljs  # noqa: E402

DOC_DIRS = ("docs",)


def find_root(path):
    d = os.path.dirname(os.path.abspath(path))
    while True:
        if os.path.isfile(os.path.join(d, ljs.STATE_DIR, "ladder.json")):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            return None
        d = parent


def active_feature(root):
    try:
        data = ljs.load(root)
    except (ljs.LjsError, ValueError, OSError):
        return None
    act = [f for f in data.get("features", []) if f.get("status") == "in_progress"]
    return act[0] if act else None


def justified(f, rel):
    name = os.path.basename(rel)
    return any(isinstance(x.get("justification"), str) and (rel in x["justification"] or name in x["justification"])
               for x in ljs.attempts_of(f or {}))


def is_generated(abspath, packs):
    try:
        with open(abspath, encoding="utf-8", errors="replace") as fh:
            head = "".join(fh.readline() for _ in range(10))
    except OSError:
        return False
    return any(p.get("generated_marker") and re.search(p["generated_marker"], head, re.M) for p in packs)


def is_source(rel):
    top = rel.split("/", 1)[0]
    return not (rel.endswith(".md") or top.startswith(".") or (top in DOC_DIRS and "/" in rel))


def reasons(path, main_session):
    """Why an edit to path is blocked; empty when allowed."""
    root = find_root(path)
    if root is None:
        return []
    try:
        lad = ljs.load_ladder(root)
    except ljs.LjsError as e:
        print(f"⚠ lj-stack guard: ladder invalid, allowing: {e}", file=sys.stderr)
        return []
    rel = os.path.relpath(os.path.abspath(path), root).replace(os.sep, "/")
    packs = lad["_packs"]["packs"]
    out = []
    if rel in (ljs.STATE_DIR + "/features.json", ljs.STATE_DIR + "/features.lock") \
            or rel.startswith(ljs.STATE_DIR + "/archive/"):
        out.append("lj-stack state is written only by the ljs CLI")
    if ljs.matches_any(rel, lad.get("protected_paths", [])):
        out.append("protected path (ladder protected_paths)")
    if is_generated(os.path.join(root, rel), packs):
        out.append("generated file; change its source and regenerate")
    f = active_feature(root)
    if f is None:
        return out
    if main_session and lad["policy"]["orchestrator_no_edit"] and is_source(rel) \
            and os.environ.get("LJS_ALLOW_MAIN_EDIT") != "1":
        out.append(f"loop active ({f['id']}): the orchestrator delegates source edits to a role "
                   "(LJS_ALLOW_MAIN_EDIT=1 to override)")
    gates = [ljs.STATE_DIR + "/ladder.json"] + ljs.pack_list(lad, "gate_files") \
        + [d + "/**" for d in ljs.skill_dirs(lad)]
    if ljs.matches_any(rel, gates) and not justified(f, rel):
        out.append("gate file is read-only while the loop is active; record "
                   "`ljs attempt ... --justification` naming it first")
    if "toplevel" in lad.get("checks", []) and "/" in rel:
        top = rel.split("/", 1)[0]
        if not os.path.isdir(os.path.join(root, top)) and not justified(f, top):
            out.append(f"new top-level directory {top}/ (checks: toplevel)")
    return out


def stdin_payload():
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return {}
    return payload if isinstance(payload, dict) else {}


def payload_paths(payload):
    ti = payload.get("tool_input") or {}
    return [ti[k] for k in ("file_path", "notebook_path", "path") if isinstance(ti.get(k), str)]


def stdin_paths():
    return payload_paths(stdin_payload())


def main(argv=None):
    p = argparse.ArgumentParser(prog="guard.py")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("--main-session", action="store_true")
    c.add_argument("--auto-session", action="store_true")
    c.add_argument("--stdin-json", action="store_true")
    c.add_argument("paths", nargs="*")
    a = p.parse_args(argv)
    paths = list(a.paths)
    main_session = a.main_session
    if a.stdin_json:
        payload = stdin_payload()
        paths += payload_paths(payload)
        if a.auto_session:
            main_session = not payload.get("agent_id")
    blocked = [(path, r) for path in paths for r in reasons(path, main_session)]
    for path, r in blocked:
        print(f"BLOCKED {path}: {r}", file=sys.stderr)
    if blocked:
        return 2
    print("ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
