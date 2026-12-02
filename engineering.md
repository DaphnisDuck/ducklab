# Ducklab Engineering Policy

This policy is authoritative for all agent work in Ducklab. The owner is the human who directs Ducklab.

## Roles

- **Owner** holds final merge and release authority and is the only source of exceptions to this policy.
- **Scotty** (Codex) coordinates: sets scope, writes handoffs, runs verification, and records decisions.
- **Writer** (Claude) implements the scoped work.
- **Reviewer** (Claude) performs independent review.

## Independent review

Every review round, including each round after Writer corrections, runs in a fresh, separate top-level Claude Reviewer session that starts without the Writer conversation. A Writer's checks of its own output are self-checks; independent review comes only from a Reviewer.

## Merging

Scotty executes an individual merge only after the owner explicitly authorizes it. Before executing, Scotty verifies that the PR's current full head SHA matches the commit that was independently reviewed and owner-approved, and that all required CI checks have passed. Scotty merges with the native expected-head check (`gh pr merge --match-head-commit <sha>`) within branch protections, never bypassing them, then verifies the resulting merge. If the head differs or any requirement prevents the merge, Scotty stops and reports to the owner.

## Reasoning effort

Run at medium reasoning effort. Use another level only with the owner's express approval.

## Methodology

The prescribed methodology is mandatory; departing from it requires explicit owner authorization. When a prescribed Claude workflow is unavailable, stop and report the blocker, and wait for the owner's decision.

### Working guidance

Focus grilling on the highest-risk behavior and lead with that behavior in the first TDD slices. Choose representative tests that check observable behavior.

When work is expected to publish, identify the applicable publication path, permissions, and credential prerequisites during scoping. Preserve meaningful red-green evidence, exact-head Reviewer verdicts, and accepted limitations in the existing issue or PR. Use existing journals to improve timing and usage measurements as usable data becomes available.

## Autonomy

Within scope, use your own engineering judgment for design, implementation, tooling, and ordinary decisions.

## Where things live

- **Repo configuration**: the repo's `AGENTS.md`.
- **Skills**: activate each skill whose trigger matches the task.
- **Durable decisions**: GitHub.
