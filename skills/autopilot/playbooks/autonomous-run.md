# Playbook: Autonomous Run

**You own the exit condition. Define a checkable predicate, iterate in verifiable units under hard circuit breakers, prove the result independently, and stop cleanly at the guardrail.**

## 1. Frame & Lock the Predicate

1. Confirm the task is concrete enough for one autonomous run (Small or Medium tier, or a Large tier whose spec gates are already settled / split into a concrete sub-ticket). If the destination itself is foggy across multiple sessions, stop and recommend `/qstack:wayfinder`.
2. If working on a GitHub issue, run `qstack task start #N` (or `cfg.task.skill` `start #N`) so all edits happen in an isolated worktree — never in `cfg.repo.mainCheckout`. For an issue-less change, create a worktree per `qstack:git-worktree`.
3. State the **Exit Predicate** as a falsifiable check before making any edit (for example: `"Issue #42 AC-01..AC-03 covered by targeted tests, lint/typecheck green, peer-review-code clean, PR open and CI green"`).
4. Start the deterministic circuit-breaker tracker:
   ```bash
   python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" autopilot start \
     --goal "<one-line goal>" \
     --predicate "<falsifiable exit predicate>" \
     [--predicate-cmd "<command>"] \
     [--issue <N>]
   ```
   Announce the goal, Exit Predicate, effective limits (`maxIterations`, `maxStagnant`, `budgetMinutes`), and effective merge policy (`merge-ready-only` vs `auto-merge-eligible`) in one short block, then proceed without waiting.

## 2. Arm the Native Wake Mechanism (Never `sleep`-Poll)

Pair any long-running step (background verification, external peer reviewer, `merge-watch`) with the host runtime's native wake mechanism — never a foreground `sleep` loop:
- **Claude Code:** background command notifications + `/loop` heartbeat (interval from `cfg.pace.autopilot.heartbeatMinutes`, default 15m) if watching external events.
- **Antigravity:** background `run_command` (`WaitMsBeforeAsync: 500`, `NotificationTimeoutSeconds`) + `schedule` (`DurationSeconds`, `TimerCondition: "any"`) deadline wakeup.
- **Codex:** async background process completion notifications.

## 3. Iterate in Verifiable Units

Repeat until the Exit Predicate is proven or a circuit breaker trips:

1. **Pick one verifiable unit.** Choose the smallest evidence-backed next step (using `qstack:tdd` for behavioral code). If delegating a bounded slice or fix round, spawn a **fresh** subagent whose brief starts with `Read <qstack worker-rules path> before anything else.` and names the goal, checkout path, task, and bar.
2. **Verify against the real artifact.** Run only the relevant targeted tests (`cfg.tests.targeted`) and cheap gates (`cfg.tests.gates`) — never `cfg.tests.never`.
3. **Keep or revert ruthlessly.**
   - **Advanced:** stage only the files you changed and commit the verifiable unit cleanly (`outcome=advanced`).
   - **Did not help:** revert the failed attempt in full before trying the next hypothesis (`outcome=reverted`). Never leave speculative "might help" code riding in the branch.
   - **Attack the Premise:** if two consecutive attempts sharing an assumption fail the same check, write down the assumption and test it directly before making a third attempt.
4. **Checkpoint every iteration in code:**
   ```bash
   python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" autopilot tick \
     --summary "<what changed in one line>" \
     --outcome <advanced|reverted|blocked|verified> \
     --evidence "<commit SHA / exact command + result>" \
     [--why "<reason or principle applied>"] \
     [--predicate-met]
   ```
   - Read `action` from the output (`continue`, `ready_to_finish`, `stop_budget`, `stop_iterations`, `stop_stagnant`, `park`).
   - If exit code is `1` (any circuit breaker tripped or `park`), **stop launching new work immediately**. Run `qstack task note` (if issue-backed), leave a clean resume note via `qstack autopilot pause` if work is mid-flight, and report the exact state and options (cut scope, extend budget with `autopilot resume --extra-iterations/--extra-minutes`, or pivot).
5. **Mid-run discoveries.** Fix small, reversible in-scope snags (a flaky local verifier, a broken helper test, a lint trap) yourself and log the decision. Never ask interactive questions on reversible choices; park (`outcome=blocked`) only for irreversible writes, genuine product/business decisions with no repo evidence, or dead ends.

