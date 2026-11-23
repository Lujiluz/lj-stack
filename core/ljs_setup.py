"""Deterministic half of the setup wizard: `ljs setup detect|plan|apply|probe|conventions`.

The ljs-setup skill drives the conversation; everything that can be computed lives here
so it is testable. `apply` is idempotent: an existing ladder wins, proposals only fill gaps.
"""
import copy
import json
import os
import re
import time

import ljs

DEFAULT_PROTECTED = ["**/.env", "**/*.pem"]
KEY_ORDER = ("version", "packs", "checks", "protected_paths", "layers", "default_verify", "policy")
RULE_WORDS = re.compile(r"\b(must|never|always|do not|don't|should not|only|avoid|no\b|prefer|required)", re.I)
CHECKBOX = re.compile(r"^\[[ xX]\]\s*")
HEADING = re.compile(r"^#{1,6}\s+(.*)$")
BULLET = re.compile(r"^\s*(?:[-*]|\d+[.)])\s+(.*\S)\s*$")
CONVENTION_SOURCES = ("CLAUDE.md", "AGENTS.md")
MAX_ITEMS = 40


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


def detect_packs(root):
    return [n for n, p in pack_defs().items() if any(os.path.exists(os.path.join(root, m)) for m in p.get("detect", []))]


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
    return {"root": root, "packs": detect_packs(root), "subprojects": subs,
            "repo_commands": repo_commands(root),
            "convention_sources": [f for f in CONVENTION_SOURCES if os.path.isfile(os.path.join(root, f))],
            "has_ladder": os.path.isfile(os.path.join(root, ljs.STATE_DIR, "ladder.json"))}


def proposal(root, packs):
    """2b: the default ladder for the packs, plus where each layer's command came from."""
    cmds = repo_commands(root)
    defs = pack_defs()
    layers, source, checks, protect = {}, {}, [], list(DEFAULT_PROTECTED)
    for name in packs:
        p = defs[name]
        for layer, spec in p.get("layers", {}).items():
            if layer in layers:
                continue
            spec = copy.deepcopy(spec)
            pref = spec.pop("prefer", {})
            source[layer] = f"pack {name}"
            for tool, targets in pref.items():
                hit = next((t for t in targets if t in cmds.get(tool, [])), None)
                if hit:
                    spec["run"] = [("make " if tool == "make" else "npm run ") + hit]
                    source[layer] = f"repo ({spec['run'][0]})"
                    break
            layers[layer] = spec
        checks += [c for c in p.get("default_checks", []) if c not in checks]
        for rec in p.get("recommend", []):
            if os.path.exists(os.path.join(root, rec["when_file"])) and rec["protect"] not in protect:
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
        else:
            rows.append(f"  {json.dumps(k)}: {j(v)}")
    return "{\n" + ",\n".join(rows) + "\n}\n"


def build_ladder(root, packs, sets=(), skips=(), checks=None, protect=(), bars=(), reset=False):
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
        if layer not in lad["layers"] and "default_verify" in lad:
            lad["default_verify"].append(layer)
        lad["layers"][layer] = {**lad["layers"].get(layer, {}), "run": [cmd]}
        sources[layer] = "user"
    for item in bars:
        layer, sep, bar = item.partition("=")
        if layer not in lad["layers"] or not sep:
            raise ljs.LjsError(f"--bar {item!r}: expected LAYER=percent for an existing layer")
        cov = lad["layers"][layer].get("coverage")
        if not cov:
            raise ljs.LjsError(f"--bar {item!r}: layer {layer} has no coverage config")
        cov["bar"] = float(bar) if "." in bar else int(bar)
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
        heading, shown = "", None
        with open(src, errors="replace") as fh:
            for raw in fh:
                h = HEADING.match(raw)
                if h:
                    heading = h.group(1).strip()
                    continue
                b = BULLET.match(raw)
                if b and RULE_WORDS.search(b.group(1)) and count < MAX_ITEMS:
                    if shown != heading:
                        lines += ["", f"## {heading or os.path.basename(src)}", ""]
                        shown = heading
                    lines.append("- [ ] " + CHECKBOX.sub("", b.group(1)))
                    count += 1
    return "\n".join(lines).rstrip() + "\n"


def write_conventions(root, from_files, force):
    path = os.path.join(root, ljs.STATE_DIR, "conventions.md")
    own = os.path.realpath(path)
    if any(os.path.realpath(f) == own for f in from_files or []):
        raise ljs.LjsError(f"{ljs.STATE_DIR}/conventions.md is the output file, not a source; "
                           "edit it by hand or pass CLAUDE.md/AGENTS.md")
    if os.path.isfile(path) and not force:
        print(f"✓ {ljs.STATE_DIR}/conventions.md already exists (kept; --force-conventions to regenerate)")
        return
    text = extract_conventions(root, from_files or None)
    if text is None:
        print("⚠ no CLAUDE.md/AGENTS.md: conventions.md not written (the reviewer uses general principles); "
              "pass --conventions-from FILE or write it by hand")
        return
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
                          a.bar, a.reset)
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
    write_conventions(a.root, a.conventions_from, a.force_conventions)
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
    write_conventions(a.root, a.source, a.force)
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
    s.add_argument("--baseline", action="store_true", help="also run `ljs baseline` (2h)")
    s.set_defaults(fn=cmd_apply)
    s = ss.add_parser("probe")
    add_common(s)
    s.add_argument("--layer", action="append", default=[])
    s.set_defaults(fn=cmd_probe)
    s = ss.add_parser("conventions")
    s.add_argument("--source", action="append", default=[], metavar="FILE")
    s.add_argument("--force", action="store_true")
    s.set_defaults(fn=cmd_conventions)
