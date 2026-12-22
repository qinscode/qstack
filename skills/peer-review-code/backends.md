# Peer Review Backends (`codex`, `antigravity`, `claude`)

Authoritative invocation, waiting, clean-tree, and capped-run triage reference shared by `qstack:peer-review-code` and `qstack:peer-review-prd` (and referenced by `qstack:codex-debug` and `qstack:codex-discuss` for waiting/triage discipline).

## 1. Resolving reviewers and models

Every invocation resolves its active reviewer list through `qstack reviewers` before launching anything:

```bash
# Automatic cross-vendor selection (default `["auto"]`, honoring priority / priorityByRuntime / enabled)
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" reviewers --json

# Simulate or override the detected host runtime (claude, antigravity, codex, or none)
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" reviewers --host-runtime claude --json

# Ad-hoc per-run override (single backend, specific model, or multi-model fan-out)
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" reviewers --select "antigravity" --json
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" reviewers --select "claude" --json
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" reviewers --select "codex,antigravity,claude" --json
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" reviewers --select "antigravity:Claude Opus 5.5 (High),codex" --large --json

# Guided configuration wizard / non-interactive setup for priority and availability
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" reviewers setup

# Quick non-destructive toggle (sets reviewers.enabled = false / true without clearing priority)
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" reviewers disable
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" reviewers enable
```

**Selection rules:**
- No backend/model named by the user → omit `--select`. With `reviewers.enabled: true` and `reviewers.default: ["auto"]`, `qstack reviewers` detects the current host (`ANTIGRAVITY_AGENT`, `CLAUDECODE`, `CODEX_*`), skips backends matching the host runtime, skips disabled (`enabled: false`) or uninstalled CLIs, and returns the highest-priority eligible backend from `priorityByRuntime.<runtime>` or `priority`.
- When `configured` is `false` or resolution fails with no eligible cross-vendor backend, list `availableBackends` (installed vs disabled/missing) and guide the user to run `qstack reviewers setup` (or run `qstack reviewers setup --mode auto --priority ... --enable ... --yes` once they state their preference, or `qstack reviewers disable` to turn off peer review).
- User names a backend (`antigravity` / `agy` / `codex` / `claude`) → `--select "<backend>"`.
- User names a specific model (e.g. `antigravity:Claude Opus 5.5 (High)`, `codex:o3`, `claude:opus`) → `--select "<backend>:<model>"`.
- User asks for multi-model review ("多模型 review", "用 codex 和 antigravity 一起审", "multi-model review") → `--select "codex,antigravity"` (or the exact list requested).
- If `qstack reviewers` returns `reviewers: []` with exit `0` (because `reviewers.enabled` is `false` or `reviewers.default` is `[]`), external peer review is disabled by config: skip the run and report that plainly.
- If `qstack reviewers` exits non-zero (no eligible cross-vendor CLI, missing CLI, disabled backend, or unknown backend), stop and report its error + setup guidance verbatim; never silently fall back to same-vendor review or pretend the review ran.

## 2. Supported backends

| Backend | Aliases | CLI | Model default | Sandbox guarantee | Context loading |
|---|---|---|---|---|---|
| `codex` | — | `codex` | `null` → `~/.codex/config.toml` (omit `-m`) | OS read-only (`-s read-only`) | Auto-loads `AGENTS.md` from `-C <DIR>` |
| `antigravity` | `agy` | `agy` | `null` → `agy`'s configured default (omit `--model`; list via `agy models`) | Terminal sandbox (`--sandbox`, allows workspace writes → **mandatory pre/post `qstack tree-snapshot` check**) | Runs with cwd `<DIR>` + `--add-dir "$OUTDIR"` |
| `claude` | — | `claude` | `null` → `claude`'s configured default (omit `--model`) | `--permission-mode plan` + `--disallowedTools` (**mandatory pre/post `qstack tree-snapshot` check**) | Runs from `(cd "$DIR" && ...)` + `--add-dir "$OUTDIR"` |

To add a future backend (e.g. `gemini`): add its key to `defaults.json` (`reviewers.<name>`), register it in `REVIEWER_BACKENDS` in `lib/reviewers.py`, and add one invocation block below.

## 3. Output isolation and prompt file

Isolate outputs per issue (or branch/doc basename) AND per reviewer slug so parallel multi-model runs never clobber each other:

```bash
OUTDIR="/tmp/peer-review/<issue-N or slug>"; mkdir -p "$OUTDIR"
TS="$(date +%s)"
PROMPT_FILE="$OUTDIR/prompt-$TS.md"   # shared identical prompt for all reviewers in one run
```

Write the filled prompt once into `$PROMPT_FILE`, then derive per-reviewer paths (`SLUG` = sanitized `<backend>` or `<backend>-<model>`, e.g. `codex`, `antigravity`, `antigravity-claude-opus-5.5-high`):

