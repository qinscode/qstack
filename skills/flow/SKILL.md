---
name: flow
description: Orchestrator that drives one change from issue to merged PR through the project's own workflow (size → task start → spec → review gates → implement → codex review → retro → PR → merge), reading every project fact from `.claude/qstack.json`. Start ONLY when the developer explicitly asks to run it, as in "run the flow on #3600", "flow #3600" or "flow: <description of a change>". Do NOT use for questions about the workflow, for ordinary coding requests that do not name the flow, or to resume an issue (that is the task skill's `status`).
---

# flow

One invocation drives one change through the project's workflow, at the tier the change needs.
This file says **when** each step runs. **What the project requires** of a step comes from the
project's configuration and the documents it points to. **How** a plugin step works is never
written here: it is read from that plugin's own files at run time.

## Configuration (read first, every run)

```bash
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" config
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

## Start only on an explicit request

Start when the developer's message asks for the flow by name: `run the flow on #n`, `flow #n`, or
`flow: <description>`. Anything else (a question about the flow, "fix this bug", "continue #n") is
not a start; answer it normally.

The request authorises the outward writes listed for its tier in [Outward writes](#outward-writes),
as far as `cfg.autonomy` allows, and nothing beyond them. A write the list does not name is asked first.

## The read-through rule (one resolver for every plugin step)

Some skills of the `cfg.readThrough.plugin` plugin carry `disable-model-invocation: true`, so the
Skill tool cannot start them. Each step below that names a **read-through** skill runs it like this:

1. Resolve its files. This is the only place the plugin location is computed:

   ```bash
   python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" resolve <skill-name> [<skill-name> ...]
   ```

   It takes the newest version directory under `cfg.readThrough.cache` by version sort, finds the
   skill through that version's `.claude-plugin/plugin.json`, and prints its `SKILL.md` plus every
   companion file it links to. `resolve --check` resolves every skill in `cfg.readThrough.skills`.
2. **If it prints `MISSING:` or exits non-zero, STOP.** Report the missing path to the developer
   verbatim. Never continue from remembered steps, an older version directory, or this file.
3. Read the printed `SKILL.md` and every printed companion **in full**, then follow them as written,
   with only the overrides this file names for that step. Where the plugin text and this file
   disagree on something this file does not override, the plugin text wins.

Skills of that plugin that are model-invocable (`grilling`, `domain-modeling`, `tdd`, `code-review`,
`pr`, `research`, `codebase-design`) are called with the Skill tool, **by their full plugin name**
(`<plugin>:code-review`, `<plugin>:pr`, ...). The bare `code-review` is Claude Code's built-in
review: it reads neither the spec nor the project's coding standards, so it is never a substitute
for step E's review. A read-through skill that itself says "call the Skill tool with X" is followed
literally.

The plugin skills expect the tracker, label and domain setup "provided to you". Here that is
`cfg.docs.issueTracker`, `cfg.docs.triageLabels` and `cfg.docs.domain`. Read the ones a step needs
before running it; if one a step needs is `null` or missing, stop and name it.

## 1. Size the change

Apply the tier rules in `cfg.spec.tierRules`, mechanically, from the code the change will touch
(check the paths, do not guess). When the project has no tier rules, use these:

- **Large**: a database migration; authentication or authorization code; infrastructure, CI or
  release tooling; new behaviour in two or more deployable apps; compliance evidence.
- **Medium**: new user-visible behaviour, or more than about half a day of work, and no large trigger.
- **Small**: a development-time bug fix, a rename, a dependency bump, no new behaviour.

State the tier and the trigger (or the reason for no trigger) to the developer in one line, then go
on. If the change meets a trigger mid-way, it becomes large in the same PR: write the requirement
document then and run the large-tier steps not yet done.

Before step B, apply `rules/pace.md`: tell the developer the planned PRs, which are high-risk,
which wait on a production deploy and the estimate to the first PR they can open and look at; and
when the change has more than one delivery surface (a page, a PDF, an email), open one issue per
surface and run this flow on the first one only.

A programme-sized, foggy effort (more than one session can hold, way not yet visible) is not a flow
run: say so and stop. `wayfinder` needs the developer to answer its tickets in person, which this
flow cannot stand in for; the developer starts it themselves.

## 2. Steps by tier

✓ runs, — is skipped. Where `cfg.docs.workflow` has its own step table, it decides what each tier
requires; this table decides when qstack runs each step.

| Flow step | Small | Medium | Large |
|-----------|:-:|:-:|:-:|
| A. Start (task skill `start`) | — (only when an issue is named) | ✓ | ✓ |
| B. Spec | — (PR description) | issue body | requirement + design document |
| C. Spec review gates (`grilling` + `domain-modeling`, then `codex-review-prd`) | — | — | ✓ |
| D. Split (`to-tickets`) | — | only when warranted | only when warranted |
| E. Implement (`tdd` → targeted tests → `code-review`) | inline + `tdd` for a regression test | ✓ | ✓ (or `implement-spec`) |
| F. `codex-review-code` | — | ✓ | ✓ |
| G. Reconcile the requirement document | — | — | ✓ |
| H. Compound (session retro) | ✓ | ✓ | ✓ |
| I. Ship (`pr` body → the ship skill) | ✓ | ✓ | ✓ |
| J. Task skill `done` | only with an issue | ✓ | ✓ |

Steps C.2 and F need `cfg.reviewers.codex.enabled`. With codex off, skip them and say so in the
final report; step E's `code-review` is then the change's one review.

The task skill's `note` runs at every stop (see [Notes](#notes)).

### A. Start

- **The issue.** `flow #n` uses issue `n`. `flow: <description>` at medium or large tier opens it:
  from the matching `.github/ISSUE_TEMPLATE/*.yml`, its `title:` prefix and `labels:`, every required
  field as its own heading (and whatever `cfg.docs.issueTracker` adds). A large-tier issue's body
  links to the requirement document once it exists (step B).
- **Task skill `start #n`.** It creates or reuses the issue's worktree (branch
  `cfg.task.branchPattern`), and does the project's bookkeeping (assignee, board, work folder
  `<main checkout>/<cfg.task.workDir>/<n>/`). Every later command runs in that worktree, by absolute path or `git -C`;
  never edit the main checkout (`cfg.repo.mainCheckout`), which other sessions share. If the
  worktree lacks the project's gitignored local files and `cfg.worktree.localFilesScript` is set, run
  that script on the worktree (the default-branch copy of it:
  `git show origin/<default>:<script> | bash -s -- <worktree>`).
