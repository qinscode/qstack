---
name: codex-debug
description: Dispatch Codex (codex CLI) in the BACKGROUND as an independent debugging engineer to hunt down a bug's root cause — optionally fanning out the same investigation to multiple models in parallel and comparing their diagnoses. Accepts any symptom shape — an error message/stack trace, a failing test or CI job, or a "X should do Y but does Z" behavior description. Codex runs in a workspace-write sandbox so it CAN execute the failing test/build/repro to confirm hypotheses, but it must NOT deliver a fix: it reports reproduction status, root cause (file:line + evidence), and a fix recommendation for you to evaluate. Runs in the issue's worktree or a disposable detached worktree — never runs workspace-write against the shared main checkout. Use when the user says "用 codex debug", "让 codex 查这个 bug", "codex debug this", "用不同模型诊断", or wants an independent second (or third) opinion on a stubborn bug. NOT for code review (use peer-review-code) and NOT a replacement for your own quick diagnosis of trivial errors.
---

# Codex Debug

Dispatch Codex to independently investigate a bug and return a root-cause report. Codex is the debugger engine; you (Claude) craft the context (symptom + repro + scope hints), launch it **in the background**, keep working the foreground, then critically evaluate the report(s) when they land.

**Core principles:**
- **Root cause before fixes.** The prompt template encodes the systematic-debugging discipline (investigate → compare patterns → hypothesize → verify with evidence). Codex may run the failing test, build, or repro inside its sandbox, but the deliverable is a *diagnosis*, not a patch.
- **Background always.** `codex exec` runs as a background task. Never block the turn waiting for it; the completion notification is the signal. The user can keep talking to you (or you can keep working) while Codex digs.
- **Independent opinions.** One run by default; when the user wants "不同模型" or the bug has resisted a first diagnosis, fan the SAME prompt out to multiple models in parallel and reconcile the reports.

## Skill contents

- [debugger.md](debugger.md) — the prompt template passed to `codex exec` (fill placeholders, drop empty sections).
- `references/` — supporting technique material copied from superpowers' systematic-debugging skill. The template already tells Codex to read these by absolute path when relevant; you (Claude) can also consult them when evaluating reports:
  - `systematic-debugging.md` — the full four-phase methodology the template distills.
  - `root-cause-tracing.md` — backward tracing for errors that surface deep in the stack.
  - `condition-based-waiting.md` (+ `condition-based-waiting-example.ts`) — flaky/timing-test diagnosis.
  - `defense-in-depth.md` — layered validation (fix-recommendation context).
  - `find-polluter.sh` — test-pollution bisection script (written for `npm test`; adapt the runner line before use).

## Prerequisites

- Resolve backend availability, model, timeout, and reasoning effort via `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" reviewers --select codex --large --json`. Codex (`-s workspace-write`) is the default live-repro debugger; for read-only multi-vendor second opinions (no test/build edits needed), resolve additional backends via `--select codex,claude` or `antigravity` and invoke per [../peer-review-code/backends.md](../peer-review-code/backends.md).
- Default target checkout is cwd (`git rev-parse --show-toplevel`); for a worktree target, Codex runs with `-C <worktree>`. Never run `-s workspace-write` against `cfg.repo.mainCheckout` (isolate writable runs in an existing or disposable worktree per Step 1 / Step 3).
- Project facts come from `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" config repo.mainCheckout shared.rules tests.targeted worktree.dir worktree.installCommand worktree.localFilesScript`; `cfg.<key>` below means a key of its output. A `null` key means the project does not have that thing: skip what depends on it, never guess. The debug cap is `1800`s (or `max(1800, resolved.timeoutSeconds)` from `qstack reviewers --large`).

## AGENTS.md + worktree awareness (debug often runs IN a worktree)

`codex exec` auto-loads `AGENTS.md`. Keep `-C` on the checkout being debugged; do NOT pass `--ignore-user-config` / `--ignore-rules`.

Issue work happens in worktrees on `<n>-<slug>` branches, so **assume the bug may live in a worktree, not the main checkout**.

