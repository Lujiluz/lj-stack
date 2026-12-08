#!/usr/bin/env python3
"""lj-stack CLI: the only writer of .ljs/features.json.

Agents never hand-edit features.json; they call this. The project root is the
nearest directory (from --repo, default cwd) that holds .ljs/ladder.json.

  init                                   create an empty .ljs/features.json
  add      <id> --title --behavior [--verify L...] [--area --priority --depends ID...]
  start    <id>                          mark in_progress; records a baseline if none exists
  park     <id> --reason                 in_progress -> not_started
  supersede <id> --by ID --reason        blocked/not_started -> superseded
  baseline                               record findings + coverage before changing code
  run      <id> <layer> [--cmd CMD]      run a ladder layer, write evidence on pass
  verify   <id>                          run the feature's layers in order, fail-fast
  attempt  <id> <layer> --what-failed --why --what-changed [--justification]
  outcome  <id> fixed|failed|flaky       close the last pending attempt
  block    <id> --what-failed --why --tried --next --route
  role start <id> <role>                 pin the tree a check/judge role starts on
  review   <id> --by ROLE --verdict approve|changes [--notes]
  pass     <id>                          gate: evidence + reviews on the current tree
  check    [<id>]                        features + diff rules (weakening, opt-in checks)
  archive  [--keep-days N] [--dry-run]   move old passing/superseded features to .ljs/archive/
  context  <id>                          compact JSON view of one feature
  migrate  [--check] [--dry-run]         upgrade .ljs/ files to the schema this lj-stack reads
  --version                              print the plugin version

Evidence lines are generated, never typed:
  "YYYY-MM-DD: <layer> <cmd> — <result> @ <sha> tree:<fingerprint>"
The fingerprint hashes HEAD + working diff + untracked files under the project
root (lj-stack state excluded), so evidence from an older tree is detectably stale.
"""
import argparse
import contextlib
import datetime as dt
import glob
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

try:
    import fcntl
except ImportError:
    fcntl = None
try:
    import msvcrt
except ImportError:
    msvcrt = None

LOCK_TIMEOUT = 60

STATE_DIR = ".ljs"
STATE_EXCLUDES = (".ljs/features.json", ".ljs/features.lock", ".ljs/*.tmp", ".ljs/archive")
LAYER_RE = re.compile(r"^[SBA]\d$")
EVID_LAYER = re.compile(r"^\d{4}-\d{2}-\d{2}: ([SBA]\d)\b")
DATE_PREFIX = re.compile(r"^(\d{4}-\d{2}-\d{2})")
ROUTES = ("plan-revision", "user-decision", "budget-exhausted", "external")
MODES = ("exit", "no-new-findings")
DEFAULT_POLICY = {
    "max_attempts": 3,
    "max_steps_per_loop": 5,
    "single_active_feature": True,
    "required_reviews": ["qa", "reviewer"],
    "orchestrator_no_edit": True,
}
CHECKS = ("weakening", "comments", "toplevel", "pin")
SCHEMA = {"ladder": 1, "features": 1}
LADDER_KEYS = ("$schema", "version", "packs", "layers", "default_verify", "protected_paths", "policy",
               "checks", "setup", "lint_rules")
LAYER_KEYS = ("run", "mode", "parser", "coverage", "name", "flaky_retries", "skill", "since", "requires",
              "when", "formal")
LINT_ENGINES = ("config", "golangci-analyzer", "eslint-rule", "ast-grep", "grep")
LINT_ID = re.compile(r"^[a-z][a-z0-9-]*$")

ANSI = re.compile(r"\x1b\[[0-9;]*m")
LINE_FINDING = re.compile(r"^(?P<file>[\w./@+-]+\.\w+):(?P<line>\d+)(?::\d+)?:?\s*(?P<msg>.+)$")
COVERAGE_RE = {
    "go-cover": re.compile(r"(?:total:?\s+\(statements\)\s+|coverage:\s*)(\d+(?:\.\d+)?)%"),
    "percent": re.compile(r"(\d+(?:\.\d+)?)%"),
}


class LjsError(Exception):
    pass


def die(msg):
    raise LjsError(msg)


def today():
    return dt.date.today()


def now():
    return dt.datetime.now().isoformat(timespec="seconds")


def utc_stamp():
    """UTC timestamp that sorts as text: layer `since` and feature `started_ts`."""
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------- project + config

def find_root(start):
    d = os.path.abspath(start)
    while True:
        if os.path.isfile(os.path.join(d, STATE_DIR, "ladder.json")):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            die(f"no {STATE_DIR}/ladder.json at or above {start}")
        d = parent


def schema_version_error(name, ver, current, fix="run 'ljs migrate'"):
    """Message for a state file whose `version` is not the one this lj-stack reads, else None."""
    if not isinstance(ver, int) or isinstance(ver, bool):
        return f"{name}: missing schema version (expected \"version\": {current})"
    if ver < current:
        return f"{name} is schema v{ver}, this lj-stack needs v{current}: {fix}"
    if ver > current:
        return f"{name} is schema v{ver}, newer than this lj-stack (v{current}): update lj-stack"
    return None


def plugin_version():
    """Version of the plugin this core belongs to (opencode VERSION or claude plugin.json), or None."""
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        with open(os.path.join(base, "VERSION"), encoding="utf-8") as fh:
            return fh.read().strip() or None
    except OSError:
        pass
    try:
        with open(os.path.join(base, ".claude-plugin", "plugin.json"), encoding="utf-8") as fh:
            return json.load(fh).get("version")
    except (OSError, ValueError):
        return None


def load_ladder(root):
    path = os.path.join(root, STATE_DIR, "ladder.json")
    try:
        with open(path) as f:
            lad = json.load(f)
    except ValueError as e:
        die(f"{path}: invalid JSON: {e}")
    if not isinstance(lad, dict):
        die(f"{path}: top level must be an object")
    bad = schema_version_error("ladder.json", lad.get("version"), SCHEMA["ladder"])
    if bad:
        die(bad)
    pk = load_packs(lad.get("packs") or [])
    errs = validate_ladder(lad, pk["finding_parsers"], pk["coverage_re"])
    if errs:
        die(f"{path} is invalid:\n  - " + "\n  - ".join(errs))
    lad["policy"] = {**DEFAULT_POLICY, **lad.get("policy", {})}
    lad["_packs"] = pk
    return lad


def valid_skill_path(p):
    """True for a non-empty relative path with no '..' segment."""
    return (isinstance(p, str) and bool(p.strip()) and not os.path.isabs(p)
            and ".." not in p.replace("\\", "/").split("/"))


def skill_dirs(lad):
    """Skill dirs referenced by layers, as repo-relative paths without a trailing slash."""
    out = []
    for spec in (lad.get("layers") or {}).values():
        sk = spec.get("skill") if isinstance(spec, dict) else None
        if valid_skill_path(sk):
            out.append(os.path.normpath(sk))
    return sorted(set(out))


