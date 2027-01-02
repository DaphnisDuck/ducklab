# Ducklab

Ducklab is an experimental setup for owner-directed software work with Claude and Codex agents. Agents run in isolated Debian guests. Independent review and human authorization gate every merge.

[`engineering.md`](engineering.md) is the authoritative Ducklab engineering policy.

[`docs/public-pr-publication.md`](docs/public-pr-publication.md) covers every push, PR, merge and release: the routes, the publication request that Scotty prepares and performs on the owner's decision, the credential boundaries, the checks, and the gates before any of it is active.

[`docs/attribution-preflight.md`](docs/attribution-preflight.md) lists the identity and privacy checks to run before anything leaves the host.

[`docs/lean-duck.md`](docs/lean-duck.md) is the normal workflow: the candidate record, verification plan, role briefs, review packet and measurement record.

[`docs/fresh-guest.md`](docs/fresh-guest.md) brings up a fresh, isolated Debian 13 guest from a verified clean image. Its [Compliance checklist](docs/fresh-guest.md#compliance-checklist) lists the preflight, during-execution and closeout checks for every assignment, including [Night Duck](docs/fresh-guest.md#night-duck).

[`docs/role-profiles.md`](docs/role-profiles.md) describes how the owner chooses the provider, model and effort for the Writer and the Reviewer, and the detached launch that uses them.

[`docs/operations.md`](docs/operations.md) covers [Guest administration](docs/operations.md#guest-administration) of the persistent guest, its accounts and their migration, running VMs, cleaning up workspaces across hosts, and [Guest housekeeping](docs/operations.md#guest-housekeeping): the health report, the parking check, worktree and cache maintenance, and health mail. Read it before you administer the guest, before you provision, start, back up, restore or retire a guest, and before you clean up at the end of an assignment or a release.

[`docs/scheduled-maintenance.md`](docs/scheduled-maintenance.md) covers the nightly guest updates: what runs when, how the owner installs, pauses and removes them, and how to recover a held guest.

[`docs/visibility-pilot.md`](docs/visibility-pilot.md) describes the opt-in, `ducklab`-only visibility pilot: bound Codex threads in Agent Output, a read-only JSON projection of the project's stores, the established Scotty and G-Dawg communication boundary, and installation. It also documents opt-in [exact-report access](docs/visibility-pilot.md#exact-report-access), which covers every canonical project.

[The ddnetmirror v1.0.1 methodology evaluation](docs/methodology-evaluations/2026-11-30-ddnetmirror-v1.0.1.md) is the initial baseline for comparing development cycles.

## Install on a guest

Install only from the canonical Ducklab checkout `~/ducklab`, and only once it holds the owner-approved landed policy: the `engineering.md` merged to `main` with the owner's approval. A candidate worktree or unmerged branch is never the source. Before the first installation, and again before every recopy or update, verify that baseline against two approved identities, `COMMIT` (the landed full commit SHA) and `POLICY_SHA256` (the SHA-256 of the landed `engineering.md`), both taken from the owner's approval and the integration evidence:

1. **Hosted `main`.** Through the existing authorized read-only GitHub path, confirm protected `main` on `DaphnisDuck/ducklab` is at `COMMIT`. Where the guest has no GitHub access, the owner runs this on the owner workstation; the guest gets no credential for it and receives that landed `main` through [Source handover](docs/fresh-guest.md#source-handover).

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

Once the [separate accounts](docs/operations.md#accounts) exist, do this in each of them in the same sitting, from that account's own `~/ducklab`: the Codex copy for `scotty`, the Claude copy for `writer` and `reviewer`.

When `engineering.md` changes, re-run the baseline check, then both steps, only after the owner approves and the change lands in `~/ducklab`; a credential-free guest takes it in through [Existing offline guest](docs/fresh-guest.md#existing-offline-guest).

### Updating policy and launcher together

When a landed change touches both `engineering.md` and `bin/ducklab-project`, install them in one sitting with no Writer or Reviewer running, so that briefs and Build & Test records follow the same rules. Each needs the owner's approval, and `COMMIT` must pass the baseline check above.

1. Keep what is installed now, and record the directory and its checksums in the deployment receipt:

   ```sh
   umask 077
   OLD=$(mktemp -d ~/.local/state/ducklab/replaced-XXXXXX)
   cp -p ~/.local/bin/ducklab-project ~/.claude/CLAUDE.md "$OLD/" && cp -p ~/.codex/AGENTS.md "$OLD/"
   sha256sum "$OLD"/*
   ```

   Once the separate accounts exist, do this in each of them, for the copies it has.

2. Install the launcher from `~/ducklab`, then the policy copies as above:

   ```sh
   install -m 0755 bin/ducklab-project ~/.local/bin/
   install -m 0644 bin/ducklab-role-profiles.json ~/.local/bin/
   cmp bin/ducklab-project ~/.local/bin/ducklab-project
   ```

   This brings every landed launcher change since the last install. Compare `$OLD/ducklab-project` with the new one first, and name the differences in the approval request.
3. Log `git status --short --branch` in `~/ducklab`. Done when its record shows `SOURCE start HEAD COMMIT clean`, a `TOOLCHAIN` line and `SOURCE end unchanged`, and every `cmp` is silent.

**Rollback** is also the owner's decision. Land the revert on `main` and repeat these steps from it. If the installed launcher can't wait for that, the owner can approve restoring the files in `$OLD` first; check them against the recorded checksums. Existing records stay valid either way, because the older launcher ignores the added lines.

## Agent settings

Codex: set at the top level of `~/.codex/config.toml` (above any table):

```toml
model_reasoning_effort = "medium"
```

In the adopted `scotty` account, the coordinator's launch is in [Sign-in](docs/operations.md#sign-in).

Claude: launch from a trusted, isolated assignment worktree:

```sh
claude --model claude-opus-5-6 --effort medium --setting-sources user,project
```

`claude-opus-5-6` at medium effort is the owner-authorized exact model for every Claude role. Use the full model name, not the `opus` alias, which follows the latest release. Never add `--fallback-model`: when the model is unavailable, stop and report it. Where [scheduled maintenance](docs/scheduled-maintenance.md) is installed, put `ducklab-project --project NAME guard --` in front, so that neither starts under the other. The launcher's Claude tab and the detached [Workflow](docs/fresh-guest.md#clean-guest-acceptance) command already pass both flags.

Set the same values as the user defaults, in `~/.claude/settings.json`, so that a launch without the flags still matches. Merge these keys into the existing file:

```json
{
  "model": "claude-opus-5-6",
  "effortLevel": "medium",
  "env": {
    "CLAUDE_CODE_SUBAGENT_MODEL": "claude-opus-5-6",
    "CLAUDE_CODE_SUBAGENT_MODEL_FORCE": "1",
    "CLAUDE_CODE_SUBAGENT_EFFORT": "medium"
  }
}
```

- **Subagents.** The three [environment variables](https://code.claude.com/docs/en/env-vars) hold every subagent to the same model and effort. `CLAUDE_CODE_SUBAGENT_MODEL` names the model, `CLAUDE_CODE_SUBAGENT_MODEL_FORCE=1` applies it even where a delegation or an agent definition names another, and `CLAUDE_CODE_SUBAGENT_EFFORT` sets the effort. The guest environment, the Claude tab and the detached command set them too. With Claude Code 2.1.355, a bounded probe on the development guest showed `claude-opus-5-6` for both the parent and an Explore subagent.
- **No overrides.** No role runs at a higher effort. Do not use `/model` or `/effort` to change a running session, name another model for a delegation, or set `ANTHROPIC_MODEL`, `CLAUDE_CODE_EFFORT_LEVEL` or `fallbackModel`. Any of these needs the owner's prior written exception.
- **What actually ran.** `--effort medium` sets the session's effort, but a `CLAUDE_CODE_EFFORT_LEVEL` variable takes precedence over the saved setting, so check that it is unset. The original transcript records the model of each response (`message.model`).
- **Existing guests.** Rerun `ducklab-guest-setup user` to add the variables to the guest environment. Until then `ducklab-guest-setup sanity` reports them missing, even where the user settings already have them.

Keep `--strict-mcp-config` and the existing proxy and default permission settings where they apply.

`--setting-sources user,project` loads the guest policy and the repository `AGENTS.md`, with no `CLAUDE.md` in the repository; verified live in project checkouts and in Ducklab. `--setting-sources user` alone loads the guest policy but not repository instructions, even with a `CLAUDE.md` import.

## Tests

`python3 -m unittest discover -s tests` exercises `bin/ducklab-agent-output` against synthetic transcripts in a throwaway `HOME`; it never reads real transcripts or touches live panes. The same command runs `tests/test_project_log.py`, which covers `ducklab-project log` in throwaway Git checkouts; [`docs/build-and-test.md`](docs/build-and-test.md) describes where logged commands run and their options. `tests/test_visibility_pilot.py` covers the visibility pilot with synthetic bindings, snapshots and stores. `tests/test_health.py` covers `ducklab-health` against a synthetic `/proc`, `tests/test_maintain.py` covers `ducklab-maintain` with fake `go` and `du` and real Git worktrees, `tests/test_health_mail.py` covers `ducklab-health-mail` with a fake `ssh` and a fake mail relay, `tests/test_guest_maintenance.py`, `test_maintenance_host.py`, `test_maintenance_check.py`, `test_backup_lease.py`, `test_launch_interlock.py`, `test_tools.py` and `test_maintenance_install.py` cover scheduled maintenance against a simulated guest, `tests/test_project_lifecycle.py` the Claude defaults and leftover processes, `tests/test_agent_output_polling.py` what each live-view poll opens, `tests/test_role_profiles.py` role profiles and the detached launch with a fake `systemd-run`, `systemctl` and `claude`, `tests/test_antigravity_stream.py` the Antigravity stream observer by synthetic replay, and `tests/test_antigravity_dispatch.py` the same observer through dispatch, enrollment and Agent Output.

## License

Ducklab's original material is licensed under the MIT terms in [`LICENSE`](LICENSE). Some agent-skill documents are adapted from third-party MIT-licensed material. [`NOTICE.md`](NOTICE.md) identifies them and reproduces the upstream license.