## Process

### 1. Resolve the target checkout

Same resolution rules as `peer-review-code` Step 1, plus main-checkout isolation:

- No target given → cwd. **But** if the bug belongs to an issue with a `<n>-*` worktree, prefer that worktree — that's where the buggy code usually is. Confirm with the user if ambiguous.
- Explicit worktree path → verify with `git -C <DIR> rev-parse --show-toplevel`.
- Issue number → the worktree whose branch starts with `<n>-` (`git worktree list --porcelain`). No match → ask, don't guess.
- **Main-checkout isolation (`os.path.realpath(DIR) == os.path.realpath(cfg.repo.mainCheckout)`):**
  - **Never run `-s workspace-write` directly against `cfg.repo.mainCheckout`** (it violates `rules/worker.md` and leaves build artifacts or instrumentation in the shared checkout).
  - **Default for writable debugging (`-s workspace-write`):** create a disposable detached worktree from `HEAD` under `<cfg.repo.mainCheckout>/<cfg.worktree.dir>/debug-<slug>-<ts>`:
    ```bash
    MAIN_REPO="$(python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" get repo.mainCheckout)"
    WT_REL="$(python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" get worktree.dir || echo .worktree)"
    WT_BASE="$MAIN_REPO/$WT_REL"; mkdir -p "$WT_BASE"
    DEBUG_WT="$WT_BASE/debug-${SLUG:-main}-$(date +%s)"
    git -C "$MAIN_REPO" worktree add --detach "$DEBUG_WT" HEAD
    # If the repro needs gitignored local config/env files (cfg.worktree.localFilesScript):
    # LOCAL_SCRIPT="$(python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" get worktree.localFilesScript)"
    # DEFAULT_BRANCH="$(python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" get repo.defaultBranch)"
    # bash -c "$(git -C "$MAIN_REPO" show "origin/$DEFAULT_BRANCH:$LOCAL_SCRIPT")" worktree-local-files "$DEBUG_WT"
    # Run cfg.worktree.installCommand inside "$DEBUG_WT" only when the repro needs workspace deps.
    ```
    Then set `<DIR>="$DEBUG_WT"` and remember `DISPOSABLE_WT="$DEBUG_WT"` for Step 5 teardown.
  - **Uncommitted edits on main or static analysis:** if the bug depends on uncommitted edits in `mainCheckout`, or static analysis suffices, either move/commit the edits onto a topic worktree first or run Codex with `-s read-only` against `mainCheckout` (pasting `git diff` / your own local repro output into `SYMPTOM`).

Record `<DIR>` (absolute), and capture the pre-run tree snapshot (`python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" tree-snapshot "$DIR" > "$RUN_DIR/tree-before.txt"`) right before launching Codex in Step 4.

### 2. Gather the bug context (the crafted part)

Build these pieces for the prompt template. Take what the user gave; fill gaps with quick commands — do NOT start your own deep investigation (that's Codex's job), and never invent details (omit the section instead):

- **SYMPTOM** — what is wrong, in one of three shapes (or a mix):
  - *Error/stack:* the error message, stack trace, or log excerpt verbatim.
  - *Failing test/CI:* test name(s) / CI job, plus failure output (`gh run view <id> --log-failed` for CI).
  - *Behavior:* "X should Y but actually Z", with concrete inputs/steps observed.
- **REPRO** — the exact command that shows the failure, if known (e.g. a `cfg.tests.targeted` command with the failing file or class filled in). If unknown: "not yet known — finding a reproduction is part of the job".
- **SCOPE_HINTS** — files/modules/apps suspected, and why. Name which monorepo app(s) are in play so Codex doesn't wander.
- **RECENT_CHANGES** — if this smells like a regression: `git -C <DIR> log --oneline -15`, a suspect commit/PR, or "uncommitted working-tree changes". Omit if not change-correlated.
- **TASK_DOCS** — the issue file and any requirement/design document that define *intended* behavior, resolved exactly as `peer-review-code` → Step 2. Optional.

