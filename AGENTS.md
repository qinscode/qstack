# AGENTS.md (`qstack`)

`qstack` is a self-contained, zero-dependency issue-to-merged-PR workflow plugin for coding agents (Claude Code, Codex, and Antigravity). It bundles 30 native engineering skills, always-on rules, a `SessionStart` hook, and a deterministic Python CLI (`bin/qstack`) backed by `lib/`, plus an optional companion plugin (`qstack-dashboard@qstack` under `plugins/qstack-dashboard/`).

## Repository Layout

- `bin/qstack` — Python 3.12+ stdlib CLI entrypoint (`python3 -I` isolated-mode safe).
- `bin/qstack-npx.mjs` & `package.json` — Zero-dependency `npx` wrapper (`npx @qinscode/qstack`) launching `python3 -I bin/qstack` with native TTY pass-through and ephemeral cache persistence (`_npx`, `pnpm dlx`, `bunx`).
- `install.sh` — Zero-dependency POSIX `sh` bootstrap script that checks Python 3.12+, locates/fetches `qstack`, and launches `qstack install`.
- `lib/` — Flat stdlib modules implementing all CLI subcommands (`config`, `adapters`, `tui`, `installer`, `merge`, `board`, `task`, `worktree`, `pull_main`, `reviewers`, `doctor`, `evidence`, `events`, `detail_log`, `autopilot`, `trail`, `tree`, `project`, `pm`, `dashboard_proxy`, `upstream`, `common`).
- `plugins/qstack-dashboard/` — Optional companion plugin (`qstack-dashboard@qstack`) registered in `.claude-plugin/marketplace.json` and `.agents/plugins/marketplace.json`, containing `.claude-plugin/`, `.codex-plugin/`, `bin/qstack-dashboard`, `dashboard_lib/` (`dashboard`, `dashboard_data`, `dashboard_ui`), and `skills/dashboard/`.
- `defaults.json` — Layer-1 schema and default configuration values.
- `.claude/qstack.json` — `qstack`'s own team configuration: this repository ships through the gate it gives other repositories (see Change Process).
- `CHANGELOG.md` — One entry per released version, newest first (see Releases).
- `upstream-skills.json` — Pinned upstream skill baseline for `qstack upstream`.
- `rules/` — Plugin-shipped rules (`session.md`, `codex.md`, `antigravity.md`, `pace.md`, `autonomy.md`, `worker.md`). Note: these are shipped to repos using `qstack`, not project rules for developing `qstack` itself.
- `skills/` — 30 bundled core skills, each with `SKILL.md`, `agents/openai.yaml`, and any companion docs.
- `docs/sdd-guide.md` — Manual 7-stage SDD workflow guide (`qstack:sdd`, `write-spec`, `write-plan`, `execute-plan`) and Manual → Guided → Autonomous progression.
- `hooks/hooks.json` — Claude Code `SessionStart` hook (`python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" session-context`).
- `.claude-plugin/`, `.codex-plugin/`, `.agents/plugins/` — Plugin and marketplace manifests for Claude Code and Codex.
- `evals/` — Zero-dependency A/B benchmarking and evaluation framework (`cli.py`, `runner.py`, `sandbox.py`, `adapters.py`, `graders.py`, `extra_graders.py`, `extra_mock.py`, `deliverable_mock.py`, `runtime_probe.py`, `harvest.py`, `tbench_bridge.py`, `schema.py`, `stats.py`, `report.py`, `compare.py`, `probes/`, `suites/`, `README.md`, `LESSONS.md`).
- `tests/` — Standard-library `unittest` suite (`fake_gh.py` + `test_*.py`).
- `examples/dust-iq/` — Reference real-world monorepo `.claude/qstack.json` and `qstack.local.json`.

## Change Process

How a change reaches `main`. `claude plugin update` and `qstack upgrade` install whatever `main` holds, so `main` is the release channel and every commit on it must already be green.

