# AGENTS.md (`qstack`)

`qstack` is a self-contained, zero-dependency issue-to-merged-PR workflow plugin for coding agents (Claude Code, Codex, and Antigravity). It bundles 27 native engineering skills, always-on rules, a `SessionStart` hook, and a deterministic Python CLI (`bin/qstack`) backed by `lib/`, plus an optional companion plugin (`qstack-dashboard@qstack` under `plugins/qstack-dashboard/`).

## Repository Layout

- `bin/qstack` — Python 3.12+ stdlib CLI entrypoint (`python3 -I` isolated-mode safe).
- `bin/qstack-npx.mjs` & `package.json` — Zero-dependency `npx` wrapper (`npx github:qinscode/qstack`) launching `python3 -I bin/qstack` with native TTY pass-through and `_npx` cache persistence.
- `install.sh` — Zero-dependency POSIX `sh` bootstrap script that checks Python 3.12+, locates/fetches `qstack`, and launches `qstack install`.
- `lib/` — Flat stdlib modules implementing all CLI subcommands (`config`, `adapters`, `tui`, `installer`, `merge`, `board`, `task`, `worktree`, `pull_main`, `reviewers`, `doctor`, `evidence`, `events`, `autopilot`, `trail`, `tree`, `project`, `pm`, `dashboard_proxy`, `upstream`, `common`).
- `plugins/qstack-dashboard/` — Optional companion plugin (`qstack-dashboard@qstack`) registered in `.claude-plugin/marketplace.json` and `.agents/plugins/marketplace.json`, containing `.claude-plugin/`, `.codex-plugin/`, `bin/qstack-dashboard`, `dashboard_lib/` (`dashboard`, `dashboard_data`, `dashboard_ui`), and `skills/dashboard/`.
- `defaults.json` — Layer-1 schema and default configuration values.
- `upstream-skills.json` — Pinned upstream skill baseline for `qstack upstream`.
- `rules/` — Plugin-shipped rules (`session.md`, `codex.md`, `antigravity.md`, `pace.md`, `autonomy.md`, `worker.md`). Note: these are shipped to repos using `qstack`, not project rules for developing `qstack` itself.
- `skills/` — 27 bundled core skills, each with `SKILL.md`, `agents/openai.yaml`, and any companion docs.
- `docs/sdd-guide.md` — Manual 7-stage SDD workflow guide (`qstack:sdd`, `write-spec`, `write-plan`, `execute-plan`) and Manual → Guided → Autonomous progression.
- `hooks/hooks.json` — Claude Code `SessionStart` hook (`python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" session-context`).
- `.claude-plugin/`, `.codex-plugin/`, `.agents/plugins/` — Plugin and marketplace manifests for Claude Code and Codex.
- `evals/` — Zero-dependency A/B benchmarking and evaluation framework (`cli.py`, `runner.py`, `sandbox.py`, `adapters.py`, `graders.py`, `extra_graders.py`, `extra_mock.py`, `schema.py`, `stats.py`, `report.py`, `compare.py`, `suites/`, `README.md`, `LESSONS.md`).
- `tests/` — Standard-library `unittest` suite (`fake_gh.py` + `test_*.py`).
- `examples/dust-iq/` — Reference real-world monorepo `.claude/qstack.json` and `qstack.local.json`.

## Core Engineering Invariants

1. **Zero external dependencies & Python 3.12+ compatibility**
   - `bin/qstack`, `lib/`, `plugins/qstack-dashboard/`, `evals/`, and `tests/` must use Python 3.12+ standard library only (CI tests Python 3.12 on `ubuntu-latest`).
   - Every CLI entrypoint (`bin/qstack`, `plugins/qstack-dashboard/bin/qstack-dashboard`, `evals/cli.py`, `evals/compare.py`) must work cleanly in isolated mode (`python3 -I`), explicitly adding its plugin root to `sys.path` as needed.

2. **Layered configuration & non-weakening guardrails**
   - Merge order (later wins; objects merge key-by-key, lists replace):
     1. `defaults.json`
     2. `<checkout>/.claude/qstack.json` (team config; falls back to `mainCheckout` in worktrees)
     3. `~/.claude/qstack.json` (personal global; overridable via `QSTACK_USER_FILE`)
     4. `<mainCheckout>/.claude/qstack.local.json` (personal per-repo)
   - Personal layers (3 & 4) may only set `autonomy`, `reviewers`, and `pace`. Team guardrails (e.g., `merge.agentMerge: "never"`, `merge.holdPaths`, `merge.highRiskPaths`) must never be weakened by personal config.
   - `null` means capability absent—skip cleanly instead of guessing. Unknown keys must emit stderr warnings.

3. **Deterministic CLI over prose**
   - Guard destructive and external actions in tested Python code (`lib/`), never model memory.
   - Use `argparse(..., allow_abbrev=False)`, pass `--repo <slug>` on repo-scoped `gh` calls, never use `git pull` or `gh pr merge --auto`, validate read-only state before any write, and preserve `--no-overwrite-ignore` / symlink / atomic-rename protections.

