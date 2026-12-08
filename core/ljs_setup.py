"""Deterministic half of the setup wizard: `ljs setup detect|plan|apply|probe|conventions`.

The ljs-setup skill drives the conversation; everything that can be computed lives here
so it is testable. `apply` is idempotent: an existing ladder wins, proposals only fill gaps.
"""
import copy
import glob
import json
import os
import re
import shutil
import subprocess
import time

import ljs

DEFAULT_PROTECTED = ["**/.env", "**/*.pem"]
KEY_ORDER = ("version", "packs", "checks", "protected_paths", "layers", "default_verify", "lint_rules", "policy", "setup")
RULE_WORDS = re.compile(r"\b(must|never|always|do not|don't|should not|only|avoid|no\b|prefer|required)", re.I)
CHECKBOX = re.compile(r"^\[[ xX]\]\s*")
HEADING = re.compile(r"^#{1,6}\s+(.*)$")
BULLET = re.compile(r"^\s*(?:[-*]|\d+[.)])\s+(.*\S)\s*$")
CONVENTION_SOURCES = ("CLAUDE.md", "AGENTS.md", ".github/copilot-instructions.md", ".cursorrules")
PROSE_WORDS = re.compile(r"\b(prefer|avoid|don't|do not|never|always|must)\b", re.I)
SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z`])")
MAX_SENTENCE = 200
MAX_ITEMS = 40
LOCKFILES = {"package-lock.json": "npm", "pnpm-lock.yaml": "pnpm", "yarn.lock": "yarn", "bun.lock": "bun",
             "bun.lockb": "bun"}
PM_TABLE = {
    "npm": {"exec": "npx --no --", "run": "npm run -s", "sep": "--", "install": "npm install -D"},
    "pnpm": {"exec": "pnpm exec", "run": "pnpm -s run", "sep": "", "install": "pnpm add -D"},
    "yarn": {"exec": "yarn", "run": "yarn -s run", "sep": "", "install": "yarn add -D"},
    "bun": {"exec": "bunx --no-install", "run": "bun run --silent", "sep": "", "install": "bun add -d"},
}
PLACEHOLDER = re.compile(r"\{(?:exec|run)\}")


def read_json(path):
    with open(path) as fh:
        return json.load(fh)


def pack_defs():
    """All packs shipped next to core, as {name: pack.json data}."""
    out = {}
    base = ljs.packs_dir()
    if os.path.isdir(base):
        for name in sorted(os.listdir(base)):
            pj = os.path.join(base, name, "pack.json")
            if os.path.isfile(pj):
                out[name] = read_json(pj)
    return out


def package_json(root):
    try:
        return read_json(os.path.join(root, "package.json"))
    except (OSError, ValueError):
        return None


def package_deps(root):
    """Dependency names of the root package.json (dependencies and devDependencies)."""
    pkg = package_json(root) or {}
    return set(pkg.get("dependencies") or {}) | set(pkg.get("devDependencies") or {})


def any_file(root, names):
    return next((n for n in names if glob.glob(os.path.join(root, n))), None)


def pack_matches(root, p, deps):
    """A pack matches on a marker file or detect_deps, and every detect_all entry holds."""
    hit = bool(any_file(root, p.get("detect", [])))
    hit = hit or any(d in deps for d in p.get("detect_deps", []))
    for req in p.get("detect_all", []):
        if not (any_file(root, req.get("file", [])) or any(d in deps for d in req.get("dep", []))):
            return False
    return hit


def detect_packs(root):
    deps = package_deps(root)
    return [n for n, p in pack_defs().items() if pack_matches(root, p, deps)]


def expand_packs(names, defs):
    """Children first, then the packs they extend; deduped, cycle-safe. Returns (packs, added)."""
    names = list(dict.fromkeys(names))
    extended = {x for n in names for x in defs.get(n, {}).get("extends", [])}
    out = []

    def visit(n, seen):
        if n in out or n in seen:
            return
        out.append(n)
        for parent in defs.get(n, {}).get("extends", []):
            visit(parent, seen | {n})

    for n in names:
        if n not in extended:
            visit(n, set())
    for n in names:
        visit(n, set())
    return out, [n for n in out if n not in names]


def version_tuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", v or "")[:3])


def detect_node(root):
    """Node facts for placeholders and conditions; None when the repo has no package.json."""
    pkg = package_json(root)
    if pkg is None:
        return None
    deps = package_deps(root)
    warns = []
    found = sorted({pm for lf, pm in LOCKFILES.items() if os.path.exists(os.path.join(root, lf))})
    field = str(pkg.get("packageManager") or "").split("@")[0]
    if len(found) == 1:
        pm = found[0]
    elif len(found) > 1 and field in found:
        pm = field
    elif len(found) > 1:
        pm = "npm"
        warns.append(f"several lockfiles ({', '.join(found)}) and no packageManager field: assuming npm")
    else:
        pm = field if field in PM_TABLE else "npm"
    tbl = dict(PM_TABLE[pm])
    if pm == "yarn" and (os.path.exists(os.path.join(root, ".yarnrc.yml"))
                         or version_tuple(str(pkg.get("packageManager") or "").partition("@")[2])[:1] >= (2,)):
        tbl["run"] = "yarn run"
    nv, src = None, None
    try:
        nv, src = read_json(os.path.join(root, "node_modules", "next", "package.json")).get("version"), "installed"
    except (OSError, ValueError):
        rng = (pkg.get("dependencies") or {}).get("next") or (pkg.get("devDependencies") or {}).get("next")
        if rng:
            nv, src = ".".join(str(x) for x in version_tuple(rng)) or None, "range"
    eslint = any_file(root, ["eslint.config.*", ".eslintrc*"]) or ("package.json" if pkg.get("eslintConfig") else None)
    runner = next((r for r in ("vitest", "jest") if r in deps or any_file(root, [f"{r}.config.*"])), None)
    node = {"pm": pm, "exec": tbl["exec"], "run": tbl["run"], "run_args_sep": tbl["sep"],
            "install": tbl["install"], "next_version": nv, "next_version_source": src,
            "typescript": os.path.exists(os.path.join(root, "tsconfig.json")), "eslint": eslint,
            "test_runner": runner,
            "e2e": "playwright" if "@playwright/test" in deps or any_file(root, ["playwright.config.*"]) else None,
            "prettier": "prettier" in deps or bool(any_file(root, [".prettierrc*", "prettier.config.*"])),
            "deps_installed": os.path.isdir(os.path.join(root, "node_modules", ".bin"))}
    if warns:
        node["warnings"] = warns
    return node


def cond_ok(cond, root, deps, node):
    """Layer/recommend `if`: any of dep, file, detect holds; `min` (e.g. next_version) must also hold."""
    checks = []
    if "dep" in cond:
        checks.append(any(d in deps for d in cond["dep"]))
    if "file" in cond:
        checks.append(bool(any_file(root, cond["file"])))
    if "detect" in cond:
        checks.append(any((node or {}).get(k) for k in cond["detect"]))
    ok = any(checks) if checks else True
    for k, v in (cond.get("min") or {}).items():
        have = (node or {}).get(k)
        ok = ok and bool(have) and version_tuple(have) >= version_tuple(v)
    return ok


def why_not(cond):
    parts = [f"dep {'/'.join(cond['dep'])}"] if "dep" in cond else []
    parts += [f"file {'/'.join(cond['file'])}"] if "file" in cond else []
    parts += [f"detect {'/'.join(cond['detect'])}"] if "detect" in cond else []
    parts += [f"{k} >= {v}" for k, v in (cond.get("min") or {}).items()]
    return "needs " + " or ".join(parts[:3]) + "".join(f" and {x}" for x in parts[3:])


def resolve_run(cmd, node):
    """Fill {exec}/{run}; a placeholder with no node facts is an error."""
    if not PLACEHOLDER.search(cmd):
        return cmd
    if not node:
        raise ljs.LjsError(f"command {cmd!r} needs a package manager but this repo has no package.json")
    return cmd.replace("{exec}", node["exec"]).replace("{run}", node["run"])


def repo_commands(root):
    """Targets the repo already defines: Makefile targets and package.json scripts."""
    out = {"make": [], "npm": []}
    mk = os.path.join(root, "Makefile")
    if os.path.isfile(mk):
        with open(mk, errors="replace") as fh:
            out["make"] = sorted({m.group(1) for m in re.finditer(r"^([A-Za-z0-9][\w.-]*)\s*:(?!=)", fh.read(), re.M)})
    pkg = os.path.join(root, "package.json")
    if os.path.isfile(pkg):
        try:
            out["npm"] = sorted((read_json(pkg).get("scripts") or {}))
        except ValueError:
            pass
    return out


FEATURE_LIST_NAMES = ("feature_list.json", "feature-list.json", "features.json")
FEATURE_LIST_SKIP = {".git", ".ljs", "node_modules", "vendor"}
DONE_STATUSES = {"passing", "done", "complete", "completed"}


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def first_text(item, keys):
    for k in keys:
        v = item.get(k)
        if isinstance(v, str) and v.strip():
            return k, v.strip()
    return None, ""


def parse_feature_list(data):
    """Return (accepted, rejected_count) for an object with `features` or a bare array; None if not a list."""
    items = data.get("features") if isinstance(data, dict) else data
    if not isinstance(items, list):
        return None
    out, rejected = [], 0
    for it in items:
        if not isinstance(it, dict):
            rejected += 1
            continue
        tkey, title = first_text(it, ("title", "name", "description"))
        raw = it.get("id")
        fid = str(raw).strip() if isinstance(raw, (str, int)) and not isinstance(raw, bool) else ""
        fid = fid or slug(title)
        if not title or not fid:
            rejected += 1
            continue
        status = str(it.get("status") or "").strip().lower()
        done = status in DONE_STATUSES or it.get("passes") is True
        behavior = it.get("user_visible_behavior")
        if not isinstance(behavior, str) or not behavior.strip():
            behavior = it.get("description") if tkey != "description" else None
        deps = it.get("dependencies")
        out.append({"id": fid, "title": title, "done": done, "status": status or ("passes" if done else "unset"),
                    "priority": it.get("priority") if isinstance(it.get("priority"), (int, float)) else None,
                    "area": it.get("area") if isinstance(it.get("area"), str) and it.get("area") else "general",
                    "behavior": behavior.strip() if isinstance(behavior, str) and behavior.strip() else title,
                    "deps": [str(d) for d in deps] if isinstance(deps, list) else [],
                    "notes": it.get("notes") if isinstance(it.get("notes"), str) else ""})
    return out, rejected


def read_feature_list(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return parse_feature_list(json.load(fh))
    except (OSError, ValueError):
        return None


def find_feature_lists(root):
    """Candidate files (root and one level down) that hold at least one acceptable item; relative paths."""
    dirs = [""] + sorted(d for d in os.listdir(root)
                         if d not in FEATURE_LIST_SKIP and os.path.isdir(os.path.join(root, d)))
    found = []
    for d in dirs:
        for n in FEATURE_LIST_NAMES:
            rel = os.path.join(d, n)
            parsed = read_feature_list(os.path.join(root, rel)) if os.path.isfile(os.path.join(root, rel)) else None
            if parsed and parsed[0]:
                found.append(rel.replace(os.sep, "/"))
    return found


def plan_import(items, rel, data):
    """Split parsed items into feature records, archive lines and skipped ids against the current state."""
    have = {f.get("id") for f in data.get("features", [])}
    archived = {x.split(":", 1)[0] for x in data.get("archived_summary", []) if isinstance(x, str)}
    seen, fresh, skipped = set(), [], []
    for it in items:
        if it["id"] in seen or it["id"] in have or it["id"] in archived:
            skipped.append(it["id"])
            continue
        seen.add(it["id"])
        fresh.append(it)
    opens = [it for it in fresh if not it["done"]]
    opens.sort(key=lambda it: (it["priority"] is None, it["priority"] or 0))
    known = have | {it["id"] for it in opens}
    base = max([f.get("priority", 0) for f in data.get("features", [])] + [0])
    feats = []
    for n, it in enumerate(opens, 1):
        kept = [d for d in it["deps"] if d in known and d != it["id"]]
        lost = [d for d in it["deps"] if d not in kept]
        notes = f"Imported {ljs.today().isoformat()} from {rel} (old status: {it['status']})."
        if lost:
            notes += " Dependencies not carried over: " + ", ".join(lost) + "."
        if it["notes"]:
            notes += " " + it["notes"]
        feats.append({"id": it["id"], "priority": base + n, "area": it["area"], "dependencies": kept,
                      "title": it["title"], "user_visible_behavior": it["behavior"], "status": "not_started",
                      "verification": [], "evidence": [], "attempts": [], "reviews": [], "roles": {},
                      "notes": notes})
    lines = [f"{it['id']}: done in {rel}, not verified by lj-stack" for it in fresh if it["done"]]
    return feats, lines, skipped


def cmd_import_features(a):
    """Import open items from a JSON feature list as not_started features; done items go to archived_summary."""
    path = os.path.join(a.root, a.path)
    if not os.path.isabs(a.path) and not os.path.isfile(path):
        path = os.path.join(os.getcwd(), a.path)
    if not os.path.isfile(path):
        raise ljs.LjsError(f"no such file: {a.path}")
    parsed = read_feature_list(path)
    if parsed is None:
        raise ljs.LjsError(f"{a.path} is not a feature list: expected JSON, an array or an object with a `features` array")
    items, rejected = parsed
    if not items:
        raise ljs.LjsError(f"{a.path}: no usable item ({rejected} rejected: each needs an id or title)")
    rel = os.path.relpath(path, a.root).replace(os.sep, "/")
    if rel.startswith("../"):
        rel = a.path

    def apply(data):
        feats, lines, skipped = plan_import(items, rel, data)
        if not a.dry_run:
            data["features"].extend(feats)
            data["archived_summary"] = sorted(set(data.get("archived_summary", [])) | set(lines))
        return feats, lines, skipped

    if a.dry_run:
        feats, lines, skipped = apply(ljs.load(a.root))
    else:
        feats, lines, skipped = ljs.update_state(a.root, apply)
    verb = "would import" if a.dry_run else "imported"
    print(f"{verb} {len(feats)} feature(s) as not_started, archive {len(lines)} done item(s), "
          f"skip {len(skipped)} already known, {rejected} rejected")
    for f in feats:
        print(f"  import {f['id']}: {f['title']}")
    for ln in lines:
        print(f"  archive {ln}")
    for sid in skipped:
        print(f"  skip {sid}")
    return 0


def detect(root):
    """2a: stack markers, packs, repo commands, convention sources, and sub-projects."""
    subs = []
    if not detect_packs(root):
        for d in sorted(os.listdir(root)):
            full = os.path.join(root, d)
            if os.path.isdir(full) and not d.startswith("."):
                found = detect_packs(full)
                if found:
                    subs.append({"path": d, "packs": found})
    out = {"root": root, "packs": detect_packs(root), "subprojects": subs,
           "repo_commands": repo_commands(root),
           "convention_sources": [f for f in CONVENTION_SOURCES if os.path.isfile(os.path.join(root, f))],
           "feature_lists": find_feature_lists(root),
           "has_ladder": os.path.isfile(os.path.join(root, ljs.STATE_DIR, "ladder.json"))}
    node = detect_node(root)
    if node:
        out["node"] = node
    return out


def pick_layer(spec, root, deps, node):
    """One layer's spec: a dict or the first passing candidate. Returns (spec, why_skipped)."""
    cands = spec if isinstance(spec, list) else [spec]
    why = None
    for c in cands:
        cond = c.get("if")
        if cond is None or cond_ok(cond, root, deps, node):
            return {k: v for k, v in copy.deepcopy(c).items() if k != "if"}, None
        why = why or why_not(cond)
    return None, why


def prefer_script(spec, pref, cmds, root, node):
    """Swap in a repo script (prefer.script entries) when its body matches; returns the source text."""
    scripts = (package_json(root) or {}).get("scripts") or {}
    for ent in pref.get("script", []):
        body = scripts.get(ent["name"])
        if body is None or not re.match(ent.get("match", ""), body) or not node:
            continue
        run = f"{node['run']} {ent['name']}"
        if ent.get("append"):
            run += (f" {node['run_args_sep']}" if node["run_args_sep"] else "") + f" {ent['append']}"
        spec["run"] = [run]
        return f"repo ({run})"
    return None


def proposal(root, packs):
    """2b: the default ladder for the packs, plus where each layer's command came from."""
    cmds = repo_commands(root)
    defs = pack_defs()
    packs, added = expand_packs(packs, defs)
    deps, node = package_deps(root), detect_node(root)
    layers, source, checks, protect = {}, {}, [], list(DEFAULT_PROTECTED)
    for n in added:
        source[f"pack:{n}"] = "added: extended by another pack"
    for name in packs:
        p = defs[name]
        for layer, raw in p.get("layers", {}).items():
            if layer in layers:
                continue
            spec, why = pick_layer(raw, root, deps, node)
            if spec is None:
                source.setdefault(layer, f"skipped ({name}: {why})")
                continue
            pref = spec.pop("prefer", {})
            source[layer] = f"pack {name}"
            hit = prefer_script(spec, pref, cmds, root, node)
            for tool, targets in pref.items():
                if hit or tool == "script":
                    continue
                t = next((t for t in targets if t in cmds.get(tool, [])), None)
                if t:
                    spec["run"] = [("make " if tool == "make" else "npm run ") + t]
                    hit = f"repo ({spec['run'][0]})"
            source[layer] = hit or source[layer]
            spec["run"] = [resolve_run(c, node) for c in spec["run"]]
            layers[layer] = spec
        checks += [c for c in p.get("default_checks", []) if c not in checks]
        for rec in p.get("recommend", []):
            cond = rec.get("if") or {"file": [rec["when_file"]]}
            if cond_ok(cond, root, deps, node) and rec["protect"] not in protect:
                protect.append(rec["protect"])
    return {"version": 1, "packs": list(packs), "checks": checks, "protected_paths": protect,
            "layers": layers, "sources": source}


def layer_key(name):
    return ("SBA".index(name[0]), name[1:])


def order(lad):
    lad = {k: lad[k] for k in KEY_ORDER if k in lad} | {k: v for k, v in lad.items() if k not in KEY_ORDER}
    lad["layers"] = {k: lad["layers"][k] for k in sorted(lad["layers"], key=layer_key)}
    if "default_verify" in lad:
        lad["default_verify"] = sorted(lad["default_verify"], key=layer_key)
    return lad


def dump(lad):
    """Readable JSON: one line per layer and per list, so diffs stay small."""
    j = lambda v: json.dumps(v, separators=(", ", ": "))
    rows = []
    for k, v in lad.items():
        if k == "layers":
            body = ",\n".join(f"    {json.dumps(n)}: {j(spec)}" for n, spec in v.items())
            rows.append('  "layers": {\n' + body + "\n  }")
        elif k == "lint_rules" and v:
            body = ",\n".join(f"    {j(r)}" for r in v)
            rows.append('  "lint_rules": [\n' + body + "\n  ]")
        else:
            rows.append(f"  {json.dumps(k)}: {j(v)}")
    return "{\n" + ",\n".join(rows) + "\n}\n"


def build_ladder(root, packs, sets=(), skips=(), checks=None, protect=(), bars=(), reset=False,
                 skills=(), whens=(), requires=(), declined=()):
    """Merge existing ladder > proposal, then apply explicit choices. Returns (ladder, sources)."""
    prop = proposal(root, packs)
    sources = prop.pop("sources")
    path = os.path.join(root, ljs.STATE_DIR, "ladder.json")
    cur = {} if reset or not os.path.isfile(path) else read_json(path)
    lad = {"version": 1}
    for k in ("packs", "checks", "protected_paths", "layers"):
        lad[k] = cur[k] if k in cur else prop[k]
    for k, v in cur.items():
        lad.setdefault(k, v)
    for layer in skips:
        lad["layers"].pop(layer, None)
    for item in sets:
        layer, sep, cmd = item.partition("=")
        if not (sep and ljs.LAYER_RE.match(layer) and cmd):
            raise ljs.LjsError(f"--set {item!r}: expected LAYER=command")
        new = layer not in lad["layers"]
        if new and "default_verify" in lad:
            lad["default_verify"].append(layer)
        lad["layers"][layer] = {**lad["layers"].get(layer, {}), "run": [cmd]}
        if new and cur:
            lad["layers"][layer]["since"] = ljs.utc_stamp()
        sources[layer] = "user"
    for item in bars:
        layer, sep, bar = item.partition("=")
        if layer not in lad["layers"] or not sep:
            raise ljs.LjsError(f"--bar {item!r}: expected LAYER=percent for an existing layer")
        cov = lad["layers"][layer].get("coverage")
        if not cov:
            raise ljs.LjsError(f"--bar {item!r}: layer {layer} has no coverage config")
        cov["bar"] = float(bar) if "." in bar else int(bar)
    for flag, items, key in (("--skill", skills, "skill"), ("--when", whens, "when"),
                             ("--requires", requires, "requires")):
        for item in items:
            layer, sep, val = item.partition("=")
            if layer not in lad["layers"] or not (sep and val):
                raise ljs.LjsError(f"{flag} {item!r}: expected LAYER=value for an existing layer (use --set first)")
            parts = [x for x in val.split(",") if x]
            if key == "skill":
                if not ljs.valid_skill_path(val):
                    raise ljs.LjsError(f"{flag} {item!r}: relative path without '..'")
                lad["layers"][layer]["skill"] = val
            elif key == "when":
                lad["layers"][layer]["when"] = {"paths": parts}
            else:
                lad["layers"][layer]["requires"] = parts
    if declined:
        cur_d = lad.setdefault("setup", {}).setdefault("declined", [])
        for x in declined:
            if x not in cur_d:
                cur_d.append(x)
    if checks is not None:
        lad["checks"] = checks
    for g in protect:
        if g not in lad["protected_paths"]:
            lad["protected_paths"].append(g)
    if not lad["layers"]:
        raise ljs.LjsError("no layers: no pack matched this repo; pass --pack NAME or --set LAYER=command")
    if "default_verify" not in lad:
        lad["default_verify"] = list(lad["layers"])
    lad["default_verify"] = [x for x in lad["default_verify"] if x in lad["layers"]]
    if not lad["checks"]:
        del lad["checks"]
    return order(lad), sources


def extract_conventions(root, sources=None):
    """Rule-like bullets from the repo's agent docs as a reviewer checklist, or None if no source."""
    sources = sources or [os.path.join(root, f) for f in CONVENTION_SOURCES]
    sources = [s for s in sources if os.path.isfile(s)]
    if not sources:
        return None
    lines = ["# Reviewer checklist", "",
             "Generated by `ljs setup conventions` from " + ", ".join(os.path.basename(s) for s in sources)
             + ". Edit freely: the reviewer checks every item.", ""]
    count = 0
    for src in sources:
        heading, shown, fence, para = "", None, False, []

        def emit(item):
            nonlocal shown, count
            if count >= MAX_ITEMS:
                return
            if shown != heading:
                lines.extend(["", f"## {heading or os.path.basename(src)}", ""])
                shown = heading
            lines.append("- [ ] " + CHECKBOX.sub("", item))
            count += 1

        def flush():
            text = " ".join(para).strip()
            para.clear()
            for sent in SENTENCE.split(text):
                if len(sent) <= MAX_SENTENCE and PROSE_WORDS.search(sent):
                    emit(sent.strip())

        with open(src, errors="replace") as fh:
            for raw in fh:
                if raw.lstrip().startswith(("```", "~~~")):
                    flush()
                    fence = not fence
                    continue
                if fence:
                    continue
                h = HEADING.match(raw)
                if h:
                    flush()
                    heading = h.group(1).strip()
                    continue
                b = BULLET.match(raw)
                if b:
                    flush()
                    if RULE_WORDS.search(b.group(1)):
                        emit(b.group(1))
                elif raw.strip():
                    para.append(raw.strip())
                else:
                    flush()
        flush()
    return "\n".join(lines).rstrip() + "\n"


