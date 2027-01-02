## Execution accounts

Work in the account your session started in. Today that is `ducklab` for every role; separate `scotty`, `writer` and `reviewer` accounts are adopted but pending. Before any administrative step, any command run as another account, or any migration work, read [Guest administration](docs/operations.md#guest-administration).

## Publication

Only Scotty performs GitHub operations from the guest, on the owner's decision and once the owner has activated them; until then the owner runs them. The `writer`, `reviewer` and legacy `ducklab` accounts never hold a GitHub credential. Only `scotty` may, once the [first four gates](docs/public-pr-publication.md#deployment) have passed and the owner has delivered it. Before you prepare or run a push, PR, merge or release, for any project, or handle a publication credential, read [Publication](docs/public-pr-publication.md).

## Agent skills

### Issue tracker

Issues live in GitHub Issues for `DaphnisDuck/ducklab`. See `docs/agents/issue-tracker.md`.

### Triage labels

The five canonical triage labels, each string equal to its role name. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: one root `GLOSSARY.md` and `docs/adr/`. See `docs/agents/domain.md`.
