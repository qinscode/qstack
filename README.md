# qstack

A Claude Code plugin that drives a change from issue to merged PR, with every project fact read
from one configuration file. The skills hold the process; `.claude/qstack.json` in each repository
holds what is true of that repository (where its documents live, how its tests run, how it merges);
each developer's personal file holds how far the agent goes without asking.

Status: 0.4.0, updated 2026-11-24 — self-contained with zero external plugin dependencies (extracted
from one team's working setup on 2026-11-19). The repository is `qinscode/qstack` on GitHub (private).

## What is in it

| Piece | What it does |
|---|---|
| `skills/flow` | The orchestrator: size → start → spec → review gates → implement → codex review → retro → ship. Starts only when asked by name (`flow #123`). |
| `skills/git-commit` | The ship skill: commit with the project's scopes → issue → PR → `qstack board-sync` → `qstack merge-watch` → `qstack pull-main` → task close-out. |
| `skills/task` | Task management on GitHub Issues and the project board via `qstack task`: `list`, `start #n`, `note`, `status`, `done`. |
| `skills/git-worktree` | A worktree with the project's gitignored local files and dependencies, and a guarded teardown. |
| `skills/grilling`, `skills/domain-modeling` | Design-tree spec grilling (interactive or autonomous per `autonomy.selfAnswerSpecGates`) and active glossary/ADR modeling. |
| `skills/to-spec`, `skills/to-tickets`, `skills/implement-spec` | Conversation-to-spec synthesis, tracer-bullet ticket splitting with native blocking edges, and optional multi-ticket integration-branch execution. |
| `skills/tdd`, `skills/code-review`, `skills/pr` | Seam-first red-green TDD, two-axis (Standards + Spec) parallel code review, and visual-summary PR authoring. |
| `skills/codex-review-code`, `skills/codex-review-prd` | Independent code and spec reviews by the `codex` CLI against the issue or requirement document. Every finding carries a check you can run. |
| `skills/codex-discuss`, `skills/codex-debug` | Independent peer second opinion on a technical decision; independent root-cause hunt. |
| `skills/diagnosing-bugs`, `skills/research`, `skills/codebase-design` | Tight feedback-loop bug diagnosis, primary-source background research, and deep-module design vocabulary. |
| `skills/triage`, `skills/wayfinder`, `skills/handoff` | Issue/external-PR triage state machine, multi-session decision mapping, and session handoff compaction. |
| `skills/arena`, `skills/swarm` | Capped fan-outs (several candidates at one task; one worker per independent slice). Only when asked for by name. |
| `rules/pace.md` | The pace rules (stage budgets, one review pass per PR, no idle waits), each with the incident behind it. |
| `rules/autonomy.md` | What each autonomy switch allows, and the holds no switch overrides. |
| `rules/worker.md` | The rules every subagent gets, rendered per project by `qstack worker-rules`. |
| `hooks/hooks.json` | A SessionStart hook that injects the short form of the rules (`rules/session.md`, about 2,400 characters), only in a repository that has `.claude/qstack.json`. |
| `bin/qstack` | The configuration & delivery CLI (Python 3.9+, standard library only). |

`flow` calls the task and ship skills by the names in `task.skill` and `ship.skill`, so a project can
keep its own in place of qstack's: see [Replacing the task or ship skill](#replacing-the-task-or-ship-skill).

## Requirements

- Claude Code with plugin support; `git`, `gh` (authenticated; 2.45+ recommended for Projects v2 and
  `subIssuesSummary`), `python3` 3.9 or newer.
- Zero external Claude plugin dependencies — install `qstack` alone.
- The `codex` CLI for the `codex-*` skills. Without it, set `reviewers.codex.enabled` to `false` in
  a personal file: `flow` then skips its codex steps and says so.
- Plugins do not load in cloud sessions (claude.ai/code) or WSL sessions of the desktop app.

## Install

Each developer installs it once (the repository is private, so they need read access to it):

```bash
claude plugin marketplace add qinscode/qstack
```

```bash
claude plugin install qstack@qstack
```

To work on the plugin itself, load a local clone instead of the installed copy:

```bash
claude --plugin-dir ~/Projects/qstack
```

A project can announce the marketplace and enable the plugin for everyone in its tracked
`.claude/settings.json`. This does not install it: each developer still runs the install command
once, after accepting the folder's trust dialog.

```json
{
  "extraKnownMarketplaces": {
    "qstack": { "source": { "source": "github", "repo": "qinscode/qstack" } }
  },
  "enabledPlugins": { "qstack@qstack": true }
}
```

A private marketplace repository is cloned with each developer's own git credentials (`gh auth login`
or an SSH key that needs no passphrase prompt); every developer needs read access to it.

