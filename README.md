# lj-stack

Provider-agnostic agent plugin: `ljs` CLI (verification ladder, evidence, guard), role agents (plan, code, qa, reviewer, ask) and the `ljs-loop` skill. Neutral sources live in `src/`; `make build` generates `dist/claude` and `dist/opencode`.

## Install (Claude Code, local marketplace)

```
claude plugin marketplace add /path/to/lj-stack
claude plugin install lj-stack@lj-stack
```

In a new project run `/lj-stack:ljs-setup` (detects the stack, confirms the ladder, writes `.ljs/`, sets the model per role), then `/lj-stack:ljs-doctor` to check it, then `/lj-stack:ljs-loop <task>`. Models are configured with `ljs models set`; to bake them into the agent files use `python3 adapters/claude/generate.py --models FILE --out DIR`.

## Install (opencode)

```
python3 dist/opencode/install.py                  # global: ~/.config/opencode + ~/.local/share/lj-stack/opencode, ljs/ljs-guard in ~/.local/bin
python3 dist/opencode/install.py --project REPO   # only REPO/.opencode (added to .git/info/exclude)
python3 dist/opencode/install.py --dry-run        # print the plan, write nothing
python3 dist/opencode/install.py --uninstall      # remove what lj-stack installed (edited files are kept and reported)
```

Options: `--bin-dir DIR`, `--models FILE` (default `~/.config/lj-stack/models-opencode.json`), `--force`. Running it twice prints `0 changed`. Pick models with `ljs models set --provider opencode ...` and re-run the installer. The guard is the `lj-stack-guard` plugin (it calls `core/guard.py`); it needs python3 on PATH or `LJS_PYTHON`. Design: `luji-personal-vault/lj-stack/12-adapter-opencode.md`.

## Development

- `make test` runs the string lint, drift check and unit tests.
- `make build` regenerates `dist/claude` and `dist/opencode`; `make validate-claude` runs `claude plugin validate`.
