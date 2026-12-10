---
name: dashboard
description: Open or export the project-scoped management progress dashboard (`qstack dashboard`). Visualizes project progress, per-task completion (done vs open), GitHub Projects v2 board & Sprint progress, linked PR/CI status, requirement & design specs, local roadmap milestones, Wayfinder maps, linked worktrees, Autopilot runs & decision trails, SHA-bound evidence, and delivery metrics. Use when the user asks to view project progress, open the project dashboard, export a static status HTML report, or check overall completion across issues and specs.
allowed-tools: Bash(python3 *), Bash(git *), Bash(gh *)
---

# dashboard

`qstack-dashboard` (optional companion plugin for `qstack`, also accessible via `qstack dashboard` when installed) renders a self-contained, project-following management progress page backed by `.claude/qstack.json` (plus local git/worktree/spec/autopilot/evidence/events state and live GitHub Issues, PRs, and Projects v2 data via `gh`).

## Modes

### 1. Live local dashboard (`serve`, default)

Starts a loopback-only (`127.0.0.1`) HTTP server scoped to the current repository with live refresh, static HTML export, guarded `REMOVABLE` worktree sweep, local project todos (`.work/dashboard-todos.json`), and guarded local Markdown AC/roadmap checkbox toggles:

```bash
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack-dashboard"                 # default port from cfg.dashboard.defaultPort (4173)
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack-dashboard" serve --no-open --port 4173
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack-dashboard" serve --offline # local git/specs/roadmap/workspace only
```

### 2. Static single-file HTML export (`build`)

Generates a zero-dependency single-file HTML snapshot that follows the project (defaults to `cfg.dashboard.outputPath`, i.e. `.work/dashboard.html`, or whatever path the project configures in `.claude/qstack.json`, such as `docs/progress.html`):

```bash
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack-dashboard" build
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack-dashboard" build --out docs/progress.html --open
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack-dashboard" build --offline --json
```

### 3. Machine-readable snapshot (`data`)

Prints the aggregated JSON snapshot (project metadata, summary roll-ups, tasks, PRs, specs, roadmap, Wayfinder maps, worktrees, autopilot runs, evidence, and metrics) to stdout:

```bash
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack-dashboard" data            # optional: --offline --fetch --days 30
```

> When `~/.local/bin/qstack` is on `PATH` and `qstack-dashboard` is installed, `qstack dashboard [serve|build|data]` proxies to the exact same implementation.

## Project-specific configuration (`.claude/qstack.json`)

Each repository controls how its dashboard looks, what fields it reads, whether guarded GitHub writes are opted in, and where snapshots are exported via the `dashboard` team section:

```json
{
  "dashboard": {
    "enabled": true,
    "title": "My Project",
    "subtitle": "Core platform delivery tracker",
    "outputPath": ".work/dashboard.html",
    "defaultPort": 4173,
    "statsDays": 30,
    "issueLimit": 200,
    "closedIssueLimit": 50,
    "roadmapFile": "docs/ROADMAP.md",
    "allowGitHubWrites": false,
    "staleInProgressDays": 7,
    "projectFields": {
      "priority": "Priority",
      "startDate": "Start date",
      "targetDate": "Target date",
      "estimate": "Estimate"
    },
    "sections": ["overview", "timeline", "board", "specs", "workspace", "metrics"]
  }
}
```

- Set `outputPath` to a tracked path (e.g. `"docs/progress.html"`) if the team wants the exported HTML committed or published via GitHub Pages; leave the default `".work/dashboard.html"` to keep snapshots gitignored under `cfg.task.workDir`.
- `issueLimit` caps how many open issues are loaded with full detail; `closedIssueLimit` caps only how many recently updated closed issues get full detail (cards, the detail drawer). Every closed issue is also kept, with a few fields each, in the gitignored cache `<workDir>/dashboard-cache/closed-issues-<owner>__<repo>.json`, which feeds the Epics view and the velocity chart: the first run pages through all closed issues (one GraphQL call per 100), later runs fetch only issues updated since the last sync, and a full resync runs when the last one is older than a day (linking a sub-issue to a closed parent changes neither issue's update time, so only the full resync sees it; each issue lists up to 100 sub-issues, GitHub's limit). `--offline` and live-server edits read the cache without calling GitHub; delete the file to force a full resync. Merged PRs work the same way, with a weekly full resync: the 50 most recently merged get full detail, and every merged PR is kept in `<workDir>/dashboard-cache/merged-prs-<owner>__<repo>.json` for the velocity chart's merged-PR counts (GitHub's PR query has no updated-since filter, so an incremental run pages newest-first and stops at the first PR older than the last sync).
- Set `roadmapFile` to a Markdown checkbox roadmap or JSON milestone file when the project tracks milestones outside GitHub Issues.
- Set `allowGitHubWrites: true` (team-only config; cannot be overridden in personal files or untrusted worktrees) only when you want the live local dashboard to support guarded GitHub actions: toggling GitHub Issue AC checkboxes (with remote `updatedAt` CAS & line-drift check), changing Projects v2 Status/Sprint, posting `task note` / `--milestone` comments, updating triage labels, and promoting local todos into GitHub Issues.
- Optional Projects v2 fields (`projectFields`) and GitHub Milestones are auto-detected and feed real schedule dates into the Gantt timeline; when absent or offline, all sources degrade cleanly.
- Includes Triage Intake Queue (`docs.triageLabels` + `.out-of-scope/`), Consistency Drift checks (Spec ↔ Issue ↔ Board ↔ PR ↔ Roadmap), Parent/Sub-issue & Blocking Frontier graph, full Wayfinder Decisions/Fog/Tickets, Design Docs, and on-demand local Markdown previews (`/api/doc`).

## Safety guarantees

- Live server binds strictly to `127.0.0.1` and enforces per-request CSP nonces, `X-Frame-Options: DENY`, Fetch Metadata / `Origin` / `Host` checks, and a per-session CSRF token on `POST` actions.
- Zero remote writes by default: GitHub write endpoints (`/api/github/*`) return `403` unless `dashboard.allowGitHubWrites` is explicitly `true` in trusted team config. Every GitHub AC checkbox toggle verifies remote `updatedAt` and exact checkbox line text before editing (`409` on drift).
- Guarded local writes: `/api/todos` writes only to gitignored `<workDir>/dashboard-todos.json` (supports `add`, `edit`, `toggle`, `delete`), `/api/checkbox/toggle` is strictly confined to configured `spec.large.requirementDir` or `dashboard.roadmapFile` `.md` files (rejecting symlinks, path escapes, code fences, and drifted lines with `403`/`409`), and `/api/doc` is strictly confined to repo-internal spec/design/ADR/roadmap/`.out-of-scope`/`.scratch` Markdown files.
- Worktree sweep from the UI executes the same guarded `apply_worktree_sweep` logic as `qstack worktree sweep --apply` (only `REMOVABLE` non-desktop worktrees; never `--force`, never `.claude/worktrees/*`).
