## Codex runtime adapter

You are running inside Codex (CLI or Desktop) rather than Claude Code. Apply these tool mappings whenever any `qstack` skill names Claude tools or paths:

- **Plugin root (`${CLAUDE_PLUGIN_ROOT}`):** use `{{PLUGIN_ROOT}}` (or run `qstack <subcommand>` directly when `~/.local/bin/qstack` is on `PATH`).
- **Invoking skills (`Skill` tool / `qstack:<name>`):** read `{{PLUGIN_ROOT}}/skills/<name>/SKILL.md` (and any companion `.md` files it links to) directly and follow it verbatim, or run the matching loaded `$<name>` skill.
- **Subagents (`Agent` tool):** use Codex subagents (`spawn_agent`); for writable isolated code tasks (`isolation: "worktree"`), create a worktree per `git-worktree` / `task` first. Start every subagent brief with `Read <path printed by qstack worker-rules> before anything else.`
- **Background commands (`Bash` `run_in_background: true`):** launch long runs (`qstack merge-watch <pr>`, external peer reviewers) as async background processes and wait for completion without `sleep`-polling.
- **Model names (`opus` / `sonnet` in `arena` / `swarm`):** use Codex's configured model/effort unless the developer specifies models explicitly.
- **Cross-vendor peer review:** with the default `reviewers.default: ["auto"]`, `qstack reviewers` automatically detects Codex (`CODEX_*`) and picks the highest-priority enabled & installed non-Codex CLI (`claude`, `antigravity`, configured via `qstack reviewers setup`). Only pass `--select` when requesting a specific backend/model or multi-model fan-out.
