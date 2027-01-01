# Public PR publication

This page records the bot publication route for public projects, its credential boundaries and the checks each publication passes. The private owner-workstation runbook is the procedure authority; credential locations, delivery and storage stay in it.

## Routes

- **Public projects.** The bot account publishes from its verified fork. The fork push and the PR opening are separate steps with separate credentials, described below.
- **This repository.** Excluded from the bot route and its runbook. Its only route is the owner route on the host, [Publishing a result](fresh-guest.md#publishing-a-result).
- **Guests, persistent and disposable.** They must hold no publication credential; for the persistent guest, the owner [verifies that](operations.md#set-up-and-rollback). A guest hands reviewed work over as a checked bundle ([GitHub path](fresh-guest.md#github-path)).

## Credentials

Publication of a public project uses two distinct credentials, each for one job:

- **Push.** A fine-grained credential scoped to the bot account's verified fork of the target project. Its designated holder, on the owner's side and outside every guest, pushes the authorized head to that fork. It is never handed to the coordinator, including as part of the go/no-go.
- **Open.** A separate credential, kept only on the owner workstation, with which the owner opens the PR by hand. Neither step has a guest fallback.

Each credential stays with its holder: never in an image, a seed, a guest state directory, an environment file, a copied home directory, a handoff or an agent prompt.

## Scope

Targets are public projects owned by the Ducklab owner, each with a verified bot fork. The bot account is the PR author.

Private repositories, other owners' repositories, owner credentials, tags, merges, and new tokens or permissions stay outside the bot route.

## Checks

Each step follows the runbook and stops on any failure. The owner runs the workstation steps; Scotty, in the guest, prepares them and checks their output:

1. **Before the fork push.** A fresh, independent Reviewer approved the exact head commit `SHA`; the owner authorized publication of that exact `SHA` to this target; `BASE..SHA` passed the [attribution preflight](../engineering.md#owner-attribution); and the runbook's pre-push go/no-go passed on the owner workstation, including the push credential's Workflows permission when the change touches workflow files.
2. **Before the PR opens.** Revalidate on the owner workstation: the fork branch head still equals `SHA`, the repositories match the approved IDs, and the final PR title and body pass the attribution preflight.
3. **After publication.** GitHub cannot pin the head commit at creation, so Scotty reads the public PR back without credentials and confirms the bot author, base and head `SHA`, and the published commit identities.

A failed check stops publication, and Scotty reports to the owner. Merging stays with the owner and follows [`engineering.md`](../engineering.md).
