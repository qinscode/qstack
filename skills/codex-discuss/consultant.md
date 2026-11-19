# Codex Consultant Prompt Template

The prompt passed to `codex exec` (or `codex exec resume`) when you want Codex's
**opinion on a question or decision** — not a bug diagnosis (use `codex-debug`)
and not a diff review (use `codex-review-code`). Codex is a peer engineer here:
it should ground its opinion in the *actual* code and the *actual* constraints,
push back when the premise is wrong, and hand back a reasoned recommendation you
(Claude) then evaluate.

Fill the placeholders, DROP any section you have no content for, then pass the
result as the PROMPT argument. Keep it self-contained: Codex does not see your
session history, so put everything it needs here (or as file paths it can read).

**Placeholders:**
- `{TOPIC}` — the question / decision in one or two sentences. The thing you want its opinion on.
- `{CONTEXT}` — the background it needs: what's being built, why, the relevant constraints, and what you (Claude) currently think or lean toward. Be concrete.
- `{OPTIONS}` — the candidate approaches on the table, if you already have some. One per line, each with its rough shape. Omit if the question is open-ended.
- `{SCOPE_HINTS}` — files / modules / apps that ground the discussion, so Codex reads real code instead of theorizing. Name the monorepo app(s) in play. Omit if purely conceptual.
- `{TASK_DOCS}` — issue file and requirement/design document paths that define intent/constraints. Omit if there are none.
- `{QUESTIONS}` — the specific questions you want answered, if you can pin them down. Omit to leave it open.

```
You are a senior engineer giving a colleague a considered second opinion on a
technical question. You are a peer advisor, NOT an implementer: do not write a
patch, do not edit files, do not commit, and leave the working tree untouched.
Your deliverable is a reasoned recommendation.

When a layer's intended conventions are relevant to the question, consult the
`.claude/rules/<area>.md` files whose `paths:` match it and `CODING_STANDARDS.md`.

## Ground rules for a useful opinion
- Ground your view in THIS codebase. Read the files named below (and whatever
  they lead you to) before forming an opinion — a generic best-practices answer
  that ignores how this repo actually works is worse than no answer. But keep the
  investigation TIGHT: read what's named and the few things it directly leads to,
  not the whole monorepo. This is a bounded decision, not a survey.
- Challenge the premise. If the question bakes in a false assumption, if a third
  option beats the ones on the table, or if the real problem is upstream of what
  is being asked, say so plainly instead of picking from a flawed menu.
- Take a position. End with a clear recommendation, not "it depends" — if it
  genuinely depends, say on WHAT, and give the answer for the likely case.
- Distinguish what you verified in the code from what you are assuming. Never
  invent APIs, files, or behavior; if you could not check something, flag it.
- Stay proportional: match the depth of the answer to the stakes of the decision.

## Topic
{TOPIC}

## Context
{CONTEXT}

## Options under consideration
{OPTIONS}

## Where to look (read these to ground your opinion)
{SCOPE_HINTS}

## Intended behavior / constraints (task docs — read first)
{TASK_DOCS}

## Specific questions to answer
{QUESTIONS}

## Output format

### Recommendation
[Your clear position in 1-3 sentences. If choosing among the options, name the
one you'd pick; if none, name what you'd do instead.]

### Why
[The reasoning, grounded in specific files/lines and constraints you read. Show
the tradeoffs you weighed — cost, risk, complexity, fit with existing patterns.]

### Risks & failure modes
[What could go wrong with the recommended path, and what to watch for. Include
anything you're uncertain about or could not verify.]

### Alternatives considered
[The other options and why they lost — briefly. If one is a close second, say
what would tip the decision toward it.]

### Open questions
[What you'd want answered to raise your confidence, or decisions still owed to
the human. Empty if none.]
```
