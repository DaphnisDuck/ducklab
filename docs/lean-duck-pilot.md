# Lean Duck pilot

For Scotty, when writing briefs for an assignment the owner has approved by name as a Lean Duck pilot assignment. The pilot is two real assignments. Every pilot brief opens with the pilot line below; a brief without it is ordinary work, and this page does not apply to it. Landing or installing this page selects nothing.

The pilot changes how briefs are written and how checks are assigned. [`engineering.md`](../engineering.md), the project's `AGENTS.md`, the [launch commands](fresh-guest.md#clean-guest-acceptance) and the [Compliance checklist](fresh-guest.md#compliance-checklist) apply in full, including required CI, [Capture recovery](build-and-test.md#capture-recovery), human acceptance and release qualification.

## Candidate record

Keep one record per assignment, `$HANDOFFS/record.md`, maintained by Scotty. It holds facts and pointers only, so a Reviewer can read it without meeting the Writer's reasoning:

- pilot approval reference, spec path and revision, base SHA, current candidate SHA
- the verification plan
- each review round: Reviewer session ID, exact SHA, verdict, and each material finding with its disposition
- accepted limitations and owner decisions

Point to Reports, Activity and Build & Test by ID. Send progress only for a verified handoff, a changed risk, a blocker or a decision.

## Verification plan

Fill this in at dispatch, highest-risk behavior first:

| Check | Contract or failure mode it covers | Owner | Run ID and SHA | Reuse rationale |
| --- | --- | --- | --- | --- |
| | | Writer, Reviewer, Scotty or CI | | |

- **One owner per check.** The owner runs it through `ducklab-project log` and records the run ID. Others cite that run.
- **Reuse.** A recorded result still applies to a later candidate when the delta, the environment and the dependencies all leave it applicable. Say why in one line covering all three. If that can't be shown, run the check again.
- **Reviewer discretion.** The plan is a starting point. The Reviewer may rerun or widen any check on their own judgment, and records what prompted it.
- **New tests.** Each defends a distinct behavioral contract or failure mode. Use an existing test where it is adequate. Existing suites stay as they are; note consolidation ideas in the record for the owner.
- **Tools first.** Use deterministic commands for comparisons, tallies, digests and timing.

## Briefs

Write each brief for its one recipient and round. Replace the previous brief instead of appending to it. Fill every field, and cite standing policy by pointer. Leave out instructions meant for another role.

### Writer

A fresh Writer session starts the initial work, and takes over when the scope or design has materially changed or the current session has become unproductive. A routine correction within the same scope can continue the current Writer session, with a new brief that covers only the correction.

```markdown
Lean Duck pilot: ASSIGNMENT, owner approval REFERENCE.
Role: Writer. Implement and self-review; commit to BRANCH in WORKTREE.

Objective: BEHAVIOR TO DELIVER, or for a correction, FINDINGS TO RESOLVE.
Spec: PATH at REVISION. Base: SHA. Record: PATH.
Start with: HIGHEST-RISK OBSERVABLE BEHAVIOR.
Your checks: CHECKS FROM THE PLAN, each through `ducklab-project --project NAME log ISSUE Writer --`.
Constraints: ONLY THOSE SPECIFIC TO THIS ASSIGNMENT.
Authority: routine decisions within this scope. Push, PR, merge and publication are outside it.

Deliver: a clean commit; its full SHA; red and green run IDs; reuse rationale; self-review result; known limitations.
Stop when the scoped behavior and your checks pass, or on a blocker, a scope change or a consequential decision. Report it to Scotty.
```

### Reviewer

Every round is a fresh top-level session. The brief carries the assignment or spec and the exact SHA. For pilot assignments, Workflow step 3 of the [launch guide](fresh-guest.md#clean-guest-acceptance) also permits these inputs, and only these:

- the facts-only [candidate record](#candidate-record)
- prior independent review records, after round one
- logged verified evidence: run IDs and their Build & Test output

The Writer's conversation, transcript, reasoning, summary and memory stay excluded. The rest of step 3 and [Live enrollment](fresh-guest.md#live-enrollment) apply unchanged.

```markdown
Lean Duck pilot: ASSIGNMENT, owner approval REFERENCE.
Role: independent Reviewer, round N. Assess and report; leave the candidate unmodified.

Candidate: FULL SHA, detached in WORKTREE. Compare with: BASE SHA, or the SHA reviewed in the prior round.
Spec: PATH at REVISION. Record: PATH. Prior independent reviews: REPORT IDS, or none.
Focus: HIGHEST-RISK BEHAVIOR, or for a later round, the corrections and what they affect.
Your checks: CHECKS FROM THE PLAN, each through `ducklab-project --project NAME log ISSUE Reviewer --`.
Judge whether each reused result still applies. Rerun or widen any check as you see fit.
Authority: the verdict on this SHA. Corrections go to the Writer; authorization stays with the owner.

Deliver: approve or request changes, naming the full SHA; each material finding with kind, severity, consequence and evidence; run IDs; results you relied on without rerunning.
Stop when the verdict is supported, or when missing or compromised evidence prevents one. Report it to Scotty.
```

### Specialist

Use a specialist when its answer can change a named decision, within the authorization that [Specialists and acceptance](../engineering.md#working-guidance) requires. Each consultation is a fresh session. Its advice doesn't replace independent review.

```markdown
Lean Duck pilot: ASSIGNMENT, owner approval REFERENCE.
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
Lean Duck pilot: ASSIGNMENT, owner approval REFERENCE.
Role: coordinator.

Objective: OUTCOME. Scope: IN, and explicitly OUT.
Spec: PATH at REVISION. Record: PATH. Current state: CANDIDATE SHA, ROUND, OPEN FINDINGS.
Authority: OWNER-APPROVED STEPS, with the approval for each. Resolve routine findings, retries and in-scope corrections without an owner prompt.
Owner decisions still needed: EACH ONE, WITH ITS EXACT TARGET.

Deliver: a fresh independent approval of the exact candidate SHA, a complete record, and the measurement record.
Stop at the acceptance criteria or a genuine stop, or when the next step needs owner authorization.
```

## Measurement record

Scotty adds this to the candidate record at closeout, from existing transcripts, Activity, Build & Test and Git. Write "not recorded" where a source has no answer.

| Measure | Value |
| --- | --- |
| Model and effort, per role | |
| Sessions per role; review rounds | |
| Tokens per role: uncached input, output, cache creation, cache read | |
| Wall time, first to last recorded role event | |
| Visible waiting: on the owner, on other causes | |
| Logged commands, count and summed duration: focused, full, other | |
| Results reused, with each rationale | |
| Findings by kind and severity; regressions found after approval | |
| Source and test changes: files, lines added and removed | |
| Owner decisions requested | |
| Scope drift from the spec | |
| Limitations of this record | |

Count tokens once per response ID, as the baseline in Ducklab Report `cfe5b1dce4a7` does. Report what happened: two assignments can't show cause, and no measure here is a target.
