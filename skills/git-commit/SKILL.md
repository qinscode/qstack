---
name: git-commit
description: Ship verified changes end to end - commit with the project's convention and scopes, branch, push, find or open the issue from its template, open the PR from the PR template, update the project board, watch CI and merge on green when the configuration allows it, then close out the issue's task. Every project fact comes from `.claude/qstack.json`. Use when the user says "/git-commit", "commit and open a PR", "ship this", "提交并开 PR", or when the `flow` skill reaches its ship step. NOT for a commit with no branch or PR (commit directly), and never as a way around a red check.
allowed-tools: Bash(git *), Bash(gh *), Bash(python3 *)
---

# Ship: commit → PR → merge on green

Runs the post-fix flow: commit → branch → issue (if missing) → PR → project board → watch CI →
merge on green → close out the task. Invoke once the changes are tested and ready to ship.

## Configuration (read first)

```bash
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" config
```

`cfg.<key>` below means a key of the JSON it prints. A key that is `null` or an empty list means
the project does not have that thing: skip the part that depends on it, never guess. `qstack` in a
command below stands for `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack"`.

Who asked decides how far this goes:

- **The developer invoked this skill** (or told you to ship): commit, push and open the PR.
- **`flow` or your own judgement reached this point:** go on only when
  `cfg.autonomy.commitWhenVerified` is true; otherwise report that the work is verified and ready,
  and wait.
- **The merge** is decided by `qstack merge-watch` (step 6), which reads `cfg.autonomy.mergeOnGreen`,
  `cfg.merge.agentMerge` and the hold paths itself. You do not decide it.

## 1. Commit

- Format the modified files with the project's formatter: for each entry of `cfg.commit.formatters`
  whose `paths` match a changed file, run its `command`. Never run one area's formatter on another
  area's files.
- Inspect `git status` and stage files by path: never `git add -A` / `git add .`.
- Split into logical commits when the diff spans unrelated concerns (feature vs refactor vs test vs
  docs) **or unrelated areas** of `cfg.commit.scopes`: one commit does not touch two of them unless it
  is genuinely one cross-cutting change (a shared contract, a shared package).
- Use Conventional Commits unless the project's own files say otherwise. Pick the scope from the
  changed files with `cfg.commit.scopes` (each entry: `paths`, `scope`, an optional `note`).
- **`cfg.commit.scopeSource`** (for example a commitlint configuration with a `scope-enum` rule),
  when set, is the source of truth for which scopes are legal. Read it, comments included: they
  often map each scope to a release unit. Do not invent a scope; if the change fits none, ask the
  developer before adding one.
- **When a path matches more than one valid scope**, resolve in this order, never by the name alone:
  1. Only scopes the scope source allows.
  2. `git log --oneline -- <changed paths>`: how the same files were scoped recently; match that.
  3. Code that ships inside a release unit's deploy artifact takes that unit's scope, even when it
     belongs to a named workstream that has a scope of its own.
  4. When genuinely unsure, ask. A wrong scope can ship a change with no version bump.
- **Type decides the version bump** in a project that releases from commits:

  | Commit prefix | Bump |
  |---|---|
  | `feat(<scope>):` | minor |
  | `fix(<scope>):` / `perf(<scope>):` / `refactor(<scope>):` | patch |
  | `<type>!:` or a `BREAKING CHANGE:` footer | major |
  | `chore` / `docs` / `test` / `ci` / `build` / `style` / `revert` | none |

  A scope-less `feat:` or `fix:` usually passes the commit hook and is then ignored by release
  tooling that routes by scope. Always give a known scope when the change should drive a release.
- Read every sentence of `cfg.commit.notes`: the project's own rules about scopes, release units
  and the pipeline. They win over the generic text above.
- If a commit-msg hook rejects the message, fix it and create a NEW commit. Never `--amend` a
  pushed commit.

## 2. Branch and push

- On the default branch (`cfg.repo.defaultBranch`): create a topic branch first, `<type>/<short-slug>`
  (for example `fix/heatmap-email-window`). On a feature branch already: commit there.
