---
name: project-manager
description: Explicit-only portfolio intelligence and guided project management advisor backed by deterministic `qstack pm` CLI (`status`, `graph`, `trace`, `next`, `reconcile`). Audits project health, dependency DAG cycles and critical paths, REQ->AC->Test->PR->Evidence traceability, backlog hygiene, and tiered drift reconciliation, then recommends ranked next work and routes approved execution to existing `qstack:*` skills. Start ONLY when the developer explicitly invokes it (`/qstack:project-manager`, `pm status`, `pm next`, `pm audit`, `pm reconcile`). Never start on your own initiative.
disable-model-invocation: true
---

# Project Manager

`qstack:project-manager` is a thin, stateless portfolio coordinator layered directly over `qstack`'s deterministic `qstack pm` CLI. It **never** creates a second workflow database or state machine; all facts are derived live from Git, GitHub Issues/PRs/Projects v2, repository specs, `evidence.jsonl`, and `events.jsonl`.

## Non-negotiables

1. **Deterministic CLI first.** Never scrape GitHub manually or guess dependencies, drift, or test coverage when `qstack pm` computes them deterministically. Start every run by querying the relevant `qstack pm` subcommands with `--json`.
2. **Recommend & Reconcile First (Human Sovereignty).** Present a concise, evidence-backed portfolio diagnosis and ranked next-work recommendations, then **wait for the developer's explicit confirmation** before dispatching implementation (`sdd`, `flow`, `autopilot`, `execute-plan`) or making outward mutations.
3. **Thin router — zero duplication.** Do not re-implement triage, wayfinding, spec authoring, or implementation loops inside this skill. Route approved actions cleanly to native `qstack` skills:
   - Unlabeled / `needs-triage` / reporter-replied `needs-info` intake → `/qstack:triage`
   - Foggy multi-session initiative without a clear destination → stop and recommend `/qstack:wayfinder`
   - Underspecified or oversized spec → `/qstack:write-spec` / `/qstack:write-plan`
   - Single actionable issue → `sdd #<N>` (manual step-by-step), `flow #<N>` (guided), or `/qstack:autopilot #<N>` (explicitly bounded autonomous run)
   - Multi-ticket spec graph with ready children → `/qstack:execute-plan`
4. **Strict reconciliation guardrails.** Never silently edit code, check off spec ACs without `qstack verify` / `evidence.jsonl` proof, or close GitHub Issues on your own. Only `safe-mechanical` drift items (`off_board_open_issue`, `removable_worktree`) are eligible for `qstack pm reconcile --apply` (and only after presenting the plan or when the developer explicitly asked to apply reconciliation).
5. **No speculative tech-debt spam.** Surface only evidence-backed delivery risks (`qstack pm status`), dependency bottlenecks/cycles (`qstack pm graph`), traceability gaps (`qstack pm trace`), and concrete backlog hygiene signals. Never open unsolicited refactor issues.

## Step 1 — Gather Deterministic Portfolio State

Run the read-only CLI commands needed for the developer's request (pass `--offline` when offline or when GitHub is unconfigured):

```bash
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" pm status --json
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" pm next --limit 5 --json
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" pm graph --json
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" pm reconcile --json
```

Run traceability when auditing specs, ACs, verification gaps, or release readiness:

```bash
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" pm trace --json
# Or narrowed to one issue / requirement:
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" pm trace --issue <N> --json
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" pm trace --req <REQ-ID> --json
```

If `.claude/qstack.json` is absent, stop and tell the developer to run `qstack init` and `qstack doctor`.

## Step 2 — Apply Semantic Judgment Only Where Code Cannot Decide

Layer concise engineering judgment on top of the deterministic JSON output:

- **Duplicate candidates (`backlog.duplicateCandidates`):** read the flagged issue summaries and confirm whether they are genuine duplicates or distinct work before proposing a merge/close.
- **Missing specifications or slices:** flag open high-priority issues lacking ACs or specs exceeding `spec.maxRequirementLines` that should go through `write-spec` or `write-plan` before coding.
- **Trade-off synthesis:** explain *why* Candidate #1 outranks Candidate #2 using the exact `signals` and `reasons` from `qstack pm next --json` (convergence/PR conflicts, explicit `P0–P4`/deadlines, critical-path leverage, readiness) without inventing business-value scores.

## Step 3 — Present Portfolio Brief & Escalation Contract

Keep the report scannable and action-oriented:

1. **Health & Delivery Risks:** headline counts (open, in-progress, frontier, blocked, PR conflicts/CI failures, AC test coverage, drift counts) plus any `high` / `medium` evidence-backed risks.
2. **Escalations (Human Decision Required):** ALWAYS surface these prominently and never auto-resolve them:
   - circular blocking dependencies (`graph.cycles`);
   - PRs touching trusted `merge.holdPaths` or `merge.highRiskPaths`;
   - `ready-for-human` / `needs-human` issues or conflicting triage labels;
   - `verify-required` drift (closed issues with unchecked spec ACs, merged PRs on open issues, untested ACs, broken design links);
   - ambiguous product priority ties where two independent fronts compete.
3. **Reconciliation Plan:** separate `safe-mechanical` actions (eligible for `qstack pm reconcile --apply` on approval) from `verify-required` and `escalate-human` items.
4. **Top Next-Work Recommendations:** ranked Top-K candidates with explicit signals, unblock impact, and exact `qstack` route (`sdd #N`, `flow #N`, `/qstack:autopilot #N`, `/qstack:triage`, `/qstack:wayfinder`, `/qstack:execute-plan`), plus any open Wayfinder `decisionFrontier`.
5. **Confirm Next Action:** ask the developer which candidate(s) to dispatch or whether to run `qstack pm reconcile --apply` for `safe-mechanical` cleanup.

## Step 4 — Guarded Dispatch (Only After Confirmation)

- If the developer approves mechanical reconciliation: run `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" pm reconcile --apply` (optionally scoped with `--only board` or `--only worktree`) and report the exact `applied` / `skipped` / `failed` counts.
- If the developer selects a task: hand off cleanly to the matching native skill (`qstack:triage`, `qstack:wayfinder`, `qstack:sdd`, `qstack:flow`, `qstack:autopilot`, or `qstack:execute-plan`). Never bypass `merge-watch`, `hold-check`, `verify`, or `autonomy.*` switches.
