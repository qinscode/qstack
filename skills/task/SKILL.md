---
name: task
description: Task management on GitHub Issues plus the project board, as a thin wrapper over `gh`. Subcommands - `task list` (my open issues by board Status, with sub-issue progress), `task start #n` (worktree and issue branch, board In Progress, work folder), `task note "<text>"` (update the issue's one status comment; `--milestone` appends a new comment), `task status` (title, board Status, acceptance criteria, latest progress), `task done` (once the PR is open, promote and archive the work folder and post the final note). Use when the user says "task list", "start #3511", "pick up / continue #n", "what am I working on", "post a progress note", "where was I on this issue", or before ending a session that worked on an issue. NOT for creating or splitting issues, and NOT for committing, opening the PR or merging (that is the ship skill). Every project fact comes from `.claude/qstack.json`.
---

# task

GitHub Issues plus the project board are the only task store. There is no local task database and
no pointer file.

- **Status** is the board's Status field. An issue stays in progress while its PR is open, and the
  board moves it on when it closes. A project without a board (`cfg.board.enabled` false) skips
  every board step below.
- **The current issue is the current branch.** Issue branches are `<n>-<slug>`
  (`cfg.task.branchPattern`); [The current issue](#the-current-issue) reads the number and checks it
  before anything is written. On the default branch, or a branch that names no issue, there is
  none: ask which `#n` the user means, and set `N` by hand in the block.
- **The work folder** is `<main checkout>/<cfg.task.workDir>/<n>/`: research notes, plans and
  scratch evidence. It is gitignored and lives under the main checkout, so it survives worktree
  removal. A tracked file never links into it.
- **Hard rule:** before ending a session that worked on an issue, run `task note` with what is done,
  what is next and any blocker. Nothing injects state into the next session; it reads this note.
- **Read the issue on demand:** when the branch is an issue branch or the user says "continue #n",
  run `task status` before anything else.

Configuration: `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" config` prints it; `cfg.<key>` means a key
of that output. The blocks read the values they need themselves, through the `q` function on their
first line.

Every block below is self-contained: each Bash call starts a fresh shell, so never split a block
across calls or rely on a variable from an earlier one. Run it from inside the repository, in any
worktree. Each block stops (`exit 1`) on a failed `gh` or `git` call rather than carrying on.

## The current issue

Every block that acts on the current issue starts with these lines. They set `N`, `BR` and `REPO`,
and stop rather than guess:

- `<n>-<slug>`, with or without a `<prefix>/` in front (`codex/3498-report-weather-api`), is issue `n`.
- The number must be an issue, not a pull request. Its title is printed, so a wrong target shows
  before anything is written. A closed issue stops the block unless `N` was set by hand (the final
  note after a merge, or reading an old issue).

```bash
N=""                                     # empty = read from the branch; set it to name the issue by hand
REPO=$(gh repo view --json nameWithOwner -q .nameWithOwner) || exit 1
BR=$(git branch --show-current); B=${BR##*/}; BY_HAND=$N
[ -n "$N" ] || N=$(printf '%s' "$B" | sed -nE 's/^([0-9]+)-.*/\1/p')
[ -n "$N" ] || { echo "No current issue: branch '$BR' names none. Ask which #n, and set N by hand."; exit 1; }
WHAT=$(gh api "repos/$REPO/issues/$N" --jq '(if has("pull_request") then "pr" else .state end) + " " + .title') || exit 1
case "$WHAT" in
  "open "*)   echo "Current issue: #$N ${WHAT#open }" ;;
  "closed "*) [ -n "$BY_HAND" ] || { echo "#$N is closed (${WHAT#closed }). Set N=$N by hand to use it anyway."; exit 1; }
              echo "Current issue: #$N ${WHAT#closed } (closed)" ;;
  *)          echo "#$N is a pull request, not an issue (${WHAT#pr }). Set N to the issue's number."; exit 1 ;;
esac
```

## The board lookup

Every block that reads or writes the board starts with these lines. The project is
`cfg.board.number`, or with that unset, the owner's only open project. If the owner has more than
one open project and none is configured, the lookup stops: ask the user which one is the board.

```bash
q() { python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" "$@"; }
[ "$(q get board.enabled)" = "true" ] || { echo "This project has no board configured (board.enabled is false): skip the board step."; exit 0; }
PROJ=$(q get board.number 2>/dev/null || true)   # empty = the owner's only open project
REPO=$(gh repo view --json nameWithOwner -q .nameWithOwner) || exit 1; OWNER=${REPO%%/*}
BOARD=$(gh project list --owner "$OWNER" --format json --jq "[.projects[] | select(.closed|not) | select(\"$PROJ\"==\"\" or (.number|tostring)==\"$PROJ\")] | if length==1 then .[0] | \"\(.number) \(.title)\" else error(\"expected one open project, found \(length); set board.number\") end") || exit 1
PROJ=${BOARD%% *}; BOARD_TITLE=${BOARD#* }
```

## Setting the board Status

`task start` uses this block. `item-add` is idempotent and returns the item id, so it also adds an
issue that is not on the board yet. The option name is matched case-insensitively. The skill never
edits the board's fields: a missing option stops the block.

```bash
# ...the current-issue lines here, with N="3511" on their first line: the issue, checked and printed...
# ...the board lookup lines here...
WANT=$(q get board.inProgress) || exit 1; FIELD_NAME=$(q get board.statusField) || exit 1
ITEM=$(gh project item-add "$PROJ" --owner "$OWNER" --url "https://github.com/$REPO/issues/$N" --format json --jq .id) || exit 1
PROJ_ID=$(gh project view "$PROJ" --owner "$OWNER" --format json --jq .id) || exit 1
WANT_LC=$(printf '%s' "$WANT" | tr '[:upper:]' '[:lower:]')
IDS=$(gh project field-list "$PROJ" --owner "$OWNER" --format json --jq ".fields[] | select(.name==\"$FIELD_NAME\") | \"\(.id) \([.options[] | select(.name|ascii_downcase==\"$WANT_LC\") | .id][0] // \"\")\"") || exit 1
FIELD=${IDS%% *}; OPT=${IDS#* }
[ -n "$FIELD" ] && [ -n "$OPT" ] || { echo "The board's $FIELD_NAME field has no '$WANT' option. Ask the board owner to add it (project settings)."; exit 1; }
gh project item-edit --id "$ITEM" --project-id "$PROJ_ID" --field-id "$FIELD" --single-select-option-id "$OPT" >/dev/null || exit 1
echo "#$N board $FIELD_NAME: $WANT"
```

## `task list`

My open issues (assigned to me), grouped by board Status in the order of `cfg.board.statusOrder`,
with sub-issue progress. Without a board, list them ungrouped:
`gh issue list --assignee @me --state open`.

```bash
# ...the board lookup lines here...
ORDER=$(q get board.statusOrder) || exit 1     # a JSON list, for example ["In Progress","Todo","Done"]
gh issue list --assignee @me --state open --limit 1000 --json number,title,projectItems,subIssuesSummary --jq "
  ($ORDER) as \$order
  | map(. + {s: ([.projectItems[]? | select(.title==\"$BOARD_TITLE\") | .status.name][0] // \"Not on the board\")})
  | group_by(.s) | sort_by(.[0].s as \$s | (\$order | index(\$s)) // 99) | .[]
  | \"\(.[0].s) (\(length))\", (sort_by(.number) | .[] | \"  #\(.number) \(.title)\" + (if .subIssuesSummary.total > 0 then \"  [\(.subIssuesSummary.completed)/\(.subIssuesSummary.total) sub-issues done]\" else \"\" end))"
```

Show the output as is. Do not open each issue. (If the counts add up to 1000, raise `--limit`.)

## `task start #n`

1. The branch name is `<n>-<slug>`: the issue title without its `[Type]` prefix, lowercased, cut to
   six words. If that reads badly, set `SLUG` by hand.
2. The worktree, in this order:
   - **A branch for this issue is already checked out** in some worktree (a previous session, or
     another tool's `<prefix>/<n>-<slug>`): reuse it.
   - **Such a branch exists** but is not checked out, locally or only on `origin`: attach a new
     worktree to it.
   - **This session runs in a fresh desktop-app worktree** (`<main checkout>/.claude/worktrees/<name>`
     on branch `claude/<name>`, clean, no commits of its own): rename its branch to `<n>-<slug>`
     instead of nesting a second worktree. Run the block from this session's own folder; any other
     worktree is never adopted.
   - **Otherwise** create `<main checkout>/<cfg.worktree.dir>/<n>-<slug>` from `origin/<default>`.
     That directory is the one location for worktrees this skill creates (gitignored;
     `.claude/worktrees/` belongs to the desktop app).

   Every worktree the block lands in (created, attached, reused or adopted) then gets the main
   checkout's gitignored local files from `cfg.worktree.localFilesScript`, when the project has
   one. Without them a worktree session re-prompts for allowed commands, never loads the personal
   instructions, and may be unable to log in or reach a database. The block runs the
   default-branch copy of the script, not the worktree's or the main checkout's: an attached or
   reused branch may predate the script, and the main checkout may have any branch checked out.
3. The block then creates the work folder and assigns the issue to me. Then set the board to in
   progress (the "Setting the board Status" block).

```bash
N=3511                                   # the issue number, without '#'
SLUG=""                                  # empty = derived from the title
q() { python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" "$@"; }
DEFAULT=$(q get repo.defaultBranch) || exit 1; WTDIR=$(q get worktree.dir) || exit 1; WORKDIR=$(q get task.workDir) || exit 1
SCRIPT=$(q get worktree.localFilesScript 2>/dev/null || true)
MAIN=$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)") || exit 1
TITLE=$(gh api "repos/{owner}/{repo}/issues/$N" --jq 'if has("pull_request") then error("#\(.number) is a pull request, not an issue") elif .state != "open" then error("#\(.number) is closed") else .title end') || exit 1
[ -n "$SLUG" ] || SLUG=$(printf '%s' "$TITLE" | sed -E 's/^\[[^]]*\] *//' | tr '[:upper:]' '[:lower:]' | sed -E 's/[^a-z0-9]+/-/g; s/^-+//; s/-+$//' | cut -d- -f1-6)
NEW="$N-$SLUG"; echo "Starting #$N $TITLE"
git fetch origin "$DEFAULT" --quiet || exit 1
# A branch belongs to #N when its last path segment starts with "N-".
mine(){ awk -v n="$N-" '{s=$1; sub(/^.*\//, "", s); if (index(s, n)==1) print}'; }
FOUND=$(git worktree list --porcelain | awk '/^worktree /{w=substr($0,10)} /^branch /{print substr($0,19) "\t" w}' | mine | head -n1)
EXIST=$(git for-each-ref --format='%(refname:short)' refs/heads | mine | head -n1)
REMOTE=""
if [ -z "$FOUND$EXIST" ]; then
  HEADS=$(git ls-remote --heads origin "$N-*" "*/$N-*") || { echo "Could not list origin's branches; not creating a second branch for #$N"; exit 1; }
  REMOTE=$(printf '%s\n' "$HEADS" | sed 's|.*refs/heads/||' | mine | head -n1)
fi
HERE=$(git rev-parse --show-toplevel); CUR=$(git branch --show-current)
if [ -n "$FOUND" ]; then
  BRANCH=$(printf '%s' "$FOUND" | cut -f1); WT=$(printf '%s' "$FOUND" | cut -f2); echo "Reusing worktree $WT"
elif [ -n "$EXIST" ]; then
  BRANCH=$EXIST; WT="$MAIN/$WTDIR/$(printf '%s' "$EXIST" | tr / -)"; git worktree add "$WT" "$EXIST" || exit 1
elif [ -n "$REMOTE" ]; then
  BRANCH=$REMOTE; WT="$MAIN/$WTDIR/$(printf '%s' "$REMOTE" | tr / -)"
  git fetch origin "${REMOTE}:refs/remotes/origin/${REMOTE}" --quiet && git worktree add --track -b "$REMOTE" "$WT" "origin/$REMOTE" || exit 1
elif case "$HERE" in "$MAIN/.claude/worktrees/"*) true ;; *) false ;; esac \
     && case "$CUR" in claude/*) true ;; *) false ;; esac \
     && [ -z "$(git status --porcelain)" ] && [ "$(git rev-list --count "origin/$DEFAULT..HEAD")" = 0 ]; then
  git branch -m "$NEW" || exit 1; git merge --ff-only --quiet "origin/$DEFAULT" || exit 1
  BRANCH=$NEW; WT=$HERE; echo "Adopted this session's worktree: $CUR -> $NEW"
else
  BRANCH=$NEW; WT="$MAIN/$WTDIR/$NEW"; git worktree add --no-track -b "$NEW" "$WT" "origin/$DEFAULT" || exit 1
fi
[ "$(git -C "$WT" branch --show-current 2>/dev/null)" = "$BRANCH" ] || { echo "Worktree check failed: $WT is not on $BRANCH"; exit 1; }
if [ "$WT" != "$MAIN" ] && [ -n "$SCRIPT" ]; then
  LOCAL_FILES=$(git show "origin/$DEFAULT:$SCRIPT") && bash -c "$LOCAL_FILES" worktree-local-files "$WT" \
    || echo "Local files NOT set up in $WT; run the git-worktree skill's Step 2 on it before working there"
fi
mkdir -p "$MAIN/$WORKDIR/$N" || exit 1
gh issue edit "$N" --add-assignee @me >/dev/null || exit 1
echo "Worktree: $WT   Branch: $BRANCH   Work folder: $MAIN/$WORKDIR/$N"
```

After it runs:

- If the worktree is not this session's own folder, every later command uses absolute paths under
  it (or `git -C`), or the user opens a new session there. Say which, and print the path.
- A new worktree has no installed dependencies. Run `cfg.worktree.installCommand` in it when the
  work needs them.
- Then run `task status` to read the issue.

## `task note "<text>"`

The progress note. Each issue has **one status comment**, found by the hidden marker
`<!-- task:status -->` and edited in place by whoever posts the next note, so reading an issue stays
cheap however long it runs. GitHub keeps the edit history. Because each note replaces the last one,
write it whole, not as a delta, and keep what another author's note still needs:

```
**Done:** ...
**Next:** ...
**Blockers:** none | ...
```

`task note --milestone "<text>"` appends a new comment instead (marker `<!-- task:milestone -->`), for
something worth keeping in the timeline: a PR merged, a release, a decision, an acceptance
criterion verified. A plain `note` afterwards refreshes the status comment as usual.

```bash
MILESTONE=0                              # 1 for --milestone
TEXT=$(cat <<'EOF'
**Done:** ...
**Next:** ...
**Blockers:** none
EOF
)
# ...the current-issue lines here...
STAMP=$(date '+%Y-%m-%d %H:%M %Z')
if [ "$MILESTONE" = 1 ]; then
  gh issue comment "$N" --body "$(printf '<!-- task:milestone -->\n**Milestone** (%s)\n\n%s\n' "$STAMP" "$TEXT")" || exit 1
else
  BODY=$(printf '<!-- task:status -->\n**Status** (updated %s)\n\n%s\n' "$STAMP" "$TEXT")
  CIDS=$(gh api "repos/$REPO/issues/$N/comments" --paginate --jq '.[] | select(.body|startswith("<!-- task:status -->")) | .id') || { echo "Comment lookup failed; nothing posted"; exit 1; }
  CID=$(printf '%s\n' "$CIDS" | sed '/^$/d' | head -n1)      # the oldest one is the issue's status comment
  if [ -n "$CID" ]; then gh api -X PATCH "repos/$REPO/issues/comments/$CID" -f body="$BODY" --jq .html_url || exit 1
  else gh issue comment "$N" --body "$BODY" || exit 1; fi
fi
```

## `task status`

The current issue's title, state, board Status, sub-issue progress, acceptance criteria and latest
progress: the status comment, plus the newest milestone comment when it is newer (for an issue with
neither, its last comment). The acceptance criteria are the `Acceptance Criteria` section of the
body (any heading level), or every checkbox line when the template has no such section.

A large-tier issue's body may hold no criteria: its requirement document is the specification.
When the project has a command that reports on it (`cfg.task.specStatusCommand`, with `<issue>`
standing for the number), the block runs it; otherwise find the document as `codex-review-code`
Step 2 does. Then read the document's acceptance criteria in full before working on it. A worktree
behind the default branch may not have the document yet: merge the default branch in, or run the
block from the main checkout.

```bash
# ...the current-issue lines here...
# ...the board lookup lines here (in a project without a board, set BOARD_TITLE="" and leave them out)...
gh issue view "$N" --json number,title,state,url,labels,projectItems,subIssuesSummary --jq "
  \"#\(.number) \(.title)\", .url,
  \"State: \(.state)   Board: \(([.projectItems[]? | select(.title==\"$BOARD_TITLE\") | .status.name][0]) // \"not on the board\")   Labels: \([.labels[].name] | join(\", \"))\",
  (if .subIssuesSummary.total > 0 then \"Sub-issues: \(.subIssuesSummary.completed)/\(.subIssuesSummary.total) done\" else empty end)" || exit 1
BODY=$(gh issue view "$N" --json body -q .body | tr -d '\r')
AC=$(printf '%s\n' "$BODY" | awk '/^#+[ \t]/{h=$0; sub(/[ \t].*/, "", h); l=length(h); if (f && l<=d) f=0; if (!f && $0 ~ /^#+[ \t]+Acceptance Criteria/) {f=1; d=l; next}} f')
[ -n "$(printf '%s' "$AC" | tr -d '[:space:]')" ] || AC=$(printf '%s\n' "$BODY" | awk '/^[ \t]*[-*] \[[ xX]\]/')
printf '\nAcceptance criteria:\n%s\n' "${AC:-  (none in the issue body)}"
SPEC_CMD=$(python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" get task.specStatusCommand 2>/dev/null || true)
if [ -n "$SPEC_CMD" ]; then
  printf '\nRequirement document:\n'
  ( cd "$(git rev-parse --show-toplevel)" && eval "$(printf '%s' "$SPEC_CMD" | sed "s/<issue>/$N/g")" ) || echo "  (not read: see the error above; the rest of the status still stands)"
fi
MARKED=$(gh api "repos/$REPO/issues/$N/comments" --paginate --jq '.[] | select(.body|startswith("<!-- task:")) | "\(.updated_at) \(.id) \(.body|split(" ")[1])"') || exit 1
MARKED=$(printf '%s\n' "$MARKED" | sed '/^$/d' | sort)
S=$(printf '%s\n' "$MARKED" | awk '/ task:status$/' | tail -n1); M=$(printf '%s\n' "$MARKED" | awk '/ task:milestone$/' | tail -n1)
show(){ gh api "repos/$REPO/issues/comments/$1" --jq '"\(.user.login), \(.updated_at)\n\(.body)"'; }
[ -n "$S" ] && { printf '\nStatus comment:\n'; show "$(echo "$S" | cut -d' ' -f2)"; }
[ -n "$M" ] && { [ -z "$S" ] || [[ "$M" > "$S" ]]; } && { printf '\nNewer milestone:\n'; show "$(echo "$M" | cut -d' ' -f2)"; }
[ -z "$MARKED" ] && { printf '\nLast comment (no task note yet):\n'; gh issue view "$N" --json comments --jq 'if (.comments|length) > 0 then .comments[-1] | "\(.author.login), \(.createdAt)\n\(.body)" else "(no comments)" end'; }
true
```

Summarise it for the user in a few lines: where the issue stands and the next step from the note.

## `task done`

Run it once the PR is open. It does not touch the board: the issue stays in progress until its PR
closes it. Whoever opened the PR still owns CI, the merge, and closing the issue. Stop at the first
step that fails.

1. Check that this branch has an open PR:

   ```bash
   PR=$(gh pr list --head "$(git branch --show-current)" --state open --json url --jq '.[0].url // empty') || exit 1
   [ -n "$PR" ] && echo "PR: $PR" || { echo "No open PR for this branch: open the PR first"; exit 1; }
   ```

2. List the work folder:

   ```bash
   MAIN=$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)") || exit 1
   WORKDIR=$(python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" get task.workDir) || exit 1
   # ...the current-issue lines here...
   if [ -d "$MAIN/$WORKDIR/$N" ]; then (cd "$MAIN/$WORKDIR/$N" && find . -type f ! -name .DS_Store | sed 's|^\./||' | sort); else echo "No work folder"; fi
   ```

   Ask the user which files hold something durable, and where each one goes (with
   `cfg.autonomy.commitWhenVerified` on and a `flow` run in progress, decide by `flow` step H):
   - a finding (how something works, an investigation's result, calibration data) →
     `cfg.docs.knowledgeDir`, in that directory's own format, plus its index row;
   - a trap the next implementer would hit → `cfg.docs.rulesDir` (short, path-scoped).

   Write the promoted text (rewritten, never a copy of raw data), commit it on this branch and push,
   so it lands in the same PR. Skip this when the folder is empty or nothing is picked.
3. Archive the folder:

   ```bash
   MAIN=$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)") || exit 1
   WORKDIR=$(python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" get task.workDir) || exit 1
   # ...the current-issue lines here...
   [ -d "$MAIN/$WORKDIR/$N" ] || { echo "No work folder to archive"; exit 0; }
   [ ! -e "$MAIN/$WORKDIR/_archive/$N" ] || { echo "$MAIN/$WORKDIR/_archive/$N already exists; ask the user"; exit 1; }
   mkdir -p "$MAIN/$WORKDIR/_archive" && mv "$MAIN/$WORKDIR/$N" "$MAIN/$WORKDIR/_archive/$N" && echo "Archived to $MAIN/$WORKDIR/_archive/$N"
   ```

4. Post a final `task note`: the PR link, what is left, and any acceptance criterion that waits
   for a release, with its due date.