1. **Never push to `main`.** Every change, however small, goes through a pull request. Reason: on 2026-11-28 direct pushes put three red commits on `main` (`a2cef8d`, the `v0.12.0` release bump; `aed2174`; `74527d1`), and each was installable while red.
2. **Work in a worktree, never in the main checkout.** From the main checkout run `git fetch origin && git worktree add .worktree/<slug> -b <type>/<slug> origin/main` (`.worktree/` is gitignored). The main checkout may hold another session's uncommitted work: do not stash, reset, commit or format a file you did not change.
3. **One concern per PR.** A new command, a fix and a documentation sync are three PRs. A PR that adds a subsystem (see Scope) carries nothing else.
4. **Commit with conventional commits**: `type(scope): summary`, scope = the area changed (`cli`, `merge`, `pm`, `skills`, `evals`, `dashboard`, `ci`, `release`); repository-wide docs take no scope.
5. **Merge with `qstack merge-watch <pr>`**, never `gh pr merge` by hand and never `--auto`. The policy is `merge` in `.claude/qstack.json`, read from `origin/main`: merge commits only, and the PR is green only when the `Core unit tests (Python 3.12)` check is present and every check is `pass` or `skipping`.
6. **Held paths wait for the developer.** `merge-watch` reports `GREEN - not merged` for a PR that touches any of these, and the developer merges it after reading it:

   | Path | Why it is held |
   |---|---|
   | `AGENTS.md`, `CLAUDE.md`, `.claude/`, `.agents/` | The rules agents follow in this repository. |
   | `rules/`, `hooks/` | Shipped into every adopting repository's sessions; a wording change alters what every agent there does. |
   | `defaults.json` | The default of every guardrail and autonomy switch for every adopting repository. |
   | `lib/merge.py`, `lib/config.py` | The merge gate and the trusted-policy loader themselves. |
   | `.github/` | CI is what makes a commit releasable; `Tag release` has `contents: write` and `Publish to npm` has `id-token: write`. |

7. **A red check is compared with `main` before any re-run** (`gh run list --branch main -L 3`). One re-run at most; a second failure is a real failure.

## Scope

`README.md` → Design Philosophy states the bar: *don't orchestrate what agents can reason about, don't introduce complexity without evidence, tighten guardrails in response to real failure modes*. These rules are how a PR is held to it.

1. **A change names the failure it fixes.** The PR body links the incident, issue, eval case (`evals/suites/<suite>.json` case id) or `qstack stats` number that shows the problem. "It would be useful" is not a failure.
2. **Proven core** (changes here are hardening, driven by rule 1): `config`, `merge` (`merge-watch`, `hold-check`), `board`, `task`, `worktree`, `pull_main`, `reviewers`, `evidence` / `verify`, `events` / `stats`, `detail_log` (`pace.detailLog`, `qstack log`; promoted 2027-01-02: 38 `problem.logged` events from `dust-iq` and 16 from `dust-iq-pro`, each on four or more separate days), `tree`, `doctor`, the `session-context` adapters, and the skills `flow`, `task`, `git-commit`, `git-worktree`, `peer-review-code`, `peer-review-prd`. These are the parts with recorded use in an adopting repository (`qstack stats --repo qinscode/dust-iq`, 2026-11-24 → 2026-11-28: 121 `merge_watch.result`, 80 `board.sync`, 75 `evidence.recorded`, 9 `task.start`).
3. **A new subsystem ships as Experimental.** A subsystem is a new `lib/` module, a new top-level `qstack <command>`, a new skill, or a new config section. Experimental means all of:
   - explicit invocation only (`disable-model-invocation: true` and `allow_implicit_invocation: false` for a skill; no call from `flow`, `session-context` or another core command);
   - default off or read-only in `defaults.json`;
   - every run that does something emits an event through `emit_event` (`lib/events.py`), so `qstack stats` can show whether it is used — a subsystem whose use cannot be counted cannot be promoted;
   - a row in the table below, added in the same PR, naming the adopting repository that will use it.
