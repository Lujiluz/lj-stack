---
name: ljs-doctor
description: Check that lj-stack is set up correctly in this repo (ladder, tools on PATH, baseline, guard, conventions, models) and explain how to fix each problem.
---
# ljs-doctor

Run `{{cli}} --repo <checkout> doctor` (add `--json` to parse it). It is read-only. Report each failure and warning with its fix:

- `ladder` fail: no or invalid `.ljs/ladder.json`; run the `ljs-setup` skill.
- `layer X` fail: the command is not on PATH; install the tool or change it with `{{cli}} setup apply --set X=cmd`, or `--skip X`.
- `baseline` warn: run `{{cli}} baseline` on a clean tree.
- `guard` fail: a protected path is not blocked; check `protected_paths` in the ladder.
- `conventions` warn: the reviewer falls back to general principles; run `{{cli}} setup conventions`.
- `skill X` fail: the layer's `skill` dir lacks `SKILL.md`, its `name` differs from the dir name, or the first `run` command is not an executable script inside the dir; fix the skill (re-run `/init-verification-ladder`) or drop `skill` from the layer.
- `requires X` fail/warn: a tool the layer needs is missing (fail when the layer is in `default_verify`, warn otherwise); install it, or set the layer aside with `{{cli}} setup apply --skip X`.
- `verify doctor X` warn: the skill's own `scripts/doctor.sh` failed; the message is its last output line (often a stopped docker daemon or a leftover container). Fix the machine state and re-run doctor.
- `formal X/id` warn: a registered formal check has no red+green proof (run `{{cli}} formal prove X id`), its `covers` globs match no file (fix with `{{cli}} formal register`), or it is stale because covered files changed after its sync point (run `/maintain-formal-verification-ladder`, then `{{cli}} formal stamp`). `{{cli}} formal status` shows the same per check.
- `models` warn/fail: run `{{cli}} models set --available ...`.

Offer to apply the fixes that are commands; do not edit files by hand.
