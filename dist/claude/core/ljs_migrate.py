"""`ljs migrate`: bring .ljs/ladder.json and .ljs/features.json up to the schema this lj-stack reads (D-124)."""
import copy
import datetime as dt
import json
import os
import tempfile

import ljs

FILES = {"ladder": "ladder.json", "features": "features.json"}
MIGRATIONS = {}


def validate(name, data):
    """Problems with a migrated document, using the validators the loader uses."""
    if not isinstance(data, dict):
        return ["top level must be an object"]
    if name == "ladder":
        pk = ljs.load_packs(data.get("packs") or [])
        return ljs.validate_ladder(data, pk["finding_parsers"], pk["coverage_re"])
    if not isinstance(data.get("features"), list):
        return ["features must be a list"]
    return [] if data.get("version") == ljs.SCHEMA[name] else [f"version must be {ljs.SCHEMA[name]}"]


def plan_file(root, name):
    """Plan for one file: None when absent, else a dict with from/to versions and the migrated data."""
    path = os.path.join(root, ljs.STATE_DIR, FILES[name])
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except ValueError as e:
        ljs.die(f"{path}: invalid JSON: {e}")
    if not isinstance(data, dict):
        ljs.die(f"{path}: top level must be an object")
    cur = ljs.SCHEMA[name]
    ver = data.get("version")
    bad = ljs.schema_version_error(FILES[name], ver, cur)
    if bad is None:
        return {"name": name, "path": path, "from": ver, "to": ver, "data": data, "changed": False}
    if not isinstance(ver, int) or isinstance(ver, bool) or ver > cur:
        ljs.die(bad)
    new = copy.deepcopy(data)
    v = ver
    while v < cur:
        fn = MIGRATIONS.get((name, v))
        if fn is None:
            ljs.die(f"{FILES[name]}: no migration from schema v{v} to v{v + 1} in this lj-stack")
        new = fn(new)
        v += 1
        new["version"] = v
    errs = validate(name, new)
    if errs:
        ljs.die(f"{FILES[name]} would be invalid after migration, nothing written:\n  - " + "\n  - ".join(errs))
    return {"name": name, "path": path, "from": ver, "to": cur, "data": new, "changed": True, "old": data}


def summarize(old, new):
    """Short top-level key diff between two documents."""
    add = sorted(set(new) - set(old))
    rem = sorted(set(old) - set(new))
    chg = sorted(k for k in set(old) & set(new) if old[k] != new[k])
    out = []
    for label, keys in (("added", add), ("removed", rem), ("changed", chg)):
        if keys:
            out.append(f"{label}: {', '.join(keys)}")
    return "; ".join(out) or "no key changes"


def backup(root, plan):
    """Copy the original file into the cache dir before it is overwritten; returns the copy's path."""
    d = os.path.join(ljs.cache_dir(root), "migrate-backup")
    os.makedirs(d, exist_ok=True)
    ts = dt.datetime.now().strftime("%Y%m%dT%H%M%S%f")
    dst = os.path.join(d, f"{os.path.basename(plan['path'])[:-5]}.{ts}.json")
    with open(plan["path"], "rb") as src, open(dst, "wb") as out:
        out.write(src.read())
    return dst


def write(plan):
    """Atomic write of the migrated document."""
    fd, tmp = tempfile.mkstemp(prefix=os.path.basename(plan["path"]) + ".", suffix=".tmp",
                               dir=os.path.dirname(plan["path"]))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(plan["data"], f, indent=2, ensure_ascii=False)
            f.write("\n")
        os.chmod(tmp, 0o644)
        ljs.replace_retry(tmp, plan["path"])
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def plans_for(root):
    return [p for p in (plan_file(root, n) for n in FILES) if p and p["changed"]]


def cmd_migrate(a):
    if a.check or a.dry_run:
        todo = plans_for(a.root)
        if not todo:
            print("nothing to migrate")
            return 0
        for p in todo:
            print(f"{FILES[p['name']]} v{p['from']} -> v{p['to']}: {summarize(p['old'], p['data'])}")
        return 1 if a.check else 0
    with ljs.state_lock(a.root):
        todo = plans_for(a.root)
        if not todo:
            print("nothing to migrate")
            return 0
        for p in todo:
            saved = backup(a.root, p)
            write(p)
            print(f"✓ {FILES[p['name']]} v{p['from']} -> v{p['to']} (backup: {saved})")
    return 0


def add_parser(sub):
    s = sub.add_parser("migrate", help="upgrade .ljs/ files to the schema this lj-stack reads")
    s.add_argument("--check", action="store_true", help="exit 1 when something needs migrating; write nothing")
    s.add_argument("--dry-run", action="store_true", help="print the plan; write nothing")
    s.set_defaults(fn=cmd_migrate)
