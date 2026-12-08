#!/usr/bin/env python3
"""Install lj-stack for opencode from this dist directory.

  install.py [--project REPO] [--bin-dir DIR] [--models FILE] [--force] [--dry-run] [--uninstall]
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PARTS = ("agents", "commands", "skills", "plugins")
RUNTIME_PARTS = ("bin", "core", "packs")
LINKS = ("ljs", "ljs-guard")
EXCLUDE_LEGACY = "/.opencode/"
EXCLUDE_BEGIN = "# lj-stack begin (managed by install.py)"
EXCLUDE_END = "# lj-stack end"


def xdg(var, fallback):
    return os.environ.get(var) or os.path.join(os.path.expanduser("~"), fallback)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def disk_hash(path):
    """Hash of a file, 'link:<target>' for a symlink, None when absent."""
    if os.path.islink(path):
        return "link:" + os.readlink(path)
    if os.path.isfile(path):
        with open(path, "rb") as fh:
            return sha(fh.read())
    return None


def walk(base, parts):
    for part in parts:
        for dp, dns, fns in os.walk(os.path.join(base, part)):
            dns[:] = sorted(d for d in dns if d != "__pycache__")
            for fn in sorted(fns):
                full = os.path.join(dp, fn)
                yield os.path.relpath(full, base).replace(os.sep, "/"), full


def pin_model(rel, data, roles):
    """Insert `model:` after `mode: subagent` for an agent file when its role has a pinned model."""
    if not rel.startswith("agents/") or roles is None:
        return data
    role = os.path.basename(rel)[: -len(".md")].replace("ljs-", "", 1)
    model = roles.get(role, {}).get("model")
    if not model or model == "inherit":
        return data
    text = data.decode("utf-8").replace("\nmode: subagent\n", f"\nmode: subagent\nmodel: {model}\n", 1)
    return text.encode("utf-8")


def load_roles(path):
    """Resolve per-role models from a models-opencode.json, or None when there is none."""
    sys.path.insert(0, os.path.join(HERE, "core"))
    import ljs_models
    path = path or ljs_models.config_path("opencode")
    if not os.path.isfile(path):
        return None
    try:
        cfg = ljs_models.load_config(path, "opencode")
    except ljs_models.ModelsError as e:
        raise SystemExit(f"--models: {e}")
    return ljs_models.resolve("opencode", cfg)


def desired_config(base, roles):
    out = {}
    for rel, full in walk(HERE, CONFIG_PARTS):
        with open(full, "rb") as fh:
            out[os.path.join(base, rel)] = (pin_model(rel, fh.read(), roles), os.access(full, os.X_OK))
    return out


def desired_runtime(runtime, bin_dir):
    out = {}
    extra = [(n, os.path.join(HERE, n)) for n in ("VERSION", "LICENSE", "NOTICE")]
    for rel, full in list(walk(HERE, RUNTIME_PARTS)) + extra:
        with open(full, "rb") as fh:
            out[os.path.join(runtime, rel)] = (fh.read(), os.access(full, os.X_OK))
    for name in LINKS:
        out[os.path.join(bin_dir, name)] = ("link:" + os.path.join(runtime, "bin", name), False)
    return out


def want_hash(content):
    return content if isinstance(content, str) else sha(content)


def load_manifest(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def plan(desired, old, force):
    """Return [(op, path, note)] where op is write|skip|refuse|remove|keep."""
    acts = []
    for path, (content, _) in desired.items():
        have, new = disk_hash(path), want_hash(content)
        if have == new:
            acts.append(("skip", path, ""))
        elif have is None:
            acts.append(("write", path, "new"))
        elif path in old and old[path] == have:
            acts.append(("write", path, "upgrade"))
        elif force:
            acts.append(("write", path, "forced"))
        elif path in old:
            acts.append(("refuse", path, "edited since install (use --force)"))
        else:
            acts.append(("refuse", path, "exists and is not from lj-stack (use --force)"))
    for path, h in old.items():
        if path in desired:
            continue
        have = disk_hash(path)
        if have is None:
            continue
        acts.append(("remove", path, "dropped") if have == h else ("keep", path, "edited, left in place"))
    return acts


def apply_write(path, content, exe):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.lexists(path):
        os.remove(path)
    if isinstance(content, str):
        os.symlink(content[len("link:"):], path)
        return
    with open(path, "wb") as fh:
        fh.write(content)
    os.chmod(path, 0o755 if exe else 0o644)


def prune(path, stop):
    d = os.path.dirname(path)
    while d.startswith(stop + os.sep):
        shutil.rmtree(os.path.join(d, "__pycache__"), ignore_errors=True)
        try:
            os.rmdir(d)
        except OSError:
            return
        d = os.path.dirname(d)


def sync(desired, manifest_path, force, dry, extra, stops):
    """Apply the plan for one manifest; returns (changed, refused)."""
    old = load_manifest(manifest_path).get("files", {})
    acts = plan(desired, old, force)
    changed = refused = 0
    files = {}
    for op, path, note in acts:
        if op == "skip":
            files[path] = want_hash(desired[path][0])
            continue
        if op == "keep":
            refused += 1
            files[path] = old[path]
        elif op == "refuse":
            refused += 1
            if path in old:
                files[path] = old[path]
        else:
            changed += 1
            if op == "write" and not dry:
                apply_write(path, *desired[path])
            if op == "write":
                files[path] = want_hash(desired[path][0])
            if op == "remove" and not dry:
                os.remove(path)
                for stop in stops:
                    prune(path, stop)
        print(f"{'would ' if dry else ''}{op:<7} {path}" + (f"  ({note})" if note else ""))
    if not dry and files:
        os.makedirs(os.path.dirname(manifest_path), exist_ok=True)
        with open(manifest_path, "w", encoding="utf-8") as fh:
            json.dump(dict(extra, files=files), fh, indent=2, sort_keys=True)
            fh.write("\n")
    return changed, refused


def uninstall(manifest_path, stops, dry):
    """Remove manifest files whose hash still matches; returns (removed, left)."""
    m = load_manifest(manifest_path)
    if not m:
        print(f"nothing to uninstall (no manifest at {manifest_path})")
        return 0, 0
    removed = left = 0
    remaining = {}
    for path, h in sorted(m.get("files", {}).items()):
        have = disk_hash(path)
        if have is None:
            continue
        if have != h:
            left += 1
            remaining[path] = h
            print(f"kept    {path}  (edited, left in place)")
            continue
        removed += 1
        print(f"{'would ' if dry else ''}remove  {path}")
        if not dry:
            os.remove(path)
            for stop in stops:
                prune(path, stop)
    if not dry:
        if remaining:
            m["files"] = remaining
            with open(manifest_path, "w", encoding="utf-8") as fh:
                json.dump(m, fh, indent=2, sort_keys=True)
                fh.write("\n")
        else:
            os.remove(manifest_path)
    return removed, left


def exclude_path(repo):
    r = subprocess.run(["git", "-C", repo, "rev-parse", "--git-path", "info/exclude"], capture_output=True, text=True)
    if r.returncode != 0:
        return None
    out = r.stdout.strip()
    return out if os.path.isabs(out) else os.path.join(repo, out)


def exclude_entries(repo, cfg_paths):
    """Exclude lines for what lj-stack installs: files, and whole dirs under skills/. User files stay tracked."""
    base = os.path.join(repo, ".opencode")
    out = set()
    for p in cfg_paths:
        parts = os.path.relpath(p, base).replace(os.sep, "/").split("/")
        if parts[0] == "skills" and len(parts) > 2:
            out.add("/.opencode/skills/" + parts[1] + "/")
        else:
            out.add("/.opencode/" + "/".join(parts))
    return sorted(out)


def strip_block(lines, legacy):
    """Lines without the managed block (and without the old whole-dir line when `legacy`)."""
    out, skip = [], False
    for ln in lines:
        if ln == EXCLUDE_BEGIN:
            skip = True
        elif ln == EXCLUDE_END:
            skip = False
        elif not skip and not (legacy and ln == EXCLUDE_LEGACY):
            out.append(ln)
    return out


def write_lines(path, lines):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("".join(ln + "\n" for ln in lines))


def add_exclude(repo, entries, legacy, dry):
    """Keep one managed block of `entries` in info/exclude; drops the old `/.opencode/` line when `legacy`."""
    path = exclude_path(repo)
    if path is None:
        print("warning: not a git repo, installed files not excluded", file=sys.stderr)
        return False
    have = open(path, encoding="utf-8").read().splitlines() if os.path.isfile(path) else []
    want = strip_block(have, legacy) + [EXCLUDE_BEGIN] + entries + [EXCLUDE_END]
    if want != have and not dry:
        write_lines(path, want)
    if want != have:
        print(f"{'would update' if dry else 'updated'} {path} ({len(entries)} lj-stack entries)")
    return True


def drop_exclude(repo):
    """Remove the managed block; the old `/.opencode/` line goes too only when no block was ever written."""
    path = exclude_path(repo)
    if path and os.path.isfile(path):
        lines = open(path, encoding="utf-8").read().splitlines()
        write_lines(path, strip_block(lines, EXCLUDE_BEGIN not in lines))


def parse(argv):
    opts = {"project": None, "bin_dir": None, "models": None, "force": False, "dry": False, "un": False}
    flags = {"--force": "force", "--dry-run": "dry", "--uninstall": "un"}
    values = {"--project": "project", "--bin-dir": "bin_dir", "--models": "models"}
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in flags:
            opts[flags[a]] = True
        elif a in values and i + 1 < len(argv):
            opts[values[a]] = argv[i + 1]
            i += 1
        else:
            raise SystemExit(__doc__)
        i += 1
    return opts


def bin_warning(bin_dir):
    paths = [os.path.realpath(p) for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    if os.path.realpath(bin_dir) not in paths:
        print(f"warning: {bin_dir} is not on PATH. Add it:\n  export PATH=\"{bin_dir}:$PATH\"", file=sys.stderr)


def main(argv):
    o = parse(argv)
    runtime = os.path.join(xdg("XDG_DATA_HOME", ".local/share"), "lj-stack", "opencode")
    config = os.path.join(xdg("XDG_CONFIG_HOME", ".config"), "opencode")
    bin_dir = os.path.abspath(os.path.expanduser(o["bin_dir"])) if o["bin_dir"] else os.path.join(os.path.expanduser("~"), ".local", "bin")
    repo = os.path.realpath(o["project"]) if o["project"] else None
    main_manifest = os.path.join(runtime, "install-manifest.json")
    proj_manifest = repo and os.path.join(runtime, "projects", sha(repo.encode())[:8] + ".json")
    cfg_base = os.path.join(repo, ".opencode") if repo else config

    if o["un"]:
        if repo:
            added = load_manifest(proj_manifest).get("exclude_added")
            _, left = uninstall(proj_manifest, [repo], o["dry"])
            if not o["dry"] and not left and added:
                drop_exclude(repo)
        else:
            _, left = uninstall(main_manifest, [config, runtime], o["dry"])
            if not o["dry"] and not left:
                try:
                    os.rmdir(runtime)
                except OSError:
                    print(f"note: {runtime} still holds project manifests, left in place")
        print("uninstall: some files were left" if left else "uninstall: clean")
        return 1 if left else 0

    roles = load_roles(o["models"])
    cfg = desired_config(cfg_base, roles)
    rt = desired_runtime(runtime, bin_dir)
    version = open(os.path.join(HERE, "VERSION")).read().strip()
    if repo:
        prev = load_manifest(proj_manifest).get("exclude_added", False)
        added = add_exclude(repo, exclude_entries(repo, cfg), prev, o["dry"]) or prev
        c1, r1 = sync(rt, main_manifest, o["force"], o["dry"], {"version": version, "target": "global"}, [runtime])
        extra = {"version": version, "target": repo, "exclude_added": added}
        c2, r2 = sync(cfg, proj_manifest, o["force"], o["dry"], extra, [repo])
        changed, refused = c1 + c2, r1 + r2
    else:
        both = dict(cfg)
        both.update(rt)
        changed, refused = sync(both, main_manifest, o["force"], o["dry"], {"version": version, "target": "global"}, [config, runtime])
    if not o["dry"]:
        bin_warning(bin_dir)
    print(f"{changed} changed" + (f", {refused} refused" if refused else ""))
    return 1 if refused else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
