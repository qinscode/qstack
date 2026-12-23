---
name: swarm
description: Fan out parallel workers over INDEPENDENT slices (one worker per package, page, module or file group), or race a few workers on one identical brief, then return ONE consolidated report. Start ONLY when the developer explicitly asks for it in this conversation - "/swarm", "swarm this", "one worker per X", "并行检查每个 X", "分片并行跑一下". Do NOT start it on your own initiative, as a step of the `flow` skill, as an extra review of a PR, or for the phases of one change. For a bounded search or one independent piece, a single subagent is enough and needs no swarm.
---

# swarm

Parallel coverage with one answer at the end: every slice checked (or every race arm run), results
aggregated, no raw worker dumps handed back.

Adapted from `pstack/skills/swarm` (cursor/plugins, MIT), with caps from `cfg.pace.swarm`
(`python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" config pace.swarm pace.trialLog`; `cfg.<key>` means a key of its output). For several candidates at one design, use `arena` instead.

## Caps

| Limit | Value | To exceed it |
|---|---|---|
| Workers | `cfg.pace.swarm.workers` (default 6) | The developer names a number, at most `cfg.pace.swarm.maxWorkers` (default 10) |
| Budget | `cfg.pace.swarm.budgetMinutes` (default 20) minutes from spawn to "all workers back" | The developer names another budget |
| Respawns | 1 per worker | Never more: a second miss is a gap |
| Test runs | Only the check each brief names; never a solution-wide or app-wide suite | — |

Say when the swarm should finish when you launch it, and arm the wake-up `rules/pace.md`
requires in the same message as the spawn. At the budget, aggregate what has come back and record
the rest as gaps.

Open a task list with one entry per phase first: Frame, Fan out, Aggregate, Report.

## A. Frame

1. **State the done predicate** and what the swarm returns ("every package under `packages/` has
   a PASS or a list of issues").
2. **Choose the shape.**
   - *Partition*: split the work into slices that share no writable file. List every slice; the
     list is what "coverage" is measured against.
   - *Race*: N workers on one identical brief. Declare the selection rule before spawning:
     `first pass`, `rank all` or `best-of`.
3. **Pick the worker.** A slice that only reads: `subagent_type: "Explore"`, and the brief says "do
   not edit files". A slice that writes: `subagent_type: "general-purpose"` with
   `isolation: "worktree"`. Model: `sonnet` for mechanical checks; omit `model` (the session's) for
   a slice that needs judgement. In a model race, name each arm's model up front.
4. **Pin what is measured.** When workers verify or measure commits, each brief names the exact
   SHA, and a measurement brief names the method (sample count, what one sample is, the order).

More slices than the worker cap: group slices per worker, or ask the developer for a higher cap.
Do not run a second wave on your own.

## B. Fan out

Render the worker rules first: `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" worker-rules` prints the
file's absolute path, which is `<WORKER_RULES>` in the brief below.

Spawn all workers in ONE message. Every brief stands alone:

```text
Read <WORKER_RULES> before anything else.

Goal: <one sentence>.
Your slice: <exact paths or the race arm>. Other workers cover the rest: stay inside yours.
Checkout: <absolute path>, at <SHA>.
How to check: <the exact command>.
Report: the first line is PASS, ISSUES or BLOCKED. Then the command you ran and its output. For
ISSUES, every issue you can prove (file:line, the command that shows it), not only the first. For
BLOCKED, what stopped you. Record the SHA and the method you used.

Bar: your slice is fully covered and every claim has the command that proves it.
```

## C. Aggregate

- Read every result. A result that does not record the SHA and method its brief named is dropped,
  and that worker is respawned once. After a second miss, record a gap.
- **A gap is not a pass.** For a partition, every slice needs a result; list the slices with none.
- For a race, apply the rule declared in Frame.
- Before repeating an issue to the developer, run its command yourself when it takes under a
  minute. A worker's report is a claim until then; say which issues you ran and which you did not.

## D. Log and report

1. Append one line to `cfg.pace.trialLog` (tab-separated; when the file does not exist, create it
   with this header as its first line):
   `date  skill  task  agents  minutes  found_beyond_single_path`, with `skill` = `swarm`. In the
   last column, say what the parallel run bought compared with doing the slices one after another
   in this session (the minutes saved, or an issue only a fresh worker noticed), or `nothing`.
2. Remove workers' worktrees that are no longer needed with `git worktree remove <path>` (never
   `--force`).
3. Report in chat, once: a table (slice or arm, worker model, PASS / ISSUES / BLOCKED / gap), one
   line per issue with its command, the gaps and dropouts, the race rule when used, and the cost
   (agents, minutes).