- `git push -u origin <branch>`.

## 3. Find or create the issue

Search before creating:

- the branch name (`cfg.task.branchPattern`) and the commit messages for `#N`;
- `gh issue list --search "<keywords>" --state open` on the main symptom;
- ask the developer when it is ambiguous: better to link than to duplicate.

**An issue exists** → record its number and go to step 4.

**None exists** → create one from the project's issue template. Do not free-form the body.

1. `ls <cfg.ship.issueTemplatesDir>/*.yml`, and pick the one that matches the change (a bug, a
   feature, tech debt, a spike).
2. Read the template and reproduce **every required `body` field** as its own Markdown heading, named
   as the field's label. A missing required field leaves the issue half-formed.
3. Apply the template's `title:` prefix and its `labels:`, except a label that marks triage state
   (the work is already done; see `cfg.docs.triageLabels`).
4. `gh issue create --title "…" --label "…" --body "$(cat <<'EOF' … EOF)"`.
5. **Never fabricate** repro steps, environment or severity. If a required field is not clear from
   the conversation or the code, ask the developer before creating the issue.

## 4. Open the PR

- Use `cfg.ship.prTemplate` when it exists: mirror every section it defines. A body handed to this
  skill (by `flow`, or by the developer) goes into those sections.
- `Closes #<issue>` so that merging closes the issue. `Refs #<issue>` only when the PR does not
  fully resolve it, or when an acceptance criterion can only be checked after a release: then do
  what `cfg.docs.workflow` requires for a post-release check (a label, a due date).
- The test plan lists the real commands that were run and their results. Never write a delivery
  state the project computes (merged, shipped).
- **High-risk changes.** When `cfg.docs.changePolicy` is set, test the changed paths against its
  definition of a high-risk change (read the policy; it is the authoritative list). If the change is
  high-risk and `cfg.merge.selfApproval` is set, the body carries a section with the heading
  `cfg.merge.selfApproval.heading`: the trigger, the review's verdict and each finding's
  disposition, a line `<cfg.merge.selfApproval.ciLinePrefix> pending`, and the author's statement.
  The statement is the developer's own words from this session. If they have not approved this
  change to merge, write the section without it, pass `--no-merge` in step 6, and ask.
- `gh pr create --base <cfg.repo.defaultBranch> --head <branch> --title "…" --body "$(cat <<'EOF' … EOF)"`
- Return the PR URL.

## 5. Update the project board

Skip this step when `cfg.board.enabled` is false.

1. The project: `cfg.board.number`, or with that `null`, the owner's only open project from
   `gh project list --owner <owner> --format json` (more than one: ask which). Keep its number and id.
2. Add both items and **capture the returned item id directly**. `item-add` is idempotent, and a
   later `item-list` paginates and can miss a freshly added item:

   ```bash
   ISSUE_ITEM=$(gh project item-add <num> --owner <owner> --url <issue-url> --format json --jq .id)
   PR_ITEM=$(gh project item-add <num> --owner <owner> --url <pr-url> --format json --jq .id)
   ```
3. Field and option ids in ONE call: `gh project field-list <num> --owner <owner> --format json`
   returns every field with its single-select options. Take the id of the field named
   `cfg.board.statusField` and of its option named `cfg.board.inProgress` (and, for step 5, the
   sprint field and its options).
4. Set both items to that status (the item stays there while the PR is open):

   ```bash
   gh project item-edit --id <item-id> --project-id <proj-id> --field-id <status-field-id> --single-select-option-id <option-id>
   ```