- **Small tier without an issue:** work in a new worktree from `origin/<cfg.repo.defaultBranch>`,
  never in the main checkout: this plugin's `git-worktree` skill, Steps 1 to 2.5 (branch
  `<type>/<slug>`, directory `<main checkout>/<cfg.worktree.dir>/<date>-<type>-<slug>`, the
  local-files script, `cfg.worktree.installCommand`). A bare `git worktree add` leaves out every
  gitignored local file. The ship skill opens the issue at PR time when the project wants one.

### B. Spec

The spec files for this change are what the gates review and what `code-review` checks:

- **Medium:** the issue body. If it lacks a user story, Given/When/Then acceptance criteria numbered
  `AC-nn`, the test seams, or Out of Scope, write them with the **read-through `to-spec`**, with these
  overrides: edit the existing issue (`gh issue edit n --body-file`) instead of creating a new one;
  keep the headings of `cfg.spec.mediumTemplate` and put `to-spec`'s sections under them; settle the
  seams yourself when `cfg.autonomy.selfAnswerSpecGates` is on (ask otherwise) and record them in the
  body; apply no label unless `cfg.docs.triageLabels` says to. The medium tier has no spec review
  gates (step C is large only). For the reviews in steps E and F, save the body to
  `<main checkout>/<cfg.task.workDir>/<n>/issue-<n>.md` after every edit and use that path.