## Set up a project

Run these in the project's main checkout. `qstack` below stands for
`python3 -I <plugin folder>/bin/qstack`.

1. `qstack init` writes a starter `.claude/qstack.json` with every team key (it never overwrites).
2. Fill in the keys the project has; leave the rest `null`, or delete them. `examples/dust-iq/qstack.json`
   is a complete real one.
3. `qstack doctor` checks it against the checkout: every configured path exists, the task skill is
   found, `gh` and `codex` are on `PATH`. It exits 1 on any `FAIL`.
4. Commit `.claude/qstack.json`. If the project's `.gitignore` ignores `.claude/*`, add
   `!.claude/qstack.json`, and keep `.claude/qstack.local.json` ignored.
5. Each developer who wants more autonomy than the team default writes a personal file (below).

**Using it on your own, without committing anything to the project:** keep `.claude/qstack.json`
untracked in the main checkout (ignore it locally, for example in `.git/info/exclude`, if the
project's `.gitignore` does not already). A worktree that has no file of its own reads the main
checkout's, so every worktree of the project sees it. Teammates see nothing until the file is
committed.

To try a configuration before it is in the repository, point at it:
`QSTACK_TEAM_FILE=/path/to/qstack.json qstack doctor` (and `QSTACK_LOCAL_FILE` for the personal one).

## Configuration

Four layers, later wins. `qstack sources` shows which were read; `qstack config` prints the result.

| # | File | Tracked | May set |
|---|---|---|---|
| 1 | `<plugin>/defaults.json` | in this repository | everything |
| 2 | `<checkout>/.claude/qstack.json` | yes, in the project | everything (the team's facts, constraints and default autonomy) |
| 3 | `~/.claude/qstack.json` | no | `autonomy`, `reviewers`, `pace` |
| 4 | `<main checkout>/.claude/qstack.local.json` | no (gitignored) | `autonomy`, `reviewers`, `pace` |

- Objects merge key by key; a list replaces the list below it.
- A team section in a personal file (3 or 4) is ignored with a warning. Reason: a personal layer may
  automate the team's steps but never relax a team constraint, and this makes that mechanical.
- Layer 4 is read from the **main** checkout, so every worktree of the project sees it without a
  link or a copy.
- A key that is `null` means "this project does not have that". Skills skip what depends on it and
  say so; they never guess.
- An unknown key is reported as a warning (a typo would otherwise be silently ignored).

### Team sections

| Key | Meaning | Example |
|---|---|---|
| `repo.slug`, `repo.defaultBranch` | Read from `git remote get-url origin` and `origin/HEAD` when left `null`. | `"acme/widgets"`, `"main"` |
| `docs.workflow` | The project's workflow document: tiers, steps, where knowledge goes. It wins over `flow` on what a step requires. | `"docs/agents/workflow.md"` |
| `docs.issueTracker`, `docs.triageLabels`, `docs.domain` | The project's tracker, label mapping, and domain/glossary/ADR setup read by the planning, triage, and review skills. | `"docs/agents/domain.md"` |
| `docs.glossary`, `docs.adrDir`, `docs.codingStandards`, `docs.knowledgeDir`, `docs.rulesDir` | Where terms, decisions, standards, findings and agent rules live. | `"GLOSSARY.md"`, `"docs/adr"` |
| `docs.changePolicy` | The document that defines a high-risk change. | `"docs/security/change-policy.md"` |
| `spec.tierRules` | The document with the mechanical large-tier triggers. `null` uses the generic rules in `flow`. | `"docs/requirements/README.md"` |
| `spec.mediumTemplate` | The issue template whose headings a medium-tier spec keeps. | `".github/ISSUE_TEMPLATE/feature.yml"` |
| `spec.large.*` | Where requirement and design documents go, their contracts and template, the id format, the patterns that find a document from an issue number (`<issue>` is replaced by the number), and the command that checks them. | `"verifyCommand": "pnpm requirements verify"` |
| `spec.acceptanceIdFormats` | The ways a test may name the acceptance criterion it proves. | `["#<issue> AC-nn"]` |
| `spec.maxRequirementLines`, `spec.maxDesignLines` | The spec sizes at which `flow` stops and splits. | `400`, `800` |
| `task.skill` | The skill that starts, notes and closes an issue's task. A bare name is the project's or the developer's own skill; `qstack:task` is this plugin's. | `"qstack:task"` |
| `task.branchPattern`, `task.workDir` | Documented issue branch convention (`qstack task` creates and parses `<issue>-<slug>`, also recognizing `<prefix>/<issue>-<slug>`); the folder under the main checkout that holds one work folder per issue. | `"<issue>-<slug>"`, `".work"` |
| `task.specStatusCommand` | A command that reports on an issue's requirement document; `<issue>` is replaced by the number. | `"node scripts/requirements.mjs status \"#<issue>\" --spec"` |
| `worktree.dir` | Where worktrees go, under the main checkout. | `".worktree"` |
| `worktree.localFilesScript`, `worktree.installCommand`, `worktree.depsProbe` | What makes a fresh worktree usable: the project's script that links or copies the gitignored local files (called as `<script> <worktree>`), the dependency install, and a file that shows the install ran. | `"pnpm install --frozen-lockfile"` |
| `worktree.linked`, `worktree.copied`, `worktree.regenerable` | What the script symlinks (paths), what it copies (globs), and which ignored names or globs are safe to delete at teardown. `qstack worktree-leftovers` lists every ignored file outside these three. | `["node_modules", "dist", "*.tsbuildinfo"]` |
| `commit.formatters` | The formatter per area: `{paths, command}`. | `{"paths": "apps/web/**", "command": "pnpm --filter web lint:fix"}` |
| `commit.scopes`, `commit.scopeSource` | The commit scope per area (`{paths, scope, note}`), and the file that is the source of truth for legal scopes. | `"commitlint.config.cjs"` |
| `commit.notes` | The project's own commit and release rules, in sentences. They win over the skill's generic text. | which scopes drive which release unit |
| `board.enabled`, `board.number` | Whether the project uses a GitHub project board, and which (unset: the owner's only open project). | `true`, `6` |
| `board.statusField`, `board.inProgress`, `board.statusOrder` | The status field, the option an item gets while work is open, and the order `task list` groups by. | `"Status"`, `"In Progress"` |
| `board.sprint` | `null`, or the sprint field: `{field, weeks, startParity, format}`. `qstack sprint-name` prints today's. | `{"field": "Sprint", "weeks": 2, "startParity": "odd", "format": "Sprint {year}-W{start:02d}-W{end:02d}"}` |
| `board.notes` | The project's own board rules, in sentences. | `"Never use a Milestone for a sprint."` |
| `ship.skill`, `ship.prTemplate`, `ship.issueTemplatesDir` | The skill that commits, opens the PR and watches CI; the PR template it fills; where the issue templates are. | `"qstack:git-commit"` |
| `tests.targeted` | How to run only the touched tests: a list of `{name, paths, cwd, command, note}`. Rendered into the worker rules. | see `examples/dust-iq/qstack.json` |
| `tests.gates` | The cheap gates (lint, typecheck, build): `{name, paths, command}`. | `{"name": "Biome", "command": "pnpm biome:check"}` |
| `tests.never` | Commands no agent runs locally: `{command, why}`. | the whole-solution test run |
| `tests.wholeProjectWhen` | Sentences naming the cases that need more than the touched tests. | a new database column |
| `merge.method` | `merge`, `squash` or `rebase`. | `"merge"` |
| `merge.anchorCheck` | A check present on every PR. A PR is green only when it is present and every check passed: this stops a merge on webhook checks alone, before the Actions checks have registered. | `"semgrep/ci"` |
| `merge.agentMerge` | `allowed`, or `never` (forces every developer's `autonomy.mergeOnGreen` off). | `"allowed"` |
| `merge.holdPaths` | Regular expressions (Python `re.search`) for paths the agent never merges unreviewed. Default: the agent's own rules. | `["^\\.claude/", "^\\.agents/", "(^|/)(AGENTS|CLAUDE)\\.md$"]` |
| `merge.selfApproval` | `null`, or the record a high-risk PR carries: `{heading, ciLinePrefix}`. `merge-watch` fills the CI line before merging and refuses when the record has none. | `{"heading": "## High-risk self-approval", "ciLinePrefix": "- **CI result:**"}` |
| `merge.notes` | The project's merge rules in sentences, for the ship skill and the reader. | `"Never gh pr merge --auto: ..."` |
| `shared.rules` | Rules about shared resources (a shared test database, production). Rendered into the worker rules. | `"Production is read-only."` |

### Personal sections

| Key | Default | Meaning |
|---|---|---|
| `autonomy.selfAnswerSpecGates` | `false` | The agent answers the spec-grilling questions itself from the code and docs. |
| `autonomy.actOnReviewFindings` | `false` | The agent fixes verified review findings without asking which. |
| `autonomy.commitWhenVerified` | `false` | The agent commits and opens the PR once the work is verified. |
| `autonomy.mergeOnGreen` | `false` | The agent merges once every check has passed, unless a hold applies. |
| `reviewers.codex.enabled` | `true` | Whether the `codex-*` steps run. |
| `reviewers.codex.reasoningEffort`, `timeoutSeconds`, `largeTimeoutSeconds` | `high`, `600`, `900` | How codex is invoked. |
| `pace.specBudgetMinutes`, `pace.prBudgetMinutes` | `90`, `90` | The stage budgets at which the agent stops and reports. |
| `pace.specGateRounds` | `2` | The most grilling rounds on a spec. |
| `pace.announceOverMinutes` | `20` | Runs longer than this are announced with a finish time. |
| `pace.arena.*`, `pace.swarm.*` | 3 candidates / 30 min, 6 workers / 20 min | Fan-out caps. |
| `pace.trialLog` | `~/.claude/qstack/trial-log.tsv` | Where arena and swarm record what each run cost and found. |

`rules/autonomy.md` has the exact behaviour of each switch, on and off. With every switch off, the
agent still does all the work; it stops before each outward step and asks.

Example personal file (`<main checkout>/.claude/qstack.local.json`) for a developer who lets the agent
run to a merged PR:

```json
{
  "version": 1,
  "autonomy": {
    "selfAnswerSpecGates": true,
    "actOnReviewFindings": true,
    "commitWhenVerified": true,
    "mergeOnGreen": true
  }
}
```

## The `qstack` command

| Command | Output | Exit code |
|---|---|---|
| `qstack config` | The merged configuration as JSON; warnings on stderr. | 0 |
| `qstack get merge.anchorCheck` | One value (a string raw, anything else as JSON). `--lines` prints a list one item per line. | 1 when unset (`null`) or unknown |
| `qstack sources` | Each layer's file and whether it was read. | 0 |
| `qstack doctor` | One `OK` / `WARN` / `FAIL` line per check. | 1 on any `FAIL` |
| `qstack init` | Writes the starter `.claude/qstack.json`. | 1 when the file exists |
| `qstack worker-rules` | Renders the worker rules to `<git common dir>/qstack/worker-rules.md` (never tracked, shared by all worktrees) and prints that path. `--print` writes the text to stdout instead. | 0 |
| `qstack session-context` | The always-on rules; empty outside an opted-in project. | 0 |
| `qstack hold-check <pr>` | Each changed path (rename sources included) that matches `merge.holdPaths`. `--stdin` tests a list of paths instead. | 1 held, 2 no files listed, 0 clear |
| `qstack merge-watch <pr>` | Waits for the PR's checks, then merges only when the gate passes and nothing holds the PR. Prints `MERGED <sha>`, `GREEN … - not merged: <why>` or `NOT MERGED - <why>` with the failing checks. `--no-merge` watches only; `--approved` stands for the developer's own word when `autonomy.mergeOnGreen` is off. | 0 merged or green, 1 not green |
| `qstack board-sync [--issue <N>] [--pr <M>]` | Adds the issue and/or PR to the project board, sets `board.statusField` to `board.inProgress`, and ensures & assigns today's Sprint option (triple-guarded against partial GraphQL responses before mutating). | 0 synced or skipped, 1 failed |
| `qstack pull-main` | Fast-forwards `repo.defaultBranch` in the main checkout safely (`git fetch origin` + `merge --ff-only`, or `fetch origin <default>:<default>` when on another branch). Skips dirty trees; leaves ahead or diverged branches untouched. | 0 synced/skipped, 1 failed |
| `qstack task <list\|start\|status\|note\|done>` | Deterministic task management CLI backing `skills/task`: lists open `@me` issues by board Status, creates/reuses/adopts `<n>-<slug>` worktrees, prints status/ACs/spec/notes across paginated comments, updates status or appends `--milestone` notes, and verifies PRs + atomically archives work folders without overwriting. | 0 ok, 1 failed, 2 usage |
| `qstack sprint-name` | Today's sprint name from `board.sprint` (`--date YYYY-MM-DD` for another day). | 1 when no sprint is configured |
| `qstack worktree-leftovers <path>` | The ignored files in a worktree that are not regenerable, linked or copied per the `worktree` section. | 1 when there are any |

## What `merge-watch` guarantees

The merge is one command, not prose a model re-types, so its rules hold whoever runs it:

1. A conflicting PR is refused before watching: GitHub dispatches no workflow for it, so only
   webhook checks would show and it would look green.
2. It waits up to 5 minutes for `merge.anchorCheck` to register. Without an anchor configured it
   requires at least one check.
3. It never trusts the exit code of `gh pr checks --watch` (0 with a cancelled check): the gate is
   the bucket of every check, `pass` or `skipping`.
4. A green PR is merged only when `autonomy.mergeOnGreen` is on (or `--approved` was passed),
   `merge.agentMerge` is not `never`, and no changed path, rename sources included, matches
   `merge.holdPaths`. A PR whose files cannot be listed is not merged.
5. A self-approval record gets its CI line before the merge.
6. It merges with `--<merge.method> --delete-branch`, never `--auto`. When only the branch cleanup
   fails (a worktree still holds the branch), it reports the merge as landed.

`tests/test_merge_watch.py` covers each of these against a stand-in `gh`.

## What `board-sync`, `pull-main`, and `task` guarantee

The other mechanical git/GitHub workflows are tested commands too, not multi-line prose snippets:

1. **`board-sync` validates read-only first and triple-guards Sprint creation.** All project/field
   lookups and the Sprint GraphQL guard run BEFORE any write (`item-add`, `updateProjectV2Field`,
   `item-edit`). Before mutating, `board-sync` checks that the GraphQL lookup returned a list, that
   its length equals `field-list`'s option count, and that every existing option `id` is preserved
   and non-empty — a partial or empty response refuses with zero board writes. (Because GitHub's
   `updateProjectV2Field` API has no server-side compare-and-swap token, avoid concurrent Sprint
   creations at sprint rollover or pre-create upcoming Sprint options.)
2. **`pull-main` never uses `git pull`, never resets, and protects ignored files.** It fetches
   first, resolves `refs/remotes/origin/<default>` unambiguously, passes `--no-overwrite-ignore`
   to `git merge --ff-only`, skips dirty trees, and leaves ahead or diverged default branches
   untouched.
3. **`task` parses flags strictly, scopes every `gh` call to `repo.slug`, and protects data.**
   `argparse(..., allow_abbrev=False)` rejects abbreviated mutation flags and ensures boolean flags
   never swallow positional text; every repo-scoped `gh` call passes `--repo`; board reads query
   the exact configured `board.statusField` and project node ID via GraphQL; paginated comment
   reads work without `--slurp` and reject non-array responses; `start` / `note` / `done` print the
   resolved `#N <title>` before mutating; `done` verifies the PR actually belongs to the resolved
   issue (and `--allow-merged` accepts a closed issue after `Closes #N`); and `done --archive`
   rejects symlinks and uses a single-syscall exclusive directory rename (`renamex_np(RENAME_EXCL)`
   on macOS, `renameat2(RENAME_NOREPLACE)` on Linux) so it never overwrites or splits a work folder.

`tests/test_board_and_task.py` covers each of these against real temporary git repositories and the
stand-in `gh`.

## Replacing the task or ship skill

A project that keeps its own sets `task.skill` or `ship.skill` to that skill's bare name. `flow`
expects:

- **A task skill** with four subcommands: `start #n` (creates or reuses the issue's branch and
  worktree and does the project's bookkeeping), `note` (posts the Done / Next / Blockers note to the
  issue), `status` (reads the issue back), `done` (closes out the task once the PR is open).
- **A ship skill** that commits with the project's convention, pushes, opens the PR from a body it
  is handed, and leaves the merge to `qstack merge-watch`.

`qstack doctor` warns when a configured skill is found only in the developer's own `~/.claude`
(teammates would not have it).

## How the rules reach an agent

- **The main session** gets `rules/session.md` from the SessionStart hook, in an opted-in
  repository only. It names `rules/pace.md` and `rules/autonomy.md` for the full text.
- **A subagent** gets nothing automatically. The first line of every brief is
  `Read <path printed by qstack worker-rules> before anything else.` The rendered file combines the
  plugin's `rules/worker.md` with the project's `tests` and `shared.rules`.
- **Codex** reads the repository's `AGENTS.md` on its own; the `codex-*` skills pass it the spec
  paths and the project's test commands.

## Develop

```bash
python3 -m unittest discover -s tests -v
```

```bash
claude plugin validate .
```

Skill text refers to plugin files as `${CLAUDE_PLUGIN_ROOT}/...` (Claude Code substitutes it in
skill bodies and hook commands). Text that is handed on to a subagent or to codex cannot use that
variable: it gets an absolute path the calling skill fills in (`<WORKER_RULES>`, `{REFERENCES_DIR}`).

## Attribution

See [LICENSE](LICENSE) (MIT):

- `skills/grilling`, `skills/domain-modeling`, `skills/to-spec`, `skills/to-tickets`, `skills/tdd`,
  `skills/code-review`, `skills/pr`, `skills/implement-spec`, `skills/triage`, `skills/wayfinder`,
  `skills/diagnosing-bugs`, `skills/research`, `skills/codebase-design`, and `skills/handoff` are
  adapted from [`mattpocock/skills`](https://github.com/mattpocock/skills) v1.3.1 (MIT) and wired
  directly into `.claude/qstack.json`.
- `skills/arena`, `skills/swarm`, and the bar and report sections of `rules/worker.md` are adapted
  from `pstack` (cursor/plugins, MIT).
- `skills/pr`'s Summary visuals menu is adapted from Dex Horthy's `show-me` (Humanlayer).