def pack_conventions(root, packs=None):
    """Convention sentences the matching packs offer, as {pack: [sentence]}."""
    defs = pack_defs()
    names, _ = expand_packs(packs or detect_packs(root), defs)
    return {n: defs[n]["conventions"] for n in names if n in defs and defs[n].get("conventions")}


def write_conventions(root, from_files, force, with_packs=False):
    path = os.path.join(root, ljs.STATE_DIR, "conventions.md")
    own = os.path.realpath(path)
    if any(os.path.realpath(f) == own for f in from_files or []):
        raise ljs.LjsError(f"{ljs.STATE_DIR}/conventions.md is the output file, not a source; "
                           "edit it by hand or pass CLAUDE.md/AGENTS.md")
    if os.path.isfile(path) and not force:
        print(f"✓ {ljs.STATE_DIR}/conventions.md already exists (kept; --force-conventions to regenerate)")
        return
    text = extract_conventions(root, from_files or None)
    offered = pack_conventions(root) if with_packs else {}
    if text is None and not offered:
        print("⚠ no CLAUDE.md/AGENTS.md: conventions.md not written (the reviewer uses general principles); "
              "pass --conventions-from FILE or write it by hand")
        return
    if text is None:
        text = "# Reviewer checklist\n"
    for name, items in offered.items():
        text += f"\n## Stack (pack {name})\n\n" + "".join(f"- [ ] {i}\n" for i in items)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(text)
    print(f"✓ wrote {ljs.STATE_DIR}/conventions.md")