4. **Promote or remove on evidence.** A subsystem leaves the table for the proven core when `qstack stats --all-repos` shows it used in a real adopting repository on at least two separate days. One with no recorded use 30 days after its release is removed, or moved to a companion plugin under `plugins/` the way `qstack-dashboard` was. Nothing new is added on top of an Experimental subsystem before it is promoted.

   | Subsystem | Since | Recorded use (dust-iq, as of 2026-11-28) | Decide by |
   |---|---|---|---|
   | `autopilot`, `trail` (`lib/autopilot.py`, `lib/trail.py`, `skills/autopilot`) | `v0.10.0` (2026-11-27) | 0 `autopilot.start` events | 2026-12-27 |
   | `pm`, `project-manager` (`lib/pm.py`, `lib/project.py`, `skills/project-manager`) | `v0.11.0` (2026-11-28) | 0 `pm.claim` / `pm.reconcile` / `pm.cycle` events; the read-only subcommands (`brief`, `status`, `graph`, `trace`, `next`) emit no event yet, so their use is not measured | 2026-12-28 |
   | `sdd` (`skills/sdd`, `docs/sdd-guide.md`) | `v0.12.0` (2026-11-28) | not measured (a skill emits no event) | 2026-12-28 |
   | `install` TUI, `install.sh`, `npx` entrypoint (`lib/installer.py`, `lib/tui.py`, `bin/qstack-npx.mjs`) | `v0.10.3` (2026-11-28) | not measured | 2026-12-28 |
   | `evals/` deliverable suites and runtime probes | `v0.10.2` (2026-11-28) | dev-time only; judged by whether a `LESSONS.md` finding came from them | 2026-12-28 |
   | `create-verification-skill` (`skills/create-verification-skill`) | `v0.31.0` (2027-01-02) | for `qinscode/dust-iq-pro`, then the phone apps of `Logidata-dev/dust-iq`. Counted by its lines in `pace.trialLog` (`qstack stats` → Trials). `flow` step E uses the `verify-*` skills it makes, and never starts it | 2027-02-01 |
   | `sharpen` (`skills/sharpen`) | `v0.32.0` (2027-01-02) | for `Logidata-dev/dust-iq`. Counted by its lines in `pace.trialLog`. `flow` step B calls it although it is Experimental: the developer asked for that on 2027-01-02 | 2027-02-01 |

5. **`evals/` and `plugins/qstack-dashboard/` never gate the core.** The core CLI (`bin/qstack`, `lib/`) must not import from either — the one hand-off is `lib/dashboard_proxy.py`, which loads the dashboard lazily and only for `qstack dashboard` — and a core PR is not blocked on extending them.

## Releases

A release is a `v<version>` tag on a green `main` commit. The `Tag release` job in `.github/workflows/ci.yml` is the only thing that creates one: on a push to `main` (or `workflow_dispatch` on `main`), after `validate`, `unit-core` and `unit-evals` pass, it reads `version` from `.claude-plugin/plugin.json` and, when no `v<version>` tag exists, creates the tag and a GitHub Release at that commit. Immediately afterward, the `Publish to npm` job publishes `package.json` to npm via Trusted Publishing (GitHub OIDC, `id-token: write`, `--provenance`) whenever that version is not yet on npm. Never create, move or delete a `v*` tag by hand; if either job failed for an infrastructure reason, re-run that job.

1. **Which PRs bump the version.** A PR that changes shipped behaviour (`bin/`, `lib/`, `rules/`, `skills/`, `hooks/`, `defaults.json`, `plugins/`, `install.sh`) bumps it in that PR. A PR that touches only docs, `tests/`, `evals/`, `.github/` or `.claude/` does not.
2. **Which number.** Before `1.0`: minor (`0.x.0`) for a new command, skill or config key, a changed default, or a removed capability; patch (`0.x.y`) for a fix or a wording change that adds nothing.
3. **Where the version is written** (all in the same commit; `test_plugin_version_is_synchronized` in `tests/test_qstack.py` fails otherwise):
   - `"version"` in `.claude-plugin/plugin.json`, `.codex-plugin/plugin.json`, `plugins/qstack-dashboard/.claude-plugin/plugin.json`, `plugins/qstack-dashboard/.codex-plugin/plugin.json` and `package.json`;
   - the `**Status:** `v<version>` (<date>)` line near the top of `README.md`;
   - a new first entry in `CHANGELOG.md`.
