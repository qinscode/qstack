---
name: codex-discuss
description: Consult Codex (codex CLI) as an independent peer engineer to discuss a technical question or decision and get its opinion — architecture choices, design tradeoffs, "approach A vs B", sanity-checking a plan, or a second opinion before you commit to a direction. You (Claude) package the topic + the context Codex needs, launch it read-only in the background, then relay and critically evaluate its recommendation. Supports one-shot consults and multi-round back-and-forth (resuming the same Codex session) — pick based on context. Use when the user says "和 codex 讨论一下", "问问 codex 的意见", "让 codex 看看这个方案", "run this by codex", "get a second opinion from codex", "codex 觉得呢", or "discuss X with codex". NOT for hunting a bug's root cause (use codex-debug), NOT for reviewing a diff (use peer-review-code), NOT for reviewing planning docs (use peer-review-prd).
---

# Codex Discuss

Talk a technical question over with Codex and get a reasoned opinion. Codex is the
peer advisor engine; you (Claude) craft the context, run it read-only in the
background, then relay and critically evaluate what it says. This is for
**decisions and design discussion** — "should we do A or B", "is this plan
sound", "what am I missing" — not bug diagnosis or code review (those have their
own codex-* skills).

**Core principles:**
- **Opinion, not orders.** Codex's answer is a considered second opinion to weigh
  against your own reasoning and the codebase — never something to adopt on
  authority. Verify its claims, and push back when it's wrong for this repo.
- **Crafted context, not session history.** Codex does not see your conversation.
  Give it the topic, the constraints, the options on the table, and the files
  that ground the question — self-contained, in the prompt.
- **Background always.** `codex exec` runs as a background task; the completion
  notification is your signal to read the output. Never block the turn on it.
- **Read-only.** Discussion never mutates the repo — `-s read-only`.

## Skill contents

- [consultant.md](consultant.md) — the prompt template passed to `codex exec` (fill placeholders, drop empty sections).

## Prerequisites

- Default working dir is the current checkout's root (`git rev-parse --show-toplevel`); for a worktree target, run from `<worktree>` (`-C <worktree>` for Codex).
- Resolve the backend CLI, model, timeout, and reasoning effort via `qstack reviewers`:
  - Default Codex consult: `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" reviewers --select codex --json`
  - Cross-vendor / multi-model one-shot consult (e.g. when running inside Codex or comparing `codex,claude,antigravity`): `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" reviewers --select "<specs>" --json` and invoke non-Codex backends per [../peer-review-code/backends.md](../peer-review-code/backends.md) (including pre/post `qstack tree-snapshot` when `readOnlySandbox` is false).
- Project facts come from `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" config`; `cfg.<key>` below means a key of its output. A `null` key means the project does not have that thing: skip what depends on it, never guess. The defaults (`600` / `900` seconds, effort `high`) come from `qstack reviewers`.

## AGENTS.md awareness

`codex exec` auto-loads `AGENTS.md`. Keep `-C` on the checkout the discussion is
about; do NOT pass `--ignore-user-config` / `--ignore-rules` (they cut Codex off
from AGENTS.md).

## Process

### 1. Resolve the target checkout

