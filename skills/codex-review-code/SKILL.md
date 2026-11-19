---
name: codex-review-code
description: Use Codex (codex CLI) as an independent senior code reviewer over a diff — the current branch's changes, a worktree's branch, a specific commit, or uncommitted edits. Pulls requirements from the issue of the current `<n>-*` branch and its linked requirement document (or an explicit issue number or doc path) so Codex reviews against intent, not just style. Works on the local checkout or any git worktree. Read-only: nothing is written, staged, or committed; findings are printed for you to evaluate. Use after finishing a feature/task, before merge, or when you want a second pair of eyes.
---

# Codex Code Review

Run a Codex review over a code **diff** and surface issues before they cascade. Codex is the reviewer engine (replacing a reviewer subagent); you (Claude) only craft the context, run it read-only, then relay and critically evaluate the findings.

**Core principle:** Review early, review often. Give the reviewer crafted context (what was built + the requirements + the exact diff range) — never your session history. Keep it read-only.

The reviewer's output is a set of **suggestions to evaluate, not orders to follow**. When you relay findings, apply technical rigor: verify against the codebase, push back with reasoning when a finding is wrong, and do not perform agreement — no "you're absolutely right", no thanks; state what was fixed or why it was skipped. Step 6 has the full handling rules.

## Prerequisites

- `codex` CLI installed (`which codex`). If missing, tell the user to install it and stop.
- Default working dir is the current checkout's root (`git rev-parse --show-toplevel`); for a worktree target, Codex runs with `-C <worktree>`.
- Project facts come from `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" config`; `cfg.<key>` below means a key of its output. A `null` key means the project does not have that thing: skip what depends on it, never guess. The caps (`600` / `900` seconds here) and the effort (`high`) written below are the defaults of `cfg.reviewers.codex.timeoutSeconds`, `largeTimeoutSeconds` and `reasoningEffort`: use the configured values.

## AGENTS.md awareness

