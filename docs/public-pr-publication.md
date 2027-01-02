# Publication

This page records the publication routes, the request that binds reviewed work to the owner's decision, the credential boundaries and the checks. [GitHub operations](../engineering.md#github-operations) sets who decides and who acts. The private publication runbook is the procedure authority; credential locations, delivery and storage stay in it, and it holds no secret.

**Direct publication**, where Scotty performs the authorized operation from the guest, is adopted and not yet active. Until the owner [activates it](#deployment) for an action, the owner runs that action on the owner workstation by the owner-run steps, and Scotty prepares it and checks the output.

## Routes

- **`bot`, for public projects.** The bot account publishes from its verified fork. The fork push and the PR opening are separate steps with separate credentials, described below. Scotty performs both once activated.
- **`owner`, for this repository.** Excluded from the bot route. The owner pushes, opens the draft PR and later marks it ready, with the owner's own credential, as in [Publishing a result](fresh-guest.md#publishing-a-result). Activation doesn't change that: no guest credential covers those three steps.
- **Guests.** The persistent guest may hold only the [credentials](#credentials) below, in the `scotty` account. Disposable guests, and every other account, hold no GitHub credential.

A route says how a branch and its PR are published. A merge, tag or release uses the separate upstream credential once it is activated for that repository, and the owner-run steps until then, for every project.

## Publication requests

A request is a private directory, `~/publication-requests/ID`, in the `scotty` account. `ID` is the lowercase SHA-256 of the exact bytes of `request.json`, so a changed request is always a new one.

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
| `actions` | The proposed actions in order, each with its own details: `push`; `pr` with `draft`; `merge` with the PR number and method; `release` with the tag, its type and its annotation. On the owner route, only `merge` or `release`. |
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

1. **Stage.** After the exact head has its independent approval, and the commits, copy and every package file have passed the [attribution preflight](attribution-preflight.md), Scotty builds the directory under a temporary name beside its final place, from the canonical checkout and checked transfers. The directory has mode `0700` and its files `0600`. Renaming it to `ID` is the last step, and a staged package is never edited. Scotty then reports `Waiting on owner` with the `ID`, the actions, the conditions and a recommendation.
2. **Validate.** Scotty matches the SHA-256 of `request.json` to the `ID` and validates it as data: exactly the version 1 fields, each once and with a value of the kind its row describes, full lowercase hex digests and `SHA`s, a valid Git branch name for `base` and `branch`, only simple names in `files`, and `draft` set to `false` when the request both opens and merges a PR. One bad value refuses the whole request; no name is cleaned up or skipped.
3. **Check.** All of these hold, or Scotty stops:
   - Every named file is there and matches its SHA-256.
   - The bundle verifies and lists only `refs/heads/BRANCH` at `head`. That commit has the stated `tree` and descends from `base_sha`, or equals it for a release.
   - `base` on GitHub is still at `base_sha`. The repositories' names and IDs match both GitHub and the runbook's approved targets for that project and route.
   - `review` approves exactly `head`, and `evidence.md` supports it with a Reviewer session ID that differs from every Writer session ID it lists.
   - The title, body, release copy and assets pass the preflight and describe this change.
4. **Bind.** The owner gives the decision directly in the interactive Scotty session, naming the `ID`. Scotty records it privately with the `ID`, the exact actions and the conditions. The `ID` fixes every input through the digests in `request.json`. The decision may come before or after the check and is given once. It covers a later step only while all of this is unchanged.
5. **Act.** Scotty runs the authorized actions in order through the runbook, from a private working directory [outside the Writer's and the Reviewer's accounts and worktrees](#credentials), makes the [checks](#checks) for each one just before it, and records each attempt as it starts and its result as it happens. An action whose condition isn't met yet waits as `pending` and needs no second decision. Its checks are made again when the wait ends.
6. **Receipt.** When the request finishes, stops or is left pending, Scotty writes a receipt, screens it as in the preflight, and stores it as `~/publication-receipts/ID.json`, also private. Scotty reads the file back and matches its SHA-256. The receipt holds the `ID`, the result of every attempt at each action, and the sanitized preflight receipt for the published identities. It also holds what was read back from GitHub for each action that ran: for a push, the branch and its head `SHA`; for a PR, its number, link, base and head `SHA`; for a merge, the PR number, the repository, `base` and `base_sha` read just before it, the merged head `SHA` and the merge commit `SHA`; for a release, the tag, its type and target `SHA`, the release link and each asset's SHA-256. Scotty cites it in the [candidate record](lean-duck.md#candidate-record). A later attempt replaces it with one that still lists every earlier attempt. It reports results and authorizes nothing.

**Contents are data.** Scotty reads the package and runs nothing from it: no file, hook, build or suggested command. Commands come only from the runbook.

**Failure and retry.** A failed action, or one with an unclear result, stops the actions after it. Scotty first reads the actual state on GitHub and records what took effect. It then retries only what did not, under the same decision if the inputs and conditions still match. Anything else needs a new request or decision.

**Partial release.** A release has three steps: the tag, the release with its copy, and the assets. A retry accepts an existing tag only if the results record shows that this request's own attempt created it, and its target, type, tagger and annotation all match the request and the [expected tagger](#checks). A lightweight tag has no tagger or annotation, so there must be none. An existing release must have the exact copy, and every asset already there must match its SHA-256. Scotty then runs only the missing steps. Any mismatch, or a tag, release or asset that this request didn't create, stops the release for the owner. Nothing existing is moved, replaced or deleted.

## Credentials

Once [delivered](#deployment), `scotty`'s private storage holds these and no other GitHub credential:

- **Push.** Fine-grained bot credentials, each granting only the one registered fork that is its target. Each pushes only the authorized head to that fork.
- **Open.** One separate bot credential that opens the PR, and does nothing else.
- **Upstream.** Only if the owner authorizes it separately: a fine-grained credential of the owner's, made for this purpose and limited to the repositories the owner selects. It has Contents write, for merges, tags and releases, and only the read permissions that their [checks](#checks) need. It opens no PR, marks no draft ready and pushes no branch.

The push and open credentials are exactly the three that the owner has already qualified. A renewal replaces one of them; an additional one is a new owner decision.

**Permissions.** Another permission is added only when an established operation needs it and the owner approves it. No credential has an Administration permission, and none is used to bypass a protection, `gh pr merge --admin` included. An operation that GitHub refuses stops for the owner.

**Storage and use.**

- Each credential is a file with mode `0600` in a `0700` directory that only `scotty` can open. The guest holds no other copy, in any account, image, seed, guest state directory, copied home directory or backup archive. An owner-side original follows the runbook.
- The secret reaches only the one process that needs it, for that one command. It never appears in a prompt, command line, log, shell history, project file, Git configuration, agent environment, handoff, request, receipt or other evidence. Reports say which credential was used by its name here.
- Privileged operations run as `scotty`, outside the Writer's and the Reviewer's accounts and worktrees, in a repository of `scotty`'s that holds the checked commit. They run no hook, build or other project code.
- Each credential serves only its own job and target. Its recorded expiry stands and is checked before use. An expired credential stops the step, and renewal is the owner's.
- On suspected exposure, Scotty stops all publication and reports at once; the owner revokes the credential.

## Scope

Targets of the bot route are public projects owned by the Ducklab owner, each with a verified bot fork. The bot account is the PR author.

Private repositories, other owners' repositories, the upstream credential, tags, merges, and new tokens or permissions stay outside the bot route.

## Checks

Each step follows the runbook and stops on any failure. Scotty makes the checks, from the owner's output for a step that the owner runs. Just before every action, Scotty also confirms that the repositories still match the approved names and IDs, and that `base` on GitHub is still at `base_sha`.

1. **Before the push.** A fresh, independent Reviewer approved the exact head commit `SHA`; the owner authorized publication of that exact `SHA` to this target; `BASE..SHA` passed the [attribution preflight](../engineering.md#owner-attribution); and the runbook's pre-push go/no-go passed, including the push credential's Workflows permission when the change touches workflow files. The push is never forced.
2. **Before the PR opens.** Revalidate: the published branch head still equals `SHA`, and the final PR title and body pass the attribution preflight.
3. **After publication.** GitHub cannot pin the head commit at creation, so Scotty reads the PR back and confirms the author expected for the route, the base and head `SHA`, and the published commit identities. For a public project, this readback uses no credential.
4. **Merge.** Immediately before every merge, including one that was pending and one whose PR already existed, Scotty reads the PR back from GitHub. It is open and not a draft, its target repository is `upstream` with `upstream_id`, its target branch is `base`, which is protected, and that branch's tip is `base_sha`. An earlier readback doesn't count. A draft stops the merge. On either route, only the owner marks it ready, on the owner's side and with the owner's own credential, after checking that the PR's head is still the reviewed `SHA`. The [owner route's ready commands](fresh-guest.md#publishing-a-result) do this; for a bot PR, use its number and the `upstream` repository in them. Marking it ready authorizes no merge. [Merging](../engineering.md#merging) sets the other checks, the expected-head merge and the readback afterwards.
5. **Release.** A fresh, independent Reviewer approved the exact landed commit to tag, and the commit, copy and every asset match the request. The tag and the release don't exist yet, except as a [partial release](#from-request-to-receipt) allows. Before an annotated tag is created, the identity that Git will write as its tagger is confirmed to be `DaphnisDuck` with the owner-approved email. Afterwards, Scotty reads back the tag's target, type, tagger and annotation, the release copy, and each asset's SHA-256.

A failed check stops publication, and Scotty reports to the owner directly and in the receipt. Merging and releasing stay the owner's decision under [`engineering.md`](../engineering.md).

## Deployment

Landing this page activates nothing and delivers no credential. The change that adopts this page is itself published by the owner-run steps. Each step below finishes before the next one starts:

1. **Landed.** A fresh, independent Reviewer approved the exact head, the owner approved that head, and it is merged to `main`.
2. **Installed.** The guest has the landed source and policy, checked as in [Install on a guest](../README.md#install-on-a-guest), in every account that exists.
3. **Isolated.** The [migration](operations.md#migration) has created the separate accounts, and its [boundary checks](operations.md#boundary-checks) have passed. That includes the half of the publication credentials check that runs before delivery, on the empty directory. The shared `ducklab` account never holds a credential, because every role runs there.
4. **Ready.** With no credential in the guest:
   - The runbook covers direct operation, with the approved targets and IDs, and its handling of a secret has been tried with a dummy value.
   - An altered file, a wrong `ID`, a moved base and a missing decision each stop before any action.
   - The guest's egress reaches the GitHub hosts that the operations use. Adding one, such as the upload host for release assets, is a change that the owner [authorizes separately](operations.md#access-credentials-and-boundaries).
   - The owner has chosen and recorded how guest [backups](operations.md#backup-and-recovery) leave the credentials out.
   - Only the owner can put a decision into the Scotty session. A chat record [can't prove who wrote a message](visibility-pilot.md#established-boundary), so every way for an agent to post there is found first, and the owner decides what happens to each.
5. **Credentials.** The owner authorizes the delivery and places each credential in `scotty`'s private storage. Scotty then repeats the publication credentials [boundary check](operations.md#boundary-checks), without showing the contents. It confirms the owner and modes, and that `writer`, `reviewer` and, for as long as that account exists, the legacy `ducklab` can't list or open the directory. If any of them can, that is a [suspected exposure](#credentials). Delivery activates nothing: every action stays owner-run. The upstream credential may come later, by its own decision.
6. **Activated.** The owner tells Scotty which actions and repositories are active, and Scotty records that in the runbook. Everything else stays owner-run. An existing verified qualification receipt stands while its credential, grant and expiry are unchanged, so nothing is published just to test.
7. **First operation.** The first operation that the owner authorizes for real work is the live confirmation of each credential. It has all the usual checks and readbacks, and its receipt is the proof. Until then, report that credential as configured, not verified.

**Retiring the workstation role.** Direct operation works once its first operations have been confirmed by receipt. The owner then retires the publication role on the owner workstation, and its guidance there is brought into line at the same time. Until then both stay as they are, and G-Dawg's part is advice. How reviewed work from a disposable spare guest is published after that is deferred until an actual need arises, and is then the owner's decision. The owner route and the owner-run steps remain the owner's.

**Guest guidance.** An ordinary reviewed change then removes the pending wording here, in [`engineering.md`](../engineering.md#github-operations), the [fresh-guest guide](fresh-guest.md#github-path), [Guest administration](operations.md#handing-work-to-the-owner) and the [README](../README.md). The activation doesn't wait for it.

**Rollback.** The owner can withdraw the activation at any time. Scotty stops using the credentials at once, the owner revokes them, and Scotty removes them from the guest. Publication returns to the owner-run steps, which stay documented and use credentials that the owner keeps or issues on the owner's side. Requests, results and receipts are kept as evidence. Something already published is undone only by its own authorized action, never by a forced push.