def validate_ladder(lad, finding_parsers=None, coverage_re=None):
    """Return a list of problems with a ladder config; empty means valid."""
    finding_parsers = finding_parsers or FINDING_PARSERS
    coverage_re = coverage_re or COVERAGE_RE
    errs = []
    if not isinstance(lad, dict):
        return ["top level must be an object"]
    bad = schema_version_error("ladder.json", lad.get("version"), SCHEMA["ladder"])
    if bad:
        errs.append(bad)
    layers = lad.get("layers")
    if not isinstance(layers, dict) or not layers:
        return errs + ["layers must be a non-empty object"]
    for name, spec in layers.items():
        where = f"layers.{name}"
        if not LAYER_RE.match(name):
            errs.append(f"{where}: layer names look like S1, B2, A3")
        if not isinstance(spec, dict):
            errs.append(f"{where}: must be an object")
            continue
        run = spec.get("run")
        if not isinstance(run, list) or not run or not all(isinstance(c, str) and c for c in run):
            errs.append(f"{where}.run: must be a non-empty list of commands")
        mode = spec.get("mode", "exit")
        if mode not in MODES:
            errs.append(f"{where}.mode: one of {', '.join(MODES)}")
        if mode == "no-new-findings" and spec.get("parser", "lines") not in finding_parsers:
            errs.append(f"{where}.parser: unknown, known: {', '.join(sorted(finding_parsers))}")
        cov = spec.get("coverage")
        if cov is not None:
            if not isinstance(cov, dict) or cov.get("parser") not in coverage_re \
                    or not isinstance(cov.get("bar"), (int, float)):
                errs.append(f"{where}.coverage: needs parser ({', '.join(coverage_re)}) and numeric bar")
        nm = spec.get("name")
        if nm is not None and not (isinstance(nm, str) and nm.strip() and "\n" not in nm):
            errs.append(f"{where}.name: non-empty single-line string")
        retries = spec.get("flaky_retries")
        if retries is not None and (not isinstance(retries, int) or retries < 0):
            errs.append(f"{where}.flaky_retries: non-negative integer")
        when = spec.get("when", "always")
        if when != "always" and not (isinstance(when, dict) and isinstance(when.get("paths"), list)
                                     and when["paths"]):
            errs.append(f"{where}.when: \"always\" or {{\"paths\": [globs]}}")
        sk = spec.get("skill")
        if sk is not None and not valid_skill_path(sk):
            errs.append(f"{where}.skill: relative path to the skill dir, without '..'")
        if spec.get("since") is not None and not isinstance(spec["since"], str):
            errs.append(f"{where}.since: UTC timestamp string written by setup apply")
        errs += validate_formal(where, spec)
        rq = spec.get("requires")
        if rq is not None and not (isinstance(rq, list) and all(isinstance(x, str) and x.strip() for x in rq)):
            errs.append(f"{where}.requires: list of command names or $ENV names")
    dv = lad.get("default_verify", [])
    unknown = [x for x in dv if x not in layers]
    if unknown:
        errs.append("default_verify references unknown layers: " + ", ".join(unknown))
    bad = [c for c in lad.get("checks", []) if c not in CHECKS]
    if bad:
        errs.append(f"checks: unknown {', '.join(bad)}; known: {', '.join(CHECKS)}")
    return errs + validate_lint_rules(lad.get("lint_rules"), layers)


FORMAL_STR = ("property", "tool", "red_pattern", "bounds", "sync_commit", "sync_hash")


def validate_formal(where, spec):
    """Problems with a layer's optional `formal: {checks: [...]}` entry; empty means valid."""
    fm = spec.get("formal")
    if fm is None:
        return []
    w = f"{where}.formal"
    checks = fm.get("checks") if isinstance(fm, dict) else None
    if not isinstance(checks, list) or not checks:
        return [f"{w}: must be {{\"checks\": [..]}} with at least one check"]
    errs, seen = [], set()
    if not valid_skill_path(spec.get("skill")):
        errs.append(f"{w}: needs the layer's `skill` (its scripts/formal.sh runs the checks)")
    for i, c in enumerate(checks):
        cw = f"{w}.checks[{i}]"
        if not isinstance(c, dict):
            errs.append(f"{cw}: must be an object")
            continue
        cid = c.get("id")
        if not isinstance(cid, str) or not LINT_ID.match(cid):
            errs.append(f"{cw}.id: lowercase letters, digits and dashes, starting with a letter")
        elif cid in seen:
            errs.append(f"{cw}.id: duplicate {cid!r}")
        else:
            seen.add(cid)
        for k in ("property", "tool", "red_pattern"):
            if not (isinstance(c.get(k), str) and c[k].strip()):
                errs.append(f"{cw}.{k}: non-empty string")
        for k in FORMAL_STR[3:]:
            if k in c and not (isinstance(c[k], str) and c[k]):
                errs.append(f"{cw}.{k}: non-empty string")
        cov = c.get("covers")
        if not (isinstance(cov, list) and cov and all(isinstance(x, str) and x for x in cov)):
            errs.append(f"{cw}.covers: non-empty list of globs")
        if not valid_skill_path(c.get("break")):
            errs.append(f"{cw}.break: patch path relative to the skill dir, without '..'")
        proof = c.get("proof", {})
        if not isinstance(proof, dict) or not all(k in ("red", "green") and isinstance(v, str)
                                                  for k, v in proof.items()):
            errs.append(f"{cw}.proof: object with string red/green")
    return errs


def formal_checks(spec):
    """The formal checks of a layer spec, or []."""
    fm = spec.get("formal") if isinstance(spec, dict) else None
    return [c for c in (fm.get("checks") if isinstance(fm, dict) else None) or [] if isinstance(c, dict)]


def effective_when(spec):
    """The layer's `when`; a formal layer without one defaults to the union of its checks' `covers`."""
    when = spec.get("when")
    if when is None:
        globs = [g for c in formal_checks(spec) for g in c.get("covers", [])]
        return {"paths": globs} if globs else "always"
    return when


