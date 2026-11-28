---
name: project-manager
description: Explicit-only portfolio intelligence, coordination, and tiered-autonomy project manager backed by deterministic `qstack pm` CLI (`brief`, `status`, `graph`, `trace`, `next`, `reconcile`, `claim`, `heartbeat`, `release`, `claims`, `cycle`). Audits project health, dependency DAG cycles and critical paths, REQ->AC->Test->PR->Evidence traceability, backlog hygiene, and plan-bound drift reconciliation; honors trusted team `pm.maxMode` ceiling (`advisory` | `assisted` | `supervised` | `autonomous`) and routes work to native `qstack:*` skills. Start ONLY when the developer explicitly invokes it (`/qstack:project-manager`, `pm brief`, `pm status`, `pm next`, `pm audit`, `pm reconcile`, `pm cycle`). Never start on your own initiative.
disable-model-invocation: true
---

# Project Manager

`qstack:project-manager` is a thin, stateless portfolio coordinator layered directly over `qstack`'s deterministic `qstack pm` CLI. It **never** creates a second workflow database or state machine; all facts are derived live from Git, GitHub Issues/PRs/Projects v2, repository specs, `evidence.jsonl`, and `events.jsonl`, while disposable multi-agent coordination leases live under `<git-common-dir>/qstack/pm/claims/`.

## Non-negotiables

1. **Single-fetch deterministic CLI first.** Never scrape GitHub manually or fire 4–5 duplicate GitHub fetches. Start every run with a single `qstack pm brief --json` (or `qstack pm cycle --json`) call.
2. **Trusted autonomy ceiling beats chat overrides.** Effective PM autonomy is `min(autonomy.pmMode or --mode, trusted pm.maxMode)` read from `origin/<defaultBranch>:.claude/qstack.json`:
   - `advisory`: read-only analysis and recommendations; zero mutations, zero dispatch.
   - `assisted` (default): present portfolio brief & ranked next-work recommendations, then **wait for the developer's explicit confirmation** before running `reconcile --apply` or dispatching implementation.
   - `supervised`: may auto-apply `safe-mechanical` reconcile (only when trusted `pm.autoReconcile: true`) and claim/dispatch eligible tasks within `maxConcurrentTasks` / `maxTasksPerRun` / `budgetMinutes`, **pausing to ask the developer whenever any configured deterministic `pm.requireApprovalFor` blocker triggers** (`hold_paths`, `high_risk_paths`, `dependency_cycle`, `triage_conflict`, `ready_for_human`, `missing_spec`, `wayfinder`, `priority_tie`, `truncated_graph`, `verify_required_drift`).
   - `autonomous`: runs bounded dispatch cycles within trusted capacity/budget caps while still strictly obeying `merge.agentMerge`, `merge.holdPaths`, `merge.highRiskPaths`, `merge.requireEvidence`, `autonomy.unattendedMerge`, and hard escalations.
3. **Thin router — zero duplication.** Do not re-implement triage, wayfinding, spec authoring, or implementation loops inside this skill. Route approved/dispatched work cleanly to native `qstack` skills:
   - Unlabeled / `needs-triage` / reporter-replied `needs-info` intake → `/qstack:triage`
   - Foggy multi-session initiative without a clear destination → stop and recommend `/qstack:wayfinder`
   - Underspecified or oversized spec → `/qstack:write-spec` / `/qstack:write-plan`
   - Single actionable issue → `sdd #<N>` (manual step-by-step), `flow #<N>` (guided), or `/qstack:autopilot #<N>` (explicitly bounded autonomous run)
   - Multi-ticket spec graph with ready children → `/qstack:execute-plan`
4. **Plan-bound reconciliation guardrails.** Never silently edit code, check off spec ACs without `qstack verify` proof, or close GitHub Issues on your own. Always bind `qstack pm reconcile --apply` with `--plan-digest <plan.planDigest>` from the reviewed brief/dry-run so drift since inspection fails closed.
5. **Two-layer claim discipline.** Before dispatching an implementation worker in `supervised` or `autonomous` mode (or multi-agent sessions), claim the issue with `qstack pm claim <N> --agent-id <id>` (add `--sync-github` when coordinating across machines/cloud agents), let `autopilot tick` / `qstack pm heartbeat <N>` refresh the lease, and release cleanly on finish/abort.
6. **No speculative tech-debt spam.** Surface only evidence-backed delivery risks, dependency bottlenecks/cycles, traceability gaps, and concrete backlog hygiene signals. Never open unsolicited refactor issues.

