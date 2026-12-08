"""`ljs doctor`: read-only health check of a project's lj-stack setup (D-36)."""
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

import ljs
import ljs_formal
import ljs_lint
import ljs_models
import ljs_setup

OK, INFO, WARN, FAIL = "ok", "info", "warn", "fail"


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

    add("version", OK, "lj-stack " + (plugin_version() or "(unknown: running from source)"))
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
        unknown_key_checks(root, add)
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
        skill_checks(root, lad, add)
        node_checks(root, lad, add)
        lint_checks(root, lad, add)
        formal_checks(root, lad, add)
        prot = lad.get("protected_paths") or []
        if prot:
            add("guard", *guard_probe(root, prot))
    fl = ljs.fl_path(root)
    if os.path.isfile(path):
        if os.path.isfile(fl):
            try:
                with open(fl, encoding="utf-8") as fh:
                    fdata = json.load(fh)
                bad = ljs.schema_version_error("features.json", fdata.get("version"), ljs.SCHEMA["features"])
                if bad:
                    add("features.json", FAIL, bad)
                else:
                    add("features.json", OK, f"{len(fdata.get('features', []))} features")
            except ValueError as e:
                add("features.json", FAIL, f"invalid JSON: {e}")
        else:
            add("features.json", WARN, "missing: run `ljs init`")
        conv = os.path.join(root, ljs.STATE_DIR, "conventions.md")
        add("conventions", OK if os.path.isfile(conv) else WARN,
            "present" if os.path.isfile(conv) else "missing: the reviewer falls back to general principles")
    opencode_checks(root, add)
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


def unknown_key_checks(root, add):
    """WARN per ladder or layer key this lj-stack does not know (written by a newer lj-stack?)."""
    try:
        with open(os.path.join(root, ljs.STATE_DIR, "ladder.json"), encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, ValueError):
        return
    hint = "written by a newer lj-stack? update lj-stack"
    for k in sorted(k for k in raw if k not in ljs.LADDER_KEYS):
        add("unknown key", WARN, f"unknown key '{k}' in ladder: {hint}")
    for name, spec in sorted((raw.get("layers") or {}).items()):
        for k in sorted(k for k in spec if k not in ljs.LAYER_KEYS) if isinstance(spec, dict) else []:
            add("unknown key", WARN, f"unknown key '{k}' in layer {name}: {hint}")


def skill_name(path):
    """`name:` from the SKILL.md frontmatter, or None."""
    try:
        text = open(path, encoding="utf-8").read()
    except OSError:
        return None
    m = re.match(r"---\s*\n(.*?)\n---", text, re.S)
    if not m:
        return None
    n = re.search(r"^name:\s*[\"']?([^\"'\n]+?)[\"']?\s*$", m.group(1), re.M)
    return n.group(1) if n else None


def requires_missing(root, items):
    """Items of a layer's `requires` that are not satisfied: command not on PATH, $ENV unset or not a file."""
    miss = []
    for it in items:
        if it.startswith("$"):
            v = os.environ.get(it[1:], "")
            if not (v and os.path.isfile(v)):
                miss.append(it)
        elif not shutil.which(it):
            miss.append(it)
    return miss


def skill_checks(root, lad, add):
    """Per layer with `skill`: SKILL.md + name, entry script, requires, and the skill's own doctor.sh."""
    dv = lad.get("default_verify")
    for layer, spec in sorted(lad["layers"].items()):
        sk = spec.get("skill")
        if not sk:
            continue
        label = f"skill {layer}"
        d = os.path.join(root, sk)
        md = os.path.join(d, "SKILL.md")
        if not os.path.isfile(md):
            add(label, FAIL, f"{sk}/SKILL.md missing: run the skill that creates it, or drop `skill` from {layer}")
            continue
        nm, base = skill_name(md), os.path.basename(os.path.normpath(sk))
        if nm != base:
            add(label, FAIL, f"SKILL.md name {nm!r} must equal the dir name {base!r}")
            continue
        entry = first_word(spec["run"][0])
        full = os.path.normpath(os.path.join(root, entry))
        inside = full.startswith(os.path.normpath(d) + os.sep)
        if not (inside and os.path.isfile(full) and os.access(full, os.X_OK)):
            add(label, FAIL, f"first run command {entry!r} must be an executable script inside {sk}/")
            continue
        add(label, OK, f"{sk} ({nm})")
        uncommitted_skill(root, layer, sk, add)
        miss = requires_missing(root, spec.get("requires") or [])
        if miss:
            add(f"requires {layer}", FAIL if (dv is None or layer in dv) else WARN,
                "missing: " + ", ".join(miss))
        elif spec.get("requires"):
            add(f"requires {layer}", OK, ", ".join(spec["requires"]))
        doc = os.path.join(d, "scripts", "doctor.sh")
        if os.path.isfile(doc):
            ok, msg = run_skill_doctor(root, doc)
            add(f"verify doctor {layer}", OK if ok else WARN, msg if ok else f"verify doctor: {msg}")


