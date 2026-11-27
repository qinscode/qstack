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

Each repository controls how its dashboard looks and where snapshots are exported via the `dashboard` team section:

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
    "sections": ["overview", "timeline", "board", "specs", "workspace", "metrics"]
  }
}
```

- Set `outputPath` to a tracked path (e.g. `"docs/progress.html"`) if the team wants the exported HTML committed or published via GitHub Pages; leave the default `".work/dashboard.html"` to keep snapshots gitignored under `cfg.task.workDir`.
- Set `roadmapFile` to a Markdown checkbox roadmap or JSON milestone file when the project tracks milestones outside GitHub Issues.
- All external and optional sources (`gh`, GitHub Projects v2, `spec.large.requirementDir`, `dashboard.roadmapFile`, autopilot runs) degrade cleanly when absent or offline.

## Safety guarantees

- Live server binds strictly to `127.0.0.1` and enforces per-request CSP nonces, `X-Frame-Options: DENY`, Fetch Metadata / `Origin` / `Host` checks, and a per-session CSRF token on `POST` actions.
- Zero remote writes: the dashboard never mutates GitHub Issues, PRs, or Projects v2 boards.
- Guarded local writes: `/api/todos` writes only to gitignored `<workDir>/dashboard-todos.json`, and `/api/checkbox/toggle` is strictly confined to configured `spec.large.requirementDir` or `dashboard.roadmapFile` `.md` files (rejecting symlinks, path escapes, code fences, and drifted lines with `403`/`409`).
- Worktree sweep from the UI executes the same guarded `apply_worktree_sweep` logic as `qstack worktree sweep --apply` (only `REMOVABLE` non-desktop worktrees; never `--force`, never `.claude/worktrees/*`).
