---
name: to-spec
description: Turn the current conversation into a spec and publish or update it on the project issue tracker (synthesis, no interview). Start ONLY when the developer explicitly invokes `/qstack:to-spec` or when `qstack:flow` runs step B; never invoke on your own initiative.
disable-model-invocation: true
---

# To Spec

This skill takes the current conversation context and codebase understanding and produces a spec. Do NOT interview the user; just synthesize what you already know.

## Configuration (read first)

Run `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" config` when `.claude/qstack.json` exists, and read any non-null docs it points to:

- `cfg.docs.issueTracker` — how issues are created and edited in this repo.
- `cfg.docs.triageLabels` — label mapping (if `null` or if the project uses a board instead of triage labels for active work, apply no extra label).
- `cfg.docs.glossary` / `cfg.docs.adrDir` — project domain vocabulary and decisions.
- `cfg.spec.mediumTemplate` — issue template whose headings should be preserved when editing or creating a medium-tier spec issue.
- `cfg.autonomy.selfAnswerSpecGates` — whether to settle test seams yourself or confirm them with the user.

## Process

1. **Explore the repo** to understand the current state of the codebase, if you haven't already. Use the project's domain glossary vocabulary throughout the spec, and respect any ADRs in the area you're touching.

2. **Sketch the test seams** at which you're going to test the feature. Existing seams should be preferred to new ones. Use the highest seam possible. If new seams are needed, propose them at the highest point you can. The fewer seams across the codebase, the better — the ideal number is one.
   - If `cfg.autonomy.selfAnswerSpecGates` is `true`, settle the seams yourself from the codebase conventions and record them explicitly in the spec.
   - Otherwise, check with the user that these seams match their expectations.

3. **Write and publish the spec:**
   - **Updating an existing issue** (e.g., inside `qstack:flow` step B for medium tier): edit that issue in place (`gh issue edit <n> --body-file <file>`) rather than creating a duplicate. If `cfg.spec.mediumTemplate` exists, preserve its headings and place the spec sections below under them, including numbered Given/When/Then acceptance criteria (`AC-01`, `AC-02`, ...), the agreed test seams, and Out of Scope.
   - **Creating a new issue:** follow `cfg.docs.issueTracker` (and `cfg.spec.mediumTemplate` when present). Apply the `ready-for-agent` triage label only when `cfg.docs.triageLabels` specifies one and the project uses labels for work state.

<spec-template>

## Problem Statement

The problem that the user is facing, from the user's perspective.

## Solution

The solution to the problem, from the user's perspective.

## User Stories

A numbered list of user stories in the format:

1. As an <actor>, I want a <feature>, so that <benefit>

## Acceptance Criteria

Numbered, testable Given/When/Then criteria (`AC-01`, `AC-02`, ...).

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
