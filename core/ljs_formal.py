"""`ljs formal status|register|prove|stamp`: registry, sync hash and failure proof of formal checks."""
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
import ljs_lint

PROVE_TIMEOUT = 900


def tree_files(root):
    """Tracked and untracked (not ignored) files under root that exist on disk."""
    out = ljs.git(root, "ls-files", "-co", "--exclude-standard").splitlines()
    return sorted(p for p in set(out) if os.path.isfile(os.path.join(root, p)))


def sync_hash(root, covers):
    """sha256 over sorted (path, content sha256) of the files matching `covers`."""
    h = hashlib.sha256()
    for p in tree_files(root):
        if ljs.matches_any(p, covers):
            with open(os.path.join(root, p), "rb") as f:
                h.update(p.encode() + b"\0" + hashlib.sha256(f.read()).hexdigest().encode() + b"\n")
    return "sha256:" + h.hexdigest()


def all_checks(lad):
    """(layer, spec, check) for every formal check, ordered by layer."""
    return [(layer, spec, c) for layer, spec in sorted(lad["layers"].items()) for c in ljs.formal_checks(spec)]


def stale_reason(root, c):
    """Why a check is out of sync with its covered files, or None when in sync."""
    if not c.get("sync_hash"):
        return "never synced"
    if sync_hash(root, c["covers"]) != c["sync_hash"]:
        return f"covered files changed since sync {c.get('sync_commit') or '?'}"
    return None


def stale_warnings(root, lad):
    """One `ljs check` warning per stale check."""
    out = []
    for layer, _, c in all_checks(lad):
        why = stale_reason(root, c)
        if why:
            out.append(f"formal {layer}/{c['id']} is stale: {why}; run maintain-formal-verification-ladder")
    return out


def find_check(lad, layer, cid):
    spec = lad["layers"].get(layer)
    if spec is None:
        ljs.die(f"no layer {layer}")
    for c in ljs.formal_checks(spec):
        if c["id"] == cid:
            return spec, c
    ljs.die(f"no formal check '{cid}' in layer {layer} (see `ljs formal status`)")


def proof_state(c):
    p = c.get("proof") or {}
    return "green" if p.get("green") and p.get("red") else "red-only" if p.get("red") else "none"


def cmd_status(a):
    lad = ljs_lint.read_ladder(a.root)
    rows = []
    for layer, _, c in all_checks(lad):
        why = stale_reason(a.root, c)
        rows.append({"layer": layer, "id": c["id"], "tool": c["tool"], "covers": c["covers"],
                     "sync": c.get("sync_commit"), "stale": why, "proof": proof_state(c)})
    if a.json:
        print(json.dumps(rows, indent=2))
    elif not rows:
        print("no formal checks registered")
    for r in rows if not a.json else []:
        print(f"  {r['layer']}/{r['id']:<24} {r['tool']:<8} sync={r['sync'] or '-':<8} "
              f"{'STALE: ' + r['stale'] if r['stale'] else 'in sync':<48} proof={r['proof']}")
    return 0


def cmd_register(a):
    try:
        raw = sys.stdin.read() if a.src == "-" else open(a.src).read()
        new = json.loads(raw)
    except (OSError, ValueError) as e:
        ljs.die(f"--from {a.src}: {e}")
    if not isinstance(new, dict) or not isinstance(new.get("covers"), list):
        ljs.die("--from: expected one check object with id, property, tool, covers, break, red_pattern")
    lad = ljs_lint.read_ladder(a.root)
    spec = lad["layers"].get(a.layer)
    if spec is None:
        ljs.die(f"no layer {a.layer}")
    checks = spec.setdefault("formal", {}).setdefault("checks", [])
    old = next((c for c in checks if c.get("id") == new.get("id")), None)
    new.pop("proof", None)
    if old:
        for k in ("sync_commit", "sync_hash"):
            if old.get(k) and k not in new:
                new[k] = old[k]
        checks[checks.index(old)] = new
    else:
        new.setdefault("sync_commit", ljs.short_sha(a.root))
        new.setdefault("sync_hash", sync_hash(a.root, new["covers"]))
        checks.append(new)
    ljs_lint.write_ladder(a.root, lad)
    print(f"✓ {'updated' if old else 'registered'} {a.layer}/{new.get('id')}; "
          f"run `ljs formal prove {a.layer} {new.get('id')}` to record red and green proof")
    return 0


def copy_tree(root, dest):
    for p in tree_files(root):
        out = os.path.join(dest, p)
        os.makedirs(os.path.dirname(out), exist_ok=True)
        shutil.copy2(os.path.join(root, p), out)


