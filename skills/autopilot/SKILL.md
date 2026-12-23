---
name: autopilot
description: Explicit-only autonomous engineering front door and playbook router inspired by pstack's poteto-mode. Drives a clear goal or issue through verifiable iterations, hard circuit breakers (`qstack autopilot`), an append-only decision trail (`qstack trail`), clean-tree verification (`qstack verify`), independent cross-model verification, clean pause/pickup handoffs, and guarded PR delivery (`merge-ready` by default). Start ONLY when the developer explicitly invokes it (`/qstack:autopilot`, `autopilot #n`, `autopilot: <goal>`, `autopilot pause`, `autopilot resume`). Never start on your own initiative.
disable-model-invocation: true
---

# autopilot

`qstack:autopilot` brings `poteto-mode`'s engineering discipline (outcome-oriented execution, verifiable units, fresh subagents, independent verdicts, auditable decision trails, and clean pause/pickup) onto `qstack`'s deterministic CLI and trusted team guardrails.

Adapted in spirit from `pstack/skills/poteto-mode` and `pstack/skills/show-me-your-work` (cursor/plugins, MIT), redesigned for Claude Code, Codex, and Antigravity with zero external plugin dependencies. Git commits, GitHub Issues/PRs, `evidence.jsonl`, and `decisions.tsv` remain the sources of truth; `qstack autopilot` acts only as a local circuit-breaker, pause/pickup checkpoint, and trusted merge-gate helper.

## Configuration (read first, every run)

```bash
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" config autonomy docs pace.autopilot repo reviewers.default reviewers.enabled ship.skill task.skill tests
```

Read in this session before writing code:
- [principles.md](principles.md) — engineering principles that govern every design, verification, and delegation choice;
- `${CLAUDE_PLUGIN_ROOT}/rules/pace.md` and `${CLAUDE_PLUGIN_ROOT}/rules/autonomy.md`;
- `cfg.docs.workflow` and `cfg.docs.codingStandards` (when non-null).

If the repository has no `.claude/qstack.json`, stop and tell the developer to run `qstack init` and `qstack doctor`.

## Non-negotiables

1. **Goal and predicate first.** In your first message, restate the developer's goal, the falsifiable **Exit Predicate**, and the smallest change that meets it. Open every subagent brief, PR `## Why`, and final report with the goal.
2. **Trusted guardrails beat chat overrides.** Trusted team policy (`origin/<defaultBranch>:.claude/qstack.json` — `merge.agentMerge`, `holdPaths`, `highRiskPaths`, `requireEvidence`, `carryReviewOnPatchId`), `autonomy.unattendedMerge`, and `pace.autopilot` circuit breakers are enforced in tested Python code (`qstack autopilot`, `qstack merge-watch --unattended`). Chat phrases ("going to bed", "keep going", "don't stop") never relax a team guardrail or auto-merge a held/high-risk PR.
3. **Every subagent starts with worker rules.** Run `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" worker-rules` and put `Read <printed path> before anything else.` as line 1 of every subagent brief. Pass file pointers and commit SHAs, not inlined blobs.
4. **Fresh subagents by default.** Give a fix round, retry, follow-up, or next independent unit to a **fresh** subagent with the original goal, later directives, prior report, and branch/SHA. Resume an existing subagent only when live state in it (an uncommitted checkout or running process) is expensive to move.
5. **Independent verdicts only.** The agent that wrote the code never signs off on its own work. Prove behavior cleanly on the real artifact (`qstack verify --kind test -- <cmd>`) and run cross-vendor review via `qstack:peer-review-code` (`qstack evidence record --kind review`). On a clean rebase where `git patch-id --stable` is unchanged and trusted `merge.carryReviewOnPatchId` is `true`, clean `review` evidence carries over automatically; tests and CI always run fresh on the new HEAD.
6. **Never relax the predicate.** When an attempt does not move the predicate, revert it in full (`outcome=reverted`) and try a better hypothesis. Never keep "might help" code and never soften the exit condition to declare victory.
7. **Candor over sycophancy.** "No" is an acceptable answer. If a request hides a broken premise, exceeds one deliverable, or adds scope that does not earn its place, state your real judgment with concrete evidence.
8. **Own the decision trail.** Every iteration logs a row through `qstack autopilot tick` (and major forks/reverts/blockers through `qstack trail log`) into `decisions.tsv`. Before finishing, run `qstack trail audit-check` and cross-model trail review when `cfg.pace.autopilot.crossModelTrailAudit` is `true`.
9. **Short, evidence-backed replies.** Lead with what changed for the user. Attach a concrete command/pointer or explicit label (`measured`, `inferred`, `guess`) to every claim. Never hand the developer a check you can run yourself. Cite any principle from [principles.md](principles.md) that materially changed a decision, naming the exact choice it changed.

