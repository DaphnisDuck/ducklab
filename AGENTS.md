## Execution account

Project work in this repository runs as the unprivileged `ducklab` account. Scotty administers the persistent guest from a separate account: before any administrative step, or any `ducklab` command run from that account, read [Guest administration](docs/operations.md#guest-administration).

## Agent skills

### Issue tracker

Issues live in GitHub Issues for `DaphnisDuck/ducklab`. See `docs/agents/issue-tracker.md`.

### Triage labels

The five canonical triage labels, each string equal to its role name. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: one root `GLOSSARY.md` and `docs/adr/`. See `docs/agents/domain.md`.