5. **Sprint**, only when `cfg.board.sprint` is set (a single-select field named
   `cfg.board.sprint.field`):
   1. Today's sprint name: `qstack sprint-name`.
   2. If the field has an option with that name, use its id.
   3. If it has none, create it yourself; never skip the sprint because the option is missing.
      GitHub has no "add one option" mutation: `updateProjectV2Field` with `singleSelectOptions`
      **replaces the whole option list**. Resubmit every existing option WITH its `id`, name, colour
      and description (the `id` keeps the option and the items assigned to it) and append the new
      one without an `id`. Omitting an existing option, or its `id`, deletes it and unassigns live items.

      ```bash
      OPTS=$(mktemp) && gh api graphql -f query='{ node(id: "<sprint-field-id>") { ... on ProjectV2SingleSelectField { options { id name color description } } } }' > "$OPTS" \
        && python3 - "<sprint-field-id>" "<sprint-name>" "$OPTS" <<'PY'
      import json, subprocess, sys
      field_id, new_name, path = sys.argv[1:4]
      opts = json.load(open(path))['data']['node']['options']
      parts = ['{id: %s, name: %s, color: %s, description: %s}' % (
          json.dumps(o['id']), json.dumps(o['name']), o['color'], json.dumps(o['description'] or '')) for o in opts]
      parts.append('{name: %s, color: GRAY, description: %s}' % (json.dumps(new_name), json.dumps('Current sprint')))
      mutation = ('mutation { updateProjectV2Field(input: { fieldId: %s singleSelectOptions: [%s] }) '
                  '{ projectV2Field { ... on ProjectV2SingleSelectField { options { id name } } } } }'
                  ) % (json.dumps(field_id), ', '.join(parts))
      res = json.loads(subprocess.run(['gh', 'api', 'graphql', '-f', 'query=' + mutation], capture_output=True, text=True).stdout)
      if 'errors' in res:
          print('ERROR:', res['errors']); sys.exit(1)
      new = next(o for o in res['data']['updateProjectV2Field']['projectV2Field']['options'] if o['name'] == new_name)
      print('CREATED', new['id'], new['name'])
      PY
      ```
   4. Assign both items to the sprint option with `gh project item-edit`, as in 4.
6. Read `cfg.board.notes` for the project's own board rules. On merge, `Closes #N` moves the item on.

## 6. Watch CI and merge on green

Run this as ONE background command (Bash `run_in_background: true`; a foreground call is capped
and CI usually outlasts it):

```bash
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" merge-watch <pr-number>
```

What it does, so that you do not re-implement any of it by hand:

1. Refuses a `CONFLICTING` PR before watching (GitHub dispatches no workflow for one, so only
   webhook checks would show and it would look green).
2. Waits up to 5 minutes for `cfg.merge.anchorCheck` to register (a check that runs on every PR;
   webhook checks register first and pass on their own).
3. Blocks until the checks settle. The exit code of `gh pr checks --watch` is not a gate: it is 0
   with a cancelled check.
4. The gate: the anchor is present and every check is `pass` or `skipping`.
5. When green, it merges only if nothing holds the PR: `cfg.autonomy.mergeOnGreen` is on,
   `cfg.merge.agentMerge` is not `never`, and no changed path (rename sources included) matches
   `cfg.merge.holdPaths`.
6. Fills the CI line of a self-approval record (`cfg.merge.selfApproval`) before the merge, and
   refuses when the record has no such line.
7. Merges with `gh pr merge --<cfg.merge.method> --delete-branch`. Never `--auto`.

Flags:

- `--no-merge`: watch and report only. Pass it when the developer asked for review first, when the
  branch carries commits they have not seen, or when a high-risk PR lacks their statement (step 4).
- `--approved`: stands for the developer's own word when `cfg.autonomy.mergeOnGreen` is off. Pass
  it only when the developer, in this conversation, told you to merge this PR. It does not override
  a held path or `agentMerge: never`.

Wait for the background completion notification: do not poll, and do not run anything else against
the branch meanwhile. Read the OUTPUT, not the notification's exit code:

