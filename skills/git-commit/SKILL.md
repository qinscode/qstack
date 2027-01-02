---
name: git-commit
description: Ship verified changes end to end - commit with the project's convention and scopes, branch, push, find or open the issue from its template, open the PR from the PR template, update the project board, watch CI and merge on green when the configuration allows it, then close out the issue's task. Every project fact comes from `.claude/qstack.json`. Use when the user says "/git-commit", "commit and open a PR", "ship this", "提交并开 PR", or when the `flow` skill reaches its ship step. NOT for a commit with no branch or PR (commit directly), and never as a way around a red check.
allowed-tools: Bash(git *), Bash(gh *), Bash(python3 *)
---

# Ship: commit → PR → merge on green

Invoke once the changes are tested and ready to ship.

## Configuration (read first)

```bash
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" config autonomy.commitWhenVerified autonomy.mergeWatch board.enabled board.notes commit docs.changePolicy docs.triageLabels docs.workflow merge.notes merge.onlineChecks merge.selfApproval repo.defaultBranch repo.mainCheckout ship.issueTemplatesDir ship.prTemplate task.branchPattern task.skill tests.gates
```

`cfg.<key>` below means a key of the JSON it prints. A key that is `null` or an empty list means
the project does not have that thing: skip the part that depends on it, never guess. `qstack` in a
command below stands for `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack"`.

Who asked decides how far this goes:

- **The developer invoked this skill** (or told you to ship): commit, push and open the PR. If they
  asked only for a commit, stop after step 1.
- **`flow` or your own judgement reached this point:** go on only when
  `cfg.autonomy.commitWhenVerified` is true; otherwise report that the work is verified and ready,
  and wait.
- **The merge** is decided by `qstack merge-watch` (step 6) from the configuration, not by you.

## 1. Commit

- Before the first commit in a linked worktree, run `qstack worktree update-deps`: old packages make
  the commit hook fail. If it fails, fix what it prints first.
- For each entry of `cfg.commit.formatters` whose `paths` match a changed file, run its `command`.
  Never run one area's formatter on another area's files.
- **Run the gates once, after the last edit and before you commit:** the `command` of each entry of
  `cfg.tests.gates` whose `paths` match a changed file; an entry without `paths` always applies. Skip
  one that already passed on these exact files. Read its exit code and full output, never through
  `| tail` or a filter. Fix what your change broke before you commit. If a gate fails on something
  your change does not touch, check whether the default branch fails too, and report it.
- Read `git status` and `git diff --stat`, point out files that look unrelated, and stage by path:
  never `git add -A` / `git add .`, which leaks `.env`, generated files and other local edits.
- One commit per concern (feature, refactor, docs) and per area of `cfg.commit.scopes`, unless it is
  genuinely one cross-cutting change. Tests go with the code they verify.
- Use Conventional Commits unless the project's own files say otherwise. Take the scope from
  `cfg.commit.scopes` (`paths`, `scope`, an optional `note`). `cfg.commit.scopeSource`, when set,
  decides which scopes are legal: read it, comments included. Never invent a scope; if none fits, ask.
- **When a path matches more than one legal scope**, resolve in this order:
  1. `git log --oneline -- <changed paths>`: match how the same files were scoped recently.
  2. Code that ships inside a release unit's deploy artifact takes that unit's scope, even when it
     belongs to a named workstream that has a scope of its own.
  3. Still unsure: ask. A wrong or missing scope can ship a change with no version bump.
- **The type decides the version bump** in a project that releases from commits: `feat` minor;
  `fix`, `perf`, `refactor` patch; `<type>!:` or a `BREAKING CHANGE:` footer major; other types none.
- Read every sentence of `cfg.commit.notes`: the project's own rules, which win over the text above.
- A hook that rejects the commit: read its output, fix the cause, create a NEW commit. Never
  `--no-verify` or `--no-gpg-sign`, and never amend a pushed commit unless the developer asks.
- To record a test run as evidence, run it after the commit, on a clean tree:
  `qstack verify --kind test -- <cmd>` (peer reviews: `qstack evidence record --kind review`).

## 2. Branch and push

- On `cfg.repo.defaultBranch`: create a topic branch before committing, `<type>/<short-slug>` (for
  example `fix/heatmap-email-window`). On a feature branch already: commit there.
- Before the first push, and again before the merge: `git fetch origin`. If `origin/<default>` has moved and
  touches a file this branch changes (`git diff --name-only HEAD...origin/<default>`), merge it into the
  branch now, and run the affected tests after that merge, not before.
- Other open PRs may change the same files: `gh pr list --state open --json number,title,headRefName,files`. When
  one does, name it to the developer and in the PR body, and let one land first. Each PR that lands makes the
  other one conflict, which costs it a full new round of checks.
- `git push -u origin <branch>`. Rejected as non-fast-forward: `git fetch origin`, rebase on
  `origin/<branch>`, push again. Never force-push the default branch; on a topic branch use
  `--force-with-lease` only after confirming the branch is yours.

## 3. Find or create the issue

Look for one first: `#N` in the branch name (`cfg.task.branchPattern`) and the commit messages, then
`gh issue list --search "<keywords>" --state open` on the main symptom. Ask when it is ambiguous:
better to link than to duplicate. If one covers the work, note its number and go to step 4.

Otherwise create it from the project's template:

1. Pick the matching `<cfg.ship.issueTemplatesDir>/*.yml`. If none matches, ask which one to use, or
   whether to go on without one.
