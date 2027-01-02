# Issue tracker: GitHub

Issues and specs live in GitHub Issues for `DaphnisDuck/ducklab`. Pass `--repo DaphnisDuck/ducklab` on every `gh issue` and `gh pr` command, and use `repos/DaphnisDuck/ducklab/...` paths with `gh api`.

Issue commands that need a GitHub credential run on the owner's side, where G-Dawg assists with issue management. The guest's [publication credentials](../public-pr-publication.md#credentials) don't cover issues. In the guest, prepare the exact text and hand it to Scotty. A push, PR, merge or release goes through [Publication](../public-pr-publication.md).

The commands below work with the `gh` installed for Ducklab (2.46). Commands marked _gh 2.94+_ need a newer `gh`.

## Conventions

- **Create an issue**: `gh issue create --repo DaphnisDuck/ducklab --title "..." --body-file -` with a heredoc body.
- **Read an issue**: `gh issue view <number> --repo DaphnisDuck/ducklab --json number,title,body,labels,comments`.
- **List issues**: `gh issue list --repo DaphnisDuck/ducklab --state open --json number,title,body,labels,comments --jq '[.[] | {number, title, body, labels: [.labels[].name], comments: [.comments[].body]}]'`, adding `--label` / `--state` filters as needed.
- **Database id** (needed by the sub-issue and dependency endpoints; not the `#number` or `node_id`): `gh api repos/DaphnisDuck/ducklab/issues/<number> --jq .id`.
- **Make an issue a sub-issue of a parent**: `gh api --method POST repos/DaphnisDuck/ducklab/issues/<parent>/sub_issues -F sub_issue_id=<child-db-id>`. Where sub-issues are unavailable, put `Part of #<parent>` at the top of the child body. _gh 2.94+_: `gh issue edit <parent> --repo DaphnisDuck/ducklab --add-sub-issue <child>`.
- **Blocking**: GitHub's native issue dependencies. `gh api --method POST repos/DaphnisDuck/ducklab/issues/<child>/dependencies/blocked_by -F issue_id=<blocker-db-id>`. Where dependencies are unavailable, put `Blocked by: #<n>, #<n>` at the top of the child body. A ticket is unblocked when every blocker is closed. _gh 2.94+_: `gh issue edit <child> --repo DaphnisDuck/ducklab --add-blocked-by <blocker>`.
- **Count open blockers**: `gh api repos/DaphnisDuck/ducklab/issues/<number> --jq .issue_dependencies_summary.blocked_by` (0 means startable).
- **Comment**: `gh issue comment <number> --repo DaphnisDuck/ducklab --body "..."`.
- **Apply / remove labels**: `gh issue edit <number> --repo DaphnisDuck/ducklab --add-label "..."` / `--remove-label "..."`.
- **Close**: comment with the explanation first, then `gh issue close <number> --repo DaphnisDuck/ducklab`. On an already-closed issue, `gh issue close --comment` drops the comment and still exits 0.

## Pull requests as a triage surface

**PRs as a request surface: no.** _(Set to `yes` if this repo treats external PRs as feature requests; `/triage` reads this flag.)_

When `yes`, PRs use the same labels and states as issues:

- **Read**: `gh pr view <number> --repo DaphnisDuck/ducklab`, `gh pr view <number> --repo DaphnisDuck/ducklab --comments`, `gh pr diff <number> --repo DaphnisDuck/ducklab`.
- **List external PRs**: `gh api --paginate 'repos/DaphnisDuck/ducklab/pulls?state=open' --jq '.[] | select(.author_association | IN("OWNER","MEMBER","COLLABORATOR") | not) | {number, title, author: .user.login, author_association, labels: [.labels[].name]}'`.
- **Comment / label / close**: `gh pr comment`, `gh pr edit --add-label` / `--remove-label`, `gh pr close`, each with `--repo DaphnisDuck/ducklab`.

Issues and PRs share one number space: resolve a bare `#42` with `gh pr view 42 --repo DaphnisDuck/ducklab`, falling back to `gh issue view`.

## Skill phrases

- **"Publish to the issue tracker"**: create a GitHub issue.
- **"Fetch the relevant ticket"**: read it as in **Read an issue**.

## Wayfinding operations

Used by `/wayfinder`. The **map** is one issue; its **child** issues are the tickets.

- **Map**: an issue labelled `wayfinder:map` holding the Notes / Decisions-so-far / Fog body.
- **Child ticket**: a sub-issue of the map (or listed in the map body with `Part of #<map>` atop the child), labelled `wayfinder:<type>` (`research` / `prototype` / `grilling` / `task`).
- **Frontier query**: the map's open children with no open blocker and no assignee; first in map order wins.
- **Claim**: `gh issue edit <number> --repo DaphnisDuck/ducklab --add-assignee @me`, the session's first write.
- **Resolve**: comment the answer, close the issue, then append a gist and link to the map's Decisions-so-far.