### 3. Decide models and sandbox extras

**Models & backends.** Resolve via `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" reviewers --select codex --large --json` (do NOT hardcode or pass `-m` unless configured or requested — hardcoded models fail with `400`). To fan out ("用不同模型诊断" or cross-vendor opinions), pass `--select "codex:<m1>,codex:<m2>"` or add `claude` / `antigravity` (read-only static diagnosis via [../peer-review-code/backends.md](../peer-review-code/backends.md)): one background task per resolved entry, identical prompt, separate `RUN_DIR`.

**Sandbox.** Base invocation is `-s workspace-write` (only against a non-main worktree or disposable `$DEBUG_WT` — never against `cfg.repo.mainCheckout`) so Codex can run tests/builds (they write `bin/obj`, node caches, etc.). Opt-ins:

- **Network:** needed when the repro reaches a local service or restores packages. Check `~/.codex/config.toml` for `[sandbox_workspace_write] network_access = true`; when it is absent, add `-c sandbox_workspace_write.network_access=true`. Before a repro that touches a shared resource (a shared database, a tunnel), read `cfg.shared.rules` and put the ones that apply into the prompt.
- If analyzing `cfg.repo.mainCheckout` directly, or if the repro can't work sandboxed at all (Docker, simulators, real devices), don't escalate to `danger-full-access` and don't run `workspace-write` on `mainCheckout` — run the repro yourself, paste its output into SYMPTOM, and run Codex with `-s read-only`.

### 4. Launch Codex in the background (report-only)

The debugger rubric lives in the companion template [debugger.md](debugger.md). Read it, fill `{SYMPTOM}`, `{REPRO}`, `{SCOPE_HINTS}`, `{RECENT_CHANGES}`, `{TASK_DOCS}` (drop empty sections) and `{REFERENCES_DIR}` (the absolute path `${CLAUDE_SKILL_DIR}/references`), and pass the whole thing as the `codex exec` prompt.

**Non-negotiable invocation rules** (inherited from `peer-review-code/backends.md`, each learned the hard way):
- **NEVER pass `-c features.code_mode_host=false`.** That was a codex 0.144 cask workaround. Since the standalone package ships `codex-code-mode-host` (verified on 0.162.1, 2026-10-12) the flag does the opposite: every shell call fails with `error=code-mode host is disabled`, Codex answers "cannot run", exit stays 0. A report saying it "cannot run commands", or with suspiciously generic findings, means shell execution is broken — check the run's stdout log for that error, never trust the report.
- **Always redirect stdin: `< /dev/null`** — otherwise Codex blocks on a non-tty stdin forever.
- **Never pipe stdout through `tail`/`head`** — use `-o <file>` for the report, and redirect stdout/stderr to a log file in the run dir (needed to tell a slow run from a hang, below).
- **Hard timeout wrapper is mandatory** — `perl -e 'alarm shift; exec @ARGV' 1800 …` (macOS has no `timeout`). Debug runs execute builds/tests, so the cap is 30 min rather than the review skills' 10; lower it for a quick, static-only bug.
- **Background, always.** Launch with `run_in_background: true` and continue (or end the turn). No `sleep` polling, no Monitor — follow the **"Waiting for reviewers to finish"** and **"Capped run triage"** sections of `peer-review-code/backends.md` verbatim; the completion notification is the signal to Read the output file. Debug runs can be long; that's exactly why they don't get to occupy the foreground.

**Isolate output per checkout AND per run** so concurrent debug runs (several worktrees, or a multi-model fan-out) never clobber each other:

```bash
DIR="<resolved checkout from Step 1>"
SLUG="$(git -C "$DIR" rev-parse --abbrev-ref HEAD 2>/dev/null)"; SLUG="${SLUG//\//-}"
{ [ -z "$SLUG" ] || [ "$SLUG" = "HEAD" ]; } && SLUG="$(basename "$DIR")"
BASE="/tmp/codex-debug/$SLUG"; mkdir -p "$BASE"
RUN_DIR="$(mktemp -d "$BASE/run.XXXXXX")"   # one RUN_DIR per model in a fan-out
OUT="$RUN_DIR/report.md"; LOG="$RUN_DIR/stdout.log"
```

