---
name: research
description: Investigate a question against high-trust primary sources and capture the findings as a Markdown file in the repo. Use when the user wants a topic researched, docs or API facts gathered, or reading legwork delegated to a background agent.
---

# Research

Spin up a **background agent** with a fresh context window to do the research (pairing it with a deadline wake-up per `rules/pace.md`), so you keep working while it reads. When inside a qstack project, run `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" worker-rules` and start the subagent's brief with `Read <path> before anything else.`

Its job:

1. Investigate the question against **primary sources** (official docs, source code, specs, first-party APIs), not secondary write-ups. Follow every claim back to the source that owns it.
2. Write the findings to a single Markdown file, citing each claim's source.
3. Save it where the project keeps such notes: durable repo findings go under `cfg.docs.knowledgeDir` (in that directory's format); issue-scoped scratch notes go under `<main checkout>/<cfg.task.workDir>/<issue>/`; outside a qstack project, match the repo's convention or pick a sensible location and say where.
