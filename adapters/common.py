import os
import re
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "core"))
import ljs_models  # noqa: E402

VERSION = "0.9.1"
SRC = os.path.join(ROOT, "src")
LINK_WRAPPER = '#!/bin/sh\nexec python3 "$(dirname "$(readlink -f "$0")")/../core/{}" "$@"\n'
WRAPPER = '#!/bin/sh\nexec python3 "$(dirname "$0")/../core/{}" "$@"\n'


def read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def render(text, placeholders):
    """Substitute placeholders (two passes, so snippets may use them); any {{...}} left over is an error (D-29)."""
    for _ in range(2):
        for k, v in placeholders.items():
            text = text.replace(k, v)
    left = re.findall(r"\{\{[^}]*\}\}", text)
    if left:
        raise SystemExit(f"unresolved placeholders: {sorted(set(left))}")
    return text


def split_front(text):
    m = re.match(r"---\n(.*?)\n---\n(.*)", text, re.S)
    if not m:
        raise SystemExit("missing frontmatter")
    meta = {}
    for line in m.group(1).splitlines():
        k, _, v = line.partition(":")
        meta[k.strip()] = v.strip()
    return meta, m.group(2)


def src_files(kind, suffix=".md"):
    """Yield (name, path) of the neutral sources in src/<kind>, sorted."""
    d = os.path.join(SRC, kind)
    for name in sorted(os.listdir(d)):
        if name.endswith(suffix):
            yield name, os.path.join(d, name)


def skill_files():
    """Yield (dir name, SKILL.md path) for every skill under src/skills, sorted."""
    for d in sorted(os.listdir(os.path.join(SRC, "skills"))):
        sk = os.path.join(SRC, "skills", d, "SKILL.md")
        if os.path.isfile(sk):
            yield d, sk


def skill_tree():
    """Yield (relative path under skills/, source path) for every file of every skill, sorted."""
    base = os.path.join(SRC, "skills")
    for d, _ in skill_files():
        for dp, dns, fns in os.walk(os.path.join(base, d)):
            dns.sort()
            for fn in sorted(fns):
                full = os.path.join(dp, fn)
                yield os.path.relpath(full, base).replace(os.sep, "/"), full


def notice():
    """Content of the root NOTICE (third-party attribution), shipped in every dist."""
    return read(os.path.join(ROOT, "NOTICE"))


def license_text():
    """Content of the root LICENSE (MIT), shipped in every dist."""
    return read(os.path.join(ROOT, "LICENSE"))


def role_of(meta):
    role = meta["name"].replace("ljs-", "", 1)
    if ljs_models.ROLE_TIERS.get(role) != meta["tier"]:
        raise SystemExit(f"{meta['name']}: tier {meta['tier']!r} does not match ljs_models.ROLE_TIERS")
    return role


def runtime_files(wrapper=WRAPPER):
    """Return {rel: (content, exe)} for core/ and packs/ plus the bin wrappers."""
    files = {"bin/ljs": (wrapper.format("ljs.py"), True), "bin/ljs-guard": (wrapper.format("guard.py"), True)}
    for top in ("core", "packs"):
        for dp, dns, fns in os.walk(os.path.join(ROOT, top)):
            dns[:] = sorted(d for d in dns if d != "__pycache__")
            for fn in sorted(fns):
                if fn.endswith(".pyc") or fn == ".gitkeep":
                    continue
                full = os.path.join(dp, fn)
                rel = os.path.relpath(full, ROOT).replace(os.sep, "/")
                files[rel] = (read(full), os.access(full, os.X_OK))
    return files


def on_disk(out):
    found = {}
    for dp, dns, fns in os.walk(out):
        dns[:] = [d for d in dns if d != "__pycache__"]
        for fn in fns:
            full = os.path.join(dp, fn)
            found[os.path.relpath(full, out).replace(os.sep, "/")] = (read(full), os.access(full, os.X_OK))
    return found


def comparable(entry):
    """Drop the exec bit on Windows, where os.access(X_OK) is true for every file."""
    if entry is not None and os.name == "nt":
        return entry[0]
    return entry


def option(argv, name):
    return argv[argv.index(name) + 1] if name in argv else None


def load_models_arg(argv, provider):
    """Return the models config from --models FILE (validated for `provider`), or None."""
    path = option(argv, "--models")
    if not path:
        return None
    try:
        cfg = ljs_models.load_config(path)
        errs = ljs_models.validate(cfg, provider) if cfg else ["no such file"]
    except ljs_models.ModelsError as e:
        errs = [str(e)]
    if errs:
        raise SystemExit("--models: " + "; ".join(errs))
    return cfg


def run(argv, build, default_out, label, provider):
    """Shared CLI: --check, --models FILE, --out DIR around build(cfg)."""
    want = build(load_models_arg(argv, provider))
    out = option(argv, "--out") or default_out
    if "--check" in argv:
        have = on_disk(out) if os.path.isdir(out) else {}
        bad = sorted(k for k in set(want) | set(have) if comparable(want.get(k)) != comparable(have.get(k)))
        for k in bad:
            print(f"drift: {label}/{k}", file=sys.stderr)
        return 1 if bad else 0
    shutil.rmtree(out, ignore_errors=True)
    for rel, (content, exe) in want.items():
        path = os.path.join(out, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.chmod(path, 0o755 if exe else 0o644)
    print(f"generated {len(want)} files in {os.path.relpath(out, ROOT)}")
    return 0
