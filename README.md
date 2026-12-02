# Ducklab

Ducklab is an experimental setup for owner-directed software work with Claude and Codex agents. Agents run in isolated Debian guests. Independent review and human authorization gate every merge.

[`engineering.md`](engineering.md) is the authoritative Ducklab engineering policy.

[`docs/public-pr-publication.md`](docs/public-pr-publication.md) describes how public-project PRs are authorized for publication.

[`docs/fresh-guest.md`](docs/fresh-guest.md) brings up a fresh, isolated Debian 13 guest from a verified clean image.

[The ddnetmirror v1.0.1 methodology evaluation](docs/methodology-evaluations/2026-11-30-ddnetmirror-v1.0.1.md) is the initial baseline for comparing development cycles.

## Install on a guest

From the root of this checkout, copy the policy verbatim into both agents' user-level instruction files. This replaces any existing content in those files.

```sh
mkdir -p ~/.codex ~/.claude
cp engineering.md ~/.codex/AGENTS.md
cp engineering.md ~/.claude/CLAUDE.md
```

Confirm both copies are exact (no output means they match):

```sh
cmp engineering.md ~/.codex/AGENTS.md
cmp engineering.md ~/.claude/CLAUDE.md
```

Re-run both steps whenever `engineering.md` changes.

## Agent settings

Codex: set at the top level of `~/.codex/config.toml` (above any table):

```toml
model_reasoning_effort = "medium"
```

Claude: launch from a trusted, isolated assignment worktree:

```sh
claude --effort medium --setting-sources user,project
```

Keep `--strict-mcp-config` and the existing proxy and default permission settings where they apply.

`--setting-sources user,project` loads the guest policy and the repository `AGENTS.md`, with no `CLAUDE.md` in the repository; verified live in project checkouts and in Ducklab. `--setting-sources user` alone loads the guest policy but not repository instructions, even with a `CLAUDE.md` import.

## Tests

`python3 -m unittest discover -s tests` exercises `bin/ducklab-agent-output` against synthetic transcripts in a throwaway `HOME`; it never reads real transcripts or touches live panes. The same command runs `tests/test_project_log.py`, which covers `ducklab-project log` in throwaway Git checkouts; [`docs/build-and-test.md`](docs/build-and-test.md) describes where logged commands run and their options.

## License

Ducklab's original material is licensed under the MIT terms in [`LICENSE`](LICENSE). Some agent-skill documents are adapted from third-party MIT-licensed material. [`NOTICE.md`](NOTICE.md) identifies them and reproduces the upstream license.
