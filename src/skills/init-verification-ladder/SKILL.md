---
name: init-verification-ladder
description: "Generate a project-local verification skill that drives your app the way a user does (any language, framework, or platform) and register it as a ladder layer. Use for /init-verification-ladder, \"make a verify skill for this repo\", or when a project has no scripted way to prove UI/CLI/service behavior."
---

# Init a verification ladder layer

Every serious project needs a scripted way to drive the real app and prove behavior: launch it, exercise a feature the way a user would, and capture evidence. This skill generates that as a project-local skill (`{{path:project_skills}}/verify-<app>/`) tailored to the repo, then registers it as a ladder layer so `{{cli}} run` can execute it. You write the generator's output for the next agent, not for a human: it will be read cold, mid-task, by an agent that has never seen the app.

## 1. Interview the repo, not the user

Answer these from the codebase and only ask the user what you cannot observe:

- **Surface:** what does a user actually touch? A web UI, a CLI/TUI, a desktop app, an API, a mobile app, a library? A repo can have several; pick the primary one and note the rest.
- **Run:** how does the app start locally? Prefer the repo's own documented dev command (package scripts, Makefile, README quickstart). Note ports, env vars, seed data, auth.
- **Drive:** how can an agent interact with it programmatically? Existing harnesses first — Playwright/Cypress specs, expect scripts, PTY helpers, curl-able endpoints, a debug port. Only then pick a generic recipe: browser/CDP for web and Electron, a tmux/PTY harness for CLI/TUI, plain HTTP for services.
- **Observe:** what evidence can be captured? Screenshots, terminal transcripts, response bodies, logs, exit codes, DB state.
- **Isolate:** can two instances run side by side (ports, data dirs, profiles)? If not, say so in the generated skill: refusing to double-drive a shared instance beats corrupting the user's session.

If the checkout doesn't build or start as-is, fix that first (or report it precisely) before generating; a skill written against a broken base teaches wrong steps. When an irrelevant missing asset blocks startup (a static dir the API never serves, a sample config), the generated skill may create it, clearly marked as verification scaffolding, and remove it in cleanup.

## 2. Generate the skill

Write `{{path:project_skills}}/verify-<app>/SKILL.md` with YAML frontmatter (`name: verify-<app>`, equal to the directory name, and a `description` that names the app, the surface, and when to reach for it; without frontmatter the skill never registers) and these sections, each grounded in what the interview actually found (no placeholders left):

- **Launch:** the exact command that starts the app for verification, and how to tell it's ready (a log line, a prompt). Launch must reach a usable state from an empty data dir, including any migrations and seed data. Ready means usable, not just that a process answers. A database health check can pass while its init scripts are still running. Include teardown. For a short-lived CLI or TUI there is no server to keep alive: launch means build the binary (or install deps) once, then start each drive in its own isolated PTY or tmux session.
- **Doctor:** one read-only check that answers "is this instance worth driving?" — process up, right version/build, port owned by us, auth valid. An agent runs this first whenever anything looks off.
- **Drive:** the harness recipe with real selectors/commands from this repo, not examples. Prefer stable handles (ARIA labels, data attributes, prompt strings, route paths) over coordinates and tab order.
- **Evidence:** what to capture for a proof and where it goes. State the proof standards: exercise the real user path, not internal setters or test-only endpoints; capture the action and the resulting state, not just the final screen; verify side effects (files written, rows inserted, messages sent) alongside what's visible; mocks only where a production boundary already isolates the external system. When the safe path is a dry-run or test mode, verify what it actually skips by observing (files, network, git refs) rather than trusting its name: some dry-runs still touch the network or open a browser. Evidence goes to `$LJS_EVIDENCE` (a directory `{{cli}} run` creates and keeps outside the working tree).
- **Cleanup:** how to tear down instances the run created. Never kill by process name; kill what you started. Cleanup removes instances and scratch state, never the evidence: proof artifacts survive the teardown, in `$LJS_EVIDENCE`. Run it from a `trap` on EXIT so a failed run cleans up too.
- **Helpers:** any script the skill ships is executable and its invocation is shown in the skill body. A helper the reader has to reverse-engineer is not a helper. Two scripts are required:
  - `scripts/verify.sh <feature|all>`: launches, drives the named feature (or every mapped feature), writes evidence to `$LJS_EVIDENCE`, cleans up, and exits non-zero when any journey fails. The exit code must be honest; never swallow a failure. Write a short `summary.txt` into `$LJS_EVIDENCE` that lists each feature as pass or fail.
  - `scripts/doctor.sh`: the read-only Doctor check. It must not start the app, write into the repo, or leave anything behind. Print the reason on its last output line when it fails.

