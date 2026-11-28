# Manual SDD Guide (`qstack:sdd`)

Prefer step-by-step, human-gated Spec-Driven Development — whether you are learning SDD for the first time or want hands-on checkpoints on a sensitive change?

`qstack` gives you an explicit 7-stage manual workflow (similar in rhythm to Superpowers) backed by the exact same underlying skills, `.claude/qstack.json` facts, and deterministic CLI guardrails that power `qstack:flow` and `qstack:autopilot`.

```mermaid
flowchart LR
    S1["1. Brainstorm<br/>grilling + domain-modeling"] --> G1{Approve}
    G1 --> S2["2. Write Spec<br/>write-spec (+ peer-review-prd)"]
    S2 --> G2{Approve}
    G2 --> S3["3. Worktree<br/>task start / git-worktree"]
    S3 --> G3{Ready}
    G3 --> S4["4. Write Plan<br/>write-plan"]
    S4 --> G4{Approve}
    G4 --> S5["5. Execute Plan<br/>execute-plan + tdd (1 slice/turn)"]
    S5 --> G5{Review slice}
    G5 -->|Next slice| S5
    G5 -->|All slices done| S6["6. Review & Verify<br/>code-review + peer-review-code + verify"]
    S6 --> G6{Approve fixes}
    G6 --> S7["7. Ship<br/>pr → git-commit → merge-watch --no-merge"]
```

---

## Setup (optional but recommended)

Start with the conservative personal preset so every outward or irreversible action waits for your word:

```bash
qstack install --autonomy safe
```

You can also run manual SDD **immediately in Local Markdown mode** even before configuring GitHub Issues or `.claude/qstack.json`.

---

## Two Ways to Run Manual SDD

### Option 1: One intuitive entry point (`qstack:sdd`)

Start with `sdd:` (or `sdd #<n>` for an existing GitHub Issue). `qstack:sdd` prints a visual 7-stage progress bar, runs **exactly one stage**, shows the artifact + a short human review checklist, and **stops** until you reply `sdd next` (or jump directly to any stage):

```text
sdd: add CSV export to the weekly report page
sdd #42
sdd status
sdd next
sdd brainstorm | spec | worktree | plan | implement | review | ship
sdd auto
```

### Option 2: Call each atomic skill directly

Every stage in `qstack:sdd` maps 1-to-1 to an intuitive standalone skill — call them directly in order whenever you want full manual control:

| Stage | Standalone skill / command | What it produces | Human checkpoint |
|---|---|---|---|
| **1. Brainstorm** | `grill this design: <idea>` (`qstack:grilling` + optional `qstack:domain-modeling`) | Settled design decisions, glossary terms, ADRs | Confirm problem, edge cases, and boundaries |
| **2. Write Spec** | `/qstack:write-spec` → optional `peer review this spec` (`qstack:peer-review-prd`) | Structured Spec with numbered `AC-nn`, Test Seams, Out of Scope | Verify every AC is testable and Out of Scope is explicit |
| **3. Worktree** | `task start #42` (GitHub) or `set up a worktree` (`qstack:git-worktree`) | Isolated worktree + feature branch + local config/deps | Confirm clean branch off default branch (never edit `main`) |
| **4. Write Plan** | `/qstack:write-plan` | Vertical tracer-bullet slices with blocking order | Confirm slice granularity and dependencies |
| **5. Execute Plan** | `/qstack:execute-plan` (default: 1 slice at a time via `qstack:tdd`) | Minimal red→green code + targeted tests tagged with `AC-nn` | Inspect diff, test output, and AC checkboxes after **each** slice |
| **6. Review & Verify** | `review this branch against origin/main` (`qstack:code-review`) → optional `peer review this diff` (`qstack:peer-review-code`) → `qstack verify` | Standards + Spec two-axis report, cross-vendor findings, clean-tree evidence | Decide which findings to fix; verify tests pass cleanly on `HEAD` |
| **7. Ship** | `qstack:pr` → `/qstack:git-commit` → `qstack merge-watch <pr> --no-merge` → `task done` | PR with `## AC → evidence`, green CI, manual merge & `qstack pull-main` | Review PR, click Merge yourself, close out & clean worktree |

---

## Dual Storage: Local Markdown vs. GitHub Issues

`write-spec`, `write-plan`, and `execute-plan` work seamlessly in **both** storage modes:

- **Local Markdown mode** (no tracker configured, offline, or local practice):
  ```text
  .scratch/<feature-slug>/
  ├── spec.md                # from /qstack:write-spec
  └── issues/                # from /qstack:write-plan
      ├── 01-core-export.md
      └── 02-ui-download.md
  ```
- **GitHub Issue mode** (team projects using GitHub Issues / Projects v2):
  - Spec lives on Issue `#<n>` (Medium) or `cfg.spec.large.requirementDir` + `designDir` (Large).
  - Plan slices are published as native GitHub sub-issues with blocking edges.

Nothing is duplicated in a hidden state file: `qstack:sdd` derives progress live from Git, `.scratch/`, GitHub Issues, `evidence.jsonl`, and PRs, so you can pause, resume tomorrow (`sdd status`), or switch mid-feature to `flow #<n>` with zero drift.

---

## Moving Between Manual, Guided Auto, and Full Auto

Switch automation levels anytime without changing your repo config or workflow mental model:

| Level | Personal Preset | Command | Automated | Still Human-Gated |
|---|---|---|---|---|
| **L1 · Manual SDD** | `safe` (`qstack install --autonomy safe`) | `sdd: <idea>` / `sdd #N` or individual skills | Zero outward writes; every stage pauses | Every stage, every slice, review fixes, commit, PR, merge |
| **L2 · Guided Flow** | `balanced` (`qstack install --autonomy balanced`) | `flow #N` | Stage orchestration, verified review fixes, commit + PR once verified | Spec grilling answers, plan split, final PR merge |
| **L3 · Full Velocity** | `autonomous` (`qstack install --autonomy autonomous`) | `flow #N`, `/qstack:execute-plan --parallel`, or `/qstack:autopilot #N` | Full delivery through green `merge-watch` + safe worktree cleanup (and bounded circuit-breaker loops in `autopilot`) | Team guardrails (`merge.agentMerge`, `holdPaths`, `highRiskPaths`, `requireEvidence`) — **never** overridable |
