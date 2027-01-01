# Role profiles

The owner chooses a provider, model and effort for the **Writer** and for the **Reviewer**, independently. A named **profile** is one such combination. The choice is the owner's alone: agents run these commands only on the owner's instruction. The launcher can't tell who typed a command, so this rule isn't enforced by software.

Nothing here changes the installed policy, the interactive Claude tab, Scotty or the Codex pilot.

| What | Where | Changes when |
| --- | --- | --- |
| Catalog: supported models and efforts, named profiles | `bin/ducklab-role-profiles.json`, installed beside the launcher | a change lands on `main` and is installed |
| The owner's choices, every revision | `~/.local/state/ducklab/role-profiles.json`, for all projects | the owner selects or restores |
| An assignment's pinned profiles | `projects/NAME/role-profiles/ISSUE.json` in the same state directory | never, after its first dispatch |
| Each launch: source, settings, brief digest, session, outcome | `projects/NAME/launches/` in the same state directory | each dispatch |
| Each Antigravity launch's normalized activity | `projects/NAME/antigravity/LAUNCH.jsonl` in the same state directory | while it runs; synthetic tests only so far |
| Which launch first reported each Antigravity session ID | `antigravity-claims/` in the same state directory, for all projects | once per ID, never again |

## Choosing

```sh
ducklab-project --project NAME profiles                          # current and previous choice, the catalog, and each provider's support
ducklab-project --project NAME profiles select Reviewer PROFILE  # one role; the other stays
ducklab-project --project NAME profiles restore 0                # back to revision 0, the Claude baseline
ducklab-project --project NAME profiles show ISSUE               # what an assignment is pinned to
```

- Every change adds a revision. `restore N` brings back revision `N` as a new one, so nothing is lost. Repeating either command is harmless.
- A choice stores the exact provider, model and effort, so a later edit to the named profile doesn't alter it. Select the profile again to take the edit.
- Revision 0 is always `claude-opus-medium`: `claude-opus-5-6` at medium effort. The launcher fixes it. A catalog that redefines or drops that profile is refused, and a change to the launcher's own Claude defaults doesn't move it.
- An unknown provider, model or effort is refused. So is a catalog or saved state with an unknown schema, a missing, extra, repeated or mistyped field, such as `permission_mode` or `context`. Nothing is launched or changed, and there is no fallback.

**Adding a model** to Claude is a catalog change only: list it with its efforts under `models`, and name a profile that uses it. Use the full model name, never an alias, which follows the latest release. The catalog ships with the baseline alone; landing another entry is the owner's decision.

## Dispatching

```sh
ducklab-project --project NAME dispatch ISSUE Writer "$WRITER_WT" "$HANDOFFS/writer.md"
ducklab-project --project NAME dispatch ISSUE Reviewer "$REVIEW_WT" "$PACKET/brief.md"
```