4. **Harness token economy & runtime adapters**
   - `qstack session-context` must remain strictly silent outside opted-in repos (repos without `.claude/qstack.json`).
   - Inline high-frequency effective facts in `session-context` (`lib/adapters.py`) and preserve the fast-path for small/Q&A tasks in `rules/session.md` (Small-tier Harness Tax must stay ≤ 30%).
   - `sync-antigravity` must generate single-hop self-contained `.agents/skills/<name>/SKILL.md` files (inlined body, expanded `${CLAUDE_PLUGIN_ROOT}`, resolved companion paths) and omit `disable-model-invocation: true` skills.
   - Explicit empty or disabled config values (`[]`, `false`, `null`) must short-circuit first—never fall through to a default backend or fallback branch.

## Skills & Packaging Conventions

- Every folder under `skills/<name>/` must contain:
  - `SKILL.md` with matching YAML frontmatter `name: <name>` and valid relative links inside the skill folder.
  - `agents/openai.yaml` for Codex packaging.
- Do not introduce references to legacy `mattpocock-skills`, `qstack resolve`, `codex-review-code`, `codex-review-prd`, `to-spec`, `to-tickets`, or `implement-spec`.
- Keep invocation locks intact:
  - Must have `disable-model-invocation: true` in `SKILL.md` AND `allow_implicit_invocation: false` in `agents/openai.yaml`: `autopilot`, `project-manager`, `write-spec`, `write-plan`, `execute-plan`, `triage`, `wayfinder`, `handoff`.
  - Must also have `allow_implicit_invocation: false` in `agents/openai.yaml`: `sdd`, `flow`, `arena`, `swarm`.
- `${CLAUDE_PLUGIN_ROOT}` is expanded by Claude Code in skill bodies and hook commands, **not** in prompts sent to subagents or external reviewer CLIs—always pass resolved absolute paths.
- Keep versions synchronized across `.claude-plugin/plugin.json`, `.codex-plugin/plugin.json`, and `README.md` (`**Status:**` and release history), as enforced by `test_plugin_version_matches_readme`.

## Benchmarking & Evals (`evals/`)

- **When benchmarking Claude models, always use the native Claude SDK—do not use the `agy` (Antigravity) runtime.**
  - For any benchmark or A/B evaluation targeting Claude models in this repository, invoke them directly through the native Claude SDK rather than routing through `agy` (e.g., do not run `--runtime agy --model claude-...`).
  - When writing or updating Claude benchmark adapters or scripts under `evals/`, integrate with the native Claude SDK instead of falling back to `agy`.
- Keep eval sandboxes hermetically isolated: filter host `PATH` binaries (`qstack`, `setup.hideCli`), set `QSTACK_USER_FILE=""` to prevent host `~/.claude/qstack.json` leakage, and preserve repository `AGENTS.md` / `repoDocs` across all arms so `A0_vanilla` remains a fair baseline.
- Prefer deterministic state and side-effect graders (`git diff`, `hiddenTests`, worktree state, `fake_gh` logs, `events.jsonl` / `evidence.jsonl`) over brittle natural-language regex assertions.
- Reference `evals/README.md` for CLI usage and `evals/LESSONS.md` for empirical A/B findings and harness engineering criteria.

## Verification & Testing

Run targeted test files while iterating, and run the full verification suite before committing:

```bash
# Full unit test suite (matches .github/workflows/ci.yml)
python3 -m unittest discover -s tests -v

# Validate all eval suites offline (isolated mode)
python3 -I evals/cli.py validate

# Optional: zero-cost end-to-end eval smoke run
python3 -I evals/cli.py run --suite all --arms A0_vanilla,B1_qstack_single --runtime mock --trials 1 --judge mock --out /tmp/qstack-eval-smoke

# Optional: validate Claude plugin manifest (when claude CLI is installed)
claude plugin validate .
```

Targeted test modules:
- `tests/test_qstack.py` — config layering, `doctor`, `hold-check`, skill/packaging self-checks, Codex setup, version sync.
- `tests/test_merge_watch.py` — merge gates, anchor checks, holds, high-risk self-approval, sprint naming.
- `tests/test_board_and_task.py` — `board-sync`, `pull-main`, `task` CLI against temporary git repos.
- `tests/test_evolution.py` — `python3 -I` smoke, reviewer `--probe`, `evidence`, `events`/`stats`, `worktree sweep`, `sync-antigravity`.
- `tests/test_autopilot.py` — `autopilot` state machine, circuit breakers, `trail` ledger, unattended merge gates.
- `tests/test_dashboard.py` — optional `qstack-dashboard` companion plugin discovery/proxy, data snapshot, static HTML build, loopback server.
- `tests/test_evals.py` — eval schema validation, sandbox isolation, graders, stats, reports, compare CLI.
- `tests/test_v090.py` — trusted policy baseline, dynamic shim, `qstack verify` & dirty-tree guard, timing stats, post-merge worktree cleanup.
- `tests/test_v091.py` — auto cross-vendor reviewers, priority resolution, and `reviewers setup`.
- `tests/test_v092.py` — upstream skill check/diff/three-way sync and multi-runtime `qstack upgrade`.
- `tests/test_installer.py` — `lib/tui` widgets/width/color degradation, `qstack install` interactive/flag/dry-run/JSON flows, `qstack init` interactive & `--smart`, `reviewers setup` TUI, and `install.sh` bootstrap checks.
- `tests/test_pm.py` — core `lib/project.py` extraction, `qstack pm` (`status`, `graph`, `trace`, `next`, `reconcile` dry-run & guarded `safe-mechanical` `--apply`), `pm.*` config/doctor checks.
