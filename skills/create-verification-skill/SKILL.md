---
name: create-verification-skill
description: Write a project-local `verify-<app>` skill that launches the real app, drives it the way a user does and keeps evidence, for any language or platform, and prove it by running it once. Start ONLY when explicitly invoked (`/qstack:create-verification-skill`, "make a verify skill for this app", "给这个项目做一个验证技能").
disable-model-invocation: true
---

# Create a verification skill

Adapted from `pstack/skills/create-verification-skill` (cursor/plugins, MIT).

The result is `.claude/skills/verify-<app>/` in the project: how to launch the app, tell that it is the
right build, drive a feature as a user would, and keep the proof. `qstack:flow` step E uses every
`verify-*` skill it finds there. The reader is an agent that has never seen the app and is in the middle
of another task, so write for it.

Work in a worktree of your own (`qstack:git-worktree`), never in the main checkout.

## Configuration

```bash
python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" config docs.workflow merge.holdPaths pace.trialLog repo shared.rules tests.targeted worktree
```

`cfg.<key>` below means a key of its output; a `null` key means the project does not have that thing.
`cfg.shared.rules` (shared databases, production) and the project's `AGENTS.md` bind the new skill too.

## 1. Learn it from the repository

Answer these from the code and the documents. Ask the developer only what you cannot find out.

- **Surface.** What does a user touch: a web page, a desktop or phone app, a command line, an API? With
  several, take the one the developer named, or the one whose faults have cost the most, and list the
  rest as not covered. One skill covers one surface.
- **Run.** The documented command that starts it from this checkout; its ports, settings, test data and
  sign-in.
- **Drive.** What can operate it: the project's own harness first (Playwright specs, a screenshot
  option, a debug port, a simulator script). Only then a general one: a browser for web, a terminal
  session for a command line, plain HTTP for a service.
- **Observe.** Screenshots, page text, responses, logs, exit codes, stored rows.
- **Isolate.** Can two copies run side by side (ports, data folders, profiles)? When not, the skill says so and
  refuses to drive one it did not start.
- **Past faults.** Search the closed issues, the traps in the project's rules and the fixes in
  `git log` for faults that the tests passed and a user saw. Each one is something the skill must be able
  to show, for example a second browser engine.

If the checkout does not build or start, fix or report that first.

## 2. Write the skill

`.claude/skills/verify-<app>/SKILL.md`, with `name: verify-<app>` and a `description` that names the app, the
surface, when to use it and what it is not for. No placeholder stays. Sections:

- **Proof standards.** Drive the real path of a user, not an internal setter or a test-only endpoint. Pick a
  state that only a working page reaches. Keep the action and the result, and check the side effect as
  well as the screen. Read text from the page or the tree, never from a picture. Say what was not driven.
- **Launch.** The exact commands, and the sign that it is usable, not only that a process answers. It must
  work from an empty data folder and in a fresh worktree.
- **Doctor.** One read-only check: it runs, it is the build of this checkout, the port is ours, the sign-in
  works. It runs before every drive.
- **Drive.** Real commands and handles from this repository. Prefer names and roles to coordinates.
- **Evidence.** What to keep and where. The place outlives the cleanup and the worktree, and it is not in git
  when the project's rules forbid it.
- **Cleanup.** Stop only what this run started, by its task id or PID, never by name or pattern. Never
  delete the evidence.
- **Not covered.** The other surfaces, browsers and devices.

A helper script is executable, and the skill shows how to call it.

Never write a password, token or customer data into the skill or its evidence. Use the project's test
accounts by where they are stored.

## 3. Start the feature map

`features/README.md` is the index, and each of the 3 to 5 most used features gets one file with four
sections: `Sub-features`, `How to get to it (user POV)`, `Driving it`, `Gotchas`. The shape is in
[references/feature-map-example/README.md](references/feature-map-example/README.md).

- Write only what you saw while driving the app, with the date. A feature you only read about in the code
  gets a line "not driven yet" in the index and no file.
- When the test data lacks what a journey needs, the journey fails and the reason goes under `Gotchas`.
  Never weaken the check to make it pass.
- The skill tells its readers: a pull request that changes how a feature is reached or operated changes its
  file too. That keeps the map true without a separate upkeep run.

## 4. Prove it

Run the skill's own text from start to end: launch, doctor, one mapped feature, evidence, cleanup. Then:

- **Show that it can fail.** Point the doctor at a wrong build or port, or ask for a state that is not there,
  and see it refuse. A check that cannot fail proves nothing.
- **Check that the awaited state is new.** What a journey waits for must be absent before the action. The name of
  the button just pressed, or a title that two panels share, is there from the start and passes every time.
- Confirm the evidence is still there after the cleanup, and that nothing you started still runs.
- Clean up after each failed attempt too.
- List each step you could not run, and why. It stays marked as not verified in the skill.

A skill that was never run is a draft: say so, and do not ship it.

## 5. Ship and report

1. Name it where the project lists its steps or skills (`cfg.docs.workflow`), so that people find it.
2. Ship through the project's ship skill. `.claude/` is a held path in many projects: the developer then
   merges it.
3. Append one line to `cfg.pace.trialLog` (tab-separated; when the file does not exist, create it with
   this header first: `date  skill  task  agents  minutes  found_beyond_single_path`), with `skill` =
   `create-verification-skill` and, in the last column, the faults the first run found, or `nothing`.
4. Report the surface covered, what was driven, the evidence folder, and what is not verified.
