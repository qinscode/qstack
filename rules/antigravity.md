## Antigravity runtime adapter

You are running inside Antigravity rather than Claude Code. Apply these tool mappings whenever any `qstack` skill names Claude tools or paths:

- **Plugin root (`${CLAUDE_PLUGIN_ROOT}`):** use `{{PLUGIN_ROOT}}` (or run `qstack <subcommand>` directly when `~/.local/bin/qstack` is on `PATH`).
- **Invoking skills (`Skill` tool / `qstack:<name>`):** read `{{PLUGIN_ROOT}}/skills/<name>/SKILL.md` (and any companion `.md` files it links to) directly via `read_file` and follow it verbatim. The ten manual-only skills (`autopilot`, `project-manager`, `write-spec`, `write-plan`, `execute-plan`, `triage`, `wayfinder`, `handoff`, `reframe`, `create-verification-skill`) are intentionally absent from `.agents/skills/` so Antigravity cannot trigger them implicitly; load them from `{{PLUGIN_ROOT}}/skills/<name>/SKILL.md` only when explicitly invoked or when `sdd` / `flow` reaches that step.
- **Subagents (`Agent` tool):** use `invoke_subagent` (`TypeName` `"research"` or `"self"`, `Workspace` `"share"` or `"branch"`). Start every subagent brief with `Read <path printed by qstack worker-rules> before anything else.`
- **Background commands (`Bash` `run_in_background: true`):** launch long runs (`qstack merge-watch <pr>`, external peer reviewers) via `run_command` with `WaitMsBeforeAsync: 500` and `NotificationTimeoutSeconds`, and wait for completion without `sleep`-polling. Use `schedule` (`DurationSeconds`, `TimerCondition: "any"`) for wake-up deadlines.
- **Model names (`opus` / `sonnet` in `arena` / `swarm`):** use `"inherit"` unless the developer asks for a specific model.
- **Cross-vendor peer review:** with the default `reviewers.default: ["auto"]`, `qstack reviewers` automatically detects Antigravity (`ANTIGRAVITY_AGENT=1`) and picks the highest-priority enabled & installed non-Antigravity CLI (`codex`, `claude`, configured via `qstack reviewers setup`). Only pass `--select` when requesting a specific backend/model or multi-model fan-out.
