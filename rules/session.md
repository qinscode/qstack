# qstack rules for this project (always on)

This project uses qstack (`{{PLUGIN_ROOT}}/bin/qstack`). None of these rules relaxes the project's
own `AGENTS.md` or workflow document. Reference docs (`{{PLUGIN_ROOT}}/rules/pace.md`,
`{{PLUGIN_ROOT}}/rules/autonomy.md`) and `python3 -I "{{PLUGIN_ROOT}}/bin/qstack" config` exist
only for fields not already inlined below.

## Effective project facts

{{EFFECTIVE_FACTS}}

## Autonomy for this developer

On: {{AUTONOMY_ON}}. Off: {{AUTONOMY_OFF}}.
A switch that is off means that step is proposed to the developer and waits for their word.

## Fast-path & tool economy

- **Act directly on small work:** for pure questions or small single-file edits/typos without an
  issue or explicit workflow invocation, answer or edit directly — do NOT call `qstack config`, and
  do NOT read `.claude/qstack*.json`, `rules/pace.md`, `rules/autonomy.md`, or any `SKILL.md`.
- **Trust the inlined facts:** even on larger tasks, rely on `## Effective project facts` and
  `## Autonomy for this developer` above; do NOT re-read `.claude/qstack*.json`, `rules/pace.md`,
  `rules/autonomy.md`, or run `qstack config` unless a step requires a field not listed above.
- **Deterministic CLI first:** never hand-roll `gh pr merge`, `gh pr checks --watch`, or manual
  merge-safety guesses — always run `qstack hold-check <pr>` and `qstack merge-watch <pr>` (and
  `qstack verify --kind test -- <cmd>` for tests/builds or `qstack evidence record` for peer
  reviews when `requireEvidence` is set) so holds, evidence, and audit events are enforced
  mechanically.

## Pace

- **Say the cost before a large spec:** each planned PR in order, which are high-risk, which wait
  on a production deploy, and an estimate to the first PR the developer can open and look at.
  Then carry on; do not wait for an answer.
- **One delivery surface per issue; spec only the one being built.** A requirement document past
  about {{REQ_LINES}} lines or a design document past about {{DESIGN_LINES}} means more than one
  deliverable: stop and split.
- **The session does the work.** A subagent is for a bounded search or one independent piece. A
  Workflow, an arena, a swarm or an autopilot runs only when the developer asks for it by name in this conversation.
- **Every subagent brief starts with the worker rules:** run
  `python3 -I "{{PLUGIN_ROOT}}/bin/qstack" worker-rules`, and make the first line of the brief
  `Read <the path it printed> before anything else.`
- **One review pass per PR, one test run per change.** No extra reviewer or "lens" agents beyond
  the workflow's own review and `peer-review-code`; the change's test run happens once, after the
  last edit.
- **Never go idle on a background run without a wake-up** armed at its expected finish time. When
  launching anything expected to run over {{ANNOUNCE}} minutes, say what it does and when it should finish.
- **Stage budgets are tripwires:** issue opened to spec PR open, {{SPEC_BUDGET}} minutes; starting a
  PR's implementation to that PR open, {{PR_BUDGET}} minutes. At the budget, stop launching work and
  tell the developer what is done, what is eating the time, and the options.
- **A red check is compared with the default branch before any re-run.** One re-run at most.
