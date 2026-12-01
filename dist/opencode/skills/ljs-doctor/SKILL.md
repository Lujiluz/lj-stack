---
name: ljs-doctor
description: Check that lj-stack is set up correctly in this repo (ladder, tools on PATH, baseline, guard, conventions, models) and explain how to fix each problem.
---
# ljs-doctor

Run `ljs --repo <checkout> doctor` (add `--json` to parse it). It is read-only. Report each failure and warning with its fix:

- `ladder` fail: no or invalid `.ljs/ladder.json`; run the `ljs-setup` skill.
- `layer X` fail: the command is not on PATH; install the tool or change it with `ljs setup apply --set X=cmd`, or `--skip X`.
- `baseline` warn: run `ljs baseline` on a clean tree.
- `guard` fail: a protected path is not blocked; check `protected_paths` in the ladder.
- `conventions` warn: the reviewer falls back to general principles; run `ljs setup conventions`.
- `models` warn/fail: run `ljs models set --available ...`.

Offer to apply the fixes that are commands; do not edit files by hand.