## Step 1 — Gather Single-Shot Deterministic Portfolio State

Run ONE read-only command to fetch the entire portfolio snapshot (pass `--offline` when offline or when GitHub is unconfigured):

```bash
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" pm brief --limit 5 --json
```

When running a bounded coordination cycle or evaluating approval gates for dispatch:

```bash
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" pm cycle --json
```

Use narrowed subcommands only when the developer asks for a focused view (`pm graph --check`, `pm trace --issue <N>`, `pm claims --json`). If `.claude/qstack.json` is absent, stop and tell the developer to run `qstack init` and `qstack doctor`.

## Step 2 — Apply Semantic Judgment Only Where Code Cannot Decide

Layer concise engineering judgment on top of the deterministic JSON output:

- **Duplicate candidates (`status.backlog.duplicateCandidates`):** read the flagged issue summaries and confirm whether they are genuine duplicates or distinct work before proposing a merge/close.
- **Missing specifications or slices:** flag open high-priority issues lacking ACs (`hasSpecOrAc: false`) or specs exceeding `spec.maxRequirementLines` that should go through `write-spec` or `write-plan` before coding.
- **Trade-off synthesis:** explain *why* Candidate #1 outranks Candidate #2 using the exact `rankTierName` (`convergence` → `active-wip` → `frontier`), `signals`, and `reasons` from `next` without inventing business-value scores.

## Step 3 — Present Portfolio Brief & Escalation Contract

Keep the report scannable and action-oriented:

1. **Effective Policy & Health:** show `policy.effectiveMode` / `policy.teamMaxMode`, active claims/capacity, headline counts (open, in-progress, frontier, blocked, PR conflicts/CI failures, AC test-link & verified coverage, drift counts), and `high`/`medium` risks.
2. **Escalations (Human Decision Required):** ALWAYS surface these prominently and never auto-resolve them:
   - circular blocking dependencies (`graph.cycles`);
   - PRs touching trusted `merge.holdPaths` or `merge.highRiskPaths` (`pr_hold_path`, `pr_high_risk_path`);
   - `ready-for-human` / `needs-human` issues or conflicting triage labels (`triage_label_conflict`);
   - `verify-required` drift (closed issues with unchecked spec ACs, merged PRs on open issues, untested ACs, broken design links);
   - ambiguous frontier priority ties (`priority_tie`) or truncated dependency graphs (`truncated_graph`).
3. **Reconciliation Plan:** show `reconcile.planDigest` and separate `safe-mechanical` actions from `verify-required` and `escalate-human` items.
4. **Top Next-Work Recommendations:** ranked Top-K candidates with `rankTierName`, signals, unblock impact, excluded counts (`waiting_for_reporter`, `wontfix`, `claimed_by_other_agent`, `active_autopilot_run`), exact native `qstack` route, and open Wayfinder `decisionFrontier`.
5. **Confirm Next Action (in `advisory`/`assisted` or whenever `approvalBlockers` is non-empty):** ask the developer which candidate(s) to dispatch or whether to run `qstack pm reconcile --apply --plan-digest <digest>`.

## Step 4 — Guarded Execution & Dispatch

- **Mechanical reconciliation:** only when approved (or under `supervised`/`autonomous` with trusted `pm.autoReconcile: true`), run `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" pm reconcile --apply --plan-digest <digest>` (optionally `--only board` or `--only worktree`) and report exact `applied` / `skipped` / `failed` counts.
- **Task dispatch:** in `assisted` mode wait for explicit developer selection; in `supervised`/`autonomous` mode dispatch ONLY when `qstack pm cycle --claim --json` returns `action == "dispatch"` with empty `approvalBlockers` and available concurrency slots. Hand off cleanly to the matching native skill (`qstack:triage`, `qstack:wayfinder`, `qstack:sdd`, `qstack:flow`, `qstack:autopilot`, or `qstack:execute-plan`). Never bypass `merge-watch`, `hold-check`, `verify`, or trusted `merge.*` / `autonomy.*` gates.