def chosen_packs(a):
    packs = a.pack or detect_packs(a.root)
    defs = pack_defs()
    bad = [p for p in packs if p not in defs]
    if bad:
        raise ljs.LjsError(f"unknown pack(s) {', '.join(bad)}; known: {', '.join(defs) or 'none'}")
    return packs


def cmd_detect(a):
    d = detect(a.root)
    if a.json:
        print(json.dumps(d, indent=2))
        return 0
    print(f"packs: {', '.join(d['packs']) or 'none detected'}")
    for s in d["subprojects"]:
        print(f"  sub-project {s['path']}: {', '.join(s['packs'])} (run setup there; D-17)")
    print(f"make targets: {', '.join(d['repo_commands']['make']) or '-'}")
    print(f"npm scripts: {', '.join(d['repo_commands']['npm']) or '-'}")
    print(f"convention sources: {', '.join(d['convention_sources']) or 'none'}")
    print(f"feature lists: {', '.join(d['feature_lists']) or 'none'}")
    return 0


def cmd_plan(a):
    lad, sources = build_ladder(a.root, chosen_packs(a), a.set, a.skip, parse_checks(a.checks), a.protect,
                                a.bar, a.reset)
    if a.json:
        print(json.dumps({"ladder": lad, "sources": sources}, indent=2))
        return 0
    for layer, spec in lad["layers"].items():
        print(f"  {layer}: {spec['run'][0]}   [{sources.get(layer, 'existing ladder')}]")
    print(f"  checks: {lad.get('checks', [])}  protected: {lad['protected_paths']}")
    return 0


