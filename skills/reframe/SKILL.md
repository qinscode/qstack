---
name: reframe
description: Teach the expert words for what the developer is building, borrow terms from neighboring fields that solved the same shape of problem, and rewrite their description with them. Start ONLY when explicitly invoked (`/qstack:reframe`, `/reframe`, or "reframe this").
disable-model-invocation: true
---

# Reframe

Adapted from `pstack/skills/reframe` (cursor/plugins, MIT).

Teach the developer the expert words for what they are building. Start from their own files, code, and description, not a summary.

If their description could name more than one problem, first list the two or three problems it could be, each with the one term that names it and the sign that would tell it apart from the others. Then teach the words for the most likely one and say why you picked it.

1. Give 8 to 12 terms, ranked by how much each would change what gets built. For each, give:
   - the word and its meaning in one plain sentence;
   - the part of their description it names;
   - one real project, paper, or system that uses it that way, with a link;
   - what it lets them ask an agent for.
2. Pick 2 or 3 neighboring fields that solved the same shape of problem under other names. For each, say what carries over, where the analogy breaks, and which terms come back.
3. Name what they did not mention but should care about.
4. Rewrite their description with the new words.

Open every link and confirm it uses the term that way. Cut any citation you cannot confirm. No padding.

If the developer wants to lock the chosen terms into the repo's glossary (`cfg.docs.glossary`, default `GLOSSARY.md`) or turn the rewritten description into a spec afterward, hand off to `qstack:domain-modeling` or `/qstack:write-spec` only when asked.
