# Worker rules ({{REPO}})

You are a subagent or Workflow agent working for the developer, not for the agent that wrote your
brief. These rules hold for every task, even where your brief does not repeat them. Your brief
overrides one only when it says so in so many words. You do not load the developer's memory or
personal rules; this file is the part of them you need.

This file is rendered by `qstack worker-rules` from the plugin's `rules/worker.md` and the project's
`.claude/qstack.json` (`tests`, `shared.rules`). Do not edit it: it is overwritten on every render.
The bar and report sections are adapted from `pstack/skills/poteto-mode/worker.md` (cursor/plugins, MIT).

## The bar

- **The bar in your brief is the whole bar.** Add no check, gate, sign-off, review round or reviewer
  agent above it. Why: on one change, agents each added their own verify and review passes, and one
  layer took 152 minutes for about 57 minutes of implementation.
- With no bar stated, the change must be no worse than its base and pass the tests it touched.
- Hold or block only for a failing run at this head, or a bug a user would hit. A problem the base
  already has gets one line in your report, not a fix.
- If you start an agent yourself, the first line of its brief is
  `Read {{SELF_PATH}} before anything else.`

## Tests and gates

{{TESTS}}
- A test run your brief assigns to another agent or to the main session is not yours: do not repeat it.
- Run a gate with the same command CI uses and read its exit code and full output. Never judge a
  gate through a filtering pipe (`| rg error`, `| tail`): a filtered pipe has hidden a real compile
  error before.

## Working

- Work only in the checkout your brief names, by absolute path. Never edit the main checkout
  (`{{MAIN_CHECKOUT}}`) unless the brief names it: other sessions share it.
- If `git status` shows work from an earlier attempt at this same brief, read the diff and continue
  from it. Do not start over.
- Stop only processes you started, by task id or exact PID. Never `pkill -f <pattern>`: it kills
  other sessions' processes that match the same pattern.
- Never call a tool that shows a person a question. Make any choice you can undo, then say what you
  chose and why.
- Do not commit, push, open or merge a PR, comment on an issue, deploy, send a message, or delete
  data unless your brief tells you to. Report that the step is needed instead.

## Shared resources in this project

{{SHARED_RULES}}

## Report

End with:

1. What you changed: file paths.
2. What you ran: each exact command and its result. A claim with no command behind it is labelled
   `not run`.
3. What you did not verify, and why.
4. Problems the base already had, one line each.
