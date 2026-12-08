"""Role -> model resolution (tiers, budget, per-user overrides) and `ljs models`.

User config lives in ~/.config/lj-stack/models.json (LJS_CONFIG_DIR or XDG_CONFIG_HOME
override the directory); other providers use their own file (PROVIDER_FILES). It records the
confirmed `available` models, the budget and per-role overrides; defaults come from TIER_MODELS.
"""
import json
import os

SCHEMA_MODELS = 1

ROLE_TIERS = {"plan": "deep", "code": "build", "qa": "check", "reviewer": "judge", "ask": "fast"}
BUDGETS = ("large", "medium", "small")
EFFORTS = ("low", "medium", "high")
INHERIT = "inherit"
NO_EFFORT = "n/a"
TIER_MODELS = {
    "claude": {
        "deep": ("opus", "high"),
        "build": ("sonnet", "medium"),
        "check": ("sonnet", "medium"),
        "judge": ("opus", "medium"),
        "fast": ("haiku", "low"),
    },
    "opencode": {t: (INHERIT, NO_EFFORT) for t in ("deep", "build", "check", "judge", "fast")},
}
DEFAULT_PROVIDER = "claude"
PROVIDER_FILES = {"claude": "models.json", "opencode": "models-opencode.json"}


class ModelsError(Exception):
    pass


def config_path(provider=DEFAULT_PROVIDER):
    base = os.environ.get("LJS_CONFIG_DIR")
    if not base:
        xdg = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
        base = os.path.join(xdg, "lj-stack")
    return os.path.join(base, PROVIDER_FILES[provider])


def load_config(path=None, provider=DEFAULT_PROVIDER):
    """Return the parsed user config, or None when there is none. Raises ModelsError if invalid."""
    path = path or config_path(provider)
    if not os.path.isfile(path):
        return None
    try:
        with open(path) as fh:
            cfg = json.load(fh)
    except ValueError as e:
        raise ModelsError(f"{path}: invalid JSON: {e}")
    errs = validate(cfg, provider)
    if errs:
        raise ModelsError(f"{path} is invalid:\n  - " + "\n  - ".join(errs))
    return cfg


def validate(cfg, provider=None):
    """Return a list of problems with a models config; empty means valid."""
    if not isinstance(cfg, dict):
        return ["top level must be an object"]
    errs = []
    import ljs
    bad = ljs.schema_version_error("models config", cfg.get("version"), SCHEMA_MODELS,
                                   "fix it by hand or re-run `ljs models set`")
    if bad:
        errs.append(bad)
    if cfg.get("provider", "claude") not in TIER_MODELS:
        errs.append(f"provider: one of {', '.join(TIER_MODELS)}")
    elif provider and cfg.get("provider", provider) != provider:
        errs.append(f"provider: {cfg['provider']!r} in a {provider} config file")
    if cfg.get("budget", "medium") not in BUDGETS:
        errs.append(f"budget: one of {', '.join(BUDGETS)}")
    avail = cfg.get("available")
    if not (isinstance(avail, list) and avail and all(isinstance(m, str) and m for m in avail)):
        errs.append("available: non-empty list of confirmed model names")
        avail = []
    ov = cfg.get("overrides", {})
    if not isinstance(ov, dict):
        return errs + ["overrides: must be an object"]
    for role, spec in ov.items():
        if role not in ROLE_TIERS:
            errs.append(f"overrides.{role}: unknown role, known: {', '.join(ROLE_TIERS)}")
            continue
        if not isinstance(spec, dict):
            errs.append(f"overrides.{role}: must be an object")
            continue
        m = spec.get("model")
        if m is not None and m != INHERIT and m not in avail:
            errs.append(f"overrides.{role}.model: {m!r} is not in available")
        e = spec.get("effort")
        if e is not None and e not in EFFORTS:
            errs.append(f"overrides.{role}.effort: one of {', '.join(EFFORTS)}")
    return errs


def shift(effort, budget):
    i = EFFORTS.index(effort) + {"large": 1, "medium": 0, "small": -1}[budget]
    return EFFORTS[max(0, min(len(EFFORTS) - 1, i))]