4. **The CHANGELOG entry.** Format: ``- **`v<version>` (YYYY-MM-DD)** — <one line: what a user can now do or what changed for them>``, then at most five sub-bullets of at most two sentences each. Write the user-visible change; file lists and implementation detail belong in the PR. Release notes are never written in `README.md` (the same test rejects it).
5. **Rolling back.** There is no un-release: revert the PR with a new PR and bump the patch version, so adopters who upgraded get the fix by upgrading again.
6. **After a release.** Adopters upgrade with `qstack upgrade`; a repository with Antigravity wrappers then runs `qstack sync-antigravity` (`qstack doctor` warns while its `.agents/skills/` wrappers are stale).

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
   - Personal layers (3 & 4) may only set `autonomy`, `reviewers`, and `pace`. Team guardrails (e.g., `merge.agentMerge: "never"`, `merge.holdPaths`, `merge.highRiskPaths`, `pm.maxMode`) must never be weakened by personal config.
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
  - Must have `disable-model-invocation: true` in `SKILL.md` AND `allow_implicit_invocation: false` in `agents/openai.yaml`: `autopilot`, `project-manager`, `write-spec`, `write-plan`, `execute-plan`, `triage`, `wayfinder`, `handoff`, `reframe`, `create-verification-skill`, `sharpen`.
  - Must also have `allow_implicit_invocation: false` in `agents/openai.yaml`: `sdd`, `flow`, `arena`, `swarm`.
- `${CLAUDE_PLUGIN_ROOT}` is expanded by Claude Code in skill bodies and hook commands, **not** in prompts sent to subagents or external reviewer CLIs—always pass resolved absolute paths.
- Keep versions synchronized as listed in Releases → rule 3 (enforced by `test_plugin_version_is_synchronized`).

## Benchmarking & Evals (`evals/`)

- **When benchmarking Claude models, always use the native Claude SDK—do not use the `agy` (Antigravity) runtime.**
  - For any benchmark or A/B evaluation targeting Claude models in this repository, invoke them directly through the native Claude SDK rather than routing through `agy` (e.g., do not run `--runtime agy --model claude-...`).
  - When writing or updating Claude benchmark adapters or scripts under `evals/`, integrate with the native Claude SDK instead of falling back to `agy`.
- Keep eval sandboxes hermetically isolated: filter host `PATH` binaries (`qstack`, `setup.hideCli`), set `QSTACK_USER_FILE=""` to prevent host `~/.claude/qstack.json` leakage, and preserve repository `AGENTS.md` / `repoDocs` across all arms so `A0_vanilla` remains a fair baseline.
- Prefer deterministic state and side-effect graders (`git diff`, `hiddenTests`, worktree state, `fake_gh` logs, `events.jsonl` / `evidence.jsonl`) over brittle natural-language regex assertions.
- Reference `evals/README.md` for CLI usage and `evals/LESSONS.md` for empirical A/B findings and harness engineering criteria.

## Verification & Testing

**Automated testing is delegated to GitHub Actions CI (`.github/workflows/ci.yml`) — do NOT run the unit test suite (`python3 -m unittest ...`) or eval runs locally by default on every change or commit.**

- Push changes to a PR branch (never `main`; see Change Process) and let GitHub Actions CI run the full parallel verification pipeline (`validate`, `unit-core`, `unit-evals`). Inspect results via `gh run list` / `gh run watch` / `gh run view --log-failed` when needed.
- Run tests locally **only** when the user explicitly requests a local test run, or when debugging a specific CI failure that cannot be diagnosed from CI logs alone — and in that case run only the single affected test module rather than the full suite.
- Lightweight instant static sanity checks (no test execution) are fine when editing scripts/configs (e.g., `python3 -m py_compile <file.py>`, `sh -n install.sh`, `node --check bin/qstack-npx.mjs`, `python3 -I evals/cli.py validate`).

GitHub Actions CI pipeline (`.github/workflows/ci.yml`, Python 3.12 on `ubuntu-latest`):
- `validate` — shell & Node entrypoint syntax (`install.sh`, `bin/qstack-npx.mjs`), JSON manifest parsing, and isolated-mode CLI / `evals/cli.py validate` checks.
- `unit-core` — all `tests/test_*.py` modules outside `*evals*.py` (with Node 20 installed so `qstack-npx.mjs` tests always run).
- `unit-evals` — `tests/test_evals.py` and `tests/test_deliverable_evals.py`.