def parse_checks(v):
    if v is None:
        return None
    return [c for c in v.split(",") if c]


def cmd_apply(a):
    lad, _ = build_ladder(a.root, chosen_packs(a), a.set, a.skip, parse_checks(a.checks), a.protect,
                          a.bar, a.reset, a.skill, a.when, a.requires, a.decline)
    errs = ljs.validate_ladder(lad, ljs.load_packs(lad.get("packs", []))["finding_parsers"],
                               ljs.load_packs(lad.get("packs", []))["coverage_re"])
    if errs:
        raise ljs.LjsError("ladder would be invalid:\n  - " + "\n  - ".join(errs))
    d = os.path.join(a.root, ljs.STATE_DIR)
    os.makedirs(d, exist_ok=True)
    text = dump(lad)
    path = os.path.join(d, "ladder.json")
    same = os.path.isfile(path) and open(path).read() == text
    if not same:
        with open(path, "w") as fh:
            fh.write(text)
    print(f"✓ {ljs.STATE_DIR}/ladder.json {'unchanged' if same else 'written'} ({', '.join(lad['layers'])})")
    ljs.cmd_init(a)
    write_conventions(a.root, a.conventions_from, a.force_conventions, a.pack_conventions)
    if a.baseline:
        ljs.make_baseline(a.root, ljs.load_ladder(a.root))
    return 0