Most discussions are about the current work, so `<DIR>` is usually cwd. If the
topic concerns code that lives in a worktree (an issue's `<n>-*` branch), point `-C`
there so Codex reads the right tree — same resolution rules as `peer-review-code`
Step 1 (explicit path → verify with `git -C <DIR> rev-parse --show-toplevel`; issue
number → the `<n>-*` worktree from `git worktree list --porcelain`; ambiguous → ask). A purely
conceptual question with no code to read can just use the repo root. Record `<DIR>`
(absolute).

### 2. Decide the mode (one-shot / multi-round / continue) from context

Choose based on the shape of the question — no need to ask the user unless it's ambiguous:

- **One-shot consult (default).** A bounded question with a clear answer — "A vs
  B", "is this plan sound", "what am I missing here". One background run, read the
  opinion, done. This is the common case.
- **New multi-round thread.** The topic is exploratory or layered and you expect
  to iterate (a design you'll refine over several exchanges, a decision that will
  spawn follow-ups). Launch the first turn exactly like a one-shot, but **capture
  the session id** (Step 5) so you can resume it.
- **Continue an existing thread.** A prior codex-discuss turn this session already
  opened a thread and the user's follow-up builds on it. Resume that session with
  `codex exec resume <SESSION_ID>` (Step 5) so Codex keeps its earlier reasoning
  instead of re-reading cold. Only continue a thread you actually started and
  whose `<DIR>` matches.

When unsure between one-shot and multi-round, start one-shot — you can always open
a fresh thread for the follow-up. Capturing the session id (Step 5) is cheap, so
do it on every run; it costs nothing and enables a resume if the discussion turns
out to have legs.

### 3. Gather the discussion context (the crafted part)

Build the pieces for [consultant.md](consultant.md). Take what the user gave and
fill gaps with quick reads — do NOT launch your own deep investigation (Codex does
that), and never invent details (drop the section instead):

- **TOPIC** — the question/decision in a sentence or two.
- **CONTEXT** — the background Codex needs: what's being built, the constraints,
  and what you currently think or lean toward. Concrete beats vague.
- **OPTIONS** — the candidate approaches already on the table, one per line. Omit
  if open-ended.
- **SCOPE_HINTS** — the files/modules/apps that ground the question, so Codex
  reads real code. Name the monorepo app(s) in play. Omit if purely conceptual.
- **TASK_DOCS** — the issue file and any requirement/design document, resolved exactly as
  `peer-review-code` → Step 2, so Codex knows intent. Optional.
- **QUESTIONS** — the specific things you want answered, if you can pin them down. Optional.

### 4. Resolve backend, model, and reasoning effort

Resolve via `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" reviewers --select codex --json` (or
`--select "<backends>"` for cross-vendor / multi-model one-shot consults). When `model` is `null`,
inherit the user's CLI default (`~/.codex/config.toml` for Codex) — don't hardcode a model name; if
the user wants specific model(s), pass `<backend>:<model>` to `--select` (e.g. `--select codex:o3,claude:opus`)
and run one background task per resolved entry with the same prompt and isolated output files.

### 5. Run Codex (read-only, background)

Read [consultant.md](consultant.md), fill `{TOPIC}`, `{CONTEXT}`, `{OPTIONS}`,
`{SCOPE_HINTS}`, `{TASK_DOCS}`, `{QUESTIONS}` (drop empty sections), and pass the
whole thing as the `codex exec` prompt.

**Non-negotiable invocation rules (inherited from the codex-* family, each learned the hard way):**
- **Always redirect stdin: `< /dev/null`.** A non-tty stdin makes Codex block on EOF forever.
- **Never pipe stdout through `tail`/`head`** — pipe buffering hides progress. Use `-o <file>` for the final message.
- **Hard timeout wrapper is mandatory** — `perl -e 'alarm shift; exec @ARGV' 600 …` (macOS has no `timeout`). It caps a hung run (the network-hang signature: child in `S` state at ~0% CPU, no new session jsonl, empty `$OUT`, well past normal runtime). `600` sits above the normal runtime; drop to `420` for a quick topic.
- **Background, always.** Launch with `run_in_background: true` and continue (or end the turn). Never foreground-poll with `sleep N && …` (the harness blocks it) and don't use Monitor — the completion notification is the signal. Follow the **"Waiting for reviewers to finish"** section of `peer-review-code/backends.md` verbatim; it is the single source of truth.
- **An empty `$OUT` after exit 0 is never a real "no opinion".** Read the log and triage it as below.

**Isolate output per checkout AND per run.** This skill often runs in several
worktrees at once, or twice in the same worktree — so namespace the output dir by
the checkout's branch slug (you can tell at a glance which worktree a run belongs
to) AND use a unique per-run subdir via `mktemp` (concurrent runs never clobber
each other, and it sidesteps same-second timestamp collisions):

```bash
DIR="<resolved checkout from Step 1>"
SLUG="$(git -C "$DIR" rev-parse --abbrev-ref HEAD 2>/dev/null)"; SLUG="${SLUG//\//-}"
{ [ -z "$SLUG" ] || [ "$SLUG" = "HEAD" ]; } && SLUG="$(basename "$DIR")"   # main → "main"; worktree → its branch
BASE="/tmp/codex-discuss/$SLUG"; mkdir -p "$BASE"
RUN_DIR="$(mktemp -d "$BASE/run.XXXXXX")"
OUT="$RUN_DIR/opinion.md"; JSON_LOG="$RUN_DIR/events.jsonl"; ERR="$RUN_DIR/stderr.log"

perl -e 'alarm shift; exec @ARGV' 600 codex exec --json -s read-only --color never \
  -c model_reasoning_effort="high" -o "$OUT" -C "$DIR" "$(cat <<'PROMPT'
<contents of consultant.md with placeholders filled in>
PROMPT
)" < /dev/null > "$JSON_LOG" 2> "$ERR"
```

