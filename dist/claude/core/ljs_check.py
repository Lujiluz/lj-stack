"""`ljs check`: integrity of features.json plus rules on the diff since the feature's base.

Always on: features integrity and weakening (deleted/emptied tests, added skips,
touched gate files). Opt-in through ladder `checks`: comments, toplevel, pin.
A weakening hit turns into a warning when an attempt's justification names the path.
"""
import json
import os
import re
import subprocess

import ljs
import ljs_formal

MISSING = object()
ADDED_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def run(root, lad, data, fid=None):
    """Return (violations, warnings) for the project, scoped to feature fid if given."""
    v, w = check_features(lad, data)
    w += ljs_formal.stale_warnings(root, lad)
    f = pick_feature(data, fid)
    base, why = diff_base(root, f)
    if base is None:
        w.append(f"diff rules skipped: {why}")
        return v, w
    ctx = Ctx(root, lad, f, base)
    rules = [check_weakening] + [RULES[c] for c in lad.get("checks", []) if c in RULES]
    for rule in rules:
        rv, rw = rule(ctx)
        v += rv
        w += rw
    return v, w


# ---------------------------------------------------------------- features

def check_features(lad, data):
    v, w = [], []
    feats = data.get("features", [])
    active = [f["id"] for f in feats if f.get("status") == "in_progress"]
    if len(active) > 1 and lad["policy"]["single_active_feature"]:
        v.append("single_active_feature: in_progress: " + ", ".join(active))
    limit = lad["policy"]["max_attempts"]
    for f in feats:
        fid, st = f.get("id"), f.get("status")
        if st == "passing":
            have = {m.group(1) for e in f.get("evidence", []) if isinstance(e, str)
                    for m in [ljs.EVID_LAYER.match(e)] if m}
            missing = [l for l in ljs.layers_for(lad, f) if l not in have]
            if missing:
                v.append(f"{fid}: passing without evidence for {', '.join(missing)}")
        if st == "blocked":
            b = f.get("blocker")
            if not isinstance(b, dict):
                v.append(f"{fid}: blocked without a blocker record")
            elif b.get("route") not in ljs.ROUTES:
                v.append(f"{fid}: blocker route {b.get('route')!r} not in {', '.join(ljs.ROUTES)}")
        per_layer, seen = {}, set()
        for x in ljs.attempts_of(f):
            if x.get("outcome") == "flaky":
                continue
            layer = x.get("layer")
            per_layer[layer] = per_layer.get(layer, 0) + 1
            key = (layer, (x.get("what_changed") or "").strip().lower())
            if key in seen:
                v.append(f"{fid}: repeated hypothesis at {layer}: {key[1]!r}")
            seen.add(key)
        for layer, n in sorted(per_layer.items(), key=lambda kv: str(kv[0])):
            if n > limit:
                v.append(f"{fid}: {n} attempts at {layer} exceed max_attempts {limit}")
        atts = ljs.attempts_of(f)
        if atts and atts[-1].get("outcome") == "pending" and st != "in_progress":
            w.append(f"{fid}: pending attempt left open while {st}")
    return v, w


def pick_feature(data, fid):
    if fid:
        return ljs.feature(data, fid)
    active = [f for f in data.get("features", []) if f.get("status") == "in_progress"]
    return active[0] if len(active) == 1 else None


# ---------------------------------------------------------------- diff plumbing

def git_ok(root, *args):
    r = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else None


def diff_base(root, f):
    """The commit diff rules compare against, or (None, reason)."""
    if f and f.get("base_sha") and git_ok(root, "cat-file", "-e", f["base_sha"] + "^{commit}") is not None:
        return f["base_sha"], ""
    for ref in ("origin/HEAD", "origin/main", "origin/master", "main", "master"):
        mb = git_ok(root, "merge-base", "HEAD", ref)
        if mb:
            return mb.strip(), ""
    return None, "no feature base_sha and no merge-base with a default branch"