def uncommitted_skill(root, layer, sk, add):
    """Warn when files under a layer's skill dir are untracked or changed since HEAD."""
    if subprocess.run(["git", "-C", root, "rev-parse", "--git-dir"], capture_output=True).returncode != 0:
        return
    prefix = os.path.normpath(sk) + "/"
    dirty = [x for x in dirty_paths(root) if x.startswith(prefix)]
    if dirty:
        add(f"skill commit {layer}", WARN,
            f"{len(dirty)} uncommitted file(s) under {sk} (e.g. {dirty[0]}): commit the skill dir and "
            "the ladder change before `ljs start`, else `ljs check` cannot see edits to it and `when` fires on every run")
    else:
        add(f"skill commit {layer}", OK, f"{sk} is committed")


def run_skill_doctor(root, script):
    """Run a skill's doctor.sh once (60s): returns (ok, last output line); the tree must not change."""
    fp = ljs.fingerprint(root)
    tmp = tempfile.mkdtemp(prefix="ljs-doctor-")
    try:
        r = subprocess.run(["bash", script], cwd=root, capture_output=True, text=True, timeout=60,
                           env={**os.environ, "LJS_TMP": tmp})
        out = (r.stdout + r.stderr).strip().splitlines()
        last = out[-1] if out else f"exit {r.returncode}"
        if r.returncode != 0:
            return False, last
    except subprocess.TimeoutExpired:
        return False, "timed out after 60s"
    except OSError as e:
        return False, str(e)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if ljs.fingerprint(root) != fp:
        return False, "doctor.sh changed the tree (it must be read-only)"
    return True, last


def lint_checks(root, lad, add):
    """Warn (never fail) about custom lint rules without green proof, without a lint-rules layer, or not wired."""
    rules = [r for r in lad.get("lint_rules") or [] if r.get("engine") != "config"]
    for r in rules:
        if not r.get("adopted") and not (r.get("proof") or {}).get("green"):
            add(f"lint rule {r['id']}", WARN, "no green proof: run `ljs lint test " + r["id"] + "`")
            continue
        if r.get("adopted") or not r.get("dir"):
            continue
        try:
            _, sc = ljs_lint.read_scaffold(r["engine"])
            ok, msg = ljs_lint.verify_rule(root, r, sc)
        except Exception as e:
            ok, msg = False, str(e)
        add(f"lint rule {r['id']}", OK if ok else WARN, msg if ok else f"not wired: {msg}; see `ljs lint wire {r['id']} --verify`")
    names = {v.get("name") for v in lad["layers"].values()}
    if any(r["engine"] not in ("grep",) for r in rules) and "lint-rules" not in names:
        add("lint-rules layer", WARN, "rules are registered but no lint-rules layer runs their tests: `ljs lint wire <id> --verify`")


