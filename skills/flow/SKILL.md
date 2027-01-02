---
name: flow
description: Orchestrator that drives one change from issue to merged PR through the project's own workflow (size → task start → spec → review gates → implement → peer review → retro → PR → merge), reading every project fact from `.claude/qstack.json`. Start when the developer asks to run it ("run the flow on #3600", "flow #3600", "flow: <description of a change>"), when they start an issue with the task skill ("start #3600"), or when they continue one ("continue #3600", after the task skill's `status`). Do NOT use for questions about the workflow, or for ordinary coding requests that name neither the flow nor an issue.
---

# flow

One invocation drives one change through the project's workflow, at the tier the change needs.
This file says **when** each step runs. **What the project requires** of a step comes from the
project's configuration and the documents it points to. Every engineering skill this flow invokes
(`qstack:grilling`, `qstack:domain-modeling`, `qstack:write-spec`, `qstack:write-plan`, `qstack:tdd`,
`qstack:code-review`, `qstack:execute-plan`, `qstack:pr`, `qstack:wayfinder`, `qstack:peer-review-*`, `qstack:codex-*`)
lives natively inside `qstack` and reads `.claude/qstack.json` directly.

## Configuration (read first, every run)

```bash
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" config autonomy docs merge.agentMerge merge.holdPaths pace.specGateRounds repo reviewers.default reviewers.enabled ship spec task tests worktree.localFilesScript
```

`cfg.<key>` below means that key of the JSON it prints (merged from the plugin defaults, the
project's tracked `.claude/qstack.json` and the developer's personal files; warnings go to stderr).

- If the project has no `.claude/qstack.json`, stop: tell the developer to run
  `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" init`, fill it in, and run `... qstack doctor`.
- A key that is `null` means the project does not have that thing. Skip the part of the step that
  depends on it and say so in the final report. Never substitute a guess or another project's path.
- Paths in `cfg` are relative to the checkout the work happens in.

Then read, from that checkout: `cfg.docs.workflow` (tiers, steps, task management, where knowledge
goes), `cfg.spec.tierRules`, the task skill named by `cfg.task.skill`, and from the plugin
`${CLAUDE_PLUGIN_ROOT}/rules/pace.md` and `${CLAUDE_PLUGIN_ROOT}/rules/autonomy.md`. Where the
project's documents and this file disagree on what a step requires, the project's documents win.

## When to start

- **By name:** `run the flow on #n`, `flow #n` or `flow: <description>`.
- **By starting an issue:** `start #n`, or a brief that runs the task skill's `start`. Step A is then done:
  begin at section 1, size the change, and go on with the first step after A that its tier runs.
- **By continuing one:** `continue #n`. Go on at the step `task status` shows. When it shows none, size the
  change and take the first step not yet done.

Anything else (a question about the flow, "fix this bug", a request for only a worktree) is not a start;
answer it normally. An `sdd` or `autopilot` run that starts an issue keeps its own steps.