def validate_lint_rules(rules, layers):
    """Problems with the optional `lint_rules` registry; empty means valid."""
    if rules is None:
        return []
    if not isinstance(rules, list):
        return ["lint_rules: must be a list"]
    errs, seen = [], set()
    for i, r in enumerate(rules):
        where = f"lint_rules[{i}]"
        if not isinstance(r, dict):
            errs.append(f"{where}: must be an object")
            continue
        rid = r.get("id")
        if not isinstance(rid, str) or not LINT_ID.match(rid):
            errs.append(f"{where}.id: lowercase letters, digits and dashes, starting with a letter")
        elif rid in seen:
            errs.append(f"{where}.id: duplicate {rid!r}")
        else:
            seen.add(rid)
        if r.get("engine") not in LINT_ENGINES:
            errs.append(f"{where}.engine: one of {', '.join(LINT_ENGINES)}")
        paths = r.get("paths", [])
        if not isinstance(paths, list) or not all(isinstance(x, str) and x for x in paths):
            errs.append(f"{where}.paths: must be a list of globs")
        for k in ("desc", "test", "match", "cases", "dir"):
            if k in r and not (isinstance(r[k], str) and r[k]):
                errs.append(f"{where}.{k}: non-empty string")
        if r.get("layer") is not None and r["layer"] not in layers:
            errs.append(f"{where}.layer: unknown layer {r['layer']!r}")
        proof = r.get("proof", {})
        if not isinstance(proof, dict) or not all(k in ("red", "green") and isinstance(v, str)
                                                  for k, v in proof.items()):
            errs.append(f"{where}.proof: object with string red/green")
    return errs


def packs_dir():
    here = os.path.dirname(os.path.abspath(__file__))
    return os.environ.get("LJS_PACKS_DIR") or os.path.join(os.path.dirname(here), "packs")


def load_packs(names):
    """Merge the named packs: pack.json data plus parsers from their parsers.py."""
    merged = {"packs": [], "finding_parsers": dict(FINDING_PARSERS), "coverage_re": dict(COVERAGE_RE)}
    for name in names:
        d = os.path.join(packs_dir(), name)
        pj = os.path.join(d, "pack.json")
        if not os.path.isfile(pj):
            die(f"pack {name!r} not found in {packs_dir()} (set LJS_PACKS_DIR?)")
        with open(pj) as f:
            pack = json.load(f)
        pack.setdefault("name", name)
        py = os.path.join(d, "parsers.py")
        if os.path.isfile(py):
            spec = importlib.util.spec_from_file_location(f"ljs_pack_{name.replace('-', '_')}", py)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            merged["finding_parsers"].update(getattr(mod, "FINDING_PARSERS", {}))
            merged["coverage_re"].update(getattr(mod, "COVERAGE_RE", {}))
        merged["packs"].append(pack)
    return merged


def pack_list(lad, key):
    """Concatenate list-valued `key` across the ladder's packs."""
    return [x for p in lad.get("_packs", {}).get("packs", []) for x in p.get(key, [])]


def fl_path(root):
    return os.path.join(root, STATE_DIR, "features.json")


def load(root):
    p = fl_path(root)
    if not os.path.isfile(p):
        die(f"no {STATE_DIR}/features.json in {root} — run `ljs init`")
    with open(p, encoding="utf-8") as f:
        text = f.read()
    data = json.loads(text)
    if isinstance(data, dict):
        bad = schema_version_error("features.json", data.get("version"), SCHEMA["features"])
        if bad:
            die(bad)
    return data


def save(root, data):
    """Atomic write via a unique temp file. Callers must hold state_lock; use update_state."""
    data["last_updated"] = today().isoformat()
    path = fl_path(root)
    fd, tmp = tempfile.mkstemp(prefix="features.json.", suffix=".tmp", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write("\n")
        os.chmod(tmp, 0o644)
        replace_retry(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def replace_retry(src, dst):
    """os.replace, retried briefly: Windows refuses while another process has dst open."""
    for i in range(10):
        try:
            return os.replace(src, dst)
        except PermissionError:
            if i == 9:
                raise
            time.sleep(0.02 * (i + 1))


def try_lock(fd):
    """One non-blocking attempt at the exclusive lock; False if someone else holds it."""
    try:
        if fcntl:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        else:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        return True
    except OSError:
        return False


def unlock(fd):
    if not fcntl and msvcrt:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)


@contextlib.contextmanager
def state_lock(root):
    """Exclusive lock on .ljs/features.lock (flock, or msvcrt on Windows); never hold it while layers run."""
    d = os.path.join(root, STATE_DIR)
    lock = os.path.join(d, "features.lock")
    ignore = os.path.join(d, ".gitignore")
    if not os.path.exists(ignore):
        with open(ignore, "a", encoding="utf-8") as f:
            f.write(".gitignore\nfeatures.lock\n*.tmp\n")
    fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o644)
    held = False
    try:
        if fcntl or msvcrt:
            deadline = time.monotonic() + LOCK_TIMEOUT
            while not (held := try_lock(fd)):
                if time.monotonic() >= deadline:
                    die(f"timed out after {LOCK_TIMEOUT}s waiting for {lock}; "
                        "another ljs process holds it")
                time.sleep(0.05)
        yield
    finally:
        try:
            if held:
                unlock(fd)
        finally:
            os.close(fd)


def update_state(root, fn):
    """Under the lock: reload features.json, apply fn(data), save. fn raising writes nothing."""
    with state_lock(root):
        data = load(root)
        result = fn(data)
        save(root, data)
        return result


def update_feature(root, fid, fn):
    """update_state for one feature: fn(feature) mutates only what the command owns."""
    return update_state(root, lambda data: fn(feature(data, fid)))


def feature(data, fid):
    for f in data.get("features", []):
        if f.get("id") == fid:
            return f
    die(f"feature {fid!r} not found")


def cache_dir(root):
    base = os.environ.get("LJS_CACHE_DIR") or os.path.expanduser("~/.cache/lj-stack")
    rid = os.path.basename(root) + "-" + hashlib.sha256(root.encode()).hexdigest()[:8]
    d = os.path.join(base, rid)
    os.makedirs(d, exist_ok=True)
    return d


EVIDENCE_KEEP = 5


def evidence_dir(root, layer, fp):
    """Per (layer, tree fingerprint) dir that survives the run, outside the tree (D-93)."""
    return os.path.join(cache_dir(root), "evidence", layer, fp[:12])


def prune_evidence(root, layer, keep_fp):
    """Keep the newest EVIDENCE_KEEP fp dirs of a layer by mtime; the current one always stays."""
    base = os.path.dirname(evidence_dir(root, layer, keep_fp))
    if not os.path.isdir(base):
        return
    cur = os.path.basename(evidence_dir(root, layer, keep_fp))
    dirs = [os.path.join(base, d) for d in os.listdir(base) if os.path.isdir(os.path.join(base, d))]
    dirs.sort(key=os.path.getmtime, reverse=True)
    keep = {os.path.join(base, cur)} | set(dirs[:EVIDENCE_KEEP])
    for d in dirs:
        if d not in keep:
            shutil.rmtree(d, ignore_errors=True)


def baseline_path(root):
    return os.path.join(cache_dir(root), "baseline.json")


def load_baseline(root):
    p = baseline_path(root)
    if not os.path.isfile(p):
        return None
    with open(p) as f:
        return json.load(f)


# ---------------------------------------------------------------- git + fingerprint

def git(root, *args):
    r = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True)
    if r.returncode != 0:
        die("git " + " ".join(args) + ": " + r.stderr.strip())
    return r.stdout


