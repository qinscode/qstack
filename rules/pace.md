# Pace

These rules exist to stop one failure: the orchestration around a change costing far more than the
change. They were written after a large-tier change ran 8 hours in one day and produced a 404 KB
spec (requirement 1,133 lines, design 2,930 lines) and one unmerged schema PR, with nothing the
developer could open in a browser. Measured from that session's transcripts: the coordinating
session was idle for 388 of 469 minutes, waiting on background Workflow runs nobody was watching;
42 agents spent 153 minutes on the spec and read it back 243 times; one layer's Workflow took 152
minutes for about 57 minutes of implementation. The same day another large-tier change (requirement
221 lines, design 292 lines, an expand PR and a use PR) went from session start to closed in about
55 minutes. The pipeline was not the slow part; the orchestration around it was.

Numbers in `code font` below are configuration keys of `.claude/qstack.json` or the personal files
(`qstack config` prints the merged values). Where one of these rules conflicts with a skill's own
text, this file wins. None of them relaxes a rule of the project (`AGENTS.md`, the workflow document).

## Rules

- **Say the cost before the spec.** Before writing any large-tier spec, tell the developer in chat
  and in the first task note: each planned PR in order, which are high-risk under the project's
  change policy (`docs.changePolicy`), which must wait for a production deploy (expand, then use),
  and a wall-clock estimate for the first PR that shows something they can open and look at. Then
  carry on with the first deliverable; do not wait for an answer. Why: on the 8-hour change, its
  eight PRs, four of them high-risk, were first listed for the developer at hour 8.
- **One delivery surface per issue; spec only the one being built.** A feature that reaches people
  in more than one way (a page, a downloadable file, a scheduled email) is opened as separate
  issues, one per surface, in the order they ship. Write each one's spec only when its turn comes;
  what a later issue needs is one line under Out of Scope in the current one. Why: one document
  that specified three surfaces (25 requirements, 54 acceptance criteria) made every review round
  work through PDF and email details before a single tile existed.
- **The first use PR shows the real thing.** The first PR after an expand-only schema PR puts the
  feature where the developer can open it, with real data. An expand PR adds only the columns and
  tables its own issue uses.
- **Spec size is a stop signal.** A requirement document past `spec.maxRequirementLines` lines, or
  a design document past `spec.maxDesignLines`, means the change is more than one deliverable: stop
  and split it instead of writing more. Exact statements are the goal, not more cases.
- **The session does the work; a Workflow only when the developer asks for one.** Write the spec
  and implement each PR in the session itself. A subagent is for a bounded search or one
  independent piece. The Workflow tool runs only when the developer asks for it in that
  conversation, and then for independent items (a batch of unrelated issues), never for the phases
  of one change (draft, review, fix, verify). Why: every Workflow agent starts cold and reloads the
  spec and the code, so a phase that is five minutes of work costs ten to forty.
- **Never go idle on a background run without a wake-up.** Whatever you launch in the background
  (a Workflow, a long agent, a CI watch), arm a wake-up at its expected finish time in the same
  message. When it fires and the run is not done, read the run's state, deal with a stalled or
  failed agent yourself, and tell the developer in one line. Why: a network drop killed two agents
  and the run sat until the developer noticed 75 minutes later.
- **Stage budgets are tripwires.** From issue opened to spec PR open: `pace.specBudgetMinutes`.
  From starting a PR's implementation to that PR open: `pace.prBudgetMinutes`. Arm the wake-up
  above at the budget. When a stage reaches it, stop launching new work and send one message: what
  is done, what is eating the time, and the options (cut scope, a new estimate, carry on).
- **A red check is compared with the default branch before any re-run.** Look at the failing
  test's name, then at the same job on the default branch and at open issues that track a flake.
  If the default branch is red on the same test, do not re-run: wait for or make the fix, merge
  the default branch in, push. One re-run at most for anything else. Why: a PR was re-run on a
  flake the default branch already had, failed again, and only moved 45 minutes later.
- **One review pass per PR, one test run per change.** Outside the project workflow's own review
  (`code-review`) and `peer-review-code` (using the configured `reviewers.default`, or skipped when
  `reviewers.enabled` is `false` or `reviewers.default` is empty), do not add extra reviewer or "lens" agents. None of these rules
  relaxes the project's workflow document. Each test run the change calls for happens once, after the last edit, by the main
  session or one named agent; no other agent repeats it. Why: one layer ran the same 7-to-12-minute
  test projects in the implementer, a verify agent, a fix agent, a re-verify agent and the main
  session.
- **Every subagent brief starts with the worker rules.** Run `qstack worker-rules`; the first line
  of every prompt handed to a subagent or a Workflow agent is
  `Read <the path it printed> before anything else.` The rest of the brief is the goal, the
  checkout's absolute path, the task, and the bar (what must be true for the task to count as
  done). A rule every subagent must follow goes into the project's `shared.rules` or the plugin's
  `rules/worker.md`, not into each brief.
- **Arena, swarm, and autopilot run only when the developer asks for them by name.** Never on your own
  initiative, as a step of `flow`, or as a second review of a PR. Saying in one line that an arena
  or autopilot run would fit is fine. Every autopilot run is capped by `pace.autopilot`
  (`maxIterations`, `maxStagnant`, `budgetMinutes`) enforced in code by `qstack autopilot`.
- **Start independent pieces at the start.** When planning, name every piece that needs nothing
  from the others and start it in its own worktree at the same time as the first piece.
- **Say when it will finish.** When launching anything expected to run over
  `pace.announceOverMinutes` minutes, say in chat what it is doing and when it should finish.
