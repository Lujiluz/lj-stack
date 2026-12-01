---
name: ljs-lint-create
description: Create a custom lint rule for a repo convention (a Go analyzer, an ESLint rule, an ast-grep rule, or a grep script) with red/green proof, wired into the verification ladder. Use when the user wants a rule enforced mechanically, or when setup step 2c picks one.
---
# ljs-lint-create: custom lint rule

You drive a short conversation and write the rule logic and its fixtures. Everything deterministic is done by `{{cli}} lint ...`. Always pass `--repo <checkout>`. Never edit `.ljs/ladder.json` by hand: the CLI writes `lint_rules` and the layers.

## Steps

1. **Understand.** Restate the rule in one sentence. Ask for at least one example that must be flagged and one that must pass; every exception in the description becomes its own test case. The id is `^[a-z][a-z0-9-]*$`.
2. **Config first.** Check whether a built-in rule is enough (`no-restricted-imports`, `no-restricted-syntax`, `forbidigo`, `depguard`). If yes, write the config, register it with `{{cli}} lint register <id> --engine config`, and go to step 7. Do not write code for something configuration can do.
3. **Pick the engine.** `{{cli}} lint engines --json`. Prefer the native engine of the language (`golangci-analyzer` for Go, `eslint-rule` for JS/TS) over `ast-grep`, and `ast-grep` over `grep`. A TS rule that needs type information is out of scope: say so and offer a syntax-only version. Ask only when more than one engine fits. If `ast-grep` is chosen but `sg` is missing, offer to install it or fall back to `grep`.
4. **Scaffold.** `{{cli}} lint new <id> --engine E [--dir D] [--desc "..."]`. It never overwrites files and prints the next step. A Go module plugin needs `go get` for its dependencies: ask the user before running it (network).
5. **Fixtures first, prove red.** Write the flagged and passing cases before the logic, then `{{cli}} lint test <id> --expect-red`. It must fail for the right reason (expectation not met, not a compile error). Only then is `proof.red` recorded.
6. **Implement, prove green.** Fill in the rule until `{{cli}} lint test <id>` passes. It refuses green without red and checks the minimum case counts.
7. **Wire.** `{{cli}} lint wire <id>` prints the exact snippet; you apply it to the config file (the CLI does not edit YAML or JS). Then `{{cli}} lint wire <id> --verify` checks the rule is active in the effective config and writes the `lint-rules` layer and, for scan engines, the findings layer.
8. **Run on the repo.** Run the findings layer (`{{cli}} run <feature> <layer>` in a loop, or the layer command directly). If the rule flags existing code, show the count and examples and ask: fix now, accept into the baseline (`{{cli}} lint accept <id>`), or narrow the scope. Never accept silently.
9. **Summarize.** List the files created or changed, the layers added and the findings accepted. Inside a loop, the attempt must justify the gate files touched (`.golangci.yml`, `eslint.config.*`, `.ljs/lint/**`).

## Rules

- A rule without red proof is not trusted. Do not weaken a case to make it pass.
- Comments in new code stay short: a doc comment is at most 4 lines.
- Commits are the user's: you never commit.
