# Public PR publication

This page describes how Ducklab authorizes a pull request on a public project when no human is at the keyboard. It covers the authorization model only. Credential delivery and storage stay private to each installation.

## Credentials

Publication uses two credentials, each for one job:

- **Push.** A fine-grained credential scoped to the bot account's fork of the target project. It pushes the reviewed branch to that fork.
- **Open.** A separate credential opens the PR on the upstream project, where the push credential lacks that permission. It is used for that single step.

Both credentials stay on the credential-bearing coordinator. A guest holds neither. Credentials never go into an image, a seed, a guest state directory, an environment file, a copied home directory or an agent prompt.

## Scope

Targets are public projects owned by the Ducklab owner, each with an approved bot fork. The bot account is the PR author.

This repository is excluded from the bot path. Its PRs are opened on the host with the owner's own credential, as in [Publishing a result](fresh-guest.md#publishing-a-result).

Private repositories, other owners' repositories, owner credentials, tags, merges, and new tokens or permissions stay outside this path.

## Checks

1. **Review.** A fresh, independent Reviewer approved the exact head commit `SHA`.
2. **Authorization.** The owner authorized publication for this target. Publication runs only within that authorization.
3. **Preflight.** The credential identifies the expected bot account. The upstream is public and belongs to the expected owner. The fork is the bot's fork of that upstream. The fork branch head equals `SHA`. No open PR already exists for the branch. The commits `BASE..SHA` and the final PR title and body pass the [attribution preflight](../engineering.md#owner-attribution).
4. **Publish.** The coordinator opens the PR from the fork branch to the upstream base branch.
5. **Verify.** GitHub cannot pin the head commit at creation. So the coordinator reads the new PR back and confirms its author, base and head `SHA`, and the published commit identities.

Any failed check stops publication. The coordinator then reports to the owner.

Merging stays with the owner and follows [`engineering.md`](../engineering.md).