def formal_checks(root, lad, add):
    """Warn (never fail) about formal checks without red+green proof, covering no file, or out of sync.
    With no formal check at all, always print an info hint (worded differently once declined in setup)."""
    if not ljs_formal.all_checks(lad):
        if "formal" in (lad.get("setup") or {}).get("declined", []):
            add("formal", INFO, "declined in setup; enable any time with /init-formal-verification-ladder")
        else:
            add("formal", INFO, "no formal checks: for concurrency, locks or state machines run /init-formal-verification-ladder")
        return
    for layer, _, c in ljs_formal.all_checks(lad):
        name = f"formal {layer}/{c['id']}"
        if ljs_formal.proof_state(c) != "green":
            add(name, WARN, f"no red+green proof: run `ljs formal prove {layer} {c['id']}`")
        elif not any(ljs.matches_any(p, c["covers"]) for p in ljs_formal.tree_files(root)):
            add(name, WARN, "covers matches no file in the repo")
        else:
            why = ljs_formal.stale_reason(root, c)
            add(name, WARN if why else OK, f"stale: {why}" if why else f"in sync at {c.get('sync_commit')}, proof {c['proof']['green']}")


def dirty_paths(root):
    """Paths with uncommitted changes (tracked or untracked), relative to root; empty outside git."""
    got = set()
    for args in (["diff", "--name-only", "--relative", "HEAD"], ["ls-files", "--others", "--exclude-standard"]):
        r = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True)
        if r.returncode == 0:
            got.update(r.stdout.split("\n"))
    return sorted(x for x in got if x)


def node_checks(root, lad, add):
    """Warnings for JS/TS repos and for gate files changed but not yet committed."""
    node = ljs_setup.detect_node(root)
    if node:
        for w in node.get("warnings", []):
            add("node", WARN, w)
        if not node["deps_installed"]:
            add("node deps", WARN, "node_modules/.bin missing: install dependencies before running the ladder")
        tool = node["exec"].split()[0]
        if not shutil.which(tool):
            add("node pm", WARN, f"{tool} not on PATH")
    gates = ljs.pack_list(lad, "gate_files")
    if gates:
        dirty = [x for x in dirty_paths(root) if ljs.matches_any(x, gates)]
        if dirty:
            add("gate files", WARN, "uncommitted changes, commit them before `ljs start`: " + ", ".join(dirty[:5]))


def xdg(var, fallback):
    return os.environ.get(var) or os.path.join(os.path.expanduser("~"), fallback)


def disk_hash(path):
    """Same scheme as the opencode installer: sha256, 'link:<target>' for a symlink, None when absent."""
    if os.path.islink(path):
        return "link:" + os.readlink(path)
    if os.path.isfile(path):
        with open(path, "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()
    return None


plugin_version = ljs.plugin_version


def opencode_checks(root, add):
    """Report the opencode install (global and per-project): version, missing and edited files. Never fails."""
    rt = os.path.join(xdg("XDG_DATA_HOME", ".local/share"), "lj-stack", "opencode")
    repo = hashlib.sha256(os.path.realpath(root).encode()).hexdigest()[:8]
    cur = plugin_version()
    found = False
    for label, mf, extra in (("global", os.path.join(rt, "install-manifest.json"), ""),
                             ("project", os.path.join(rt, "projects", repo + ".json"), " --project " + os.path.realpath(root))):
        try:
            with open(mf, encoding="utf-8") as fh:
                m = json.load(fh)
        except (OSError, ValueError):
            continue
        found = True
        name = f"opencode {label}"
        files = m.get("files") or {}
        ver = m.get("version") or "unknown"
        gone = sorted(p for p, h in files.items() if disk_hash(p) is None)
        edited = sorted(p for p, h in files.items() if disk_hash(p) not in (None, h))
        msgs = []
        if cur and ver != cur:
            msgs.append(f"installed {ver}, plugin is {cur}: reinstall with `python3 <lj-stack>/dist/opencode/install.py{extra}`")
        for what, ps in (("missing", gone), ("edited", edited)):
            if ps:
                msgs.append(f"{len(ps)} {what} file(s), e.g. {ps[0]}")
        if msgs:
            add(name, WARN, "; ".join(msgs))
        else:
            add(name, OK, f"installed {ver}, {len(files)} files intact")
    if not found:
        add("opencode", INFO, "not installed (only matters if you use opencode)")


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
        mark = {OK: "✓", INFO: "ℹ", WARN: "⚠", FAIL: "✗"}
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
