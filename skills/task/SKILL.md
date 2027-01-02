---
name: task
description: Task management on GitHub Issues plus the project board, as a thin wrapper over `gh`. Subcommands - `task list` (my open issues by board Status, with sub-issue progress), `task start #n` (worktree and issue branch, board In Progress, work folder, then the work itself as a `flow` run), `task note "<text>"` (update the issue's one status comment; `--milestone` appends a new comment), `task status` (title, board Status, size, flow step, acceptance criteria, latest progress), `task done` (once the PR is open, promote and archive the work folder and post the final note). Use when the user says "task list", "start #3511", "pick up / continue #n", "what am I working on", "post a progress note", "where was I on this issue", or before ending a session that worked on an issue. NOT for creating or splitting issues, and NOT for committing, opening the PR or merging (that is the ship skill). Every project fact comes from `.claude/qstack.json`.
allowed-tools: Bash(git *), Bash(gh *), Bash(python3 *)
---

# task

GitHub Issues plus the project board are the only task store. There is no local task database and
no pointer file. All mechanical git, GitHub, and board operations run through the tested CLI
`python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" task <subcommand>`, reading every project fact from
`.claude/qstack.json`.

## Core rules

- **Status** is the board's Status field (`cfg.board.statusField`). An issue stays in progress
  (`cfg.board.inProgress`) while its PR is open, and the board moves it on when its PR closes it.
  Projects with `cfg.board.enabled` false skip every board step automatically.
- **The current issue is the current branch.** `qstack task` uses `<n>-<slug>` branches (with or
  without a `<prefix>/` in front on existing branches; `--slug` must be a single path-free segment).
  On the default branch or a non-issue branch, ask which `#n` the user means and pass `--issue <n>`.
- **The work folder** is `<main checkout>/<cfg.task.workDir>/<n>/`: research notes, plans, and
  scratch evidence. It is gitignored and lives under the main checkout, so it survives worktree
  removal. A tracked file never links into it.
- **Hard rule:** before ending a session that worked on an issue, run `task note` with Done, Next,
  and Blockers. Nothing injects state into the next session; it reads this note. When resuming an
  issue branch or asked to "continue #n", run `task status` before anything else, then go on with
  `flow` at the step it shows.

## Subcommands

### `task list`

My open issues (assigned to `@me`), grouped by board Status in `cfg.board.statusOrder` (or
ungrouped when `cfg.board.enabled` is false), with sub-issue progress. Show the output as is; do
not open each issue. If it warns that the count reached `--limit` (default 1000), re-run with a
higher `--limit`.

```bash
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" task list            # optional: --limit <N> --project <N>
```

### `task start #n`

Prints the resolved `#n <title>` before mutating anything, rejects pull requests or closed issues,
and then:

1. Finds or creates the `<n>-<slug>` worktree in order: reuse existing worktree → attach local
   branch → track remote branch → adopt a clean worktree that Claude Desktop made (on
   `claude/*` with 0 commits ahead, wherever the app keeps its worktrees) → create under `<main checkout>/<cfg.worktree.dir>/` from
   `origin/<cfg.repo.defaultBranch>`.
   - A branch is skipped when a merged PR has its exact head commit, so the next PR of an issue gets a
     new branch. Without `--slug`, a name such a branch still holds gets `-2`, `-3` and so on.
   - With `--slug`, only the branch `<n>-<slug>` is continued. Pass it for a second PR of the same
     issue, or to work beside another branch of the issue.
   - Started inside a desktop-app worktree whose branch already names the issue, it renames
     `claude/<n>-<slug>-<6 hex digits>` to `<n>-<slug>`, unless that branch is on origin or the short name is taken.
2. Runs the default-branch copy of `cfg.worktree.localFilesScript` (when configured).
3. Creates `<main checkout>/<cfg.task.workDir>/<n>/`, assigns the issue to `@me`, and sets board
   Status to `cfg.board.inProgress` (when `cfg.board.enabled` is true).
4. When the worktree already has dependencies installed (`cfg.worktree.depsProbe` exists in it), runs
   `cfg.worktree.installCommand` there, so an adopted or reused worktree does not keep old packages.

```bash
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" task start <n>       # optional: --slug <slug> --project <N>
```

After it runs:

- If the worktree is not this session's own folder, use absolute paths under the printed `Worktree:`
  (or `git -C`), and never edit the main checkout.
- In Claude Code, a worktree under `.claude/worktrees/` that this session did not start in can refuse
  every edit as "another session's worktree". Before the first edit, call `EnterWorktree` with `path` set
  to the worktree, when the session has that tool. Before `merge-watch`, call `ExitWorktree` and keep the
  worktree, because the cleanup after the merge removes the folder.
- A new worktree has no installed dependencies: run `cfg.worktree.installCommand` in it when needed.
  `Dependencies NOT updated` means the same: run it before the first commit.
- Run `task status` next to read the issue and its acceptance criteria.
- **Then do the work as a `flow` run:** read `${CLAUDE_PLUGIN_ROOT}/skills/flow/SKILL.md` and go on from its
  section 1 (size the change); step A is done. A small change skips most steps there. Do not, when a
  `flow`, `sdd` or `autopilot` run called `task start`, or when the developer asked only for the worktree.

### `task status`

Prints the current issue's title, state, board Status, size, mode and flow step (as the last
`task note` recorded them, or `not recorded`), sub-issue progress, acceptance criteria (the
`Acceptance Criteria` heading or checkbox lines in the body, plus `cfg.task.specStatusCommand` when
configured), and latest `task note` / newer milestone comment (across paginated comments).

