---
name: tdd
description: Test-driven development (red-green loop at pre-agreed seams). Use when building features or fixing bugs test-first, writing regression or integration tests, or during `qstack:flow` implementation.
---

# Test-Driven Development

TDD is the red → green loop. This skill is the reference that makes that loop produce tests worth keeping: what a good test is, where tests go, the anti-patterns, and the rules of the loop. Every section applies on every cycle: consult them before and during the loop, not after.

When exploring the codebase, check the project's glossary (`cfg.docs.glossary`, default `GLOSSARY.md`) so test names and interface vocabulary match the project's domain language, and respect ADRs in the area you're touching.

## What a good test is

Tests verify behavior through public interfaces, not implementation details. Code can change entirely; tests shouldn't. A good test reads like a specification: "user can checkout with valid cart" tells you exactly what capability exists, and it survives refactors because it doesn't care about internal structure.

When a test proves a numbered acceptance criterion from a spec, name that criterion in the test title or an adjacent comment using one of `cfg.spec.acceptanceIdFormats` (e.g., `#<issue> AC-nn`).

See [tests.md](tests.md) for examples and [mocking.md](mocking.md) for mocking guidelines.

## Seams: where tests go

A **seam** is the public boundary you test at: the interface where you observe behavior without reaching inside. Tests live at seams, never against internals.

**Test only at pre-agreed seams.** If a spec already records the agreed seams, use those (any newly surfaced seam is settled and recorded in the spec). Without a spec, write down the seams under test and confirm them with the user before writing tests. Give each proposed seam a one-line note on what it catches and what it misses.

When the shape of that interface is itself in question (how deep the module is, where the seam belongs, what the interface should expose), consult `qstack:codebase-design` for the shared vocabulary (`module`, `interface`, `depth`, `seam`, `adapter`, `leverage`, `locality`).

## Anti-patterns

- **Implementation-coupled**: mocks internal collaborators, tests private methods, or verifies through a side channel (querying the database instead of using the interface). The tell: the test breaks when you refactor but behavior hasn't changed.
- **Tautological**: the assertion recomputes the expected value the way the code does (`expect(add(a, b)).toBe(a + b)`, a snapshot derived by hand the same way, a constant asserted equal to itself), so it passes by construction and can never disagree with the code. Expected values must come from an independent source of truth: a known-good literal, a worked example, the spec.
- **Mock drift**: a boundary mock returns, raises or writes something the real dependency never would, so the test passes against behaviour that doesn't exist. Take the mock's behaviour from an independent source of truth too: a recorded response, the dependency's docs or types, a contract test.
- **Horizontal slicing**: writing all tests first, then all implementation. Work in **vertical slices** instead: one test → one implementation → repeat, each test a **tracer bullet** that responds to what the last cycle taught you.

## Rules of the loop

- **Red before green.** Write the failing test first, then only enough code to pass it. Don't anticipate future tests or add speculative features.
- **One slice at a time.** One seam, one test, one minimal implementation per cycle.
- **Run targeted tests only.** Use the project's targeted test commands (`cfg.tests.targeted`) and never run commands in `cfg.tests.never` locally; CI runs the full suites.
- **Refactoring is not part of the loop.** It belongs to the review stage (see `qstack:code-review`), not the red → green implementation cycle.