```bash
OUT="$OUTDIR/${KIND}-${TS}-${SLUG}.md"
LOG="${OUT%.md}.log"
```

## 4. Per-backend invocation (always background, always capped)

### `codex`

```bash
# CAP = entry.timeoutSeconds (600 / 900), EFFORT = entry.reasoningEffort ("high"), MODEL = entry.model (empty when null)
perl -e 'alarm shift; exec @ARGV' "$CAP" codex exec -s read-only --color never \
  ${MODEL:+-m "$MODEL"} -c model_reasoning_effort="$EFFORT" \
  -o "$OUT" -C "$DIR" "$(cat "$PROMPT_FILE")" < /dev/null > "$LOG" 2>&1
```

**Non-negotiable `codex` rules (each learned the hard way):**
- **Always redirect stdin: `< /dev/null`.** Without it, `codex exec` treats non-tty stdin as a pipe and hangs indefinitely waiting for EOF.
- **Never use `codex ... review --uncommitted/--base`** — those flags are mutually exclusive with a custom prompt.
- **Do NOT pass `--ignore-user-config` / `--ignore-rules`** — they cut Codex off from `AGENTS.md`.
- **Omit `-m` when `model` is `null`** — hardcoded models go stale and fail with HTTP 400 when unsupported by the account.
- **Never pipe stdout through `| tail` / `| head`** — use `-o "$OUT"` and redirect stdout/stderr to `$LOG`.

### `antigravity` (`agy`)

```bash
# CAP = entry.timeoutSeconds (600 / 900), MODEL = entry.model (empty when null), DIR = absolute path, no trailing slash
GIT_COMMON="$(git -C "$DIR" rev-parse --path-format=absolute --git-common-dir)"
AGY_SETTINGS='{"permissions":{"allow":["read_file('"$DIR"'/.git)","read_file('"$GIT_COMMON"')"],"deny":["mcp(*)"]}}'
(cd "$DIR" && perl -e 'alarm shift; exec @ARGV' "$CAP" agy --sandbox \
  --settings "$AGY_SETTINGS" --add-dir "$OUTDIR" ${MODEL:+--model "$MODEL"} \
  --print-timeout "${CAP}s" --log-file "$LOG" \
  --print "$(cat "$PROMPT_FILE")" < /dev/null > "$OUT" 2>> "$LOG")
```

