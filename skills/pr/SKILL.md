---
name: pr
description: Write a high-signal PR body using visual summaries (pseudocode, call trees, component trees, file trees, Mermaid, diffs), concrete before/after evidence, and merge-danger assessment. Integrates natively with `cfg.ship.prTemplate`.
metadata:
  credits:
    skill: show-me
    author: Dex Horthy
    organisation: Humanlayer
    url: "https://github.com/humanlayer/skills/blob/main/plugins/show-me/skills/show-me/SKILL.md"
---

# Pull Request Body

Write concise, high-signal PR descriptions. When in a qstack project (`python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" config docs.glossary ship.prTemplate`), read `cfg.ship.prTemplate` and `cfg.docs.glossary` (default `GLOSSARY.md`):

- If `cfg.ship.prTemplate` exists, mirror its headings (putting Summary into its Summary section, Evidence into its Test Plan/Evidence section, and Merge Danger into its Risk/Rollback section).
- When the change proves numbered acceptance criteria, add an `## AC → evidence` section mapping each criterion to its concrete proof.
- Never write computed delivery states (`Merged`, `Shipped`) into the PR body.

Default structure (when no project template overrides the headings):

```markdown
## Summary

<diagram, diff-sketch, or tree>

## Evidence

- **Before:** <screenshot/output/failing test run>
  **After:** <screenshot/output/passing test run>

## Merge Danger

**Door:** <one-way or two-way>

<optional: description>

**Blast Radius:** <one-word description>

<optional: potential ramifications of merge>
```

## Sections

Skip all preambles and keep prose brief. Use the project's domain language from the glossary.

### Summary

Pick the smallest view that makes the key point clear:

- **Pseudocode** for logic or algorithms:

```text
on(save)
  if content is unchanged
    return cached result
  write new content
  return fresh result
```

- **Call tree** for runtime control flow:

```text
submitForm
  createSession
    persistPrompt
    launchAgent
  navigateToSession
```

- **Component tree** for UI structure, including important state and module boundaries:

```text
<SessionPage> (apps/example/src/routes/session.tsx)
  useSessionEvents()
  <SessionToolbar>
    <RunSkillButton> (packages/ui)
```

- **Shallow file tree** for file responsibility or broad refactors:

```text
src/
├── commands/       # parses user actions
├── sessions/       # owns session state
└── transport/      # sends API requests
```

- **Mermaid** for component interactions, control flow, or data flow:

```mermaid
sequenceDiagram
    participant User
    participant UI
    participant Daemon
    User->>UI: choose command
    UI->>Daemon: send expanded prompt
    Daemon-->>UI: stream result
```

- **Diff** when the point is what changed inside an existing shape (component tree, file layout, call tree, or state flow):

```diff
 on(save)
-  write content
+  if content is unchanged
+    return cached result
+  write new content
+  invalidate cache
```

- **Full block** when most of it is new or omitted context would hide ownership or ordering.

Place each visual next to the short text it supports. Use one or two views that answer the reviewer's question; do not overwhelm the reader.

### Evidence

Concrete proof that the change works — show before and after:

- Screenshots are S-tier for visual changes.
- Execution-based evidence is A-tier: exact commands run, test results, console output.

### Merge Danger

- **Door**: **two-way** (cheap to revert/roll back) vs **one-way** (destructive, schema/data migration, or hard-to-reverse contract).
- **Blast Radius**: concise scope of impact (e.g., `isolated`, `web-reports`, `schema-wide`, `all-clients`) plus concrete ramifications if something goes wrong.
