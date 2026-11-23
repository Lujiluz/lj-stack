---
name: ljs-setup
description: Interactive setup wizard for lj-stack in a repo. Detects the stack, proposes and confirms the verification ladder, protected paths, checks, reviewer conventions and the model per role. Use when a repo has no .ljs/ladder.json, or to revise the setup.
---
# ljs-setup: setup wizard

You drive a short conversation. Everything deterministic is done by `{{cli}} setup ...` and `{{cli}} models ...`; you only ask, explain and confirm. Always pass `--repo <checkout>`. Never invent a command: propose only what `plan` printed or what the user typed. Ask with {{tool:ask}}, one topic at a time, each with a recommendation. Nothing is written until step 6.

## Steps

1. **Detect.** `{{cli}} setup detect --json`. Report the packs found, repo commands (Makefile targets, npm scripts) and convention sources. If `subprojects` is non-empty and no pack matched at the root, ask which sub-project to set up and re-run with `--repo <subdir>` (a monorepo gets one ladder per sub-project). If no pack matched at all, explain that only generic layers exist: ask the user for each layer command and pass them with `--set LAYER=command`. If `has_ladder` is true, say you are revising it: existing choices win and are kept.
2. **Ladder.** `{{cli}} setup plan` (add `--json` if you want the sources). Show each layer with its command and where it came from. The layers: S* static (build, vet, lint), B* behavior (tests, coverage), A* artifact (image, vulnerability scan). Ask which layers to keep (`--skip L`), and whether any command should change (`--set L=cmd`). A tool that is not installed is better skipped than kept red.
3. **Probe (optional).** Offer `{{cli}} setup probe` to run each command once. A failing command is information: ask whether to fix the tool, change the command, or skip the layer. Do not probe slow layers (docker builds) unless the user agrees. Coverage: the default bar is 0 (record only); ask whether to set a real one (`--bar B1=60`).
4. **Checks and protection.** Explain the opt-in checks: `pin` (version pins from the pack), `comments` (comment rules from the pack), `toplevel`. Ask which to enable (`--checks pin,comments`). Show the protected paths (generated output, secrets) and ask for additions (`--protect GLOB`). The guard blocks edits to these during a loop.
5. **Conventions.** If `convention_sources` is non-empty, read that file and write `.ljs/conventions.md` yourself: a concise checklist of the repo's rules a reviewer can verify one by one (style, layering, comment rules, forbidden patterns), in the repo's own words. Show it and ask for corrections. `--conventions-from` takes the repo's source docs (`CLAUDE.md`/`AGENTS.md`) only: never `.ljs/conventions.md`, which is the output (the CLI refuses it). If you write `conventions.md` yourself, do not pass any `--conventions-from`; `apply` keeps an existing file. Without an LLM or when in doubt, `apply` runs the deterministic fallback that copies rule bullets. If there is no source, say so and offer to write rules with the user.
6. **Apply.** Run `{{cli}} setup apply` with the collected flags (`--set`, `--skip`, `--bar`, `--checks`, `--protect`, `--conventions-from FILE` when you wrote a file elsewhere; add `--baseline` only if the user wants it now, it runs every no-new-findings layer). It is idempotent: show the result. Never hand-edit the ladder JSON when a flag exists.
7. **Models.** `{{cli}} models show`. Ask which models the user's account really has; never guess. Then `{{cli}} models set --available a,b,c [--budget large|medium|small] [--role role=model[:effort]]`. Defaults: reviewer on a strong model, implementer on a mid-tier, ask on the cheapest. Budget shifts effort one step. Models missing from the list fall back to `inherit`.
8. **Doctor.** Run `{{cli}} doctor` and fix what fails. Summarize what was written, what is still a warning, and tell the user the next step: `/ljs-loop <task>`. Remind them that commits are theirs: you never commit.

## Rules

- A decision the user has not confirmed is not applied. Defaults are proposals.
- Do not edit `.ljs/ladder.json` through the edit tools: the guard treats it as a gate file. Use `{{cli}} setup apply`.
- Re-running is safe. To start over, `--reset` on `plan`/`apply`, after asking.