```bash
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" task status          # optional: --issue <n> --project <N>
```

Open the answer with the size, mode and step lines as printed, then say what is being done, the next
step and what waits for the developer, from the note. When size and step are `not recorded`, say so;
do not guess them: when you go on with the work, size the change as `flow` section 1 says and take the
first step not yet done. For a large-tier issue, read the
requirement document's acceptance criteria in full before editing code.

### `task note "<text>"`

Updates the issue's single `<!-- task:status -->` comment in place (write it whole, not as a delta,
preserving what another author's note still needs). Pass `--milestone` to append a permanent
timeline comment (`<!-- task:milestone -->`) for a PR merge, release, decision, or verified AC.

```bash
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" task note --stdin <<'EOF'
**Done:** ...
**Next:** ...
**Blockers:** none
EOF

# During a flow run, also record where it is (kept by later notes that omit them):
#   --tier small|medium|large  --tier-reason "<trigger>"  --step <A-J>  --skip <letters|none>
# The first such note needs --tier and --step. The command prints the resulting progress lines.

# Milestone comment (boolean --milestone never swallows positional text):
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" task note --milestone "PR #123 merged."
```

### `task done`

Run once the PR is open. It does not touch the board: the issue stays in progress until its PR
closes it.

1. Verify a PR linked to the issue and list `<main checkout>/<cfg.task.workDir>/<n>/`:

   ```bash
   python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" task done          # add --allow-merged (and --issue <N> --pr <M> from main) if already merged
   ```

   `--allow-merged` also accepts a closed issue (for example when `Closes #N` already closed it on
   merge). Passing `--issue <M>` from another issue's branch never accepts the current branch's PR.

2. If the work folder is non-empty, ask the user which files hold something durable (with
   `cfg.autonomy.commitWhenVerified` on and a `flow` run in progress, decide by `flow` step H):
   - a finding (how something works, an investigation's result, calibration data) →
     `cfg.docs.knowledgeDir`, in that directory's own format, plus its index row;
   - a trap the next implementer would hit → `cfg.docs.rulesDir` (short, path-scoped). When a rule
     already covered it, it is a repeat: follow "A repeat gets a check" in `flow` step H instead.

   Write the promoted text (rewritten, never a copy of raw data), **commit it on this branch and
   push**, so it lands in the same PR. Skip this when the folder is empty or nothing is picked.

3. Atomically archive the work folder to `_archive/<n>/` (refuses to overwrite an existing archive
   directory, even an empty one) and post the final `task note` (the PR link, what is left, and any
   acceptance criterion waiting on a release with its due date):

   ```bash
   python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" task done --archive --stdin <<'EOF'
   **Done:** PR <url> opened.
   **Next:** ...
   **Blockers:** none
   EOF
   ```
