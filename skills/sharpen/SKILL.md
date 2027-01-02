---
name: sharpen
description: Make a task deeper, not bigger, then rewrite it - what a top professional would do here, the rawest material to start from, the methods and tools, and what outside proof would show the result is right. Start ONLY when explicitly invoked (`/qstack:sharpen`, `/sharpen`, "sharpen this task", "把这个任务磨深一点"); `qstack:flow` step B reads it by itself.
disable-model-invocation: true
---

# Sharpen

Adapted from `pstack/skills/sharpen` (cursor/plugins, MIT).

The developer wants a deeper version of this task, not a bigger one. Read the code and documents it touches, then
answer four questions, each in one to three sentences that name something concrete in this project:

1. **The professional.** What would a top professional in this field do here that the task does not ask for?
2. **The raw material.** What is the rawest source to start from, instead of what has been digested already: the
   stored readings and not the report, the failing request and not its summary?
3. **The method.** Which specific methods and tools would they use?
4. **The proof.** What, other than the developer or you, would show that the result is right: a measurement, a second
   source, a known answer, a user's own action?

Then rewrite the task to ask for exactly that.

- Same outcome, same scope. An answer that adds a feature, a page or a second deliverable goes into a list "Not in this
  task".
- A choice that an experiment can settle becomes an instruction to try it and recommend from what was seen. A choice of
  product or taste stays a question for the developer, with a recommendation.
- Drop an answer that changes nothing. "The task is sharp enough" is a valid result: say so and stop.

## Called by hand

Show the four answers, the rewritten task and "Not in this task". Do not start the work: the developer uses the new
text, or says to go on. Then append one line to `pace.trialLog`
(`python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" config pace.trialLog`; tab-separated; when the file does not exist, create it with
this header first: `date  skill  task  agents  minutes  found_beyond_single_path`), with `skill` = `sharpen` and, in the last
column, what the new text asks for that the old one did not, or `nothing`.

## In a `flow` run

Do not show the rewrite and do not wait. Put the answers where they work, and log the same line:

- the proof → an acceptance criterion;
- the raw material and the method → the implementation notes or the design document;
- "Not in this task" → Out of Scope.

Keep the developer's own words of the request in the issue: the rewrite stands beside them, never in their place. A question of
product or taste goes the way the project's autonomy switches say (`${CLAUDE_PLUGIN_ROOT}/rules/autonomy.md`).