- **Large:** written by hand; do not use `to-spec`. The requirement document goes under
  `cfg.spec.large.requirementDir` as `cfg.spec.large.fileName`, from
  `cfg.spec.large.requirementTemplate`, with the id `cfg.spec.large.idFormat` and every heading
  `cfg.spec.large.requirementContract` requires; its design document goes under
  `cfg.spec.large.designDir` per `cfg.spec.large.designContract`, same file name. Run
  `cfg.spec.large.verifyCommand` in the worktree, then commit both as the branch's first commit,
  holding only the spec. Link the document from the issue body. Stop and split when either document
  passes `cfg.spec.maxRequirementLines` / `cfg.spec.maxDesignLines` (`rules/pace.md`).

### C. Spec review gates (large)

1. **`<plugin>:grilling` + `<plugin>:domain-modeling`** — call both directly via the Skill tool
   (never `grill-me` or `grill-with-docs`). Run them in this session: no Workflow, no fan-out to
   reviewer agents. With `cfg.autonomy.selfAnswerSpecGates` on, apply that section of
   `rules/autonomy.md` (answer every round yourself from code, docs and conventions, state the
   assumption, consult `codex-discuss` when genuinely uncertain, `cfg.pace.specGateRounds` rounds at
   most, leftovers into Open Questions with their default); off, the developer answers. Glossary and
   ADR rules come from `cfg.docs.domain` (`cfg.docs.glossary`, `cfg.docs.adrDir`), which win over
   the skill's own ADR format. Write every settled answer back into the requirement and design
   documents.
2. **`codex-review-prd`** on the documents step 1 produced, not the draft they replaced: pass it
   the explicit file list (requirement document, design document). The order is load-bearing:
   step 1 settles the spec's open decisions, step 2 checks the result against the codebase.
3. **Residue.** Questions that need a product or business call, findings against a settled decision,
   and findings you cannot verify go to the developer as **one batched list**. Post a task note
   and stop if any of them blocks the implementation; otherwise continue and carry them to the final
   report.

### D. Split (only when warranted)

Split when the change is more than one PR-sized deliverable: deliverables that merge and are verified
on their own, or a production schema change that must land as expand, then use. Otherwise skip.

**Read-through `to-tickets`**, with these overrides: split by deliverable, never by layer; each
ticket is a GitHub sub-issue of this issue, opened from the project's issue template (its headings,
with `to-tickets`' content under them), labelled as `cfg.docs.triageLabels` maps "ready for an
agent", with blockers as native issue dependencies. Its "quiz the user" step stays: creating the
sub-issues waits for the developer's approval unless the request already approved a split.

After the split, each sub-issue is its own PR. Unless the developer asks otherwise, stop here with a
task note and offer one flow run per sub-issue, in blocker order.

### E. Implement

- **Medium and large:** execute directly in this session (flattened from `implement`, preserving
  every step of the project's workflow):
  1. Drive the work with `<plugin>:tdd` at the seams recorded in the spec (a seam that surfaces
     during the work is settled as step B settles seams and recorded in the spec).
  2. Every test that proves an acceptance criterion names it in its title or a comment beside it,
     in one of `cfg.spec.acceptanceIdFormats`.
  3. Run the targeted tests for every touched project (`cfg.tests.targeted`) plus the cheap gates
     (`cfg.tests.gates`) once after the last edit, and never a command in `cfg.tests.never`: CI
     runs the whole suites.
  4. Give `<plugin>:code-review` the fixed point `origin/<cfg.repo.defaultBranch>` and the spec
     files from step B. This is the project workflow's own review (checks `cfg.docs.codingStandards`
     and spec alignment); do not add extra reviewer or lens agents beyond this and step F's
     `codex-review-code`. Do not commit yet — steps F–I follow.
- **`implement-spec`** (read-through) only when the developer asks for a whole spec in one run. Its
  single integration branch and one PR conflict with one-PR-per-sub-issue, so confirm with the
  developer that one PR may close the parent and every sub-issue before starting it.
