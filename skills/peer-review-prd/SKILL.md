---
name: peer-review-prd
description: Run an independent multi-model adversarial review of a change's spec (the requirement document and its design document, or a medium-tier issue body) for errors, contradictions, ambiguity, and untestable acceptance criteria, cross-checked against the actual codebase and the repo's requirement contract. Uses configurable external reviewer CLIs (Codex, Antigravity `agy`, Claude Code `claude`, or multiple models in parallel) driven by `cfg.reviewers.default` with per-invocation override ("用 antigravity 审一下 prd", "用 claude 审一下 prd", "多模型审 spec"). Resolves the spec from the current `<n>-*` branch's issue and its linked requirement document, or an explicit issue number or doc path. Use right after writing or grilling a spec. Reviewers stay read-only; you verify each finding and apply the ones that hold to the planning docs (nothing is committed).
---

# Peer PRD / Spec Review (Multi-Model)

Run one or more independent external model reviewers (`codex`, `antigravity`, `claude`, or several in parallel) over a change's specification documents and surface defects before implementation starts. Reviewers act as read-only adversarial critics; you orchestrate, reconcile multi-model findings, verify every claim against the codebase, and **fix the ones that hold directly in the spec** (Step 4; without asking when `cfg.autonomy.actOnReviewFindings` is on). Reviewers themselves never edit anything.

## Prerequisites & Configuration

- Run from the checkout that holds the spec (`git rev-parse --show-toplevel`).
- Project facts come from `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" config autonomy.actOnReviewFindings docs.workflow repo.slug reviewers.default reviewers.enabled ship.skill spec`; `cfg.<key>` below means a key of its output. A `null` key means the project does not have that thing: skip what depends on it, never guess.
- Reviewer selection, models, timeouts, and CLI availability come from `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" reviewers [--select ...] [--host-runtime ...] [--large] --json`.
  - Default reviewers: `cfg.reviewers.enabled` defaults to `true` (toggle non-destructively with `qstack reviewers disable` / `qstack reviewers enable`). `cfg.reviewers.default` defaults to `["auto"]`, automatically picking the highest-priority enabled & installed cross-vendor CLI outside the current host (`claude`, `antigravity`, `codex`) with fallback (`qstack reviewers setup` lets the user customize priority and enabled CLIs anytime).
  - Per-invocation overrides: pass `--select "auto"`, `--select "antigravity"`, `--select "claude"`, `--select "claude,antigravity"`, `--select "codex,antigravity"`, `--select "antigravity:Claude Opus 5.5 (High)"`, etc.
- Exact per-backend launch commands, waiting discipline, clean-tree verification, and capped-run triage live in [../peer-review-code/backends.md](../peer-review-code/backends.md) — read it before launching.

## Process

### 1. Resolve the spec

1. **Explicit doc path(s) given** → review exactly those.
2. **Otherwise find the issue number `N`:** an explicit `#N`, else the current branch's number prefix (`git branch --show-current | sed -nE 's/^([0-9]+)-.*/\1/p'`). With neither a path nor `N`, ask the user which spec to review. Do not guess.
3. **Collect the spec** exactly as `qstack:peer-review-code` → Step 2 does: save the issue body to `/tmp/peer-review/issue-<N>/issue-<N>.md`, find the requirement document and the design document it links, by the `cfg.spec.large` patterns.

### 2. Pick what is under review

- **Large tier** (a requirement document exists): review the requirement document and its design document. Pass the issue file too, as context only.
- **Medium tier** (no document): the issue body is the spec; review the issue file. If it has no acceptance criteria at all, tell the user there is no spec to review and stop.

The contracts reviewers judge against: `cfg.spec.large.requirementContract` (requirement document), `cfg.spec.large.designContract` (design document), and `cfg.spec.mediumTemplate` (issue-body spec). Leave a `null` one out of the prompt.

### 3. Resolve reviewers and launch (read-only, background)

1. **Resolve active reviewers** via `qstack reviewers [--select ...] [--large] --json`:
   - Pass `--large` when the doc set (requirement + design) exceeds ~30 KB or cites large source files.
   - If `reviewers` is empty with exit `0` (`reviewers.enabled: false` or `reviewers.default: []`), report that external peer review is disabled by config and stop.
   - If `qstack reviewers` exits non-zero (missing CLI, no eligible cross-vendor CLI, disabled backend), stop, show `availableBackends`, and guide the user to run `qstack reviewers setup`; if `configured` is `false` on a healthy `auto` resolution, mention `qstack reviewers setup` in one line.
2. **Isolate outputs** under `OUTDIR="/tmp/peer-review/issue-$N"` (or `/tmp/peer-review/<doc basename>` for an explicit doc with no issue) and write the filled prompt once to `$PROMPT_FILE`:

