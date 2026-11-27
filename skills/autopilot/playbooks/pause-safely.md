# Playbook: Pause Safely

**You own a clean stop. Leave a durable checkpoint that a cold-start session can resume with zero redone work.**

Trigger this playbook when the developer asks to pause/stop (`autopilot pause`), when a circuit breaker trips mid-flight, or when context compaction is imminent.

## Steps

1. **Stop at an atomic boundary.** Finish the current tiny edit or back it out cleanly. Launch nothing new and cancel any lingering child tasks by exact task id or PID (never `pkill -f`).
2. **Take no irreversible outward action to pause.** Do not open a PR, merge, comment on unrelated issues, or push a brand-new branch just to pause.
3. **Persist state atomically via CLI:**
   ```bash
   python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" autopilot pause \
     --reason "<why pausing>" \
     --next-step "<exact first action for the resuming agent>" \
     [--wip-commit]
   ```
   - Pass `--wip-commit` when uncommitted edits are worth keeping on the branch as a local `wip:` checkpoint (if the tree is broken, mention that in `--reason` so it lands in the commit body and resume note).
   - This writes an off-context `autopilot-resume.md` note and appends a `pause` row to `decisions.tsv`.
4. **Update the issue note (when issue-backed).** Run `qstack task note "Done: ... Next: <next-step>. Blockers: paused (<reason>)."` so GitHub reflects the pause.

## Reply Format (pause, not a final report)

Report concisely:
1. Where you stopped in the loop (iteration count, Exit Predicate status).
2. What is on disk (`resume.md` path, `decisions.tsv` path, branch, worktree) vs anything still open.
3. Whether a `wip:` commit was created (its SHA) and whether the working tree is clean.
4. The exact first action to run on `autopilot resume`.