| Output starts with | Meaning | Then |
|---|---|---|
| `MERGED <sha>` | Merged. A second line may say only the local branch cleanup failed (a worktree still holds the branch): the merge has landed, never re-run it. | Record the sha for the final report; update the default branch (below). |
| `GREEN … - not merged: <why>` | Every check passed, and the configuration or a hold kept the agent from merging. | Report the reason and leave the merge to the developer. |
| `NOT MERGED - …` | A check failed, was cancelled, is still pending, never registered, or the PR conflicts. | Report the listed checks (bucket, name, link) and stop. |

On `NOT MERGED`, do not merge, do not re-run failed jobs blind, do not push "fix CI" commits blind,
and never merge around a red check: a red audit or a known flaky job is still red. Compare the
failing test with the default branch first (`${CLAUDE_PLUGIN_ROOT}/rules/pace.md`). A missing anchor
with everything else green means the workflows never dispatched (an outage, billing, a conflict):
report the PR as open and unverified. Read `cfg.merge.notes` for the project's own merge rules.

After a merge, update the default branch in the main checkout (`cfg.repo.mainCheckout`), not in the
task worktree (`--delete-branch` may already have removed it). On the default branch with a clean
tree: `git fetch origin && git merge --ff-only origin/<default>` (not `git pull`: worktrees share
one `FETCH_HEAD`). On any other branch: `git fetch origin <default>:<default>`. Always
`--ff-only`. If the local branch is ahead of or has diverged from origin, leave it and report it:
never reset, rebase or force it.

## 7. Close out the task

Only on an issue branch (`cfg.task.branchPattern`). As soon as the PR is open, while step 6's watch
runs, run the `done` subcommand of the task skill (`cfg.task.skill`). If the PR has already merged,
run only its archive and final-note steps.

## Failure handling

Outward or irreversible steps degrade gracefully, and never fail silently:

| Failure | Recover |
|---|---|
| `git push` rejected (non-fast-forward) | `git fetch origin` → `git rebase origin/<branch>` (resolve) → push again. Never `--force` onto the default branch; on your own topic branch `--force-with-lease` only after confirming the branch is yours. |
| A commit-msg or pre-commit hook rejects | Read its output, fix the message or the code, create a NEW commit. Never `--no-verify`. |
| `gh` not authenticated, or a network error | STOP, report the exact error, ask the developer to run `gh auth login`. Never fabricate an issue or PR URL. |
| No matching issue template | Ask which template fits, or whether to proceed without one. Never invent required fields. |
| `gh pr create` fails because a PR exists | Return the existing PR (`gh pr view --json url -q .url`). |
| A board call fails | The commit and the PR are shipped and the board is not blocking: finish the report and flag the board step as still to do. |
| `merge-watch` printed `NOT MERGED` | Report it as step 6 says. Never bypass it. |

## Safety

- Never `git add -A` / `git add .`: stage explicit paths so that `.env`, generated files and
  unrelated local edits never leak. Inspect `git status` and `git diff --stat` first and call out
  files that look unrelated.
- Never `--no-verify`, `--no-gpg-sign`, or a force-push to the default branch.
- Never amend a pushed commit unless the developer explicitly asks.
- If a hook fails, find the cause. Do not bypass it.
- Never `gh pr merge` by hand around `merge-watch`, and never `gh pr merge --auto`.

## Commit splitting rules

- Split by feature, component or concern; keep related file changes together.
- Separate refactoring from behaviour changes.
- Each commit is understandable on its own.
- Tests belong with the code they verify, not in a trailing "add tests" commit.

## Skip conditions

- **Issue creation:** an existing issue covers the work (link it).
- **Board:** `cfg.board.enabled` is false.
- **PR:** the developer asked only to commit.
- **Task close-out:** the branch is not an issue branch.

## Final report

A short table of what was delivered:

| # | Type | Link | Status |
|---|---|---|---|
| 272 | Issue | … | Closed by the PR |
| 273 | PR | … | Merged `<sha>` (N/N checks green) |
| — | Task | work folder archived | final note posted |

If the PR was not merged, say why in one line under the table (the red check and its link, or the
reason `merge-watch` printed). Never leave the merge state implicit. The same for anything still
owed, such as a post-release check.
