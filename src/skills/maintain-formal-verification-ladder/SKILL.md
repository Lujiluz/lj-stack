---
name: maintain-formal-verification-ladder
description: "Bring a project's formal verification back in line with the code after the code changes: find what changed in verified code, update the model, harness, or properties to describe the code as it is now, rerun, and say whether each failure is drift in the verification or a bug in the code. Use for /maintain-formal-verification-ladder, \"is the model still true to the code\", a stale formal warning from `ljs check`, or after merges and refactors that touched verified code without rechecking it."
---

# Maintain a formal verification ladder layer

A formal check proves a property of what it describes. When the code changes and the verification does not, the check can keep passing while it describes code that no longer exists. That pass is the dangerous case, because it looks like a proof. This skill is the upkeep loop for a verify skill that `/init-formal-verification-ladder` generated, or for any project-local skill that runs a model checker, prover, or code-level verifier against named code and is registered under `formal.checks` in the ladder. The project-local skill handles a change that an agent makes while it uses that skill. This skill handles the changes that skipped it: merges, edits made without the skill, and drift that builds up across many commits.

## Outcomes

Give each check one outcome, and say which:

- **in sync**: no change since the last sync alters what the check describes, and the check passes.
- **updated**: the code changed, the verification now describes the new code, and the check passes.
- **bug**: the verification describes the current code, and the code breaks the property. This is a finding about the code. It is not drift.
- **blocked**: the check could not be brought back in line or could not run. Say exactly why.

A check can be both updated and bug: the update makes the verification describe the code again, and then the property fails on it.

## Edit scope

Edit only the verification: models, harnesses, property files, break patches, and the verify skill itself. Never edit product code during a run, unless the user asks you to. When a property fails on the current code, do not weaken the property or the model to make it pass. Report the failure. The verify skill directory is a ladder gate: if a loop is active, edits need `{{cli}} attempt --justification` naming it.

## Pass

1. **Find the checks.** Run `{{cli}} formal status`: it lists every registered check with its covered files, sync commit, whether it is stale, and its proof. Read the verify skill of each check you maintain (the layer's `skill` in `.ljs/ladder.json`), or the one the user named. Collect the property, the code it covers, the bounds and assumptions, the command that runs it, and the sync commit. If no check is registered, stop and point at `/init-formal-verification-ladder`.

2. **Run it as it is.** Run each check once before you change anything (`scripts/formal.sh <id>` in the skill) and record the result. A pass here does not tell you that the code is correct. It tells you that the old description still holds. A failure here can be drift or a bug. Do not decide which until step 5.

3. **Read every change to covered code.** Diff the covered files from the sync commit to the current tree (`git diff <sync_commit> -- <covers>`) and read each commit message. If the sync commit is no longer in history (squash merge), diff against the last commit that changed the verification files and say so. Also look for code that moved: a covered function that is renamed, split, or moved to another file is still covered code. Also look for new code that touches the state that a check guards, such as a new function that writes the same fields. For each change, decide which of these it is:
   - **No effect.** The change does not alter anything the verification describes, such as formatting, comments, or code paths that the verification does not cover. Check this against the model or harness, not against the commit message.
   - **The verification no longer describes the code.** A step that was one indivisible action is now two, a branch was added or removed, a check moved, a new path reaches the guarded state, or a value now has a different range. The model or harness must change.
   - **The promise changed on purpose.** The change alters what the code promises, and evidence in the change says that this is intended: the doc comment, the tests, the changelog, or the commit message. The property must change, and you must cite that evidence.
   - **The promise may be broken.** The code changed, and no evidence says that the promise changed. Treat a failure that follows as a bug candidate.

4. **Update from the code, not from the result.** Change the model or harness so that each changed part again points to code that a reviewer can open, and keep one indivisible step in the code as one step in the verification. Write the update from the code before you rerun, and do not shape it by what makes the check pass. Change a property only for a promise that changed on purpose. Write down the old wording, the new wording, and the evidence. Keep the bounds unless the change makes them wrong. If you must reduce a bound, say so in the report. Update the break patch when the model it patches changed.

5. **Rerun and judge each result.**
   - **Pass:** the check can now pass on a description that has lost the ability to fail. Run `{{cli}} formal prove <layer> <id>`: it applies the break patch to a copy of the tree, requires the red result, requires green on the real tree, and records the proof. If the patch no longer applies, fix the patch (step 4) and rerun.
   - **Fail:** replay the counterexample (in `$LJS_EVIDENCE`, or in the checker's output) against the real code, step by step. If a step cannot happen in the code, the verification is wrong. Fix the verification, and say what was wrong. If every step can happen, it is a bug. Name the commit that introduced it, tell the counterexample as a sequence of steps in the code's own words, and state the harm in one sentence. If a cheap test or reproduction against the real code shows the bug, add it to the report as evidence. Do not commit it to the product code.
   - If a layer run is red, read `$LJS_EVIDENCE` and the trace before concluding anything.

6. **Move the sync point.** Only after the verification describes the code at the current tree and the layer passes through the ladder (`{{cli}} run <feature-id> <layer>` on an in-progress feature), run `{{cli}} formal stamp <layer> <id>`. It refuses without green evidence at the current tree. Update the verify skill text (covered files, commands, bounds, assumptions) and, when the covered globs changed, re-register the check with `{{cli}} formal register`. `prove`, `stamp` and `register` only write bookkeeping fields (`proof`, `sync_commit`, `sync_hash`) in `.ljs/ladder.json`; `{{cli}} check` does not count that as weakening, so no `attempt` is needed for it. Any other edit to the ladder is still a gate change. Do not stamp a blocked check, and say so in the report. Then follow the verify skill once as the next agent would, so that you know its steps still run.

## Report

Tell the user, for each check:

- the outcome, and the commits that you read;
- what changed in the verification and why, with a short reason for each change: the code changed shape, or the promise changed on purpose (with the evidence);
- the rerun result, and the break that you used to show the updated check can still fail;
- each bug, in plain words: the counterexample as steps in the code's words, the harm, and the commit that introduced it;
- what the verification still does not cover, including new code that it should cover and does not.

Say outright which failures were drift in the verification and which were bugs in the code. For a check that passed before you updated it and fails after, say that the old pass was on a stale description.

Leave the verification updates in the working tree for the user to review and commit, in a change of their own, separate from any product fix. Never commit them yourself.

Keep run notes in `$LJS_TMP` or the ljs cache, not in the repo.

Adapted from pstack (MIT, Copyright (c) 2026 Lauren Tan), see NOTICE.
