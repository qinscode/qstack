---
name: arena
description: Run up to three parallel candidates at the SAME task, have a judge from another vendor (codex) score them, pick a base, graft the best parts of the others into it, and verify the result. Start ONLY when the developer explicitly asks for it in this conversation - "/arena", "arena this", "throw it in the arena", "compare several proposals", "多方案对比", "出几个方案比一下". Do NOT start it on your own initiative, as a step of the `flow` skill, as a second review of a PR, or for the phases of one change (draft, review, fix, verify). When you only think an arena would help, say so in one line and carry on with the single path.
---

# arena

Several candidates attempt one task independently; you keep the best base and the best ideas of
the rest. It exists for the case where a single attempt would lock in the wrong shape: a design
with more than one valid structure, an algorithm with competing approaches, a layout.

Adapted from `pstack/skills/arena` (cursor/plugins, MIT). The caps below are `cfg.pace.arena`
(`python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" config pace.arena pace.trialLog reviewers.default reviewers.enabled tests.targeted worktree.installCommand worktree.localFilesScript`; `cfg.<key>` means a key of its output). They exist
because of an uncapped fan-out (42 agents, 8 hours: `${CLAUDE_PLUGIN_ROOT}/rules/pace.md`). The default
everywhere else stays one path and one review per PR.

## Caps (these override anything the task seems to call for)

| Limit | Value | To exceed it |
|---|---|---|
| Candidates | `cfg.pace.arena.candidates` (default 3, minimum 2) | The developer names a number, at most `cfg.pace.arena.maxCandidates` (default 5) |
| Judges | 1, cross-vendor via `qstack reviewers`, read-only | Never more |
| Fan-out budget | `cfg.pace.arena.budgetMinutes` (default 30) minutes from spawn to "all candidates back" | The developer names another budget |
| Rounds | 1. No re-run of the whole arena | A re-run needs the developer's word |
| Test runs | Candidates run only the check their brief names; the change's own test run happens once, in Verify | — |

At the budget, stop waiting: go on with the candidates that have reported, and count the rest as
dropouts. Say when the fan-out should finish when you launch it, and arm the wake-up
`rules/pace.md` requires ("Never go idle on a background run without a wake-up") in the
same message as the spawn.

Open a task list with one entry per phase before launching anything: Frame, Fan out, Cross-judge,
Pick, Graft, Verify, Log.

## A. Frame

Every candidate gets the same task text, so that text is the contract.

1. **State the artifact** each candidate produces (a diff on a branch, a design note, a script, a
   page) and where: code goes in the candidate's own git worktree; anything else in
   `<scratchpad>/arena-<slug>/candidate-<n>/`. Candidates never share a writable path.
2. **Write the rubric**: three to six criteria you can grade from the artifact, specific to this
   task ("handles a site with no data", "adds no new dependency", "the caller needs one call").
   The rubric is for the judge and for you. Candidates see only the task.
3. **Pick the runners.** Three candidates on distinct models so they do not share one blind
   spot (for example in Claude Code: `model: "opus"`, `model: "sonnet"`, and default omitted;
   in Codex or Antigravity, use the models supported by that host). With two candidates, keep two
   distinct seats. Repeat a model only when the developer asks.
4. **Commit or stash nothing for them.** A candidate worktree starts from a commit. If the task
   builds on uncommitted work, commit it on the task branch first and name that commit in the brief.

## B. Fan out

Render the worker rules first: `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" worker-rules` prints the
file's absolute path, which is `<WORKER_RULES>` in the brief below.

Spawn every candidate in ONE message (the Agent tool, `subagent_type: "general-purpose"`, and
`isolation: "worktree"` for code). Each brief is the same except for the candidate number, and
reads:

```text
Read <WORKER_RULES> before anything else.

Goal: <one sentence: what the developer wants and why>.
You are candidate <n> of <N> working on the same task independently. Do not look for the others.

Task: <the task text, identical for every candidate>
Start from: <branch or commit>. Work only in your own worktree: <how to find it, or the scratch path>.
Files you may touch: <paths>.
Check to run before you report: <one named command, or "none">.
Commit your work as one commit on your worktree's branch. Do not push.

Bar: the artifact exists, the named check passes, and your report ends with a rationale of at most
15 lines: the alternatives you considered, the one you chose, and why you rejected the others.
```