def cmd_probe(a):
    """Run each layer command once and report; a failure is information, not an error."""
    path = os.path.join(a.root, ljs.STATE_DIR, "ladder.json")
    lad = read_json(path) if os.path.isfile(path) else build_ladder(a.root, chosen_packs(a), a.set, a.skip, None, [], a.bar, False)[0]
    bad = 0
    for layer, spec in sorted(lad["layers"].items()):
        if a.layer and layer not in a.layer:
            continue
        for i, c in enumerate(spec["run"]):
            t = time.time()
            rc, _, log = ljs.run_shell(a.root, c, f"probe-{layer}-{i}.log")
            bad += rc != 0
            print(f"{'✓' if rc == 0 else '✗'} {layer} exit {rc} in {time.time() - t:.1f}s: {c[:80]}  (log: {log})")
    print(f"probe: {bad} command(s) exited non-zero (expected for no-new-findings layers with existing debt)")
    return 0


def cmd_conventions(a):
    write_conventions(a.root, a.source, a.force, a.pack_conventions)
    return 0


TESTRUNNER_PKGS = {"node": ["vitest", "@vitest/coverage-v8"],
                   "jsdom": ["vitest", "@vitest/coverage-v8", "jsdom", "@testing-library/react", "@vitejs/plugin-react"]}