This replaces the hand-typed `systemd-run` and enrollment steps of the [Workflow](fresh-guest.md#clean-guest-acceptance). It:

1. Checks the worktree and brief. Each role needs its own linked worktree. The Reviewer's must be clean and detached, and its brief must sit in a private, exact [review packet](lean-duck.md#review-packet).
2. Pins both roles' current profiles to `ISSUE` at its first dispatch. Corrections, later rounds and the later Reviewer all keep them. An assignment that was already enrolled before it had a pin keeps the baseline. To use a new choice, start a new assignment name.
3. Starts `ducklab-writer-ISSUE` or `ducklab-reviewer-ISSUE` under the [maintenance guard](scheduled-maintenance.md).
4. Waits for exactly one new native session whose recorded directory is that worktree, while the unit's own process still runs there, and enrolls it. One 60-second limit covers the start, every status answer, any lock and the enrollment itself. If that fails, or you cancel it, it stops the unit and reports why. Stopping can take a little longer than the limit. The journal and transcript stay.

To continue an enrolled Writer conversation for a routine correction, as [Lean Duck](lean-duck.md#writer) allows, add `--continue` and its full session ID. There is no "latest". The session must be enrolled as the Writer of that `ISSUE` and have run in that worktree. A Reviewer never continues a session. Claude sessions can't be continued through dispatch, so today every such request is refused.

It enrolls or stops only a unit whose description carries its own launch ID, never another one with the same name. The launch record says what is known:

| State | Meaning |
| --- | --- |
| `enrolled` | running and enrolled |
| `stopped` | started, then stopped by this command |
| `ended` | started, and already gone when checked, even if another launch now has the name |
| `not started` | `systemd-run` refused it |
| `stop failed`, `unknown` | it may be running unenrolled: compare `systemctl --user show -p Description UNIT` with the message, and stop it by hand |
| `starting` | the command is still waiting, or was killed outright: check as for `unknown` |

## Providers

| Provider | Dispatch | Observation |
| --- | --- | --- |
| `claude` | yes | the native transcript, in Agent Output |
| `codex` | refused: no detached engineering-role launch or enrollment has been qualified | unchanged pilot only |
| `antigravity` | refused: see below | `ducklab-antigravity-stream` in Agent Output, by synthetic replay |

A provider becomes dispatchable with a small adapter in `bin/ducklab-project` (`launch`, `sessions`, `enrollment(main, deadline)` and `ending`), an entry in `PROVIDERS`, and its own live qualification.

### Antigravity dispatch

The `Antigravity` adapter connects the observer to the same dispatch, guard, enrollment and Agent Output that Claude uses, but it isn't in `PROVIDERS` and has no agent command. So the shipped launcher refuses to select or dispatch the provider before anything starts, and no option, variable or file changes that. Tests run a copied launcher whose source they edit to supply a synthetic command. Models and efforts come from the catalog, like Claude's; it lists none for Antigravity.

- **Attribution.** Each launch has its own stream file, named by its launch ID. Dispatch accepts the session only after the observer has bound it, and while the bound process is a child of the launch's own unit and runs in the worktree. Enrollment checks that again, and the time left, in the last step before it takes effect. If you cancel just after that step, or the 60 seconds run out after it but before the enrolling command has exited, dispatch still fails and stops the unit: the session stays listed and the launch record says `stopped`.
- **Identity.** The first launch to report a session ID claims it for good, across all projects, even if its first record is then rejected for its model, directory or anything after that, or also holds an invalid ID or one that another launch owns. A first record that can't be read as an `init` at all (not valid JSON, a repeated key, or no `init` object) is refused as malformed and claims nothing, even if an ID appears in its text. Any other launch that reports it is refused, without naming the owner. The one exception is an explicit continuation of an enrolled session. The observer then rejects any conversation but the named one, and the session keeps one entry with every launch's activity.
- **Recovery.** A refused duplicate takes nothing from the owner, whose Writer can still be continued. An ID claimed by a launch that was never enrolled can't be used again: dispatch without `--continue`, so that the agent opens a new conversation. If a claim or the last launch's record is lost, continuation is refused, and a new conversation is the way on there too. Don't edit claims by hand.
- **Agent Output.** It shows the session with its model and requested effort, each step's start and end with character counts, a progress line at most every 10 seconds within a step, and how the turn ended. Reopening the view replays all of it.

### Antigravity stream

`bin/ducklab-antigravity-stream` runs one process and reduces its `stream-json` output to one JSON line per event: `session`, `activity`, `bound`, `result` and `ended`. With `--record FILE` they go to that new private file instead of standard output. It has been run only against synthetic processes. It isn't installed, and nothing in the shipped launcher starts it.

- **Identity.** The conversation ID comes from the first record. Until the first activity, each record is accepted only while the launched process is live, its kernel working directory is the worktree, and it holds the observer's own pipe on any descriptor. Other files may open and close meanwhile. That has to happen within 60 seconds.
- **Refusal.** A malformed, truncated, repeated, conflicting or premature record ends the run as `rejected`, and so do an unexpected model, an unknown event and an exit status that contradicts the result.
- **Redaction.** Output holds session and process IDs, the requested and observed model, step numbers and states, character counts and fixed reasons. It never holds prompts, paths, text, tool names or error messages. The process's standard error is discarded.
- **Effort.** The stream reports none, so `observed` is always null.
- **Guard.** The process inherits the guard's lock. Cancellation, rejection or a lost reader stops its whole process group before the observer exits. A stalled reader delays neither cancellation nor the 60-second limit. At any other time, a record that can't be written for 30 seconds ends the run as `rejected`, even if the process had finished. The observer waits 5 more seconds to write its `ended` line, then exits without it, with a failure status. If the observer itself is killed, the lock lasts as long as the process.

## Installing and rolling back

Install only from landed `main`, with the owner's approval and no Writer or Reviewer running, as in [Updating policy and launcher together](../README.md#updating-policy-and-launcher-together). The launcher, `ducklab-agent-output` and the catalog must be installed side by side. Nothing needs migrating: with no saved choice, both roles use the baseline.

To undo a choice, use `profiles restore`. To undo the feature, put the earlier launcher back; it ignores the new files, and the Workflow's `systemd-run` command still works. Assignments pinned to another model then need the owner's decision.

## Limits

- Only the Claude baseline has run on a guest. No live dispatch has been run from this code; its tests use a fake `systemd-run`, `systemctl` and `claude`.
- A failed unit may keep its name in systemd, so that a retry of the same role and assignment is refused. This hasn't been verified. The refusal is safe: it's recorded as `not started`, and the earlier unit is left alone. Dispatch never resets a failed unit; clearing it is a separate decision.
- For a model or effort other than the launcher's Claude defaults, subagent settings also go into `--settings`, to outrank the guest's user settings. That precedence hasn't been checked live. Check a subagent's recorded model at the first such launch.
- Dispatch doesn't compare the model that Claude reports with the one chosen. The transcript records it (`message.model`).
- The guest's user settings and `ducklab-maintenance-check` still expect the baseline model.
- Antigravity's command, permissions, isolation, continuation and real process behavior on a guest are unqualified. Agent Output shows its activity but never its text. The record nesting follows the Phase 2A description, not a retained capture.
- Nothing prunes Antigravity stream files or claims. An earlier `ducklab-agent-output` can't read an Antigravity enrollment, so once real ones exist, rolling it back needs them moved aside first.
- A process that leaves the observer's process group isn't stopped by it, though it still holds the guard's lock.
- The [candidate policy](policy-candidate-role-profiles.md) is inactive. Under the installed policy, Writer and Reviewer stay on Claude at medium effort, and any other choice needs the owner's written exception.
