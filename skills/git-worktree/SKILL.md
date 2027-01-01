---
name: git-worktree
description: Use when creating a git worktree for isolated work outside the task skill's `start` (small work with no issue, a scratch or verification checkout), or when an existing worktree is missing its gitignored local files - permission prompts recur for already-allowed commands, personal rules are ignored, a dev server has no local config, or tools are "not found" because dependencies were never installed. Git checks out only tracked files, so every new worktree lacks the gitignored personal and local-config files; this skill creates the worktree from the default branch and sets those up through the project's own script. Also covers the guarded teardown of finished worktrees. Every project fact comes from `.claude/qstack.json`.
---

# Git Worktree

A git worktree checks out **tracked** files only. A project usually has gitignored files every
session needs (personal instructions, a permission allowlist, hooks, local environment and
connection settings), so a bare `git worktree add` produces a checkout that silently behaves
differently from the main checkout. The project names what makes a worktree usable in the
`worktree` section of its configuration:

| Key | What it is |
|---|---|
| `cfg.worktree.dir` | Where worktrees go, under the main checkout (gitignored). |
| `cfg.worktree.localFilesScript` | The project's script that links or copies the gitignored local files into a worktree. Called as `<script> <worktree-path>`. |
| `cfg.worktree.installCommand` | The dependency install to run in a fresh worktree. |
| `cfg.worktree.depsProbe` | A file whose presence shows the install ran. |
| `cfg.worktree.linked` | The paths the script symlinks (personal config: one source of truth in the main checkout). |
| `cfg.worktree.copied` | Glob patterns of the files it copies (app config a worktree may change for a test). |
| `cfg.worktree.regenerable` | Names or globs of ignored files and folders that are safe to delete at teardown (build output, dependency folders). |

Read them once: `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" config autonomy.cleanupWorktreeOnMerge task.skill worktree`. A `null` key means the project
has no such thing: skip that step and say so. Each block below is self-contained (every Bash call
is a fresh shell).

**Announce at start:** "I'm using the git-worktree skill to set up the worktree and its local files."

## Step 0: Detect existing isolation

```bash
GIT_DIR=$(cd "$(git rev-parse --git-dir)" && pwd -P)
GIT_COMMON=$(cd "$(git rev-parse --git-common-dir)" && pwd -P)
[ "$GIT_DIR" != "$GIT_COMMON" ] && echo "IN WORKTREE" || echo "IN MAIN CHECKOUT"
```

- **`IN WORKTREE`** → do NOT create another worktree. Skip to **Step 2**: this is also the path for
  repairing a worktree created by the task skill, the desktop app or a bare `git worktree add`.
- **`IN MAIN CHECKOUT`** → continue to Step 1.

## Step 1: Create the worktree

Issue work goes through the task skill's `start #n` instead (`cfg.task.skill`: it names the branch,
assigns the issue and sets the board). Use this step for work without an issue. Branch name
`<type>/<slug>` with a conventional-commit type (`fix/heatmap-legend`). The worktree directory starts
with the creation date and flattens the slash: branch `fix/heatmap-legend` created 2026-11-17 →
`<dir>/2026-11-17-fix-heatmap-legend`. The date makes `ls` sort oldest first, so stale worktrees are
visible at a glance for Step 4. Only the directory carries the date.

New branches start from a fresh `origin/<default>` with `--no-track`: basing on the main checkout's
`HEAD` would drag in whatever branch another session left checked out there.

```bash
BRANCH="<type>/<slug>"
q() { python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" "$@"; }
DEFAULT=$(q get repo.defaultBranch) || exit 1
MAIN_REPO="$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")"
BASE_DIR="$MAIN_REPO/$(q get worktree.dir)" || exit 1
WT="$BASE_DIR/$(date +%Y-%m-%d)-$(printf '%s' "$BRANCH" | tr / -)"
mkdir -p "$BASE_DIR"

# The branch may already exist, and may be checked out in another worktree.
EXISTING_WT=$(git for-each-ref --format='%(worktreepath)' "refs/heads/$BRANCH")
if [ -n "$EXISTING_WT" ]; then
  WT="$EXISTING_WT"; echo "Reusing existing worktree: $WT"
elif git show-ref --verify --quiet "refs/heads/$BRANCH"; then
  git worktree add "$WT" "$BRANCH" || exit 1          # branch exists, not checked out: attach (no -b)
  touch "$(git -C "$WT" rev-parse --absolute-git-dir)/qstack-worktree"   # ours: a sweep may remove it
else
  git fetch origin "$DEFAULT" --quiet && git worktree add --no-track -b "$BRANCH" "$WT" "origin/$DEFAULT" || exit 1
  touch "$(git -C "$WT" rev-parse --absolute-git-dir)/qstack-worktree"
fi
cd "$WT"

# A reused or attached worktree can carry a PREVIOUS session's uncommitted work.
PREDIRTY=$(git status --porcelain)
[ -n "$PREDIRTY" ] && printf 'PRE-EXISTING uncommitted changes in this worktree; report them to the user before proceeding:\n%s\n' "$PREDIRTY"
echo "Worktree: $WT"
```

