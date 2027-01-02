# Lean Duck

The normal workflow for every assignment. Scotty uses it to write briefs, assign checks, build review packets and close out. [`engineering.md`](../engineering.md), the project's `AGENTS.md`, the [launch commands](fresh-guest.md#clean-guest-acceptance) and the [Compliance checklist](fresh-guest.md#compliance-checklist) apply in full, including required CI, [Capture recovery](build-and-test.md#capture-recovery), human acceptance and release qualification.

## Candidate record

Keep one record per assignment, `$HANDOFFS/record.md`, maintained by Scotty. It holds facts and pointers only:

- owner approval reference, spec path and revision, base SHA, current candidate SHA
- the verification plan
- each review round: Reviewer session ID, exact SHA, verdict, and each material finding with its disposition
- excluded, failed and superseded runs, each with its reason and replacement
- accepted limitations and owner decisions
- each [publication request](public-pr-publication.md#publication-requests) `ID`, with its receipt

The record stays with Scotty. Reviewers get [packets](#review-packet) drawn from it. Point to Reports, Activity and Build & Test by ID. Send progress only for a verified handoff, a changed risk, a blocker or a decision.

## Verification plan

Fill this in at dispatch, highest-risk behavior first:

| Check | Contract or failure mode it covers | Owner | Run ID and SHA | Reuse rationale |
| --- | --- | --- | --- | --- |
| | | Writer, Reviewer, Scotty or CI | | |

- **One owner per check.** The owner runs it through `ducklab-project log` and records the run ID. Others cite that run. It counts for a candidate when it is a [qualifying run](build-and-test.md#qualifying-runs).
- **Reuse.** A recorded result still applies to a later candidate when the delta, the environment and the dependencies all leave it applicable. Say why in one line covering all three. If that can't be shown, run the check again.
- **Reviewer discretion.** The plan is a starting point. The Reviewer may rerun or widen any check on their own judgment, and records what prompted it.
- **New tests.** Each defends a distinct behavioral contract or failure mode. Use an existing test where it is adequate. Existing suites stay as they are; note consolidation ideas in the record for the owner.
- **Tools first.** Use deterministic commands for comparisons, tallies, digests and timing.

## Briefs

Write each brief for its one recipient and round. Replace the previous brief instead of appending to it. Fill every field, and cite standing policy by pointer. Leave out instructions meant for another role.

### Writer

A fresh Writer session starts the initial work, and takes over when the scope or design has materially changed or the current session has become unproductive. A routine correction within the same scope can continue the current Writer session, with a new brief that covers only the correction.

```markdown
Assignment: NAME, owner approval REFERENCE.
Role: Writer. Implement and self-review; commit to BRANCH in WORKTREE.

Objective: BEHAVIOR TO DELIVER, or for a correction, FINDINGS TO RESOLVE.
Spec: PATH at REVISION. Base: SHA.
Start with: HIGHEST-RISK OBSERVABLE BEHAVIOR.
Your checks: CHECKS FROM THE PLAN, each through `ducklab-project --project NAME log ISSUE Writer --`.
Constraints: ONLY THOSE SPECIFIC TO THIS ASSIGNMENT.
Authority: routine decisions within this scope. Push, PR, merge and publication are outside it.

Deliver: a clean commit; its full SHA; red and green run IDs, and any excluded runs with reasons; reuse rationale; self-review result; known limitations.
Stop when the scoped behavior and your checks pass, or on a blocker, a scope change or a consequential decision. Report it to Scotty.
```

### Reviewer

Every round is a fresh top-level session, launched as in Workflow step 3 of the [launch guide](fresh-guest.md#clean-guest-acceptance) with that round's packet. [Live enrollment](fresh-guest.md#live-enrollment) applies unchanged.

#### Review packet

Build a new directory for each round, `PACKET=$HOME/review-packets/ISSUE-rN` with mode `0700`, holding exactly three files:

- **`brief.md`**: the brief below.
- **`spec.md`**: the applicable spec revision, copied whole.
- **`evidence.md`**: the exact candidate and base SHAs, the verification plan with run IDs, relevant excluded runs with reasons, and accepted limitations. Facts only, each with its record ID.

Leave out Writer briefs, conversation, reasoning and summaries, competing candidates, and earlier verdicts. After a correction, `evidence.md` states each corrected finding as a claim to check. Add an earlier review record only when the round can't be judged without it, and note why in the candidate record.

Point to single records, never to a collection: `$HANDOFFS`, `record.md`, the Build & Test view, Activity, Agent Output and the Reports list all carry other roles' work.

The packet is ready when `ls -A "$PACKET"` shows those three files and you have read each one for excluded material.

This prevents accidental discovery. Until the [account migration](operations.md#migration), Writers and Reviewers run as the same trusted Unix user and could still open other files. A Reviewer who meets excluded material says so and stops. Scotty records the contamination, excludes the round, and starts a fresh Reviewer with a corrected packet.

```markdown
Assignment: NAME, owner approval REFERENCE.
Role: independent Reviewer, round N. Assess and report; leave the candidate unmodified.

Candidate: FULL SHA, detached in WORKTREE. Compare with: BASE SHA, or the SHA reviewed in the prior round.
Your inputs: this packet, PACKET PATH (spec.md, evidence.md); the candidate worktree and its history from the base; and each cited run, by `ducklab-project --project NAME build-log RUN_ID`.
Need something else? Ask Scotty for that one record. If you meet a Writer brief, reasoning, another candidate or an earlier verdict, stop and say so.
Focus: HIGHEST-RISK BEHAVIOR, or for a later round, the corrections and what they affect.
Your checks: CHECKS FROM THE PLAN, each through `ducklab-project --project NAME log ISSUE Reviewer --`.
Judge from its SOURCE and TOOLCHAIN lines whether each reused result applies to this SHA. Rerun or widen any check as you see fit.
Authority: the verdict on this SHA. Corrections go to the Writer; authorization stays with the owner.

Deliver: approve or request changes, naming the full SHA; each material finding with kind, severity, consequence and evidence; run IDs; results you relied on without rerunning.
Stop when the verdict is supported, or when missing or compromised evidence prevents one. Report it to Scotty.
```

### Specialist

Use a specialist when its answer can change a named decision, within the authorization that [Specialists and acceptance](../engineering.md#working-guidance) requires. Each consultation is a fresh session. Its advice doesn't replace independent review.

```markdown
Assignment: NAME, owner approval REFERENCE.
Role: DISCIPLINE specialist. Advise on one decision; leave the candidate unmodified.

Decision: THE CHOICE, its options, and who decides.
Question: WHAT YOU NEED TO ANSWER.
Evidence: PATHS at REVISION, REPORT OR RUN IDS.
Constraints: ONLY THOSE THAT LIMIT THE ANSWER.
Authority: advice only.

Deliver: a recommendation, the evidence for it, your confidence, and what would change it.
Stop when the question is answered, or when the evidence can't answer it. Say which.
```

### Coordinator

Scotty's own brief, for starting or resuming coordination in a fresh context.

```markdown
Assignment: NAME, owner approval REFERENCE.
Role: coordinator.

Objective: OUTCOME. Scope: IN, and explicitly OUT.
Spec: PATH at REVISION. Record: PATH. Current state: CANDIDATE SHA, ROUND, OPEN FINDINGS.
Authority: OWNER-APPROVED STEPS, with the approval for each. Resolve routine findings, retries and in-scope corrections without an owner prompt.
Owner decisions still needed: EACH ONE, WITH ITS EXACT TARGET.

Deliver: a fresh independent approval of the exact candidate SHA, a complete record, and the measurement record.
Stop at the acceptance criteria or a genuine stop, or when the next step needs owner authorization.
```

## Measurement record

Scotty adds this to the candidate record at closeout, from existing transcripts, Activity, Build & Test and Git. Keep the rows and their order, so that records can be compared and added up later. Write "not recorded" where a source has no answer.

| Measure | Value |
| --- | --- |
| Task: project, kind of change, base and final SHA | |
| Model and effort, per role | |
| Environment differences that matter: guest, toolchain, shared load or caches | |
| Sessions per role; review rounds | |
| Tokens per role: uncached input, output, cache creation, cache read | |
| Wall time, first to last recorded role event | |
| Visible waiting: on the owner, on other causes | |
| Logged commands, count and summed duration: focused, full, other | |
| Results reused, with each rationale; checks repeated, with each reason | |
| Findings by kind and severity; corrections; defects found after approval | |
| Code and test changes, separately: files, lines added and removed | |
| Owner requests: necessary, avoidable | |
| Review contamination: rounds excluded | |
| Scope drift from the spec | |
| Rework caused by missing or wrong provenance | |
| Unknowns and limitations of this record | |

Count tokens once per response ID, as the baseline in Ducklab Report `cfe5b1dce4a7` does. Summed command durations can overlap, so they aren't elapsed time. Report what happened: no measure here is a target.

Aggregate these records only when the owner asks or a retrospective needs them. Raise a material quality problem, or a method failure that recurs, with the owner when it appears.
