"""`ljs lint engines|list|register|new|test|wire|accept`: deterministic half of the ljs-lint-create skill."""
import json
import os
import re
import shlex
import shutil
import subprocess

import ljs
import ljs_setup

SCAFFOLD = "lint-scaffolds"
GO_KEYWORDS = frozenset(
    "break case chan const continue default defer else fallthrough for func go goto if import interface map "
    "package range return select struct switch type var".split())
LINT_DIR = ljs.STATE_DIR + "/lint"
ESLINT_CONFIGS = tuple(f"eslint.config.{e}" for e in ("js", "mjs", "cjs", "ts", "mts", "cts"))


def run_out(cmd, cwd=None, timeout=60):
    """(rc, combined output) of an argv list; (127, reason) when the tool is missing."""
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, str(e)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def semver(text):
    m = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", text or "")
    return tuple(int(x or 0) for x in m.groups()) if m else None


def sg_binary():
    """The ast-grep executable, or None. `sg` can be shadow-utils on Linux, so the version is checked."""
    for name in ("ast-grep", "sg"):
        path = shutil.which(name)
        if path:
            rc, out = run_out([path, "--version"], timeout=15)
            if rc == 0 and "ast-grep" in out.lower():
                return path
    return None


def golangci_version():
    rc, out = run_out(["golangci-lint", "version"], timeout=30)
    return semver(out) if rc == 0 else None


def eslint_version(root):
    try:
        return semver(ljs_setup.read_json(os.path.join(root, "node_modules", "eslint", "package.json")).get("version"))
    except (OSError, ValueError):
        return None


def engines(root):
    """Engine availability for this repo: [{engine, tier, ok, why}]."""
    go = os.path.isfile(os.path.join(root, "go.mod"))
    gv = golangci_version() if go and shutil.which("go") else None
    ev = eslint_version(root)
    cfg = next((c for c in ESLINT_CONFIGS if os.path.isfile(os.path.join(root, c))), None)
    sg = sg_binary()
    go_ok = bool(go and shutil.which("go") and gv and gv >= (2,))
    go_why = ("go.mod, go and golangci-lint >= 2 found" if go_ok else
              "no go.mod" if not go else "go not on PATH" if not shutil.which("go") else
              "golangci-lint not on PATH" if gv is None else f"golangci-lint {gv[0]} < 2")
    es_ok = bool(cfg and ev and ev >= (9,))
    es_why = (f"{cfg} and eslint {ev[0]} found" if es_ok else
              "no flat eslint.config.*" if not cfg else "eslint not installed in node_modules" if ev is None else f"eslint {ev[0]} < 9")
    return [
        {"engine": "config", "tier": 0, "ok": go_ok or es_ok,
         "why": "built-in rules: forbidigo/depguard (golangci), no-restricted-imports/-syntax (eslint)" if go_ok or es_ok
         else "no usable golangci-lint >= 2 or eslint >= 9"},
        {"engine": "golangci-analyzer", "tier": "1a", "ok": go_ok, "why": go_why},
        {"engine": "eslint-rule", "tier": "1b", "ok": es_ok, "why": es_why},
        {"engine": "ast-grep", "tier": 2, "ok": bool(sg), "why": f"found {sg}" if sg else "ast-grep (sg) not on PATH: install it or use grep"},
        {"engine": "grep", "tier": 3, "ok": bool(shutil.which("sh")), "why": "runs through ljs itself" if shutil.which("sh") else "sh not found"},
    ]


def read_ladder(root):
    return ljs_setup.read_json(os.path.join(root, ljs.STATE_DIR, "ladder.json"))


def write_ladder(root, lad):
    """Validate and write the ladder in the canonical format; nothing is written when invalid."""
    pk = ljs.load_packs(lad.get("packs") or [])
    errs = ljs.validate_ladder(lad, pk["finding_parsers"], pk["coverage_re"])
    if errs:
        ljs.die("ladder would be invalid:\n  - " + "\n  - ".join(errs))
    with open(os.path.join(root, ljs.STATE_DIR, "ladder.json"), "w") as f:
        f.write(ljs_setup.dump(ljs_setup.order(lad)))


def find_rule(lad, rid):
    for r in lad.get("lint_rules") or []:
        if r.get("id") == rid:
            return r
    ljs.die(f"no lint rule '{rid}' (see `ljs lint list`)")