class Ctx:
    def __init__(self, root, lad, f, base):
        self.root, self.lad, self.f, self.base = root, lad, f, base
        self.packs = lad.get("_packs", {}).get("packs", [])
        out = ljs.git(root, "diff", "--name-status", "--no-renames", "--relative", base,
                      "--", ".", *ljs.excludes())
        self.changes = {}
        for line in out.splitlines():
            st, _, path = line.partition("\t")
            self.changes[path] = st[:1]
        for p in ljs.untracked(root):
            self.changes[p] = "A"
        self.justified = [x["justification"] for x in ljs.attempts_of(f or {})
                          if isinstance(x.get("justification"), str)]

    def is_justified(self, path):
        name = os.path.basename(path)
        return any(path in j or name in j for j in self.justified)

    def old_text(self, path):
        return git_ok(self.root, "show", f"{self.base}:./{path}") or ""

    def new_text(self, path):
        try:
            with open(os.path.join(self.root, path), encoding="utf-8", errors="replace") as fh:
                return fh.read()
        except OSError:
            return ""

    def added_lines(self, path):
        """1-based line numbers added since base (all lines for a new file)."""
        if self.changes.get(path) == "A":
            return set(range(1, self.new_text(path).count("\n") + 2))
        out = git_ok(self.root, "diff", "-U0", "--no-color", "--relative", self.base, "--", path) or ""
        got = set()
        for line in out.splitlines():
            m = ADDED_HUNK.match(line)
            if m:
                start, n = int(m.group(1)), int(m.group(2) if m.group(2) is not None else 1)
                got.update(range(start, start + n))
        return got

    def generated(self, path):
        head = "\n".join(self.new_text(path).splitlines()[:10])
        return any(p.get("generated_marker") and re.search(p["generated_marker"], head, re.M)
                   for p in self.packs)


def split(ctx, v, w, path, msg):
    """Route a weakening hit to warnings when an attempt justifies the path."""
    if ctx.is_justified(path):
        w.append(f"{msg} (justified)")
    else:
        v.append(msg)


# ---------------------------------------------------------------- rules

def dotted(obj, key):
    """Value at a dotted key path, or the MISSING sentinel."""
    for part in key.split("."):
        if not isinstance(obj, dict) or part not in obj:
            return MISSING
        obj = obj[part]
    return obj


def check_gate_keys(ctx, gk, v, w):
    """Compare chosen JSON keys of one file against base; a new key only warns."""
    path = gk["file"]
    if ctx.changes[path] == "D":
        split(ctx, v, w, path, f"weakening: gate file {path} deleted")
        return
    try:
        new = json.loads(ctx.new_text(path))
        old = json.loads(ctx.old_text(path)) if ctx.changes[path] != "A" else {}
    except ValueError:
        split(ctx, v, w, path, f"weakening: {path} is not valid JSON")
        return
    for key in gk["keys"]:
        a, b = dotted(old, key), dotted(new, key)
        if a == b:
            continue
        if a is MISSING:
            w.append(f"weakening: {path} adds {key}")
        else:
            split(ctx, v, w, path, f"weakening: {path} changes {key}")


def check_suppress(ctx, rules, v, w):
    """Flag files where a suppression pattern appears more often than at base."""
    for rule in rules:
        rx = re.compile(rule["pattern"])
        for path, st in sorted(ctx.changes.items()):
            if st == "D" or not ljs.matches_any(path, rule["globs"]):
                continue
            more = len(rx.findall(ctx.new_text(path))) - (len(rx.findall(ctx.old_text(path))) if st == "M" else 0)
            if more <= 0:
                continue
            msg = f"weakening: {path} adds {rule['what']}"
            if rule.get("level") == "warn":
                w.append(msg)
            else:
                split(ctx, v, w, path, msg)


BOOKKEEPING = ("proof", "sync_commit", "sync_hash")


def strip_bookkeeping(text):
    """Parsed ladder JSON without formal check proof and sync fields, or None when it is not valid."""
    try:
        lad = json.loads(text)
        for spec in (lad.get("layers") or {}).values():
            for c in ((spec.get("formal") or {}).get("checks") or []):
                for k in BOOKKEEPING:
                    c.pop(k, None)
        return lad
    except (ValueError, AttributeError, TypeError):
        return None


def bookkeeping_only(ctx, path):
    """True when ladder.json differs from the base only in formal proof and sync fields."""
    old, new = strip_bookkeeping(ctx.old_text(path)), strip_bookkeeping(ctx.new_text(path))
    return old is not None and old == new