def write_package_scripts(root, name, body):
    """Add scripts.NAME to package.json unless set; keeps the file's indent. Returns True if written."""
    path = os.path.join(root, "package.json")
    with open(path) as fh:
        raw = fh.read()
    pkg = json.loads(raw)
    if name in (pkg.get("scripts") or {}):
        return False
    indent = re.search(r'^(\s+)"', raw, re.M)
    pkg.setdefault("scripts", {})[name] = body
    with open(path, "w") as fh:
        fh.write(json.dumps(pkg, indent=indent.group(1) if indent else 2, ensure_ascii=False) + "\n")
    return True


def cmd_testrunner(a):
    """Opt-in vitest setup: install dev deps, write the config from the pack template, add scripts.test."""
    node = detect_node(a.root)
    if not node:
        raise ljs.LjsError("no package.json here: nothing to add a test runner to")
    deps = package_deps(a.root)
    want = [x for x in TESTRUNNER_PKGS[a.env] if x not in deps]
    if want:
        cmd = node["install"].split() + want + list(a.install_arg)
        if os.environ.get("LJS_DRY_INSTALL"):
            print("would run: " + " ".join(cmd))
        else:
            print("running: " + " ".join(cmd))
            if subprocess.run(cmd, cwd=a.root).returncode != 0:
                raise ljs.LjsError("install failed (peer-dependency conflict, network, registry); fix it, or pass an extra "
                                   "flag with --install-arg (e.g. --install-arg=--legacy-peer-deps), then re-run")
    tpl = os.path.join(ljs.packs_dir(), "node-ts", "templates", "vitest", f"vitest.config.{a.env}.mts")
    dest = os.path.join(a.root, "vitest.config.mts")
    found = sorted(glob.glob(os.path.join(a.root, "vitest.config.*")) + glob.glob(os.path.join(a.root, "vite.config.*")))
    existing = os.path.basename(found[0]) if found else ""
    if existing and not a.force:
        print(f"✓ {existing} exists (kept; --force to overwrite vitest.config.mts)")
    else:
        shutil.copyfile(tpl, dest)
        print("✓ wrote vitest.config.mts")
    if write_package_scripts(a.root, "test", "vitest run"):
        print('✓ added scripts.test = "vitest run"')
    else:
        print("✓ scripts.test already set (kept)")
    print("next: commit these changes before `ljs start` (vitest.config.* is a gate file), then re-run `ljs setup plan`")
    return 0