def proof_state(r):
    p = r.get("proof") or {}
    if p.get("green"):
        return "green"
    if p.get("red"):
        return "red-only"
    return "adopted" if r.get("adopted") else ("none" if r.get("engine") != "config" else "n/a")


def cmd_engines(a):
    rows = engines(a.root)
    if a.json:
        print(json.dumps(rows, indent=2))
        return 0
    for r in rows:
        print(f"  {'ok  ' if r['ok'] else 'no  '} {r['engine']:<18} (tier {r['tier']}) {r['why']}")
    return 0


def cmd_list(a):
    lad = read_ladder(a.root)
    rows = [{"id": r["id"], "engine": r.get("engine"), "layer": r.get("layer"), "proof": proof_state(r),
             "paths": r.get("paths", [])} for r in lad.get("lint_rules") or []]
    if a.json:
        print(json.dumps(rows, indent=2))
    elif not rows:
        print("no lint rules registered")
    for r in rows if not a.json else []:
        print(f"  {r['id']:<24} {r['engine']:<18} layer={r['layer'] or '-':<4} proof={r['proof']}")
    return 0


def cmd_register(a):
    lad = read_ladder(a.root)
    rules = lad.setdefault("lint_rules", [])
    if any(r.get("id") == a.id for r in rules):
        print(f"= {a.id} already registered")
        return 0
    rule = {"id": a.id, "engine": a.engine, "desc": a.desc or a.id, "paths": list(a.paths or []),
            "adopted": True}
    if a.test:
        rule["test"] = a.test
    if a.match:
        rule["match"] = a.match
    if a.layer:
        rule["layer"] = a.layer
    rules.append(rule)
    write_ladder(a.root, lad)
    print(f"✓ registered {a.id} ({a.engine}); its paths are now gate files")
    return 0


# ---------------------------------------------------------------- scaffolds

def scaffold_dir(engine):
    base = ljs.packs_dir()
    for name in sorted(os.listdir(base)) if os.path.isdir(base) else []:
        d = os.path.join(base, name, SCAFFOLD, engine)
        if os.path.isfile(os.path.join(d, "scaffold.json")):
            return d
    ljs.die(f"no scaffold for engine '{engine}'")


def camel(rid):
    return "".join(p.capitalize() for p in rid.split("-"))


def go_module(root, rel):
    """Module path of the plugin module: its own go.mod when present, else <root module>/<dir>."""
    for d, suffix in ((os.path.join(root, rel), ""), (root, "/" + rel)):
        try:
            with open(os.path.join(d, "go.mod")) as f:
                m = re.search(r"^module\s+(\S+)", f.read(), re.M)
        except OSError:
            continue
        if m:
            return m.group(1) + suffix
    return "example.com/lint"


def go_version():
    rc, out = run_out(["go", "env", "GOVERSION"], timeout=20)
    v = semver(out) if rc == 0 else None
    return f"{v[0]}.{v[1]}" if v else "1.23"


def default_lang(root):
    if os.path.isfile(os.path.join(root, "go.mod")) and not os.path.isfile(os.path.join(root, "package.json")):
        return "Go"
    return "TypeScript"


def placeholders(root, rid, desc, dirname, sc, lang=None):
    pkg = rid.replace("-", "")
    lang = lang or default_lang(root)
    sample = "var {} = 1" if lang == "Go" else "const {} = 1;"
    c = camel(rid)
    go = sc["engine"] == "golangci-analyzer"
    gv = golangci_version() if go else None
    return {"id": rid, "pkg": pkg, "Pkg": c, "camel": c[0].lower() + c[1:], "desc": desc,
            "desc_go": json.dumps(desc), "desc_yaml": json.dumps(desc), "desc_sh": shquote(desc), "dir": dirname,
            "lang": lang, "ok_sample": json.dumps(sample.format("ok")), "bad_sample": json.dumps(sample.format("bad")),
            "module": go_module(root, dirname) if go else "", "go_version": go_version() if go else "",
            "golangci_version": ("v%d.%d.%d" % gv) if gv else "v2.0.0"}


def shquote(text):
    return "'" + text.replace("'", "'\\''") + "'"


def render(text, ph):
    """Replace {name} for known names in one pass, so substituted text is never re-expanded."""
    return re.sub(r"\{(\w+)\}", lambda m: ph.get(m.group(1), m.group(0)), text)


