---
name: execute-plan
description: Execute a spec and its vertical-slice plan (from `qstack:write-spec` and `qstack:write-plan`, stored as either GitHub sub-issues or local `.scratch/<feature-slug>/issues/*.md`). Supports two clear modes — Step-by-step mode (default for manual `qstack:sdd` or single-slice work: builds ONE unblocked slice at a time via `qstack:tdd` and pauses for human review) and Parallel Worktree mode (advanced: builds the whole multi-ticket dependency graph onto one integration branch using parallel worktree subagents). Start ONLY when the developer explicitly invokes `/qstack:execute-plan` or when `qstack:sdd` / `qstack:flow` runs plan execution; never invoke on your own initiative.
disable-model-invocation: true
---

# Execute Plan

You have a spec and its associated plan slices describing a **task graph** with blocking relationships, so there is always a **frontier** of unblocked slices ready to pick up.

## Configuration (read first)

If `.claude/qstack.json` exists, run `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" config docs.issueTracker repo.defaultBranch reviewers.default reviewers.enabled ship spec.acceptanceIdFormats task.workDir tests` (and `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" worker-rules` whenever launching subagents):

- Read `cfg.docs.issueTracker` for how tickets and PRs close work (if non-null).
- Read `cfg.tests.targeted` and `cfg.tests.never` — run targeted tests only, never forbidden whole-repo commands.
- Start EVERY subagent with a **fresh context window**, with `Read <worker-rules path> before anything else.` as line 1 of its brief.
- Communicate primarily through **context pointers** (paths/URLs to the spec, slices, research notes, and commits); don't paste large duplicate blobs.

## Choose Execution Mode

1. **Mode A — Step-by-step with human checkpoints (DEFAULT for manual `qstack:sdd`, local `.scratch/` plans, or when `--parallel` was not requested):**
   - Pick **ONE** unblocked slice from the frontier (or the specific slice the developer named, e.g. `01` or `#102`).
   - Work in the current isolated feature worktree (never directly on the default branch in the main checkout; if still on `main`, stop and ask to create a worktree via `qstack:task start` or `qstack:git-worktree` first).
   - Build that single slice cleanly using `qstack:tdd` (red → green at the spec's agreed seams; name proven `AC-nn` IDs per `cfg.spec.acceptanceIdFormats`).
   - Run targeted tests (`cfg.tests.targeted`) and cheap gates (`cfg.tests.gates`) once after the last edit.
   - Update slice progress:
     - Local `.scratch/<slug>/issues/<NN>-*.md`: check off proven `- [x]` acceptance criteria and set `**Status:** done` when every criterion in the slice passes.
     - GitHub Issue: post a concise `task note` summarizing what was built and verified (do not close issues prematurely before PR/merge).
   - **STOP and present a Slice Checkpoint Report:**
     - Which slice was completed and which files changed
     - Exact targeted test command and real passing output
     - Remaining unblocked frontier slices
     - Ask the developer to inspect the diff and reply `sdd next` (or name the next slice) when ready to continue.

2. **Mode B — Parallel Worktree Subagents (ADVANCED — ONLY when the developer explicitly asks to run the whole multi-ticket plan in parallel onto one integration branch, e.g. `/qstack:execute-plan --parallel` or "build the whole multi-ticket spec in one run"):**

   Confirm with the developer that one integration PR may close the parent and every sub-issue before starting (if the project normally ships one PR per sub-issue).

   In this mode, delegate all hands-on work, including debugging, to subagents.

   1. Read the spec and all slices to understand the full task graph.
   2. (Optional) Use an **exploration subagent** to gather relevant codebase files or external documentation, saving its markdown notes under `<main checkout>/<cfg.task.workDir>/<issue>/` (accessible to all worktrees) so implementer subagents stay focused on implementation.
   3. Create the integration branch from `origin/<cfg.repo.defaultBranch>`. If the issue tracker closes work through PRs or the user asks for one, open a draft PR after the first merge in step 5, marked as closing the spec and tickets.
   4. Launch a fresh **implementer subagent** for each slice (in the background where possible, each with a deadline wake-up per `rules/pace.md`), each in its own worktree on its own branch. Each implementer subagent:
      - starts its brief with `Read <worker-rules path> before anything else.`;
      - confirms its worktree is based on the integration branch before starting (resetting onto it if not);
      - uses `qstack:tdd` to build the slice (running only targeted tests, never `cfg.tests.never`);
      - merges the integration branch tip into its own branch before reporting done.
   5. Once an **implementer subagent** completes, merge its work to the integration branch with a **merger subagent**.
   6. If this advances the **frontier** of unblocked slices, launch fresh implementer subagents for the newly unblocked slices.
   7. Once all slices are complete, run `qstack:code-review` on the integration branch against `origin/<cfg.repo.defaultBranch>`. Fix all verified issues in a single fresh **implementer subagent** (and run `qstack:peer-review-code` when `cfg.reviewers.enabled` is not `false` and `cfg.reviewers.default` is non-empty).
   8. If a draft PR exists, rewrite its body to describe the finished change (following `cfg.ship.prTemplate` when set, and keeping the closing references), comment the code review's reports on it, then mark it ready for review (or hand off to `cfg.ship.skill`). Otherwise resolve each ticket per `cfg.docs.issueTracker` (or update local `.scratch/` statuses) and report the integration branch.
   9. Clean up all temporary **implementer subagent** worktrees (never touching external `.claude/worktrees/*` or `~/.gemini/antigravity/worktrees/*` sessions).