def add_common(s):
    s.add_argument("--pack", action="append", default=[], help="override detection")
    s.add_argument("--set", action="append", default=[], help="LAYER=command")
    s.add_argument("--skip", action="append", default=[], help="drop a layer")
    s.add_argument("--bar", action="append", default=[], help="LAYER=percent coverage bar")


def add_parser(sub):
    p = sub.add_parser("setup", help="setup wizard steps (deterministic)")
    ss = p.add_subparsers(dest="setup_cmd", required=True)
    s = ss.add_parser("detect")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_detect)
    s = ss.add_parser("plan")
    add_common(s)
    s.add_argument("--checks", help="comma-separated, replaces the default checks")
    s.add_argument("--protect", action="append", default=[])
    s.add_argument("--reset", action="store_true", help="ignore the existing ladder")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_plan)
    s = ss.add_parser("apply")
    add_common(s)
    s.add_argument("--checks")
    s.add_argument("--protect", action="append", default=[])
    s.add_argument("--reset", action="store_true")
    s.add_argument("--conventions-from", action="append", default=[], metavar="FILE")
    s.add_argument("--force-conventions", action="store_true")
    s.add_argument("--pack-conventions", action="store_true", help="add the packs' offered conventions (opt-in)")
    s.add_argument("--baseline", action="store_true", help="also run `ljs baseline` (2h)")
    s.add_argument("--skill", action="append", default=[], help="LAYER=path of the verify skill dir")
    s.add_argument("--when", action="append", default=[], help="LAYER=glob,glob (run only when these paths changed)")
    s.add_argument("--requires", action="append", default=[], help="LAYER=item,item (commands or $ENV files)")
    s.add_argument("--decline", action="append", default=[], choices=["verify", "formal", "import"],
                   help="record that the user declined this wizard step")
    s.set_defaults(fn=cmd_apply)
    s = ss.add_parser("probe")
    add_common(s)
    s.add_argument("--layer", action="append", default=[])
    s.set_defaults(fn=cmd_probe)
    s = ss.add_parser("conventions")
    s.add_argument("--source", action="append", default=[], metavar="FILE")
    s.add_argument("--force", action="store_true")
    s.add_argument("--pack-conventions", action="store_true")
    s.set_defaults(fn=cmd_conventions)
    s = ss.add_parser("import-features", help="import a JSON feature list from outside .ljs/")
    s.add_argument("path")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(fn=cmd_import_features)
    s = ss.add_parser("testrunner", help="opt-in: install and configure a test runner")
    s.add_argument("runner", choices=["vitest"])
    s.add_argument("--env", choices=["node", "jsdom"], default="node")
    s.add_argument("--install-arg", action="append", default=[], help="extra flag for the install command")
    s.add_argument("--force", action="store_true")
    s.set_defaults(fn=cmd_testrunner)
