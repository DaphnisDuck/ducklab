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

Scotty executes an individual merge only after the owner explicitly authorizes it. Before executing, Scotty verifies that the PR's current full head SHA matches the commit that was independently reviewed and owner-approved, that the [attribution preflight](#owner-attribution) passed for it, and that all required CI checks have passed. Scotty also verifies that the merge commit GitHub will generate carries the intended author, `DaphnisDuck`, with the owner-approved email, for example by confirming the account's commit-email setting or, where applicable, passing the owner-approved email with `gh pr merge --author-email`. Scotty merges with the native expected-head check (`gh pr merge --match-head-commit <sha>`) within branch protections and the repository's branch workflow, never bypassing or changing them, then verifies the resulting merge, including reading back the merge commit's actual author and committer. The platform-generated committer stays truthful as the platform's own identity. If the head differs or any requirement prevents the merge, Scotty stops and reports to the owner.

## Owner attribution

Across Duck projects and development environments, owner attribution in development and publication materials, including private engineering reports, is `DaphnisDuck`. In instructions, *owner* is a role label. Owner Git actions that need an email use the owner-approved privacy-preserving email. The owner's private identity, and any search terms that match it, stay out of every repository and agent material. Agents, bots and third-party contributors keep truthful credit as themselves; their authorship stays theirs. Credentials, Git defaults and existing history stay as they are.

The same privacy covers the owner's environment. Project materials (fixtures, screenshots and their visible or embedded metadata, documentation and config examples, source comments, commit and tag messages, private engineering reports and publication artifacts) use generic references such as "owner workstation" and synthetic, non-identifying examples in place of personal machine hostnames, local usernames, identifying filesystem paths, private network identifiers and unnecessary personal infrastructure details. Actual identifiers that operations need live only in private runtime configuration or restricted operational records.

**Attribution preflight.** Before any external publication (push, PR, merge, release, tag, report or artifact leaving the host), check what it introduces, as applicable:

- Introduced Git metadata: for each commit in `BASE..SHA`, the author and committer name and email, message title and body, and `Co-authored-by` and `Signed-off-by` trailers; for any new tag, the tagger and annotation text.
- The candidate tree: owner-authored copyright and license notices, manifest and listing metadata, docs, config examples, source comments, examples and fixtures.
- The final issue, PR and release copy, reports, screenshots and attached artifacts, including their visible, embedded and reconstructible metadata.

Check privately. Compare each actual identity with the known legitimate actors: `DaphnisDuck` with the owner-approved email for owner actions, the agent's or bot's own identity, the platform's own generated committer, and known third-party contributors. Anything else fails. Check text and material for private identity and environment identifiers locally, and never emit the matched values or the lookup terms into any tool output, log (including `ducklab-project log` runs), audit finding, remediation commit, Report or handoff. Record only a sanitized receipt: the object as a sanitized reference (commit, tag, or a path or URL with any identifying part, including one in a filename, replaced by a generic label), the field, and the disposition (pass, fail or existing disclosure).

After publishing, read the emitted identity back from the published result. Scope is the introduced metadata and material; unrelated history and artifacts are not a new release blocker. For an existing disclosure, record a sanitized location in the same receipt form and obtain the owner's approval before any remediation. A failed check stops publication for the owner's decision. Authorization, publication and the Writer/Reviewer workflow are otherwise unchanged.

## Reasoning effort

Run at medium reasoning effort. Use another level only under the owner's explicit prior written exception (see [Exceptions](#exceptions)).

## Methodology

The prescribed methodology is mandatory; departing from it requires the owner's explicit prior written exception (see [Exceptions](#exceptions)). When a prescribed Claude workflow is unavailable, stop and report the blocker, and wait for the owner's decision.

### Working guidance

Focus grilling on the highest-risk behavior and lead with that behavior in the first TDD slices. Choose representative tests that check observable behavior.

When work is expected to publish, identify the applicable publication path, permissions, and credential prerequisites during scoping. Preserve meaningful red-green evidence, exact-head Reviewer verdicts, and accepted limitations in the existing issue or PR. Use existing journals to improve timing and usage measurements as usable data becomes available.

## Reporting

Before handing off an owner-facing engineering deliverable (a report, investigation findings, an assessment, a validation report, or a proposed plan), Scotty publishes its complete Markdown to Ducklab Reports with `ducklab-project publish`; a local path alone is insufficient. Routine agent output and transient working files are exempt.

## Mandatory development environment compliance

All agents operating within Ducklab must comply with the established development environment guidelines, project instructions, engineering methodology and operational procedures. These requirements are mandatory, not advisory.

No agent, including the coordinator, Writer, Reviewer, Release Director or any delegated agent, may independently bypass, disable, omit, weaken, substitute or reinterpret a mandatory requirement without explicit prior written approval from the owner.

This applies to all Ducklab work in every project.

Convenience, execution speed, resource consumption, context limits, subscription limits, deadlines and perceived redundancy do not constitute authorization for an exception.

If compliance is impossible, instructions conflict, or a required mechanism is unavailable, the agent must:

1. Stop the affected assignment.
2. Explain the blocker to the owner.
3. Describe any proposed exception, its justification, scope and consequences.
4. Obtain explicit written owner approval before proceeding.

Approval to perform an engineering assignment does not imply approval to deviate from the development environment requirements.

### Exceptions

Exceptions must be narrowly scoped and recorded in the assignment evidence: the affected requirement, authorization, justification, scope, and expiration or completion condition. Exceptions do not become standing precedent; normal requirements resume when the authorized exception expires or the assignment concludes.

No agent may authorize an exception on behalf of the owner, authorize an exception for another agent, infer approval from silence, or retroactively legitimize an unauthorized deviation.

### Coordinator responsibility

The coordinator ensures that all delegated sessions and validation activities comply with these requirements before dispatch, throughout execution and at assignment completion. The observable checks are in `~/ducklab/docs/fresh-guest.md`, section "Compliance checklist", from whichever project the assignment targets.

Compliance with the development environment is part of successful assignment completion, not an optional administrative activity. Agents have autonomy within the established rules. They do not have autonomy over the rules.

## Autonomy

Within scope, use your own engineering judgment for design, implementation, tooling, and ordinary decisions.

### Night Duck

**Night Duck** is ordinary Ducklab work on an owner-preauthorized assignment queue. Use the project's standard workspace, launch methods, agent settings, skills, Writer and independent Reviewer workflow, engineering checks, and live reporting. The owner can inspect or intervene at any time through the same Ducklab workspace.

Resolve routine decisions within scope and continue without asking again for approved steps. Record progress through normal Agent Output, Activity, Build & Test, and Reports. Park an affected assignment when it needs new authorization, credentials, human acceptance, or a consequential owner decision. Continue unrelated authorized work. All ordinary security and publication boundaries apply.

Stop when the authorized queue is exhausted, no further authorized work can proceed, or an owner-specified cutoff is reached. Preserve evidence and provide one consolidated handoff with completed and partial work, blockers, validation, and open decisions. Night Duck needs no detached launch, automatic recovery, hard cutoff, separate qualification exercise, or special infrastructure. Use an existing qualified cutoff or quota-recovery safeguard when the assignment calls for it and the safeguard fits the selected launch.

## Where things live

- **Repo configuration**: the repo's `AGENTS.md`.
- **Skills**: activate each skill whose trigger matches the task.
- **Durable decisions**: GitHub.
