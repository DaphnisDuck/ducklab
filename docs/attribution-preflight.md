# Attribution preflight

Run this before any external publication. [Owner attribution](../engineering.md#owner-attribution) sets the identities, the privacy boundary, what may never be emitted, and when to stop for the owner.

## Check

Check what the publication introduces, as applicable:

- Introduced Git metadata: for each commit in `BASE..SHA`, the author and committer name and email, message title and body, and `Co-authored-by` and `Signed-off-by` trailers; for any new tag, the tagger and annotation text.
- The candidate tree: owner-authored copyright and license notices, manifest and listing metadata, docs, config examples, source comments, examples and fixtures.
- The final issue, PR and release copy, reports, screenshots and attached artifacts, including their visible, embedded and reconstructible metadata.

Compare each actual identity with the known legitimate actors: `DaphnisDuck` with the owner-approved email for owner actions, the agent's or bot's own identity, the platform's own generated committer, and known third-party contributors. Anything else fails. Check text and material for private identity and environment identifiers.

Scope is the introduced metadata and material; unrelated history and artifacts are not a new release blocker.

## Receipt

Record only a sanitized receipt:

- the object as a sanitized reference: commit, tag, or a path or URL with any identifying part, including one in a filename, replaced by a generic label
- the field
- the disposition: pass, fail or existing disclosure

Record the location of an existing disclosure in the same form.

Done when every applicable item has a receipt and, after publishing, the emitted identity has been read back from the published result.