The request authorises the outward writes listed for its tier in [Outward writes](#outward-writes),
as far as `cfg.autonomy` allows, and nothing beyond them. A write the list does not name is asked first.

## Calling bundled skills

- **Model-invocable skills** (`qstack:grilling`, `qstack:domain-modeling`, `qstack:tdd`,
  `qstack:code-review`, `qstack:pr`, `qstack:peer-review-code`, `qstack:peer-review-prd`, `qstack:codex-*`) are called via the Skill tool by their full
  `qstack:<name>` name. The bare `code-review` is Claude Code's built-in review: it reads neither
  the spec nor `cfg.docs.codingStandards`, so it is never a substitute for step E's review. If
  `cfg.docs.workflow` explicitly names a different team review skill, follow `cfg.docs.workflow`.
- **Manual-only outward-writing skills** (`write-spec`, `write-plan`, `execute-plan`) carry
  `disable-model-invocation: true` (and `allow_implicit_invocation: false` for Codex) so an agent
  can never trigger them spontaneously on an ordinary request. When a `flow` run reaches
  one of those steps, read its bundled sibling file `${CLAUDE_PLUGIN_ROOT}/skills/<name>/SKILL.md`
  directly and follow it verbatim.

## 1. Size the change

Apply the tier rules in `cfg.spec.tierRules`, mechanically, from the code the change will touch
(check the paths, do not guess). When the project has no tier rules, use these:

- **Large**: a database migration; authentication or authorization code; infrastructure, CI or
  release tooling; new behaviour in two or more deployable apps; compliance evidence.
- **Medium**: new user-visible behaviour, or more than about half a day of work, and no large trigger.
- **Small**: a development-time bug fix, a rename, a dependency bump, no new behaviour.

Show the tier and the trigger (or the reason for no trigger) to the developer in the first
[progress header](#progress-header), then go on. If the change meets a trigger mid-way, it becomes
large in the same PR: write the requirement document then and run the large-tier steps not yet done.
Record it with `--tier large --tier-reason "<trigger>" --step <the first of those steps>`.

Before step B, apply `rules/pace.md`: tell the developer the planned PRs, which are high-risk,
which wait on a production deploy and the estimate to the first PR they can open and look at; and
when the change has more than one delivery surface (a page, a PDF, an email), open one issue per
surface and run this flow on the first one only.

A programme-sized, foggy effort (more than one session can hold, way not yet visible) is not a flow
run: say so and stop. `qstack:wayfinder` needs the developer to answer its HITL tickets in person,
which this flow cannot stand in for; the developer starts it themselves.

### Progress header

The developer must be able to see, without asking, how big the change is, which mode is running,
where it is and what comes next. Show this in chat after sizing, whenever a step begins, and at every
stop, in the developer's language:

```text
#42 CSV export for the weekly report
Size: Medium (new user-visible behaviour)   Mode: flow (waits for you at: review findings, commit, merge)
✓ A Start → ✓ B Spec → – C Spec review → – D Split → ● E Implement → ○ F Peer review → – G Reconcile → ○ H Retro → ○ I Ship → ○ J Close out
Now: tests for the export endpoint
Next: code review   Waiting for you: nothing
```

`✓` done, `●` now, `○` to do, `–` not planned. `Waiting for you` names the exact answer or action
needed, or says nothing is. With an issue, `task note` prints the size, mode and step lines for you
(see [Notes](#notes)): copy them, and add the first line and the last two. Between notes, and for a
small change with no issue, write them yourself from the table below and `cfg.autonomy`.

## 2. Steps by tier

✓ runs, — is skipped. Where `cfg.docs.workflow` has its own step table, it decides what each tier
requires; this table decides when qstack runs each step.

| Flow step | Small | Medium | Large |
|-----------|:-:|:-:|:-:|
| A. Start (task skill `start`) | — (only when an issue is named) | ✓ | ✓ |
| B. Spec (`qstack:sharpen` first) | — (PR description) | issue body (`qstack:write-spec`) | requirement + design document |
| C. Spec review gates (`qstack:grilling` + `qstack:domain-modeling`, then `qstack:peer-review-prd`) | — | — | ✓ |
| D. Split (`qstack:write-plan`) | — | only when warranted | only when warranted |
| E. Implement (`qstack:tdd` → targeted tests → proof in the running app → `qstack:code-review`) | inline + `qstack:tdd` for a regression test | ✓ | ✓ (or `qstack:execute-plan`) |
| F. `qstack:peer-review-code` | — | ✓ | ✓ |
| G. Reconcile the requirement document | — | — | ✓ |
| H. Compound (session retro) | ✓ | ✓ | ✓ |
| I. Ship (`qstack:pr` body → the ship skill) | ✓ | ✓ | ✓ |
| J. Task skill `done` | only with an issue | ✓ | ✓ |

Steps C.2 and F run the reviewer(s) resolved by `qstack reviewers` (default `["auto"]`: automatically selects the highest-priority enabled & installed cross-vendor CLI outside the active host runtime, with configurable priority and fallback; or multi-model when explicitly configured/selected). When `cfg.reviewers.enabled` is `false` or `cfg.reviewers.default` is empty `[]`, skip them and say so in the final report; step E's `qstack:code-review` is then the change's one review.

The task skill's `note` runs at every stop (see [Notes](#notes)).

### A. Start

- **The issue.** `flow #n` uses issue `n`. `flow: <description>` at medium or large tier opens it:
  from the matching `.github/ISSUE_TEMPLATE/*.yml`, its `title:` prefix and `labels:`, every required
  field as its own heading (and whatever `cfg.docs.issueTracker` adds). A large-tier issue's body
  links to the requirement document once it exists (step B).
- **Task skill `start #n`.** It creates or reuses the issue's worktree, sets up gitignored local
  files via `cfg.worktree.localFilesScript`, creates `<main checkout>/<cfg.task.workDir>/<n>/`,
  assigns the issue, and sets the board status. Every later command runs in that worktree, by
  absolute path or `git -C`; never edit the main checkout (`cfg.repo.mainCheckout`).
- **Small tier without an issue:** work in a new worktree from `origin/<cfg.repo.defaultBranch>`,
  never in the main checkout: `qstack:git-worktree` Steps 1 to 2.5. The ship skill opens the issue
  at PR time when the project wants one.

### B. Spec

**Sharpen the task first (medium, large).** Before you write or complete the spec, read
`${CLAUDE_PLUGIN_ROOT}/skills/sharpen/SKILL.md` and follow its "In a `flow` run": the same outcome, with the
source, the method and the proof a professional would use. It takes minutes, not a round of its own.

The spec files for this change are what the gates review and what `qstack:code-review` checks:

- **Medium:** the issue body. If it lacks a user story, Given/When/Then acceptance criteria numbered
  `AC-nn`, the test seams, or Out of Scope, read `${CLAUDE_PLUGIN_ROOT}/skills/write-spec/SKILL.md` and
  update the issue in place. The medium tier has no spec review gates (step C is large only). For
  the reviews in steps E and F, save the body to `<main checkout>/<cfg.task.workDir>/<n>/issue-<n>.md`
  after every edit and use that path.
- **Large:** written by hand; do not use `qstack:write-spec`. The requirement document goes under
  `cfg.spec.large.requirementDir` as `cfg.spec.large.fileName`, from
  `cfg.spec.large.requirementTemplate`, with the id `cfg.spec.large.idFormat` and every heading
  `cfg.spec.large.requirementContract` requires; its design document goes under
  `cfg.spec.large.designDir` per `cfg.spec.large.designContract`, same file name. Run
  `cfg.spec.large.verifyCommand` in the worktree, then commit both as the branch's first commit,
  holding only the spec. Link the document from the issue body. Stop and split when either document
  passes `cfg.spec.maxRequirementLines` / `cfg.spec.maxDesignLines` (`rules/pace.md`).

### C. Spec review gates (large)

1. **`qstack:grilling` + `qstack:domain-modeling`** — call both in this session (no Workflow, no
   fan-out to reviewer agents). Both read `cfg.autonomy.selfAnswerSpecGates`,
   `cfg.pace.specGateRounds`, `cfg.docs.domain`, `cfg.docs.glossary`, and `cfg.docs.adrDir`
   directly. Write every settled answer back into the requirement and design documents.
2. **`qstack:peer-review-prd`** on the documents step 1 produced, not the draft they replaced: pass
   it the explicit file list (requirement document, design document). The order is load-bearing:
   step 1 settles the spec's open decisions, step 2 checks the result against the codebase.
3. **Residue.** Questions that need a product or business call, findings against a settled decision,
   and findings you cannot verify go to the developer as **one batched list**. Post a task note
   and stop if any of them blocks the implementation; otherwise continue and carry them to the final
   report.

### D. Split (only when warranted)

Split when the change is more than one PR-sized deliverable: deliverables that merge and are verified
on their own, or a production schema change that must land as expand, then use. Otherwise skip.

Read `${CLAUDE_PLUGIN_ROOT}/skills/write-plan/SKILL.md` and follow it. After the split, each
sub-issue is its own PR. Unless the developer asks otherwise, stop here with a task note and offer
one flow run per sub-issue, in blocker order.

### E. Implement

- **Medium and large:** execute directly in this session, preserving every step of the project's
  workflow:
  1. Drive the work with `qstack:tdd` at the seams recorded in the spec (a seam that surfaces during
     the work is settled as step B settles seams and recorded in the spec).
  2. Every test that proves an acceptance criterion names it in its title or a comment beside it,
     in one of `cfg.spec.acceptanceIdFormats`.
  3. Run the targeted tests for every touched project (`cfg.tests.targeted`) plus the cheap gates
     (`cfg.tests.gates`) once after the last edit, and never a command in `cfg.tests.never`: CI
     runs the whole suites. After committing, run `qstack verify --kind test -- <cmd>` on a clean working tree so real pass/exit/duration evidence is recorded for `HEAD`.
  4. Prove a change to what a user sees or does in the running app, as
     [Proof in the running app](#proof-in-the-running-app) says.
  5. Give `qstack:code-review` the fixed point `origin/<cfg.repo.defaultBranch>` and the spec files
     from step B. This is the project workflow's own review (checks `cfg.docs.codingStandards` and
     spec alignment); do not add extra reviewer or lens agents beyond this and step F's
     `qstack:peer-review-code`. Do not commit yet — steps F–I follow.
- **`execute-plan`** (read `${CLAUDE_PLUGIN_ROOT}/skills/execute-plan/SKILL.md`) only when the
  developer explicitly asks for a whole multi-ticket plan in one run (parallel worktree mode; confirm one integration PR may
  close the parent and every sub-issue before starting).
- **Small:** implement directly in the worktree. Call `qstack:tdd` when the fix has a natural
  regression test; run the targeted tests and the cheap gates, and prove a visible change in the
  running app. No `code-review`.

#### Proof in the running app

Every tier, when the change alters what a user sees or does. Skip it otherwise.

1. Follow what `cfg.docs.workflow` names for it. When it names nothing, look for
   `.claude/skills/verify-*/SKILL.md` in the worktree and take the one whose description covers the
   surface you changed.
2. Follow that skill: launch, doctor, drive the changed feature, keep the evidence, clean up. The proof
   goes into the PR's `## AC → evidence`. When the change alters how a feature is reached or operated,
   change its file in the skill's `features/` in this PR.
3. No such skill for this surface: check the app by hand as well as you can, say in the PR how, and
   propose `/qstack:create-verification-skill` once in the final report. Never write one in the middle of
   another change.

### F. `qstack:peer-review-code` (medium, large)

Run it over the branch against `origin/<cfg.repo.defaultBranch>`, with the spec files from step B
as its requirements. It handles its findings per `cfg.autonomy.actOnReviewFindings`
(`rules/autonomy.md`); after any fixes, re-run the build and affected tests, commit, and run
`qstack verify --kind test -- <cmd>` (plus `qstack evidence record --kind review ...`) on the final clean
commit so `merge.requireEvidence` stays bound to the pushed `HEAD`.

### G. Reconcile (large)

Walk every requirement and acceptance criterion against the implementation and record each as
`cfg.spec.large.requirementContract` says to before merging. Run `cfg.spec.large.verifyCommand`
again. Never hand-write a delivery state the project computes (merged, shipped).

### H. Compound (every tier)

Run a quick session retro across 7 lenses — **Navigation**, **Automated checks** (prefer
deterministic checks over prose rules), **Coding standards**, **Global `AGENTS.md`**, **Tool
economy**, **No-ops**, and **Information access** — and route durable candidates where
`cfg.docs.workflow` routes knowledge. Write in this branch, without asking, only these kinds:

- a trap the next implementer would hit → `cfg.docs.rulesDir` (a short, path-scoped rules file);
- a finding someone will need again → `cfg.docs.knowledgeDir`, in that directory's own format, plus
  its index row;
- a judgement-call standard → `cfg.docs.codingStandards`.

**A repeat gets a check, not one more paragraph.** It is a repeat when a rule already covered the
mistake and it happened anyway, when the developer made the same correction before, or when
`qstack log` or `qstack stats` shows similar entries that turn out to be the same problem. Take the
first of these that works, and say why the ones before it do not:

1. Remove the cause: one owner for the state, one supported way, the old way deleted.
2. Make the mistake impossible to write: a type, a schema, a required argument.
3. A check whose message names what to do instead (lint rule, gate).
4. A test of the behaviour.
5. A rule in prose, only for a judgement call that no check can make.

Show that a check or test fails on the real past mistake before you rely on it. In this branch write
only what fits the change's own scope and is not named in the next paragraph; propose the rest with its
evidence: how often, when, and which step of this list. Delete a prose rule once a check replaces it.

Everything else the retro proposes (agent steering files, a new CI job or lint rule, settings,
hooks, personal files, a change to `.claude/qstack.json`) goes into the final report as a proposal,
not written. A file written here that matches `cfg.merge.holdPaths` holds the PR for the developer
(`rules/autonomy.md` → Holds): say so in the final report, with the paths. A tracked file never
links to an untracked one. "Nothing worth recording" is a valid outcome.

### I. Ship

1. **The PR body:** call `qstack:pr` (it maps Summary, Evidence, Merge Danger, and `## AC → evidence`
   directly into `cfg.ship.prTemplate`). `Closes #n` when every criterion is proven at merge;
   otherwise `Refs #n` and whatever `cfg.docs.workflow` requires for a post-release check. A change
   that is high-risk under `cfg.docs.changePolicy` also gets the record that policy requires; the
   developer's own statement in it is never written for them.
2. **The ship skill** (`cfg.ship.skill`), handing it that body:
   - `cfg.autonomy.commitWhenVerified` off → stop here: report that the work is verified and
     ready to ship, and wait.
   - on → it commits, pushes, opens the PR, runs `qstack board-sync`, and launches
     `qstack merge-watch` (which enforces `cfg.autonomy.mergeOnGreen`, `cfg.merge.agentMerge`, and
     `cfg.merge.holdPaths` itself). With `cfg.autonomy.mergeWatch` off there is no watch and no
     merge: the PR stays open for the developer.

   This flow adds nothing to the project's merge rules and relaxes none of them.

### J. Task skill `done`

Run it once the PR is open (the ship skill may already have). Check that it ran; run the missing
parts yourself if not. After a merge, update the default branch from `cfg.repo.mainCheckout` with
`python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" pull-main` (fast-forward only; see
`rules/autonomy.md` → `mergeOnGreen`).

## Notes

Run the task skill's `note` (the whole Done / Next / Blockers note) at every stop: after A (tier and
planned steps, with the cost statement of `rules/pace.md`), after C (gates done, residue), after D,
before any turn ends mid-flow, and whenever the flow stops for the developer.

Every note records where the run is, so `task status` can show it in any later session:

```bash
# First note of the run: size, trigger and step.
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" task note --tier medium --tier-reason "new user-visible behaviour" --step B --stdin <<'EOF'
**Done:** ...
**Next:** ...
**Blockers:** none
EOF

# Later notes: the step now; size, trigger and skipped steps are kept.
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" task note --step E --stdin   # and the note, as above
```

`--step` is the letter of the step that runs now, or the one that runs when the developer answers.
The steps a tier skips are filled in from the table above. Pass `--skip <letters>` (the whole list,
or `none`) when the project's own step table differs, or when a step is dropped, such as F with
reviewers off. A step that runs is taken off the list by itself.

## Outward writes

| Write | Where | Small | Medium | Large |
|-------|-------|:-:|:-:|:-:|
| Open the issue (template) | A | at PR time, by the ship skill | when `flow: <description>` | when `flow: <description>` |
| Assign, board status | A (task skill) | only with an issue | ✓ | ✓ |
| Edit the issue body (spec, link to the requirement document) | B | — | ✓ | ✓ |
| Status comment / milestone comments | Notes | only with an issue | ✓ | ✓ |
| Sub-issues, labels, dependencies | D | — | after approval | after approval |
| Push, PR, board | I | `commitWhenVerified` | `commitWhenVerified` | `commitWhenVerified` |
| Merge on green (`mergeWatch` on) | I | `mergeOnGreen`, no hold | `mergeOnGreen`, no hold | `mergeOnGreen`, no hold |

Everything else that leaves this machine is asked first: comments on other issues, labels beyond
these, closing issues by hand, production data, deploys, releases. Production stays read-only.

## Final report

PR link and merge state (or the check or hold that blocked it); the tier and its trigger; what each
gate fixed and skipped; steps skipped because a `cfg` key was `null` or codex was off; the one
batched residue list; retro proposals not written; anything left to verify after release, with its
due date.
