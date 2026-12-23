---
name: write-plan
description: Break a spec, design, or the current conversation into a vertical tracer-bullet implementation plan with blocking edges, and publish it either as GitHub sub-issues/dependencies or as local Markdown files under `.scratch/<feature-slug>/issues/`. Start ONLY when the developer explicitly invokes `/qstack:write-plan` or when `qstack:sdd` / `qstack:flow` runs the planning/split step; never invoke on your own initiative.
disable-model-invocation: true
---

# Write Plan

Break a spec, design, or conversation into an executable **plan** of **vertical tracer-bullet slices**, each declaring which slices **block** it.

## Configuration (read first)

Run `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" config docs.adrDir docs.glossary docs.issueTracker docs.triageLabels ship.issueTemplatesDir` when `.claude/qstack.json` exists, and read:

- `cfg.docs.issueTracker` — how issues, sub-issues, and native blocking edges are created in this repo.
- `cfg.docs.triageLabels` — how `ready-for-agent` maps to this repo's labels.
- `cfg.ship.issueTemplatesDir` — issue templates whose headings new tickets should keep.
- `cfg.docs.glossary` / `cfg.docs.adrDir` — domain language and architectural decisions.

## Process

### 1. Gather context

Work from whatever is already in the conversation context. If the user passes a reference (a spec path like `.scratch/<feature-slug>/spec.md`, a requirement doc, an issue number, or a URL), fetch or read its full contents and comments first.

### 2. Explore the codebase (optional)

If you have not already explored the codebase, do so to understand the current state of the code. Slice titles and descriptions should use the project's domain glossary vocabulary, and respect ADRs in the area you're touching.

Look for opportunities to prefactor the code to make the implementation easier. "Make the change easy, then make the easy change."

### 3. Draft vertical slices

Break the work into **tracer bullet** slices:

- Each slice cuts a narrow but COMPLETE path through every layer (schema, API, UI, tests): vertical, NOT a horizontal slice of one layer.
- A completed slice is demoable or verifiable on its own and names the `AC-nn` criteria it proves.
- Each slice is sized to fit in a single fresh context window.
- Any prefactoring comes first.

Give each slice its **blocking edges**: the other slices that must complete before it can start. A slice with no blockers can start immediately.

**Wide refactors are the exception to vertical slicing.** A **wide refactor** is one mechanical change (rename a column, retype a shared symbol) whose blast radius fans across the whole codebase, so a single edit breaks thousands of call sites at once and no vertical slice can land green. Sequence it as **expand–contract**: expand first so nothing breaks, migrate call sites in blast-radius-sized batches blocked by the expand, then contract once no caller remains. (Production schema changes that require expand → deploy → use follow the same expand-then-use ordering.)

### 4. Quiz the user

Present the proposed plan as a numbered list. For each slice, show:

- **Title**: short descriptive name
- **Blocked by**: which other slices (if any) must complete first
- **What it delivers**: the end-to-end behaviour this slice makes work (and which `AC-nn` it covers)

Ask the user:

- Does the granularity feel right? (too coarse / too fine)
- Are the blocking edges correct: does each slice only depend on slices that genuinely gate it?
- Should any slices be merged or split further?

Iterate until the user approves the plan (skip waiting only when the user's request already explicitly approved creating the split).

### 5. Publish the plan (GitHub Issues OR Local Markdown)

Publish the approved slices in dependency order (blockers first) so each slice's blocking edges can reference real identifiers:

- **GitHub / configured issue tracker** (when working from a GitHub issue or when `cfg.docs.issueTracker` is configured and the user wants GitHub issues) → open one issue per slice using the matching template in `cfg.ship.issueTemplatesDir` when present (keeping its headings, placing the slice content under them). If the source was an existing issue, link each slice as its native sub-issue, and wire blockers as native issue dependencies (falling back to a `## Blocked by` section only when the tracker lacks native edges). Apply the label `cfg.docs.triageLabels` maps to `ready-for-agent` (replacing any default `needs-triage` label).
- **Local Markdown files** (when no issue tracker is configured, working offline, planning from `.scratch/<feature-slug>/spec.md`, or when the user / `qstack:sdd` chose local mode) → write one file per slice under `.scratch/<feature-slug>/issues/<NN>-<slug>.md`, numbered from `01` in dependency order (reusing `<feature-slug>` from `.scratch/<feature-slug>/spec.md` when present).

Work the **frontier**: any slice whose blockers are all done. Do NOT close or modify any parent issue.

<local-ticket-template>

# <NN>: <Slice title>

**Spec:** `../spec.md` (or linked spec path)

**What to build:** the end-to-end behaviour this slice makes work, from the user's perspective, not a layer-by-layer implementation list.

**Blocked by:** the numbers/titles of the slices that gate this one, or "None (can start immediately)".

**Status:** ready-for-agent

- [ ] AC-01: <Acceptance criterion 1>
- [ ] AC-02: <Acceptance criterion 2>

</local-ticket-template>

<issue-template>

## Parent

The parent issue's title followed by its reference on the tracker (if the source was an existing issue, otherwise omit this section).

## What to build

The end-to-end behaviour this slice makes work, from the user's perspective, not layer-by-layer implementation.

## Acceptance criteria

- [ ] AC-01: <Criterion 1>
- [ ] AC-02: <Criterion 2>

## Blocked by

- A reference to each blocking slice, or "None (can start immediately)". Omit this section when blockers were set as native edges.

</issue-template>

In either form, avoid specific file paths or code snippets unless a prototype produced a decision-rich snippet (state machine, reducer, schema, type shape) that prose cannot express cleanly.
