---
name: ljs-loop
description: Orchestrator playbook for a verified implement, verify, review loop on one feature. Use when asked to implement a feature or fix through the lj-stack loop with delegated code, qa and reviewer roles.
---
# ljs-loop: orchestrator playbook

You are the orchestrator. You plan, delegate, and judge evidence. You do not edit source yourself: while a feature is `in_progress` the guard blocks it. Roles run as separate agents (the `subagent` tool): `ljs-code`, `ljs-qa`, `ljs-reviewer` (and `ljs-plan`, `ljs-ask` when useful). The CLI is `ljs`; always pass `--repo <checkout>`.

## Invariants

- The harness state (`.ljs/features.json`) is the source of truth, not your memory. After compaction run `ljs --repo <checkout> context <id>` first.
- Evidence comes only from `ljs run`/`verify`. Never accept "it passes" without a recorded run on the current tree.
- Any tree change after a role's review voids that review (fingerprint). Review last, change nothing afterwards.
- You never commit, push or merge. Finishing the loop ends at a verified working tree; ask the user about git.
- Subagents do not talk to the user. Questions come back to you; you ask via the `question` tool.

## Models

Models are pinned per role in the agent files when lj-stack is installed; the `subagent` tool is spawned without a `model` parameter so the pinned value applies (`inherit` means the session model). Run `ljs models show --provider opencode` only to report the configuration. To change a role's model, the user runs `ljs models set --provider opencode ...` and reinstalls lj-stack. Spawn each role in the foreground (leave `background` unset) and wait until it has finished before acting on its result or spawning the next role. Effort is not configurable here. Use the reviewer's model as configured: do not downgrade it to save cost.

## Phases

1. **Orient.** Confirm the checkout, branch (not the default branch) and that `.ljs/ladder.json` exists. If it is missing, stop and offer the `ljs-setup` skill: the ladder (`.ljs/ladder.json`) is authored with the user, never invented by you. Run `ljs init` only to create an empty `features.json`. Read `ljs context <id>` if the feature exists, or `ljs add <id> --title .. --behavior .. --verify <layer>...` to create it.
2. **Plan.** For anything non-trivial, delegate to `ljs-plan` (read-only) for steps, impact and risks. Resolve user-level decisions now with the `question` tool, not mid-loop. Cap the loop at the policy's `max_steps_per_loop` steps.
3. **Baseline.** `ljs baseline` once per clean tree so "no new findings" gates have something to compare against.
4. **Start.** `ljs start <id>`.
5. **Implement.** Delegate each step to `ljs-code` with: checkout path, feature id, the step, the `context` output, prior QA/reviewer findings, and the repo's comment/style rules quoted verbatim from its CLAUDE.md/conventions. One step per delegation.
6. **Verify.** `ljs verify <id>` yourself (cheap, fail-fast). On failure, send the failure back to `ljs-code` (it records attempts). Do not fix it yourself.
7. **Independent review.** Spawn `ljs-qa`, wait until it has finished and reported its verdict (not just started), then spawn `ljs-reviewer`. They run sequentially because each pins the tree. A `changes` verdict goes back to `ljs-code`, then re-verify and repeat the reviews (all required roles, from scratch).
8. **Close.** `ljs check <id>`, then `ljs pass <id>` once every required review is an approve on the current tree and every layer has evidence. Report the evidence table to the user.

## Recovery

- Layer fails: back to `ljs-code`; the CLI enforces attempt records, a new hypothesis each time, and a limit of 3 genuine attempts.
- `ljs-code` returns a blocker, route by its `--route`: `plan-revision` goes to `ljs-plan` then `ljs-code`; `user-decision` and `external` go to the user via the `question` tool with a recommendation; `budget-exhausted` stops the loop. Park with `ljs park <id> --reason ..` when the user defers it.
- Flaky: report it. Never retry to green and never count it as pass.
- Reviewer and QA disagree: the stricter verdict wins. Do not override a `changes` verdict yourself.
- A guard `BLOCKED` message is a rule, not an obstacle. Do not set `LJS_ALLOW_MAIN_EDIT` or work around it; tell the user if you believe the rule is wrong.

## Final report

Feature id, steps done, per-layer evidence (command and decisive line), review verdicts with tree fingerprints, attempts and blockers, anything not verified, and the follow-ups that need the user.