A reused worktree with uncommitted changes may be another session's live work: never clean or reset
it, and report it before starting, or it gets bundled into this change's commits.

If `git worktree add` fails with a permission or sandbox error, tell the user and stop. Never fall
back to working in the main checkout.

## Step 2: Link and copy the local files

Skip when `cfg.worktree.localFilesScript` is `null`.

Run the **default-branch copy** of the script: a worktree on an older branch may not have it, and
the main checkout may have any branch checked out.

```bash
WT="<worktree absolute path>"
q() { python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" "$@"; }
DEFAULT=$(q get repo.defaultBranch) || exit 1; SCRIPT=$(q get worktree.localFilesScript) || exit 1
git -C "$WT" fetch origin "$DEFAULT" --quiet
LOCAL_FILES=$(git -C "$WT" show "origin/$DEFAULT:$SCRIPT") && bash -c "$LOCAL_FILES" worktree-local-files "$WT"
```

What the script links and copies is the project's decision and lives in the script, not here; the
`linked` and `copied` lists in the configuration mirror it for Steps 3 and 4. To add a file, change
the script (and those lists) in a PR, then run the sweep below once it merges.

**Sweep every worktree at once** (from the main checkout, for example after the script gained a file):

```bash
q() { python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" "$@"; }
DEFAULT=$(q get repo.defaultBranch) || exit 1; SCRIPT=$(q get worktree.localFilesScript) || exit 1
MAIN_REPO="$(git rev-parse --show-toplevel)"
git fetch origin "$DEFAULT" --quiet
LOCAL_FILES=$(git show "origin/$DEFAULT:$SCRIPT") || exit 1
git worktree list --porcelain | sed -n 's/^worktree //p' | while IFS= read -r wt; do
  [ "$wt" = "$MAIN_REPO" ] || [ ! -d "$wt" ] && continue
  bash -c "$LOCAL_FILES" worktree-local-files "$wt"
done
```

## Step 2.5: Install dependencies

Skip when `cfg.worktree.installCommand` is `null`. A fresh worktree has no installed dependencies,
and every worktree that skipped this later failed mid-task with a tool "not found".

```bash
WT="<worktree absolute path>"
INSTALL=$(python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" get worktree.installCommand) || exit 1
( cd "$WT" && eval "$INSTALL" )
```

- Do not symlink the main checkout's dependency folder instead: a concurrent install there (another
  session) changes modules under you mid-run.
- If a concurrent install breaks this worktree's modules (a tool "not found", a dangling package
  link), run the install here again.
- An existing worktree that moved to a newer commit keeps its old packages:
  `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" worktree update-deps`, run inside it, brings them up
  to date.
- Git hooks a package's install step sets up (for example Husky's) exist only after the install;
  without it commits skip the commit-message hook.

## Step 3: Verify

```bash
WT="<worktree absolute path>"
q() { python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" "$@"; }
q get --lines worktree.linked | while IFS= read -r f; do
  [ -e "$WT/$f" ] && echo "OK      $f" || echo "MISSING $f"
done
PROBE=$(q get worktree.depsProbe) && { [ -e "$WT/$PROBE" ] && echo "OK      dependencies installed" || echo "MISSING dependencies; run Step 2.5"; }
```

A `MISSING` line for a file that also does not exist in the main checkout is expected (nothing to
link). Anything else: run Step 2 again.

A session that started before the links existed has already loaded its settings: an allowlist and
personal instructions take effect from the next session started in this worktree.

### Report

End by printing the worktree's ABSOLUTE path and pinning yourself to it. Relative paths after
entering a worktree resolve against the session's own folder, which is usually the main checkout.

```
Worktree ready at <WT absolute path> on branch <BRANCH> (from origin/<default> <short sha>)
Local files: <what the script linked and copied, or "no script configured">
Dependencies: <installed with <command>, or "no install configured">
All later file operations use <WT>/… absolute paths.
```

