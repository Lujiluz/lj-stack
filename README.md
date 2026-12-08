# lj-stack

lj-stack is a plugin for Claude Code and opencode that makes the agent prove its work. I was first fascinated by [pstack](https://github.com/cursor/plugins/tree/main/pstack), then wanted to build my own for what I need at work, so this comes from real use. You describe a task, the agent plans it, writes the code and runs your project's own checks. Then QA and a reviewer, two separate roles, look at the result, and the task counts as done only when every check passed on the current code and both approved. Everything is recorded in your repo under `.ljs/`.

The main pieces:

- `/ljs-loop <task>` runs the whole cycle: plan, code, verify, QA, review, pass. The main agent only coordinates. Five role agents do the work (`ljs-plan`, `ljs-code`, `ljs-qa`, `ljs-reviewer`, `ljs-ask`), and only `ljs-code` can edit files.
- The verification ladder is an ordered list of checks for your repo. lj-stack detects it from your stack and you confirm it. It usually holds formatting, lint, typecheck, tests and build, and it can also hold custom lint rules, verify skills and formal checks.
- Evidence is stored per task: the command, its output and a fingerprint of the tree it ran on. If you edit after a check, that evidence goes stale.
- The edit guard is a pre-edit hook. It stops the orchestrator from editing code directly, and it stops anyone from editing paths you marked as protected (generated code, migrations, lockfiles and the like).
- `ljs` is a single Python script that writes all of this state. The agents call it, and you can too.

lj-stack never commits, pushes or merges. Git stays yours.

## Supported tools

| Tool | Status |
|---|---|
| Claude Code | Supported |
| opencode | Supported |
| Codex | Not supported yet |

## Requirements

- Linux or macOS. The `ljs` launchers are POSIX shell scripts, and Windows is not tested.
- `python3` 3.9 or newer on `PATH`. It only uses the standard library, so there is nothing to `pip install`.
- `git`.
- Whatever toolchain your project already uses (for example `go`, `node`/`npm`, `golangci-lint`). lj-stack runs your checks but does not install them. The one exception is `/ljs-setup`, which can offer to add vitest to a JS/TS repo that has no test runner.
- Claude Code or opencode, already installed and logged in.

## Install

Pick the tool you use.

<details open><summary><b>Claude Code</b></summary>

No clone needed. Claude Code fetches the plugin from GitHub itself:

```bash
claude plugin marketplace add Lujiluz/lj-stack
claude plugin install lj-stack@lj-stack
```

Restart Claude Code. Commands are namespaced, so you type `/lj-stack:ljs-setup`, `/lj-stack:ljs-doctor` and `/lj-stack:ljs-loop`.

You don't need the `ljs` CLI in your own shell for the quick start. The plugin puts `ljs` on the agent's `PATH` and the agent runs it for you. If you want to run it yourself, call the copy Claude Code keeps of this repo:

```bash
~/.claude/plugins/marketplaces/lj-stack/dist/claude/bin/ljs --version
```

Add that directory to your `PATH` if you use it often. If you set `CLAUDE_CODE_PLUGIN_CACHE_DIR`, replace `~/.claude/plugins` with that path.

If you want to hack on lj-stack, clone it (see the opencode block) and add the marketplace from your clone instead: `claude plugin marketplace add /absolute/path/to/lj-stack`. The plugin then loads straight from your clone.

</details>

<details><summary><b>opencode</b></summary>

opencode has no plugin marketplace, so you install from a clone. The repo ships prebuilt plugin files in `dist/`, so there is no build step:

```bash
git clone https://github.com/Lujiluz/lj-stack.git
cd lj-stack
python3 dist/opencode/install.py --dry-run   # show what would be written
python3 dist/opencode/install.py             # install globally
```

A global install writes:

- agents, commands, skills and the guard plugin to `~/.config/opencode`;
- the runtime to `~/.local/share/lj-stack/opencode`;
- the `ljs` and `ljs-guard` links to `~/.local/bin`. Make sure that directory is on your `PATH`, or pass `--bin-dir DIR`.

Running it again prints `0 changed`. Keep the clone, because you update from it later.

To install into one repo only, run `python3 dist/opencode/install.py --project /path/to/repo`. This writes `REPO/.opencode` and adds it to `.git/info/exclude`.

The commands are `/ljs-setup`, `/ljs-doctor` and `/ljs-loop`.

The guard needs `python3` on `PATH`. If yours lives elsewhere, set `LJS_PYTHON`.

</details>

## Skills & Sub Agents

The skills are the things you ask for. In Claude Code the three commands carry the plugin prefix, as in `/lj-stack:ljs-loop`. In opencode they are plain `/ljs-loop`. The other skills have no command of their own: ask for them by name, or type `/lj-stack:<name>` in Claude Code.

| Skill | Use it when |
|---|---|
| `ljs-setup` (`/lj-stack:ljs-setup`, `/ljs-setup`) | You are adding lj-stack to a repo, or you want to change its checks, protected paths or models. |
| `ljs-doctor` (`/lj-stack:ljs-doctor`, `/ljs-doctor`) | Something feels off, or you just updated lj-stack and want to know the repo is still healthy. |
| `ljs-loop` (`/lj-stack:ljs-loop`, `/ljs-loop`) | You have a feature or fix and want it built, checked and reviewed with evidence. |
| `ljs-lint-create` | A convention keeps getting broken in review and you want a lint rule to enforce it. |
| `init-verification-ladder` | The repo has no scripted way to drive the real app (UI, CLI or service), and you want one the agents can run as a check. |
| `maintain-verification-ladder` | The app has changed for a while and you suspect the verify skill no longer matches it. |
| `init-formal-verification-ladder` | You have concurrency, retries, a state machine or a parser where tests reach too little, and you want it model-checked or proven. |
| `maintain-formal-verification-ladder` | Verified code changed and you need to know whether the model still describes it, or `ljs check` shows a stale formal warning. |

The sub agents do the work inside a loop. `ljs-loop` spawns most of them for you, so you rarely call one directly, but you can ask for any of them in a normal session.

| Agent | Use it when |
|---|---|
| `ljs-plan` | You want a goal broken into verifiable steps, with the impact and risks, before anything is written. Read-only. |
| `ljs-code` | One planned step needs to be implemented and driven green through the ladder. The only role that edits files. |
| `ljs-qa` | You want an independent re-run of the checks, with findings that carry command output. It never fixes anything. |
| `ljs-reviewer` | You want the full diff judged against your conventions. Read-only. |
| `ljs-ask` | You have a quick question about the codebase and want file and line references. Read-only. |

Which model each role uses is yours to set with `ljs models set` (see Models per role below). On Claude Code the loop passes your choice when it spawns a role, so it survives plugin updates. On opencode the choice is written into the agent files, so run the installer again after changing it. Effort is fixed by the agent files and can't be set per role. To change what a skill or agent says, copy it under a new name into `.claude/skills/` or `.claude/agents/` in your repo (`.opencode/skills/` on opencode) and edit the copy. The loop still spawns the original names, so you have to ask for your copy yourself. Your copy survives plugin updates, but edits inside the plugin's own directory do not, and on opencode the installer refuses to overwrite a file you edited unless you pass `--force`.

## Quick start

Do this in the repo you want to work on, on a branch with a clean working tree.

1. Run the setup wizard: `/lj-stack:ljs-setup` (or `/ljs-setup` in opencode). It detects your stack and proposes a ladder, and you confirm or change each layer. It test-runs every check once on your repo, asks which paths to protect, offers to write `.ljs/conventions.md` for the reviewer, and asks which model each role should use. When it finishes you have `.ljs/ladder.json`, `.ljs/features.json` and, if you chose it, `.ljs/conventions.md`.

   If the repo already has a `feature_list.json`, `feature-list.json` or `features.json` (at the root or one directory down), the wizard shows what an import would do and asks whether to start fresh or import it. On import:
   - open items become `not_started` tasks in `.ljs/features.json`, in the same order;
   - items already marked done are not trusted as passing, because lj-stack has no evidence for them. They are only listed in `archived_summary` as "done in `<path>`, not verified by lj-stack";
   - old verification and evidence fields are dropped, and ids that already exist are skipped;
   - your original file is never changed, moved or deleted.

   Only JSON lists are recognized. If the wizard missed your file, run `ljs setup import-features <path> --dry-run` to preview, then again without `--dry-run`.
2. Run `/lj-stack:ljs-doctor` and fix anything marked `FAIL`. A `WARN` is advice, not a blocker.
3. Commit the setup: `.ljs/` plus any files the wizard added (for example `vitest.config.mts` or `package.json` scripts). The ladder treats some of these as gate files, so they have to be committed before the first task starts.
4. Run a first loop with a small, real task:

   ```
   /lj-stack:ljs-loop add a unit test for the slugify helper
   ```

   The loop ends with `ljs pass` and a table of evidence. Review the diff and commit it yourself.

## Models per role

The wizard sets the models for you. To change them later, use:

```bash
ljs models show
ljs models set --available "<model>,<model>" --budget medium
ljs models set --role code=<model> --role reviewer=<model>
```

Only list models you know exist for your account, because lj-stack won't guess. The config lives in `~/.config/lj-stack/models.json`.

On opencode, add `--provider opencode` (the config goes to `models-opencode.json`), then run `python3 dist/opencode/install.py` again so the agent files pick up the change.

## Everyday commands

| Command | What it does |
|---|---|
| `ljs doctor` | Read-only health check of the repo's setup |
| `ljs check [<id>]` | Show what a task still needs before it can pass |
| `ljs verify <id>` | Run the task's ladder layers on the current tree and record evidence |
| `ljs baseline` | Record today's findings, so that only new findings fail |
| `ljs lint list` | List custom lint rules (add one with the `ljs-lint-create` skill) |
| `ljs models show` | Show the models per role |

Run `ljs <command> --help` for the details.

## What lives where

| Path | What | Commit it? |
|---|---|---|
| `.ljs/ladder.json` | Your checks, protected paths, policy | Yes |
| `.ljs/features.json` | Tasks, attempts, evidence, review verdicts | Yes |
| `.ljs/conventions.md` | Repo conventions for the reviewer | Yes |
| `.ljs/.gitignore`, `features.lock`, `*.tmp` | Lock and temp files (already ignored) | No |
| `~/.cache/lj-stack/` | Baseline and raw evidence output, per repo (`LJS_CACHE_DIR` overrides it) | No |
| `~/.config/lj-stack/` | Model config per user | No |

## Updating

- **Claude Code**: `claude plugin marketplace update lj-stack`, then `claude plugin update lj-stack@lj-stack`, then restart Claude Code. If you added the marketplace from your own clone, run `git pull` in the clone and restart instead.
- **opencode**: in your clone, run `git pull`, then `python3 dist/opencode/install.py` again.

Then, in each repo (or ask the agent to run them):

```bash
ljs --version        # the lj-stack version you are running
ljs migrate --check  # exit 0: .ljs/ is current; exit 1: it needs migrating
ljs migrate --dry-run
ljs migrate
ljs doctor
```

`ljs migrate` only upgrades the schema of `.ljs/ladder.json` and `.ljs/features.json`. It backs up the originals to the cache directory first, and running it twice is safe. Read the "Upgrade notes" in `CHANGELOG.md` before you update across a minor version.

## Uninstall

- **Claude Code**: `claude plugin uninstall lj-stack@lj-stack`, then `claude plugin marketplace remove lj-stack`. That also removes Claude Code's copy of the repo.
- **opencode**: in your clone, run `python3 dist/opencode/install.py --uninstall`. Files you edited are kept and listed. Delete the clone afterwards if you don't need it.
- In each repo, delete `.ljs/` if you don't want it anymore.

## Troubleshooting

- **`ljs: command not found` in your shell**: see the `ljs` CLI note in the Claude Code install block, or the `--bin-dir` note in the opencode block. Inside the agent, `ljs` is already on `PATH`.
- **The doctor reports `layer X ... not on PATH`**: the tool that check runs isn't installed in this shell. Install it, or change the layer with `/ljs-setup`.
- **An edit is `BLOCKED ... orchestrator`**: this is on purpose. Only `ljs-code` edits files during a loop.
- **An edit is `BLOCKED ... protected`**: the path is listed in `protected_paths` in `.ljs/ladder.json`.
- **The reviewer keeps rejecting for style**: write `.ljs/conventions.md`, or rerun `/ljs-setup`.
- **`... is schema vN, this lj-stack needs vM: run 'ljs migrate'`**: the `.ljs/` file was written by an older lj-stack. Run `ljs migrate` (try `--dry-run` first), then commit the result.
- **`models config is schema vN, ...: fix it by hand or re-run 'ljs models set'`**: your model config in `~/.config/lj-stack/` is out of date. `ljs migrate` does not touch it; run `ljs models set` again (see Models per role).
- **`... newer than this lj-stack: update lj-stack`**: the file was written by a newer lj-stack, for example by a teammate. Update lj-stack (see Updating); do not edit the file by hand.
- **The doctor warns `unknown key ... written by a newer lj-stack?`**: the file has fields this version does not know, and they are ignored. Updating lj-stack makes the warning go away.

## Development

```bash
make test             # string lint, drift check, unit tests
make build            # regenerate dist/claude and dist/opencode from src/ and core/
make validate-claude  # claude plugin validate
```

The neutral sources live in `src/`, `core/` and `packs/`. The provider adapters live in `adapters/`. `dist/` is generated: edit the sources, run `make build`, and commit both.

## Version

The current version is 0.9.0. lj-stack is pre-1.0, and 1.0.0 comes once outside testers have run the install and quick start on their own machines. Until then a minor release may change things you have to act on, and `CHANGELOG.md` says so under "Upgrade notes".

- Changes per version: `CHANGELOG.md`.
- The version you are running: `ljs --version`.
- Each release is a git tag `vX.Y.Z`.

## License

[MIT](LICENSE)

Some skills are adapted from [pstack](https://github.com/cursor/plugins/tree/main/pstack) (MIT). See [`NOTICE`](NOTICE).