def read_scaffold(engine):
    d = scaffold_dir(engine)
    return d, ljs_setup.read_json(os.path.join(d, "scaffold.json"))


def makedirs_tracked(path):
    """Create `path` like makedirs and return the directories that did not exist before, outermost first."""
    missing = []
    while path and not os.path.isdir(path):
        missing.append(path)
        path = os.path.dirname(path)
    for p in reversed(missing):
        os.makedirs(p, exist_ok=True)
    return list(reversed(missing))


def rollback(root, made, new_dirs, ladder_path, ladder_before):
    """Undo a failed `lint new`: delete the files it created, drop dirs it made, restore ladder.json."""
    for dest in made:
        try:
            os.remove(os.path.join(root, dest))
        except OSError:
            pass
    for p in sorted(new_dirs, key=len, reverse=True):
        try:
            os.rmdir(p)
        except OSError:
            pass
    with open(ladder_path, "rb") as f:
        changed = f.read() != ladder_before
    if changed:
        with open(ladder_path, "wb") as f:
            f.write(ladder_before)


def cmd_new(a):
    if not ljs.LINT_ID.match(a.id):
        ljs.die(f"invalid rule id '{a.id}': use lowercase letters, digits and '-'")
    lad = read_ladder(a.root)
    if any(r.get("id") == a.id for r in lad.get("lint_rules") or []):
        ljs.die(f"rule '{a.id}' already exists")
    d, sc = read_scaffold(a.engine)
    if a.dir and a.engine in ("ast-grep", "grep"):
        ljs.die(f"{a.engine} rules always live in {LINT_DIR}; --dir is not supported")
    dirname = (a.dir or sc.get("dir") or LINT_DIR).strip("/")
    desc = a.desc or a.id
    if a.engine == "golangci-analyzer" and a.id.replace("-", "") in GO_KEYWORDS:
        ljs.die(f"rule id '{a.id}' would be the Go package name '{a.id.replace('-', '')}', a Go keyword: pick another id")
    ph = placeholders(a.root, a.id, desc, dirname, sc, a.lang)
    targets = {k: render(v, ph) for k, v in sc.get("files", {}).items()}
    clash = [t for t in targets.values() if os.path.exists(os.path.join(a.root, t))]
    if clash:
        ljs.die("refusing to overwrite: " + ", ".join(clash))
    ladder_path = os.path.join(a.root, ljs.STATE_DIR, "ladder.json")
    with open(ladder_path, "rb") as f:
        ladder_before = f.read()
    made, kept, new_dirs = [], [], []
    try:
        for tmpl, dest in [*targets.items(), *((k, render(v, ph)) for k, v in sc.get("once", {}).items())]:
            out = os.path.join(a.root, dest)
            if os.path.exists(out):
                kept.append(dest)
                continue
            with open(os.path.join(d, tmpl)) as f:
                body = render(f.read(), ph)
            new_dirs.extend(makedirs_tracked(os.path.dirname(out)))
            made.append(dest)
            with open(out, "w") as f:
                f.write(body)
            if body.startswith("#!"):
                os.chmod(out, 0o755)
        rule = {"id": a.id, "engine": a.engine, "desc": desc, "paths": [render(p, ph) for p in sc.get("paths", [])],
                "dir": dirname}
        if sc.get("cases", {}).get("root"):
            rule["cases"] = render(sc["cases"]["root"], ph)
        if sc.get("test"):
            rule["test"] = render(sc["test"], ph)
        if sc.get("match"):
            rule["match"] = render(sc["match"], ph)
        lad.setdefault("lint_rules", []).append(rule)
        write_ladder(a.root, lad)
    except BaseException as e:
        rollback(a.root, made, new_dirs, ladder_path, ladder_before)
        if isinstance(e, ljs.LjsError):
            raise ljs.LjsError(f"{e}\nrolled back: no files were left behind")
        raise
    for m in made:
        print(f"  + {m}")
    for k in kept:
        print(f"  = {k} (exists, kept)")
    if sc.get("post"):
        print("  next: " + render(sc["post"], ph))
    print(f"✓ rule {a.id} registered; next: write the cases, then `ljs lint test {a.id} --expect-red`")
    return 0


# ---------------------------------------------------------------- test

