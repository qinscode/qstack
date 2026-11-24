---
name: implement-spec
description: Implement the result of `qstack:to-spec` and `qstack:to-tickets` across a dependency graph of tickets onto one integration branch using parallel worktree subagents. Start ONLY when the developer explicitly invokes `/qstack:implement-spec` to build a whole multi-ticket spec in one run; never invoke on your own initiative.
disable-model-invocation: true
---

# Implement Spec

You have been provided a spec and its associated tickets describing a **task graph** with blocking relationships, so there is always a **frontier** of unblocked tickets ready to pick up.

The goal is the entire spec implemented on a single **integration branch**, with every ticket resolved the way the project's issue tracker closes work.

## Configuration (read first)

Run `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" config` and `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" worker-rules`:

- Read `cfg.docs.issueTracker` for how tickets and PRs close work.
- Confirm with the developer that one integration PR may close the parent and every sub-issue before starting (if the project normally ships one PR per sub-issue).
- Start EVERY subagent brief with `Read <worker-rules path> before anything else.`
- Communicate primarily through **context pointers** (paths/URLs to the spec, tickets, research notes, and commits); don't paste large duplicate blobs.

## Steps

1. Read the spec and tickets to understand the task graph.

2. (Optional) Use an **exploration subagent** to gather relevant codebase files or external documentation, saving its markdown notes under `<main checkout>/<cfg.task.workDir>/<issue>/` (accessible to all worktrees) so implementer subagents stay focused on implementation.

3. Create the integration branch from `origin/<cfg.repo.defaultBranch>`. If the issue tracker closes work through PRs or the user asks for one, open a draft PR after the first merge in step 5, marked as closing the spec and tickets.

4. Launch **implementer subagents** (in the background where possible, each with a deadline wake-up per `rules/pace.md`), each in its own worktree on its own branch. Each implementer subagent:
   - starts its brief with `Read <worker-rules path> before anything else.`;
   - confirms its worktree is based on the integration branch before starting (resetting onto it if not);
   - uses `qstack:tdd` to build the ticket (running only targeted tests, never `cfg.tests.never`);
   - merges the integration branch tip into its own branch before reporting done.

5. Once an **implementer subagent** completes, merge its work to the integration branch with a **merger subagent**.

6. If this advances the **frontier** of unblocked tickets, launch implementer subagents for the newly unblocked tickets.

7. Once all tickets are complete, run `qstack:code-review` on the integration branch against `origin/<cfg.repo.defaultBranch>`. Fix all verified issues in a single **implementer subagent** (and run `qstack:codex-review-code` when `cfg.reviewers.codex.enabled` is true).

8. If a draft PR exists, mark it ready for review (or hand off to `cfg.ship.skill`). Otherwise resolve each ticket per `cfg.docs.issueTracker` and report the integration branch.

9. Clean up all temporary **implementer subagent** worktrees (never touching external `.claude/worktrees/*` sessions).