def excludes():
    return [":(exclude)" + p for p in STATE_EXCLUDES]


def fingerprint(root):
    """Hash HEAD, the working diff and untracked files under root, minus lj-stack state."""
    h = hashlib.sha256()
    h.update(git(root, "rev-parse", "HEAD").encode())
    h.update(git(root, "diff", "HEAD", "--binary", "--", ".", *excludes()).encode())
    for p in sorted(untracked(root)):
        h.update(p.encode())
        try:
            with open(os.path.join(root, p), "rb") as f:
                h.update(f.read())
        except OSError:
            pass
    return h.hexdigest()[:12]


def untracked(root):
    return git(root, "ls-files", "--others", "--exclude-standard", "--", ".", *excludes()).splitlines()


def short_sha(root):
    return git(root, "rev-parse", "--short", "HEAD").strip()


def changed_files(root, since):
    """Paths under root changed since commit `since`, including untracked ones."""
    out = git(root, "diff", "--name-only", "--relative", since, "--", ".", *excludes()).splitlines()
    out += untracked(root)
    return sorted(set(out))


def glob_re(pattern):
    """Translate a path glob (`*`, `?`, `**`) to an anchored regex."""
    i, out = 0, []
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("^" + "".join(out) + "$")


def matches_any(path, globs):
    return any(glob_re(g).match(path) for g in globs)


# ---------------------------------------------------------------- findings

def strip_path_prefix(path):
    path = re.sub(r"^file://", "", path)
    return re.sub(r"^(?:\./)+", "", path)


def relativize(found, root):
    """Make finding keys root-relative (also via realpath) with forward slashes."""
    if not root:
        return found
    prefixes = {os.path.abspath(root), os.path.realpath(root)}
    out = set()
    for key in found:
        for pre in prefixes:
            pre = pre.replace("\\", "/").rstrip("/") + "/"
            norm = key.replace("\\", "/")
            if norm.startswith(pre):
                key = norm[len(pre):]
                break
        out.add(key)
    return out


def apply_parser(parser, out, root):
    """Run a findings parser; None (output not in the expected format) is kept as None."""
    found = parser(out)
    return None if found is None else relativize(found, root)


def parse_lines(text):
    """`file:line[:col]: message` findings, with digits in the message normalized."""
    out = set()
    for line in text.splitlines():
        m = LINE_FINDING.match(ANSI.sub("", line).strip())
        if m:
            msg = re.sub(r"\d+", "N", m.group("msg")).strip()
            out.add(f"{strip_path_prefix(m.group('file'))}: {msg}")
    return out


def parse_sarif(text):
    """SARIF 2.1 results as `file: ruleId message`; the JSON may follow other output."""
    start = text.find("{")
    if start < 0:
        return set()
    try:
        doc = json.loads(text[start:])
    except ValueError:
        return set()
    out = set()
    for run in doc.get("runs", []) or []:
        for res in run.get("results", []) or []:
            msg = re.sub(r"\d+", "N", (res.get("message") or {}).get("text", "")).strip()
            locs = res.get("locations") or [{}]
            uri = ((locs[0].get("physicalLocation") or {}).get("artifactLocation") or {}).get("uri", "?")
            out.add(f"{strip_path_prefix(uri)}: {res.get('ruleId', '?')} {msg}".rstrip())
    return out


FINDING_PARSERS = {"lines": parse_lines, "sarif": parse_sarif}


def run_shell(root, cmd, log_name, extra_env=None):
    """Run cmd in root with $LJS_TMP set to a fresh dir outside the tree (D-22)."""
    tmp = tempfile.mkdtemp(prefix="ljs-run-")
    try:
        r = subprocess.run(cmd, shell=True, cwd=root, capture_output=True, text=True,
                           env={**os.environ, **(extra_env or {}), "LJS_TMP": tmp})
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    out = r.stdout + r.stderr
    log = os.path.join(cache_dir(root), log_name)
    with open(log, "w") as f:
        f.write(f"$ {cmd}\n# exit {r.returncode}\n{out}")
    return r.returncode, out, log


def coverage_of(spec, out, coverage_re=None):
    cov = spec.get("coverage")
    if not cov:
        return None
    got = (coverage_re or COVERAGE_RE)[cov["parser"]].findall(out)
    return float(got[-1]) if got else None


# ---------------------------------------------------------------- commands

def cmd_init(a):
    p = fl_path(a.root)
    if os.path.isfile(p):
        print(f"✓ {STATE_DIR}/features.json already exists")
        return 0
    with open(p, "w") as f:
        json.dump({"version": 1, "features": []}, f, indent=2)
        f.write("\n")
    print(f"✓ created {STATE_DIR}/features.json")
    return 0


def cmd_add(a):
    lad = load_ladder(a.root)
    def apply(data):
        if any(x.get("id") == a.id for x in data["features"]):
            die(f"feature {a.id!r} already exists")
        known = {x["id"] for x in data["features"]}
        missing = [d for d in a.depends if d not in known]
        if missing:
            die("unknown dependencies: " + ", ".join(missing))
        bad = [v for v in a.verify if v not in lad["layers"]]
        if bad:
            die("unknown layers in --verify: " + ", ".join(bad))
        prio = a.priority or max([x.get("priority", 0) for x in data["features"]] + [0]) + 1
        data["features"].append({
            "id": a.id, "priority": prio, "area": a.area, "dependencies": a.depends,
            "title": a.title, "user_visible_behavior": a.behavior, "status": "not_started",
            "verification": a.verify, "evidence": [], "attempts": [], "reviews": [], "roles": {},
            "notes": f"Added {today().isoformat()} via ljs add.",
        })

    update_state(a.root, apply)
    print(f"✓ {a.id} registered (not_started)")
    return 0


def cmd_start(a):
    lad = load_ladder(a.root)
    def guard(data):
        f = feature(data, a.id)
        if f.get("status") in ("passing", "superseded"):
            die(f"{a.id} is {f['status']}")
        others = [x["id"] for x in data["features"] if x.get("status") == "in_progress" and x["id"] != a.id]
        if others and lad["policy"]["single_active_feature"]:
            die("single_active_feature: already in_progress: " + ", ".join(others))
        return f

    guard(load(a.root))
    if load_baseline(a.root) is None:
        print("no baseline for this project yet, recording one before work starts")
        try:
            make_baseline(a.root, lad)
        except LjsError as e:
            print(f"⚠ baseline failed, fix it and run `ljs baseline` before changing code: {e}")
    sha = git(a.root, "rev-parse", "HEAD").strip()
    for sk in skill_dirs(lad):
        if git(a.root, "status", "--porcelain", "--", sk).strip():
            print(f"⚠ {sk} has uncommitted files: commit it (and the ladder change) first, or `ljs check` "
                  "cannot see edits to it and its layer's `when` globs fire on every run")

    def apply(data):
        f = guard(data)
        f["status"] = "in_progress"
        f.setdefault("started_at", today().isoformat())
        f.setdefault("started_ts", utc_stamp())
        f.setdefault("base_sha", sha)

    update_state(a.root, apply)
    print(f"✓ {a.id} in_progress")
    return 0


