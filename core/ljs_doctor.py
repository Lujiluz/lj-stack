"""`ljs doctor`: read-only health check of a project's lj-stack setup (D-36)."""
import json
import os
import shlex
import shutil
import sys

import ljs
import ljs_models

OK, WARN, FAIL = "ok", "warn", "fail"


def first_word(cmd):
    try:
        parts = shlex.split(cmd)
    except ValueError:
        parts = cmd.split()
    for p in parts:
        if "=" not in p or p.startswith("-"):
            return p
    return ""


def checks(root):
    out = []

    def add(name, status, msg):
        out.append({"check": name, "status": status, "message": msg})

    v = sys.version_info
    add("python", OK if v >= (3, 9) else FAIL, f"{v.major}.{v.minor}.{v.micro}" + ("" if v >= (3, 9) else " (need 3.9+)"))
    add("git", OK if shutil.which("git") else FAIL, shutil.which("git") or "git not on PATH")
    if not os.path.isdir(os.path.join(root, ".git")):
        add("git repo", WARN, "no .git here (worktrees/subdirs are fine; baseline sha needs a repo)")

    path = os.path.join(root, ljs.STATE_DIR, "ladder.json")
    lad = None
    if not os.path.isfile(path):
        add("ladder", FAIL, f"{ljs.STATE_DIR}/ladder.json missing: run /ljs-setup")
    else:
        try:
            lad = ljs.load_ladder(root)
            add("ladder", OK, f"{len(lad['layers'])} layers: {', '.join(sorted(lad['layers']))}")
        except ljs.LjsError as e:
            add("ladder", FAIL, str(e))
    if lad is not None:
        add("packs", OK if lad.get("packs") else WARN, ", ".join(lad.get("packs") or []) or "none (generic parsers only)")
        for layer, spec in sorted(lad["layers"].items()):
            for c in spec["run"]:
                w = first_word(c)
                ok = bool(w) and (shutil.which(w) is not None or os.path.exists(os.path.join(root, w)))
                add(f"layer {layer}", OK if ok else FAIL, f"{w or c!r} " + ("found" if ok else "not on PATH"))
        if lad.get("default_verify") is None:
            add("default_verify", WARN, "unset: every layer runs by default")
        base = ljs.baseline_path(root)
        needs = any(s.get("mode") == "no-new-findings" or s.get("coverage") for s in lad["layers"].values())
        if needs and not os.path.isfile(base):
            add("baseline", WARN, "missing: run `ljs baseline` before the first loop")
        elif needs:
            add("baseline", OK, base)
        prot = lad.get("protected_paths") or []
        if prot:
            add("guard", *guard_probe(root, prot))
    fl = ljs.fl_path(root)
    if os.path.isfile(path):
        if os.path.isfile(fl):
            try:
                n = len(json.load(open(fl)).get("features", []))
                add("features.json", OK, f"{n} features")
            except ValueError as e:
                add("features.json", FAIL, f"invalid JSON: {e}")
        else:
            add("features.json", WARN, "missing: run `ljs init`")
        conv = os.path.join(root, ljs.STATE_DIR, "conventions.md")
        add("conventions", OK if os.path.isfile(conv) else WARN,
            "present" if os.path.isfile(conv) else "missing: the reviewer falls back to general principles")
    skills = os.path.join(root, ".claude", "skills")
    if os.path.isdir(skills):
        names = sorted(d for d in os.listdir(skills) if os.path.isfile(os.path.join(skills, d, "SKILL.md")))
        add("layer skills", OK, ", ".join(names) or "none")
    try:
        cfg = ljs_models.load_config()
        if cfg is None:
            add("models", WARN, f"no {ljs_models.config_path()}: defaults in use; run /ljs-setup or `ljs models set`")
        else:
            bad = [e for e in ljs_models.validate(cfg)]
            if bad:
                add("models", FAIL, "; ".join(bad))
            else:
                add("models", OK, f"{len(cfg.get('available', []))} available, budget {cfg.get('budget', 'medium')}")
    except ljs_models.ModelsError as e:
        add("models", FAIL, str(e))
    return out


def guard_probe(root, protected):
    """The guard must block a path matching the first protected glob."""
    import guard
    sample = protected[0].replace("**/", "").replace("**", "x").replace("*", "x")
    reasons = guard.reasons(os.path.join(root, sample), False)
    if reasons:
        return OK, f"blocks {sample} ({protected[0]})"
    return FAIL, f"did not block {sample} although {protected[0]} is protected"


def cmd_doctor(a):
    res = checks(a.root)
    if a.json:
        print(json.dumps(res, indent=2))
    else:
        mark = {OK: "✓", WARN: "⚠", FAIL: "✗"}
        for r in res:
            print(f"{mark[r['status']]} {r['check']:<16} {r['message']}")
    bad = sum(r["status"] == FAIL for r in res)
    warn = sum(r["status"] == WARN for r in res)
    if not a.json:
        print(f"doctor: {bad} failed, {warn} warnings")
    return 1 if bad else 0


def add_parser(sub):
    s = sub.add_parser("doctor", help="check the setup (read-only)")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_doctor)
