---
name: sdd
description: Manual, human-gated Spec-Driven Development (SDD) workflow. Drives one feature step-by-step through 7 explicit stages (1. Brainstorm → 2. Write Spec → 3. Worktree → 4. Write Plan → 5. Execute Plan via TDD → 6. Review & Verify → 7. Ship), pausing for human confirmation after every stage and supporting both GitHub Issues and local `.scratch/` Markdown files. Ideal for getting started with SDD or for any change where you want hands-on stage-by-stage control instead of automated `flow`/`autopilot`. Start ONLY when the developer explicitly invokes it (`/qstack:sdd`, `sdd: <idea>`, `sdd #n`, `sdd status`, `sdd next`, `sdd brainstorm|spec|worktree|plan|implement|review|ship`, `sdd auto`, `手动 SDD`). Do NOT use for ordinary coding requests or pure informational questions about SDD.
---

# Manual SDD (`qstack:sdd`)

`qstack:sdd` is the explicit, human-gated entry point for Spec-Driven Development in `qstack`. It gives you Superpowers-style stage-by-stage clarity and hands-on control — whether you are new to SDD or deliberately want manual checkpoints on a sensitive change — while letting you switch to `qstack:flow` or `qstack:autopilot` anytime you want automation.

See [stages.md](stages.md) for the per-stage review checklists, Superpowers comparison table, and Manual → Guided Auto → Full Auto mode guide.

## Start only on an explicit request

Start ONLY when the developer explicitly asks to run manual SDD:
- `/qstack:sdd`, `sdd: <idea>`, `sdd #<n>`, `手动 SDD：<idea>`
- `sdd status`, `sdd next`, `sdd auto` (or `sdd graduate`)
- Direct stage jump: `sdd brainstorm`, `sdd spec`, `sdd worktree`, `sdd plan`, `sdd implement [slice]`, `sdd review`, `sdd ship`

Ordinary coding requests ("fix this bug", "add a button") or informational questions ("does qstack support SDD?", "how does sdd work?") are **not** triggers — answer them normally.

## Configuration & Mode (read first)

If `.claude/qstack.json` exists, run `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" config docs.issueTracker spec.acceptanceIdFormats spec.large tests.never tests.targeted` (and `qstack worker-rules` only if spawning subagents). If `.claude/qstack.json` does **not** exist yet, do not block local work: run in **Local Markdown mode** with sensible defaults, and mention `qstack init` once as an optional next step.

Choose **Storage Mode** (never guess silently; state it in the progress header):
- **GitHub Issue mode** — when the user passes `#<n>`, is already on an `<n>-*` branch, or chooses GitHub Issue when `gh` / `cfg.docs.issueTracker` is available.
  - Spec: Issue `#<n>` body (Medium) or `cfg.spec.large.requirementDir` + `designDir` (Large).
  - Plan: GitHub native sub-issues & blocking edges.
- **Local Markdown mode** — when no issue tracker is configured, offline, or the user prefers local practice (default when no `#<n>` and no `cfg.docs.issueTracker`).
  - Spec: `.scratch/<feature-slug>/spec.md`
  - Plan: `.scratch/<feature-slug>/issues/<NN>-<slug>.md`

## The 4 Iron Laws of Manual SDD

1. **One stage per turn — ALWAYS stop at the gate.** Complete the requested stage, show the artifact and a 2–4 item Human Review Checklist, print the exact next-step command, and **STOP**. Never chain Stage 1 → Stage 2 → Stage 5 automatically.
2. **Manual gates override personal `autonomy.*` switches.** Even if `selfAnswerSpecGates`, `actOnReviewFindings`, `commitWhenVerified`, or `mergeOnGreen` is `true` in personal config, `qstack:sdd` always keeps the human in the loop:
   - Never self-answer brainstorming/grilling questions.
   - Never silently auto-apply peer-review findings before presenting them.
   - Never commit, push, open a PR, or merge without explicit user confirmation (always pass `--no-merge` to `qstack merge-watch`).
3. **Stateless truth — zero custom state files.** Never create an `sdd-state.json`. Derive stage status live from real artifacts: current git worktree/branch, `.scratch/<slug>/spec.md`, `.scratch/<slug>/issues/*.md`, GitHub Issue `#<n>` & sub-issues, `git diff`, `evidence.jsonl`, and open PR.
4. **Thin router over native `qstack` skills.** Never duplicate skill logic inside this file. Invoke model-invocable skills via `qstack:<name>`, and when the developer explicitly reaches a locked outward-writing skill (`write-spec`, `write-plan`, `execute-plan`), read `${CLAUDE_PLUGIN_ROOT}/skills/<name>/SKILL.md` directly and follow it verbatim — while preserving Manual SDD's pause-after-stage rule.

