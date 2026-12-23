---
name: write-spec
description: Turn the current conversation into a structured specification (with numbered AC-nn, test seams, and Out of Scope) and publish it either to a GitHub Issue or as a local Markdown file under `.scratch/<feature-slug>/spec.md` (synthesis, no interview). Start ONLY when the developer explicitly invokes `/qstack:write-spec` or when `qstack:sdd` / `qstack:flow` runs the spec step; never invoke on your own initiative.
disable-model-invocation: true
---

# Write Spec

This skill takes the current conversation context and codebase understanding and produces a structured spec. Do NOT interview the user; just synthesize what you already know (run `qstack:grilling` first if requirements are still ambiguous).

## Configuration (read first)

Run `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" config autonomy.selfAnswerSpecGates docs.adrDir docs.glossary docs.issueTracker docs.triageLabels spec.mediumTemplate` when `.claude/qstack.json` exists, and read any non-null docs it points to:

- `cfg.docs.issueTracker` — how issues are created and edited in this repo.
- `cfg.docs.triageLabels` — label mapping (if `null` or if the project uses a board instead of triage labels for active work, apply no extra label).
- `cfg.docs.glossary` / `cfg.docs.adrDir` — project domain vocabulary and decisions.
- `cfg.spec.mediumTemplate` — issue template whose headings should be preserved when editing or creating a medium-tier spec issue.
- `cfg.autonomy.selfAnswerSpecGates` — whether to settle test seams yourself or confirm them with the user (always confirm with the user when invoked from manual `qstack:sdd`).

## Process

1. **Explore the repo** to understand the current state of the codebase, if you haven't already. Use the project's domain glossary vocabulary throughout the spec, and respect any ADRs in the area you're touching.

2. **Sketch the test seams** at which you're going to test the feature. Existing seams should be preferred to new ones. Use the highest seam possible. If new seams are needed, propose them at the highest point you can. The fewer seams across the codebase, the better — the ideal number is one.
   - If invoked from manual `qstack:sdd` or if `cfg.autonomy.selfAnswerSpecGates` is `false`, check with the user that these seams match their expectations.
   - Otherwise (`cfg.autonomy.selfAnswerSpecGates` is `true` inside `qstack:flow`), settle the seams yourself from the codebase conventions and record them explicitly in the spec.

3. **Write and publish the spec (GitHub Issue OR Local Markdown):**
   - **Updating an existing issue** (e.g. `#<n>` passed, or inside `qstack:flow` step B for medium tier): edit that issue in place (`gh issue edit <n> --body-file <file>`) rather than creating a duplicate. If `cfg.spec.mediumTemplate` exists, preserve its headings and place the spec sections below under them, including numbered Given/When/Then acceptance criteria (`AC-01`, `AC-02`, ...), the agreed test seams, and Out of Scope.
   - **Creating a new GitHub issue** (when the developer wants an issue and `cfg.docs.issueTracker` / `gh` is configured): follow `cfg.docs.issueTracker` (and `cfg.spec.mediumTemplate` when present). Apply the `ready-for-agent` triage label only when `cfg.docs.triageLabels` specifies one and the project uses labels for work state.
   - **Local Markdown file** (when no issue tracker is configured, working offline, or the developer / `qstack:sdd` explicitly chooses local mode): write `.scratch/<feature-slug>/spec.md` using a clean kebab-case `<feature-slug>` (matching `qstack:write-plan`'s `.scratch/<feature-slug>/issues/` convention so spec and plan stay together). Never open an unsolicited GitHub issue when the user chose local mode.

<spec-template>

# <Feature Title>

## Problem Statement

The problem that the user is facing, from the user's perspective.

## Solution

The solution to the problem, from the user's perspective.

## User Stories

A numbered list of user stories in the format:

1. As an <actor>, I want a <feature>, so that <benefit>

## Acceptance Criteria

Numbered, testable Given/When/Then criteria using checkboxes so progress can be tracked cleanly:

- [ ] **AC-01:** Given <precondition>, when <action>, then <observable outcome>.
- [ ] **AC-02:** Given <precondition>, when <action>, then <observable outcome>.

## Implementation Decisions

A list of implementation decisions that were made:

- Modules that will be built or modified
- Interfaces of those modules that will be modified
- Technical clarifications, architectural decisions, schema changes, API contracts, and interactions

Do NOT include specific file paths or code snippets unless a prototype produced a decision-rich snippet (state machine, reducer, schema, type shape) that prose cannot capture cleanly.

## Testing Decisions

- What makes a good test (external behavior at agreed seams, not implementation details)
- Which seams/modules will be tested
- Prior art for the tests in the codebase

## Out of Scope

Things explicitly excluded from this spec.

## Further Notes

Any further notes about the feature.

</spec-template>
