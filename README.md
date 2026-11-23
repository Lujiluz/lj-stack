# lj-stack

Provider-agnostic agent plugin: `ljs` CLI (verification ladder, evidence, guard), role agents (plan, code, qa, reviewer, ask) and the `ljs-loop` skill. Neutral sources live in `src/`; `make build` generates `dist/claude`.

## Install (Claude Code, local marketplace)

```
claude plugin marketplace add /path/to/lj-stack
claude plugin install lj-stack@lj-stack
```

Then, in a project that has `.ljs/ladder.json`, run `/lj-stack:ljs-loop <task>`.

## Development

- `make test` runs the string lint, drift check and unit tests.
- `make build` regenerates `dist/claude`; `make validate-claude` runs `claude plugin validate`.