In Claude Code, a worktree under `.claude/worktrees/` that this session did not start in can refuse
every edit as "another session's worktree". Before the first edit, call `EnterWorktree` with `path` set
to the worktree, when the session has that tool. Before `merge-watch`, call `ExitWorktree` and keep the
worktree, because the cleanup after the merge removes the folder.

## Step 4: Teardown (on request, unless `cfg.autonomy.cleanupWorktreeOnMerge` is on)

> **Automated option:** Run `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" worktree sweep` to scan and classify every worktree against all four rules below (`DESKTOP-APP`, `REMOVABLE`, `KEEP` including `~/.gemini/antigravity/worktrees/*`), wait for explicit user confirmation on the `REMOVABLE` list, then run `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" worktree sweep --apply` to perform steps 4a–4c safely without touching `.claude/worktrees/*` or using `--force` / `-D`. Setting `autonomy.cleanupWorktreeOnMerge: true` also cleans each newly merged managed worktree automatically inside `qstack merge-watch`, and `qstack pull-main` removes the ones it missed in the background 24 hours after their PR merged (`git worktree lock <path>` keeps one). With `worktree.sweepDesktopApp: true` that background sweep also takes the worktrees Claude Desktop made, under the same conditions; the sessions stay in the app.

Each worktree carries its own dependencies and build output, so they add up. When asked to clean
up, scan from the main checkout. A worktree is removable ONLY when all four hold:

1. its branch (or detached `HEAD`) is merged into `origin/<default>`,
2. `git status --porcelain` is empty,
3. it has no commits ahead of `origin/<default>`,
4. **it is not owned by an active external session.** Worktrees under `.claude/worktrees/`, or with
   a `claude-desktop-worktree` file in their git directory, belong to Claude Desktop and may still
   be attached to unarchived sessions even when their branch is merged and clean. A session whose
   folder is gone keeps its history, but goes on in the main checkout. A `qstack-worktree` file there instead means qstack made it. Report them separately and tell the user to archive those sessions in the desktop app (which cleans up the
   worktree itself), rather than deleting them from disk, unless the user explicitly confirms a
   specific directory has no session attached.

Anything else → **KEEP and report**; never delete. Uncommitted work has been found parked in
worktrees whose branch was already merged.

```bash
DEFAULT=$(python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" get repo.defaultBranch) || exit 1
git fetch origin
MAIN_REPO="$(git rev-parse --show-toplevel)"
git worktree list --porcelain | sed -n 's/^worktree //p' | while IFS= read -r wt; do
  [ "$wt" = "$MAIN_REPO" ] && continue
  b=$(git -C "$wt" branch --show-current)
  ref="${b:-HEAD}"; label="${b:-(detached)}"
  dirty=$(git -C "$wt" status --porcelain | wc -l | tr -d ' ')
  merged=no; git -C "$wt" merge-base --is-ancestor "$ref" "origin/$DEFAULT" 2>/dev/null && merged=yes
  ahead=$(git -C "$wt" rev-list --count "origin/$DEFAULT..$ref" 2>/dev/null || echo "?")
  gd=$(git -C "$wt" rev-parse --absolute-git-dir); owner="$wt"
  [ -e "$gd/qstack-worktree" ] && owner=qstack
  [ -e "$gd/claude-desktop-worktree" ] && owner="$MAIN_REPO/.claude/worktrees/x"
  case "$owner" in
    "$MAIN_REPO/.claude/worktrees/"*)
      echo "DESKTOP-APP (archive in app, do not rm): $wt ($label) merged=$merged dirty=$dirty ahead=$ahead" ;;
    *)
      if [ "$merged" = yes ] && [ "$dirty" = 0 ] && [ "$ahead" = 0 ]; then
        echo "REMOVABLE: $wt ($label)"
      else
        echo "KEEP: $wt ($label) merged=$merged dirty=$dirty ahead=$ahead"
      fi ;;
  esac
done
```

Show the REMOVABLE list to the user and **wait for explicit confirmation**.

> The scan and `git worktree remove` disagree on "clean": `git status --porcelain` honours
> `.gitignore`, but `git worktree remove` also refuses on **ignored** files (dependencies, build
> output, the Step 2 links and copies). Expect a bare remove to fail; 4a to 4c deal with that
> without `--force`.

Removal, per confirmed worktree, in this order:

**4a. Confirm every ignored file is regenerable.** Never skip to `--force`.

```bash
wt="<worktree absolute path>"
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" worktree-leftovers "$wt"
```