A candidate that needs dependencies or the gitignored local files runs `cfg.worktree.localFilesScript`
on its worktree (`<script> "$(git rev-parse --show-toplevel)"`) and `cfg.worktree.installCommand` in it
first; put the two commands in the brief when its check needs them.

If a candidate returns nothing usable, go on with the rest and note the dropout. With fewer than
two usable candidates there is no arena: finish the task on the single path and say so.

## C. Cross-judge

**Check `cfg.reviewers.enabled` and `cfg.reviewers.default` first:** if `cfg.reviewers.enabled` is `false` or if `cfg.reviewers.default` is empty (`[]`), skip the
cross-judge completely — do **NOT** fall back to `--select codex` or any other backend — and
record in the report that cross-judge was skipped because peer review is disabled.

Only when `cfg.reviewers.enabled` is not `false` and `cfg.reviewers.default` is non-empty, have one read-only cross-vendor judge score the
candidates while you read them yourself (phase D). Resolve the single judge via `qstack reviewers`:
use `cfg.reviewers.default[0]` when it is cross-vendor for the host runtime; only if
`cfg.reviewers.default` is non-empty and matches the host runtime, resolve a cross-vendor fallback
(`--select claude` or `--select antigravity` when running inside Codex, or `--select codex`
otherwise):

```bash
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" reviewers [--select <backend>] --json
```

Invoke the resolved single backend in read-only mode using the exact command and waiting/triage
rules in [../peer-review-code/backends.md](../peer-review-code/backends.md) (`qstack tree-snapshot`
before/after whenever `readOnlySandbox` is false, `< /dev/null`, timeout cap, and empty `$OUT` is
never a verdict). Give it the task text, the rubric, and each candidate by a neutral label
(`candidate-1`, never the model name) with the path or `git diff <base>..<branch>` to read. Ask
for a score per criterion per candidate, one line of reason each, and a recommended base.

If `qstack reviewers` returns an empty list (`reviewers.default: []`) or errors (missing/disabled
CLI), or if the single retry fails/hangs, skip the judge and say in the report that the pick had no
cross-judge.

The judge selects among candidates. It is not a review of the final change: a medium or large
tier implementation still gets its one `peer-review-code` afterwards.

## D. Pick a base

Read every candidate end to end before choosing: the diff against the base commit, or the whole
artifact. Score each against the rubric, criterion by criterion, in a table. Then compare with the
judge:

- You and the judge agree: take that base.
- You disagree: read both rationales again. One of you is biased or the rubric was ambiguous; say
  which, and decide.

Between two close candidates, take the one a later change can extend without breaking an
invariant: the smaller interface, the cleaner boundary.

## E. Graft

Walk each losing candidate once for what is worth carrying over: usually one or two things each
(an edge case it handled, a test, a simpler name), not most of it. Write each graft into the base
by hand so the result still reads as one design. Do not paste a block in.

- The candidates converged on one shape: that is agreement. Ship it and say so; nothing to graft.
- They diverged wildly: the task text was under-specified. Do not average them. Tell the developer
  what was ambiguous and ask whether to re-frame; a second round needs their word (Caps).

## F. Verify

Verify the synthesized artifact like any other change, once, after the last graft: the touched
tests (`cfg.tests.targeted`), and for anything a user sees, a look at it running. This is the change's one test
run. If it fails on something a candidate had handled, you missed a graft: go back to E.

## G. Log, clean up, report

1. Append one line to `cfg.pace.trialLog` (tab-separated; when the file does not exist, create it
   with this header as its first line):
   `date  skill  task  agents  minutes  found_beyond_single_path`.
   `agents` counts candidates plus the judge. `minutes` is wall-clock from spawn to the end of
   Verify. In the last column write, in plain words, what the arena produced that the base
   candidate alone did not have (the grafts, a rejected shape that would have been the default),
   or `nothing: candidates converged`. Do not flatter the result: this file is how the developer
   decides whether to keep the trial.
2. Remove the losing candidates' worktrees with `git worktree remove <path>` (never `--force`) and
   list any that would not go.
3. Report:
   - the rubric and the score table (candidates by label, with the model beside each);
   - the base and why; the judge's verdict, or that there was none;
   - each graft and the candidate it came from; what was rejected and why;
   - dropouts; the verification command and its result;
   - the cost: agents, minutes, and the trial-log line.