## 3. Seed the feature map

Create `{{path:project_skills}}/verify-<app>/features/README.md` plus one file per user-facing feature you can identify (aim for the top 3-5 to start, from routes, commands, menus, or docs). Follow the shape in [`references/feature-map-example/`](references/feature-map-example/), with a README index and one file per feature. Each file answers, from the user's point of view: what the feature is, how to reach it, how to drive it with the harness, and what observable end state proves it works. The four H2s are `Sub-features`, `How to get to it (user POV)`, `Driving it with <harness>`, and `Gotchas`. If the seed data lacks a precondition that a journey needs, the journey reports a failure and the reason goes in that feature's `Gotchas`. Never weaken the journey to make it pass. The map is the repo's maintained verification source; a proof that drives one convenient entry point is incomplete when the map lists others.

## 4. Prove the generated skill before handing it over

Run its own instructions end to end once: launch, doctor, drive ONE mapped feature (one is enough; the map exists so later runs can cover the rest), capture evidence, clean up. After cleanup, confirm the evidence still exists in `$LJS_EVIDENCE` — a cleanup that eats the proof fails this step. Fix what fails, and run the generated cleanup after every failed iteration too, so broken attempts don't strand processes and ports. A generated skill that was never executed is a draft, not a deliverable. If you proved it in a stand-in for the real target (a container in place of a fresh VM, a local stack in place of a remote one), list every setup step the stand-in did that the target will not. Those steps stay unverified until a run on the real target covers them.

Then register the skill as a ladder layer:

1. Pick a free `B` layer name (`B3` if unused; `{{cli}} setup plan` shows what exists).
2. `{{cli}} --repo <checkout> setup apply --set B3="{{path:project_skills}}/verify-<app>/scripts/verify.sh all" --skill B3={{path:project_skills}}/verify-<app> --when B3=<glob>,<glob> --requires B3=<tool>,<tool>`. `--when` lists the source paths whose change makes the layer worth running (leave it out to run always; the skill directory itself is always a trigger, so editing the skill re-runs the layer); `--requires` lists the tools the scripts need beyond the first command (docker, curl, ...). Keep the other layers as they are.
3. `{{cli}} --repo <checkout> doctor` must show the skill, requires, and verify doctor lines green.
4. Do not run the layer through `{{cli}} run <feature-id> B3` to prove it: that appends evidence to a real feature, and `{{cli}} run` refuses features that are not in_progress. The standalone run above plus the doctor lines are the proof; the first real feature that starts after the layer exists records its evidence.

The skill directory becomes a gate once registered: changing it during an active loop needs `{{cli}} attempt --justification`. If the target is a state machine, model states and transitions directly in the verification journeys rather than inventing a separate framework.

## 5. Hand over: commit before the first loop

Leave the new files in the working tree for the user to review; never commit them yourself. Tell the user to commit the skill directory and the `.ljs/ladder.json` change **before** starting any loop. While the skill is untracked, `{{cli}} check` cannot see edits to it (the weakening check only compares tracked changes against the feature's base commit), and its `--when` globs match on every run, so the layer is never skipped. `{{cli}} doctor` warns about this until the skill is committed. Features started after the layer is added are verified by it; features that were already passing or in progress are not required to have its evidence.

## 6. Offer the maintenance loop

Point the user at `/maintain-verification-ladder` for keeping the map honest as the app changes. Suggest a cadence only if they ask.

Adapted from pstack (MIT, Copyright (c) 2026 Lauren Tan), see NOTICE.
