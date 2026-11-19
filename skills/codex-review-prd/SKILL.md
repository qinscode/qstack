---
name: codex-review-prd
description: Use Codex (codex CLI) to critically review a change's spec (the requirement document and its design document, or a medium-tier issue body) for errors, contradictions, ambiguity, and untestable acceptance criteria, cross-checked against the actual codebase and the repo's requirement contract. Resolves the spec from the current `<n>-*` branch's issue and its linked requirement document, or an explicit issue number or doc path. Use right after writing or grilling a spec. Codex runs read-only; you then verify each finding and apply the ones that hold to the planning docs (nothing is committed).
---

Run a Codex review over a change's spec and surface problems. Codex acts as an adversarial reviewer (read-only); you (Claude) orchestrate, verify each finding against the codebase, and **fix the ones that hold directly in the spec** (Step 4; without asking when `cfg.autonomy.actOnReviewFindings` is on). Codex itself never edits anything.

## Prerequisites

- `codex` CLI must be installed (`which codex`). If missing, tell the user to install it and stop.
- Run from the checkout that holds the spec (`git rev-parse --show-toplevel`).
- Project facts come from `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" config`; `cfg.<key>` below means a key of its output. A `null` key means the project does not have that thing: skip what depends on it, never guess. The caps (`600` / `900` seconds here) and the effort (`high`) written below are the defaults of `cfg.reviewers.codex.timeoutSeconds`, `largeTimeoutSeconds` and `reasoningEffort`: use the configured values.

## AGENTS.md awareness