WANT = re.compile(r"//.*\bwant\s+[\"`]")


def run_sh(root, cmd, timeout=900):
    """(rc, output) of a shell command; a missing tool is rc 127."""
    try:
        p = subprocess.run(cmd, shell=True, cwd=root, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return 1, f"timed out after {timeout}s"
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def sg_name():
    path = sg_binary()
    return os.path.basename(path) if path else None


def with_sg(cmd):
    """Use the real ast-grep executable name for a leading `sg`."""
    name = sg_name()
    return re.sub(r"^sg\b", name, cmd) if name else cmd


def read_text(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def walk(root, rel, exts=None):
    base = os.path.join(root, rel)
    for d, _, names in os.walk(base):
        for n in sorted(names):
            if not exts or n.endswith(exts):
                yield os.path.join(d, n)


def count_go_cases(root, rel):
    files = list(walk(root, rel, (".go",)))
    hit = sum(1 for f in files if any(WANT.search(x) for x in read_text(f).splitlines()))
    return hit, len(files) - hit


def count_yaml_cases(path):
    """(invalid, valid) item counts of an ast-grep rule test file."""
    counts, cur = {"valid": 0, "invalid": 0}, None
    for line in read_text(path).splitlines():
        m = re.match(r"^(valid|invalid):\s*$", line)
        if m:
            cur = m.group(1)
        elif re.match(r"^\S", line):
            cur = None
        elif cur and re.match(r"^\s*-\s+\S", line):
            counts[cur] += 1
    return counts["invalid"], counts["valid"]


def grep_fixtures(root, r):
    base = r.get("cases") or f"{LINT_DIR}/{r['id']}"
    return base, [os.path.relpath(f, root) for f in walk(root, base + "/bad")], \
        [os.path.relpath(f, root) for f in walk(root, base + "/good")]


def grep_script(r):
    return f"{LINT_DIR}/{r['id']}.sh"


def run_grep_test(root, r):
    """(passed, output): every bad fixture must produce a finding and every good one none."""
    _, bad, good = grep_fixtures(root, r)
    if not shutil.which("sh"):
        return 127, "tool missing: sh"
    lines, fail = [], False
    for kind, files in (("bad", bad), ("good", good)):
        for f in files:
            rc, out = run_out(["sh", grep_script(r), f], cwd=root, timeout=60)
            found = ljs.parse_lines(out)
            if kind == "bad" and not found:
                fail = True
                lines.append(f"bad fixture without finding: {f}")
            if kind == "good" and found:
                fail = True
                lines.append(f"good fixture with finding: {f}: {sorted(found)[0]}")
    return (1 if fail else 0), "\n".join(lines)


def vitest_run(root, cmd):
    """Run a vitest command with the json reporter; (rc, text incl. failure messages, (invalid, valid))."""
    import tempfile
    tmp = tempfile.mkdtemp(prefix="ljs-vitest-")
    path = os.path.join(tmp, "out.json")
    try:
        rc, out = run_sh(root, f"{cmd} --reporter=json --outputFile={shlex.quote(path)}")
        try:
            data = json.loads(read_text(path))
        except ValueError:
            return rc, out, (0, 0)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    inv = val = 0
    msgs = []
    for f in data.get("testResults", []):
        for t in f.get("assertionResults", []):
            titles = t.get("ancestorTitles") or []
            inv += "invalid" in titles
            val += "valid" in titles
            msgs += t.get("failureMessages") or []
        if f.get("message"):
            msgs.append(f["message"])
    return rc, out + "\n" + "\n".join(msgs), (inv, val)


def run_rule_test(root, r):
    """Run one rule's test. Returns (rc, output, why) where why is a non-test failure (missing tool, no cases)."""
    eng, rid = r["engine"], r["id"]
    inv = val = None
    if eng == "grep":
        _, bad, good = grep_fixtures(root, r)
        inv, val = len(bad), len(good)
        if not (inv and val):
            return 1, "", f"needs >=1 file in bad/ and >=1 in good/ (found {inv} and {val})"
        rc, out = run_grep_test(root, r)
        return rc, out, ("tool missing: sh" if rc == 127 else "")
    cmd = r.get("test")
    if not cmd:
        return 1, "", "rule has no test command (register it with --test)"
    if eng == "ast-grep":
        if not sg_binary():
            return 127, "", "tool missing: ast-grep (sg) is not installed"
        cmd = with_sg(cmd)
        if r.get("cases"):
            inv, val = count_yaml_cases(os.path.join(root, r["cases"]))
    elif eng == "golangci-analyzer":
        if not shutil.which("go"):
            return 127, "", "tool missing: go is not installed"
        if r.get("cases"):
            inv, val = count_go_cases(root, r["cases"])
    elif eng == "eslint-rule":
        if not shutil.which("node"):
            return 127, "", "tool missing: node is not installed"
    if inv is not None and not (inv and val):
        return 1, "", f"needs >=1 violating and >=1 clean case (found {inv} and {val})"
    if eng == "eslint-rule" and "vitest" in cmd:
        rc, out, (inv, val) = vitest_run(root, cmd)
        if rc == 127 or (rc != 0 and re.search(r"(?i)could not determine executable|npx.*(not found|canceled)", out)):
            return 127, out, "tool missing: vitest (npm install it)"
        if not (inv and val):
            return 1, out, f"needs >=1 invalid and >=1 valid case in the RuleTester run (found {inv} and {val})"
        return rc, out, ""
    rc, out = run_sh(root, cmd)
    if rc == 127:
        return 127, out, "tool missing: " + (out.strip().splitlines() or ["command not found"])[-1]
    return rc, out, ""


def stamp(root):
    return f"{ljs.today().isoformat()} @{ljs.short_sha(root)}"


def cmd_test(a):
    lad = read_ladder(a.root)
    r = find_rule(lad, a.id)
    if r["engine"] == "config":
        ljs.die("config rules have no test of their own")
    d, sc = read_scaffold(r["engine"])
    proof = r.get("proof") or {}
    if not a.expect_red and not proof.get("red") and not r.get("adopted"):
        ljs.die(f"no red proof for {a.id}: run `ljs lint test {a.id} --expect-red` on the stub first")
    rc, out, why = run_rule_test(a.root, r)
    tail = "\n".join(out.strip().splitlines()[-15:])
    if why:
        print(f"✗ FAIL {a.id}: {why}")
        if tail and not why.startswith("tool missing"):
            print(tail)
        return 1
    if a.expect_red:
        pat = sc.get("red_pattern", "")
        if rc == 0:
            print(f"✗ FAIL {a.id}: the test passed, so it is not red: the cases must fail before the rule is written")
            return 1
        if not re.search(pat, out):
            print(f"✗ FAIL {a.id}: failed, but not for the expected reason (pattern /{pat}/):\n{tail}")
            return 1
        r.setdefault("proof", {})["red"] = stamp(a.root)
        r["proof"].pop("green", None)
        write_ladder(a.root, lad)
        print(f"✓ {a.id} is red for the right reason; proof.red = {r['proof']['red']}")
        return 0
    if rc != 0:
        print(f"✗ FAIL {a.id}: test failed\n{tail}")
        return 1
    r.setdefault("proof", {})["green"] = stamp(a.root)
    write_ladder(a.root, lad)
    print(f"✓ {a.id} passes; proof.green = {r['proof']['green']}")
    return 0


# ---------------------------------------------------------------- wire + accept

def rule_dir(r, sc):
    return r.get("dir") or sc.get("dir") or LINT_DIR


def free_slot(layers, start):
    n = start
    while f"S{n}" in layers:
        n += 1
    return f"S{n}"


def ensure_layer(lad, name, spec, start):
    """Create or update the layer called `name` (slot S<start> or the next free S slot); returns its key."""
    layers = lad["layers"]
    key = next((k for k, v in layers.items() if v.get("name") == name), None)
    if key is None:
        key = free_slot(layers, start)
    layers[key] = {**layers.get(key, {}), **spec, "name": name}
    return key


def suite_cmds(lad):
    """One test command per engine in use, for the lint-rules layer."""
    cmds = []
    for r in lad.get("lint_rules") or []:
        eng = r["engine"]
        if eng in ("config", "grep"):
            continue
        try:
            _, sc = read_scaffold(eng)
        except ljs.LjsError:
            sc = {}
        cmd = render(sc["suite"], {"dir": rule_dir(r, sc)}) if sc.get("suite") and r.get("dir") else r.get("test")
        if cmd and cmd not in cmds:
            cmds.append(cmd)
    return cmds


def findings_layer(lad, r):
    """The layer whose command reports this rule's findings: the one running golangci-lint or eslint."""
    word = {"golangci-analyzer": ("golangci-lint", "custom-gcl"), "eslint-rule": ("eslint",)}.get(r["engine"], ())
    for k in sorted(lad["layers"]):
        if any(w in c for c in lad["layers"][k]["run"] for w in word):
            return k
    return None


def custom_binary(root):
    cfg = read_text(os.path.join(root, ".custom-gcl.yml"))
    name = (re.search(r"^name:\s*(\S+)", cfg, re.M) or [None, "custom-gcl"])[1]
    dest = (re.search(r"^destination:\s*(\S+)", cfg, re.M) or [None, ""])[1]
    for d in filter(None, [dest, ".", "bin"]):
        p = os.path.join(root, d, name)
        if os.path.isfile(p):
            return p
    return None


def verify_rule(root, r, sc):
    """(ok, message): the rule is active in the effective config."""
    kind = (sc.get("verify") or {}).get("kind")
    rid = r["id"]
    if kind == "golangci-linters":
        b = custom_binary(root)
        if not b:
            return False, "custom binary not built: run `golangci-lint custom` (network), then retry"
        rc, out = run_out([b, "linters"], cwd=root, timeout=120)
        sec = out.split("Disabled by your configuration", 1)[0]
        on = "Enabled by your configuration" in sec and re.search(rf"^{re.escape(rid)}\b", sec.split("Enabled by your configuration", 1)[1], re.M)
        return bool(on), f"{rid} {'is' if on else 'is NOT'} listed under enabled linters of {os.path.basename(b)}"
    if kind == "eslint-print-config":
        ext = (".ts", ".tsx", ".js", ".mjs", ".jsx")
        rc, files = run_out(["git", "ls-files"], cwd=root)
        sample = next((f for f in files.splitlines() if f.endswith(ext) and not f.startswith(("node_modules/", rule_dir(r, sc) + "/"))
                       and "eslint.config" not in f), None)
        if not sample:
            return False, "no source file to print the effective eslint config for"
        rc, out = run_out(["npx", "--no", "--", "eslint", "--print-config", sample], cwd=root, timeout=120)
        try:
            sev = json.loads(out)["rules"].get(f"local/{rid}")
        except (ValueError, KeyError):
            return False, f"eslint --print-config {sample} gave no JSON (rc {rc})"
        level = sev[0] if isinstance(sev, list) and sev else sev
        on = level in (1, 2, "warn", "error")
        return on, f"local/{rid} is {'active (' + str(level) + ')' if on else 'off or missing'} for {sample}"
    if kind == "ast-grep-test":
        cfg = read_text(os.path.join(root, LINT_DIR, "sgconfig.yml"))
        if not re.search(r"ruleDirs:\s*\n\s*-\s*rules", cfg) or not os.path.isfile(os.path.join(root, rule_dir(r, sc), "rules", rid + ".yml")):
            return False, f"{LINT_DIR}/rules/{rid}.yml is not under ruleDirs of {LINT_DIR}/sgconfig.yml"
        if not sg_binary():
            return False, "tool missing: ast-grep (sg) is not installed"
        rc, out, why = run_rule_test(root, r)
        return (rc == 0 and not why), why or ("sg test passes" if rc == 0 else "sg test fails")
    if kind == "grep-script":
        ok = os.path.isfile(os.path.join(root, grep_script(r)))
        return ok, f"{grep_script(r)} {'exists' if ok else 'is missing'}"
    return False, "no verify step for this engine"


def cmd_wire(a):
    lad = read_ladder(a.root)
    r = find_rule(lad, a.id)
    eng = r["engine"]
    if eng == "config":
        ljs.die("config rules are wired by editing the linter config directly")
    d, sc = read_scaffold(eng)
    ph = placeholders(a.root, a.id, r.get("desc") or a.id, rule_dir(r, sc), sc)
    for w in sc.get("wire") or []:
        print(f"--- {render(w['file'], ph)}  (add or merge; ljs never edits YAML/JS config)")
        print(render(read_text(os.path.join(d, w["snippet"])), ph).rstrip())
    if sc.get("wire"):
        print("--- the ljs-lint-create skill makes this edit; the CLI only prints it because YAML/JS "
              "cannot be edited safely with the standard library")
    if not a.verify:
        print(f"next: apply the snippets, then `ljs lint wire {a.id} --verify`")
        return 0
    ok, msg = verify_rule(a.root, r, sc)
    print(f"{'✓' if ok else '✗'} verify {a.id}: {msg}")
    if not ok:
        return 1
    scan = sc.get("scan")
    if scan:
        grep = eng == "grep"
        name, parser = ("custom-grep", "lines") if grep else ("custom-lint", "sarif")
        cmds = []
        for x in lad.get("lint_rules") or []:
            if x["engine"] == eng:
                cmd = render(scan, {"dir": rule_dir(x, sc), "id": x["id"]})
                if cmd not in cmds:
                    cmds.append(cmd)
        scan_cmds = [with_sg(c) for c in cmds]
        key = ensure_layer(lad, name, {"run": scan_cmds, "mode": "no-new-findings", "parser": parser}, 6)
        r["layer"] = key
    else:
        r["layer"] = a.layer or r.get("layer") or findings_layer(lad, r)
        if not r["layer"]:
            print("⚠ no layer runs the linter; pass --layer <L> once you know which one reports this rule")
            r.pop("layer")
    if not r.get("layer"):
        r.pop("layer", None)
    cmds = suite_cmds(lad)
    if cmds:
        lr = ensure_layer(lad, "lint-rules", {"run": [with_sg(c) for c in cmds], "mode": "exit"}, 5)
        print(f"✓ layer {lr} lint-rules: {len(cmds)} command(s)")
    write_ladder(a.root, lad)
    if r.get("layer"):
        print(f"✓ findings of {a.id} appear in layer {r['layer']}; if the baseline is older than the rule, run `ljs lint accept {a.id}`")
    return 0


def cmd_accept(a):
    lad = read_ladder(a.root)
    r = find_rule(lad, a.id)
    layer = a.layer or r.get("layer")
    if not layer or not r.get("match"):
        ljs.die(f"rule {a.id} needs a layer (--layer) and a match token (register/new sets it)")
    got, mine = ljs.accept_findings(a.root, layer, r["match"])
    print(f"✓ accepted {len(got)} existing finding(s) of {a.id} into the {layer} baseline")
    if mine:
        print(f"  not accepted (in files this feature changed, fix them): {len(mine)}")
    return 0


def add_parser(sub):
    p = sub.add_parser("lint", help="custom lint rules: engines, new, test, wire, accept")
    ls = p.add_subparsers(dest="lint_cmd", required=True)
    s = ls.add_parser("engines", help="which rule engines this repo can use")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_engines)
    s = ls.add_parser("list", help="registered lint rules")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_list)
    s = ls.add_parser("register", help="adopt an existing rule so its source becomes a gate")
    s.add_argument("id")
    s.add_argument("--engine", required=True, choices=ljs.LINT_ENGINES)
    s.add_argument("--paths", nargs="*", default=[])
    s.add_argument("--test")
    s.add_argument("--match")
    s.add_argument("--layer")
    s.add_argument("--desc")
    s.set_defaults(fn=cmd_register)
    s = ls.add_parser("new", help="scaffold a rule for an engine and register it")
    s.add_argument("id")
    s.add_argument("--engine", required=True, choices=[e for e in ljs.LINT_ENGINES if e != "config"])
    s.add_argument("--dir")
    s.add_argument("--desc")
    s.add_argument("--lang", help="ast-grep language (default: Go for a Go repo, else TypeScript)")
    s.set_defaults(fn=cmd_new)
    s = ls.add_parser("test", help="run a rule's cases; --expect-red records red proof, plain run records green")
    s.add_argument("id")
    s.add_argument("--expect-red", action="store_true")
    s.set_defaults(fn=cmd_test)
    s = ls.add_parser("wire", help="print the config snippets; --verify checks they are active and sets the layers")
    s.add_argument("id")
    s.add_argument("--verify", action="store_true")
    s.add_argument("--layer", help="layer that reports this rule's findings")
    s.set_defaults(fn=cmd_wire)
    s = ls.add_parser("accept", help="accept the rule's existing findings into the baseline")
    s.add_argument("id")
    s.add_argument("--layer")
    s.set_defaults(fn=cmd_accept)