def cmd_park(a):
    def apply(f):
        if f.get("status") != "in_progress":
            die(f"{a.id} is {f.get('status')}, only in_progress features can be parked")
        f["status"] = "not_started"
        f["notes"] = (f.get("notes", "") + f" Parked {today().isoformat()}: {a.reason}").strip()

    update_feature(a.root, a.id, apply)
    print(f"✓ {a.id} parked (not_started), evidence and attempts kept")
    return 0


def cmd_supersede(a):
    def apply(data):
        f = feature(data, a.id)
        feature(data, a.by)
        if f.get("status") in ("in_progress", "passing", "superseded"):
            die(f"{a.id} is {f.get('status')}; only blocked/not_started features can be superseded")
        f["status"] = "superseded"
        f["superseded_by"] = a.by
        f["passed_at"] = today().isoformat()
        f["notes"] = (f.get("notes", "") + f" Superseded {today().isoformat()} by {a.by}: {a.reason}").strip()

    update_state(a.root, apply)
    print(f"✓ {a.id} superseded by {a.by}")
    return 0


def cmd_baseline(a):
    make_baseline(a.root, load_ladder(a.root))
    return 0


def make_baseline(root, lad):
    """Record pre-existing findings and coverage per layer; raises LjsError on a tool error."""
    base = {"sha": short_sha(root), "date": today().isoformat(), "findings": {}, "coverage": {}}
    for layer, spec in sorted(lad["layers"].items()):
        if spec.get("mode") == "no-new-findings":
            parse = lad["_packs"]["finding_parsers"][spec.get("parser", "lines")]
            found = set()
            for i, c in enumerate(spec["run"]):
                rc, out, log = run_shell(root, c, f"baseline-{layer}-{i}.log")
                got = apply_parser(parse, out, root)
                if got is None:
                    die(f"{layer} `{c}` output not parseable by {spec.get('parser', 'lines')} "
                        f"(wrong formatter?) — baseline NOT recorded (log: {log})")
                if rc != 0 and not got:
                    die(f"{layer} `{c}` exited {rc} with no parseable findings — tool error, "
                        f"baseline NOT recorded (log: {log})")
                found |= got
            base["findings"][layer] = sorted(found)
            print(f"  {layer}: {len(found)} pre-existing finding(s)")
        elif spec.get("coverage"):
            for i, c in enumerate(spec["run"]):
                _, out, _ = run_shell(root, c, f"baseline-{layer}-{i}.log")
                cov = coverage_of(spec, out, lad["_packs"]["coverage_re"])
                if cov is not None:
                    base["coverage"][layer] = cov
            print(f"  {layer}: coverage {base['coverage'].get(layer)}")
    with open(baseline_path(root), "w") as f:
        json.dump(base, f, indent=2)
    print(f"✓ baseline @ {base['sha']} → {baseline_path(root)}")
    return base


def accept_findings(root, layer, match):
    """Move current findings of `layer` whose key contains `match` into its baseline; refuse any other new ones."""
    lad = load_ladder(root)
    spec = lad["layers"].get(layer)
    if not spec or spec.get("mode") != "no-new-findings":
        die(f"layer {layer} is not a no-new-findings layer")
    base = load_baseline(root)
    if base is None:
        die("no baseline yet: run `ljs baseline` (or `ljs start`) first")
    parse = lad["_packs"]["finding_parsers"][spec.get("parser", "lines")]
    found = set()
    for i, c in enumerate(spec["run"]):
        rc, out, log = run_shell(root, c, f"accept-{layer}-{i}.log")
        got = apply_parser(parse, out, root)
        if got is None or (rc != 0 and not got):
            die(f"{layer} `{c}` gave no parseable findings (exit {rc}); nothing accepted (log: {log})")
        found |= got
    old = set(base["findings"].get(layer, []))
    new = found - old
    active = [f for f in load(root).get("features", []) if f.get("status") == "in_progress"]
    skip = set()
    if active and active[0].get("base_sha"):
        skip = set(changed_files(root, active[0]["base_sha"]))
    mine = {k for k in new if k.split(": ", 1)[0] in skip}
    cocok = {k for k in new - mine if match in k}
    other = new - mine - cocok
    if other:
        die(f"{len(other)} new finding(s) in {layer} do not match '{match}', fix them first:\n  "
            + "\n  ".join(sorted(other)[:20]))
    base["findings"][layer] = sorted(old | cocok)
    base.setdefault("accepted", []).append({"layer": layer, "rule": match, "count": len(cocok),
                                            "sha": short_sha(root), "date": today().isoformat()})
    with open(baseline_path(root), "w") as f:
        json.dump(base, f, indent=2)
    if active and cocok:
        note = f" Accepted {len(cocok)} existing finding(s) of {match} into {layer} baseline {today().isoformat()}."
        update_feature(root, active[0]["id"], lambda f: f.update(notes=(f.get("notes", "") + note).strip()))
    return sorted(cocok), sorted(mine)


def evidence_line(layer, what, result, sha, fp):
    return f"{today().isoformat()}: {layer} {what} — {result} @ {sha} tree:{fp}"


def add_evidence(f, layer, fp, lines):
    """Append lines, dropping older evidence of the same layer on the same tree."""
    def same(e):
        m = EVID_LAYER.match(e) if isinstance(e, str) else None
        return bool(m) and m.group(1) == layer and e.endswith("tree:" + fp)
    f["evidence"] = [e for e in f.get("evidence", []) if not same(e)] + lines


def judge(spec, layer, rc, out, base, packs=None, root=None):
    """Return the result string of one command; it passes iff it starts with `exit 0` or `PASS`."""
    parsers = (packs or {}).get("finding_parsers", FINDING_PARSERS)
    if spec.get("mode") == "no-new-findings":
        pname = spec.get("parser", "lines")
        found = apply_parser(parsers[pname], out, root)
        if found is None:
            return f"FAIL output not parseable by {pname} (wrong formatter?)"
        if rc != 0 and not found:
            return f"FAIL exit {rc} with no parseable findings (tool error?)"
        if base is None:
            return f"FAIL {len(found)} finding(s), no baseline — run `ljs baseline`"
        old = set(base["findings"].get(layer, []))
        new = sorted(found - old)
        if new:
            print("\n".join("  + " + n for n in new[:30]))
            return f"FAIL {len(new)} new finding(s) vs baseline {base['sha']}"
        return f"PASS 0 new findings (exit {rc}, {len(found)} pre-existing)"
    if rc != 0:
        return f"FAIL exit {rc}"
    result = "exit 0"
    cov = coverage_of(spec, out, (packs or {}).get("coverage_re"))
    if spec.get("coverage"):
        if cov is None:
            return "FAIL coverage not found in output"
        bar = spec["coverage"]["bar"]
        prev = (base or {}).get("coverage", {}).get(layer)
        floor = min(bar, prev) if prev is not None else bar
        if cov + 0.05 < floor:
            return f"FAIL coverage {cov}% < {floor}%"
        result += f", coverage {cov}%"
    return result