`--json` streams structured events to stdout (→ `$JSON_LOG`); the human-readable
opinion still lands in `$OUT` via `-o` (verified: `-o` and `--json` coexist). Read
`$OUT` for the opinion — `$JSON_LOG` is only for the session id below.

**Capturing the session id — bind it to THIS process, not "newest file".** A
"newest rollout in this cwd" scan RACES whenever two runs share a cwd (two calls
in one worktree): it can hand back the other run's session. Instead parse the
`thread.started` event that *this* launch emitted (verified on codex-cli 0.144.6:
stdout carries `{"type":"thread.started","thread_id":"<uuid>",…}`). Tolerate the
non-JSON banner line codex prints first, and fail closed unless exactly one id is found:

```bash
SESSION_ID="$(jq -rR 'fromjson? // empty | select(.type=="thread.started") | .thread_id // empty' "$JSON_LOG")"
if [ "$(printf '%s\n' "$SESSION_ID" | rg -c '.')" != "1" ] || [ -z "$SESSION_ID" ]; then
  echo "codex-discuss: session-id capture failed — do not resume, open a fresh thread instead" >&2
  SESSION_ID=""
fi
printf '%s\n' "$SESSION_ID" > "$RUN_DIR/session-id"
```

**Continuing a thread (multi-round).** Resume by id with the next question as the
prompt (no template — Codex still has the prior turn's context). `resume` takes a
SMALLER flag set than `exec`: it **rejects `-s`, `-C`, and `--color`** and reuses
the original session's recorded working directory, so set the sandbox via `-c`
config instead. Same background + timeout + `-o` + `< /dev/null` discipline:

```bash
RUN_DIR="$(mktemp -d "$BASE/resume.XXXXXX")"; OUT="$RUN_DIR/opinion.md"
perl -e 'alarm shift; exec @ARGV' 600 codex exec resume "$SESSION_ID" \
  -c sandbox_mode="read-only" -o "$OUT" "$(cat <<'PROMPT'
<your follow-up question / new information>
PROMPT
)" < /dev/null
```

Prefer the explicit `$SESSION_ID` over `resume --last`: `--last` grabs the newest
session in the cwd across ALL codex uses, so an interleaved codex-debug/review
steals it. `resume`'s sandbox is config-set (not enforced by `-s`), so capture
`python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" tree-snapshot "$DIR"` before and after
to verify the tree stayed clean afterward. For shared waiting and capped-run rules see
[../peer-review-code/backends.md](../peer-review-code/backends.md).

Tell the user what was launched (topic, checkout, mode, output path) and that the
opinion will surface when ready — then yield the foreground.

**If the run finishes with an empty `$OUT` (cap hit or hang), that is a failure, not a "no opinion."**
The perl-alarm cap self-terminates a hung run, leaving `$OUT` empty — never read that
as "Codex had nothing to say." Recover:
1. Look at `$ERR` and `$JSON_LOG` for the cause (a stale project hook in `.codex/hooks.json` prints `UserPromptSubmit Blocked`; a network hang leaves `$JSON_LOG` with no `thread.completed`/`turn.completed` event; a stream of command/tool events with no final message means it was healthy but hit the cap — harvest its partial reasoning and retry once with `900` + the budget paragraph from `peer-review-code/backends.md` → "Capped run triage").
2. Stop any lingering wrapper/child by its background task id or exact PID (never `pkill -f "codex exec"`: it kills every other session's codex run), fix the cause if obvious, then **retry ONCE**.
3. If it hangs again, **proceed WITHOUT the Codex opinion and say so explicitly** — never fabricate or imply an opinion that never arrived.

### 6. Relay and evaluate (technical rigor, not deference)

- Lead with Codex's recommendation (its clear position), then its key reasoning
  and the risks/alternatives it raised.
- **Add your own take.** Verify its claims against the codebase before endorsing —
  check the files it cites actually say what it says. Agree where it's right, push
  back with reasoning where it's wrong for this repo (wrong stack assumption,
  legacy/compat constraint, YAGNI, missing context). A confident opinion built on
  a misread of the code is the classic failure mode.
- For a multi-model fan-out, compare the opinions: convergence from independent
  reasoning is a strong signal; divergence means at most one is right — surface
  the conflict and say which you find better-grounded and why.
- This skill decides nothing on its own. Present the discussion and your merged
  view; the actual decision stays with the user.
```
