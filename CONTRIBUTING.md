# Contributing

## Ground rules
* Money is integer minor units everywhere. Floats in a money path are a bug.
* Every consequential action goes through the transaction engine. No connector call from a route handler.
* Never retry an unknown provider outcome blindly. Reconcile first (see `services/workflow`).
* New invariants get a Rego rule, a policy test case and a scenario or property test.
* Do not weaken a baseline in `packages/evaluation` to make AgentSentinel look better. Changes to baselines need a
  note in `docs/evaluation/METHODOLOGY.md`.
* Claims in docs must be backed by a test, a report in `reports/`, or be marked as a target or limitation.

## Workflow
1. `make dev && make seed`
2. Make the change with tests.
3. `make verify` (lint, unit, Rego, scenarios, security). Go: `make test-go`. Web: `npx tsc --noEmit && npx next build`.
4. Update `BUILD_STATUS.md`, `DECISIONS.md` (for design decisions) and `KNOWN_LIMITATIONS.md` as needed.

## Commit messages
Imperative subject, body explains why. Reference the scenario or invariant affected.