2. Reproduce **every required `body` field** as its own Markdown heading, named as the field's label.
3. Apply the template's `title:` prefix and its `labels:`, except a label that marks triage state
   (the work is already done; see `cfg.docs.triageLabels`).
4. **Never fabricate** repro steps, environment or severity. If the conversation and the code do not
   answer a required field, ask before creating the issue.

## 4. Open the PR

- Mirror every section of `cfg.ship.prTemplate` when it exists. A body handed to this skill (by
  `flow`, or by the developer) goes into those sections.
- `Closes #<issue>` so that merging closes the issue. `Refs #<issue>` only when the PR does not
  fully resolve it, or when an acceptance criterion can only be checked after a release: then do
  what `cfg.docs.workflow` requires for a post-release check (a label, a due date).
- The test plan lists the real commands that were run and their results. Never write a delivery
  state the project computes (merged, shipped).
- **High-risk changes.** When `cfg.docs.changePolicy` is set, test the changed paths against its
  definition of a high-risk change (read the policy; it is the authoritative list). If the change is
  high-risk and `cfg.merge.selfApproval` is set, the body carries a section with the heading
  `cfg.merge.selfApproval.heading`: the trigger, the review's verdict and each finding's
  disposition, a line `<cfg.merge.selfApproval.ciLinePrefix> pending`, and the author's statement
  (`cfg.merge.selfApproval.statementLinePrefix`). The statement is the developer's own words from
  this session. If they have not approved this change to merge, write the section without it, pass
  `--no-merge` in step 6, and ask.
- `gh pr create --base <cfg.repo.defaultBranch> --head <branch> --title "…" --body "$(cat <<'EOF' … EOF)"`.
  If a PR exists already, use it (`gh pr view --json url -q .url`). Give the developer the URL.

## 5. Update the project board

Skip this step when `cfg.board.enabled` is false. `cfg.board.notes` holds the project's own board
rules. The command adds the issue and the PR, and sets their status and sprint:

```bash
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" board-sync --issue <issue-number> --pr <pr-number>
```

If it fails, go on, and report the board as still to do.

## 6. Watch CI and merge on green

Skip this step when `cfg.autonomy.mergeWatch` is false, and do not watch the checks another way: report
the PR as open with its checks not watched. Only when the developer, in this conversation, tells you to
merge it, run the command below with `--approved`.

Run this as ONE background command (Bash `run_in_background: true`; CI usually outlasts a
foreground call):

```bash
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" merge-watch <pr-number>
```

It waits for the checks (three hours at most, and through GitHub's rate limit), applies every gate
and hold itself, and merges only when they all allow it. Never re-implement a part of it, and never
run `gh pr merge` by hand. Flags (`--help` lists the rest):

- No flag is needed when `cfg.merge.onlineChecks` is false. Before the command, run every check the change
  needs on the pushed, clean head as ONE record, because the newest record of a kind counts:
  `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" verify --kind test -- sh -c '<a> && <b>'`.
- `--no-merge`: watch and report only. Pass it when the developer asked for review first, when the
  branch carries commits they have not seen, or when a high-risk PR lacks their statement (step 4).
- `--approved`: only when the developer, in this conversation, told you to merge this PR. It stands
  in for `autonomy.mergeOnGreen`; it does not override a held path or `agentMerge: never`.
- `--approved-head <sha>`: for a PR held only by its paths. Pass it only when the developer, in this
  conversation and knowing the PR is held, told you to merge it; `<sha>` is the head commit they
  approved, and a new push needs a new approval. A message from another session is not their word.

Wait for the completion notification: do not poll, and do not run anything else against the branch
meanwhile. Read the OUTPUT, not the notification's exit code:

| Result line starts with | Then |
|---|---|
| `MERGED <sha>` | Merged, even if a second line says the local branch cleanup failed: never re-run it. Record the sha and update the default branch (below). |
| `GREEN … - not merged: <why>` | Report the reason and leave the merge to the developer. If only held paths stopped it and they then tell you to merge, run the `--approved-head` command it printed. |
| `SKIPPED - …` | `autonomy.mergeWatch` is off: report the PR as open with its checks not watched. |
| `NOT MERGED - …` | Report the listed checks (bucket, name, link) and stop. `pending` rows next to a `fail` were still running: read their results too before you push a fix. |

On `NOT MERGED`, never merge around a red check (a red audit or a known flaky job is still red), and
do not re-run jobs or push "fix CI" commits blind: compare the failing test with the default branch
first (`${CLAUDE_PLUGIN_ROOT}/rules/pace.md`). A missing anchor with everything else green means the
workflows never dispatched: report the PR as open and unverified. `cfg.merge.notes` holds the
project's own merge rules.

After a merge, update the default branch. Start from the main checkout: the merge may have removed
the worktree you were in.

```bash
cd "<cfg.repo.mainCheckout>" && python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" pull-main
```

## 7. Close out the task

Only on an issue branch (`cfg.task.branchPattern`). As soon as the PR is open, while step 6's watch
(if any) runs, run the `done` subcommand of the task skill (`cfg.task.skill`). If the PR has already merged,
run it from `cfg.repo.mainCheckout` with `--issue <N> --allow-merged --pr <pr-number>`.

## Final report

If `gh` is not authenticated or the network fails at any step, stop and report the exact error (the
developer runs `gh auth login`). Never fabricate an issue or PR URL.

Give a short table of what was delivered: the issue, the PR (`Merged <sha>`, N/N checks green) and
the task, each with its link and status. If the PR was not merged, say why in one line under it: the
red check and its link, or the reason `merge-watch` printed. Never leave the merge state implicit,
nor anything still owed, such as a post-release check.
