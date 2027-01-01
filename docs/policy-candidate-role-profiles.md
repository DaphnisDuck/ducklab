# Candidate policy revision: role profiles

**Inactive.** [`engineering.md`](../engineering.md) is unchanged and remains the policy. Landing this file activates nothing. To adopt it, the owner approves these replacements, they land in `engineering.md`, and that is installed as the [README](../README.md#install-on-a-guest) describes.

It removes the vendor requirement from the Writer and Reviewer roles. Responsibilities, independence, methodology, owner authority, merge controls and every other passage stay as they are.

## Roles

Current:

> - **Writer** (Claude) implements the scoped work and self-reviews it.
> - **Reviewer** (Claude) performs independent review.

Replacement:

> - **Writer** implements the scoped work and self-reviews it.
> - **Reviewer** performs independent review.
>
> The owner assigns the Writer's and the Reviewer's provider, model and effort through [role profiles](docs/role-profiles.md). Model selection is solely the owner's decision. No agent, quality assessment, benchmark or comparative evaluation may veto, delay or override it. Agents report technical integration limits, such as a launch, enrollment, permission or isolation that isn't supported, as facts for the owner. An unsupported selection is refused and reported, never replaced with another.

## Independent review

Current:

> runs in a fresh, separate top-level Claude Reviewer session that starts without the Writer conversation.

Replacement:

> runs in a fresh, separate top-level Reviewer session that starts without the Writer conversation, whichever providers the two roles use.

## Reasoning effort

Current:

> Every role runs at medium reasoning effort, set at launch by the Agent settings in `~/ducklab/README.md`. Another level needs the owner's explicit prior written exception (see [Exceptions](#exceptions)).

Replacement:

> The Writer and the Reviewer run at the effort in the owner's role profile, pinned when the assignment is first launched. Every other role runs at medium reasoning effort, set at launch by the Agent settings in `~/ducklab/README.md`. Another level needs the owner's explicit prior written exception (see [Exceptions](#exceptions)).

## Methodology

Current:

> or finding a prescribed Claude workflow unavailable,

Replacement:

> or finding a prescribed workflow unavailable with the selected provider,

## For the owner to decide at adoption

- Scotty stays described as Codex, because role profiles cover only the Writer and the Reviewer.
- The README's [Agent settings](../README.md#agent-settings) and the [Workflow](fresh-guest.md#clean-guest-acceptance) still call the baseline the exact model for every Claude role. Adoption should revise them in the same change.
- The prescribed skills are installed for Claude. Another provider needs a working equivalent before its first dispatch, or a written exception.