It lists the ignored paths that are neither in `cfg.worktree.regenerable`, nor a Step 2 link
(`cfg.worktree.linked`), nor a Step 2 copy (`cfg.worktree.copied`), and exits 1 when there are any.
For each one it prints, compare it with the main checkout (`cmp`) or the branch commit before
deciding; do not go on until it prints none. A copied config file is safe to delete only if the
original still exists in the main checkout.

**4b. Delete the links by name, then everything else that is ignored.** Never `rm -rf` a directory
that also holds tracked files (`.claude`, for example): that deletes tracked files, the worktree
goes dirty, and `git worktree remove` refuses.

```bash
wt="<worktree absolute path>"
q() { python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" "$@"; }
q get --lines worktree.linked | while IFS= read -r f; do
  [ -L "$wt/$f" ] && rm -f "${wt:?}/${f:?}"         # a symlink only: removes the link, never its target
  [ -e "$wt/$f" ] && echo "NOT A LINK, left alone: $f (compare it with the main checkout before deleting)"
done
git -C "$wt" clean -fdX                              # ignored files only; 4a confirmed they are all regenerable
git -C "$wt" status --porcelain --ignored=matching   # must print nothing before continuing
```

**4c. Record HEAD, then remove with the guards still live.**

```bash
head_sha=$(git -C "$wt" rev-parse HEAD) || exit 1
b=$(git -C "$wt" branch --show-current)
git worktree remove "$wt"   # NEVER --force; if it still refuses, go back to 4a
[ -n "$b" ] && git branch -d "$b"   # -d refuses unmerged; NEVER -D; skipped for detached HEAD
```

**4d. A failed `git worktree remove` can leave the worktree half-removed.** It may delete the
worktree's `.git` file and deregister it while leaving what it could not delete. Then:

- `git -C "$wt" …` resolves up to the **main** repository and reports the main checkout's state.
  Do not read it as the worktree's.
- The guard is gone. Before deleting the leftovers, diff each against the `head_sha` captured in 4c:

  ```bash
  while IFS= read -r f; do
    rel="${f#$wt/}"
    git cat-file -e "$head_sha:$rel" 2>/dev/null \
      && { git show "$head_sha:$rel" | cmp -s - "$f" || echo "DIFFERS: $rel"; } \
      || echo "NOT IN COMMIT: $rel"
  done < <(find "$wt" -type f)
  ```

  Only when that prints nothing: `rm -rf "${wt:?}" && git worktree prune`, then `[ -n "$b" ] && git branch -d "$b"`.

`gh pr merge --delete-branch` run inside a worktree removes that worktree itself; there is nothing
left to tear down then.

## Guardrails

- **Stage explicit paths, never `git add -A` / `git add .`.** A blanket add sweeps in whatever a
  session left lying around.
- **Links are not isolation.** Editing a linked file inside a worktree edits the main checkout's
  file, for every session. That is the point for personal config; change it deliberately.
- **Never rewrite a tracked settings file to absolute paths** to make a worktree work; it is shared
  with the team. The links are the fix.
- **Never `--force` a worktree removal and never `git branch -D`.**

## Troubleshooting

| Symptom | First fix | Still failing |
|---|---|---|
| Permission prompts for commands the main checkout allows, or personal rules ignored | Step 2, then start a new session | The link dangles (`ls -l`; the main checkout moved): remove it and run Step 2 again. Confirm the session's folder is the worktree root. |
| A dev server or app has no local config | Step 2 copies; then restart it | The main checkout lacks the file too: see the app's example config. |
| A tool is "not found" | Step 2.5 | A concurrent install broke the modules: run it again. |
| `git worktree add`: parent directory missing | `mkdir -p` the worktree directory, retry Step 1 | Confirm `cfg.worktree.dir`. |
| `git worktree add`: branch already exists or is checked out | Step 1's three-way logic reuses or attaches | A stale registration (directory deleted by hand): `git worktree prune`, retry. |

## Quick reference

| Situation | Action |
|---|---|
| Issue work | The task skill's `start #n` (it runs the local-files script itself); Step 2 only if it printed that local files were not set up |
| Work without an issue, in the main checkout | Step 1, Step 2, Step 2.5 |
| Already in a worktree (any creator) | Step 2 (and 2.5 if dependencies are missing) |
| Repairing many worktrees | The Step 2 sweep from the main checkout |
| A reused worktree has uncommitted files | Step 1 prints them; report to the user before working |
| Worktrees eating disk | Step 4 guarded teardown; the user confirms the REMOVABLE list first |
