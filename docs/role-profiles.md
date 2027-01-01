# Role profiles

The owner chooses a provider, model and effort for the **Writer** and for the **Reviewer**, independently. A named **profile** is one such combination. The choice is the owner's alone: agents run these commands only on the owner's instruction. The launcher can't tell who typed a command, so this rule isn't enforced by software.

Nothing here changes the installed policy, the interactive Claude tab, Scotty or the Codex pilot.

| What | Where | Changes when |
| --- | --- | --- |
| Catalog: supported models and efforts, named profiles, baseline | `bin/ducklab-role-profiles.json`, installed beside the launcher | a change lands on `main` and is installed |
| The owner's choices, every revision | `~/.local/state/ducklab/role-profiles.json`, for all projects | the owner selects or restores |
| An assignment's pinned profiles | `projects/NAME/role-profiles/ISSUE.json` in the same state directory | never, after its first dispatch |
| Each launch: source, settings, brief digest, session, outcome | `projects/NAME/launches/` in the same state directory | each dispatch |

## Choosing

```sh
ducklab-project --project NAME profiles                          # current and previous choice, and the catalog
ducklab-project --project NAME profiles select Reviewer PROFILE  # one role; the other stays
ducklab-project --project NAME profiles restore 0                # back to revision 0, the Claude baseline
ducklab-project --project NAME profiles show ISSUE               # what an assignment is pinned to
```

- Every change adds a revision. `restore N` brings back revision `N` as a new one, so nothing is lost. Repeating either command is harmless.
- A choice stores the exact provider, model and effort, so a later edit to the named profile doesn't alter it. Select the profile again to take the edit.
- Damaged state, or an unknown provider, model or effort, is refused. There is no fallback.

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
4. Waits up to 60 seconds for exactly one new native session whose recorded directory is that worktree, while the unit's own process still runs there, and enrolls it. If that fails, it stops the unit and reports why. The journal and transcript stay.

Keep the command running until it prints the session. If it is killed outright, its launch record stays `starting` and the unit keeps running unenrolled: stop that unit, or enroll it by hand.

## Providers

| Provider | Dispatch | Observation |
| --- | --- | --- |
| `claude` | yes | the native transcript, in Agent Output |
| `codex` | refused: no detached engineering-role launch or enrollment has been qualified | unchanged pilot only |
| `antigravity` | refused: see below | `ducklab-antigravity-stream`, by synthetic replay |

A provider becomes dispatchable with a small adapter in `bin/ducklab-project` (`launch`, `sessions` and `directory`) and its own live qualification.

### Antigravity stream

`bin/ducklab-antigravity-stream` runs one process and reduces its `stream-json` output to one JSON line per event: `session`, `activity`, `bound`, `result` and `ended`. It has been run only against synthetic processes. It isn't installed, and nothing launches it.

- **Identity.** The conversation ID comes from the first record. Until the first activity, each record is accepted only while the launched process is live, its kernel working directory is the worktree, and it holds the observer's own pipe on any descriptor. That has to happen within 60 seconds.
- **Refusal.** A malformed, truncated, repeated, conflicting or premature record ends the run as `rejected`, and so do an unexpected model, an unknown event and an exit status that contradicts the result.
- **Redaction.** Output holds IDs, the requested and observed model, step numbers and states, character counts and fixed reasons. It never holds prompts, paths, text, tool names or error messages. The process's standard error is discarded.
- **Effort.** The stream reports none, so `observed` is always null.
- **Guard.** The process inherits the guard's lock. Cancellation, rejection or a lost reader stops its whole process group before the observer exits. If the observer itself is killed, the lock lasts as long as the process.

## Installing and rolling back

Install only from landed `main`, with the owner's approval and no Writer or Reviewer running, as in [Updating policy and launcher together](../README.md#updating-policy-and-launcher-together). The launcher, `ducklab-agent-output` and the catalog must be installed side by side. Nothing needs migrating: with no saved choice, both roles use the baseline.

To undo a choice, use `profiles restore`. To undo the feature, put the earlier launcher back; it ignores the new files, and the Workflow's `systemd-run` command still works. Assignments pinned to another model then need the owner's decision.

## Limits

- Only the Claude baseline has run on a guest. No live dispatch has been run from this code; its tests use a fake `systemd-run`, `systemctl` and `claude`.
- For a model other than the baseline, subagent settings also go into `--settings`, to outrank the guest's user settings. That precedence hasn't been checked live. Check a subagent's recorded model at the first such launch.
- Dispatch doesn't compare the model that Claude reports with the one chosen. The transcript records it (`message.model`).
- The guest's user settings and `ducklab-maintenance-check` still expect the baseline model.
- Normalized Antigravity activity isn't shown in Agent Output, and Antigravity's permissions, isolation and real process behavior on a guest are unqualified. The record nesting follows the Phase 2A description, not a retained capture.
- A process that leaves the observer's process group isn't stopped by it, though it still holds the guard's lock.
- The [candidate policy](policy-candidate-role-profiles.md) is inactive. Under the installed policy, Writer and Reviewer stay on Claude at medium effort, and any other choice needs the owner's written exception.
