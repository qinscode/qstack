---
name: wayfinder
description: Plan a huge chunk of work (more than one agent session can hold) as a shared map of decision tickets on your issue tracker, and resolve them one at a time until the way to the destination is clear.
disable-model-invocation: true
---

# Wayfinder

A loose idea has arrived, too big for one agent session, and wrapped in fog: the way from here to the **destination** isn't visible yet. Wayfinding is about finding that way, not charging at the destination. This skill charts the way as a **shared map** on the repo's issue tracker, then works its **decision tickets** (questions whose resolution is a decision, not slices of a build to execute) one at a time until the route is clear.

The destination varies per effort, and naming it is the first act of charting: it shapes every ticket. It might be a spec to hand off and iterate on, a decision to lock before planning starts, or a change made in place like a data-structure migration.

## Configuration (read first)

Run `python3 -I "${CLAUDE_PLUGIN_ROOT}/bin/qstack" config docs.issueTracker` when `.claude/qstack.json` exists, and read `cfg.docs.issueTracker` ("Wayfinding operations", if present). If no tracker is configured, default to local markdown files.

## Plan, don't do

Wayfinder is **planning** by default: each ticket resolves a decision, and the map is done when the way is clear, with nothing left to decide before someone goes and does the thing. The pull to just do the work is usually the signal you've reached the edge of the map and it's time to hand off. An effort can override this in its **Notes**, carrying execution into the map itself, but absent that, produce decisions, not deliverables.

## Refer by name

Every map and ticket is an issue, so it has a **name**: its title. In everything the human reads (narration, the map's Decisions-so-far), refer to it by that name, never by a bare id, number, or slug. The id and URL ride _inside_ the name as a link, never stand in for it.

## The Map

The map is a single issue on this repo's issue tracker, labelled `wayfinder:map`, the canonical artifact. Its tickets are child issues of the map.

The map is an **index**, not a store. It lists the decisions made and points at the tickets that hold their detail; a decision lives in exactly one place, its ticket, so the map never restates it, only gists it and links.

### The map body

The whole map at low resolution, loaded once per session. Open tickets are **not** listed: they are open child issues, found by query.

```markdown
## Destination

<what reaching the end of this map looks like: the spec, decision, or change this effort is finding its way to. One or two lines; every session orients to it before choosing a ticket.>

## Notes

<domain; skills every session should consult; standing preferences for this effort>

## Decisions so far

<!-- the index: one line per closed ticket, enough to judge relevance, then zoom the link for the detail the ticket holds -->

- [<closed ticket title>](link): <one-line gist of the answer>

## Not yet specified

<!-- see "Fog of war": in-scope fog you can't ticket yet; graduates as the frontier advances -->

## Out of scope

<!-- see "Out of scope": work ruled beyond the destination; closed, never graduates -->
```

### Tickets

Each ticket is a **child issue** of the map; the tracker's issue id is its identity. Its body is the question, sized to one agent session:

```markdown
## Question

<the decision or investigation this ticket resolves>
```

Each ticket carries a `wayfinder:<type>` label, one of `research`, `prototype`, `grilling`, `task`. `wayfinder:` labels are the only labels a map and its tickets carry, never a triage label like `ready-for-agent`: they are decisions, not implementation work.

A session **claims** a ticket by assigning it to the dev driving the map, **first**, before any work, so concurrent sessions skip it. That assignee _is_ the claim: an open, unassigned ticket is unclaimed.

Blocking uses the tracker's **native** dependency relationship so the frontier renders visually in the tracker's UI. A ticket is **unblocked** when every ticket blocking it is closed; the **frontier** is the open, unblocked, unclaimed children.

The answer isn't part of the body; it's recorded on resolution. Assets created while resolving a ticket are linked from the issue, not pasted in.

## Ticket Types

Every ticket is either **HITL** (human in the loop, worked _with_ a human who speaks for themselves) or **AFK**, driven by the agent alone. A HITL ticket only resolves through that live exchange; the agent never stands in for the human's side of it.

- **Research** (AFK): Reading documentation, third-party APIs, or local resources to surface a fact a decision waits on. Resolved by a subagent using `qstack:research`. It always blocks a grilling ticket where the findings are discussed.
- **Prototype** (HITL): Raise the fidelity of the discussion by making a cheap, rough, concrete artifact to react to (an outline, a rough take, a stub, or throwaway UI/logic code) and linking it as an asset.
- **Grilling** (HITL): Conversation. The default case. Always invoke `qstack:grilling` and `qstack:domain-modeling`.
- **Task** (HITL or AFK): Manual work that must happen before a _decision_ can be made (signing up for a service, provisioning access, moving sample data). Resolved when the work is done; the answer records what was done and any resulting facts later tickets depend on.

## Fog of war

The map is _deliberately_ incomplete: don't chart what you can't yet see. Beyond the live tickets lies the **fog of war**: the dim view of decisions and investigations you can tell are coming but can't yet pin down. Resolving a ticket clears the fog ahead of it, graduating whatever's now specifiable into fresh tickets until the way to the destination is clear.

**Fog or ticket?** The test is whether you can state the question precisely now, _not_ whether you can answer it now.

- **Ticket when** the question is already sharp, even if blocked.
- **Not yet specified when** you can't yet phrase it that sharply.

## Out of scope

Work beyond the destination goes into **Out of scope**, never **Not yet specified**. When an existing ticket turns out to sit past the destination, **close it** and leave one line in **Out of scope** (gist, why, link to closed ticket); keep it out of **Decisions so far**.

## Invocation

Two modes. Either way, **never resolve more than one ticket per session**, with the exception of research tickets.

### Chart the map

User invokes with a loose idea.

1. **Name the destination.** Invoke `qstack:grilling` and `qstack:domain-modeling` to pin down what this map is finding its way to.
2. **Map the frontier.** Grill again, **breadth-first**, surfacing open decisions and first steps. If this surfaces no fog (the whole journey fits in one session), stop and ask the user how they'd like to proceed.
3. **Create the map** (label `wayfinder:map`): Destination and Notes filled in, Decisions-so-far empty, fog sketched into **Not yet specified**.
4. **Create the tickets you can specify now** as child issues of the map, then wire blocking edges and cross-references in a **second pass** (with real ids: a placeholder `#<n>` auto-links to an unrelated issue).
5. **Fire the research subagents.** For each `research` ticket, spin up a subagent with a fresh context window using `qstack:research` (with `qstack worker-rules` when in a qstack project) capturing findings on a throwaway `research/<name>` branch linked from the ticket (push the branch, never open a PR for it).
6. Stop: charting is one session's work; it hand-resolves nothing.

### Work through the map

User invokes with a map (URL or number). A ticket is optional.

1. Load the **map** (low-res view, not every ticket body).
2. Choose the ticket (named, or first frontier ticket in order). If none remain, ask the user how to turn **Not yet specified** into tickets: the map isn't done until that section is empty. **Claim it** by assigning yourself before any work.
3. Resolve it as the type its `wayfinder:<type>` label names (see [Ticket Types](#ticket-types)). Read the label, not just the body: the body never states the type. Zoom on related/closed tickets on demand; consult skills named in `## Notes`. When in doubt, invoke `qstack:grilling` and `qstack:domain-modeling`.
4. Record the resolution: post the answer as a **resolution comment**, **close** the issue, and **add a context pointer** under the map's `## Decisions so far` heading.
5. Add newly-surfaced tickets (create-then-wire), graduate newly specifiable fog from **Not yet specified**, close any ticket now out of scope, and update/delete tickets invalidated by the decision.

Expect other sessions to be editing the tracker concurrently when unblocked tickets run in parallel.
