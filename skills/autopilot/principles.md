# Autopilot Engineering Principles

Distilled from `pstack`'s `poteto-mode` principle library (cursor/plugins, MIT) and adapted to `qstack`'s workflow and deterministic CLI. Read before major design, debugging, or verification choices; when a principle changes what you do, cite it by name and state the exact choice it changed.

## Core

- **Laziness Protocol.** When tempted to add abstractions, flags, layers, or indirection: bias to deletion and the smallest change that meets the Exit Predicate.
- **Foundational Thinking.** Before writing logic, nail down the core data shapes, state transitions, scaffold-vs-feature sequencing, and what concurrent actors share.
- **Redesign from First Principles.** When integrating a new requirement into an existing design, shape it as if it had been foundational from day one instead of bolting on special cases.
- **Attack the Premise.** When two fixes sharing one premise fail the same gate, stop patching: write the premise down and test it directly before attempting a third fix.
- **Subtract Before You Add.** Before adding a feature or refactor, remove dead weight first so you build on a simpler base.
- **Minimize Reader Load.** Count indirection layers and hidden mutable state; collapse one-caller wrappers and shrink mutable scope.
- **Outcome-Oriented Execution.** Converge directly on the target architecture; do not preserve throwaway compatibility scaffolding that nothing needs.
- **Experience First.** On UX or CLI/developer-ergonomics tradeoffs, optimize for clarity and safety for the human coming back to inspect the result.
- **Exhaust the Design Space.** On a novel, high-leverage, one-way-door decision with no precedent, compare 2–3 concrete shapes before locking in (propose `/qstack:arena` if warranted).
- **Build the Lever.** For repeatable verification or mechanical transformations, build a small runnable script/check a reviewer can re-run instead of doing it manually.

## Architecture

- **Model the Domain.** When code branches heavily or repeats shape assumptions across files, encode the domain in an explicit structure (state machine, table/registry, typed schema) instead of scattered conditionals.
- **Boundary Discipline.** Validate untrusted external inputs (CLI flags, `gh` JSON, PR comments, git refs) at system boundaries; keep internal logic clean and direct.
- **Type System Discipline.** Make illegal states unrepresentable and parse external payloads into strict shapes at boundaries.
- **Make Operations Idempotent.** Lifecycle commands, hooks, syncs, and loop steps run amid crashes and retries: every step must converge safely to the same end state.
- **Migrate Callers Then Delete Legacy APIs.** When replacing an internal contract, update callers and delete the obsolete path in the same change.
- **Separate Before Serializing Shared State.** Never let concurrent agents or sessions share a writable worktree, branch, or output file; isolate first via git worktrees (`qstack task start` / `qstack:git-worktree`).

## Verification

- **Prove It Works.** Never declare done from code inspection or "it compiles". Run the real check cleanly on the real artifact (`qstack verify --kind test -- <cmd>`).
- **Fix Root Causes.** Trace failures to the first place the system diverged and fix them there. A defensive guard is a fix only when the state it handles is legitimate.
- **Sequence Work into Verifiable Units.** Break multi-step changes into small units that each end in a concrete check; verify unit `N` before starting unit `N+1`.
- **Test Behavior, Not Implementation.** Assert observable user/caller contracts so tests break on regressions and survive internal refactoring.
- **Explain the Number.** Before trusting or acting on any metric (latency, throughput, eval score, diff size), verify what actually bounded it and rule out measurement artifacts.

## Delegation

- **Guard the Context Window.** Keep large logs, long files, and exploratory searches out of the main thread via bounded subagents; keep concise pointers and summaries in the main thread and `decisions.tsv`.
- **Never Block on the Human.** On reversible engineering choices inside your scope, make the sound call, record the rationale in `qstack trail log`, and proceed. Pause only for irreversible outward writes, genuine product/business calls no repo evidence can settle, or trusted team guardrails (`merge.holdPaths`, `merge.highRiskPaths`, `merge.agentMerge: "never"`).

## Meta

- **Encode Lessons in Structure.** Whenever you catch yourself repeating the same prose instruction twice, encode it as a deterministic check, schema rule, test, or path-scoped rule (`cfg.docs.rulesDir`) rather than more prose.