## Visual Progress Header (print at every stop)

Always open or close every checkpoint with this compact status bar:

```text
SDD Progress (Manual · Human-Gated)
[✓] 1. Brainstorm → [●] 2. Spec → [ ] 3. Worktree → [ ] 4. Plan → [ ] 5. Implement → [ ] 6. Review → [ ] 7. Ship
Mode: Local (.scratch/<slug>/) | Branch: <branch>
```

Legend: `[✓]` done · `[●]` active / awaiting approval · `[ ]` pending · `[–]` skipped (e.g. single-slice change needing no split).

## The 7 Stages

| Stage | Command | Underlying `qstack` skill / CLI | Gate before advancing |
|---|---|---|---|
| **1. Brainstorm** | `sdd: <idea>` / `sdd brainstorm` | `qstack:grilling` (+ optional `qstack:domain-modeling`) | Human confirms shared understanding, scope, and key trade-offs. |
| **2. Write Spec** | `sdd spec` | `${CLAUDE_PLUGIN_ROOT}/skills/write-spec/SKILL.md` (+ optional `qstack:peer-review-prd`) | Human approves User Stories, numbered `AC-nn`, Test Seams, and Out of Scope. |
| **3. Worktree** | `sdd worktree` | `qstack:task start #<n>` (GitHub) or `qstack:git-worktree` (Local) | Isolated worktree + feature branch + local files/deps confirmed ready. *(Auto-mark `[✓]` if already inside a feature worktree.)* |
| **4. Write Plan** | `sdd plan` | `${CLAUDE_PLUGIN_ROOT}/skills/write-plan/SKILL.md` | Human approves vertical tracer-bullet slices and blocking order (or confirms "1 single slice, no split needed"). |
| **5. Implement (TDD)** | `sdd implement [01\|#sub]` | `${CLAUDE_PLUGIN_ROOT}/skills/execute-plan/SKILL.md` (**Step-by-step mode**) + `qstack:tdd` | **ONE slice per turn.** Human reviews diff summary, real targeted test output, and updated AC checkboxes before saying `sdd next`. |
| **6. Review & Verify** | `sdd review` | `qstack:code-review` (Standards + Spec) + optional `qstack:peer-review-code` + `qstack verify` | Human reviews Standards vs Spec findings, chooses which fixes to apply, and sees clean-tree `qstack verify` pass. |
| **7. Ship** | `sdd ship` | `qstack:pr` → confirm → `/qstack:git-commit` → `qstack merge-watch --no-merge` → `qstack:task done` | Human approves PR body & push, sees green CI checks, merges manually, and runs `qstack pull-main` + worktree cleanup when ready. |

## Command Routing

- **`sdd: <idea>` / `/qstack:sdd <idea>`**: Briefly restate the idea, ask once (if ambiguous) whether to store Spec/Plan as **Local Markdown** (`.scratch/<slug>/`, fastest for practice) or **GitHub Issue**, then start **Stage 1 (Brainstorm)** using `qstack:grilling` in interactive mode.
- **`sdd #<n>` / `sdd status`**: Inspect live state (issue `#<n>` or `.scratch/*`, worktree, branch, tickets/sub-issues, diff, PR) and print the Visual Progress Header plus what is done and the recommended next command. Do not mutate anything on `sdd status`.
- **`sdd next`**: Advance to the immediate next incomplete stage (or the next unblocked slice during Stage 5) and stop at its gate.
- **Direct stage command (`sdd brainstorm|spec|worktree|plan|implement|review|ship`)**: If prerequisite artifacts are missing (e.g. running `sdd implement` with no spec), warn in one line and ask whether to run the missing prerequisite first or proceed anyway.
- **`sdd auto` / `sdd graduate`**: Print the concise Manual → Guided Auto → Full Auto comparison from [stages.md](stages.md) so the developer can switch to `flow` (`balanced`) or `autopilot` (`autonomous`) whenever desired.

## Checkpoint Footer (every stage ends with this)

End every stage turn with:
1. **Artifact pointer** (file path or Issue/PR URL)
2. **Human Review Checklist** (2–4 concrete checks from [stages.md](stages.md))
3. **Next step** — exact copy-paste prompt (e.g. `Review the spec above. When happy, reply "sdd next" (or "peer review this spec" for an independent cross-model check first).`)

At the end of **Stage 7 (Ship)**, include a brief note that whenever more automation is wanted, `qstack install --autonomy balanced` + `flow #<n>` (or `--autonomy autonomous` / `/qstack:autopilot`) runs the same underlying stages automatically.
