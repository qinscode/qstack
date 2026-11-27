# Playbook: Session Pickup

**You own the resume point. Read the prior trail and operational git state, inherit completed work, and never redo what already landed.**

Trigger this playbook on `autopilot resume` or when continuing a paused/parked autopilot run in a fresh session (including across Claude Code, Codex, and Antigravity).

## Steps

1. **Re-open the tracked run and stamp a `start` boundary row:**
   ```bash
   python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" autopilot resume \
     [--run <id>] \
     [--agent-id "<runtime/session-id>"] \
     [--extra-iterations <N>] \
     [--extra-minutes <M>]
   ```
   Only pass `--extra-iterations` or `--extra-minutes` when the developer explicitly authorized extending a breaker-parked run.
2. **Read the off-context checkpoint first.**
   - Read the `resumeNotePath` printed by `autopilot resume` (if present).
   - Inspect the tail of `decisions.tsv` (`qstack trail show --tail 15`) and `qstack evidence list --all`.
   - Inspect operational git state in the run's worktree: `git status`, `git log --oneline -n 10`, and `git diff --stat origin/<defaultBranch>...HEAD`.
   - If the prior session left a `wip:` commit at `HEAD`, absorb or clean it up before final shipping.
3. **Diff done vs pending without re-deriving.**
   - Treat the prior trail and landed commits as authoritative operational history. Do not re-run solved investigations or re-implement completed units from scratch.
   - Name the exact resume point in one line.
4. **Hand off execution to the active playbook.**
   - Continue directly in [autonomous-run.md](autonomous-run.md) starting at Step 3 (Iterate in Verifiable Units) with the same immutable **Exit Predicate**.
   - Before declaring the whole run complete, verify inherited claims against the real artifact (`Prove It Works`): a prior session's self-report is not proof unless backed by valid SHA/patch-id evidence (`qstack evidence check`).

## Reply Note (at pickup or in final summary)

State clearly: where the prior run stopped, what you inherited vs redid (ideally nothing redone), the resume point, and the final outcome.
