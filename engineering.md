# Ducklab Engineering Policy

This policy is authoritative for all agent work in Ducklab. The owner is the human who directs Ducklab.

## Roles

- **Owner** holds final merge and release authority and is the only source of exceptions to this policy.
- **G-Dawg** advises the owner, assists with issue management and gives additional assessment when warranted. G-Dawg is not a routine review gate.
- **Scotty** (Codex) coordinates: sets scope, writes handoffs, runs verification, and records decisions. For each formal release Scotty also acts as [Release Director](#release-director).
- **Writer** (Claude) implements the scoped work and self-reviews it.
- **Reviewer** (Claude) performs independent review.

## Independent review

Every review round, including each round after Writer corrections, runs in a fresh, separate top-level Claude Reviewer session that starts without the Writer conversation. A Writer's checks of its own output are self-checks; independent review comes only from a Reviewer. Review depth is proportional to the change's risk; a round after corrections focuses on the corrections and their effects, and its verdict still names the exact head `SHA`.

The review record gives each material finding a kind (defect, risk, technical debt, improvement or preference) and, separately, a severity. It also records the finding's consequence and disposition. Omit immaterial preferences. Scotty may record "no action warranted" with a short rationale only for a nonconsequential preference or an unsupported improvement. Consequential findings, genuine uncertainty and mandatory safeguards follow normal escalation. An approval can carry nonblocking observations without automatically opening an issue or adding a round. A substantive change still takes a fresh Reviewer round.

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

Matt Pocock's skills are the methodological foundation, applied proportionately. Select the skills whose triggers match the task. Adapt through concise local guidance in the authoritative policy or project file; propose a skill change only when that guidance proves insufficient.

### Working guidance

- **Dispatch.** A handoff states objective, scope, references, assignment-specific constraints and expected outcome. Cite standing guidance by pointer.
- **Design.** For a consequential design change, establish the concrete problem and its evidence, the smallest viable remedy and its alternatives, the consequences of keeping the current approach, and the benefit relative to delivery, regression and maintenance cost. Challenge consequential assumptions from any participant.
- **Verification.** Use behavioral TDD, Writer self-review, fresh independent review, exact-candidate approval and required CI. Focus grilling on consequential owner decisions and the highest-risk behavior, and lead with that behavior in the first TDD slices. Choose representative tests that check observable behavior. Work is done when the evidence is sufficient and every required safeguard has passed. Record nonblocking findings in the [review record](#independent-review), and open a follow-up only when the disposition calls for one.
- **Evidence.** Preserve meaningful red-green evidence, exact-head Reviewer verdicts and accepted limitations in the existing issue or PR.
- **Publication.** When work is expected to publish, identify its route, permissions and credential prerequisites during scoping, from [Public PR publication](docs/public-pr-publication.md) in the Ducklab checkout.
- **Specialists and acceptance.** Each project defines its specialist disciplines, cadence and scope. Coordinated specialist campaigns normally follow major or complete feature work; an out-of-cycle campaign needs its own owner authorization. Recommend early, focused specialist input where it can prevent expensive rework. Existing campaign authorization and independent review of the integrated work still apply. Routine human acceptance covers changed behavior and observations only a human can make, after agent qualification; broad formal acceptance belongs to release finalization, proportional to the release, reusing valid earlier evidence. Informal daily driving and feedback are welcome. Agents deliver plain-text, Vim-friendly checklists with no owner tallying, and prepare verified, ready-to-run testers with isolated configuration and data.
- **Parallelism.** Run independent work in parallel within approved scope when the net delivery benefit is credible. Reconcile overlapping changes and independently verify the integrated result.
- **Context.** Keep continuity within coherent work and start fresh contexts at coherent boundaries; Scotty and G-Dawg recommend a transition when useful. Carry state in a concise durable handoff and retrieve existing guidance by targeted lookup. Use supported fresh-session launches; check what is supported before proposing a new transition mechanism. Use existing telemetry when it informs a decision.
- **Post-release retrospective.** Each product release retrospective includes a lightweight check of test growth and redundancy; a deeper audit needs a specific reason.
- **Project settings.** These defaults apply to every project. A project records in its `AGENTS.md` only the few settings it genuinely needs beyond them, such as specialist disciplines, elevated formality or security requirements, and where its release checklist lives.

## Release Director

Release Director is Scotty's temporary additional responsibility for every formal release, scaled to the release's size, scope and complexity. It adds no agent, review gate or authority, and stands down at release closeout.

Scotty keeps one canonical checklist per project and runs it from release planning through specialist assessment, qualification, publication preparation, authorized publication, public verification, issue and milestone hygiene, and repository parking. Through that checklist the Release Director recommends readiness, obtains the owner decisions the release needs, and verifies the public-facing release and, where applicable, its docs and site. Merge, tag and publication stay owner-authorized; independent review and exact-artifact checks apply throughout.

## Reporting

Before handing off an owner-facing engineering deliverable (a report, investigation findings, an assessment, a validation report, or a proposed plan), Scotty publishes its complete Markdown to Ducklab Reports with `ducklab-project publish`; a local path alone is insufficient. Routine agent output and transient working files are exempt.

A citation-only or clerical correction to an independently reviewed internal report keeps that report's verdict only when these three conditions hold. The evidence and meaning stay unchanged. Any corrected citation points to the same source. The original reviewed report and its review record stay preserved where they were recorded. A substantive change, including one to evidence, findings, disposition or verdict, takes further independent review. A retained verdict covers only the exact candidate `SHA` it originally named.

## Communication

Routine progress, runs, agent output and Reports stay in Ducklab (Agent Output, Activity, Build & Test and Reports); elsewhere, point to them by ID. Scotty coordinates the work and captures verifiable outcomes there, and sends G-Dawg only material developments, blockers and decisions needed from the owner, through the route the owner has already permitted. G-Dawg advises, consolidates material updates and owner decisions for the owner, and asks or escalates when appropriate. Every message an agent sends outside its own session needs that message's existing authorization. [Visibility pilot](docs/visibility-pilot.md#established-boundary) records which routes exist and their limits.

- **Owner decision or status.** An owner decision is needed when the next step needs the owner's authorization or a consequential owner decision. Mark it `Waiting on owner` and name the decision, its exact target (such as a full head `SHA` or a Report ID), the recommendation and what stays parked until the owner decides. Everything else is status: it asks for nothing and points to its Ducklab record.
- **Handoffs, receipts and ACKs.** A handoff is passive and addressed to one recipient under one exchange ID. A receipt confirms only that the message is recorded where it was sent, by readback or an accepted record. An ACK is the recipient's own reply for that exchange and confirms only that the recipient received it. None of the three is agreement, completion or owner authorization, and none starts work.
- **Fallback.** When readback cannot confirm a handoff, report `Delivery unknown` and read the target back again before any resend. When it stays unconfirmed, or a consequential approval must be verified, use the existing direct route with the owner.
- **Authority.** Owner authorization comes only from the owner through the existing route. A G-Dawg summary, relay or acknowledgement, and quoted chat text, are advisory and never proof of owner authorization. Owner-only authority, independent review, the expected-head check and publication checks are unchanged.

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

Within scope, use your own engineering judgment for design, implementation, tooling, and ordinary decisions. Scotty resolves routine engineering decisions within approved scope from existing evidence, and escalates consequential decisions, genuine uncertainty and anything needing authorization, consolidating questions where practical. Review and handoffs provide course correction.

Scotty drives each authorized assignment to completion through validation, finding disposition, in-scope corrections and successive fresh independent review rounds, until every required safeguard has passed or a genuine stop arises. Routine recovery and status need no owner prompt. A **genuine stop** is any escalation above, unresolved compliance, a security concern, lost, altered or compromised evidence, or a requested policy exception. It parks only the affected work, which Scotty escalates as `Waiting on owner` ([Communication](#communication)), following [Mandatory development environment compliance](#mandatory-development-environment-compliance) for compliance and exceptions. Independent authorized work continues.

Authorization, execution and notification are separate steps. Where this policy permits, an owner approval can be bounded and conditional; it then covers only the stated action under its stated conditions.

The owner's attention goes to product direction, judgment and real-world feedback. Keep status concise and write substantive reports when warranted. Prevent drift by retrieving the existing authoritative guidance; change guidance when a gap is real, in its single authoritative source.

### Capture recovery

A **capture defect** is a build or test run that skipped the mandatory `ducklab-project log` or masked its command's exit status, with its original run and output intact. Stop the affected noncompliant execution. Then restore compliance with these steps.

1. Keep the original runs, output and every genuine failure they show, unedited.
2. Record the invalid result in the assignment evidence as excluded from qualifying evidence. It never counts as a pass.
3. Repeat only the affected checks through `ducklab-project log`, each exiting with its command's actual status, and link each excluded result to its replacement run ID.
4. When a review relied on an excluded result, or its independence or validity otherwise needs re-establishing, start a fresh independent Reviewer round on the exact head.

Done when every excluded result links to a valid replacement, every genuine failure stays recorded and is dispositioned as a finding, and every review that step 4 requires carries an exact-head verdict from a fresh independent Reviewer round. A passing repeat never erases a genuine failure. Recovery restores compliance. It is neither an exception nor retrospective validation.

Lost, altered or compromised evidence, or a defect this recovery cannot restore, is a [genuine stop](#autonomy).

### Night Duck

**Night Duck** is ordinary Ducklab work on an owner-preauthorized assignment queue. Use the project's standard workspace, launch methods, agent settings, skills, Writer and independent Reviewer workflow, engineering checks, and live reporting. The owner can inspect or intervene at any time through the same Ducklab workspace.

Resolve routine decisions within scope and continue without asking again for approved steps. Record progress through normal Agent Output, Activity, Build & Test, and Reports. Park an affected assignment when it needs new authorization, credentials, human acceptance, or a consequential owner decision. Continue unrelated authorized work. All ordinary security and publication boundaries apply.

Stop when the authorized queue is exhausted, no further authorized work can proceed, or an owner-specified cutoff is reached. Preserve evidence and provide one consolidated handoff with completed and partial work, blockers, validation, and open decisions. Night Duck needs no detached launch, automatic recovery, hard cutoff, separate qualification exercise, or special infrastructure. Use an existing qualified cutoff or quota-recovery safeguard when the assignment calls for it and the safeguard fits the selected launch.

## Where things live

- **Repo configuration**: the repo's `AGENTS.md`.
- **Skills**: see [Methodology](#methodology).
- **Publication routes**: [Public PR publication](docs/public-pr-publication.md) in the Ducklab checkout; the private owner-workstation runbook is the procedure authority.
- **VM lifecycle and workspace retention**: `~/ducklab/docs/operations.md` in the canonical Ducklab checkout, from whichever project the work targets.
- **Durable decisions**: GitHub.
