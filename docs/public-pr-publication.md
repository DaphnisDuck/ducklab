# Public PR publication

This page records Ducklab's supported publication routes, their credential boundaries and the checks each publication passes. The private owner-workstation runbook is the procedure authority; credential locations, delivery and storage stay in it.

## Routes

- **Public projects.** The coordinator, on the owner workstation, runs the preflight and creates the PR by hand for the exact authorized head and the approved repository IDs.
- **This repository.** The owner route only: the owner's own credential on the owner workstation, as in [Publishing a result](fresh-guest.md#publishing-a-result).
- **Guests.** A guest publishes nothing. The disposable spare guest stays credential-free and hands work over as a checked bundle ([GitHub path](fresh-guest.md#github-path)).

There is no guest fallback and no alternate credential route. A route that cannot complete stops for the owner's decision.

## Credentials

Publication of a public project uses two distinct credentials, each for one job:

- **Push.** A fine-grained credential scoped to the approved fork of the target project. Its existing approved holder pushes the authorized head to that fork. It is never handed to the coordinator, including as part of the go/no-go.
- **Open.** A separate, workstation-only credential with which the coordinator opens the PR on the upstream project.

No credential goes into a guest, an image, a seed, a guest state directory, an environment file, a copied home directory, a handoff or an agent prompt.

## Scope

Targets are public projects owned by the Ducklab owner, each with an approved fork. Scoping confirms that the push credential's existing grants cover the change, for example workflow files; a missing grant stops for the owner.

Private repositories, other owners' repositories, owner credentials, tags, merges, and new tokens or permissions stay outside this path.

## Checks

1. **Review.** A fresh, independent Reviewer approved the exact head commit `SHA`.
2. **Authorization.** The owner authorized publication of `SHA` to this target. Publication runs only within that authorization.
3. **Preflight.** The coordinator confirms by hand: the PR-opening credential identifies the expected account; the upstream and fork match the approved repository IDs, and the upstream is public; the fork branch head equals `SHA`; no open PR already exists for the branch; the commits `BASE..SHA` and the final PR title and body pass the [attribution preflight](../engineering.md#owner-attribution).
4. **Publish.** The coordinator opens the PR from the fork branch to the upstream base branch.
5. **Verify.** GitHub cannot pin the head commit at creation, so the coordinator reads the new PR back and confirms its author, base and head `SHA`, and the published commit identities.

Any failed check stops publication. The coordinator then reports to the owner.

Merging stays with the owner and follows [`engineering.md`](../engineering.md).