## 4. Independent Verification & Evidence Gate

Once the Exit Predicate holds locally (`action=ready_to_finish` or before shipping):

1. Commit all final edits so the working tree is clean, run the change's final targeted test & cheap-gate pass once after the last edit (`rules/pace.md`), and record clean SHA-bound test evidence via `qstack verify`:
   ```bash
   python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" verify --kind test -- <exact targeted test command>
   ```
2. Run `qstack:code-review` against `origin/<cfg.repo.defaultBranch>` and the spec/issue.
3. Run independent cross-vendor `qstack:peer-review-code` (with `reviewers.default: ["auto"]`, `qstack reviewers` automatically chooses an eligible cross-vendor backend; skipped when `cfg.reviewers.default` is `[]`):
   - Handle verified findings per `cfg.autonomy.actOnReviewFindings` (skip wrong findings with disproof; never silently override settled ADRs/decisions or unverifiable items — batch those for the human).
   - If fixes moved `HEAD`, commit cleanly, re-run `qstack verify --kind test -- ...` once, and record clean `review` evidence on the new `HEAD`.
   - On a clean rebase where `git patch-id --stable` did not change and trusted `merge.carryReviewOnPatchId` is `true`, clean `review` evidence carries over automatically; still re-run `qstack verify --kind test` on the rebased `HEAD`.
4. Verify the trusted unattended merge gate deterministically:
   ```bash
   python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" autopilot check-gate --json
   ```

## 5. Guarded Delivery (Merge-Ready by Default)

1. Draft the PR body via `qstack:pr` (open `## Why` with the goal, include `## AC → evidence` and verification commands).
2. If `cfg.autonomy.commitWhenVerified` is `false`: stop here, report that the work is verified and ready to ship, and skip PR creation until the developer approves.
3. If `cfg.autonomy.commitWhenVerified` is `true`:
   - Ship via `cfg.ship.skill` (format, logical commits, push, open PR, `qstack board-sync`).
   - Run the single background unattended merge watch:
     ```bash
     python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" merge-watch <pr> --unattended
     ```
   - `merge-watch --unattended` enforces every trusted guardrail mechanically (`origin/<defaultBranch>:.claude/qstack.json`):
     - Stops at **merge-ready** (`GREEN ... - not merged`) whenever `autonomy.unattendedMerge` is `false` (default), `autonomy.mergeOnGreen` is `false`, `merge.agentMerge` is `"never"`, any `merge.holdPaths` match, **any `merge.highRiskPaths` match**, or `merge.requireEvidence` lacks clean `pass` entries.
     - Prints `SKIPPED` without waiting when `autonomy.mergeWatch` is `false`: report the PR as open with its checks not watched, and finish the run.
     - On a red CI check, compare against `origin/<defaultBranch>` before any re-run (`rules/pace.md`); at most one re-run for flakes.
   - If the PR merged: run `qstack pull-main` from `cfg.repo.mainCheckout` and `qstack task done` (if issue-backed). Post-merge worktree cleanup follows `cfg.autonomy.cleanupWorktreeOnMerge` (handled automatically by `merge-watch` when enabled, or later via `qstack worktree sweep --apply`); the worktree of a run that is not finished is kept.

## 6. Audit the Trail & Finalize

1. Run `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" trail audit-check --json` (or `--current-run` on resumed trails to audit this run's stretch since its latest `start` row). Fix any missing evidence or broken commit ref by appending a superseding row (never rewrite history).
2. If `cfg.pace.autopilot.crossModelTrailAudit` is `true` and `cfg.reviewers.default` is non-empty, run the **Cross-Model Trail Audit** from [../SKILL.md](../SKILL.md).
3. Finalize the run:
   ```bash
   python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" autopilot finish \
     --outcome <completed|parked|aborted> \
     --summary "<concise outcome>" \
     --evidence "<PR URL or commit SHA>" \
     [--audited-by "<backend/model>"] \
     [--strict-trail]
   ```
4. **Final reply:** goal and Exit Predicate (final state), iterations run (kept vs reverted), what landed vs discarded, PR link and merge state (or exact hold reason), principles that shaped key decisions, trail path, and the **`## Attention`** section (`reviewed by <model>`).