On-demand local commands (only when explicitly requested or debugging a CI failure):

```bash
# Single targeted test module
python3 -m unittest tests/test_qstack.py -v

# Full unit test suite (executed automatically by .github/workflows/ci.yml)
python3 -m unittest discover -s tests -v

# Validate all eval suites offline (isolated mode)
python3 -I evals/cli.py validate

# Optional: validate Claude plugin manifest (when claude CLI is installed)
claude plugin validate .
```

Where a test goes and what it must cover:

- A new test goes in `tests/test_<module>.py`, named after the `lib/` module it covers (`lib/merge.py` → `tests/test_merge_watch.py`, `lib/pm.py` → `tests/test_pm.py`); create the file when it does not exist. `tests/test_v090.py`, `tests/test_v091.py`, `tests/test_v092.py` and `tests/test_evolution.py` are grab-bags named after a release: add nothing to them, and move a test to its module's file when you change it.
- A new CLI subcommand has at least one test for success, one for each refusal it can print, and one for a usage error (exit `2`).
- A guard (code that decides whether to merge, write to GitHub, delete, or trust a file) has one test per refusal reason, and each fails closed: unreadable input, a missing field or a failed `gh` call must refuse, not pass.
- Tests run against temporary git repositories and `tests/fake_gh.py`; none may call the real `gh`, the network, or `~/.claude/`.

Test modules (for targeted debugging when needed):
- `tests/test_qstack.py` — config layering, `doctor`, `hold-check`, skill/packaging self-checks, Codex setup, version sync.
- `tests/test_merge_watch.py` — merge gates, anchor checks, holds, high-risk self-approval, sprint naming.
- `tests/test_board_and_task.py` — `board-sync`, `pull-main`, `task` CLI against temporary git repos.
- `tests/test_worktree.py` — `worktree sweep --merged` refusals, background cleanup after `pull-main`, sweep lock and interruption.
- `tests/test_detail_log.py` — `pace.detailLog` on and off, what a command log leaves out, `gh.retry`, `qstack log`, and their `stats`.
- `tests/test_adapters.py` — `session-context` for Antigravity, `sync-antigravity`, what an upgrade changes in the wrappers.
- `tests/test_evolution.py` — `python3 -I` smoke, reviewer `--probe`, `evidence`, `events`/`stats`, `worktree sweep`, effective facts in `session-context`.
- `tests/test_autopilot.py` — `autopilot` state machine, circuit breakers, `trail` ledger, unattended merge gates.
- `tests/test_dashboard.py` — optional `qstack-dashboard` companion plugin discovery/proxy, data snapshot, static HTML build, loopback server.
- `tests/test_evals.py` — eval schema validation, sandbox isolation, graders, stats, reports, compare CLI.
- `tests/test_deliverable_evals.py` — deliverable feature/webapp eval suites, anti-leakage `git_replay`, runtime probes, and `harvest-pr`.
- `tests/test_v090.py` — trusted policy baseline, dynamic shim, `qstack verify` & dirty-tree guard, timing stats, post-merge worktree cleanup.
- `tests/test_v091.py` — auto cross-vendor reviewers, priority resolution, and `reviewers setup`.
- `tests/test_v092.py` — upstream skill check/diff/three-way sync and multi-runtime `qstack upgrade`.
- `tests/test_installer.py` — `lib/tui` widgets/width/color degradation, `qstack install` interactive/flag/dry-run/JSON flows, `qstack init` interactive & `--smart`, `reviewers setup` TUI, and `install.sh` bootstrap checks.
- `tests/test_pm.py` — core `lib/project.py` extraction, `qstack pm` (`brief`, `status`, `graph`, `trace`, `next`, `reconcile` dry-run & `--plan-digest` guarded `safe-mechanical` `--apply`, `claim`/`heartbeat`/`release`/`claims`, `cycle`), tiered `pm.maxMode`/`autonomy.pmMode` clamping, and `pm.*` config/doctor checks.