`codex exec` auto-loads `AGENTS.md` (`~/.codex/AGENTS.md` + the repo's `./AGENTS.md`), so the repo's facts and hard constraints are in scope even non-interactively.

- Keep `-C` pointed at the checkout being reviewed so that checkout's `AGENTS.md` (and any nested `AGENTS.md` it names) is what Codex reads.
- Do NOT pass `--ignore-user-config` / `--ignore-rules` — they cut Codex off from AGENTS.md.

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
- **PR number given** → fetch and check it out into a dedicated worktree, then review with `--base`:
  ```bash
  git fetch origin pull/<N>/head:pr-<N>
  git worktree add "<cfg.repo.mainCheckout>/<cfg.task.worktreeDir>/pr-<N>" pr-<N>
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
3. **Save the issue body to a file** Codex can read (the read-only sandbox has no `gh`):
   ```bash
   OUTDIR="/tmp/codex-review/issue-$N"; mkdir -p "$OUTDIR"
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

Build two things to inject into the Codex prompt:

- **DESCRIPTION** — a brief summary of what was built. Take it from the user's message, the issue, or the commit messages in range (`git -C <DIR> log --oneline <base>..HEAD`).
- **REQUIREMENTS** — the paths from Step 2 (Codex reads them itself; repo-relative paths resolve with `-C <DIR>`), or inline requirements when Step 2 found none.

### 4. Determine the diff scope (expressed IN the prompt, not via a CLI flag)

**Why not `codex ... review --uncommitted`:** the `review` subcommand's scope flags (`--uncommitted` / `--base` / `--commit`) are **mutually exclusive with a custom PROMPT** (`error: the argument '--uncommitted' cannot be used with '[PROMPT]'`). Since this skill's whole point is injecting crafted context (DESCRIPTION + REQUIREMENTS), we do NOT use the `review` subcommand. Instead we use plain `codex exec "<prompt>"` and tell Codex *in the prompt* exactly which diff to inspect (it runs `git diff` itself). Bonus: this lets one pass cover committed branch work **and** uncommitted edits together — impossible with the single-mode `review` flags.

Decide the scope phrasing to drop into the prompt's **"Git scope to review"** section, based on where the work lives (check `git -C <DIR> rev-list --count <base>..HEAD` and `git -C <DIR> status --porcelain`):

| Situation | Scope instruction to put in the prompt |
|---|---|
| Uncommitted work only (branch 0 ahead of base) | "Review the uncommitted working-tree changes: `git status --porcelain`, `git diff`, and read untracked new files." |
| Committed on a feature branch, clean tree | "Review the branch delta vs base: `git diff <base>...HEAD`." |
| Both committed branch work AND uncommitted edits | "Review both `git diff <base>...HEAD` AND the uncommitted working-tree changes (`git diff` + untracked)." (one pass) |
| A specific commit | "Review the changes introduced by commit `<sha>`: `git show <sha>`." |
| A PR worktree (Step 1) | "Review the branch delta vs base: `git diff <base>...HEAD`." |

Resolve `<base>` once: `git symbolic-ref refs/remotes/origin/HEAD | sed 's@^refs/remotes/origin/@@'` (falls back to `main`).

### 5. Run Codex (read-only)

The reviewer rubric lives in the companion template [code-reviewer.md](code-reviewer.md). Read it, fill its placeholders, and pass the whole thing as the prompt to plain `codex exec` (NOT the `review` subcommand). Fill:
- `{GIT_SCOPE}` — the scope instruction chosen in Step 4.
- `{DESCRIPTION}` — the summary from Step 3.
- `{REQUIREMENTS}` — the paths from Step 2 (one per line) or inline requirements.
- `{TEST_COMMANDS}` — the `command` of each `cfg.tests.targeted` entry, each in backticks, comma-separated, so Codex writes its checks in the project's own runner; with none configured, write `the project's command for running one test`.

**Static review only — no builds/tests.** The template instructs Codex to review by reading files + read-only git, and explicitly forbids running the project's build, test or package-manager commands, or any compile/write command. Codex must judge test adequacy by reading the tests and trust the implementer's reported build/test results. `-s read-only` already blocks the writes such commands need, so running them only wastes time; the ban in the prompt stops Codex from attempting them at all. The implementer is responsible for running the build/suite before this review — do not offload that to Codex here.

**Codex writes a check for every finding; you run it (added 2026-11-19, from pstack's `interrogate`).** The template's "Every finding carries a check" section makes each Critical and Important issue carry one of: a command or a test of at most 25 lines with the predicted and the required output (a behaviour bug), an acceptance-criterion id plus a read-only command that shows the gap (a missing requirement), or the `file:line` of the written rule it breaks. Findings with no check land under "Unproven", and style opinions no written rule backs are left out. Codex stays static: it predicts the output, and Step 6 runs the check. Why: before this, each finding was a paragraph of prose that had to be re-derived from the code before it could be trusted, and that verification was where the review's time went.

**Three non-negotiable invocation rules (each learned the hard way):**
- **Always redirect stdin: `< /dev/null`.** With a non-tty stdin Codex treats it as a pipe and blocks waiting for EOF — the process hangs indefinitely (looked like a 13-minute freeze). Unrelated to how much repo it crawls; without `< /dev/null` it just never starts.
- **Never capture with `| tail` / `| head`.** Pipe buffering only flushes on exit, so "hung" and "running fine" are indistinguishable. Use `-o <file>` for the clean final result, and run in the background so it's monitorable and interruptible.
- **An empty `$OUT` after exit 0 is never a pass.** Read `$LOG` and follow "Capped run triage" below.

**Isolate the output per issue** so concurrent reviews never clobber each other: write under `/tmp/codex-review/issue-<N>/` (Step 2's `OUTDIR`), or `/tmp/codex-review/<branch>/` when there is no issue:

```bash
OUTDIR="/tmp/codex-review/<issue-N or branch>"; mkdir -p "$OUTDIR"
OUT="$OUTDIR/code-review-$(date +%s).md"; LOG="${OUT%.md}.log"
perl -e 'alarm shift; exec @ARGV' 600 codex exec -s read-only --color never \
  -c model_reasoning_effort="high" -o "$OUT" -C "<DIR>" "$(cat <<'PROMPT'
<contents of code-reviewer.md with {GIT_SCOPE}, {DESCRIPTION}, {REQUIREMENTS} filled in>
PROMPT
)" < /dev/null > "$LOG" 2>&1
```

Run this in the **background**, then read `$OUT` when it finishes. Do NOT pipe its stdout through `tail`/`head`; `$LOG` keeps the full transcript (tool calls, hook lines, errors) — it is what tells a slow run from a hung or rejected one when `$OUT` is empty.

**Large diff (roughly 40+ files or 2k+ inserted lines)?** Launch with a `900` cap and the **budget paragraph** (see "Capped run triage" below) appended to the prompt from the start, rather than burning a 600 s run first.

**Hard timeout wrapper (`perl -e 'alarm shift; exec @ARGV' 600 …`) is mandatory.** macOS has no `timeout`/`gtimeout` binary, so we use a perl `alarm`: the pending timer survives `exec`, and the default `SIGALRM` action terminates the process. This caps a hung `codex exec` (see "Waiting for codex to finish" → hang signature) so it can never burn unbounded wall-clock. `600` (10 min) sits comfortably above the ~7-min honest runtime; lower it (e.g. `420`) for a small diff. The wrapper goes in FRONT of `codex` and changes nothing else — `-s read-only`, `-c model_reasoning_effort="high"`, `-o "$OUT"`, `-C "<DIR>"`, and the trailing `< /dev/null` all stay.

**Model: the default from `~/.codex/config.toml` — do NOT pass `-m`.** Only the reasoning effort is pinned (`-c model_reasoning_effort="high"`). A hardcoded model goes stale (a pinned model that the account cannot use fails the run with `400 … model is not supported when using Codex with a ChatGPT account`), so the developer's config choice is the source of truth. Pass `-m` only when the developer asks for a specific model.

### Waiting for codex to finish (authoritative — referenced by codex-review-prd)

This section is the single source of truth for how to wait on a running codex review. Transcript audits found ~20 sessions burning errors on this exact step.

1. **禁止 sleep 轮询 / NEVER foreground-poll with `sleep N && <check>`.** The harness blocks `sleep` followed by another command (`Blocked: sleep 30 followed by: …`). Every variant is blocked: `sleep && cat $OUT`, `sleep && ls ~/.codex/sessions/**`, `sleep && kill -0 $(pgrep …)`.
2. **The correct wait is: no wait at all.** Launch `codex exec … -o "$OUT"` with `run_in_background: true` and simply continue (or end the turn). The harness delivers a completion notification when the process exits — that notification is your signal to Read `$OUT`. To peek at interim progress, do a **single one-shot Read** of the background task's output file; do not loop.
3. **Monitor is NOT for this.** Monitor is only for *streaming* watches where every event needs its own notification (e.g. `tail -f | grep --line-buffered ERROR`). A single "codex finished" signal is exactly what `run_in_background` already provides. If you ever do need Monitor, its real signature (verified 2026-07-04) requires `description`, `timeout_ms`, and `persistent`; the only content params are `command` or `ws`. Parameters like `until`, `timeout`, `comparison`, `shellId`, `wait`, `behavior`, `target` **do not exist** — do not guess them.

Notes:
- Replace `<DIR>` with the resolved checkout from Step 1.
- Keep `-s read-only` — the review must never mutate the repo, index, HEAD, or branch.
- The substantive review is in `$OUT` (`-o` writes the agent's last message). If `$OUT` is empty, follow "Capped run triage" below — do not report "no issues".

#### The API/network hang (distinct from the stdin hang) + recovery

There is a second hang, unrelated to `< /dev/null`. It has bitten for real: one run sat stuck for **58 minutes** (a comparable honest run finished in ~6.7 min) before it had to be killed by hand.

- **Hang signature.** The `codex exec` child (the real binary, not the zsh wrapper) is in `S` state (interruptible sleep, blocked on the model API / network) at **~0% CPU**, **no** new `~/.codex/sessions/**/*.jsonl` session file is ever created, and `$OUT` stays **empty** — persisting well past the ~7-min normal runtime. (Contrast the stdin hang from Step 5: that one is when `< /dev/null` was forgotten. This one has `< /dev/null` in place and still stalls, on the network rather than on stdin.)
- **Why the perl-alarm cap fixes it.** With the `perl -e 'alarm shift; exec @ARGV' 600 …` wrapper from Step 5, the process **self-terminates at the cap** instead of hanging unbounded. A capped run that dies leaving an **empty `$OUT` is never a clean "no issues"** — never read it as a pass. But it is not necessarily a hang either; triage it first.

#### Capped run triage (empty `$OUT`) — read `$LOG` before deciding

An empty `$OUT` has three different causes. Read `$LOG` (one Read, no polling) and classify:

| `$LOG` shows | Meaning | Action |
|---|---|---|
| A hook error (`UserPromptSubmit Blocked`), or an HTTP 400 / auth / "requires a newer version of Codex" before any work | Setup failure, not the review | Fix the cause (a stale project hook in `.codex/hooks.json`; upgrade the standalone codex package — changing the model does not help), then retry once |
| Banner, then silence: no `exec` blocks, no narrative, no new `~/.codex/sessions/**/*.jsonl` | The API/network hang above | Retry ONCE; if it hangs again proceed without codex and say so |
| Real `exec` blocks reading the diff / specs / docs, possibly `codex` narrative paragraphs | **Healthy but too slow** — it hit the cap while working (seen on a 63-file diff at 600 s, and on 40 KB planning docs) | Harvest partial findings: `rg -n '^codex$' "$LOG"` locates the narrative blocks; verify each lead yourself (they have been real bugs). Then retry ONCE with a `900` cap **and the budget paragraph** below |

**Budget paragraph** (append to the prompt for the retry, or from the start on a large diff/doc set — this, not a longer cap alone, is what got a 40 KB doc review to finish with ten findings in ~9 min):

> You have a hard wall-clock budget of about 15 minutes; the process is killed at the limit and anything not written is lost. Verify the highest-risk areas first: <name 2–4 riskiest files/claims>. By the 9-minute mark, STOP investigating and WRITE your findings; list anything you could not verify under "Unverified" instead of continuing to read.

- **Recovery mechanics.** Stop any lingering wrapper/child first, by the background task's id or its exact PID (never `pkill -f` on the prompt text: another session may be running the same reviewer). Never retry more than once. If the retry also produces nothing usable, **proceed WITHOUT the codex review and say so explicitly** — and report any harvested partial findings as partial. Never silently report "no issues found" when the reviewer never produced output.

This changes nothing above: still NEVER foreground-poll with `sleep N && …`, still rely on the background completion notification, still a single one-shot Read to peek at `$OUT`.

### 6. Relay and evaluate (technical rigor, not performative agreement)

- Present Codex's findings grouped by severity, leading with Critical/Important, plus its merge verdict.
- **Run each finding's check before anything else.** The check is how a finding is verified; reading the code around it comes second.
  - **Behaviour check** (a command or a test): run exactly that one command. A new test goes into the file Codex named, in the worktree. It fails the way Codex predicted → the finding is real: fix it, and keep the test as the regression test (name the acceptance criterion in its title when it proves one). It passes, or fails for another reason → read the check once; if it is plainly broken (wrong path, wrong fixture, a placeholder), repair it once and re-run. Still not reproducing → **skip**, with the reason "check did not reproduce" and the output.
  - **Missing-requirement check**: run the read-only command and read the named criterion. The gap is there → fix. The behaviour exists elsewhere → skip, naming where.
  - **Written-rule check**: open the cited `file:line`. The rule says what Codex claims and applies to this code → fix. Otherwise skip.
  - **A Critical or Important finding with no check** (Codex ignored the template): treat it as Unproven.
  - **"Unproven" lines**: read each once. Act only when you can write the check yourself in a few minutes and it fails; otherwise list the line in the final report as "not acted on: unproven", never as a fix.
  - Running one named test to verify a finding does not break the one-test-run-per-change rule in `${CLAUDE_PLUGIN_ROOT}/rules/pace.md`: that rule is about the change's own test run, which still happens once, after the last fix.
- Add your own technical take: which findings you agree with, which are noise. A check that reproduces does not settle whether the behaviour is wrong for this codebase — push back with reasoning when Codex is wrong (wrong stack assumption, legacy/compat reason, YAGNI on unused code, missing context).
- **Whether to act without asking is `cfg.autonomy.actOnReviewFindings`** (`${CLAUDE_PLUGIN_ROOT}/rules/autonomy.md`). On: verify each claim against the codebase, fix the ones that hold, skip the wrong ones (wrong stack assumption, legacy/compat reason, YAGNI) and say why; a finding that is right about the **spec** also gets fixed in the issue body or the requirement/design document. Off, or an ad-hoc review the user asked only to see: present the verified findings with your recommendation for each, and ask which to address.
- **Classify every finding** after verifying it: **fix** (real problem), **skip** (wrong for this codebase — one-line reason), or **residue** (waits for the developer, batched into ONE list in the final report). Two kinds of finding are always residue, never a silent fix:
  - **It contradicts a settled decision** — an ADR (`cfg.docs.adrDir`), a glossary term (`cfg.docs.glossary`), a decision recorded in the issue, requirement document or design document, or an explicit choice the developer made. Codex cannot see why those were decided, so auto-fixing would quietly undo them. If the finding merely misreads the decision, it is a skip; if it brings real new evidence that the decision is wrong, it is residue — state the decision, the evidence, and the options.
  - **You cannot verify it** from the repo and what you can run (needs production data, a real device, the cloud environment, a load profile…). Say exactly what blocked verification; do not guess-fix it.
- **Fix order:** blocking issues first (broken behavior, security, data loss), then simple fixes (typos, imports, naming), then complex ones (refactors, logic changes). Test each fix as it lands (the affected tests or build), and after the last one re-run the build plus every affected suite to catch regressions between fixes. Then report, without pausing.
- **Rule on every "Declined to judge" line** — Codex set those aside as out of scope, and nothing gets dropped silently. For each: if a reasonable user would expect that behavior (or the requirements actually cover it), treat it as a finding and handle it like the rest; otherwise state in one line why it stays out of scope. An empty or missing section is fine only if Codex wrote "None".
- Fixes happen one item at a time, verified each, through the normal flow — this skill itself stays read-only.
