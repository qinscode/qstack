---
name: peer-review-code
description: Run an independent multi-model peer code review over a diff — the current branch's changes, a worktree's branch, a specific commit, or uncommitted edits — using configurable external reviewer CLIs (Codex, Antigravity `agy`, Claude Code `claude`, or multiple models in parallel). Default reviewer(s) come from `cfg.reviewers.default` (overridable in `.claude/qstack.local.json`, `~/.claude/qstack.json`, or per invocation, e.g. "用 antigravity review", "用 claude review", "用 codex 和 claude 一起 review", "多模型 review"). Pulls requirements from the `<n>-*` issue and its linked requirement document so reviewers check against intent, not just style. Read-only: nothing is written, staged, or committed. Use after finishing a feature/task, before merge, or whenever you want an independent second (or multi-model) opinion.
---

# Peer Code Review (Multi-Model)

Run one or more independent external model reviewers (`codex`, `antigravity`, `claude`, or several in parallel) over a code **diff** and surface issues before they cascade. You craft the context, launch the selected reviewer(s) read-only in the background, then verify every finding's check and reconcile reports before acting.

**Core principle:** Review early, review often. Give every reviewer identical crafted context (what was built + the requirements + the exact diff range) — never your session history. Keep the repo untouched.

The reviewers' output is a set of **suggestions to evaluate, not orders to follow**. When you relay findings, apply technical rigor: verify against the codebase, push back with reasoning when a finding is wrong, and do not perform agreement — no "you're absolutely right", no thanks; state what was fixed or why it was skipped. Step 6 has the full handling rules.

## Prerequisites & Configuration