Single run (default model):

```bash
perl -e 'alarm shift; exec @ARGV' 1800 codex exec -s workspace-write --color never \
  -c model_reasoning_effort="high" \
  -o "$OUT" -C "$DIR" "$(cat <<'PROMPT'
<contents of debugger.md with placeholders filled in>
PROMPT
)" < /dev/null > "$LOG" 2>&1
```

Multi-model fan-out — one background Bash task per model (launch them all in one message so they run concurrently), each with its own `RUN_DIR`; only `-m` and the output paths differ:

```bash
perl -e 'alarm shift; exec @ARGV' 1800 codex exec -s workspace-write --color never \
  -m "<model>" -c model_reasoning_effort="high" -o "$OUT" -C "$DIR" "$(cat <<'PROMPT'
<same filled prompt>
PROMPT
)" < /dev/null > "$LOG" 2>&1
```

Tell the user what was launched (which models, which checkout, output paths) and that results will surface when ready — then yield the foreground.

### 5. On completion: verify the tree is clean and tear down any disposable worktree

Codex had write access (in a non-main worktree or disposable `$DEBUG_WT`); the prompt orders it to revert any instrumentation, so verify against the pre-run snapshot from Step 1/4:

```bash
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" tree-snapshot "$DIR" > "$RUN_DIR/tree-after.txt"
diff -u "$RUN_DIR/tree-before.txt" "$RUN_DIR/tree-after.txt"
```

If Codex left edits or new untracked files behind, show the user the diff and revert the leftovers (`git -C "$DIR" checkout -- <files>`, remove untracked debris) — its edits are never the deliverable. With multiple runs against the same `<DIR>`, do this once after the last one finishes. If an output file is empty, read that run's `$LOG` before concluding anything: `UserPromptSubmit Blocked` → a stale project hook in `.codex/hooks.json`; `code-mode host is disabled` → someone passed `features.code_mode_host=false`; tool calls and narrative but no report → it hit the cap while working (harvest the partial diagnosis from `$LOG`, see `peer-review-code/backends.md`'s capped-run triage). Never report "nothing found".

If you created a disposable `$DEBUG_WT` in Step 1: once `diff -u` is clean (or leftovers are intentionally reverted), check ignored build outputs with `qstack worktree-leftovers "$DEBUG_WT"`, unlink any Step 2 symlinks and clean ignored files (`git -C "$DEBUG_WT" clean -fdX` per `qstack:git-worktree` Step 4a–4b), then remove it with `git worktree remove "$DEBUG_WT"` (never `--force`; report if anything unexpected prevents safe removal). Or run `qstack worktree sweep --apply` once ready if cleaning multiple merged/clean worktrees.

> Multi-model caveat: parallel runs share the same working tree. That's fine for read/analyze and for repros that only write build artifacts, but if the repro itself mutates tracked files, run models sequentially or accept the noise — don't create extra worktrees just for this unless the user asks.

### 6. Relay and evaluate (rigor, not deference)

- Lead with the verdict: did Codex reproduce the bug, and what root cause does it claim (file:line)?
- **Multi-model reconciliation:** compare the reports. Agreement on the same root cause with independent evidence is a strong signal; disagreement means at most one is right — identify the conflicting claims and verify those first. Present a per-model summary plus your own merged conclusion.
- **Verify the evidence chain yourself** before endorsing: read the cited code, check the claimed mechanism actually produces the observed symptom. A confident-sounding but unverified root cause is the classic failure mode.
- Note confidence levels and what was ruled out; if Codex couldn't reproduce, say so plainly rather than dressing speculation up as diagnosis.
- Do not auto-apply the suggested fix. Present the diagnosis; the fix happens afterward through the normal flow, one change at a time, verified against the original repro.
