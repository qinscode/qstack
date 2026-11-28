# Manual SDD Stages, Checklists & Graduation Guide

Reference companion for `qstack:sdd`.

## Superpowers ↔ `qstack` Intuitive Mapping

| Stage | Superpowers mental model | `qstack` manual skill | Artifact (Local / GitHub) |
|---|---|---|---|
| 1. Brainstorm | `brainstorming` | `qstack:grilling` (+ `domain-modeling`) | Settled decisions, glossary/ADRs |
| 2. Write Spec | Design doc approval | `/qstack:write-spec` (+ `peer-review-prd`) | `.scratch/<slug>/spec.md` or Issue `#N` (`docs/requirements/` for Large) |
| 3. Worktree | `using-git-worktrees` | `qstack:task start #N` / `qstack:git-worktree` | Isolated `.worktree/<branch>` |
| 4. Write Plan | `writing-plans` | `/qstack:write-plan` | `.scratch/<slug>/issues/01-*.md` or GitHub sub-issues |
| 5. Implement | `executing-plans` + `tdd` | `/qstack:execute-plan` (step-by-step) + `qstack:tdd` | Vertical slice code + red→green tests tagged with `AC-nn` |
| 6. Review | `requesting-code-review` + verification | `qstack:code-review` + `peer-review-code` + `qstack verify` | Standards + Spec report & clean-tree `evidence.jsonl` |
| 7. Ship | `finishing-a-development-branch` | `qstack:pr` + `/qstack:git-commit` + `task done` | PR with `## AC → evidence`, green CI, manual merge |

## Per-Stage Human Review Checklists

### Stage 1 — Brainstorm
- Are the user problem, target behavior, and non-goals crystal clear?
- Were edge cases, failure modes, and domain terms (`GLOSSARY.md` / ADRs) settled rather than assumed?
- Is this really one deliverable (not multiple unrelated features bundled together)?

### Stage 2 — Write Spec
- Is every acceptance criterion (`AC-01`, `AC-02`, …) concrete, testable Given/When/Then?
- Are the proposed **Test Seams** at public interfaces (not coupled to private internals)?
- Is **Out of Scope** explicit so the agent won't creep scope during implementation?
- *(Optional)* Run `peer review this spec` (`qstack:peer-review-prd`) to catch contradictions against the real codebase before coding.

### Stage 3 — Worktree
- Are we on a dedicated feature branch inside an isolated worktree (never editing `main`)?
- Did gitignored local files and dependencies set up cleanly?

### Stage 4 — Write Plan
- Is every slice a **vertical tracer bullet** (demoable/testable end-to-end) rather than a horizontal layer?
- Are blocking edges minimal and acyclic (no circular dependencies)?
- Does each slice fit comfortably in one focused session?

### Stage 5 — Implement (per slice)
- Did the test fail red first and pass green with minimal implementation (`qstack:tdd`)?
- Do tests name the proven AC IDs (`cfg.spec.acceptanceIdFormats`, e.g., `#42 AC-01` or `AC-01`)?
- Did targeted tests (`cfg.tests.targeted`) pass without touching forbidden `cfg.tests.never` commands?
- Does the diff stay strictly within this slice's scope?

### Stage 6 — Review & Verify
- **Standards axis:** any repo standard violation or Fowler smell worth fixing now?
- **Spec axis:** any missing AC, wrong behavior, or unrequested scope creep?
- *(Optional)* Did independent cross-vendor `peer-review-code` find real defects?
- Did `qstack verify --kind test -- <cmd>` record a clean-tree pass on `HEAD`?

### Stage 7 — Ship
- Does the PR body clearly map `## AC → evidence` and Merge Danger?
- Are all CI checks green and `qstack hold-check <pr>` clear?
- After you merge manually, run `qstack pull-main` and close out with `task done` (and clean `.scratch/<slug>/` if local practice files are no longer needed).

## Choosing Your Automation Level (Manual → Guided Auto → Full Auto)

All three modes share the exact same underlying skills, repo config, and team guardrails — pick the pace that fits your comfort level or the risk of the current task:

| Level | Autonomy Preset | How you work | What becomes automatic | What stays human-gated |
|---|---|---|---|---|
| **L1 · Manual SDD** *(Hands-on)* | `safe` (`qstack install --autonomy safe`) | `sdd: <idea>` / `sdd #N` (or call `grilling` → `write-spec` → `write-plan` → `execute-plan` → `code-review` → `git-commit` manually) | Nothing outward — every stage pauses for your sign-off | Every stage, every slice, every review fix, commit, and merge |
| **L2 · Guided Flow** *(Balanced)* | `balanced` (`qstack install --autonomy balanced`) | `flow #N` | Orchestrating stages A→J, verifying & fixing clear review findings (`actOnReviewFindings`), committing & opening PR once verified (`commitWhenVerified`) | Spec grilling answers (`selfAnswerSpecGates: false`), splitting plan, and final PR merge (`mergeOnGreen: false`) |
| **L3 · Full Velocity** *(Autonomous)* | `autonomous` (`qstack install --autonomy autonomous`) | `flow #N`, `/qstack:execute-plan --parallel`, or `/qstack:autopilot #N` | End-to-end delivery through `merge-watch` green merge & safe worktree cleanup (and bounded circuit-breaker loops in `autopilot`) | Team guardrails (`merge.agentMerge`, `holdPaths`, `highRiskPaths`, `requireEvidence`) and product/business residue — **never** overridable |
