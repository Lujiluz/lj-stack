# Changelog

All notable changes to lj-stack are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). lj-stack is pre-1.0: a minor release can change things you have to act on, and "Upgrade notes" says so.

## [0.9.1] - 2026-12-12

### Changed

- `README.md` restructured for first-time users: table of contents, a how-it-works flow, a table of the key terms, language and pack support, expected output in the quick start, an updating and uninstalling table, and a troubleshooting table.
- `tests/test_readme_commands.py`: the installer-flag check needs at least 2 flags in the README instead of 3.

## [0.9.0] - 2026-12-08

First public release. lj-stack is a plugin for coding agents (Claude Code and opencode) that makes the agent prove its work: a plan, code, your project's own checks, then independent QA and review, with the results recorded under `.ljs/`. See `README.md` for what it does and how to install it.

### Added

- `ljs migrate [--check] [--dry-run]`: upgrades the schema of `.ljs/ladder.json` and `.ljs/features.json`. It backs up the originals to the cache directory first, and running it twice is safe.
- `ljs --version`: prints the plugin version.
- `ljs doctor` prints a version line, reports a FAIL when a `.ljs/` file has an old or newer schema than this lj-stack reads, and a WARN for keys it does not know (for example from a newer lj-stack).
- `ljs setup import-features <path> [--dry-run]`, and a wizard step in `/ljs-setup` that offers to import an existing JSON feature list (`feature_list.json`, `feature-list.json` or `features.json`, at the root or one directory down). Open items become `not_started` tasks; items marked done are only listed in `archived_summary` as not verified by lj-stack. The original file is never changed.
- MIT `LICENSE`, shipped with the opencode install too. `NOTICE` credits the pstack skills this repo adapts.
- `README.md` as the user guide: requirements, install for both tools, a guide to the skills and sub agents, quick start, model config, updating, uninstall, troubleshooting.

### Changed

- `ljs models set --role` now rejects an `:effort` suffix (`role=model:effort`) with an error. Effort was never applied: Claude Code cannot change it at spawn and opencode does not support it, so it comes from the agent files. Old `models.json` files with an `effort` key still load.
- `ladder.schema.json` is in sync with what the validator accepts.
- The test suite no longer writes under the real cache and config directories (`make test-clean-home` checks this).

### Upgrade notes

- Nothing to do if you already ran `/ljs-setup` on 0.8.1: schemas are unchanged. Run `ljs migrate --check` to confirm; it exits 0 when `.ljs/` is current.
- Starting with this release, `.ljs/` files carry a schema version that lj-stack checks. A file from a newer lj-stack is refused until you update lj-stack.
- The model config in `~/.config/lj-stack/` is not touched by `ljs migrate`. If `ljs models show` reports an old schema, run `ljs models set` again.

## Earlier versions

0.1.0 to 0.8.1 were internal and were not tagged or released. In short: the `ljs` evidence CLI, Go pack and edit guard; the Claude Code plugin with the five role agents; setup wizard, model config and doctor; Node/TypeScript and Next.js packs (0.4.0); custom lint rules (0.5.0); the opencode adapter and installer (0.6.0); verify layers (0.7.0); formal verification layer (0.8.0); opencode install check in doctor and atomic `ljs lint new` (0.8.1).

[0.9.0]: https://github.com/Lujiluz/lj-stack/releases/tag/v0.9.0