def reset_evidence(ev, snap=None):
    """Empty the evidence dir, or restore it from `snap`, so a rerun starts clean."""
    shutil.rmtree(ev, ignore_errors=True)
    if snap:
        shutil.copytree(snap, ev)
    else:
        os.makedirs(ev)


def snapshot_evidence(ev):
    """Copy of the evidence dir taken before a command, restored before its reruns."""
    snap = tempfile.mkdtemp(prefix="ljs-evsnap-")
    shutil.rmtree(snap)
    shutil.copytree(ev, snap)
    return snap


def run_layer(root, lad, f, layer, cmd_override=None, emit=None):
    """Run one layer for feature f; on pass hand evidence to emit (default: add to f). True if passed."""
    emit = emit or (lambda lay, fp_, lines_: add_evidence(f, lay, fp_, lines_))
    spec = lad["layers"].get(layer)
    if spec is None and not cmd_override:
        die(f"no layer {layer} in {STATE_DIR}/ladder.json — add it or pass --cmd")
    spec = dict(spec or {})
    fp, sha = fingerprint(root), short_sha(root)

    when = effective_when(spec)
    if when != "always" and not cmd_override:
        since = f.get("base_sha") or "HEAD"
        globs = list(when["paths"])
        if valid_skill_path(spec.get("skill")):
            globs.append(os.path.normpath(spec["skill"]) + "/**")
        hit = [p for p in changed_files(root, since) if matches_any(p, globs)]
        if not hit:
            line = evidence_line(layer, "skipped:no-matching-paths", "PASS skipped", sha, fp)
            emit(layer, fp, [line])
            print(f"✓ {layer} skipped: no changed path matches {when['paths']}")
            return True

    cmds = [cmd_override] if cmd_override else spec["run"]
    retries = spec.get("flaky_retries", 2 if layer.startswith("B") else 0)
    base = load_baseline(root)
    before = set(untracked(root))
    ok_all, lines = True, []
    name = None if cmd_override else spec.get("name")
    ev = evidence_dir(root, layer, fp)
    reset_evidence(ev)
    env = {"LJS_EVIDENCE": ev}
    for i, c in enumerate(cmds):
        for old in glob.glob(os.path.join(cache_dir(root), glob.escape(f"{f['id']}-{layer}-{i}-rerun") + "*.log")):
            os.remove(old)
        label = (f"{name}[{i}]" if len(cmds) > 1 else name) if name else c
        snap = snapshot_evidence(ev) if retries and i else None
        try:
            rc, out, log = run_shell(root, c, f"{f['id']}-{layer}-{i}.log", env)
            result = judge(spec, layer, rc, out, base, lad.get("_packs"), root)
            if not result.startswith(("exit 0", "PASS")) and rc != 0 and retries:
                reruns = []
                for k in range(1, retries + 1):
                    reset_evidence(ev, snap)
                    reruns.append(run_shell(root, c, f"{f['id']}-{layer}-{i}-rerun{k}.log", env)[0])
                    if reruns[-1] == 0:
                        break
                if reruns[-1] == 0:
                    result = f"FLAKY exit {rc} then {reruns}"
        finally:
            if snap:
                shutil.rmtree(snap, ignore_errors=True)
        passed = result.startswith(("exit 0", "PASS"))
        ok_all &= passed
        print(f"{'✓' if passed else '✗'} {layer} {label} — {result}  (log: {log})")
        if passed:
            lines.append(evidence_line(layer, label, result, sha, fp))
        elif result.startswith("FLAKY"):
            print("  → record it: `ljs attempt ...` then `ljs outcome <id> flaky`; flaky does not use budget")
    if ok_all and fingerprint(root) != fp:
        touched = sorted(set(untracked(root)) - before)
        print(f"✗ {layer} changed the tree while running, so its evidence would be stale at once. "
              "Ignore build/test outputs in .gitignore" + (": " + ", ".join(touched[:10]) if touched else ""))
        return False
    if ok_all and spec.get("skill") and not cmd_override and not os.listdir(ev):
        print(f"✗ {layer} no evidence: cleanup removed it or the skill never wrote it ({ev})")
        return False
    prune_evidence(root, layer, fp)
    if ok_all:
        emit(layer, fp, lines)
    return ok_all


def evidence_sink(root, fid):
    """emit callback that writes evidence under the lock, re-reading state at that moment."""
    return lambda layer, fp, lines: update_feature(root, fid, lambda f: add_evidence(f, layer, fp, lines))


def cmd_run(a):
    lad = load_ladder(a.root)
    data = load(a.root)
    f = feature(data, a.id)
    if f.get("status") != "in_progress":
        die(f"{a.id} is {f.get('status', 'not_started')}: `ljs run` records evidence on the feature, so it needs "
            "an in_progress one. To prove a new layer, run its command directly (and `ljs doctor`)")
    ok = run_layer(a.root, lad, f, a.layer, a.cmd, evidence_sink(a.root, a.id))
    if ok:
        print("✓ evidence recorded")
    return 0 if ok else 1


def layer_applies(spec, f):
    """False when the layer was added (`since`) after the feature started, or the feature predates timestamps."""
    since = (spec or {}).get("since")
    if not since or f.get("status", "not_started") == "not_started":
        return True
    return (f.get("started_ts") or "") >= since


def layers_for(lad, f):
    """Layers a feature must pass: its own `verification`, else default_verify minus layers added after it started."""
    ls = [v for v in f.get("verification", []) if isinstance(v, str) and LAYER_RE.match(v)]
    if ls:
        return ls
    dv = lad.get("default_verify") or sorted(lad["layers"])
    return [x for x in dv if layer_applies(lad["layers"].get(x), f)]


def cmd_verify(a):
    lad = load_ladder(a.root)
    data = load(a.root)
    f = feature(data, a.id)
    for layer in sorted(layers_for(lad, f), key=lambda x: ("SBA".index(x[0]), x)):
        ok = run_layer(a.root, lad, f, layer, emit=evidence_sink(a.root, a.id))
        if not ok:
            print(f"✗ stopped at {layer} (fail-fast)")
            return 1
    print("✓ all layers passed on this tree")
    return 0


def attempts_of(f):
    v = f.get("attempts", [])
    return v if isinstance(v, list) else []


