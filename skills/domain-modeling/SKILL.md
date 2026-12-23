---
name: domain-modeling
description: Build and sharpen a project's domain model. Use when discussing codebase terminology, writing or editing a GLOSSARY.md, recording or editing an ADR, or during `qstack:flow` large-tier spec review gates.
---

# Domain Modeling

Actively build and sharpen the project's domain model as you design. This is the *active* discipline: challenging terms, inventing edge-case scenarios, and writing the glossary and decisions down the moment they crystallise. (Merely *reading* `GLOSSARY.md` for vocabulary is not this skill: that's a one-line habit any skill can do. This skill is for when you're changing the model, not just consuming it.)

## Configuration (read first when in a qstack project)

Run `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" config docs.adrDir docs.domain docs.glossary` when `.claude/qstack.json` exists:

- `cfg.docs.domain` — project-specific domain/glossary/ADR rules; **when present, it wins over the default layouts below.**
- `cfg.docs.glossary` — glossary path (default: root `GLOSSARY.md`). Search large glossaries by term rather than loading them whole.
- `cfg.docs.adrDir` — ADR directory (default: `docs/adr`). Follow its own `README.md` numbering and index rules when one exists.

## Default file structure

Most repos have a single [bounded context](https://martinfowler.com/bliki/BoundedContext.html), in the DDD sense:

```
/
├── GLOSSARY.md
├── docs/
│   └── adr/
│       ├── 0001-event-sourced-orders.md
│       └── 0002-postgres-for-write-model.md
└── src/
```

If a `GLOSSARY-MAP.md` exists at the root (and `cfg.docs.domain` does not mandate a single context), the repo has multiple contexts pointing to where each glossary lives.

Create files lazily: only when you have something to write. If no glossary exists, create one when the first term is resolved. If no ADR directory exists, create it when the first ADR is needed.

## During the session

### Challenge against the glossary

When a term conflicts with existing language in `GLOSSARY.md`, call it out immediately. "Your glossary defines 'cancellation' as X, but you seem to mean Y. Which is it?"

### Sharpen fuzzy language

When vague or overloaded terms appear, propose a precise canonical term. "You're saying 'account': do you mean the Customer or the User? Those are different things."

### Qualify generic nouns

When a generic noun (action, event, status, type) would mean two things in one context, **qualify** it with the concept that owns it: **Message Action**, not **Action**. Across contexts, leave it bare: the context already **qualifies** it.

### Discuss concrete scenarios

When domain relationships are being discussed, stress-test them with specific scenarios. Invent scenarios that probe edge cases and force precision about the boundaries between concepts.

### Cross-reference with code

When statements about how something works contradict the codebase, surface it: "Your code cancels entire Orders, but you just said partial cancellation is possible. Which is right?"

### Update the glossary inline

When a term is resolved, update the glossary right there. Don't batch these up: capture them as they happen. Follow `cfg.docs.domain` if set, otherwise [GLOSSARY-FORMAT.md](./GLOSSARY-FORMAT.md).

`GLOSSARY.md` should be totally devoid of implementation details. Do not treat it as a spec, a scratch pad, or a repository for implementation decisions. It is a glossary and nothing else.

### Offer ADRs sparingly

Only record an ADR when all three are true:

1. **Hard to reverse**: the cost of changing your mind later is meaningful.
2. **Surprising without context**: a future reader will wonder "why did they do it this way?"
3. **The result of a real trade-off**: there were genuine alternatives and you picked one for specific reasons.

If any of the three is missing, skip the ADR. Follow `cfg.docs.domain` / `<adrDir>/README.md` if present, otherwise [ADR-FORMAT.md](./ADR-FORMAT.md).