```text
You are an adversarial reviewer of specification documents. Find ERRORS and weaknesses; do not praise. Do NOT edit or create any files — this review is strictly read-only.

Read these files now (only the ones listed):
<INSERT THE PRESENT FILE PATHS, ONE PER LINE>

Ground your review in this repo's conventions, written in these files:
<INSERT THE CONTRACT PATHS, ONE PER LINE, EACH WITH WHAT IT IS: cfg.docs.workflow (tiers and steps), cfg.spec.large.requirementContract (the requirement contract), cfg.spec.large.designContract (the design contract), cfg.spec.mediumTemplate (the template of an issue-body spec)>
Files marked context-only above are background; do not review them.

Do the whole review yourself: never spawn a subagent or a second reviewer. This run is wall-clock capped and a spawned agent only duplicates work at full cost. If the docs are too large for one pass, review them in passes yourself and say so.

CORE PRINCIPLE — never guess, always verify in the code. Whenever ANYTHING in the documents is unclear, unconfirmed, or could be wrong (a referenced file/module/API, a claim about current behavior, a feasibility or consistency assumption, a "this already exists / works this way" statement), you MUST open the relevant source, wherever it lives in this repository, and check it before forming a conclusion. Do not write "unclear" or "assumed" in a finding if you could have resolved it by reading the code — go read it. Only fall back to flagging uncertainty if the answer genuinely is not in the repository. Be efficient (target the files the docs reference rather than reading the whole tree), but thoroughness of verification takes priority over speed.

Review for:
1. Internal contradictions and inconsistencies — within each doc and across docs (e.g. the design diverging from the requirement document).
2. Ambiguous, vague, or unverifiable requirements and acceptance criteria.
3. Missing requirements, edge cases, failure modes, or error handling.
4. Acceptance criteria that are not concretely testable.
4a. Thin spots: any step, setting, value or reference a reader could not carry out without asking — "same as X" or "copy X's settings" without the values written out, a manual step outside the repo with no exact values, no source for them, no owner or no check, a command described in prose instead of given.
5. Scope problems: unaddressed requirements, scope drift, or over-engineering in the design.
6. Technical infeasibility, risky or unstated assumptions, and claims that do not match the actual code you read.
7. Unclear scope boundaries (what is in vs out of scope).
8. Contract conformance: a requirement document follows its contract listed above (stable requirement and acceptance-criterion IDs; requirements, not technical design or execution checklists; nothing hand-written that the contract says is computed); a design document follows its contract and stays consistent with the requirements; an issue-body spec has a user story, Given/When/Then acceptance criteria and an out-of-scope list.

Output a concise, PRIORITIZED list of findings. For each finding give:
- Severity: CRITICAL / HIGH / MEDIUM / LOW
- Location: file + section/heading
- Problem: what is wrong
- Suggested fix: a short, concrete correction

If a document is genuinely solid, say so briefly rather than inventing issues. Do NOT rewrite or edit the documents.
```

3. **Large doc set (> ~30 KB)?** Append the **budget paragraph** from [../peer-review-code/backends.md](../peer-review-code/backends.md) → Section 6 from the start, naming the riskiest claims to verify first.
4. **Pre-run tree snapshot** whenever any selected reviewer has `readOnlySandbox: false` (`antigravity`, `claude`): record `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" tree-snapshot "$DIR" > "$OUTDIR/tree-before-$TS.txt"`.
5. **Launch every selected reviewer in parallel in the background** using the exact per-backend command from [../peer-review-code/backends.md](../peer-review-code/backends.md) → Section 4 (`KIND="spec-review"`). Follow Section 5 (never `sleep`-poll) and Section 6 (capped-run triage if any `$OUT` is empty).
6. **Post-run tree verification** for any `readOnlySandbox: false` reviewer: run `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" tree-snapshot "$DIR" > "$OUTDIR/tree-after-$TS.txt" && diff -u "$OUTDIR/tree-before-$TS.txt" "$OUTDIR/tree-after-$TS.txt"`; revert any accidental edits or new files immediately before Step 4.

### 4. Reconcile, verify, and fix

- **When ≥2 reviewers ran:** start with a compact per-reviewer summary (`Reviewer | Model | Critical | High | Medium | Low`), merge duplicate findings by document section/root cause, tag sources (`[codex, antigravity]`, `[codex]`, `[antigravity]`), and prioritize consensus findings and disagreements first.
- With `cfg.autonomy.actOnReviewFindings` on, act on the findings automatically, with the discipline of `qstack:peer-review-code` Step 6 and `${CLAUDE_PLUGIN_ROOT}/rules/autonomy.md`. Off: do step 1, then present the verified findings and ask which to apply. Auto-apply is not auto-agree:

1. **Verify every finding first**, highest severity first. Open the code/spec it cites and confirm the claim. Classify each as **apply** (the problem is real), **skip** (wrong stack assumption, misread code, legacy/compat reason, YAGNI, or contradicts a decision already settled in the grilling gate, the glossary or an ADR) with a one-line reason, or **residue** (needs a product/business call or a preference with no evidence in the repo). Two more cases are always residue, never a silent fix: a finding that brings real new evidence against a decision already settled (the grilling gate, the glossary, an ADR or an explicit developer choice — state the decision, the evidence, and the options; a finding that merely misreads the decision is a skip), and a finding you **cannot verify** from the repo (needs production data, a device, the cloud environment… — say exactly what blocked verification).
2. **Apply the real ones** to whichever document the problem lives in, and every document it propagates to (a changed acceptance criterion usually touches the design's verification notes too). A requirement document keeps to its contract (stable IDs: amend rather than renumber). An issue-body spec is edited on GitHub: edit `issue-<N>.md`, then `gh issue edit <N> --repo "<cfg.repo.slug>" --body-file <file without its added "# #N title" line>`. Use a reviewer's suggested fix as a starting point, not verbatim.
3. **Re-check consistency** after editing: re-read the touched sections across the documents so a fix in one didn't contradict another, and re-verify any earlier finding a fix invalidated. Do not launch a second review run automatically.
4. **If the spec was already committed on the branch**, the fixes are ordinary working-tree edits: they go into the branch through the project's ship skill (`cfg.ship.skill`), never a commit from this skill.
5. **Report, without pausing in between:** per-reviewer summary (which model(s) ran), what was fixed (finding → doc/section), what was skipped and why, and — batched in ONE list at the end — the residue that genuinely needs the developer's decision. Only that residue waits on the user; everything else is already done.

Never commit from this skill.
