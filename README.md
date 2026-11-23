# lj-stack

Provider-agnostic agent plugin: `ljs` CLI (verification ladder, evidence, guard), role agents (plan, code, qa, reviewer, ask) and the `ljs-loop` skill. Neutral sources live in `src/`; `make build` generates `dist/claude`.

## Install (Claude Code, local marketplace)

```
claude plugin marketplace add /path/to/lj-stack
claude plugin install lj-stack@lj-stack
```

In a new project run `/lj-stack:ljs-setup` (detects the stack, confirms the ladder, writes `.ljs/`, sets the model per role), then `/lj-stack:ljs-doctor` to check it, then `/lj-stack:ljs-loop <task>`. Models are configured with `ljs models set`; to bake them into the agent files use `python3 adapters/claude/generate.py --models FILE --out DIR`.

## Development

- `make test` runs the string lint, drift check and unit tests.
- `make build` regenerates `dist/claude`; `make validate-claude` runs `claude plugin validate`.
