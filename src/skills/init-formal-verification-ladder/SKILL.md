---
name: init-formal-verification-ladder
description: "Generate a project-local skill that formally verifies the code where a bug costs the most and tests reach the least (any language, whichever verification tool fits) and register it as a ladder layer. Use for /init-formal-verification-ladder, \"model-check this race\", \"prove this invariant\", or when concurrency, retries, state machines, parsers, or unsafe code need more than tests."
---

# Init a formal verification ladder layer

A test checks the cases that someone thought to write. Formal verification checks every case in a stated scope: every order of steps in a model, every input up to a bound, or every input. This skill finds the part of the repo where that matters most, verifies one property of it, and leaves a project-local skill (`{{path:project_skills}}/formal-<area>/`) that lets the next agent check a change against that property, registered as a ladder layer so `{{cli}} run` executes it. Write that skill for an agent who reads it cold, mid-change, and has never seen your work. The user must be able to trust the result and act on it without learning the verification language.

## Choose the target from the code

Answer from the codebase, and ask the user only what you cannot observe. If the user named an area or a bug, start there.

A good target is a promise the code makes, where a break harms users and tests rarely reach the case that breaks it. Choose the strongest such target in the repo, not the one that is easiest to verify.

## Let the question choose the tool

Pick the tool that answers the question at the lowest cost: a model checker, a proof assistant, an SMT-backed verifier, or another tool. Whether events can happen in a bad order usually suits a model checker over a small model of the design, and TLA+ is the default for that in any language. If the target is a state machine, model the states and transitions directly in TLA+. Whether the code itself behaves for every input, as with memory safety, overflow, or a data-structure invariant, usually suits a verifier that runs on the code. If no verifier runs on this language, say so, and test the real code with generated inputs, not a hand model of the function. A property that must hold at every size, where a bound is not enough, can need a proof. Prefer a tool that the repo's developers can install and run, and tell the user why you chose it. lj-stack does not bundle any of these tools: say what must be installed and make `{{cli}} doctor` check it.

## What makes it good

- **True to the code.** Every part of the model or proof points to code that a reviewer can open. What the verification treats as one indivisible step is one indivisible step in the code. Names come from this repo.
- **Able to fail.** A check that you have never seen fail proves nothing. Show each property failing on a broken variant of the code it guards, such as a removed check or a reordered step.
- **Findings stay findings.** When the current code breaks the property, report it with the counterexample in the code's terms. Do not weaken the property or the model until it passes, and do not change product code unless the user asks.
- **Honest about scope.** Say what is verified, under which bounds and assumptions, and what is left out. A pass covers the model or the bound, not the whole system.
- **Readable without the tool.** State the property and the harm in one plain sentence each. Tell a counterexample as a short sequence of steps in the code's words.
- **Cheap to rerun.** One command, a reproducible tool version, and a run short enough that the next agent will use it on every relevant change.
- **Kept in step with the code.** Record which files each check covers and the point at which you last confirmed that the verification describes them. `{{cli}} check` warns when the covered files change after that point.

## Generate the verify skill

Write the skill at `{{path:project_skills}}/formal-<area>/` with frontmatter that names the area and says when to use it. Without frontmatter, the skill never registers. From the skill alone, the next agent must be able to tell whether a change touches the verified code, run the check, tell a real bug from a modeling error, and update the verification when a change is intended. Use this repo's real commands, paths, and nouns, and leave no placeholders. It contains:

- `SKILL.md`: the property and the harm in one sentence each, what the check covers (files and functions), the bounds and assumptions, what is not covered, how to read a counterexample, and a pointer to `/maintain-formal-verification-ladder` for upkeep. It does not record the sync point: the ladder does.
- The model or harness files (for example `model/<Name>.tla` and `model/<Name>.cfg`).
- `breaks/<id>.patch`: a `git apply` patch that turns the verification into its broken variant (a removed check, a reordered step). Paths inside the patch are relative to the repo root, as in `a/{{path:project_skills}}/formal-<area>/model/<Name>.tla`. For a model checker the patch changes the model into the model of the broken code; for a code-level check it changes the real code.
- `scripts/formal.sh <check|all>`: runs one check or all of them, with an honest exit code. It sends scratch files to `$LJS_TMP` (never into the tree), copies counterexample traces and a short `summary.txt` into `$LJS_EVIDENCE`, and prints the checker's violation message so `red_pattern` can match it. When it needs a tool jar or binary, it uses a pinned version with a checksum and exits 2 on a mismatch.
- `scripts/doctor.sh` (optional): read-only; exits non-zero when a needed tool is missing or too old.

For TLA+ and TLC: use `$TLA2TOOLS_JAR` when it is set; otherwise download the pinned `tla2tools.jar` (v1.8.0, sha256 `28db9aefb82351b746c3d87cfab58a9c82ae704ebcc9ee7544b79e68462d6f1b`) into `~/.cache/lj-stack/tools/` and verify the checksum. Run `java -XX:+UseParallelGC -jar "$jar" -workers auto -metadir "$LJS_TMP/tlc" -config model/<Name>.cfg model/<Name>.tla` so the checker's `states/` directory stays out of the tree. TLC exits 0 on a pass, 11 on deadlock, 12 on a violated invariant or property, 13 on a liveness violation, and 150 or more on a parse or system error. Only 12 and 13 are findings; map the others to a distinct message. Needs Java 11 or newer.

## Prove it before you hand off

1. Run `scripts/formal.sh all` once as the next agent would. It must pass on the real code, or fail only on findings you will report.
2. Register the layer and the check (below), then run `{{cli}} formal prove <layer> <id>`. It copies the tree, applies the break patch, requires the check to fail with the `red_pattern`, requires it to pass on the real tree, and records the proof. A check that does not fail on its broken variant is a draft: fix the verification, not the break.
3. `{{cli}} doctor` must show the skill, requires, formal proof and sync lines green.

## Register in the ladder

1. Pick a free `A` layer name (`A3` if unused; `{{cli}} setup plan` shows what exists).
2. `{{cli}} --repo <checkout> setup apply --set A3="{{path:project_skills}}/formal-<area>/scripts/formal.sh all" --skill A3={{path:project_skills}}/formal-<area> --requires A3=java,<tool>`. Do not pass `--when`: a formal layer without `when` runs when a covered file or its own skill directory changes. `--requires` lists what the scripts need (`java`, `$TLA2TOOLS_JAR` when the jar is not downloaded, ...).
3. Write one JSON object per check and register it: `{{cli}} --repo <checkout> formal register A3 --from <file.json>`. Fields: `id` (lowercase, dashes), `property` (one plain sentence), `tool`, `covers` (globs of the code the check describes), `bounds`, `break` (patch path relative to the skill dir), `red_pattern` (regex that the checker prints on a violation). Never edit `ladder.json` by hand. `register` records the current commit and a content hash of the covered files as the sync point.
4. `{{cli}} formal status` shows each check as in sync with its proof.

The skill directory becomes a gate once registered: changing it during an active loop needs `{{cli}} attempt --justification`.

## Hand off

Leave the new files in the working tree for the user to review; never commit them yourself. Tell the user to commit the skill directory and the `.ljs/ladder.json` change **before** starting any loop: while the skill is untracked, `{{cli}} check` cannot see edits to it, and `{{cli}} doctor` warns about it.

Then tell the user what you verified, which tool you used and why, the bounds, what the check found in plain words, how to run it, and what it does not cover. Suggest a second target only if you found a close one. Point the user at `/maintain-formal-verification-ladder` for bringing the verification back in line after changes that did not recheck it; `{{cli}} check` warns when covered files changed after the sync point.

Adapted from pstack (MIT, Copyright (c) 2026 Lauren Tan), see NOTICE.