## Routing to Playbooks and Bundled Skills

Match the request and open the playbook file before acting:

| Request | Playbook |
|---|---|
| `autopilot #n`, `autopilot: <goal>`, or driving a task to a checkable done predicate | [playbooks/autonomous-run.md](playbooks/autonomous-run.md) |
| `autopilot pause`, user asks to stop cleanly, or context/compaction boundary approaches | [playbooks/pause-safely.md](playbooks/pause-safely.md) |
| `autopilot resume`, picking up a paused/parked run or continuing from a prior trail | [playbooks/session-pickup.md](playbooks/session-pickup.md) |

Route specialized engineering steps to `qstack`'s native skills instead of improvising:
- Foggy multi-session initiative with unknown destination → stop and tell the developer to run `/qstack:wayfinder` (autopilot requires a checkable Exit Predicate).
- Contested design or domain terminology → `qstack:grilling` + `qstack:domain-modeling`.
- Module boundaries / competing architectures → `qstack:codebase-design` (or propose `/qstack:arena`; never launch `arena` or `swarm` without explicit approval per `rules/pace.md`).
- Hard bug or performance root cause → `qstack:diagnosing-bugs` (or `qstack:codex-debug`).
- Vertical implementation → `qstack:tdd` + targeted tests (`cfg.tests.targeted`, never `cfg.tests.never`).
- Standards & spec audit → `qstack:code-review`, followed by `qstack:peer-review-code`.
- PR authoring & shipping → `qstack:pr` + `cfg.ship.skill` + `qstack merge-watch <pr> --unattended`.

## Cross-Model Trail Audit (`Attention` section)

Before calling `qstack autopilot finish --outcome completed`, when `cfg.pace.autopilot.crossModelTrailAudit` is `true` and external peer review is enabled (`cfg.reviewers.enabled` is not `false` and `cfg.reviewers.default` is non-empty):

1. Run `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" trail audit-check --json` (or pass `--current-run` on resumed multi-session trails to scope checks to this run's stretch from its latest `start` boundary row, still superseding any earlier row proven wrong by this run's work) and resolve any broken commit references, missing evidence, or `INCONCLUSIVE` rows by appending superseding rows (never edit or delete trail history).
2. Resolve a **cross-vendor** read-only reviewer via `qstack reviewers --json` (with the default `reviewers.default: ["auto"]`, `qstack reviewers` automatically picks the highest-priority enabled & installed cross-vendor CLI; pass `--select` only to override).
3. Launch the reviewer read-only using the exact command, timeout cap, and pre/post `qstack tree-snapshot` rules in [../peer-review-code/backends.md](../peer-review-code/backends.md). Give it:
   - the goal and Exit Predicate (`qstack autopilot status --json`);
   - the `decisions.tsv` path;
   - the branch diff (`git diff origin/<defaultBranch>...HEAD`) and `qstack evidence list --all`.
   Ask it to scan (not redo the work) for:
   - decisions with weak or missing evidence;
   - verification steps skipped or claimed without proof;
   - risky, premature, or scope-creeping choices in hindsight;
   - gaps a human reviewer would miss on a quick skim.
4. Pass `--audited-by "<backend/model>"` to `qstack autopilot finish`, and end your final reply with an **`## Attention`** section:
   - line 1: `reviewed by <backend/model>` (or `skipped: <reason>` when reviewers are disabled/unavailable);
   - bullet list of flagged trail rows or diffs (`No flags.` is valid when clean).