def cmd_attempt(a):
    lad = load_ladder(a.root)
    limit = lad["policy"]["max_attempts"]

    def apply(f):
        atts = f.setdefault("attempts", [])
        if not isinstance(atts, list):
            die(f"{a.id}: non-list 'attempts' ({atts!r}); not rewriting legacy data")
        if atts and atts[-1].get("outcome") == "pending":
            die("previous attempt still pending — close it with `ljs outcome` first")
        same = [x for x in atts if x.get("layer") == a.layer and x.get("outcome") != "flaky"]
        key = a.what_changed.strip().lower()
        if any((x.get("what_changed") or "").strip().lower() == key for x in same):
            die("same hypothesis already tried at this layer — change the approach or block")
        if len(same) >= limit:
            die(f"budget exhausted ({limit} attempts at {a.layer}) — use `ljs block --route budget-exhausted`")
        rec = {
            "iteration": len(same) + 1, "layer": a.layer, "at": now(),
            "what_failed": a.what_failed, "why": a.why, "what_changed": a.what_changed,
            "outcome": "pending",
        }
        if a.justification:
            rec["justification"] = a.justification
        atts.append(rec)
        return rec

    rec = update_feature(a.root, a.id, apply)
    print(f"✓ attempt {rec['iteration']}/{limit} at {a.layer} recorded")
    return 0


def cmd_outcome(a):
    def apply(f):
        atts = attempts_of(f)
        if not atts or atts[-1].get("outcome") != "pending":
            die("no pending attempt")
        atts[-1]["outcome"] = a.outcome

    update_feature(a.root, a.id, apply)
    print(f"✓ attempt closed: {a.outcome}")
    return 0


def cmd_block(a):
    def apply(f):
        for x in attempts_of(f):
            if x.get("outcome") == "pending":
                x["outcome"] = "failed"
        f["status"] = "blocked"
        f["blocker"] = {
            "what_failed": a.what_failed, "why": a.why, "what_was_tried": a.tried,
            "next_hypothesis": a.next, "route": a.route, "at": today().isoformat(),
        }

    update_feature(a.root, a.id, apply)
    print(f"✓ {a.id} blocked → {a.route}")
    return 0


def cmd_role(a):
    lad = load_ladder(a.root)
    if a.role not in lad["policy"]["required_reviews"]:
        die(f"unknown role {a.role!r}; policy.required_reviews is {lad['policy']['required_reviews']}")
    fp = fingerprint(a.root)
    update_feature(a.root, a.id, lambda f: f.setdefault("roles", {}).__setitem__(a.role, {"tree": fp, "at": now()}))
    print(f"✓ {a.role} started on tree {fp}; any edit before `ljs review` voids the review")
    return 0


def cmd_review(a):
    lad = load_ladder(a.root)
    if a.by not in lad["policy"]["required_reviews"]:
        die(f"unknown role {a.by!r}; policy.required_reviews is {lad['policy']['required_reviews']}")
    fp, sha = fingerprint(a.root), short_sha(a.root)

    def apply(f):
        started = f.get("roles", {}).get(a.by)
        if not started:
            die(f"no `ljs role start {a.id} {a.by}` on record — start the role before reviewing")
        if started["tree"] != fp:
            die(f"tree changed while {a.by} was running ({started['tree']} → {fp}); "
                f"a {a.by} must not edit code — restart the role on the current tree")
        f.setdefault("reviews", []).append({
            "by": a.by, "verdict": a.verdict, "at": now(), "sha": sha,
            "tree": fp, "role_tree": started["tree"], "notes": a.notes or "",
        })
        f["roles"].pop(a.by, None)

    update_feature(a.root, a.id, apply)
    print(f"✓ {a.by} {a.verdict} recorded")
    return 0


def pass_problems(lad, f, fp):
    problems = []
    fresh = {m.group(1) for e in f.get("evidence", []) if isinstance(e, str) and e.endswith("tree:" + fp)
             for m in [EVID_LAYER.match(e)] if m}
    missing = [l for l in layers_for(lad, f) if l not in fresh]
    if missing:
        problems.append(f"no evidence on current tree ({fp}) for: {', '.join(missing)}")
    for who in lad["policy"]["required_reviews"]:
        rs = [r for r in f.get("reviews", []) if r.get("by") == who]
        if not rs or rs[-1].get("verdict") != "approve":
            problems.append(f"{who} approval missing")
        elif rs[-1].get("tree") != fp:
            problems.append(f"{who} approved an older tree ({rs[-1].get('tree')}) — re-review")
        elif rs[-1].get("role_tree") != fp:
            problems.append(f"tree changed while {who} was running — re-review")
    if any(x.get("outcome") == "pending" for x in attempts_of(f)):
        problems.append("pending attempt open")
    return problems


def cmd_pass(a):
    lad = load_ladder(a.root)
    import ljs_check

    def apply(data):
        f = feature(data, a.id)
        problems = pass_problems(lad, f, fingerprint(a.root))
        violations, _ = ljs_check.run(a.root, lad, data, a.id)
        problems += ["ljs check: " + v for v in violations]
        if problems:
            die(f"{a.id} cannot pass:\n  - " + "\n  - ".join(problems))
        f["status"] = "passing"
        f["passed_at"] = today().isoformat()
        f.pop("blocker", None)

    update_state(a.root, apply)
    print(f"✓ {a.id} passing")
    return 0


def cmd_check(a):
    import ljs_check
    lad = load_ladder(a.root)
    data = load(a.root)
    if a.id:
        feature(data, a.id)
    violations, warnings = ljs_check.run(a.root, lad, data, a.id)
    for w in warnings:
        print("⚠ " + w)
    for v in violations:
        print("✗ " + v)
    print(f"ljs check: {'FAIL' if violations else 'PASS'} ({len(violations)} violation(s), "
          f"{len(warnings)} warning(s))")
    return 1 if violations else 0


def _last_date(f):
    if f.get("passed_at"):
        return dt.date.fromisoformat(f["passed_at"])
    ds = [dt.date.fromisoformat(m.group(1)) for e in f.get("evidence", []) if isinstance(e, str)
          for m in [DATE_PREFIX.match(e)] if m]
    return max(ds) if ds else None


def _quarter(d):
    return f"{d.year}-Q{(d.month - 1) // 3 + 1}"


