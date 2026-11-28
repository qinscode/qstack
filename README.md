# qstack

**A self-contained, configurable issue-to-merged-PR workflow plugin for coding agents.**

`qstack` separates **how software gets shipped** from **what is true about your repository** and **how much autonomy you personally grant an agent**:

- **The plugin (`qstack`)** holds the workflow, 28 native engineering skills, pace & autonomy rules, and a zero-dependency Python CLI (`bin/qstack`) that turns fragile prose steps into tested, deterministic commands. An optional companion plugin (`qstack-dashboard@qstack`) adds the local project progress dashboard when desired.
- **The team file (`.claude/qstack.json`)** holds your repository's facts and guardrails (docs, test commands, commit scopes, board fields, merge rules, held paths).
- **Your personal file (`~/.claude/qstack.json` or `.claude/qstack.local.json`)** holds how far the agent goes without asking — and can **never** relax a team guardrail.

> **Status:** `v0.13.1` (2026-11-28) · **License:** MIT · **Dependencies:** Zero external Claude plugins (`python3` 3.12+ stdlib only) · **Repo:** `qinscode/qstack` (private)

## Table of contents

- [Why qstack?](#why-qstack)
- [Design Philosophy & Architecture](#design-philosophy--architecture)
- [How it works (Lifecycle & Tiers)](#how-it-works-lifecycle--tiers)
- [Requirements](#requirements)
- [Install & Upgrade](#install--upgrade)
- [Quick start: Set up a project](#quick-start-set-up-a-project)
- [Daily usage cookbook](#daily-usage-cookbook)
- [Skill catalog (28 built-in + 1 optional)](#skill-catalog-28-built-in--1-optional)
- [Configuration](#configuration)
- [The `qstack` CLI](#the-qstack-cli)
- [Safety guarantees](#safety-guarantees)
- [Replacing the task or ship skill](#replacing-the-task-or-ship-skill)
- [How rules reach an agent](#how-rules-reach-an-agent)
- [Repository layout & Development](#repository-layout--development)
- [Troubleshooting](#troubleshooting)
- [Release history](#release-history)
- [Attribution](#attribution)

---

## Why qstack?

Most agent workflows break down in four predictable ways:

1. **Repo hardcoding.** Skills hardcode branch names, `pnpm` vs `dotnet`, project board numbers, or doc paths, so they cannot move between repositories. → `qstack` reads every project fact from `.claude/qstack.json`, and skips any `null` capability cleanly instead of guessing.
2. **Prose-driven destructive commands.** Asking an LLM to re-type 40 lines of bash + GraphQL for CI merge gates, Sprint field updates, worktree creation, or folder archiving eventually drops an ID, swallows a flag, or merges on a cancelled check. → `qstack` moves every mechanical step into tested stdlib Python commands (`merge-watch`, `board-sync`, `pull-main`, `task`, `hold-check`, `worktree-leftovers`).
3. **Orchestration overhead.** Uncapped reviewer subagents, cold Workflow fan-outs, and repeated full-suite test runs easily burn hours without shipping a browser-testable PR. → `qstack` enforces incident-backed pace rules (`rules/pace.md`), stage budgets, and explicit opt-in fan-outs (`arena`, `swarm`).
4. **Plugin sprawl & override layers.** Wrapping another plugin's locked skills through cache resolvers creates brittle override rules and duplicates slash commands. → Since `v0.4.0`, `qstack` bundles all 28 core engineering skills natively with zero external plugin dependencies (while keeping the visual dashboard as an optional companion plugin, `qstack-dashboard@qstack`).

---

## Design Philosophy & Architecture

`qstack` is a lightweight, runtime-agnostic, evidence-driven engineering harness — not a heavyweight agent orchestration platform:

> Don't duplicate state.  
> Don't orchestrate what agents can reason about.  
> Don't delegate what code can guarantee.  
> Don't introduce complexity without evidence.

### Stateless Control Plane (Single Source of Truth)

`qstack` does **not** maintain a separate authoritative workflow database or `run-state.json`. Instead, it reads, reconciles, and enforces gates against **derived state** computed directly from the systems that already hold ground truth:

| State domain | Single Source of Truth |
|---|---|
| **Code & branches** | Git commits & linked worktrees |
| **Requirements & design** | GitHub Issues & requirement/design docs |
| **Task progress** | GitHub Projects (`Status`, `Sprint`) |
| **Session resume notes** | Task Note issue comments (`qstack task note`) |
| **Review & test verification** | SHA-bound evidence ledger (`evidence.jsonl` via `qstack verify` / `evidence`) |
| **CI status** | GitHub Actions / check runs |
| **Delivery state** | GitHub Pull Requests (`merge-watch`) |
| **Run telemetry** | Append-only event log (`events.jsonl`) |
| **Architecture decisions** | ADRs (`docs/adr/`) |
| **Engineering knowledge** | Repository knowledge notes & rules (`docs/knowledge/`, `.claude/rules/`) |
| **Security & merge policy** | Trusted team baseline (`origin/<defaultBranch>:.claude/qstack.json`) |

### Responsibility Boundaries

- **The coding agent decides *how***: understands requirements, designs changes, writes code/tests, and chooses next steps.
- **`qstack` decides *what is allowed* and executes mechanics**: enforces trusted policies, guards merges/holds/clean-tree checks, and runs deterministic Git/GitHub CLI operations.
- **Git and GitHub record *what actually happened***: if you merge a PR on GitHub.com or switch between Claude Code, Codex, and Antigravity, the truth stays intact without any local state file drifting out of sync.

### Core Principles

1. **Single Source of Truth** — Never duplicate authoritative state already owned by Git or GitHub.
2. **Stateless Orchestration** — Compute derived state on demand (`task status`, `merge-watch`, `worktree sweep`) instead of persisting fragile workflow state machines.
3. **Deterministic Operations vs. Probabilistic Reasoning** — Leave judgement calls to the model; move error-prone mechanics (`merge-watch`, `board-sync`, `pull-main`, `verify`, `reviewers`) into tested CLI code.
4. **Evidence-Driven Delivery** — Gate merges on real SHA-bound execution (`qstack verify`) and check buckets rather than model self-reports.
5. **Runtime Agnostic** — Works uniformly across Claude Code, Codex (CLI & Desktop), and Antigravity without locking into one agent runtime.
6. **Repository Native** — Conventions, requirements, ADRs, and learned traps live as plain files inside the repository.
7. **Human Sovereignty** — Developers can inspect, pause, override, or finish any step manually at any time.
8. **Minimal Ceremony** — Scale process by change tier (`Small` / `Medium` / `Large`); never let workflow overhead exceed its engineering value.
9. **Progressive Hardening** — Tighten guardrails in response to real failure modes rather than speculative harness theory.
10. **Zero External Dependencies** — Standard-library Python 3.12+ and Markdown only; no runtime packages, brokers, or external plugin dependencies.

### Explicit Non-Goals

To keep complexity low and avoid fighting Git/GitHub as sources of truth, `qstack` explicitly **does not** aim to build:

- a mandatory central workflow database (`workflow.db`) duplicating Git/GitHub task state across ordinary sessions (opt-in `qstack:autopilot` keeps only disposable per-run breaker state and append-only `decisions.tsv` trails for bounded autonomous loops, and `qstack pm` stores only disposable local TTL claim leases under `<git-common-dir>/qstack/pm/claims/`);
- a DAG scheduler or multi-tenant orchestration server;
- a hosted evaluation SaaS or persistent backend web service (`evals/` is a dev-time stdlib A/B harness for testing `qstack` itself, and the optional `qstack-dashboard` companion plugin is a local HTML/loopback projection over Git, GitHub, and local logs with zero remote writes by default, optional guarded local writes/worktree sweep, and team-opt-in guarded GitHub writes via `dashboard.allowGitHubWrites`);
- custom approver-identity verification (teams needing multi-person approval enforcement should use GitHub Branch Protection, Required Reviews, and Rulesets).

---

## How it works (Lifecycle & Tiers)

```mermaid
flowchart LR
    I["Issue / Idea"] --> S["1. Size tier<br/>Small / Medium / Large"]
    S --> A["A. Start<br/>qstack task start"]
    A --> B["B. Spec<br/>write-spec or req+design doc"]
    B --> C["C. Large Spec Gates<br/>grilling + domain-modeling<br/>→ peer-review-prd"]
    C --> D["D. Split (if >1 PR)<br/>write-plan"]
    D --> E["E. Implement<br/>tdd → targeted tests<br/>→ code-review"]
    E --> F["F. Independent Peer Review<br/>peer-review-code"]
    F --> G["G. Reconcile Spec"]
    G --> H["H. 7-Lens Retro"]
    H --> Ship["I. Ship<br/>pr → git-commit<br/>board-sync → merge-watch → pull-main"]
    Ship --> Done["J. Close Out<br/>qstack task done"]
```

`qstack:flow` scales ceremony to the size of the change. Where your repository's own `docs.workflow` defines a step table, your repository wins.

| Flow step | Small | Medium | Large |
|---|:-:|:-:|:-:|
| **A. Start** (`task start #n` / `git-worktree`) | worktree only (or issue if named) | ✓ | ✓ |
| **B. Spec** | PR description | issue body (`qstack:write-spec`) | requirement + design docs |
| **C. Spec review gates** (`grilling` + `domain-modeling` → `peer-review-prd`) | — | — | ✓ |
| **D. Split** (`qstack:write-plan`) | — | if warranted | if warranted |
| **E. Implement** (`tdd` → targeted tests → `code-review`) | inline + regression `tdd` | ✓ | ✓ (or `execute-plan`) |
| **F. `peer-review-code`** (runs cross-vendor `reviewers.default: ["auto"]`) | — | ✓ | ✓ |
| **G. Reconcile requirement doc** | — | — | ✓ |
| **H. Compound (7-lens retro)** | ✓ | ✓ | ✓ |
| **I. Ship** (`qstack:pr` → `git-commit` → `merge-watch` → `pull-main`) | ✓ | ✓ | ✓ |
| **J. Close out** (`task done`) | if issue exists | ✓ | ✓ |

---

## Requirements

- **Claude Code**, **Codex CLI / Desktop**, or **Antigravity** (Claude plugins do not load in `claude.ai/code` cloud sessions or WSL sessions of the desktop app).
- **`git`**, **`gh`** (authenticated via `gh auth login`; `2.45+` recommended for GitHub Projects v2 and `subIssuesSummary`), and **`python3` 3.12+** (standard library only — no `pip install` or `venv`).
- **Zero external plugin dependencies** — install `qstack` alone.
- **Optional: `codex`, `agy` (Antigravity CLI), and/or `claude`** for `peer-review-code`, `peer-review-prd`, `codex-discuss`, and `codex-debug`. Defaults to `reviewers.default: ["auto"]`, which automatically avoids the current host runtime and picks the highest-priority enabled & installed CLI (`reviewers.priority` / `priorityByRuntime`). Customize anytime with `qstack reviewers setup`.

---

## Install & Upgrade

### Interactive CLI installer (Recommended)

Launch the zero-dependency interactive terminal installer (`qstack install`) to auto-detect installed runtimes (`Claude Code`, `Codex`, `Antigravity`), wire `~/.local/bin/qstack`, optionally include `qstack-dashboard`, configure cross-vendor reviewers & autonomy presets, initialize `.claude/qstack.json`, and run `qstack doctor` in one guided flow:

```bash
# Via npx (zero npm dependencies; requires Node 18+ and Python 3.12+):
npx github:qinscode/qstack
npx github:qinscode/qstack --dry-run
npx github:qinscode/qstack doctor

# From a local clone:
./install.sh
# Or directly via the CLI (supports --yes / --dry-run / --json for automation):
qstack install
qstack install --dry-run
qstack install --yes --runtimes claude,codex --with-dashboard --autonomy balanced

# First-time bootstrap on a fresh machine (private repo via gh, or public git):
gh api repos/qinscode/qstack/contents/install.sh -H "Accept: application/vnd.github.raw" | sh
```

### First-time install (manual per-runtime)

Each developer installs the plugin once (the repository is private, so you need read access via `gh auth login` or an SSH key with no passphrase prompt):

```bash
claude plugin marketplace add qinscode/qstack
claude plugin install qstack@qstack
```

### Optional: Install the Project Dashboard (`qstack-dashboard`)

The visual project progress dashboard (`qstack-dashboard`) is packaged as a separate optional companion plugin in the same `qstack` marketplace so core installs stay lean:

```bash
# Claude Code
claude plugin install qstack-dashboard@qstack

# Codex (CLI & Desktop)
codex plugin add qstack-dashboard@qstack

# Antigravity (explicit opt-in; also included automatically when qstack-dashboard is installed)
qstack sync-antigravity --repo /path/to/repo --with-dashboard
```

Once installed, both `qstack dashboard [serve|build|data]` (lazily proxied by `bin/qstack`) and the `qstack-dashboard:dashboard` skill work automatically. `qstack upgrade` also updates `qstack-dashboard@qstack` whenever it is installed. Without it, `qstack init` omits the `dashboard` config section and `qstack dashboard` prints install instructions.

### Upgrading (`qstack upgrade` + manual upstream sync)

Check whether a newer `qstack` version exists on GitHub, or update Claude Code, Codex, `~/.local/bin/qstack`, and Antigravity wrappers in one command:

```bash
qstack upgrade --check               # compare installed vs GitHub version (read-only)
qstack upgrade --repo /path/to/repo  # update Claude + Codex + shim + .agents/skills/
```

Manual equivalent for Claude Code only:

```bash
claude plugin marketplace update qstack
claude plugin update qstack@qstack
```

#### Syncing upstream skill improvements (`qstack upstream`)

Tracked absorbed skills and their upstream commit/tag baseline live in [`upstream-skills.json`](upstream-skills.json). Check periodically on demand, inspect pure upstream diffs, and 3-way merge (`git merge-file`) without overwriting `qstack`'s `.claude/qstack.json` customizations:

```bash
qstack upstream check                       # compare pinned upstream release/commit vs latest
qstack upstream diff                        # print pure upstream diffs for changed skills
qstack upstream sync                        # dry-run 3-way merge classification (CLEAN/CONFLICT/ADD)
qstack upstream sync --apply                # inside a qstack clone/worktree: write merges & update pin if clean
```

Because `v0.4.0` bundles all required engineering skills natively, projects that do not require
`mattpocock-skills` can uninstall it at user scope (`claude plugin uninstall mattpocock-skills@claude-plugins-official`).
If a repository's tracked `.claude/settings.json` enables `mattpocock-skills` at project scope or
its workflow document mandates `/mattpocock-skills:code-review`, keep it installed for that team
until the repository itself migrates.

### Enabling for a whole team

A project can announce the marketplace and enable `qstack` in its tracked `.claude/settings.json` (each developer still runs the one-time install command after accepting the folder's trust dialog):

```json
{
  "extraKnownMarketplaces": {
    "qstack": { "source": { "source": "github", "repo": "qinscode/qstack" } }
  },
  "enabledPlugins": { "qstack@qstack": true }
}
```

### Developing against a local clone

```bash
claude --plugin-dir ~/Projects/qstack
```

### Install on Codex (CLI & Desktop)

`qstack` ships native Codex plugin metadata (`.codex-plugin/plugin.json` + `.agents/plugins/marketplace.json`) and `agents/openai.yaml` files across all 28 core skills (plus the optional `qstack-dashboard@qstack` companion plugin):

```bash
codex plugin marketplace add qinscode/qstack --ref main
codex plugin add qstack@qstack
# Optional: codex plugin add qstack-dashboard@qstack
python3 -I ~/.codex/plugins/cache/qstack/qstack/*/bin/qstack setup-codex
```

`qstack setup-codex` creates a stable `~/.local/bin/qstack` shim and idempotently registers `qstack session-context --runtime codex --format codex-hook` in `~/.codex/hooks.json` (preserving existing hooks). When running inside Codex as the main runtime, prefer `--select claude` or `--select antigravity` (or set `reviewers.default` in personal config) so peer review stays cross-vendor.

### Install / Sync on Antigravity

Generate live `.agents/skills/` wrappers for the 19 core model-invocable skills (automatically skipping and cleaning the 9 `disable-model-invocation: true` manual-only skills because Antigravity has no invocation lock yet) and idempotently wire `qstack` into `.agents/hooks.json`. Pass `--with-dashboard` (or install `qstack-dashboard@qstack`) to also sync the optional `dashboard` skill:

```bash
python3 -I ~/.claude/plugins/cache/qstack/qstack/*/bin/qstack sync-antigravity --repo /path/to/repo
# Include the optional dashboard skill:
python3 -I ~/.claude/plugins/cache/qstack/qstack/*/bin/qstack sync-antigravity --repo /path/to/repo --with-dashboard
```

---

## Quick start: Set up a project

Run these from the project's **main checkout** (`qstack` below stands for `python3 -I <plugin folder>/bin/qstack`):

1. **Generate the starter config** (never overwrites an existing file):
   ```bash
   qstack init
   ```
2. **Fill in your project's facts** in `.claude/qstack.json`. Leave anything your project does not have as `null` (or delete the key) — skills skip `null` capabilities cleanly. See [`examples/dust-iq/qstack.json`](examples/dust-iq/qstack.json) for a full real-world monorepo configuration.
3. **Validate the config against the repo:**
   ```bash
   qstack doctor
   ```
   Checks that every configured path exists, regexes in `merge.holdPaths` compile, `task.skill` / `ship.skill` resolve, `board.sprint` formats today's sprint, and `gh` / `codex` are on `PATH`. Exits `1` on any `FAIL`.
4. **Commit `.claude/qstack.json`.** If your `.gitignore` ignores `.claude/*`, add `!.claude/qstack.json` and keep `.claude/qstack.local.json` ignored.
5. **Optional — set your personal autonomy** in `<main checkout>/.claude/qstack.local.json` (gitignored; automatically shared across all worktrees) or `~/.claude/qstack.json` (all projects). See [`examples/dust-iq/qstack.local.json`](examples/dust-iq/qstack.local.json).

**Solo / trial mode (no repo edits):** keep `.claude/qstack.json` untracked in your main checkout (add it to `.git/info/exclude`). Every worktree without its own tracked file automatically reads the main checkout's copy. You can also test any file without copying it:

```bash
QSTACK_TEAM_FILE=/path/to/qstack.json QSTACK_LOCAL_FILE=/path/to/qstack.local.json qstack doctor
```

---

## Daily usage cookbook

### 1. Run manual step-by-step SDD (`qstack:sdd`)

Prefer hands-on, human-gated control at every stage (getting started with SDD or working on a sensitive change)? Run one stage at a time with explicit checkpoints — supporting both GitHub Issues and local `.scratch/<slug>/` Markdown files (see [`docs/sdd-guide.md`](docs/sdd-guide.md)):

```text
sdd: add CSV export to the weekly report page   # start at Stage 1 (Brainstorm) and stop at each gate
sdd #42                                         # inspect live progress for issue #42 and resume
sdd next                                        # advance exactly one stage (or one slice in TDD)
sdd spec | worktree | plan | implement | review | ship
```

Or call the individual atomic skills directly in order: `grilling` → `/qstack:write-spec` → `task start` / `git-worktree` → `/qstack:write-plan` → `/qstack:execute-plan` (`tdd`) → `code-review` → `pr` + `/qstack:git-commit`.

### 2. Run the automated issue-to-merged-PR flow (`qstack:flow`)

Once you want one command to drive the whole pipeline (with your personal `balanced` or `autonomous` switches), ask explicitly by name (ordinary coding requests never trigger `flow`):

```text
flow #42
flow: add CSV export to the weekly report page
```

### 3. Manage issues & worktrees directly

```text
task list                                  # my open issues grouped by board Status
task start #42                             # create/reuse worktree, set up local files, assign @me, set board In Progress
task status                                # title, board Status, ACs, spec status, latest progress note
task note "Done: API. Next: UI tests."     # update the issue's single status comment in place
task note --milestone "PR #99 merged."     # append a permanent timeline milestone comment
task done                                  # verify PR, promote & archive .work/<N>/, post final note
qstack dashboard                           # open project-scoped live progress dashboard (127.0.0.1; requires optional qstack-dashboard)
qstack dashboard build                     # export self-contained static HTML snapshot to dashboard.outputPath (requires optional qstack-dashboard)
```

### 4. Ship verified changes

```text
/qstack:git-commit                         # format → logical commits → push → issue → PR → board-sync → merge-watch → pull-main
```

### 5. Standalone engineering skills

- **Find expert terminology before speccing:** `/qstack:reframe` (maps a vague idea to 8–12 verified expert terms and neighboring-field analogies)
- **Stress-test a design or terminology:** `grill this design` (`qstack:grilling` + `qstack:domain-modeling`)
- **Two-axis review against standards & spec:** `review this branch against origin/main` (`qstack:code-review`)
- **Independent multi-model peer review & collaboration:** `peer review this diff` (`qstack:peer-review-code` — uses `reviewers.default`, or specify `antigravity`, `codex`, or both in parallel), `peer review this spec` (`qstack:peer-review-prd`), `discuss X with codex` (`qstack:codex-discuss`), `codex debug this` (`qstack:codex-debug`)
- **Hard bug / perf regression:** `diagnose why export times out` (`qstack:diagnosing-bugs`)
- **Portfolio audit & next-task coordination:** `/qstack:project-manager` (`pm brief`, `pm cycle`, `pm reconcile` — single-fetch portfolio health, DAG/traceability audit, tiered autonomy capped by `pm.maxMode`, and two-layer task claim leases)
- **Multi-session foggy initiative:** `/qstack:wayfinder`
- **Explicit opt-in fan-outs & autonomous loops:** `/qstack:autopilot` (`poteto-mode`-inspired guarded autonomous loop with `decisions.tsv` audit trail, hard circuit breakers, pause/pickup, and cross-model trail audit), `/qstack:arena` (compare up to N candidates at the same task), `/qstack:swarm` (parallel workers over independent slices)

---

## Skill catalog (28 built-in + 1 optional)

### Orchestration & delivery

| Skill | Invocation | What it does |
|---|---|---|
| `qstack:sdd` | Explicit (`sdd: ...` / `sdd #n` / `sdd next`) | Manual, human-gated 7-stage SDD workflow (Brainstorm → Write Spec → Worktree → Write Plan → Execute Plan via TDD → Review & Verify → Ship), pausing after every stage and supporting both GitHub Issues and local `.scratch/` Markdown files ([`docs/sdd-guide.md`](docs/sdd-guide.md)). |
| `qstack:flow` | Explicit (`flow #n` / `flow: ...`) | Drives one change end-to-end across tiers (size → start → spec → gates → implement → reviews → retro → ship → close-out). |
| `qstack:autopilot` | Manual (`/qstack:autopilot`, `autopilot #n`, `autopilot pause/resume`) | Guarded `poteto-mode`-inspired autonomous front door & router (`autonomous-run`, `pause-safely`, `session-pickup`) backed by `qstack autopilot`, `qstack trail`, hard circuit breakers, cross-model trail auditing, and `merge-watch --unattended` (`disable-model-invocation: true`). |
| `qstack:project-manager` | Manual (`/qstack:project-manager`, `pm brief`, `pm status`, `pm next`, `pm reconcile`, `pm cycle`) | Stateless portfolio coordinator backed by deterministic `qstack pm` CLI (`brief`, `status`, `graph`, `trace`, `next`, `reconcile`, `claim`, `heartbeat`, `release`, `claims`, `cycle`). Runs single-fetch health, DAG, traceability, and plan-bound drift audits, honors trusted `pm.maxMode` / `autonomy.pmMode` tiered autonomy and `pm.requireApprovalFor` gates, manages claim leases, and routes work to native `qstack:*` skills (`disable-model-invocation: true`). |
| `qstack:git-commit` | Explicit (`/qstack:git-commit`) or `flow` step I | Formats, splits logical commits with legal scopes, pushes, links/creates issue, opens PR, runs `board-sync`, `merge-watch`, `pull-main`, and `task done`. |
| `qstack:task` | Model-invocable & slash | Thin wrapper over `qstack task`: `list`, `start #n`, `status`, `note` (`--milestone`), and `done` (`--archive`, `--allow-merged`, `--pr`). |
| `qstack:git-worktree` | Model-invocable & slash | Creates/repairs worktrees with gitignored local files (`localFilesScript`) and dependencies, plus guarded teardown that protects `.claude/worktrees/` desktop sessions. |

### Planning, specs & domain modeling

| Skill | Invocation | What it does |
|---|---|---|
| `qstack:reframe` | Manual (`/qstack:reframe`) | Teaches the expert vocabulary and neighboring-field analogies for what you are building, verifies citations, and rewrites your description before spec or domain modeling (`disable-model-invocation: true`). |
| `qstack:grilling` | Model-invocable & slash | Design-tree frontier grilling in rounds; supports interactive mode or autonomous spec-gate mode per `autonomy.selfAnswerSpecGates`. |
| `qstack:domain-modeling` | Model-invocable & slash | Sharpens domain terms, maintains `GLOSSARY.md` inline (no implementation detail), and records ADRs only when the 3-part bar holds. |
| `qstack:write-spec` | Manual (`/qstack:write-spec`) or via explicit `sdd` / `flow` | Synthesises conversation context into a structured spec (with seams, `AC-nn`, and Out of Scope) on a GitHub Issue or local `.scratch/<slug>/spec.md` (`disable-model-invocation: true`). |
| `qstack:write-plan` | Manual (`/qstack:write-plan`) or via explicit `sdd` / `flow` | Breaks a spec into vertical tracer-bullet slices (or expand–contract batches for wide refactors) with blocking edges on GitHub sub-issues or local `.scratch/<slug>/issues/` (`disable-model-invocation: true`). |
| `qstack:wayfinder` | Manual (`/qstack:wayfinder`) | Charts multi-session foggy initiatives as a shared map of HITL/AFK decision tickets (`research`, `prototype`, `grilling`, `task`). |
| `qstack:triage` | Manual (`/qstack:triage`) | Moves issues and external PRs through triage roles, verifies claims, writes durable `AGENT-BRIEF.md` briefs, and maintains `.out-of-scope/`. |

### Implementation, review & PR authoring

| Skill | Invocation | What it does |
|---|---|---|
| `qstack:tdd` | Model-invocable & slash | Vertical red–green TDD at pre-agreed seams (`tests.md`, `mocking.md`), naming proven ACs per `spec.acceptanceIdFormats`. |
| `qstack:codebase-design` | Model-invocable & slash | Shared deep-module vocabulary (`module`, `interface`, `depth`, `seam`, `adapter`, `leverage`, `locality`), plus `DEEPENING.md` and `DESIGN-IT-TWICE.md`. |
| `qstack:execute-plan` | Manual (`/qstack:execute-plan`) or via explicit `sdd` / `flow` | Executes a spec plan either step-by-step via `qstack:tdd` (one unblocked slice per human checkpoint) or across parallel worktree subagents onto one integration branch (`disable-model-invocation: true`). |
| `qstack:code-review` | Model-invocable & slash | Parallel two-axis review: **Standards** (`CODING_STANDARDS.md` + Fowler smell baseline) and **Spec** (issue/requirement alignment). |
| `qstack:pr` | Model-invocable & slash | High-signal PR bodies with visual summaries (pseudocode, trees, Mermaid, diffs), before/after evidence, Merge Danger, and `## AC → evidence`. |

### Independent peer reviewers & collaborators (multi-model)

| Skill | Invocation | What it does |
|---|---|---|
| `qstack:peer-review-code` | Model-invocable & slash | Independent static code review over a diff via `codex`, `antigravity` (`agy`), or multiple models in parallel (`reviewers.default` + per-run `--select`); every finding carries a verifiable check, and multi-model runs reconcile consensus vs disagreements. |
| `qstack:peer-review-prd` | Model-invocable & slash | Independent multi-model adversarial review of requirement + design documents (or medium-tier issue specs) cross-checked against the actual codebase. |
| `qstack:codex-discuss` | Model-invocable & slash | Peer-engineer technical consultation on architecture choices, trade-offs, and plan sanity checks. |
| `qstack:codex-debug` | Model-invocable & slash | Independent background root-cause hunt (optionally fanning out across models) with systematic debugging references. |

### Diagnostics, research, fan-outs & handoff

| Skill | Invocation | What it does |
|---|---|---|
| `qstack:diagnosing-bugs` | Model-invocable & slash | 6-phase discipline for hard bugs & perf regressions: tight red feedback loop → minimise → falsifiable hypotheses → targeted probes → regression test → cleanup. |
| `qstack:research` | Model-invocable & slash | Background primary-source investigation saved as a cited Markdown note under `docs.knowledgeDir` or `.work/<n>/`. |
| `qstack:arena` | Explicit opt-in only | Runs parallel candidates on the same task, scores with an independent judge, grafts the best parts, and logs cost to `pace.trialLog`. |
| `qstack:swarm` | Explicit opt-in only | Fans out capped parallel workers across independent slices and returns one consolidated report. |
| `qstack:handoff` | Manual (`/qstack:handoff`) | Compacts the session into a redacted handoff doc in `$TMPDIR` with suggested `qstack:*` skills and a reminder to post `task note`. |

### Optional companion plugin (`qstack-dashboard@qstack`)

| Skill | Invocation | What it does |
|---|---|---|
| `qstack-dashboard:dashboard` | Model-invocable & slash (optional install) | Aesthetics-first project-scoped progress dashboard (`qstack dashboard` / `qstack-dashboard`): live local server + static HTML export featuring Gantt timeline, Sprint burndown/burnup, status/merge donuts, delivery funnel, weekly velocity, team workload, 12-week heatmap, board, specs, roadmap, Wayfinder, worktrees, autopilot trails, and evidence. |

---

## Configuration

Four layers, later wins. Run `qstack sources` to see which files were loaded and `qstack config` to inspect the merged JSON.

```
1. <plugin>/defaults.json                     (built-in defaults)
2. <checkout>/.claude/qstack.json             (tracked team facts, constraints, default autonomy)
3. ~/.claude/qstack.json                      (personal across all projects: autonomy / reviewers / pace ONLY)
4. <main checkout>/.claude/qstack.local.json  (personal for this repo, gitignored: autonomy / reviewers / pace ONLY)
```

- **Objects merge key by key; lists replace.**
- **Team guardrails cannot be weakened personally.** Any team section placed in layer 3 or 4 is ignored with a warning; `merge.agentMerge: "never"` forces `autonomy.mergeOnGreen` and `autonomy.unattendedMerge` to `false`, and `pm.maxMode` clamps `autonomy.pmMode`.
- **Worktree-transparent.** Layer 4 is always read from `repo.mainCheckout`; layer 2 falls back to `repo.mainCheckout` when a worktree has no `.claude/qstack.json` of its own.
- **Null means absent.** A `null` key disables the dependent step cleanly without guessing. Unknown keys emit a warning on stderr so typos are caught immediately.

### Team sections

| Key | Meaning | Example |
|---|---|---|
| `repo.slug`, `repo.defaultBranch` | Auto-detected from `git remote get-url origin` and `origin/HEAD` when `null`. | `"acme/widgets"`, `"main"` |
| `docs.workflow` | Project workflow document (tiers, steps, knowledge routing). Wins over `flow`. | `"docs/agents/workflow.md"` |
| `docs.issueTracker`, `docs.triageLabels`, `docs.domain` | Project tracker operations, triage label mapping, and domain/glossary/ADR rules. | `"docs/agents/domain.md"` |
| `docs.glossary`, `docs.adrDir`, `docs.codingStandards`, `docs.knowledgeDir`, `docs.rulesDir` | Paths for glossary, ADRs, coding standards, findings, and path-scoped agent rules. | `"GLOSSARY.md"`, `"docs/adr"` |
| `docs.changePolicy` | Document defining high-risk changes and self-approval triggers. | `"docs/security/change-policy.md"` |
| `spec.tierRules` | Mechanical large-tier trigger document (`null` uses generic defaults in `flow`). | `"docs/requirements/README.md"` |
| `spec.mediumTemplate` | Issue template whose headings medium-tier specs preserve. | `".github/ISSUE_TEMPLATE/feature.yml"` |
| `spec.large.*` | Requirement/design dirs, contracts, templates, ID/title/issue patterns, and `verifyCommand`. | `"verifyCommand": "pnpm requirements verify"` |
| `spec.acceptanceIdFormats` | Legal formats for naming proven ACs in tests. | `["#<issue> AC-nn"]` |
| `spec.maxRequirementLines`, `spec.maxDesignLines` | Size stop-signals at which `flow` splits instead of writing more. | `400`, `800` |
| `task.skill` | Task skill invoked by `flow` (`qstack:task` or a project-local skill name). | `"qstack:task"` |
| `task.branchPattern`, `task.workDir` | Branch naming convention (`qstack task` uses `<issue>-<slug>`, recognizing `<prefix>/<issue>-<slug>`); work folder root under main checkout. | `"<issue>-<slug>"`, `".work"` |
| `task.specStatusCommand` | Command reporting on an issue's requirement doc (`<issue>` substituted). | `"node scripts/requirements.mjs status \"#<issue>\" --spec"` |
| `worktree.dir` | Directory under main checkout for agent-created worktrees. | `".worktree"` |
| `worktree.localFilesScript`, `worktree.installCommand`, `worktree.depsProbe` | Script linking/copying gitignored local files (`<script> <wt>`), dependency install command, and installed-deps probe file. | `"pnpm install --frozen-lockfile"` |
| `worktree.linked`, `worktree.copied`, `worktree.regenerable` | Linked paths, copied globs, and safe-to-delete ignored globs checked by `qstack worktree-leftovers`. | `["node_modules", "dist", "*.tsbuildinfo"]` |
| `commit.formatters` | Per-area formatters: `{paths, command}`. | `{"paths": "apps/web/**", "command": "pnpm --filter web lint:fix"}` |
| `commit.scopes`, `commit.scopeSource`, `commit.notes` | Legal commit scopes per path, authoritative scope config (e.g. `commitlint.config.cjs`), and release-unit rules. | `"commitlint.config.cjs"` |
| `board.enabled`, `board.number` | Enable GitHub Projects v2 integration and pin project number (`null` requires exactly 1 open project). | `true`, `6` |
| `board.statusField`, `board.inProgress`, `board.statusOrder` | Single-select status field name, active status option, and `task list` group ordering. | `"Status"`, `"In Progress"` |
| `board.sprint` | `null` or `{field, weeks, startParity, format}` for automatic Sprint calculation & assignment. | `{"field": "Sprint", "weeks": 2, "startParity": "odd", "format": "Sprint {year}-W{start:02d}-W{end:02d}"}` |
| `board.notes` | Project-specific board conventions. | `"Never use a Milestone for a sprint."` |
| `ship.skill`, `ship.prTemplate`, `ship.issueTemplatesDir` | Ship skill (`qstack:git-commit` or custom), PR template, and issue templates directory. | `"qstack:git-commit"` |
| `tests.targeted`, `tests.gates`, `tests.never`, `tests.wholeProjectWhen` | Targeted test commands, cheap lint/typecheck gates, forbidden whole-repo commands, and exceptions. Rendered into worker rules. | see [`examples/dust-iq/qstack.json`](examples/dust-iq/qstack.json) |
| `merge.method`, `merge.anchorCheck`, `merge.agentMerge` | `merge`/`squash`/`rebase`; CI check that must register before green; `allowed` or `never`. | `"merge"`, `"semgrep/ci"`, `"allowed"` |
| `merge.holdPaths`, `merge.highRiskPaths` | Python regexes for paths held unconditionally vs paths requiring a populated `merge.selfApproval` record before merge (rename sources included). | `["^\\.claude/", "^\\.agents/"]`, `["^\\.github/"]` |
| `merge.requireEvidence`, `merge.requireVerifiedKinds`, `merge.verifyCommands`, `merge.carryReviewOnPatchId` | Required SHA-bound `qstack evidence` kinds (`review`, `test`, …) checked against `headRefOid` by `merge-watch` (`[]` disables); kinds in `requireVerifiedKinds` (e.g. `["test", "build"]`) reject manual `evidence record` self-reports and require real `qstack verify` execution; `verifyCommands` optionally maps each evidence kind to allowed command regexes; when trusted `carryReviewOnPatchId` is `true` (default), clean `review` evidence carries across clean rebases whose `git patch-id --stable` matches. | `["review", "test"]`, `["test"]`, `{"test": ["^pytest\\b"]}`, `true` |
| `merge.selfApproval`, `merge.notes` | Optional `{heading, ciLinePrefix, statementLinePrefix}` filled & verified by `merge-watch`; repo merge rules. | `{"heading": "## High-risk self-approval", "ciLinePrefix": "- **CI result:**", "statementLinePrefix": "- **Author's statement:**"}` |
| `shared.rules` | Shared-resource safety rules (shared test DB, read-only prod) rendered into every subagent's worker rules. | `"Production is read-only."` |
| `dashboard.*` | Project-scoped progress dashboard settings (team-only): `enabled`, `title`, `subtitle`, `outputPath`, `defaultPort`, `statsDays`, `issueLimit`, `closedIssueLimit`, `roadmapFile`, `allowGitHubWrites` (`false`), `staleInProgressDays` (`7`), `projectFields` (`priority`, `startDate`, `targetDate`, `estimate`), and `sections`. | `"outputPath": ".work/dashboard.html"`, `"allowGitHubWrites": false` |
| `pm.*` | Core project intelligence, coordination, and team autonomy caps (team-only): `staleInProgressDays` (`7`), `staleBacklogDays` (`30`), `roadmapFile` (`null`, falls back to `dashboard.roadmapFile`), `maxMode` (`"assisted"` ceiling over `advisory`\|`assisted`\|`supervised`\|`autonomous`), `maxConcurrentTasks` (`1`), `maxTasksPerRun` (`5`), `budgetMinutes` (`120`), `claimTtlMinutes` (`60`), `autoReconcile` (`false`), `p0PreemptsConvergence` (`false`), and `requireApprovalFor` (deterministic escalation triggers). | `"maxMode": "supervised"`, `"maxConcurrentTasks": 2`, `"autoReconcile": false` |

### Personal sections

| Key | Default | Meaning |
|---|---|---|
| `autonomy.selfAnswerSpecGates` | `false` | Answer large-tier spec grilling questions from code/docs within `pace.specGateRounds`. |
| `autonomy.actOnReviewFindings` | `false` | Verify and fix `peer-review-*` findings automatically (never silently overriding settled decisions or unverifiable items). |
| `autonomy.commitWhenVerified` | `false` | Run the ship skill automatically once work is verified. |
| `autonomy.mergeOnGreen` | `false` | Merge on green via `qstack merge-watch` unless a hold applies or `merge.agentMerge` is `never`. |
| `autonomy.unattendedMerge` | `false` | Allow `qstack merge-watch <pr> --unattended` (used by `autopilot`) to merge green PRs when `mergeOnGreen` is also `true`, trusted `merge.agentMerge` is not `"never"`, and zero trusted `holdPaths` or `highRiskPaths` match. |
| `autonomy.cleanupWorktreeOnMerge` | `false` | Safely remove the matching managed `<worktree.dir>/*` checkout once `merge-watch` confirms `MERGED`. |
| `autonomy.pmMode` | `"assisted"` | Preferred PM autonomy tier for `qstack:project-manager` & `qstack pm cycle` (`advisory` \| `assisted` \| `supervised` \| `autonomous`); effective mode is strictly clamped by trusted team `pm.maxMode`. |
| `reviewers.enabled` | `true` | Master enable/disable switch for external peer review (`false` skips peer review cleanly without clearing saved `default` / `priority`). Toggle via `qstack reviewers disable` / `qstack reviewers enable` or `qstack reviewers setup`. |
| `reviewers.default` | `["auto"]` | `["auto"]` (cross-vendor priority + fallback), static reviewer list (e.g. `["claude", "codex"]`), or `[]` to disable. Customize via `qstack reviewers setup`. |
| `reviewers.priority` | `["codex", "claude", "antigravity"]` | Global ordered priority list used by `auto` mode (skips same-vendor host, `enabled: false`, and uninstalled CLIs). |
| `reviewers.priorityByRuntime` | `{claude: null, antigravity: null, codex: null}` | Optional per-host priority override (`claude`, `antigravity`, `codex`); `null` inherits `reviewers.priority`. |
| `reviewers.codex.*` | `enabled: true`, `model: null`, `reasoningEffort: "high"`, `600` / `900` | Codex CLI reviewer settings (`model: null` inherits `~/.codex/config.toml`). |
| `reviewers.antigravity.*` | `enabled: true`, `model: null`, `600` / `900` | Antigravity CLI (`agy`) reviewer settings (`model: null` inherits `agy`'s default; list labels via `agy models`). |
| `reviewers.claude.*` | `enabled: true`, `model: null`, `reasoningEffort: "high"`, `600` / `900` | Claude Code (`claude -p`) read-only reviewer settings (`model: null` inherits Claude's default). |
| `pace.specBudgetMinutes`, `pace.prBudgetMinutes` | `90`, `90` | Stage budget tripwires at which the agent stops and reports options. |
| `pace.specGateRounds` | `2` | Maximum grilling rounds per spec gate. |
| `pace.announceOverMinutes` | `20` | Announce expected finish time when launching runs longer than this. |
| `pace.arena.*`, `pace.swarm.*`, `pace.autopilot.*`, `pace.trialLog`, `pace.eventLog` | 3 / 30m, 6 / 20m, 8 iters / 2 stagnant / 120m / trail audit on / 15m heartbeat, `~/.claude/qstack/trial-log.tsv`, `~/.claude/qstack/events.jsonl` | Fan-out caps, autopilot circuit breakers & heartbeat interval (`heartbeatMinutes`), trial log, and append-only telemetry event log path (`QSTACK_EVENT_LOG` overrides). |

Every boolean autonomy switch defaults to `false` (and `autonomy.pmMode` defaults to `"assisted"`, so the agent does the work, shows what it would do, and waits). See [`rules/autonomy.md`](rules/autonomy.md) for exact behaviour and holds.

Example `<main checkout>/.claude/qstack.local.json` for full verified-to-merged autonomy:

```json
{
  "version": 1,
  "autonomy": {
    "selfAnswerSpecGates": true,
    "actOnReviewFindings": true,
    "commitWhenVerified": true,
    "mergeOnGreen": true
  }
}
```

---

## The `qstack` CLI

`bin/qstack` uses Python 3.12+ standard library only and runs safely in isolated mode (`python3 -I`).

| Command | Purpose & Output | Exit code |
|---|---|---|
| `qstack config` | Merged 4-layer configuration as JSON (warnings on stderr). | `0` |
| `qstack get [--lines] <dotted.key>` | Print one value (`--lines` prints list elements one per line). | `0` ok, `1` unset/unknown, `2` usage |
| `qstack sources` | Show every config layer path and whether it was read or absent. | `0` |
| `qstack doctor [--probe] [--probe-timeout S]` | Validate config paths, regexes, sprint format, skills, CLIs, and worktrees (`--probe` live-tests default reviewers). | `0` ok, `1` any `FAIL` |
| `qstack install [--yes] [--dry-run] [--json] [...]` | Interactive TUI & deterministic installer for Claude/Codex/Antigravity, optional `qstack-dashboard`, personal preferences, repo init, and `doctor`. | `0` ok, `1` cancelled/failed, `2` usage |
| `qstack init [--yes] [--smart] [--force] [--interactive]` | Write or reconfigure `.claude/qstack.json` (interactive onboarding wizard on TTY; `--smart` auto-fills slug/branch/existing docs; `--force` overwrites non-interactively). | `0` created/updated, `1` exists/cancelled |
| `qstack worker-rules [--print]` | Render `<git common dir>/qstack/worker-rules.md` for subagents and print its path. | `0` ok, `1` not in git |
| `qstack session-context [--runtime claude\|codex\|antigravity] [--format text\|codex-hook\|antigravity-hook]` | Emit compact SessionStart rules (`codex` / `antigravity` append runtime adapters and emit hook JSON). | `0` |
| `qstack setup-codex [--hooks-file PATH] [--bin-dir PATH] [--no-shim] [--dry-run]` | Install self-healing `~/.local/bin/qstack` shim and idempotently register `SessionStart` in `~/.codex/hooks.json`. | `0` ok, `1` error |
| `qstack sync-antigravity [--repo DIR] [--bin-dir PATH] [--with-dashboard\|--without-dashboard] [--no-shim] [--no-hooks] [--dry-run]` | Sync live `.agents/skills/` wrappers (omitting locked skills; optional `dashboard` included when installed or `--with-dashboard`) and `.agents/hooks.json`. | `0` ok, `1` error |
| `qstack upgrade [--check] [--repo DIR] [--skip-claude] [--skip-codex] [--skip-antigravity] [--dry-run] [--json]` | Check or upgrade `qstack` plugins across Claude, Codex, `~/.local/bin/qstack`, and Antigravity repo wrappers. | `0` ok, `1` failed |
| `qstack upstream <check\|diff\|sync> [...]` | Inspect upstream skill drift (`upstream-skills.json`), view pure upstream diffs, or 3-way merge updates (`--apply` inside a `qstack` checkout). | `0` ok, `1` failed, `2` usage |
| `qstack hold-check <pr> \| --stdin` | List changed paths (rename sources included) matching **trusted** `merge.holdPaths`. | `0` clear, `1` held, `2` empty/error |
| `qstack merge-watch <pr> [--no-merge] [--approved] [--unattended] [--cleanup-worktree\|--no-cleanup-worktree]` | Wait for anchor + all checks, enforce trusted holds/evidence/high-risk self-approval/autonomy (`--unattended` enforces `unattendedMerge` and unconditionally holds `highRiskPaths`), fill self-approval CI line, merge, and optionally clean the PR's worktree. | `0` merged or green-held, `1` not green/failed |
| `qstack autopilot <start\|tick\|status\|pause\|resume\|finish\|check-gate> [...]` | Local iteration/stagnation/wall-clock circuit-breaker guard, safe pause/pickup checkpoints, and trusted unattended merge-gate checks for `qstack:autopilot`. | `0` ok/continue, `1` breaker/held/failed, `2` usage |
| `qstack trail <log\|show\|audit-check> [...]` | Append-only TSV decision trail (`decisions.tsv`) with formula-injection sanitization and structural/commit-pointer audit checks (`audit-check --current-run` scopes to the latest `start` stretch). | `0` ok, `1` audit failed, `2` usage |
| `qstack verify --kind <k> [--cwd DIR] [--allow-dirty] [--json] -- <cmd...>` | Run verification command on a clean tree and record real exit code, duration, and SHA-bound evidence. | command exit (or `2` dirty/usage, `1` dirtied tree) |
| `qstack evidence <record\|list\|check> [...]` | Record, list, or verify clean SHA-bound verification evidence (`review`, `test`, `build`, `verify`) with optional `git patch-id --stable` carry-over for clean `review` across clean rebases. | `0` ok, `1` missing/failed/dirty, `2` usage |
| `qstack stats [--days N] [--repo SLUG] [--all-repos] [--json]` | Summarize workflow events (`events.jsonl`), `verify` timings, `merge-watch` rework/first-pass rate, lead time, and `trial-log.tsv`. | `0` ok, `2` usage |
| `qstack dashboard [serve\|build\|data] [...]` | Lazy CLI proxy to the optional `qstack-dashboard@qstack` companion plugin (`serve`: loopback-only live UI; `build`: static single-file HTML snapshot; `data`: JSON snapshot). Exits `1` with install instructions when not installed. | `0` ok, `1` not installed / error, `2` usage |
| `qstack pm <brief\|status\|graph\|trace\|next\|reconcile\|claim\|heartbeat\|release\|claims\|cycle> [...]` | Deterministic project intelligence, coordination leases, and tiered autonomy CLI: single-fetch portfolio brief (`brief`), health/risks (`status`), DAG cycles & critical path (`graph [--check]`), `REQ → AC → Test → PR → Evidence` traceability (`trace`), strictly gated convergence-first ranking (`next`), plan-bound 3-tier drift reconciliation (`reconcile [--apply --plan-digest <sha>]`), two-layer TTL task claims (`claim`/`heartbeat`/`release`/`claims`), and bounded tiered dispatch cycles (`cycle`). | `0` ok, `1` cycle/lease conflict/failed, `2` usage |
| `qstack board-sync [--issue <N>] [--pr <M>] [--project <P>] [--date YYYY-MM-DD]` | Read-only validate fields & Sprint (triple-guarded), then add items and set Status + Sprint. | `0` synced/skipped, `1` failed, `2` usage |
| `qstack pull-main` | Fetch first, then fast-forward `repo.defaultBranch` in `mainCheckout` with `--no-overwrite-ignore`. | `0` synced/skipped, `1` failed, `2` usage |
| `qstack task <list\|start\|status\|note\|done> [...]` | Full GitHub Issues + Projects v2 task CLI (`--help` per subcommand). | `0` ok, `1` failed, `2` usage |
| `qstack reviewers [enable\|disable\|setup] [--select <spec>[,...]] [--large] [--probe] [--probe-timeout S] [--json]` | Resolve peer reviewers (`codex`, `antigravity`, `claude`, `<backend>:<model>`), toggle peer review on/off (`enable`/`disable`), run guided `setup`, check `PATH`, and optionally live-probe (`--probe`). | `0` ok, `1` unavailable/failed, `2` invalid spec |
| `qstack sprint-name [--date YYYY-MM-DD]` | Print today's (or given date's) Sprint name from `board.sprint`. | `0` ok, `1` unconfigured |
| `qstack tree-snapshot [path]` | Print a SHA-256 snapshot of staged/unstaged diffs and untracked files for pre/post clean-tree verification. | `0` ok, `2` error |
| `qstack worktree-leftovers <path>` | List ignored files in a worktree not covered by `regenerable`, `linked`, or `copied`. | `0` clean, `1` leftovers, `2` error |
| `qstack worktree sweep [--apply] [--no-fetch] [--json]` | Classify all linked worktrees (`REMOVABLE`, `KEEP`, `DESKTOP-APP`, `MISSING`) and safely remove `REMOVABLE` ones under `--apply`. | `0` ok, `1` error |

---

## Safety guarantees

Every destructive or external action is guarded in tested code (`tests/test_merge_watch.py`, `tests/test_board_and_task.py`, `tests/test_qstack.py`) rather than relying on model memory:

### `merge-watch`
1. **Trusted policy baseline:** `merge-watch`, `hold-check`, `pm`, and `worktree` leftover/sweep checks read team policy (`merge.*`, `worktree.*`, `pm.*`) from `origin/<defaultBranch>:.claude/qstack.json` (ignoring worktree overrides and `QSTACK_TEAM_FILE`), falling back to `<mainCheckout>/.claude/qstack.json` only when `.claude/qstack.json` is untracked on the default branch.
2. **Refuses `CONFLICTING` PRs before watching** (GitHub dispatches no `pull_request` workflows on conflicts, so fast webhook checks would otherwise look green).
3. **Waits up to 5 minutes for `merge.anchorCheck`** to register before evaluating greenness.
4. **Never trusts `gh pr checks --watch`'s exit code** (which exits `0` on cancelled checks); gates strictly on every check bucket being `pass` or `skipping`.
5. **Enforces holds & evidence mechanically:** checks `autonomy.mergeOnGreen` / `--approved` (or `autonomy.unattendedMerge` under `--unattended`), `merge.agentMerge`, `merge.holdPaths`, `merge.highRiskPaths` across all changed files including rename sources (empty file list = held), and SHA-bound `merge.requireEvidence` / `requireVerifiedKinds` / `verifyCommands`.
6. **Enforces & completes high-risk self-approval:** refuses to merge a PR touching `merge.highRiskPaths` without a non-commented `merge.selfApproval.heading` section or with a missing/placeholder `statementLinePrefix` statement, and writes the `ciLinePrefix` result before merging (refusing if the CI line is missing).
7. **Merges with `--<merge.method> --delete-branch`, never `--auto`.** Distinguishes local worktree branch-cleanup errors from failed merges so it never retries a landed merge.

### `board-sync`
1. **Read-only validation before any write.** Resolves the project (`gh project view` when explicit, avoiding `gh`'s 30-item cap), fetches all fields (auto-expanding past 30 fields), and runs the Sprint lookup + triple guard **before** executing `item-add`, `updateProjectV2Field`, or `item-edit`.
2. **Triple-guarded Sprint creation.** Because `updateProjectV2Field` replaces the entire option list, `board-sync` verifies that the GraphQL `node` lookup returned a list, its count matches `field-list`, and every existing option `id` is preserved and non-empty. A partial or empty GraphQL response aborts with **zero board writes**. *(Caveat: GitHub's GraphQL API provides no server-side compare-and-swap token, so avoid parallel Sprint creations at sprint rollover or pre-create upcoming options.)*

### `pull-main`
1. **Never uses `git pull`** (worktrees share one `FETCH_HEAD`) and **never resets, rebases, or force-updates**.
2. **Fetches first and uses full refs** (`refs/remotes/origin/<default>`), preventing local branches named `origin/<default>` from shadowing the remote ref.
3. **Protects ignored local files** with `git merge --ff-only --no-overwrite-ignore` (and skips dirty tracked trees; leaves ahead or diverged branches untouched and reported).

### `task` & `git-worktree`
1. **Strict CLI parsing & repo scoping:** `argparse(..., allow_abbrev=False)` prevents abbreviated flags (`--arch`) and boolean flags (`--milestone`) from mis-parsing; every repo-scoped `gh` call passes `--repo <repo.slug>`.
2. **Exact board reads:** queries the configured `board.statusField` and exact project node ID via GraphQL, distinguishing `No status` from `Not on the board` even when two projects share a title.
3. **Safe worktree adoption & teardown:** desktop-app worktree adoption fast-forwards with `--no-overwrite-ignore` *before* renaming the branch; teardown scans separate `.claude/worktrees/*` so unarchived Claude Desktop sessions are never broken on disk, and record `head_sha` before removal so detached worktrees recover cleanly.
4. **Verified PR close-out & atomic archive:** `task done` rejects mismatched cross-branch PRs, accepts closed issues under `--allow-merged` (normal after `Closes #N`), refuses symlinks, and uses a single-syscall exclusive directory rename (`renamex_np(RENAME_EXCL)` on macOS, `renameat2(RENAME_NOREPLACE)` on Linux) so it never splits or overwrites an existing archive directory.
5. **Untrusted worktree protection:** `task status` skips running a `task.specStatusCommand` modified in a worktree relative to the main checkout unless `--trust-spec-command` is explicitly passed.

---

## Replacing the task or ship skill

A project that keeps its own task or ship skill sets `task.skill` or `ship.skill` in `.claude/qstack.json` to that skill's bare name. `flow` expects:

- **A task skill** with `start #n`, `note`, `status`, and `done`.
- **A ship skill** that commits with the project's convention, pushes, opens the PR from a handed body, and delegates merging to `qstack merge-watch`.

`qstack doctor` warns if a configured skill exists only under `~/.claude/` (teammates would not have it).

---

## How rules reach an agent

- **Main session:** `hooks/hooks.json` (Claude Code), `~/.codex/hooks.json` via `qstack setup-codex` (Codex), and `<repo>/.agents/hooks.json` via `qstack sync-antigravity` (Antigravity) run `qstack session-context` on `SessionStart` and inject `rules/session.md` (plus `rules/codex.md` or `rules/antigravity.md`) **only** inside repositories that have `.claude/qstack.json`. Outside opted-in repos it prints nothing (`{}` under hook formats).
- **Subagents:** never inherit personal rules automatically. Every subagent brief starts with `Read <path printed by qstack worker-rules> before anything else.`, pointing to `<git common dir>/qstack/worker-rules.md` (rendered from `rules/worker.md` + `tests` + `shared.rules`, shared across all worktrees and never tracked).
- **Codex & cross-vendor reviewers:** Codex reads the repository's `AGENTS.md` directly and loads qstack skills natively via `.codex-plugin/plugin.json`; `peer-review-*` and `codex-*` skills pass spec paths and project test commands explicitly, and Codex sessions can use `--select claude` or `--select antigravity` for cross-vendor peer review.

---

## Repository layout & Development

```text
qstack/
├── .claude-plugin/
│   ├── plugin.json             # Claude plugin manifest (MIT, zero external deps)
│   └── marketplace.json        # Claude marketplace metadata
├── .codex-plugin/
│   └── plugin.json             # Codex plugin manifest
├── .agents/plugins/
│   └── marketplace.json        # Codex marketplace metadata
├── bin/
│   ├── qstack                  # Python 3.12+ stdlib CLI dispatcher (python3 -I safe)
│   └── qstack-npx.mjs          # Zero-dep npx wrapper launching `python3 -I bin/qstack`
├── lib/                        # Flat stdlib modules backing bin/qstack
├── install.sh                  # Zero-dependency POSIX bootstrap installer
├── package.json                # Zero-dependency npm/npx package manifest
├── defaults.json               # Layer-1 schema & default values
├── upstream-skills.json        # Pinned upstream skill baseline for `qstack upstream`
├── hooks/hooks.json            # Claude SessionStart hook -> qstack session-context
├── rules/
│   ├── session.md              # Compact always-on hook payload
│   ├── codex.md                # Codex runtime adapter overlay (--runtime codex)
│   ├── antigravity.md          # Antigravity runtime adapter overlay (--runtime antigravity)
│   ├── pace.md                 # Incident-backed pace & budget rules
│   ├── autonomy.md             # Autonomy switches, pmMode & non-overridable holds
│   └── worker.md               # Subagent worker-rules template
├── docs/sdd-guide.md           # Manual 7-stage SDD workflow & Manual → Guided → Autonomous guide
├── skills/                     # 28 core native skills (each with SKILL.md + agents/openai.yaml + companions)
├── plugins/
│   └── qstack-dashboard/       # Optional companion plugin (qstack-dashboard@qstack: bin/, dashboard_lib/, skills/dashboard/)
├── evals/                      # Zero-dependency stdlib A/B evaluation harness & suites
├── examples/dust-iq/           # Complete real-world team + personal config example
├── tests/
│   ├── fake_gh.py              # Strict stand-in `gh` CLI for deterministic testing
│   ├── test_qstack.py          # Config layering, doctor, hold-check, skill self-checks
│   ├── test_merge_watch.py     # Merge gate, anchor, holds, self-approval, sprint-name
│   ├── test_board_and_task.py  # board-sync, pull-main, task CLI against real git repos
│   ├── test_evolution.py       # probe, evidence, events/stats, worktree sweep, sync-antigravity
│   ├── test_autopilot.py       # autopilot breakers, trail audit, patch-id carry-over, --unattended
│   ├── test_dashboard.py       # dashboard data collectors, static HTML export, loopback server
│   ├── test_evals.py           # eval schema validation, sandbox isolation, graders, stats, reports
│   ├── test_deliverable_evals.py # deliverable feature/webapp suites, git_replay, runtime probes, harvest-pr
│   ├── test_v090.py            # Trusted policy, dynamic shim, verify/dirty guard, timing stats, merge cleanup
│   ├── test_v091.py            # Auto cross-vendor reviewers, priority, and guided setup
│   ├── test_v092.py            # Upstream skill check/diff/sync and multi-runtime upgrade CLI
│   ├── test_installer.py       # lib/tui widgets, qstack install, init --smart, install.sh bootstrap
│   └── test_pm.py              # lib/project.py, qstack pm (brief/status/graph/trace/next/reconcile/claims/cycle)
└── LICENSE                     # MIT + third-party notices
```

GitHub Actions CI (`.github/workflows/ci.yml`) automatically runs the parallel verification pipeline (`validate`, `unit-core`, and `unit-evals`) on every push to `main` and pull request, so local full-suite runs are not required before every commit. To run checks on demand locally:

```bash
python3 -m unittest discover -s tests -v
claude plugin validate .
```

> **Note on `${CLAUDE_PLUGIN_ROOT}`:** Claude Code expands `${CLAUDE_PLUGIN_ROOT}` in skill bodies and hook commands, but **not** inside prompts handed to subagents or `codex`. Always pass resolved absolute paths (`<WORKER_RULES>`, `{REFERENCES_DIR}`) to subagents and Codex.

---

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `claude plugin marketplace add qinscode/qstack` fails | Private repo git auth not configured | Run `gh auth login` (or load an SSH key with no passphrase prompt) and verify read access to `qinscode/qstack`. |
| `merge-watch` prints `anchor check '...' never registered` | Workflows didn't dispatch (billing, outage, conflict) or wrong check name | Check PR mergeability and GitHub Actions; verify `merge.anchorCheck` matches the exact check name from `gh pr checks <pr>`. |
| `merge-watch` prints `GREEN - not merged: it changes paths...` | PR touched a path matching `merge.holdPaths` (including rename sources) | Expected safety hold — review and merge manually. |
| `task done --allow-merged` fails after `merge-watch` deleted the worktree | Running inside a removed directory or from `main` without identifying the PR | Run from `cfg.repo.mainCheckout`: `qstack task done --issue <N> --allow-merged --pr <M> --archive`. |
| `task status` says `skipped: task.specStatusCommand in this worktree differs` | Unreviewed branch changed `specStatusCommand` in `.claude/qstack.json` | Inspect the change first; pass `--trust-spec-command` if you trust it. |
| `task start` warns `Local files NOT set up` | `worktree.localFilesScript` failed or missing on `origin/<default>` | Run `qstack:git-worktree` Step 2 on that worktree, then verify with Step 3. |
| No eligible cross-vendor reviewer CLI installed/enabled | Active host runtime matches the only enabled/installed CLI or `priority` CLI is missing | Run `qstack reviewers setup` to prioritize/enable installed CLIs, install a second CLI (`claude` / `codex` / `agy`), or disable peer review via `qstack reviewers disable` (`"reviewers": { "enabled": false }`). |

---

## Release history

- **`v0.13.1` (2026-11-28)** — Upstream Skills Sync (`mattpocock/skills@bbadaa6` & `pstack@0.15.48`), `qstack:reframe`, & Trail Stretch Audit:
  - **Upstream skills sync (`mattpocock/skills@bbadaa6`):** synced 9 tracked skills (`code-review`, `codebase-design`, `diagnosing-bugs`, `domain-modeling`, `execute-plan`, `grilling`, `research`, `wayfinder`, `write-plan`) with fresh-context-window subagent rules, per-slice fresh implementers, mutation-diff verification before trusting red tests, bolded glossary term cross-links, parent issue titles, and foreground parallel code-review dispatch; handled pinned-ahead-of-release comparisons cleanly in `qstack upstream check`.
  - **`qstack:reframe` & `qstack trail audit-check --current-run` (`pstack@0.15.48`):** added explicit-only `qstack:reframe` (28 core skills total, locked for Claude Code & Codex and excluded from Antigravity auto-triggers) and `--current-run` stretch scoping in `qstack trail audit-check`.
- **`v0.13.0` (2026-11-28)** — PM Coordination Layer, Tiered Autonomy (`pm.maxMode` + `autonomy.pmMode`), and Decision/Security Hardening:
  - **Single-fetch portfolio brief & deterministic tiered cycle (`qstack pm brief`, `qstack pm cycle`):** eliminated 4–5x duplicate GitHub fetches with single-snapshot `qstack pm brief --json`; added trusted team-capped tiered autonomy (`pm.maxMode` ceiling from `origin/<default>` + personal `autonomy.pmMode` across `advisory` / `assisted` / `supervised` / `autonomous`), deterministic `pm.requireApprovalFor` escalation gates, capacity-bounded `qstack pm cycle`, and updated `qstack:project-manager` & `qstack doctor` validation.
  - **Two-layer task claims & leases (`qstack pm claim|heartbeat|release|claims`):** added `<git-common-dir>/qstack/pm/claims/` TTL leases guarded by `file_lock` with `maxConcurrentTasks` enforcement, optional `--sync-github` read-back-verified remote claiming, automatic heartbeat/release hooks in `autopilot tick`/`finish`, and cross-worktree per-issue dedup in `autopilot start`.
  - **Honest AC traceability, strict Eligibility Gate & layered Convergence-First (`lib/pm.py`, `lib/project.py`):** fixed bidirectional `pm trace` matching (`rec["issue"]` support for default-summary `qstack verify`, full ledger scanning beyond 60 records, word-bounded `#N`/`REQ-N`/`AC-N` matching), separated `test-linked` (+ `declared`/`delivered`) from tool/CI-proven `verified`, tightened dashboard `acVerification` against failed/dirty evidence, excluded `needs-info` waiting / conflicting triage labels / `wontfix` / claimed & active-autopilot issues before scoring, replaced flat summing with strict `(rankTier, -score, number)` Convergence-First tiering, added trusted `holdPaths`/`highRiskPaths` PR escalations, safer partial-PR `verifyPending`, iterative Tarjan SCC, mixed-estimate critical-path reporting, truncated body-blocker resolution, and `--plan-digest` CAS + plan-scoped worktree sweep in `pm reconcile --apply`.
  - **Security trust-gate residual hardening (`lib/evidence.py`, `lib/autopilot.py`, `lib/worktree.py`, `dashboard.py`):** fail-closed legacy `patch-id` carry-over on missing `mergeBase`/`patchBase`/`repo`; pre/post `(HEAD, tree_snapshot)` binding for `autopilot` `--predicate-cmd`; squash/rebase merge recognition via stable `patch-id` + latest-tick regression protection in `autopilot finish`; fail-closed `worktree sweep` on unreadable/corrupt autopilot manifests; and per-issue locking + empty-`updatedAt` fail-closed CAS in `qstack-dashboard`.
- **`v0.12.0` (2026-11-28)** — Manual SDD Workflow (`qstack:sdd`, `write-spec`, `write-plan`, `execute-plan`) & Non-Destructive Reviewer Toggle (`reviewers.enabled`):
  - **Manual human-gated SDD & intuitive skill names (`qstack:sdd`, `docs/sdd-guide.md`):** added explicit 7-stage manual SDD workflow (`qstack:sdd`, synced across Claude Code, Codex, and Antigravity) with per-stage human checkpoints and stateless progress derivation; renamed `to-spec` → `write-spec` (adding local `.scratch/<feature-slug>/spec.md` dual storage alongside GitHub Issues), `to-tickets` → `write-plan`, and `implement-spec` → `execute-plan` (adding default step-by-step TDD checkpoint execution alongside parallel worktree mode), updating `upstream-skills.json` mappings cleanly.
  - **Non-destructive peer-review toggle (`reviewers.enabled`):** added `reviewers.enabled` config switch plus `qstack reviewers enable|disable` CLI so developers can toggle external peer reviewers cleanly without erasing their configured `reviewers.default` or priority order.
- **`v0.11.0` (2026-11-28)** — Project Intelligence & Guided Portfolio Management (`lib/project.py`, `qstack pm`, and `qstack:project-manager`):
  - **Shared core project state engine (`lib/project.py`):** extracted read-only GitHub/Spec/Roadmap/Triage/Drift/Worktree/Evidence collection out of optional `qstack-dashboard` into core `lib/project.py` so both core CLI agents and `qstack-dashboard` consume a single deterministic projection without duplication (keeping 100% backward-compatible re-exports in `dashboard_data.py`).
  - **Deterministic `qstack pm` CLI (`lib/pm.py`):** added `qstack pm status` (portfolio health, evidence-backed delivery risks including `events.jsonl` rework rate, stale backlog, and semantic-review duplicate candidates), `qstack pm graph` (Tarjan SCC cycle detection + `--check`, weighted critical path, transitive unblock leverage, dangling blockers, and parent-all-children-closed anomalies), `qstack pm trace` (`REQ → AC → Test → Issue → PR → Evidence` traceability scanning repository test files against `spec.acceptanceIdFormats`), `qstack pm next` (transparent, convergence-first signal ranking excluding blocked/`ready-for-human`/Wayfinder items with explicit route recommendations), and `qstack pm reconcile` (read-only 3-tier audit by default; `--apply` strictly confined to trusted `safe-mechanical` board/worktree sync without ever silently editing specs, code, or closing issues).
  - **Locked `qstack:project-manager` skill & `evals/` coverage:** added explicit-only `skills/project-manager/` (`disable-model-invocation: true`, `allow_implicit_invocation: false`, omitted from Antigravity auto-triggers), team-only `pm.*` config defaults and `qstack doctor` validation, comprehensive `tests/test_pm.py`, and explicit/negative trigger cases in `evals/suites/triggers.json`.
- **`v0.10.3` (2026-11-28)** — Interactive CLI installer TUI, `install.sh` bootstrap, onboarding wizards, and security hardening:
  - **Zero-dependency TUI & `qstack install`:** added [`lib/tui.py`](lib/tui.py) (gradient block wordmark, continuous rail stepper, CJK/ANSI-aware rounded cards, `cbreak` keyboard widgets with terminal-width truncation, animated spinner, and non-TTY fallback) and [`lib/installer.py`](lib/installer.py) (`qstack install` with Environment Radar, multi-runtime Claude/Codex/Antigravity setup, optional `qstack-dashboard`, personal reviewers/autonomy presets, repo onboarding, `doctor`, and `--yes`/`--dry-run`/`--json` automation), plus root [`install.sh`](install.sh) POSIX bootstrapper with `/dev/tty` reattach for piped installs.
  - **Upgraded `qstack init` & `qstack reviewers setup`:** integrated the shared TUI into `qstack init` (with `--smart` auto-detection, interactive reconfigure/overwrite confirmation, and `--force`) and `qstack reviewers setup` (with drag/shift priority ordering and live cross-vendor matrix cards).
  - **Security & trust-gate hardening:** hardened `autopilot` worktree/locking/predicate gates, `verify` HEAD pinning, `patch-id` scope validation, and dashboard AC verification checks.
- **`v0.10.2` (2026-11-28)** — `qstack-dashboard` GitHub Issue & Requirements Management Upgrade:
  - **Opt-in guarded GitHub writes & single-issue refresh:** added team-only `dashboard.allowGitHubWrites` (default `false`) gating `POST /api/github/checkbox/toggle` (remote `updatedAt` CAS + line-drift `409`), `POST /api/github/board/update` (powered by generalized `lib/board.py:update_board_item_fields` supporting single-select Status/Sprint & native Iterations), `POST /api/github/task/note`, `POST /api/github/issue/labels`, and `POST /api/github/issue/create` (including promoting local todos to GitHub Issues), plus `POST /api/refresh/issue`, `GET /api/doc`, `GET /api/issue`, and inline local todo editing.
  - **Hierarchy, dependencies & Triage/Drift workbench:** switched GraphQL issue queries to `repository.issues` (avoiding Search API rate limits) with `parent`/`subIssues`/`blockedBy`/`blocking` + `## Blocked by` fallback, Frontier/Blocked/Hierarchy board views, container-parent deduplication in burndown/workload, a `Triage & Drift` sub-view (`docs.triageLabels`, reporter-replied `needs-info`, `.out-of-scope/`, and 7 automated Spec/Issue/Board/PR/Roadmap drift checks), and `.scratch/` local ticket discovery.
  - **Real schedule fields, parsing fixes & activated views:** integrated Projects v2 Iterations, Priority, Start/Target dates, Estimates, and GitHub Milestones into Gantt scheduling (`dateSource`), fixed AC queue duplication (`acInheritedFromSpec`), `firstComments` + `last` deduplication for long-lived `task:status` notes, `to-spec` numbered/table AC & `medium` tier detection, multi-PR `verifyPending` false positives, header-driven `index.md` parsing, truncation warnings, full Wayfinder Decisions/Fog/Tickets & Design Docs panels, PR conflict badges, cross-drawer jumping, and URL hash deep-linking.
- **`v0.10.1` (2026-11-27)** — `qstack-dashboard` Requirements, AC & Todos Workbench and UI polish:
  - **Requirements, ACs & Todos workbench:** upgraded the `Requirements` (`specs`) view to default to truly unfinished work across active specs and open GitHub Issues with 4 clickable focus KPIs (`Unfinished`, `Verify Pending`, `Unchecked ACs`, `Todos & Roadmap`), source/area/unchecked-AC filters, urgency & remaining-AC sorting, a flat `AC & Verify Queue` sub-view, and a `Todos & Roadmap` sub-view backed by gitignored `.work/dashboard-todos.json`.
  - **Accurate requirement & AC parsing:** excluded `index.md` and `evidence/` from spec scans, separated `Legacy`/`Abandoned`/`Superseded` docs into `archived`, parsed optional `index.md` delivery states (`Shipped · verify pending`), linked issue-numbered `REQ-<n>`/`BUG-<n>` docs, isolated `## Acceptance Criteria` checkboxes & `### AC-nn` headings from `## Affected Components`, and elevated `verify-later`/`verify pending` to a first-class `Verify Pending` status.
  - **Guarded local writes & fast refresh:** added CSRF/Origin/path-confined `POST /api/todos` and `POST /api/checkbox/toggle` (restricted to configured `requirementDir` and `roadmapFile`, skipping code fences with `409` drift protection) with cached-GitHub local-only snapshot refresh, preserving zero remote writes.
  - **UI & chart fixes:** added live cross-entity `⌘K` global search dropdown with keyboard navigation, outside-bar percentage labels for narrow Gantt bars, clean 2-line clipping on Board card status notes, wrapped long spec/ADR paths without horizontal overflow, scroll-to-top on tab switches, distinct `Status Breakdown` neutral tones for off-board items, and true 3-segment stacked bars for `Daily Workflow Activity (14d)`.
- **`v0.10.0` (2026-11-27)** — Guarded `autopilot`, optional `qstack-dashboard@qstack`, A/B `evals/` framework, Python 3.12+ standardization, and deterministic trust-chain hardening:
  - **Optional companion plugin (`qstack-dashboard@qstack`):** split the visual progress dashboard out of core `lib/` and `skills/` into `plugins/qstack-dashboard/` (with standalone `bin/qstack-dashboard`, separated `assets/dashboard.css` & `assets/dashboard.js`, lazy `qstack dashboard` proxy, opt-in `sync-antigravity --with-dashboard`, automatic `qstack upgrade` tracking when installed, and lean `qstack init` / `doctor`).
  - **Guarded `autopilot` & `trail` (`poteto-mode`):** added `qstack:autopilot`, `qstack autopilot`, `qstack trail` (`decisions.tsv`), `patch-id` clean-rebase review carry-over, and `merge-watch --unattended`; hardened with real `--predicate-cmd` execution, pause-aware wall-clock budgets, per-worktree concurrent active runs (`active-by-worktree.json`), trusted baseline checks in `start`/`status`, and tracked-file exclusions in `tree-snapshot`.
  - **Deterministic security & Harness v2 hardening:** added `--repo <slug>` to every `gh pr` call in `merge-watch`, forbade `--unattended --approved`, scoped `selfApproval` CI-line replacement strictly inside the visible target section (skipping HTML comments), fixed `qstack verify --cwd` worktree binding, added `merge.requireVerifiedKinds` + `evidence check --require-verified`, enforced trusted `origin/<default>` merge/`tests.never` policy in `session-context`, stamped `<!-- qstack-version -->` into Antigravity wrappers with `doctor` staleness warnings, fixed `QSTACK_USER_FILE` in `reviewers setup` and portable `tempfile.gettempdir()` in `upstream sync`, and standardized the entire repo on Python 3.12+.
  - **A/B Evaluation Harness (`evals/`):** added the zero-dependency 10-methodology, 8-suite evaluation framework, empirical v1→v2 optimization lessons (`evals/LESSONS.md`), `autopilot` trigger coverage, and Claude-on-`agy` runtime guard in `evals/cli.py`.
- **`v0.9.2` (2026-11-25)** — Manual-first upstream skill sync & multi-runtime upgrade CLI: added [`upstream-skills.json`](upstream-skills.json) (pinning the 14 skills absorbed from `mattpocock/skills@v1.3.1`) and `qstack upstream <check|diff|sync>` (`git merge-file` 3-way merge preserving `qstack`'s `.claude/qstack.json` customizations, saving conflict patches, and updating the baseline pin via `--apply` / `--mark-synced`); added `qstack upgrade [--check] [--repo DIR]` to check GitHub and update Claude, Codex, `~/.local/bin/qstack`, and `.agents/` wrappers cleanly.
- **`v0.9.1` (2026-11-25)** — Automatic cross-vendor peer reviewer selection & guided setup: set `reviewers.default: ["auto"]` to detect the active host runtime (`claude`, `antigravity`, `codex`) and select the highest-priority enabled and installed cross-vendor CLI from `reviewers.priority` / `reviewers.priorityByRuntime` with automatic fallback; added interactive & flag-driven `qstack reviewers setup` wizard and availability/setup guidance across `reviewers`, `doctor`, `init`, `setup-codex`, `sync-antigravity`, and `peer-review-*` skills.
- **`v0.9.0` (2026-11-24)** — Trusted policy baseline & automatic post-merge worktree cleanup: read `merge.*`, `worktree.*`, and `task.specStatusCommand` baselines from `origin/<default>:.claude/qstack.json` (closing branch config-weakening and `QSTACK_TEAM_FILE` bypasses in `merge-watch`, `hold-check`, `worktree`, and `task status`); made `~/.local/bin/qstack` shim dynamically resolve the highest installed cache version across Claude & Codex; added `qstack verify` + dirty working-tree evidence rejection; added `durationMs`, `issue`, `branch`, rework/first-pass merge rate, and lead-time metrics to `events.jsonl` / `qstack stats`; added opt-in `autonomy.cleanupWorktreeOnMerge` (`--cleanup-worktree` / `--no-cleanup-worktree`) and protected `~/.gemini/antigravity/worktrees/*` in `worktree sweep`.
- **`v0.8.0` (2026-11-24)** — Modular CLI (`lib/`), live reviewer probing (`reviewers --probe`, `doctor --probe`), SHA-bound evidence ledger (`qstack evidence` + `merge.requireEvidence`), append-only event telemetry & `qstack stats` (`pace.eventLog`), guarded `qstack worktree sweep`, thin Antigravity adapter (`rules/antigravity.md`, `--runtime antigravity`, `--format antigravity-hook`, `qstack sync-antigravity` omitting locked skills), and unified `qstack reviewers` dispatch across `arena`, `codex-discuss`, and `codex-debug` (plus `backends.md` `--` fix for `claude -p`).
- **`v0.7.0` (2026-11-24)** — First-class Codex runtime support & cross-vendor Claude reviewer: added native Codex plugin/marketplace manifests (`.codex-plugin/plugin.json`, `.agents/plugins/marketplace.json`) and `agents/openai.yaml` metadata across all 24 skills (locking `flow`, `arena`, and `swarm` alongside the 6 outward-writing skills); added `rules/codex.md`, `qstack session-context --runtime codex --format codex-hook`, and `qstack setup-codex` (creates `~/.local/bin/qstack` shim and idempotently wires `~/.codex/hooks.json`); added read-only `claude` reviewer backend to `defaults.json`, `bin/qstack`, `backends.md`, and `peer-review-*`.
- **`v0.6.0` (2026-11-24)** — Enforced `merge.highRiskPaths` and populated `merge.selfApproval.statementLinePrefix` in `merge-watch` (plus `doctor` validation and `try/finally` temp-file cleanup); added deterministic `qstack tree-snapshot` and wired it into `peer-review-code`, `peer-review-prd`, and `codex-debug`; isolated `codex-debug` from `mainCheckout` via disposable detached worktrees; added GitHub Actions CI (`.github/workflows/ci.yml` on Python 3.9 & 3.12); aligned `README.md` and `examples/dust-iq/qstack.json`.
- **`v0.5.0` (2026-11-24)** — Multi-model peer review: renamed `codex-review-code` / `codex-review-prd` to `peer-review-code` / `peer-review-prd` with configurable multi-backend dispatch (`codex`, `antigravity` via `agy`, or parallel multi-model runs with consensus/disagreement synthesis); added `reviewers.default` & `reviewers.antigravity` config, `qstack reviewers` CLI, shared `backends.md` (with pre/post clean-tree verification for non-read-only sandboxes), and updated `qstack doctor`.
- **`v0.4.1` (2026-11-24)** — Hardened `merge-watch` to pin `headRefOid` before and after checks and pass `--match-head-commit <sha>` to `gh pr merge` (preventing concurrent-push races); fixed `worktree-leftovers` to expand git-collapsed ignored directories containing allowlisted `linked`/`copied` files; restored `disable-model-invocation: true` + `agents/openai.yaml` metadata across absorbed skills; removed broken `dotnet format` entry from `examples/dust-iq/qstack.json`.
- **`v0.4.0` (2026-11-24)** — Self-contained release: absorbed 14 engineering skills (`grilling`, `domain-modeling`, `to-spec`, `to-tickets`, `tdd`, `code-review`, `pr`, `implement-spec`, `triage`, `wayfinder`, `diagnosing-bugs`, `research`, `codebase-design`, `handoff`) natively wired to `.claude/qstack.json`; removed `qstack resolve`, `readThrough`, and the external `mattpocock-skills` dependency; added MIT `LICENSE`.
- **`v0.3.0` (2026-11-24)** — Added deterministic `board-sync`, `pull-main`, and `task` (`list`/`start`/`status`/`note`/`done`) CLIs with full unit test coverage against real temporary git repos; hardened `merge.holdPaths` with `.agents/`; added `.claude/worktrees/` desktop-session protection to `git-worktree`.
- **`v0.2.0` (2026-11-19)** — Added `git-commit`, `task`, `git-worktree` skills, `qstack merge-watch`, `sprint-name`, `worktree-leftovers`, and worktree fallback to main checkout config.
- **`v0.1.0` (2026-11-19)** — Initial configurable `flow`, `codex-*`, `arena`, `swarm`, pace/autonomy/worker rules, and `bin/qstack` config engine.

---

## Attribution

See [LICENSE](LICENSE) (MIT):

- `skills/grilling`, `skills/domain-modeling`, `skills/write-spec`, `skills/write-plan`, `skills/tdd`,
  `skills/code-review`, `skills/pr`, `skills/execute-plan`, `skills/triage`, `skills/wayfinder`,
  `skills/diagnosing-bugs`, `skills/research`, `skills/codebase-design`, and `skills/handoff` are
  adapted from [`mattpocock/skills`](https://github.com/mattpocock/skills) (`v1.3.2` / `main@bbadaa6`, MIT) and wired
  directly into `.claude/qstack.json`.
- `skills/arena`, `skills/swarm`, `skills/reframe`, `skills/autopilot` (inspired by `poteto-mode` and
  `show-me-your-work`), and the bar and report sections of `rules/worker.md` are adapted
  from `pstack` (cursor/plugins, MIT).
- `skills/pr`'s Summary visuals menu is adapted from Dex Horthy's `show-me` (Humanlayer).