- **Small:** implement directly in the worktree. Call `<plugin>:tdd` when the fix has a natural
  regression test; run the targeted tests and the cheap gates. No `code-review`.

### F. `codex-review-code` (medium, large)

Run it over the branch against `origin/<cfg.repo.defaultBranch>`, with the spec files from step B
as its requirements. It handles its findings per `cfg.autonomy.actOnReviewFindings`
(`rules/autonomy.md`); after any fixes, re-run the build and the affected tests once.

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

Everything else the retro proposes (agent steering files, a new CI job or lint rule, settings,
hooks, personal files, a change to `.claude/qstack.json`) goes into the final report as a proposal,
not written. A file written here that matches `cfg.merge.holdPaths` holds the PR for the developer
(`rules/autonomy.md` → Holds): say so in the final report, with the paths. A tracked file never
links to an untracked one. "Nothing worth recording" is a valid outcome.

### I. Ship

1. **The PR body:** call `<plugin>:pr`, and put its content into the sections of
   `cfg.ship.prTemplate`, plus an `## AC → evidence` section listing each acceptance criterion and
   its proof. `Closes #n` when every criterion is proven at merge; otherwise `Refs #n` and whatever
   `cfg.docs.workflow` requires for a check that can only happen after release. A change that is
   high-risk under `cfg.docs.changePolicy` also gets the record that policy requires; the
   developer's own statement in it is never written for them.
2. **The ship skill** (`cfg.ship.skill`), handing it that body:
   - `cfg.autonomy.commitWhenVerified` off → stop here: report that the work is verified and
     ready to ship, and wait.
   - on → it commits, pushes and opens the PR.
   - `cfg.autonomy.mergeOnGreen` on, and no hold applies (`rules/autonomy.md` → Holds; run
     `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" hold-check <pr>`) → its background watch merges
     on green by the project's merge rules (`cfg.merge.method`, `cfg.merge.anchorCheck`,
     `cfg.merge.notes`). Otherwise tell it to open the PR and watch without merging.

   This flow adds nothing to the project's merge rules and relaxes none of them.

### J. Task skill `done`

Run it once the PR is open (the ship skill may already have). Check that it ran; run the missing
parts yourself if not. After a merge, update the default branch in the main checkout with
`python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" pull-main` (fast-forward only; see
`rules/autonomy.md` → `mergeOnGreen`).

## Notes

Run the task skill's `note` (the whole Done / Next / Blockers note) at every stop: after A (tier and
planned steps, with the cost statement of `rules/pace.md`), after C (gates done, residue), after D,
before any turn ends mid-flow, and whenever the flow stops for the developer.

## Outward writes

| Write | Where | Small | Medium | Large |
|-------|-------|:-:|:-:|:-:|
| Open the issue (template) | A | at PR time, by the ship skill | when `flow: <description>` | when `flow: <description>` |
| Assign, board status | A (task skill) | only with an issue | ✓ | ✓ |
| Edit the issue body (spec, link to the requirement document) | B | — | ✓ | ✓ |
| Status comment / milestone comments | Notes | only with an issue | ✓ | ✓ |
| Sub-issues, labels, dependencies | D | — | after approval | after approval |
| Push, PR, board | I | `commitWhenVerified` | `commitWhenVerified` | `commitWhenVerified` |
| Merge on green | I | `mergeOnGreen`, no hold | `mergeOnGreen`, no hold | `mergeOnGreen`, no hold |

Everything else that leaves this machine is asked first: comments on other issues, labels beyond
these, closing issues by hand, production data, deploys, releases. Production stays read-only.

## Final report

PR link and merge state (or the check or hold that blocked it); the tier and its trigger; what each
gate fixed and skipped; steps skipped because a `cfg` key was `null` or codex was off; the one
batched residue list; `retro` proposals not written; anything left to verify after release, with
its due date.