**Non-negotiable `antigravity` (`agy`) rules (verified against live `agy` CLI):**
- **Always place `--print "$PROMPT"` LAST (or attach with `--print=...`).** `agy` consumes the very next argument after `-p` / `--print` as the prompt string — putting `--sandbox` after `-p` fails with exit 2.
- **Always run from `(cd "$DIR" && ...)` and pass `--add-dir "$OUTDIR"`.** `agy` has no `-C` flag; cwd sets the repo root, and `--add-dir "$OUTDIR"` lets `agy` read saved issue files (`$OUTDIR/issue-<N>.md`) outside the workspace.
- **Always redirect stdin (`< /dev/null`) and keep stdout clean (`> "$OUT" 2>> "$LOG"`).** `agy --print` prints the final review response cleanly to stdout; diagnostic logs go to `$LOG`.
- **Always pass `--settings "$AGY_SETTINGS"`.** `--print` has nobody to answer a permission prompt: the first tool that needs one (any MCP tool, e.g. `batch_search` from the `agy-fast` plugin, or a worktree's `.git` file) cancels the whole run with exit 0 and an empty `$OUT`. A denied tool only returns an error, and `agy` carries on with its built-in file and shell tools. The setting lasts for this run only. Keep both git paths under `allow`: `$GIT_COMMON` lies outside a linked worktree, and without it every sandboxed `git` command exits 128, so `agy` reviews without seeing the diff.
- **Never use `--dangerously-skip-permissions` instead** — it also approves file edits and shell commands. `--mode auto` does not help: the run is still cancelled.
- **Omit `--model` when `model` is `null`** (run `agy models` to see exact labels accepted by the user's account, e.g. `"Claude Opus 5.5 (High)"`).
- **Pre/post clean-tree verification is mandatory.** `agy --sandbox` isolates OS/network/sensitive paths (`~/.ssh`, `.env`), but allows writes inside the project directory. Capture `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" tree-snapshot "$DIR" > "$OUTDIR/tree-before-$TS.txt"` before launching any `antigravity` run and compare with `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" tree-snapshot "$DIR" > "$OUTDIR/tree-after-$TS.txt" && diff -u "$OUTDIR/tree-before-$TS.txt" "$OUTDIR/tree-after-$TS.txt"` after all runs complete. Never rely on `git status --porcelain` alone: it misses re-edits to already-`M` files and new or edited files inside already-untracked `?? dir/` directories. If `agy` modified or created any file in `<DIR>`, show the diff and revert the accidental edits immediately — a reviewer never edits the tree.

### `claude`

```bash
# CAP = entry.timeoutSeconds (600 / 900), EFFORT = entry.reasoningEffort ("high"), MODEL = entry.model (empty when null)
(cd "$DIR" && perl -e 'alarm shift; exec @ARGV' "$CAP" claude -p \
  --permission-mode plan --permission-prompts none --no-session-persistence \
  --output-format text --add-dir "$OUTDIR" \
  --disallowedTools "Edit,Write,NotebookEdit" \
  --allowedTools "Read,Glob,Grep,Bash(git status*),Bash(git diff*),Bash(git show*),Bash(git log*),Bash(rg *)" \
  ${MODEL:+--model "$MODEL"} --effort "$EFFORT" \
  -- "$(cat "$PROMPT_FILE")" < /dev/null > "$OUT" 2> "$LOG")
```

**Non-negotiable `claude` rules:**
- **Always enforce read-only tooling:** pass `--permission-mode plan --permission-prompts none --no-session-persistence --disallowedTools "Edit,Write,NotebookEdit"` plus the read-only `--allowedTools` list.
- **Always run from `(cd "$DIR" && ...)` and pass `--add-dir "$OUTDIR"`** so Claude can read `$OUTDIR/issue-<N>.md` outside the checkout.
- **Always redirect stdin (`< /dev/null`)** and keep stdout clean (`> "$OUT" 2> "$LOG"`).
- **Omit `--model` when `model` is `null`** so Claude inherits the account's configured default.
- **Pre/post clean-tree verification (`qstack tree-snapshot`) is mandatory** whenever `readOnlySandbox: false` applies (same pre/post snapshot & `diff -u` rule as `antigravity`).

### Parallel multi-model launch

When `qstack reviewers` returns ≥2 entries:
- Launch **every reviewer in parallel in a single turn** (one background task per entry, all reading the same `$PROMPT_FILE`, each writing its own `$OUT` and `$LOG`).
- Tell the user which reviewers/models were launched and wait for **all** of them to complete before synthesizing findings.
- Pair the launch with one deadline wake-up (`rules/pace.md`), NEVER `sleep` polling.

## 5. Waiting for reviewers to finish (authoritative)

1. **禁止 sleep 轮询 / NEVER foreground-poll with `sleep N && <check>`.** Every `sleep && …` loop is forbidden.
2. **The correct wait is: no wait at all.** Launch each reviewer command in the background and end the turn (or continue independent work). The completion notification is your signal to read `$OUT`. To peek at interim progress, do a single one-shot read of `$LOG`; never loop.
3. **Hard timeout wrapper (`perl -e 'alarm shift; exec @ARGV' "$CAP" …`) is mandatory** on every backend. macOS has no `timeout`/`gtimeout`; `perl`'s `alarm` survives `exec` and kills hung API/network calls at the cap.

## 6. Capped run triage (empty `$OUT`) — read `$LOG` before deciding

**An empty `$OUT` after exit 0 (or non-zero) is NEVER a clean "no issues".** Read `$LOG` once and classify:

| `$LOG` shows | Meaning | Action |
|---|---|---|
| Hook error (`UserPromptSubmit Blocked`), invalid flag/model, HTTP 400, auth error, or "requires a newer version" before any work | Setup/model failure, not a review | Fix the cause (e.g. verify model name via `agy models` / `~/.codex/config.toml`, fix stale `.codex/hooks.json`), then retry once |
| `soft-denying tool confirmation "<tool>"` (`agy`) | A tool needed a permission prompt, so `agy` cancelled the run | Check that `--settings "$AGY_SETTINGS"` was passed and `$DIR` is absolute, add the named tool to its `deny` list if it is not covered, then retry once |
| Banner/startup only, then silence — no tool calls, no narrative, empty `$OUT` | API/network hang | Retry ONCE; if it hangs again proceed without that reviewer and say so explicitly |
| Real tool calls / `exec` blocks reading diff/specs, possibly partial narrative | **Healthy but too slow** — hit the cap while working | Harvest partial leads from `$LOG` (for Codex: `rg -n '^codex$' "$LOG"`), then retry ONCE with `largeTimeoutSeconds` (`900`) and the **budget paragraph** below |

**Budget paragraph** (append to `$PROMPT_FILE` for retries, or from the start on diffs > ~40 files / 2k lines or doc sets > ~30 KB):

> You have a hard wall-clock budget of about 15 minutes; the process is killed at the limit and anything not written is lost. Verify the highest-risk areas first: <name 2–4 riskiest files/claims>. By the 9-minute mark, STOP investigating and WRITE your findings; list anything you could not verify under "Unverified" instead of continuing to read.

**Recovery rules:**
- Stop any lingering child by its background task id or exact PID (never `pkill -f` on prompt text).
- Never retry any reviewer more than once.
- In a multi-model run, if one reviewer fails after retry while another succeeds, continue with the successful report(s) and clearly note which reviewer failed and why. Never silently report "no issues found" when a reviewer produced no output.