- Project facts come from `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" config autonomy.actOnReviewFindings docs.adrDir docs.glossary merge.requireEvidence repo reviewers spec.large task.branchPattern tests.targeted worktree.dir`; `cfg.<key>` below means a key of its output. A `null` key means the project does not have that thing: skip what depends on it, never guess.
- Reviewer selection, models, timeouts, and CLI availability come from `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" reviewers [--select ...] [--host-runtime ...] [--large] --json`.
  - Default reviewers: `cfg.reviewers.enabled` defaults to `true` (toggle anytime with `qstack reviewers disable` / `qstack reviewers enable` or `"reviewers": {"enabled": false}` without losing saved priority). `cfg.reviewers.default` defaults to `["auto"]`, which automatically detects the active host runtime (`claude`, `antigravity`, `codex`), skips matching same-vendor backends, and picks the highest-priority enabled and installed reviewer CLI from `cfg.reviewers.priorityByRuntime.<runtime>` (or `cfg.reviewers.priority`), falling back automatically if a candidate is disabled or unavailable. Developers can customize priority, availability (`enabled`), or fixed reviewers anytime with `qstack reviewers setup`.
  - Default per-backend models: `cfg.reviewers.codex.model`, `cfg.reviewers.antigravity.model`, and `cfg.reviewers.claude.model` (all default to `null` = inherit each CLI's own default model; override in config or inline via `<backend>:<model>`, e.g. `antigravity:Claude Opus 5.5 (High)`, `claude:opus`).
- Full backend invocation, waiting, clean-tree, and capped-run triage rules live in [backends.md](backends.md) — read it before launching.

## Process

### 1. Resolve the target checkout

Decide which checkout's diff to review (the user may pass a path, an issue number, a PR/commit, or nothing):

- **No target given → local checkout.** Use cwd (the current branch). This is the default.
- **Explicit worktree path given** → use that path as `<DIR>`. Verify it is a worktree: `git -C <DIR> rev-parse --show-toplevel`.
- **Issue number given** → map it to a worktree. Issue branches follow `cfg.task.branchPattern` (default `<n>-<slug>`); list them:
  ```bash
  git worktree list --porcelain | awk '/^worktree /{p=$2} /^branch /{print p"\t"$2}'
  ```
  Use the worktree whose branch starts with `<n>-`. If none matches, ask the user — do not guess.
- **PR number given** → fetch and check it out into a dedicated worktree, then review against base:
  ```bash
  git fetch origin pull/<N>/head:pr-<N>
  git worktree add "<cfg.repo.mainCheckout>/<cfg.worktree.dir>/pr-<N>" pr-<N>
  ```

Record the resolved `<DIR>` (absolute path). For the local checkout `<DIR>` is the repo root.

### 2. Resolve the requirements

Requirements come from GitHub and the repo, never from session history. In order:

1. **Explicit doc path(s) given** (a requirement document, a design document, an issue file) → use exactly those.
2. **Otherwise find the issue number `N`:** an explicit `#N` from the user, else the current branch's number prefix:
   ```bash
   N=$(git -C "<DIR>" branch --show-current | sed -nE 's/^([0-9]+)-.*/\1/p')
   ```
   With no `N` (e.g. on `main` or a `<type>/<slug>` branch), fall back to the user's stated requirements inline, or ask. Never invent requirements.
3. **Save the issue body to a file** every reviewer can read (sandboxed reviewers have no `gh` network access):
   ```bash
   OUTDIR="/tmp/peer-review/issue-$N"; mkdir -p "$OUTDIR"
   gh issue view "$N" --repo "<cfg.repo.slug>" --json number,title,body \
     -q '"# #\(.number) \(.title)\n\n\(.body)"' > "$OUTDIR/issue-$N.md"
   ```
4. **Find the linked requirement document** (large tier; skip when `cfg.spec.large.requirementDir` is `null`): its title matches `cfg.spec.large.titlePattern`, or a line in it matches `cfg.spec.large.issueLinePattern` (in both, `<issue>` stands for `N`). The issue body may also link it. With the default patterns:
   ```bash
   rg -l -e "^# (REQ|BUG)-$N\b" -e "^\*\*Issue:\*\* #$N\b" "<DIR>/<cfg.spec.large.requirementDir>"
   ```
   Add the design document its `cfg.spec.large.designLinePrefix` header line (default `**Design:**`) links to, if any.

The REQUIREMENTS list is the issue file plus any requirement/design document found, one path per line. A medium-tier issue has no document: the issue body is the whole spec.

### 3. Gather the review context (the crafted part)

Build two things to inject into the shared reviewer prompt:

- **DESCRIPTION** — a brief summary of what was built. Take it from the user's message, the issue, or the commit messages in range (`git -C <DIR> log --oneline <base>..HEAD`).
- **REQUIREMENTS** — the paths from Step 2 (each reviewer reads them itself; repo-relative paths resolve from `<DIR>`, and `$OUTDIR` is readable by both `codex` and `agy --add-dir "$OUTDIR"`), or inline requirements when Step 2 found none.

### 4. Determine the diff scope (expressed IN the prompt)

Express the git scope inside the prompt rather than via a backend-specific CLI flag so every backend reviews the exact same delta (including committed branch work **and** uncommitted edits in one pass). Check `git -C <DIR> rev-list --count <base>..HEAD` and `git -C <DIR> status --porcelain`:

| Situation | Scope instruction to put in the prompt |
|---|---|
| Uncommitted work only (branch 0 ahead of base) | "Review the uncommitted working-tree changes: `git status --porcelain`, `git diff`, and read untracked new files." |
| Committed on a feature branch, clean tree | "Review the branch delta vs base: `git diff <base>...HEAD`." |
| Both committed branch work AND uncommitted edits | "Review both `git diff <base>...HEAD` AND the uncommitted working-tree changes (`git diff` + untracked)." (one pass) |
| A specific commit | "Review the changes introduced by commit `<sha>`: `git show <sha>`." |
| A PR worktree (Step 1) | "Review the branch delta vs base: `git diff <base>...HEAD`." |

Resolve `<base>` once: `git symbolic-ref refs/remotes/origin/HEAD | sed 's@^refs/remotes/origin/@@'` (falls back to `main`).

### 5. Resolve reviewers and launch (read-only, background)

1. **Resolve active reviewers** via `qstack reviewers`:
   - Pass `--large` when the diff is large (roughly 40+ files or 2k+ inserted lines).
   - Pass `--select "<specs>"` when the user specified reviewer(s) or model(s) in their prompt (e.g. `--select "auto"`, `--select "antigravity"`, `--select "claude"`, `--select "claude,antigravity"`, `--select "antigravity:Claude Opus 5.5 (High),codex"`). Omit `--select` to let `auto` (or the user's configured `cfg.reviewers.default`) resolve automatically.
   - **Guide unconfigured or blocked users:** if `configured` is `false` in `qstack reviewers --json` (first run with package defaults), or if `qstack reviewers` exits non-zero (e.g. no eligible cross-vendor CLI enabled/installed), show which backends in `availableBackends` are installed vs disabled/missing, and either guide the user to run `qstack reviewers setup` (interactive) or offer to save their preferred priority & enabled CLIs for them using `qstack reviewers setup --yes ...`. If it exited non-zero, stop without pretending a review ran; if `configured` is `false` and an eligible cross-vendor reviewer WAS found cleanly, proceed with the review and mention the setup tip in one line.
   - If `qstack reviewers` returns an empty `reviewers` list with exit `0` (`reviewers.enabled: false` or `reviewers.default: []`), report that external peer review is disabled by configuration and stop.
2. **Build the shared prompt** from [code-reviewer.md](code-reviewer.md), filling `{GIT_SCOPE}`, `{DESCRIPTION}`, `{REQUIREMENTS}`, and `{TEST_COMMANDS}` (the `command` of each `cfg.tests.targeted` entry in backticks, comma-separated; or `the project's command for running one test`). For a large diff, append the budget paragraph from [backends.md](backends.md) → Section 6. Write the result once to `$PROMPT_FILE` under `$OUTDIR` (`/tmp/peer-review/issue-<N>/` or `/tmp/peer-review/<branch>/`).
3. **Static review + check-per-finding discipline:** Every reviewer stays strictly static (no builds, tests, or edits) and attaches a verifiable check to every Critical and Important issue (behaviour check, missing-requirement command, or `file:line` written-rule violation). Findings without a check land under "Unproven".
4. **Pre-run tree snapshot (required whenever any selected reviewer has `readOnlySandbox: false`, i.e. `antigravity` or `claude`):** capture `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" tree-snapshot "$DIR" > "$OUTDIR/tree-before-$TS.txt"` before launching.
5. **Launch every selected reviewer in parallel in the background** using the exact per-backend command from [backends.md](backends.md) → Section 4 (`codex`, `antigravity`, or `claude`), each with its own `$OUT` and `$LOG`. Follow [backends.md](backends.md) → Section 5 (never `sleep`-poll; wait for background completion notifications) and Section 6 (capped-run triage if any `$OUT` is empty).
6. **Post-run tree verification:** once all reviewers finish, if any reviewer had `readOnlySandbox: false`, run `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" tree-snapshot "$DIR" > "$OUTDIR/tree-after-$TS.txt" && diff -u "$OUTDIR/tree-before-$TS.txt" "$OUTDIR/tree-after-$TS.txt"`. If a reviewer accidentally modified or created any file, show the diff and revert the leftovers immediately before Step 6.

### 6. Relay, reconcile, and evaluate (technical rigor, not performative agreement)

- **When ≥2 reviewers ran (multi-model synthesis):**
  1. Start with a compact per-reviewer verdict table (`Reviewer | Model | Verdict | Critical | Important | Minor | Notes`).
  2. Merge and deduplicate findings that point to the same root cause/location, tagging each finding with its source(s) (e.g. `[codex, antigravity]`, `[codex]`, `[antigravity]`):
     - **Consensus** (≥2 reviewers flagged it) — highest signal; verify first.
     - **Single-reviewer** — still verify its check; different model families catch different bug classes.
     - **Disagreement** (reviewers contradict each other) — verify against the code/tests to settle which (if either) holds.
- **When 1 reviewer ran:** present its findings grouped by severity, leading with Critical/Important, plus its merge verdict and which backend/model produced it.
- **Run each finding's check before anything else.** The check is how a finding is verified; reading the code around it comes second.
  - **Behaviour check** (a command or a test): run exactly that one command. A new test goes into the file the reviewer named, in the worktree. It fails as predicted → real finding: fix it, and keep the test as the regression test (name the acceptance criterion in its title when it proves one). It passes, or fails for another reason → read the check once; if plainly broken (wrong path, wrong fixture, placeholder), repair it once and re-run. Still not reproducing → **skip**, with reason "check did not reproduce" and the output.
  - **Missing-requirement check**: run the read-only command and read the named criterion. The gap is there → fix. The behaviour exists elsewhere → skip, naming where.
  - **Written-rule check**: open the cited `file:line`. The rule says what the reviewer claims and applies to this code → fix. Otherwise skip.
  - **A Critical or Important finding with no check**: treat it as Unproven.
  - **"Unproven" lines**: read each once. Act only when you can write the check yourself in a few minutes and it fails; otherwise list the line in the final report as "not acted on: unproven", never as a fix.
  - Running one named test to verify a finding does not break the one-test-run-per-change rule in `${CLAUDE_PLUGIN_ROOT}/rules/pace.md`: that rule is about the change's own test run, which still happens once, after the last fix.
- Add your own technical take: which findings you agree with, which are noise. A check that reproduces does not settle whether the behaviour is wrong for this codebase — push back with reasoning when a reviewer is wrong (wrong stack assumption, legacy/compat reason, YAGNI on unused code, missing context).
- **Whether to act without asking is `cfg.autonomy.actOnReviewFindings`** (`${CLAUDE_PLUGIN_ROOT}/rules/autonomy.md`). On: verify each claim against the codebase, fix the ones that hold, skip the wrong ones with a one-line reason; a finding that is right about the **spec** also gets fixed in the issue body or the requirement/design document. Off, or an ad-hoc review the user asked only to see: present the verified findings with your recommendation for each, and ask which to address.
- **Classify every finding** after verifying it: **fix** (real problem), **skip** (wrong for this codebase — one-line reason), or **residue** (waits for the developer, batched into ONE list in the final report). Two kinds of finding are always residue, never a silent fix:
  - **It contradicts a settled decision** — an ADR (`cfg.docs.adrDir`), a glossary term (`cfg.docs.glossary`), a decision recorded in the issue, requirement document or design document, or an explicit choice the developer made. If the finding merely misreads the decision, it is a skip; if it brings real new evidence that the decision is wrong, it is residue — state the decision, the evidence, and the options.
  - **You cannot verify it** from the repo and what you can run (needs production data, a real device, the cloud environment, a load profile…). Say exactly what blocked verification; do not guess-fix it.
- **Fix order:** blocking issues first (broken behavior, security, data loss), then simple fixes (typos, imports, naming), then complex ones (refactors, logic changes). Test each fix as it lands (the affected tests or build), and after the last one re-run the build plus every affected suite once to catch regressions between fixes. Then report, without pausing.
- **Record SHA-bound evidence** once findings are verified (and after any final fix commits so `HEAD` matches what will be pushed): run `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" evidence record --kind review --backend "<comma-separated-backends>" --summary "<verdict and finding disposition>"` (pass `--status fail` if unresolved blockers remain). When `cfg.merge.requireEvidence` includes `review`, `qstack merge-watch` verifies an up-to-date `pass` entry matches the PR's head SHA before merging.
- **Rule on every "Declined to judge" line** across all reviewers — nothing gets dropped silently. For each: if a reasonable user would expect that behavior (or the requirements actually cover it), treat it as a finding and handle it like the rest; otherwise state in one line why it stays out of scope.
- Fixes happen one item at a time, verified each, through the normal flow — this skill itself stays read-only.