def resolve(provider=DEFAULT_PROVIDER, cfg=None):
    """Return {role: {tier, model, effort, source}}; models missing from `available` become inherit."""
    cfg = cfg or {}
    budget = cfg.get("budget", "medium")
    avail = cfg.get("available")
    out = {}
    for role, tier in ROLE_TIERS.items():
        model, effort = TIER_MODELS[provider][tier]
        effort = shift(effort, budget) if effort in EFFORTS else effort
        source = "default"
        if avail is not None and model != INHERIT and model not in avail:
            model, source = INHERIT, "default-unavailable"
        ov = (cfg.get("overrides") or {}).get(role)
        if ov:
            model = ov.get("model", model)
            effort = ov.get("effort", effort) if effort in EFFORTS else effort
            source = "override"
        out[role] = {"tier": tier, "model": model, "effort": effort, "source": source}
    return out


def parse_role(spec):
    """`role=model` -> (role, {model}); an `:effort` suffix is rejected."""
    role, sep, rest = spec.partition("=")
    if not sep or not rest:
        raise ModelsError(f"--role {spec!r}: expected role=model")
    if ":" in rest.rsplit("/", 1)[-1] and rest.rsplit(":", 1)[-1] in EFFORTS:
        raise ModelsError(f"--role {spec!r}: effort is fixed by the agent files; only the model can be set per role (role=model)")
    return role, {"model": rest}


def merged_config(old, available, budget, roles, clear, reset, provider=DEFAULT_PROVIDER):
    cfg = {} if (reset or not old) else json.loads(json.dumps(old))
    cfg["version"] = SCHEMA_MODELS
    cfg["provider"] = cfg.get("provider", provider)
    if available is not None:
        cfg["available"] = available
    if budget is not None:
        cfg["budget"] = budget
    cfg.setdefault("budget", "medium")
    ov = cfg.setdefault("overrides", {})
    for r in clear:
        ov.pop(r, None)
    for spec in roles:
        role, val = parse_role(spec)
        ov[role] = {**ov.get(role, {}), **val}
    return {k: cfg[k] for k in ("version", "provider", "budget", "available", "overrides") if k in cfg}


def provider_of(a):
    return getattr(a, "provider", None) or DEFAULT_PROVIDER


def cmd_show(a):
    prov = provider_of(a)
    cfg = load_config(provider=prov)
    res = resolve(prov, cfg)
    path = config_path(prov)
    if a.json:
        out = {"configured": cfg is not None, "path": path,
               "budget": (cfg or {}).get("budget", "medium"), "roles": res}
        if prov != DEFAULT_PROVIDER:
            out["provider"] = prov
        print(json.dumps(out, indent=2))
        return 0
    print(f"config: {path} ({'present' if cfg else 'absent, defaults in use'})")
    for role, r in res.items():
        print(f"  {role:<9} {r['tier']:<6} {r['model']:<10} {r['effort']:<7} {r['source']}")
    if prov == "opencode":
        print("  models are pinned in the agent files at install time: reinstall after a change")
    return 0


def cmd_set(a):
    prov = provider_of(a)
    old = load_config(provider=prov)
    cfg = merged_config(old, a.available.split(",") if a.available else None, a.budget,
                        a.role, a.clear_role, a.reset, prov)
    errs = validate(cfg, prov)
    if errs:
        raise ModelsError("not written:\n  - " + "\n  - ".join(errs))
    path = config_path(prov)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        json.dump(cfg, fh, indent=2)
        fh.write("\n")
    print(f"✓ wrote {path}")
    return cmd_show(type("A", (), {"json": False, "provider": prov}))


def add_parser(sub):
    p = sub.add_parser("models", help="show or set the model per role")
    ms = p.add_subparsers(dest="models_cmd", required=True)
    s = ms.add_parser("show")
    s.add_argument("--provider", choices=sorted(TIER_MODELS), help="default: claude")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_show)
    s = ms.add_parser("set")
    s.add_argument("--provider", choices=sorted(TIER_MODELS), help="default: claude")
    s.add_argument("--available", help="comma-separated models confirmed to exist (never guess)")
    s.add_argument("--budget", choices=BUDGETS)
    s.add_argument("--role", action="append", default=[], help="role=model (effort is fixed by the agent files)")
    s.add_argument("--clear-role", action="append", default=[])
    s.add_argument("--reset", action="store_true", help="drop the old config first")
    s.set_defaults(fn=cmd_set)
