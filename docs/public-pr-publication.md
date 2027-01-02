# Publication

This page records the two publication routes, the request that carries reviewed work from the guest to either one, the credential boundaries and the checks. [GitHub operations](../engineering.md#github-operations) sets who decides and who acts. The private owner-workstation runbook is the procedure authority; credential locations, delivery and storage stay in it.

Publication requests are adopted and not yet deployed. Until the owner [activates them](#deployment), the owner runs the workstation steps and Scotty prepares them and checks their output.

## Routes

- **`bot`, for public projects.** The bot account publishes from its verified fork. The fork push and the PR opening are separate steps with separate credentials, described below.
- **`owner`, for this repository.** Excluded from the bot route. Its only route uses the owner's own credential, as in [Publishing a result](fresh-guest.md#publishing-a-result).
- **Guests, persistent and disposable.** They must hold no GitHub credential; for the persistent guest, the owner [verifies that](operations.md#migration).

A route says how a branch and its PR are published. A merge, tag or release always uses the owner's credential, for every project.

## Publication requests

A request is a private directory, `~/publication-requests/ID`, under the guest's transfer account. That is the account the owner's existing SSH route signs in to: `ducklab` today, and `OWNER_ADMIN` after the [migration](operations.md#migration). `ID` is the lowercase SHA-256 of the exact bytes of `request.json`, so a changed request is always a new one.

### Package

| File | Holds |
| --- | --- |
| `request.json` | The fields below. |
| `candidate.bundle` | One ref, `refs/heads/BRANCH`, at the reviewed `SHA`. |
| `evidence.md` | Every Writer session ID, the Reviewer's session ID, exact head and verdict, the run IDs, the sanitized [preflight receipt](attribution-preflight.md#receipt) and accepted limitations. |
| `title.txt`, `pr.md`, `release.md`, release assets | The exact proposed copy and files, where an action uses them. |

`request.json`, version 1, has exactly these fields:

| Field | Value |
| --- | --- |
| `version` | `1` |
| `project` | The Ducklab project name. |
| `route` | `bot` or `owner`. |
| `upstream`, `upstream_id` | The target repository and its GitHub ID. |
| `fork`, `fork_id` | The bot's fork and its GitHub ID. Both `null` on the owner route. |
| `base`, `base_sha` | The target branch, and its current tip, which the review compared against. |
| `branch`, `head`, `tree` | The branch to publish, the full reviewed commit `SHA`, and that commit's tree. |
| `review` | The `head` that the Reviewer approved, the `verdict`, and the `evidence` file. |
| `actions` | The proposed actions in order, each with its own details: `push`; `pr` with `draft`; `merge` with the PR number and method; `release` with the tag, its type and its annotation. |
| `conditions` | What must hold before an action, such as the required checks for a merge. |
| `files` | Every other file in the package: its simple name mapped to its SHA-256. A simple name matches `[A-Za-z0-9][A-Za-z0-9._-]*` in full, appears once and isn't `request.json`. |

A merge's PR number is `null` when the same request opens that PR, and that request's `pr` action must have `draft` set to `false`. A release is a request of its own once its commit has landed: `branch` is then the same as `base`, and `head` and `base_sha` are both the commit to tag. It needs its own independent verdict on that exact landed commit. The verdict on a PR's head doesn't cover the merge commit that landed it, even with an identical tree.

```json
{
 "version": 1, "project": "example", "route": "bot",
 "upstream": "OWNER/example", "upstream_id": 100000001,
 "fork": "BOT/example", "fork_id": 100000002,
 "base": "main", "base_sha": "40 hex digits",
 "branch": "feature", "head": "40 hex digits", "tree": "40 hex digits",
 "review": {"head": "40 hex digits", "verdict": "approve", "evidence": "evidence.md"},
 "actions": [
  {"action": "push"},
  {"action": "pr", "draft": false},
  {"action": "merge", "pr": null, "method": "merge"}
 ],
 "conditions": ["merge: every required check has passed on head"],
 "files": {"candidate.bundle": "64 hex digits", "evidence.md": "64 hex digits",
           "title.txt": "64 hex digits", "pr.md": "64 hex digits"}
}
```

### From request to receipt

1. **Stage.** After the exact head has its independent approval, and the commits, copy and every package file have passed the [attribution preflight](attribution-preflight.md), Scotty builds the directory under a temporary name beside its final place. The directory has mode `0700` and its files `0600`. Renaming it to `ID` is the last step, and a staged package is never edited. Scotty then reports `Waiting on owner` with the `ID`, the actions, the conditions and a recommendation.
2. **Pull.** The owner names the `ID` to G-Dawg. G-Dawg checks that it is 64 lowercase hex digits, then uses the existing checked SSH route to copy `request.json` from that fixed path and match its SHA-256 to the `ID`. Before it copies anything else, it validates `request.json` as data: exactly the version 1 fields, each once and with a value of the kind its row describes, full lowercase hex digests and `SHA`s, a valid Git branch name for `base` and `branch`, only simple names in `files`, and `draft` set to `false` when the request both opens and merges a PR. One bad value refuses the whole request; no name is cleaned up or skipped. Only then does it copy the files that `files` names, as plain files into a new private directory.
3. **Check.** All of these hold, or G-Dawg stops:
   - Every named file is there and matches its SHA-256.
   - The bundle verifies and lists only `refs/heads/BRANCH` at `head`. That commit has the stated `tree` and descends from `base_sha`, or equals it for a release.
   - `base` on GitHub is still at `base_sha`. The repositories' names and IDs match both GitHub and the runbook's approved targets for that project and route.
   - `review` approves exactly `head`, and `evidence.md` supports it with a Reviewer session ID that differs from every Writer session ID it lists.
   - The title, body, release copy and assets pass the preflight and describe this change.
4. **Bind.** G-Dawg records the owner's decision privately on the workstation with the `ID`, the exact actions and the conditions. The `ID` fixes every input through the digests in `request.json`. The decision may come before or after the check and is given once. It covers a later step only while all of this is unchanged.
5. **Act.** G-Dawg runs the authorized actions in order through the runbook, makes the [checks](#checks) for each one just before it, and records each attempt as it starts and its result as it happens. An action whose condition isn't met yet waits as `pending` and needs no second decision. Its checks are made again when the wait ends.
6. **Return.** When the request finishes, stops or is left pending, G-Dawg writes a receipt, screens it as in the preflight, and sends it over the existing inbound transfer to `~/publication-receipts/ID.json`, also private. It reads the file back and matches its SHA-256. The receipt holds the `ID`, the result of every attempt at each action, and the sanitized preflight receipt for the published identities. It also holds what was read back from GitHub for each action that ran: for a push, the branch and its head `SHA`; for a PR, its number, link, base and head `SHA`; for a merge, the PR number, the repository, `base` and `base_sha` read just before it, the merged head `SHA` and the merge commit `SHA`; for a release, the tag, its type and target `SHA`, the release link and each asset's SHA-256. Scotty records it in the [candidate record](lean-duck.md#candidate-record). A later attempt replaces it with one that still lists every earlier attempt. It reports results and authorizes nothing.

**Contents are data.** G-Dawg reads the package and runs nothing from it: no file, hook, build or suggested command. Commands come only from the runbook.

**Failure and retry.** A failed action, or one with an unclear result, stops the actions after it. G-Dawg first reads the actual state on GitHub and records what took effect. It then retries only what did not, under the same decision if the inputs and conditions still match. Anything else needs a new request or decision.

**Partial release.** A release has three steps: the tag, the release with its copy, and the assets. A retry accepts an existing tag only if the results record shows that this request's own attempt created it, and its target, type, tagger and annotation all match the request and the [expected tagger](#checks). A lightweight tag has no tagger or annotation, so there must be none. An existing release must have the exact copy, and every asset already there must match its SHA-256. G-Dawg then runs only the missing steps. Any mismatch, or a tag, release or asset that this request didn't create, stops the release for the owner. Nothing existing is moved, replaced or deleted.

## Credentials

Publication of a public project uses two distinct credentials, each for one job:

- **Push.** A fine-grained credential scoped to the bot account's verified fork of the target project. It stays on the owner's side, outside every guest, and pushes only the authorized head to that fork. It is never handed to the coordinator, including as part of the go/no-go.
- **Open.** A separate credential, kept only on the owner workstation, that opens the PR. Neither step has a guest fallback.

G-Dawg uses each one only through the runbook and only for its own job. Each credential stays where the runbook keeps it: never in an image, a seed, a guest state directory, an environment file, a copied home directory, a handoff, a request, a receipt or an agent prompt. Its recorded expiry stands. An expired credential stops the step, and renewal is the owner's.

## Scope

Targets of the bot route are public projects owned by the Ducklab owner, each with a verified bot fork. The bot account is the PR author.

Private repositories, other owners' repositories, owner credentials, tags, merges, and new tokens or permissions stay outside the bot route.

## Checks

Each step follows the runbook and stops on any failure. G-Dawg makes the checks on the workstation; Scotty's own come before staging and after publication. Just before every action, G-Dawg also confirms that the repositories still match the approved names and IDs, and that `base` on GitHub is still at `base_sha`.

1. **Before the push.** A fresh, independent Reviewer approved the exact head commit `SHA`; the owner authorized publication of that exact `SHA` to this target; `BASE..SHA` passed the [attribution preflight](../engineering.md#owner-attribution); and the runbook's pre-push go/no-go passed on the owner workstation, including the push credential's Workflows permission when the change touches workflow files. The push is never forced.
2. **Before the PR opens.** Revalidate on the owner workstation: the published branch head still equals `SHA`, and the final PR title and body pass the attribution preflight.
3. **After publication.** GitHub cannot pin the head commit at creation, so G-Dawg reads the PR back and confirms the author expected for the route, the base and head `SHA`, and the published commit identities. For a public project, Scotty confirms the same from the guest without credentials.
4. **Merge.** Immediately before every merge, including one that was pending and one whose PR already existed, G-Dawg reads the PR back from GitHub. It is open and not a draft, its target repository is `upstream` with `upstream_id`, its target branch is `base`, and that branch's tip is `base_sha`. An earlier readback doesn't count. [Merging](../engineering.md#merging) sets the other checks, the expected-head merge and the readback afterwards.
5. **Release.** A fresh, independent Reviewer approved the exact landed commit to tag, and the commit, copy and every asset match the request. The tag and the release don't exist yet, except as a [partial release](#from-request-to-receipt) allows. Before an annotated tag is created, the identity that Git will write as its tagger is confirmed to be `DaphnisDuck` with the owner-approved email. Afterwards, G-Dawg reads back the tag's target, type, tagger and annotation, the release copy, and each asset's SHA-256.

A failed check stops publication, and G-Dawg reports to the owner in the same conversation and in the receipt. Merging and releasing stay the owner's decision under [`engineering.md`](../engineering.md).

## Deployment

Nothing on this page has been deployed, and landing it activates nothing. These steps are pending, and each change to a live system needs the owner's authorization:

1. **Runbook.** It covers requests, decisions, results and receipts for both routes, with the approved targets and IDs.
2. **Transfer.** `~/publication-requests` and `~/publication-receipts` exist in the transfer account with mode `0700`, and the existing SSH route copies in both directions with digests that match.
3. **Credentials.** From the existing conversation, the runbook can use each existing credential without showing it.
4. **Decision.** Only the owner can put a decision into that conversation. A chat record [can't prove who wrote a message](visibility-pilot.md#established-boundary), so every way for an agent to post there is found first, and the owner decides what happens to each.
5. **Proof.** An altered file, a wrong `ID`, a moved base and a missing decision each stop before any action. Then one real request on each route goes through to its receipt.

The owner then records the activation in the runbook and tells Scotty, because the guest can't read that record.

**Guest guidance.** After activation, an ordinary reviewed change replaces the pending wording in [`engineering.md`](../engineering.md#github-operations), this page, the [fresh-guest guide](fresh-guest.md#publishing-a-result), [Guest administration](operations.md#handing-work-to-the-owner) and the [README](../README.md). Scotty goes on preparing the owner-run steps until that change has landed and is [installed in the guest](../README.md#install-on-a-guest), and stages requests from then on.

**Rollback.** The owner can withdraw the activation at any time. Publication then returns at once to the owner-run steps, which stay documented and use the same credentials. The owner tells Scotty, and the guest guidance is changed back in the same way. Requests, results and receipts are kept as evidence. Something already published is undone only by its own authorized action, never by a forced push.