`codex exec` automatically loads `AGENTS.md` (both `~/.codex/AGENTS.md` and the repo's `./AGENTS.md`), so the repo's facts and hard constraints are in scope even in non-interactive mode. Do NOT pass `--ignore-user-config` or `--ignore-rules` (they disable that), and keep `-C` pointed at the checkout that holds the spec (a worktree when the spec is committed on its branch).

## Process

### 1. Resolve the spec

1. **Explicit doc path(s) given** → review exactly those.
2. **Otherwise find the issue number `N`:** an explicit `#N`, else the current branch's number prefix (`git branch --show-current | sed -nE 's/^([0-9]+)-.*/\1/p'`). With neither a path nor `N`, ask the user which spec to review. Do not guess.
3. **Collect the spec** exactly as `codex-review-code` → Step 2 does: save the issue body to `/tmp/codex-review/issue-<N>/issue-<N>.md`, find the requirement document and the design document it links, by the `cfg.spec.large` patterns.

### 2. Pick what is under review

- **Large tier** (a requirement document exists): review the requirement document and its design document. Pass the issue file too, as context only.
- **Medium tier** (no document): the issue body is the spec; review the issue file. If it has no acceptance criteria at all, tell the user there is no spec to review and stop.

The contracts Codex judges against: `cfg.spec.large.requirementContract` (requirement document), `cfg.spec.large.designContract` (design document), and `cfg.spec.mediumTemplate` (issue-body spec). Leave a `null` one out of the prompt.

### 3. Run Codex (read-only)

Invoke Codex non-interactively with a read-only sandbox so it can read the docs but never modify anything. Pass the present file paths into the prompt (Codex reads them itself).

**Isolate the output per issue** so concurrent reviews never clobber each other: write under `/tmp/codex-review/issue-<N>/` (or `/tmp/codex-review/<doc basename>/` for an explicit doc with no issue):

```bash
OUTDIR="/tmp/codex-review/<issue-N or doc basename>"; mkdir -p "$OUTDIR"
OUT="$OUTDIR/spec-review-$(date +%s).md"  # timestamped so repeat reviews of the same spec don't clobber
LOG="${OUT%.md}.log"                      # full transcript — needed to triage an empty $OUT
```

```bash
perl -e 'alarm shift; exec @ARGV' 600 codex exec -s read-only --color never \
  -c model_reasoning_effort="high" -C "<checkout holding the spec>" -o "$OUT" "$(cat <<'PROMPT'
You are an adversarial reviewer of specification documents. Find ERRORS and weaknesses; do not praise.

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

If a document is genuinely solid, say so briefly rather than inventing issues. Do NOT rewrite the documents.
PROMPT
)" < /dev/null > "$LOG" 2>&1
```

**Large doc set (requirement + design over ~30 KB, or docs citing big source files)?** Use a `900` cap and append the **budget paragraph** from `codex-review-code` → "Capped run triage" to the prompt from the start, naming the riskiest claims to verify first. A 600 s run on a doc set that size reliably dies mid-verification with an empty `$OUT`.

Notes (these matter — they were learned the hard way):
- Replace the first `<INSERT ...>` placeholder with the file paths from steps 1-2, and the second with the contract paths from step 2 that are not `null`. The first takes the file paths (absolute, or repo-relative to `-C`), one per line, marking the issue file `(context only)` on the large tier. Only include files that exist.
- **`< /dev/null` is required.** `codex exec` treats a non-tty stdin as a piped `<stdin>` block and BLOCKS waiting for EOF. Without redirecting stdin from `/dev/null`, the command hangs forever at ~0% CPU. This is the single most common failure mode.
- **Do NOT pipe the command through `tail`/`head`.** Those buffer until the process exits, hiding all progress so a hang looks identical to normal work. Use `-o <file>` to capture the clean final review, and run the command with `run_in_background: true` so you can monitor it.
- **The `perl -e 'alarm shift; exec @ARGV' 600 …` wrapper is mandatory.** macOS has no `timeout`/`gtimeout`, so this perl `alarm` caps a hung `codex exec` (its pending timer survives `exec`; the default `SIGALRM` action kills the process) instead of letting it hang unbounded on the model API. `600`s (10 min) is above the honest multi-minute runtime; lower it (e.g. `420`) for a tiny doc set. The wrapper goes in FRONT of `codex` and keeps everything else — `-s read-only`, `-o "$OUT"`, `-C …`, and the trailing `< /dev/null`. See "Waiting for codex to finish" and "Capped run triage" in the code-review skill for the hang signature and empty-`$OUT` recovery.
- **Model: the default from `~/.codex/config.toml` — do NOT pass `-m`.** Only `-c model_reasoning_effort="high"` is pinned. Hardcoded models go stale (a model the account cannot use fails with `400 … model is not supported`), so the developer's config choice is the source of truth; pass `-m` only when the developer asks for a specific model.
- Keep `-s read-only` — the review must never mutate the repo.
- Do NOT pass `--ignore-user-config` / `--ignore-rules` (see AGENTS.md awareness above).
- The clean final review is written to the `-o` file; read it once the command completes. If it is empty, read `$LOG` and follow `codex-review-code` → "Capped run triage" (setup failure vs network hang vs healthy-but-too-slow — the last one means harvesting partial findings from `$LOG`, then one retry with `900` + the budget paragraph).
- **How to wait for codex（禁止 sleep 轮询）:** follow the authoritative section "Waiting for codex to finish" in this plugin's `codex-review-code` skill (`${CLAUDE_PLUGIN_ROOT}/skills/codex-review-code/SKILL.md`) — that section is the single source of truth for waiting, for the API/network hang signature, and for the capped-empty-`$OUT` recovery; do not improvise polling here.
- This review reads real source to verify the docs against the code, so several minutes is normal — that is work, not a hang. Normal waiting = just let the background task's completion notification arrive; do NOT monitor progress. Only if you concretely suspect a stdin hang (forgot `< /dev/null`) do a ONE-OFF diagnostic: a stdin block sits at ~0% CPU with no new activity in the latest `~/.codex/sessions/**/*.jsonl` and an empty `-o` file, while honest work shows a stream of `exec` blocks in `$LOG`. If hung, stop it by its background task id or exact PID (never `pkill -f` a pattern) and re-run with `< /dev/null`.

### 4. Verify and fix

With `cfg.autonomy.actOnReviewFindings` on, act on the findings automatically, with the discipline of `codex-review-code` Step 6 and `${CLAUDE_PLUGIN_ROOT}/rules/autonomy.md`. Off: do step 1, then present the verified findings and ask which to apply. Auto-apply is not auto-agree:

1. **Verify every finding first**, highest severity first. Open the code/spec it cites and confirm the claim. Classify each as **apply** (the problem is real), **skip** (wrong stack assumption, misread code, legacy/compat reason, YAGNI, or contradicts a decision already settled in the grilling gate, the glossary or an ADR) with a one-line reason, or **residue** (needs a product/business call or a preference with no evidence in the repo). Two more cases are always residue, never a silent fix: a finding that brings real new evidence against a decision already settled (the grilling gate, the glossary, an ADR or an explicit developer choice — state the decision, the evidence, and the options; a finding that merely misreads the decision is a skip), and a finding you **cannot verify** from the repo (needs production data, a device, the cloud environment… — say exactly what blocked verification).
2. **Apply the real ones** to whichever document the problem lives in, and every document it propagates to (a changed acceptance criterion usually touches the design's verification notes too). A requirement document keeps to its contract (stable IDs: amend rather than renumber). An issue-body spec is edited on GitHub: edit `issue-<N>.md`, then `gh issue edit <N> --repo "<cfg.repo.slug>" --body-file <file without its added "# #N title" line>`. Use Codex's suggested fix as a starting point, not verbatim.
3. **Re-check consistency** after editing: re-read the touched sections across the documents so a fix in one didn't contradict another, and re-verify any earlier finding a fix invalidated. Do not launch a second Codex run automatically.
4. **If the spec was already committed on the branch**, the fixes are ordinary working-tree edits: they go into the branch through the project's ship skill (`cfg.ship.skill`), never a commit from this skill.
5. **Report, without pausing in between:** what was fixed (finding → doc/section), what was skipped and why, and — batched in ONE list at the end — the residue that genuinely needs the developer's decision. Only that residue waits on the user; everything else is already done.

Never commit from this skill.