def cmd_archive(a):
    def apply(data):
        feats = data.get("features", [])
        cutoff = today() - dt.timedelta(days=a.keep_days)
        open_deps = {d for f in feats if f.get("status") not in ("passing", "superseded")
                     for d in f.get("dependencies", []) or []}
        keep, moved = [], {}
        for f in feats:
            d = _last_date(f)
            if f.get("status") in ("passing", "superseded") and d and d < cutoff and f.get("id") not in open_deps:
                moved.setdefault(_quarter(d), []).append(f)
            else:
                keep.append(f)
        n = sum(len(v) for v in moved.values())
        if n and not a.dry_run:
            adir = os.path.join(a.root, STATE_DIR, "archive")
            os.makedirs(adir, exist_ok=True)
            for q, items in moved.items():
                p = os.path.join(adir, f"features-{q}.json")
                old = {"archived": []}
                if os.path.isfile(p):
                    with open(p) as fh:
                        old = json.load(fh)
                have = {x.get("id") for x in old["archived"]}
                old["archived"].extend(x for x in items if x.get("id") not in have)
                with open(p, "w") as fh:
                    json.dump(old, fh, indent=2, ensure_ascii=False)
                    fh.write("\n")
            data["features"] = keep
            data["archived_summary"] = sorted(set(data.get("archived_summary", [])) | {
                f"{x['id']}: {x.get('status')} — {STATE_DIR}/archive/features-{q}.json"
                for q, items in moved.items() for x in items})
        return n, cutoff

    if a.dry_run:
        n, cutoff = apply(load(a.root))
    else:
        n, cutoff = update_state(a.root, apply)
    print(f"{'would archive' if a.dry_run else 'archived'} {n} feature(s) (cutoff {cutoff})")
    return 0


def cmd_context(a):
    lad = load_ladder(a.root)
    data = load(a.root)
    f = feature(data, a.id)
    byid = {x.get("id"): x for x in data["features"]}
    counts = {}
    for x in data["features"]:
        counts[x.get("status")] = counts.get(x.get("status"), 0) + 1
    fp = fingerprint(a.root)
    view = {k: v for k, v in f.items() if k not in ("evidence", "attempts", "reviews")}
    view["layers"] = layers_for(lad, f)
    view["evidence_on_current_tree"] = [e for e in f.get("evidence", []) if str(e).endswith("tree:" + fp)]
    view["evidence_older"] = len(f.get("evidence", [])) - len(view["evidence_on_current_tree"])
    view["attempts_recent"] = attempts_of(f)[-4:]
    view["reviews_latest"] = {r["by"]: r for r in f.get("reviews", [])}
    view["deps"] = {d: byid.get(d, {}).get("status", "archived/unknown") for d in f.get("dependencies", [])}
    view["pass_problems"] = pass_problems(lad, f, fp)
    print(json.dumps({"root": a.root, "tree": fp, "sha": short_sha(a.root), "feature_counts": counts,
                      "in_progress": [x["id"] for x in data["features"] if x.get("status") == "in_progress"],
                      "policy": lad["policy"], "feature": view}, indent=2, ensure_ascii=False))
    return 0


# ---------------------------------------------------------------- cli

def build_parser():
    p = argparse.ArgumentParser(prog="ljs", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", action="version", version=f"lj-stack {plugin_version() or '(unknown)'}")
    p.add_argument("--repo", default=os.getcwd(), help="any path inside the project (default: cwd)")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init").set_defaults(fn=cmd_init)
    s = sub.add_parser("add")
    s.add_argument("id")
    s.add_argument("--title", required=True)
    s.add_argument("--behavior", required=True)
    s.add_argument("--verify", action="append", default=[])
    s.add_argument("--area", default="general")
    s.add_argument("--priority", type=int)
    s.add_argument("--depends", nargs="*", default=[])
    s.set_defaults(fn=cmd_add)
    s = sub.add_parser("start")
    s.add_argument("id")
    s.set_defaults(fn=cmd_start)
    s = sub.add_parser("park")
    s.add_argument("id")
    s.add_argument("--reason", required=True)
    s.set_defaults(fn=cmd_park)
    s = sub.add_parser("supersede")
    s.add_argument("id")
    s.add_argument("--by", required=True)
    s.add_argument("--reason", required=True)
    s.set_defaults(fn=cmd_supersede)
    sub.add_parser("baseline").set_defaults(fn=cmd_baseline)
    s = sub.add_parser("run")
    s.add_argument("id")
    s.add_argument("layer")
    s.add_argument("--cmd")
    s.set_defaults(fn=cmd_run)
    s = sub.add_parser("verify")
    s.add_argument("id")
    s.set_defaults(fn=cmd_verify)
    s = sub.add_parser("attempt")
    s.add_argument("id")
    s.add_argument("layer")
    s.add_argument("--what-failed", required=True)
    s.add_argument("--why", required=True)
    s.add_argument("--what-changed", required=True)
    s.add_argument("--justification")
    s.set_defaults(fn=cmd_attempt)
    s = sub.add_parser("outcome")
    s.add_argument("id")
    s.add_argument("outcome", choices=["fixed", "failed", "flaky"])
    s.set_defaults(fn=cmd_outcome)
    s = sub.add_parser("block")
    s.add_argument("id")
    for k in ("--what-failed", "--why", "--tried", "--next"):
        s.add_argument(k, required=True)
    s.add_argument("--route", required=True, choices=ROUTES)
    s.set_defaults(fn=cmd_block)
    s = sub.add_parser("role")
    s.add_argument("action", choices=["start"])
    s.add_argument("id")
    s.add_argument("role")
    s.set_defaults(fn=cmd_role)
    s = sub.add_parser("review")
    s.add_argument("id")
    s.add_argument("--by", required=True)
    s.add_argument("--verdict", required=True, choices=["approve", "changes"])
    s.add_argument("--notes")
    s.set_defaults(fn=cmd_review)
    s = sub.add_parser("pass")
    s.add_argument("id")
    s.set_defaults(fn=cmd_pass)
    s = sub.add_parser("check")
    s.add_argument("id", nargs="?")
    s.set_defaults(fn=cmd_check)
    s = sub.add_parser("archive")
    s.add_argument("--keep-days", type=int, default=14)
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(fn=cmd_archive)
    s = sub.add_parser("context")
    s.add_argument("id")
    s.set_defaults(fn=cmd_context)
    import ljs_doctor
    import ljs_formal
    import ljs_lint
    import ljs_migrate
    import ljs_models
    import ljs_setup
    ljs_migrate.add_parser(sub)
    ljs_setup.add_parser(sub)
    ljs_models.add_parser(sub)
    ljs_doctor.add_parser(sub)
    ljs_lint.add_parser(sub)
    ljs_formal.add_parser(sub)
    return p


NO_LADDER_CMDS = ("setup", "models", "doctor")


def main(argv=None):
    import ljs_models
    a = build_parser().parse_args(argv)
    try:
        if a.cmd in NO_LADDER_CMDS:
            a.root = os.path.abspath(a.repo)
            if a.cmd == "doctor" and not os.path.isfile(os.path.join(a.root, STATE_DIR, "ladder.json")):
                try:
                    a.root = find_root(a.repo)
                except LjsError:
                    pass
        else:
            a.root = find_root(a.repo)
        return a.fn(a)
    except (LjsError, ljs_models.ModelsError) as e:
        print("✗ " + str(e), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.modules.setdefault("ljs", sys.modules[__name__])
    sys.exit(main())