def check_weakening(ctx):
    v, w = [], []
    gates = [ljs.STATE_DIR + "/ladder.json", ljs.STATE_DIR + "/lint/**"] \
        + [g for p in ctx.packs for g in p.get("gate_files", [])] \
        + [g for r in ctx.lad.get("lint_rules", []) for g in r.get("paths", [])] \
        + [d + "/**" for d in ljs.skill_dirs(ctx.lad)]
    for path, st in sorted(ctx.changes.items()):
        if st in ("M", "D") and ljs.matches_any(path, gates):
            if st == "M" and path == ljs.STATE_DIR + "/ladder.json" and bookkeeping_only(ctx, path):
                continue
            split(ctx, v, w, path, f"weakening: gate file {path} {'deleted' if st == 'D' else 'modified'}")
    for p in ctx.packs:
        for gk in p.get("gate_keys", []):
            if gk["file"] in ctx.changes:
                check_gate_keys(ctx, gk, v, w)
        wk = p.get("weakening")
        if not wk:
            continue
        for path, st in sorted(ctx.changes.items()):
            if ljs.matches_any(path, wk.get("warn_files", [])):
                w.append(f"weakening: {path} changed (review it)")
        check_suppress(ctx, wk.get("suppress", []), v, w)
        skip = re.compile(wk["skip"]) if wk.get("skip") else None
        func = re.compile(wk["test_func"], re.M) if wk.get("test_func") else None
        asrt = re.compile(wk["assertion"]) if wk.get("assertion") else None
        for path, st in sorted(ctx.changes.items()):
            if not ljs.matches_any(path, wk.get("test_globs", [])):
                continue
            if st == "D":
                split(ctx, v, w, path, f"weakening: test file {path} deleted")
                continue
            old, new = ctx.old_text(path), ctx.new_text(path)
            if func:
                gone = sorted(set(func.findall(old)) - set(func.findall(new)))
                if gone:
                    split(ctx, v, w, path, f"weakening: {path} removed {', '.join(gone)}")
            if skip and len(skip.findall(new)) > len(skip.findall(old)):
                split(ctx, v, w, path, f"weakening: {path} adds a test skip")
            if asrt and st == "M" and len(asrt.findall(new)) < len(asrt.findall(old)):
                w.append(f"weakening: {path} has fewer assertions "
                         f"({len(asrt.findall(old))} → {len(asrt.findall(new))})")
    return v, w


def check_comments(ctx):
    v = []
    for p in ctx.packs:
        c = p.get("comments")
        if not c:
            continue
        decl, pkg = re.compile(c["decl"]), re.compile(c["package"])
        prefix, dirs, mx = c.get("prefix", "//"), tuple(c.get("directives", [])), c.get("doc_max", 4)
        for path, st in sorted(ctx.changes.items()):
            if st == "D" or not ljs.matches_any(path, c.get("globs", [])) \
                    or ljs.matches_any(path, c.get("exclude", [])) or ctx.generated(path):
                continue
            added = ctx.added_lines(path)
            lines = ctx.new_text(path).splitlines()
            i = 0
            while i < len(lines):
                if not is_comment(lines[i], prefix, dirs):
                    i += 1
                    continue
                j = i
                while j < len(lines) and is_comment(lines[j], prefix, dirs):
                    j += 1
                touched = any(n in added for n in range(i + 1, j + 1))
                nxt = lines[j] if j < len(lines) else ""
                if touched and pkg.match(nxt):
                    v.append(f"comments: {path}:{i + 1} comment above the package line")
                elif touched and j - i > mx and (m := decl.match(nxt)):
                    v.append(f"comments: {path}:{i + 1} doc comment on {m.group(1) or 'decl'} "
                             f"is {j - i} lines (max {mx})")
                i = j
    return v, []


def is_comment(line, prefix, directives):
    return line.startswith(prefix) and not line.startswith(directives)


def check_toplevel(ctx):
    v, w = [], []
    prefix = (git_ok(ctx.root, "rev-parse", "--show-prefix") or "").strip()
    tree = f"{ctx.base}:{prefix}" if prefix else ctx.base
    existing = set((git_ok(ctx.root, "ls-tree", "-d", "--name-only", tree) or "").splitlines())
    new = sorted({p.split("/", 1)[0] for p, st in ctx.changes.items()
                  if st == "A" and "/" in p} - existing)
    for d in new:
        split(ctx, v, w, d, f"toplevel: new top-level directory {d}/")
    return v, w


def check_pin(ctx):
    v = []
    for p in ctx.packs:
        for rule in p.get("pin", []):
            rx = re.compile(rule["forbid"])
            for n, line in enumerate(ctx.new_text(rule["file"]).splitlines(), 1):
                if rx.search(line):
                    v.append(f"pin: {rule['file']}:{n} {line.strip()!r}: {rule.get('why', 'forbidden')}")
    return v, []


RULES = {"comments": check_comments, "toplevel": check_toplevel, "pin": check_pin}
