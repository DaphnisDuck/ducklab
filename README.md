# Ducklab

Ducklab is an experimental setup for owner-directed software work with Claude and Codex agents. Agents run in isolated Debian guests. Independent review and human authorization gate every merge.

[`engineering.md`](engineering.md) is the authoritative Ducklab engineering policy.

[`docs/public-pr-publication.md`](docs/public-pr-publication.md) describes how public-project PRs are authorized for publication.

[`docs/fresh-guest.md`](docs/fresh-guest.md) brings up a fresh, isolated Debian 13 guest from a verified clean image. Its [Compliance checklist](docs/fresh-guest.md#compliance-checklist) lists the preflight, during-execution and closeout checks for every assignment, including [Night Duck](docs/fresh-guest.md#night-duck).

[`docs/operations.md`](docs/operations.md) covers running VMs, cleaning up workspaces across hosts, and [Guest housekeeping](docs/operations.md#guest-housekeeping): the health report and the parking check. Read it before you provision, start, back up, restore or retire a guest, and before you clean up at the end of an assignment or a release.

[`docs/visibility-pilot.md`](docs/visibility-pilot.md) describes the opt-in, `ducklab`-only visibility pilot: bound Codex threads in Agent Output, a read-only JSON projection of the project's stores, the established Scotty and G-Dawg communication boundary, and installation.

[The ddnetmirror v1.0.1 methodology evaluation](docs/methodology-evaluations/2026-11-30-ddnetmirror-v1.0.1.md) is the initial baseline for comparing development cycles.

## Install on a guest

Install only from the canonical Ducklab checkout `~/ducklab`, and only once it holds the owner-approved landed policy: the `engineering.md` merged to `main` with the owner's approval. A candidate worktree or unmerged branch is never the source. Before the first installation, and again before every recopy or update, verify that baseline against two approved identities, `COMMIT` (the landed full commit SHA) and `POLICY_SHA256` (the SHA-256 of the landed `engineering.md`), both taken from the owner's approval and the integration evidence:

1. **Hosted `main`.** Through the existing authorized read-only GitHub path, confirm protected `main` on `DaphnisDuck/ducklab` is at `COMMIT`. Where the guest has no GitHub access, this runs on the coordinator host; the guest gets no credentials and receives that landed `main` through [Source handover](docs/fresh-guest.md#source-handover).

   ```sh
   gh api repos/DaphnisDuck/ducklab/branches/main --jq '"\(.protected) \(.commit.sha)"'   # true COMMIT
   ```

2. **Guest checkout.** Confirm `~/ducklab` is on `main` with a clean working tree, its `HEAD` is `COMMIT`, and its policy bytes hash to `POLICY_SHA256`. These are local reads; the guest fetches and authenticates nothing.

   ```sh
   git -C ~/ducklab status --short --branch   # one line: ## main, optionally with a tracking suffix (## main...origin/main)
   git -C ~/ducklab rev-parse HEAD            # COMMIT
   sha256sum ~/ducklab/engineering.md         # POLICY_SHA256
   ```

If any value differs, stop and report to the owner before copying.

From `~/ducklab`, copy the policy verbatim into both agents' user-level instruction files. This replaces any existing content in those files.

```sh
cd ~/ducklab
mkdir -p ~/.codex ~/.claude
cp engineering.md ~/.codex/AGENTS.md
cp engineering.md ~/.claude/CLAUDE.md
```

Confirm both copies are exact (no output means they match):

```sh
cmp engineering.md ~/.codex/AGENTS.md
cmp engineering.md ~/.claude/CLAUDE.md
```

When `engineering.md` changes, re-run the baseline check, then both steps, only after the owner approves and the change lands in `~/ducklab`; a credential-free guest takes it in through [Existing offline guest](docs/fresh-guest.md#existing-offline-guest).

## Agent settings

Codex: set at the top level of `~/.codex/config.toml` (above any table):

```toml
model_reasoning_effort = "medium"
```

Claude: launch from a trusted, isolated assignment worktree:

```sh
claude --model claude-opus-5-6 --effort medium --setting-sources user,project
```

`claude-opus-5-6` at medium effort is the owner-authorized exact model for every Claude role. Use the full model name, not the `opus` alias, which follows the latest release. Never add `--fallback-model`: when the model is unavailable, stop and report it. The launcher's Claude tab and the detached [Workflow](docs/fresh-guest.md#clean-guest-acceptance) command already pass both flags.

Where the pin stops:

- **Subagents.** `CLAUDE_CODE_SUBAGENT_MODEL=claude-opus-5-6`, set by the guest environment, the Claude tab and the detached command, is only a default. A model named in one delegation or in an agent definition can still replace it, so do not name another one. Its effect has not been verified live.
- **Inside a session.** `/model` and `/effort` change a running session, and Claude Code may have fallback behavior of its own. Confirm the model actually used from the session's original transcript (`message.model`).
- **Other settings.** An `ANTHROPIC_MODEL` or `CLAUDE_CODE_EFFORT_LEVEL` variable, or `model`, `effortLevel` or `fallbackModel` in a settings file, affects a launch that lacks the flags; the effort variable can override the flag too. An audit of the development guest on 2026-12-22 found none of these in the user, project and managed settings or the guest environment, and no managed settings file.
- **Existing guests.** A guest set up before this default lacks the subagent variable, and `ducklab-guest-setup sanity` reports it missing, until `ducklab-guest-setup user` runs again.

Keep `--strict-mcp-config` and the existing proxy and default permission settings where they apply.

`--setting-sources user,project` loads the guest policy and the repository `AGENTS.md`, with no `CLAUDE.md` in the repository; verified live in project checkouts and in Ducklab. `--setting-sources user` alone loads the guest policy but not repository instructions, even with a `CLAUDE.md` import.

## Tests

`python3 -m unittest discover -s tests` exercises `bin/ducklab-agent-output` against synthetic transcripts in a throwaway `HOME`; it never reads real transcripts or touches live panes. The same command runs `tests/test_project_log.py`, which covers `ducklab-project log` in throwaway Git checkouts; [`docs/build-and-test.md`](docs/build-and-test.md) describes where logged commands run and their options. `tests/test_visibility_pilot.py` covers the visibility pilot with synthetic bindings, snapshots and stores. `tests/test_health.py` covers `ducklab-health` against a synthetic `/proc`, `tests/test_project_lifecycle.py` the Claude defaults and leftover processes, and `tests/test_agent_output_polling.py` what each live-view poll opens.

## License

Ducklab's original material is licensed under the MIT terms in [`LICENSE`](LICENSE). Some agent-skill documents are adapted from third-party MIT-licensed material. [`NOTICE.md`](NOTICE.md) identifies them and reproduces the upstream license.
