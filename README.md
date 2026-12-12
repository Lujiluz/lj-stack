# lj-stack

[![Release](https://img.shields.io/github/v/tag/Lujiluz/lj-stack?label=release)](https://github.com/Lujiluz/lj-stack/tags)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)
![Works with Claude Code and opencode](https://img.shields.io/badge/works%20with-Claude%20Code%20%7C%20opencode-555)

**Make your coding agent prove a task is done before it says so.**

You give lj-stack a task. One agent plans it and another writes the code. Then your project's own checks run, and a QA agent and a reviewer look at the result. The task only counts as done when every check passed on the code as it is now and both of them approved. The evidence is saved in your repo under `.ljs/`, so you can see why.

I built it after [pstack](https://github.com/cursor/plugins/tree/main/pstack) caught my interest, for the way I work day to day.

lj-stack never commits, pushes or merges. Git stays yours.

## Contents

- [How it works](#how-it-works)
- [Requirements](#requirements)
- [Install](#install)
- [Quick start](#quick-start)
- [Skills and agents](#skills-and-agents)
- [Configuration](#configuration)
- [Updating and uninstalling](#updating-and-uninstalling)
- [Troubleshooting](#troubleshooting)
- [Development](#development)
- [Version and license](#version-and-license)

## How it works

```
/ljs-loop <task>
   │
   ├─ ljs-plan      breaks the task into steps you can check
   ├─ ljs-code      writes the code and runs the ladder until it is green
   ├─ ljs-qa        runs the checks again on its own
   ├─ ljs-reviewer  reads the whole diff against your conventions
   └─ ljs pass      only succeeds if all of the above hold for the current code
```

Four words show up everywhere in lj-stack:

| Term | What it means |
|---|---|
| **Ladder** | The checks for your repo, in order: for example lint, typecheck, tests, build. The setup wizard proposes them and you confirm each one. Saved in `.ljs/ladder.json`. |
| **Evidence** | What a check printed and the exact code it ran on. Edit a file after a check and that evidence is out of date, so the check has to run again. |
| **Guard** | A hook that runs before every edit. It stops the main agent from editing code itself (only `ljs-code` may), and it stops anyone from editing paths you protect, such as generated code or migrations. |
| **`ljs`** | One Python script that keeps all of this state. The agents call it, and you can too. |

## Requirements

- Linux or macOS. Windows is not tested.
- `python3` 3.9 or newer, and `git`. Nothing to `pip install`.
- Claude Code or opencode, already installed and logged in.
- The tools your project already uses, such as `go`, `npm` or `golangci-lint`. lj-stack runs them but does not install them.

**Any language works.** For Go, Node/TypeScript and Next.js repos the wizard can suggest the checks for you. In other languages it lists your Makefile targets and npm scripts, and you tell it which command to run for each check.

## Install

<details open><summary><b>Claude Code</b></summary>

```bash
claude plugin marketplace add Lujiluz/lj-stack
claude plugin install lj-stack@lj-stack
```

Restart Claude Code. The commands are `/lj-stack:ljs-setup`, `/lj-stack:ljs-doctor` and `/lj-stack:ljs-loop`.

</details>

<details><summary><b>opencode</b></summary>

opencode has no plugin marketplace, so you install from a clone:

```bash
git clone https://github.com/Lujiluz/lj-stack.git
cd lj-stack
python3 dist/opencode/install.py --dry-run   # show what would be written
python3 dist/opencode/install.py
```

Keep the clone, because you update from it. The commands are `/ljs-setup`, `/ljs-doctor` and `/ljs-loop`. The installer links `ljs` into `~/.local/bin`, so make sure that is on your `PATH` (or pass `--bin-dir DIR`). Where everything else goes: [What lives where](#what-lives-where).

</details>

## Quick start

Work in the repo you want to use it on, on a branch with no uncommitted changes. The commands below are the Claude Code names. On opencode, drop the `lj-stack:` prefix.

**1. Set up the repo**

```
/lj-stack:ljs-setup
```

The wizard looks at your project and proposes the checks. It runs each one once, then asks which paths to protect and which model each agent should use. You confirm every step. If your repo already has a feature list, see [Importing a feature list](#importing-a-feature-list).

**2. Check the setup**

```
/lj-stack:ljs-doctor
```

Fix every line marked `✗`. A `⚠` is advice. A healthy repo ends like this:

```
✓ ladder           7 layers: A1, A2, B1, S1, S2, S3, S4
✓ guard            blocks internal/store/x (internal/store/**)
✓ features.json    36 features
doctor: 0 failed, 0 warnings
```

**3. Commit the setup**

Commit `.ljs/` and any file the wizard added, such as `vitest.config.mts`. Do this before your first task. Once a task has started, editing or deleting any of these files counts as weakening the checks, and that task won't pass.

**4. Run your first task**

Pick something small and real:

```
/lj-stack:ljs-loop add a unit test for the slugify helper
```

When it's done you get `✓ <task-id> passing` and a table of the evidence. Read the diff and commit it yourself.

## Skills and agents

You mainly need the three commands. The other skills you ask for by name in a normal message, or type `/lj-stack:<name>` in Claude Code.

| Skill | Use it when |
|---|---|
| `ljs-setup` | You add lj-stack to a repo, or want to change its checks, protected paths or models. |
| `ljs-doctor` | Something feels off, or you just updated lj-stack. |
| `ljs-loop` | You have a feature or fix and want it built, checked and reviewed. |
| `ljs-lint-create` | Reviews keep flagging the same mistake and you want a lint rule that catches it. |
| `init-verification-ladder` | You want a check that drives the real app (UI, CLI or service), not just unit tests. |
| `maintain-verification-ladder` | The app changed and that check may no longer match it. |
| `init-formal-verification-ladder` | You have concurrency, retries, a state machine or a parser that tests don't reach well. |
| `maintain-formal-verification-ladder` | Verified code changed, or `ljs check` warns that a formal check is out of date. |

`ljs-loop` starts these agents for you. You can also ask for one directly in a normal session.

| Agent | What it does |
|---|---|
| `ljs-plan` | Breaks a goal into steps you can check, with the impact and risks. Read-only. |
| `ljs-code` | Builds one step and runs the checks until they pass. The only agent that edits files. |
| `ljs-qa` | Runs the checks again on its own and reports what it found, with the output. Never fixes anything. |
| `ljs-reviewer` | Reads the whole diff against your conventions. Read-only. |
| `ljs-ask` | Answers a question about the codebase, with file and line references. Read-only. |

### Customizing a skill or agent

1. Copy it under a new name into your repo: `.claude/skills/` or `.claude/agents/` (on opencode, `.opencode/skills/`).
2. Edit the copy.
3. Ask for your copy by name. `ljs-loop` still uses the originals.

Your copy survives plugin updates. Edits inside the plugin's own folder do not.

## Configuration

### Models per role

The wizard sets these. To change them later:

```bash
ljs models show
ljs models set --available "<model>,<model>"
ljs models set --role code=<model> --role reviewer=<model>
```

List only models your account really has, because lj-stack won't guess. You choose the model per role, but not the effort. On opencode, add `--provider opencode` and run `python3 dist/opencode/install.py` again afterwards.

### Importing a feature list

If your repo already has a `feature_list.json`, `feature-list.json` or `features.json` (in the root or one folder down), the wizard offers to import it:

- open items become tasks in `.ljs/features.json`, in priority order (file order when there is no priority);
- items marked done are not trusted, because there is no evidence for them. They are listed as "done in `<path>`, not verified by lj-stack";
- your file is never changed.

To import a file the wizard missed: `ljs setup import-features <path> --dry-run`, then again without `--dry-run`.

### Running `ljs` yourself

The agent already has `ljs` on its `PATH`. In your own shell:

- **opencode:** the installer put it in `~/.local/bin`.
- **Claude Code:** it lives in the plugin's copy of this repo. Run it by its full path, or add that folder to your `PATH`:

  ```bash
  ~/.claude/plugins/marketplaces/lj-stack/dist/claude/bin/ljs --version
  ```

  If you set `CLAUDE_CODE_PLUGIN_CACHE_DIR`, use that path instead of `~/.claude/plugins`.

| Command | What it does |
|---|---|
| `ljs doctor` | Checks the repo's setup. Read-only. |
| `ljs check [<id>]` | Shows what a task still needs before it can pass |
| `ljs verify <id>` | Runs the task's checks on the current code and saves the evidence |
| `ljs baseline` | Records the problems you have today, so only new ones fail |
| `ljs lint list` | Lists your custom lint rules |
| `ljs models show` | Shows the model per role |

`ljs <command> --help` has the details.

### What lives where

| Path | What | Commit it? |
|---|---|---|
| `.ljs/ladder.json` | Your checks, protected paths and rules | Yes |
| `.ljs/features.json` | Tasks, attempts, evidence and review verdicts | Yes |
| `.ljs/conventions.md` | Your repo's conventions, for the reviewer | Yes |
| `.ljs/features.lock`, `*.tmp` | Lock and temp files (already ignored) | No |
| `~/.cache/lj-stack/` | Baselines and raw check output, per repo | No |
| `~/.config/lj-stack/` | Your model settings | No |
| `~/.config/opencode`, `~/.local/share/lj-stack/opencode` | opencode install | No |

## Updating and uninstalling

| | Claude Code | opencode (in your clone) |
|---|---|---|
| **Update** | `claude plugin marketplace update lj-stack`<br>`claude plugin update lj-stack@lj-stack`<br>then restart | `git pull`<br>`python3 dist/opencode/install.py` |
| **Uninstall** | `claude plugin uninstall lj-stack@lj-stack`<br>`claude plugin marketplace remove lj-stack` | `python3 dist/opencode/install.py --uninstall`<br>then delete the clone |

After an update, in each repo:

```bash
ljs migrate --check   # exit 1 means .ljs/ needs migrating
ljs migrate           # backs up first, safe to run twice
ljs doctor
```

Before updating across a minor version (0.9 to 0.10), read "Upgrade notes" in [CHANGELOG.md](CHANGELOG.md). To remove lj-stack from a repo, delete `.ljs/`.

## Troubleshooting

| You see | What to do |
|---|---|
| `ljs: command not found` | See [Running `ljs` yourself](#running-ljs-yourself). Inside the agent it already works. |
| doctor: `layer X ... not on PATH` | Install that tool, or change the check with `/ljs-setup`. |
| `BLOCKED ... orchestrator` | On purpose: during a loop only `ljs-code` edits files. |
| `BLOCKED ... protected` | The path is in `protected_paths` in `.ljs/ladder.json`. |
| The reviewer keeps rejecting style | Write `.ljs/conventions.md`, or run `/ljs-setup` again. |
| `... is schema vN, this lj-stack needs vM` | Run `ljs migrate --dry-run`, then `ljs migrate`, and commit. |
| `models config is schema vN` | Run `ljs models set` again. |
| `... newer than this lj-stack` | A newer lj-stack wrote the file, maybe a teammate's. Update lj-stack and leave the file alone. |
| doctor: `unknown key ... written by a newer lj-stack?` | Safe to ignore. It goes away once you update. |

The guard needs `python3` on `PATH`. If yours lives elsewhere, set `LJS_PYTHON`.

## Development

```bash
git clone https://github.com/Lujiluz/lj-stack.git && cd lj-stack
make test             # string lint, drift check, unit tests
make build            # regenerate dist/ from src/, core/ and packs/
make validate-claude
```

Edit `src/`, `core/`, `packs/` or `adapters/`, never `dist/`, then run `make build` and commit both. To try your clone in Claude Code: `claude plugin marketplace add /absolute/path/to/lj-stack`.

## Version and license

Version 0.9.1. lj-stack is pre-1.0, so a minor release can still need action from you. When it does, [CHANGELOG.md](CHANGELOG.md) says so under "Upgrade notes". Each release has a git tag `vX.Y.Z`, and `ljs --version` shows what you run.

[MIT](LICENSE). Some skills are adapted from [pstack](https://github.com/cursor/plugins/tree/main/pstack) (MIT). See [NOTICE](NOTICE).
