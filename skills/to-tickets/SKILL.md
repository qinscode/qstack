---
name: to-tickets
description: Break a plan, spec, or the current conversation into tracer-bullet tickets with blocking edges and publish them to the project issue tracker (native sub-issues and dependencies on GitHub, or local markdown files when no tracker is configured). Start ONLY when the developer explicitly invokes `/qstack:to-tickets` or when `qstack:flow` runs step D; never invoke on your own initiative.
disable-model-invocation: true
---

# To Tickets

Break a plan, spec, or conversation into a set of **tickets**: tracer-bullet vertical slices, each declaring the tickets that **block** it.

## Configuration (read first)

Run `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" config` when `.claude/qstack.json` exists, and read:

- `cfg.docs.issueTracker` — how issues, sub-issues, and native blocking edges are created in this repo.
- `cfg.docs.triageLabels` — how `ready-for-agent` maps to this repo's labels.
- `cfg.ship.issueTemplatesDir` — issue templates whose headings new tickets should keep.
- `cfg.docs.glossary` / `cfg.docs.adrDir` — domain language and architectural decisions.

## Process

### 1. Gather context

Work from whatever is already in the conversation context. If the user passes a reference (a spec path, an issue number or URL) as an argument, fetch it and read its full body and comments.

### 2. Explore the codebase (optional)

If you have not already explored the codebase, do so to understand the current state of the code. Ticket titles and descriptions should use the project's domain glossary vocabulary, and respect ADRs in the area you're touching.

Look for opportunities to prefactor the code to make the implementation easier. "Make the change easy, then make the easy change."

### 3. Draft vertical slices

Break the work into **tracer bullet** tickets:

- Each slice cuts a narrow but COMPLETE path through every layer (schema, API, UI, tests): vertical, NOT a horizontal slice of one layer.
- A completed slice is demoable or verifiable on its own.
- Each slice is sized to fit in a single fresh context window.
- Any prefactoring comes first.

Give each ticket its **blocking edges**: the other tickets that must complete before it can start. A ticket with no blockers can start immediately.

**Wide refactors are the exception to vertical slicing.** A **wide refactor** is one mechanical change (rename a column, retype a shared symbol) whose blast radius fans across the whole codebase, so a single edit breaks thousands of call sites at once and no vertical slice can land green. Sequence it as **expand–contract**: expand first so nothing breaks, migrate call sites in blast-radius-sized batches blocked by the expand, then contract once no caller remains. (Production schema changes that require expand → deploy → use follow the same expand-then-use ordering.)

### 4. Quiz the user

Present the proposed breakdown as a numbered list. For each ticket, show:

- **Title**: short descriptive name
- **Blocked by**: which other tickets (if any) must complete first
- **What it delivers**: the end-to-end behaviour this ticket makes work

Ask the user:

- Does the granularity feel right? (too coarse / too fine)
- Are the blocking edges correct: does each ticket only depend on tickets that genuinely gate it?
- Should any tickets be merged or split further?

Iterate until the user approves the breakdown (skip waiting only when the user's request already explicitly approved creating the split).

### 5. Publish the tickets to the configured tracker

Publish the approved tickets in dependency order (blockers first) so each ticket's blocking edges can reference real identifiers:

- **GitHub / configured issue tracker (`cfg.docs.issueTracker`)** → open one issue per ticket using the matching template in `cfg.ship.issueTemplatesDir` when present (keeping its headings, placing the ticket content under them). If the source was an existing issue, link each ticket as its native sub-issue, and wire blockers as native issue dependencies (falling back to a `## Blocked by` section only when the tracker lacks native edges). Apply the label `cfg.docs.triageLabels` maps to `ready-for-agent` (replacing any default `needs-triage` label).
- **Local files (no issue tracker)** → write one file per ticket under `.scratch/<feature-slug>/issues/<NN>-<slug>.md`, numbered from `01` in dependency order.

Work the **frontier**: any ticket whose blockers are all done. Do NOT close or modify any parent issue.

<local-ticket-template>

# <NN>: <Ticket title>

**What to build:** the end-to-end behaviour this ticket makes work, from the user's perspective, not a layer-by-layer implementation list.

**Blocked by:** the numbers/titles of the tickets that gate this one, or "None (can start immediately)".

**Status:** ready-for-agent

- [ ] Acceptance criterion 1
- [ ] Acceptance criterion 2

</local-ticket-template>

<issue-template>

## Parent

A reference to the parent issue on the tracker (if the source was an existing issue, otherwise omit this section).

## What to build

The end-to-end behaviour this ticket makes work, from the user's perspective, not layer-by-layer implementation.

## Acceptance criteria

- [ ] Criterion 1
- [ ] Criterion 2

## Blocked by

- A reference to each blocking ticket, or "None (can start immediately)". Omit this section when blockers were set as native edges.

</issue-template>

In either form, avoid specific file paths or code snippets unless a prototype produced a decision-rich snippet (state machine, reducer, schema, type shape) that prose cannot express cleanly.
