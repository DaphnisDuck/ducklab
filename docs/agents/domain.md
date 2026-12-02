# Domain docs

Ducklab is single-context: one glossary and one ADR directory, both at the repo root.

## Before exploring, read these

- **`GLOSSARY.md`**: the project's domain vocabulary.
- **`docs/adr/`**: the ADRs that touch the area you are about to work in.

Proceed silently when either is absent. The `/domain-modeling` skill (reached via `/grill-with-docs` and `/improve-codebase-architecture`) creates them lazily, when terms or decisions actually get resolved.

## Use the glossary's vocabulary

When your output names a domain concept (an issue title, a refactor proposal, a hypothesis, a test name), use the term as `GLOSSARY.md` defines it, and keep to the glossary's chosen term over its listed synonyms.

A concept missing from the glossary is a signal: either the language is invented (reconsider it) or there is a real gap (note it for `/domain-modeling`).

## Flag ADR conflicts

When your output contradicts an existing ADR, name the ADR explicitly and give the reason to reopen it, rather than overriding it silently.