def run_formal(cwd, skill, cid, tmp):
    """(rc, output) of the skill's formal.sh for one check, with fresh $LJS_EVIDENCE and $LJS_TMP under tmp."""
    ev, scratch = os.path.join(tmp, "evidence"), os.path.join(tmp, "tmp")
    os.makedirs(ev, exist_ok=True)
    os.makedirs(scratch, exist_ok=True)
    script = os.path.join(os.path.normpath(skill), "scripts", "formal.sh")
    try:
        p = subprocess.run(f"{shlex.quote('./' + script)} {shlex.quote(cid)}", shell=True, cwd=cwd,
                           capture_output=True, text=True, timeout=PROVE_TIMEOUT,
                           env={**os.environ, "LJS_EVIDENCE": ev, "LJS_TMP": scratch})
    except subprocess.TimeoutExpired:
        return 1, f"timed out after {PROVE_TIMEOUT}s"
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def cmd_prove(a):
    lad = ljs_lint.read_ladder(a.root)
    spec, c = find_check(lad, a.layer, a.id)
    skill = spec["skill"]
    patch = os.path.join(a.root, skill, c["break"])
    if not os.path.isfile(patch):
        ljs.die(f"break patch missing: {os.path.join(skill, c['break'])}")
    tmp = tempfile.mkdtemp(prefix="ljs-formal-")
    try:
        copy = os.path.join(tmp, "tree")
        os.makedirs(copy)
        copy_tree(a.root, copy)
        r = subprocess.run(["git", "apply", patch], cwd=copy, capture_output=True, text=True)
        if r.returncode != 0:
            ljs.die("break no longer applies: update it with maintain-formal-verification-ladder\n  "
                    + r.stderr.strip().replace("\n", "\n  "))
        rc, out = run_formal(copy, skill, a.id, os.path.join(tmp, "red"))
        base = os.path.join(ljs.cache_dir(a.root), f"formal-{a.layer}-{a.id}-red")
        keep = base + ".log"
        with open(keep, "w") as f:
            f.write(out)
        shutil.rmtree(base, ignore_errors=True)
        shutil.copytree(os.path.join(tmp, "red", "evidence"), base)
        print(f"  red run: output {keep}, evidence {base}/")
        if rc == 0:
            ljs.die("property did not fail on the broken variant: the check cannot fail (it proves nothing)")
        if not re.search(c["red_pattern"], out):
            ljs.die(f"failed for another reason: exit {rc} without /{c['red_pattern']}/ (output: {keep})")
        print(f"✓ red: broken variant fails (exit {rc}, matches /{c['red_pattern']}/)")
        rc, out = run_formal(a.root, skill, a.id, os.path.join(tmp, "green"))
        if rc != 0:
            ljs.die(f"green failed: exit {rc} on the real tree\n" + "\n".join(out.splitlines()[-15:]))
        print("✓ green: real tree passes")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    lad = ljs_lint.read_ladder(a.root)
    _, c = find_check(lad, a.layer, a.id)
    stamp = f"{ljs.today().isoformat()} @{ljs.short_sha(a.root)}"
    c["proof"] = {"red": stamp, "green": stamp}
    ljs_lint.write_ladder(a.root, lad)
    print(f"✓ proof recorded: {stamp}")
    return 0


def green_now(root, layer):
    """True when some feature carries a non-skipped evidence line for the layer at the current tree."""
    fp = ljs.fingerprint(root)
    for f in ljs.load(root).get("features", []):
        for e in f.get("evidence", []):
            m = ljs.EVID_LAYER.match(e) if isinstance(e, str) else None
            if m and m.group(1) == layer and e.endswith("tree:" + fp) and "skipped:" not in e:
                return True
    return False


def cmd_stamp(a):
    lad = ljs_lint.read_ladder(a.root)
    _, c = find_check(lad, a.layer, a.id)
    if not green_now(a.root, a.layer):
        ljs.die(f"layer {a.layer} has no green evidence at the current tree: run `ljs run <feature> {a.layer}` "
                "first (stamp only moves the sync point after a passing run)")
    c["sync_commit"] = ljs.short_sha(a.root)
    c["sync_hash"] = sync_hash(a.root, c["covers"])
    ljs_lint.write_ladder(a.root, lad)
    print(f"✓ stamped {a.layer}/{a.id} at {c['sync_commit']}")
    return 0


def add_parser(sub):
    p = sub.add_parser("formal", help="formal checks: status, register, prove, stamp")
    fs = p.add_subparsers(dest="formal_cmd", required=True)
    s = fs.add_parser("status", help="checks, sync state and proof")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_status)
    s = fs.add_parser("register", help="write or replace one check of a layer from a JSON file")
    s.add_argument("layer")
    s.add_argument("--from", dest="src", required=True, help="JSON file with the check, or - for stdin")
    s.set_defaults(fn=cmd_register)
    s = fs.add_parser("prove", help="show the check fails on the broken variant and passes on the real tree")
    s.add_argument("layer")
    s.add_argument("id")
    s.set_defaults(fn=cmd_prove)
    s = fs.add_parser("stamp", help="move the sync point to now; needs green layer evidence at this tree")
    s.add_argument("layer")
    s.add_argument("id")
    s.set_defaults(fn=cmd_stamp)
