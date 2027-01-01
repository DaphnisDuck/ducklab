# Permanent operations

How Ducklab administers its persistent guest and runs its virtual machines, and what agents keep or dispose of across hosts and projects. This guide covers the long-lived operation of guests. To bring up a new guest from a verified clean image, use [`fresh-guest.md`](fresh-guest.md). Its overlay, user networking and foreground proxy describe that bring-up path, not how the permanent guests run.

Keep live operational identifiers out of this repository: domain and host names, addresses, SSH aliases, storage and backup paths, and key locations. They belong in the owner's private **inventory**, which is the per-host operational record described below. Examples here use placeholders such as `VM` and `GEN`.

## Guest administration

How Scotty administers the persistent Ducklab guest from inside it, within the [administration boundary](../engineering.md#administration-boundary). Nothing here is in effect until the owner has approved and completed [Set-up](#set-up-and-rollback).

| Account | Who uses it | For |
| --- | --- | --- |
| Owner-admin | The owner | Interactive access and recovery. Scotty leaves this account, its keys and the recovery path as they are. |
| `SCOTTY` (the private inventory has the real name) | Scotty | Administration, with password-protected `sudo`, its own Codex login and no SSH login |
| `ducklab` | Writer, Reviewer, and every project command | All project work, without `sudo` |

### Sign-in

The owner opens each session from the workstation, over the existing authenticated SSH route:

```sh
ssh -t GUEST_ADMIN                                         # owner workstation
su --login SCOTTY                                          # guest, owner-admin account; asks for SCOTTY's password
codex --sandbox workspace-write --ask-for-approval on-request
```

Elevation has two gates, and the sandbox and approval prompts stay on:

- **Approval.** Commands inside the Codex sandbox can't gain privileges, so each `sudo` command comes to the owner as an approval request. Approve it once; don't save a standing rule for `sudo`.
- **Password.** Every elevation asks for it. Only the owner types it, and only at `sudo`'s own prompt. It never goes into a Codex message, a file, an environment variable or an askpass helper.

Whether the owner can answer that prompt from inside Codex is unproven. Until [Live acceptance](#live-acceptance) has shown it, Scotty proposes each elevated command, and the owner runs it in a second, plain `SCOTTY` shell and returns the output and exit status.

Elevate one command at a time. A root shell (`sudo -i`, `sudo -s`, `su`) is never opened.

**Nothing elevates unattended.** From `SCOTTY`, becoming `ducklab` also takes the owner's password, so dispatch, logged checks, enrollment and publishing Reports wait for the owner. Work already dispatched keeps running under `ducklab`'s user manager. Routine coordination and Night Duck therefore can't run unattended from this account; how they should is an [open owner decision](#open-owner-decisions).

Only where [scheduled maintenance](scheduled-maintenance.md) is installed: it doesn't see a session in this account and may restart the guest under it. Before a session that could run into its window, use its [`pause`](scheduled-maintenance.md#use), and `resume` afterwards.

### Working as `ducklab`

From `SCOTTY`, this runs one command in the `ducklab` account with its `PATH` and user manager, and returns the command's own exit status:

```sh
cd / && sudo -u ducklab env -i HOME=/home/ducklab USER=ducklab LOGNAME=ducklab SHELL=/bin/bash \
  TERM="$TERM" LANG=C.UTF-8 XDG_RUNTIME_DIR="/run/user/$(id -u ducklab)" \
  bash -lc 'cd WORKTREE && COMMAND'
```

`env -i` passes on only the variables named here, and the login shell adds `ducklab`'s own. Keep the single quotes, so that variables in `COMMAND` are expanded as `ducklab`. Don't use `sudo -i` for this: it escapes the command again, which loses variables and joins lines. To open an unprivileged `ducklab` shell, where every command in these guides works as written, end with `bash -l` instead. The owner's direct `ducklab` SSH session stays available and needs no `sudo`.

- **In this context:** role launches, `systemctl --user`, `journalctl --user`, Git and worktrees, briefs and packets, `ducklab-project` with its Reports and Build & Test records, and the parking check. Run as `SCOTTY` or root, they would use another home and user manager, or leave files that `ducklab` can't manage.
- **As root:** only system administration. Never run a file as root that `ducklab` can write, its checkout and `~/.local/bin` included. Root-owned Ducklab files come from the owner workstation's checkout of the approved commit, by the method of the [maintenance install](scheduled-maintenance.md#install).

### Handing work to the owner

The guest pushes nothing out. Scotty prepares the item in the `ducklab` account and names its path and SHA-256, and the owner pulls it over the existing `ducklab` SSH route:

- **Testers and artifacts:** copied with `scp` and matched against the SHA-256 before use.
- **Exact reports:** through [exact-report access](visibility-pilot.md#exact-report-access), whose commands the owner runs on the workstation. Its admission requirements are unchanged: a privacy screen of the exact published bytes, then `admit` with their digest. Publication alone admits nothing.
- **Commits to publish:** as a checked bundle, by the [owner route](fresh-guest.md#publishing-a-result) for this repository or the [bot route](public-pr-publication.md) for public projects.

### Target network access

**Adopted target, not in effect.** Today the guest is private: the owner reaches it through a jump route, and its egress is managed. Those paths stay in service, and nothing here authorizes a change to them.

The target is standard direct connectivity on the owner's LAN: standard addressing and DNS, direct owner SSH, and direct pulls of testers, artifacts and bundles. The owner's infrastructure policies are canonical for the network, addressing and SSH. The private inventory points to them and holds every deployment detail, including the address once one is assigned under those policies.

The gain is fewer moving parts between the owner and the guest, in daily use and in recovery. The cost is that a guest running agents loses the isolation its private network gives it, so equivalent isolation has to exist first. Until every gate below has passed, the current paths are the right choice.

1. **Approval.** The owner approves a separate proposal, as [Access, credentials and boundaries](#access-credentials-and-boundaries) requires.
2. **Isolation, before exposure.** Host and workload isolation is in place and tested. From the LAN, only the owner's SSH is reachable, and no project service is. From `ducklab`, management interfaces, the hypervisor, the workstation and other machines are unreachable, apart from the standard DNS service.
3. **SSH and accounts.** `sshd -T -C user=ACCOUNT,host=HOST,addr=SOURCE` shows the effective settings for each account: key-only, so password and keyboard-interactive login are both off. Configuration files alone don't prove it, since an earlier file wins. The only accounts admitted are owner-admin and `ducklab`, each with only the owner's expected keys; `SCOTTY` and root are refused. The firewall accepts SSH only from the owner's approved source, and a connection from another LAN machine fails. The LAN's own rules don't count as isolation.
4. **Credentials.** No role can read or use a LAN credential.
5. **Egress.** It stays controlled and default-deny, with the approved destinations only. A direct connection to anything else fails.
6. **Recovery.** The owner's independent recovery path and the rollback to the current paths have each been tested, not only configured.
7. **Cutover.** Direct SSH against the pinned host key, DNS, an artifact pull matched by SHA-256, and gates 2 to 5 pass on the new path, and again after a guest restart.

Only then may the owner approve retiring the old paths. Until that approval they stay working, as the rollback.

### Set-up and rollback

The owner approves set-up as its own step and runs it from the owner-admin account, in the same sitting as installing the landed policy, at a parked, safe idle point:

1. **Recovery gate.** Test the independent recovery path, and check what [Backup and recovery](#backup-and-recovery) has actually verified. Assume neither. If one is unverified, set-up waits, or the owner accepts that exact gap in writing.
2. **Publication credentials.** The owner checks that the guest holds none, in any account. If one is present, set-up stops and the owner decides what happens to it. This guidance hasn't inspected the guest and doesn't claim the result.
3. Create `SCOTTY` with its own password, which the owner sets and keeps, and a home directory of mode `0700`. Add it to the `sudo` group, whose Debian rule asks for the password, and give it no `NOPASSWD` rule. In a file under `/etc/sudoers.d/`, checked with `visudo -c`, set `Defaults:SCOTTY timestamp_timeout=0`, so that no elevation outlasts its command. Keep it out of SSH: no `authorized_keys`, and not in `sshd`'s `AllowUsers`.
4. Give the account the guest's proxy settings, and its own copy of the [verified Codex CLI](fresh-guest.md#vendor-artifacts), which `ducklab` can't write. Nothing updates this copy automatically.
5. In the account, set `model_reasoning_effort = "medium"` as in [Agent settings](../README.md#agent-settings), and install [Scotty's copies](#scottys-copies).
6. Sign in with `codex login --device-auth`. Copy no login or credential from another account.
7. Check that `sudo -l -U SCOTTY` shows no `NOPASSWD`, that `sudo -n true` fails in the account, that `sshd` refuses `SCOTTY` by key and by password, that the owner's existing SSH routes still work, that `sudo -l -U ducklab` allows nothing, and that `ducklab` can't read `SCOTTY`'s home.
8. Pass [Live acceptance](#live-acceptance).

To roll back, the owner ends the session, runs `codex logout` in the account, and, from the owner-admin account, removes it from the `sudo` group, removes its file under `/etc/sudoers.d/` and locks its password. Remove the account itself only after [Before removing anything](#before-removing-anything), because its home holds original Codex sessions. Policy rolls back [as usual](../README.md#updating-policy-and-launcher-together). The `ducklab` account, its work and the owner's access don't depend on `SCOTTY`.

### Scotty's copies

`SCOTTY` can't read `ducklab`'s home, so it gets its own copy of the landed policy and guides. The copy is root-owned and has no `.git`: read it, never edit it or use it as a checkout. It always comes from the owner workstation, at the approved `COMMIT`:

```sh
# owner workstation
git -C HOST_REPO archive --format=tar --prefix=ducklab/ COMMIT README.md AGENTS.md engineering.md docs > guide.tar
sha256sum guide.tar                                        # GUIDE_SHA256, for the deployment receipt
scp guide.tar GUEST_ADMIN:

# guest, owner-admin account, in an interactive shell
test "$(sha256sum guide.tar | cut -d' ' -f1)" = GUIDE_SHA256 &&
  sudo install -o root -g root -m 0644 guide.tar SCOTTY_HOME/guide.tar &&
  sudo tar -x -C SCOTTY_HOME -f SCOTTY_HOME/guide.tar

# guest, as SCOTTY
mkdir -p ~/.codex && install -m 0600 ~/ducklab/engineering.md ~/.codex/AGENTS.md
```

Check, as `SCOTTY`. The digests match the receipt, and the other commands print nothing:

```sh
sha256sum ~/guide.tar ~/.codex/AGENTS.md                   # GUIDE_SHA256, POLICY_SHA256
tar -d -C ~ -f ~/guide.tar
cmp ~/ducklab/engineering.md ~/.codex/AGENTS.md
```

The installed policy's [administration boundary](../engineering.md#administration-boundary) points Scotty to this copy. For an update, first move `~/ducklab`, `~/guide.tar` and `~/.codex/AGENTS.md` aside under names that carry the old commit. Rolling back moves them back.

### Live acceptance

At set-up, with the owner present and harmless commands only. Record each result. Codex elevation is accepted only if 1 to 5 all pass; otherwise the plain-shell procedure in [Sign-in](#sign-in) stays. Check 6 must pass either way, by whichever procedure is in use.

1. **Approval.** Scotty asks for `sudo id -u`. Nothing runs before the owner approves.
2. **Denial.** The owner refuses the same request. The command doesn't run, and Scotty reports the refusal without trying another way.
3. **Authenticated elevation.** The owner approves, and types the password at `sudo`'s own prompt inside Codex. The command prints `0`. With an empty or wrong password it fails, and doesn't hang.
4. **Nothing stays elevated.** Right afterwards, `sudo -n true` fails, and no root process or shell from the session is left.
5. **No secrets.** The owner reads the test turns on screen and in the session file. The password appears in neither.
6. **Execution account.** Through the [`ducklab` command](#working-as-ducklab), `COMMAND` sets and prints a variable, finds `ducklab-project`, reaches `systemctl --user`, prints `ducklab` for `id -un`, and ends with `exit 7`. All of it works, and the status is 7.

### Open owner decisions

Each is separate. Approving this guidance approves none of them.

- **Account.** Whether and when to set up `SCOTTY`.
- **Unattended elevation.** The owner's infrastructure security policy prohibits passwordless unrestricted `sudo`, so Scotty can't elevate unattended. Wanting that needs the owner's decision and a change to that policy first.
- **Unattended coordination.** Until the owner chooses, it waits for the owner. Either Scotty coordinates in a Codex session of the `ducklab` account, opened over the owner's `ducklab` SSH route, and uses `SCOTTY` for administration only; or a narrower `sudo` rule lets `SCOTTY` become only `ducklab` without a password. The first needs no new privilege and is recommended, but the [administration boundary](../engineering.md#administration-boundary) must then say so.
- **Publication credential.** What to do with one, if the owner's check finds it in the guest.
- **Owner-admin `sudo`.** [Fresh guest bring-up](fresh-guest.md) gives the owner-admin account passwordless unrestricted `sudo`. Where a persistent guest still has that, the owner decides how to bring it into line without losing recovery or an approved unattended command.
- **Network.** The [target](#target-network-access), and later the retirement of the old paths.

## VM lifecycle

Steps on a host or hypervisor are the owner's. Scotty supplies verified facts from inside the guest and can prepare the commands.

Use these rules on every host and hypervisor. The examples use libvirt. Each abbreviated `virsh` example assumes the system connection, `virsh -c qemu:///system`, which holds the persistent guests. Inventory records and storage checks, including `virsh list --all`, target that same connection. A disposable guest on another connection, such as `qemu:///session`, is recorded, checked and retired with its own explicit `-c URI`. On another hypervisor, use the matching native command.

### Classify before provisioning

Record every guest as one of two classes before you create it:

- **Persistent**: infrastructure that the owner or other work depends on across assignments. The owner decides when to create, change or retire a persistent guest. The owner keeps its inventory current, with guest facts from Scotty.
- **Disposable**: a test, rehearsal or scratch environment for one assignment or campaign. The assignment that creates it owns it until it is retired (see [Retirement](#retirement)). A disposable guest needs no approval beyond the assignment's own scope.

A guest's class changes only when the owner decides it should. Promoting a disposable guest to persistent means moving it onto persistent storage and recording it in the inventory first.

### Tooling and storage

- **Tooling.** Manage guests with the hypervisor's conventional tooling: define, start, stop, autostart, snapshot and undefine. Use the hypervisor's native lifecycle commands instead of custom scripts for these operations.
- **Persistent storage.** Keep a persistent guest's disks, firmware variables, seeds and definitions in the hypervisor's stable storage locations. Those locations are outside every agent workspace, worktree, handoff directory and dated working directory. Nothing a persistent guest needs at runtime may live where assignment cleanup could remove it.
- **Standalone disks.** A persistent guest uses a standalone portable disk with no backing file. Check this with `qemu-img info --backing-chain DISK`.
- **Overlays and dependencies.** Overlays and backing chains are normal for disposable guests. A persistent guest may depend on a base image, an overlay or another host resource only when the inventory records the dependency and the technical reason for it. Keep a recorded base image read-only, and keep it for as long as anything is backed by it.

### Access, credentials and boundaries

These boundaries are required for every persistent guest. The inventory records how each guest meets them.

- **Owner and agent access.** The owner has a separate administrative account for normal owner access. Agents work in a restricted account that has no administrative rights; on the persistent Ducklab guest, Scotty's [separate account](#guest-administration) is the one exception. The owner keeps a separate key-only recovery path.
- **Credentials.** Each guest gets credentials scoped to the work it does. Never copy owner credentials into a guest or an agent workspace. Keep private keys out of backup archives, and back them up in the owner's private credential backup.
- **Isolation and egress.** Every guest stays isolated from the owner workstation, and its egress stays restricted. The inventory records each guest's actual networking and security boundaries.

The inventory records each boundary check separately as configured or as verified end to end, with the date of the last end-to-end check. A boundary that is configured but not exercised end to end is reported as configured, not verified. The owner has accepted the current arrangements. To change networking, firewall, access or egress, make a separately authorized proposal that states the actual risk, benefits, costs and alternatives. The owner decides.

### Inventory and provisioning

For each persistent guest, the owner's private inventory records:

- Its class, its owner and why it exists.
- Its resources (vCPUs, memory, disk size) and its storage locations.
- Its dependencies: base images, firmware, seeds, network definitions and hooks, firewall policy, proxy or tunnel profiles.
- Its accounts and access paths, and its networking and security boundaries.
- Its startup and shutdown behavior.
- Its backup generations and the current verification status of its recovery.

The inventory also keeps the reproducible provisioning instructions and the configuration needed to rebuild the guest. That includes the exported domain definition (`virsh dumpxml --inactive VM`), network definitions and the host-side policy. Update the inventory in the same assignment that changes the guest, and record the verified result.

For disposable guests, the assignment evidence records the class, the location, any backing chain and the planned retirement.

### Startup and shutdown

Each persistent guest's autostart setting follows the owner's recorded disposition. Ducklab is a public service label. The private inventory maps it to its actual deployment identity, including the domain name, host and connection, and that identity takes the place of `VM` in the commands below.

| Guest | Disposition |
| --- | --- |
| Ducklab | Starts with its host. Autostart stays enabled. |

Check the setting with `virsh dominfo VM` (`Autostart:`). Changing a disposition requires the owner's decision. Disposable guests never autostart.

Shut guests down gracefully from inside the guest or with `virsh shutdown VM`. Use a forced stop only when a graceful shutdown has failed. Record any host service a guest needs after it starts, such as a package tunnel or proxy, in the inventory together with how that service is started.

This section supersedes the startup statements in Solid Duck Report `ba65f32cf530`: "both domains are manual-start", and the instruction to leave autostart disabled after a restore. That Report remains the historical receipt of the migration.

### Backup and recovery

A backup counts only once it has been verified.

1. Stop the guest gracefully, and confirm that `virsh domstate VM` reports `shut off`.
2. Copy the disk to a new private staging directory, and run `qemu-img check` on the copy. Copy only what recovery needs: the exported definition, any required seed or firmware variables, and the current host recovery configuration. Leave out private keys.
3. Write a checksum manifest. Transfer the staged files to a new incoming directory under the guest's backup root, then verify the manifest by reading back from the destination. Publish the incoming directory as generation `GEN` only after that verification passes.
4. Restart the guest according to its disposition.

To restore:

1. Verify the generation's manifest, restore it to a new private stage, and run `qemu-img check` there.
2. On a fresh host, first recreate the storage, the network definition, the hooks and the scoped firewall policy recorded in the inventory. Confirm device identities and isolation before you start the network.
3. Define the guest with `virsh define --validate`, keeping the original file ownership and access modes.
4. Start exactly one instance of the guest identity on the production network.
5. After the restored guest is verified, set autostart back to the guest's recorded disposition.

On an existing host, keep the current disk and definition in place while you stage a restore. Run restore rehearsals on an isolated network or with no network interface.

Recovery status: offline backup and checksum readback have been verified. A fresh-host restore rehearsal and a host reboot test have not been verified. Record them as verified only after each one actually passes.

### Retirement

- **Disposable guest.** The owning assignment retires the guest when its evidence is recorded, or hands it on explicitly in the handoff. Retiring it covers four things. First apply [Before removing anything](#before-removing-anything) to every item to be removed: the definition, firmware variables, disks, overlays, seeds, media and keys. Then stop and undefine the guest, including its firmware variables (`virsh undefine --nvram`), remove its overlays, seeds, media and per-guest keys, and close any port forwards and proxy configuration that the assignment opened. Keep the evidence that the assignment needs, and keep any item whose checks fail or are uncertain.
- **Persistent guest.** The owner decides whether and when to retire it. First take a final verified backup generation. Then update the inventory and remove the guest's dependencies only once nothing else references them.

### Workstation qualification

By default, qualify a workstation change directly on the registered workstation it targets. Follow the workstation policy that the project's `AGENTS.md` links to, and scale protection and acceptance to the risk of the change. Independent review of the exact head and the owner's merge authority apply as everywhere else. A disposable guest stays available to any assignment that needs one.

**History.** Ducknest was the persistent test guest for workstation changes. The owner manually decommissioned it, and its retirement is complete. Its last disposition here was "Starts on demand. Autostart stays disabled, and the owner starts it manually."

## Workspace retention

Keep what is unique or needed for recovery, and dispose of what can be reproduced. This applies to every project, every execution host and every agent workspace.

### Who and when

- **At assignment completion or parking**, run the [parking check](#parking-check).
- **At assignment completion**, each agent cleans up its own workspace as part of its handoff. Scotty confirms the cleanup at closeout. An interrupted or parked assignment keeps everything it needs to resume.
- **At release or milestone closure**, Scotty also checks the release worktrees, branches, payloads and test environments that the release left behind.
- **Periodically**, Scotty checks free space and growth in the guest (`df -h`, `du -sh`, `git worktree list`), and the owner checks each host (also `virsh list --all`). Good times are release closure, before a large batch or Night Duck queue, and whenever space runs low. Clean up whatever the check finds, under the same rules.

Routine disposal that is demonstrably safe is authorized by this policy and needs no further approval. It applies in two cases. The first is once the work an item supported has been integrated or deployed. The second is reproducible scratch owned by a completed assignment, at its closeout, even when that assignment integrated or deployed nothing. In both cases every check in [Before removing anything](#before-removing-anything) must pass. Uncertain or unique loss, and historical recovery assets, still need the owner's approval. Base retention on actual evidence and recovery needs, never on a fixed age limit for unique data. Report cleanup only when something was uncertain or escalated. Leave Build & Test logs and the launcher's own caches to [`build-and-test.md`](build-and-test.md).

### Before removing anything

Removal is demonstrably safe only when all three checks pass:

- **Ownership**: the item belongs to your assignment or to closed work, and no running session, unit or guest is using it.
- **References**: nothing else points at it. Check the following:
  - A worktree's exact head is in `main` or matches the head of a merged PR.
  - A branch's current exact tip is both integrated and preserved. Integrated: the tip is in `main`, or its whole change was checked against `main`; squashed content shows integration only and preserves none of the branch's commits. Preserved: every commit is reachable from `main` (`git merge-base --is-ancestor BRANCH main`) or from a durable ref kept for an independent reason, not the branch itself, another ref being retired, or a reflog. A merged PR alone proves neither, because the branch may carry later or unique commits. No other ref, worktree, open PR, workflow or receipt depends on the branch.
  - The disk is not a backing file for another image (`qemu-img info --backing-chain`) and is not referenced by any guest definition.
  - No handoff, Report or recovery record cites the item as the copy to keep.
- **Unique state**: removing it loses nothing. Check for all of these:
  - uncommitted changes (`git status --porcelain` is empty)
  - untracked files
  - stash entries
  - commits that exist nowhere else
  - active checkpoints
  - original session transcripts
  - evidence or recovery material that exists in only one copy

When any check is uncertain, or the deletion would be irreversible and might lose unique state, keep the item. Record where it is in sanitized form, and ask the owner. Use native removal: `git worktree remove` without `--force`, `git worktree prune`, `git branch -d` as a final native check (if it refuses, keep the ref and ask the owner), the toolchain's own cache commands (for example, `go clean -cache` and `apt-get clean`), and the hypervisor's own undefine and volume commands.

### What to keep and what to remove

| Item | Remove after the checks | Keep |
| --- | --- | --- |
| Worktrees | Clean, registered worktrees whose exact head is merged. | Unmerged, dirty, interrupted or unpublished work, and any worktree an active session uses. |
| Branches | Redundant merged local branch refs that pass the branch check. A hosted branch only where the assignment's existing authorization already covers that remote action; this guidance grants none. | Protected, default, release and active branches, and branches with unique, unmerged or newer commits, an open PR, a dependent ref, worktree or workflow, or a recovery role. |
| Build and dependency caches | Per-run and assignment-private caches, and cache copies inside handoffs. | Shared reusable caches that speed up later work. Trim them with native commands when space requires it. |
| Temporary VM disks and media | Disposable guests and their overlays, seeds, ISOs and staging copies, at retirement. | Base images that still back something, and any image a persistent guest needs. |
| Scratch and test environments | Throwaway directories, containers and test homes, once their results are recorded. | An environment needed to reproduce an open finding. |
| Incoming payloads | Staged payloads once either a verified successful import or validation, or an independently verified identical retained copy, shows they are no longer needed. For example, a Git bundle is disposable after its import checks pass. The bundle file and the imported Git objects do not need to be byte-identical. | Payloads whose provenance or use is uncertain. |
| Handoff artifacts | Duplicate copies of reproducible material, such as full environments, caches and rebuilt binaries. | The meaningful handoff itself, which should be compact evidence rather than a copied environment. |
| Generated fixtures, recordings and diagnostics | Regenerable artifacts once separate durable evidence for their run, finding, acceptance or review is recorded. The artifact is disposable output, not that evidence. Evidence is sufficient when it names the exact source (commit or artifact digest), the inputs and procedure that regenerate the output, and the meaningful result, as applicable. | Any artifact that itself carries unique evidence or has a recovery role, irreplaceable raw output, the only evidence of a result that cannot be reproduced, original sessions, review and acceptance evidence, and recovery assets. |
| Recovery assets | Superseded generations, overlays and staging copies, only with the owner's approval (see below). | Verified current backup generations, the inventory and recovery configuration, and every asset a recovery path still depends on. |

Always keep the following:

- everything needed to resume interrupted assignments
- unpublished commits and uncommitted or untracked work
- active checkpoints
- unique test, review and acceptance evidence
- Reports, meaningful handoffs and review packets
- required recovery assets
- credentials
- original agent session state

Removing a historical recovery generation, migration staging or retained base image is an owner decision. Present the item, what depends on it, and the verified replacement.

## Guest housekeeping

`ducklab-health` looks for the things that quietly use up a guest: leftover processes, open viewers, disk growth, large caches and old worktrees. It never stops a process or deletes anything; [`ducklab-maintain`](#removing-worktrees) holds the few actions that do. It names a process by PID, short name and working directory, never by its arguments or environment, which can hold credentials.

### Parking check

Work is parked only when nothing of it is still running. Run this for each finished or parked assignment, and for the whole project when no work continues in it:

```sh
ducklab-health park NAME --issue ISSUE --worktree WORKTREE   # one assignment; repeat for each worktree
ducklab-health park NAME                                     # the whole project
```

Exit 0 with `result=clear` means parked. Exit 1 means something is still running, and exit 2 means the check could not finish, which is not a pass. What blocks parking:

| Finding | Meaning | What to do |
| --- | --- | --- |
| `leftover` | A process that outlived its [logged command](build-and-test.md#processes-that-outlive-the-command) and is still running. | Confirm it belongs to your assignment, then stop that PID. |
| `run` | A [logged run](build-and-test.md#interrupted-and-unclosed-runs) with no recorded result. `state=active`: it is still going. `state=unclosed`: its launcher was killed, or could not identify what it left. | Wait for an active run. For an unclosed one, find what it left, then adjudicate it. |
| `process` | A process working inside the project's checkout or worktrees. | Finish or stop it if it is yours; otherwise ask its owner. |
| `viewer` | An open Agent Output view of the project. It keeps polling every enrolled session. | Close the pane, or press Ctrl+C in it. Transcripts and enrollments stay. |

`--issue` covers the runs and leftovers logged under that issue, and `--worktree` those started in that worktree plus every process working in it. Give both.

Idle interactive shells, Herdr itself and the launcher's other panes do not block. A shell running a script, `-c` or redirected input does, and so does any logged run. An open viewer does not block a single assignment, because other work may be using it.

Stop only processes you can identify as your assignment's own, by PID, with a plain `kill`. Never match by name: other projects run the same tools. Some things the check cannot see, and they need a person's judgment:

- A process that moved out of the project and was not started through `ducklab-project log`. The whole-project check lists it as `INFO orphan` once its parent has ended.
- What a killed launcher's command had started, beyond the command itself. Its unclosed run blocks until someone has looked.
- A loop typed at a prompt, or a script loaded with `source`, looks like an idle shell. The programs it starts are still seen while they run.
- Runs started by a launcher from before this check existed have no `open-runs/` file. Let them finish before relying on the check.

### Health report

`ducklab-health report` prints one line per finding. `WARN` marks something to look at:

- `disk`: at least 85% used, or at least 10 GiB of growth since the oldest sample in the last day
- `cache`: a directory of `~/.cache`, or a project's leftover per-run Go caches, of at least 20 GiB
- `orphan`: a process whose parent has ended, except known daemons and a service's own main process; if systemd cannot name that main process, it is listed too
- `busy`: a process at least an hour old that is still using 5% of a core

`viewer`, `cpu` and `worktrees` lines are context. `--json` prints the same findings as one JSON object per line.

The [optional timer](fresh-guest.md#agent-tooling) runs it hourly at idle priority. It writes only one small file, `~/.local/state/ducklab/health/samples.jsonl`, which holds two weeks of disk totals for the growth figure. Findings go to the user journal, with `WARN` lines at warning priority:

```sh
journalctl --user -u ducklab-health.service -p warning --since -1d
```

The journal stays in the guest; only the [health mail](#health-mail) summary, without names or paths, leaves it. The journal can be forwarded later through journald's own tools, but the lines contain project names and worktree paths, so forwarding them needs the owner's authorization.

### Worktree inventory

`ducklab-health worktrees [NAME...]` lists every linked worktree with a verdict. `keep` gives its reasons: `uncommitted`, `unmerged`, `in-use`, `locked` or `missing-directory`. `review` means only that the worktree is clean, unused and merged. It is a candidate for [Before removing anything](#before-removing-anything), which also covers what this command cannot see. [Removing worktrees](#removing-worktrees) checks more, including ignored files and references. A squash-merged branch shows as `unmerged`.

### Removing worktrees

`ducklab-maintain retention` turns the inventory into an exact plan and removes only what an approved plan names:

```sh
ducklab-maintain retention audit NAME --plan PLAN.json    # reads only; writes a new plan of up to 200 candidates
sha256sum PLAN.json                                       # after cutting every line a person wants kept
ducklab-maintain retention remove --plan PLAN.json --sha256 HEX --approval REFERENCE           # dry run
ducklab-maintain retention remove --plan PLAN.json --sha256 HEX --approval REFERENCE --apply
```

`audit` gives the first reason it found to keep each item. A candidate passed all of these checks:

- Its exact head is in `main` or `master`, local or `origin`, and isn't tagged.
- It has no uncommitted, untracked, ignored or hidden (`skip-worktree`, `assume-unchanged`) files, no Git operation in progress, and no commit that only its own reflog, `ORIG_HEAD` or `FETCH_HEAD` still reaches.
- Its own Git directory holds nothing beyond Git's ordinary files: no `config.worktree`, sparse checkout, submodule, private ref, drafted message or unknown entry.
- It isn't locked. No process works in it, has a file in it open, or names it. No unclosed logged run started in it, and no command in `~/.local/bin` links into it.
- Its directory name appears in no Report, Activity, pilot, recovery or rollout record, user unit, or project `release-evidence/` store, including the store's file names. The search reads through several layers of JSON, Markdown, URL and HTML escapes, terminal colors, and UTF-16. It compares words only, whatever stands between them, and errs towards keeping: `snake\_case`, `snake case` and `snake_case-r2` all keep `snake_case`. Its directory and branch names don't say candidate, release, approval, acceptance, evidence, backup or recovery.

If a record can't be read, is over 256 MiB, is escaped too deeply to decode, or is a link inside `release-evidence/`, every item is kept as `unsearched-record` and the audit prints a `retention-unsearched` warning.

`remove` repeats every check for each item right before acting on it, then uses `git worktree remove` without `--force`. Anything that changed is refused and the rest continues. A failed removal stops the run. Branches, tags, Reports, sessions and recovery material are never touched. The only other kind of item is a finished run's abandoned private Go cache under `projects/NAME/gocache/`. Each step is recorded in `~/.local/state/ducklab/maintenance/receipts.jsonl`. To undo a removal, run `git worktree add PATH BRANCH`; for a detached one, use the head from the receipt.

Some things need a person before approval, because the tool can't see them:

- **Provenance**: whether the assignment is closed, and whether someone means to resume a session there.
- **References elsewhere**: handoffs, issues, PRs and records outside this guest, copies of recovery trees, whose contents it doesn't read, and content that isn't readable text: archives, Git bundles, base64, a name broken up by other words, such as an HTML tag inside it, or a name that starts with two hex digits right after an encoded percent sign (`50%25cafe-work`), which reads as a doubly encoded character.
- **Last-moment writes**: a process that isn't in the worktree at the last check can still write there while Git removes it. Git refuses if it sees a changed or untracked file, but it deletes ignored files without asking. Make sure nothing outside Ducklab, such as a script or editor task, still writes to a worktree before you approve it.
- **The approval itself**: `--approval` records a Report ID or issue, but the tool can't confirm who approved it. Approve the digest, not just the list. If a Report lists the plan's items, it must also quote the plan's SHA-256, and its ID must be the `--approval` reference. Otherwise its mention keeps them.

To protect a worktree whatever happens, use Git's own `git worktree lock --reason WHY PATH`. Both commands start no further item after `--max-seconds` (default 600). An item `audit` didn't reach is kept.

The optional weekly timer, [installed separately](fresh-guest.md#agent-tooling), runs only `retention audit --totals`. It writes no plan, removes nothing, and leaves one line per project and a total in the user journal. It assesses items for at most four minutes and is stopped after ten. A growing candidate count is a prompt to run the steps above by hand; nothing else follows from it. To read it, or to stop it:

```sh
journalctl --user -u ducklab-retention.service -n 20 -o cat
systemctl --user disable --now ducklab-retention.timer
```

### Go build cache

Go's shared build cache has no size limit of its own. `ducklab-maintain gocache` measures it and says what is due:

| Size | What happens |
| --- | --- |
| Below 20 GiB | Nothing. |
| 20 GiB to exactly 30 GiB | Eligible, but only at a verified parking point: `ducklab-maintain gocache --apply --at-parking NAME`. |
| Above 30 GiB | Required. `--apply`, as the timer runs it, cleans as soon as Go is idle. |
| Above 40 GiB | Also a `gocache-limit` warning, even if it is cleaned at once. Find out what grows it. |

It runs `go clean -cache` on `~/.cache/go-build` and nothing else, and only after Go itself has confirmed that path as its cache. Modules, toolchains and the fuzz cache stay. It is deferred, never forced, in any of these cases:

- Any project has an active or [unclosed run](build-and-test.md#interrupted-and-unclosed-runs).
- Any Go build, test or test binary is running, however it was started.
- A logged run holds `~/.local/state/ducklab/gocache.lock`.
- The parking check of the project named by `--at-parking` is blocked.

Logged runs share that lock and never wait for each other. A run that starts during a clean waits for it to finish, at most about five minutes. A standalone `go` command doesn't take the lock: one started in the middle of a clean can fail, and then just needs repeating.

Don't run `gocache` through `ducklab-project log`, because it would defer to its own run. With `--apply`, each result goes to `~/.local/state/ducklab/maintenance/gocache.jsonl` (the newest 500) with its action, reason and sizes. Without `--apply` it only reports.

The warning and the result are printed before the record is written. If the record can't be written, for example on a full disk, a `gocache-record` warning names the error and the command exits 2. The journal, if it can still write, is then the only trace of that run. [Health mail](#health-mail) measures the cache itself, so it reports a cache that is over 40 GiB now with or without a record. For one that has since been cleaned it relies on the last day's records, so if that record was lost, no mail mentions the limit. Deferrals that couldn't be recorded don't count towards `go-cache-uncleaned` either.

The hourly timer is [installed separately](fresh-guest.md#agent-tooling). To stop it: `systemctl --user disable --now ducklab-maintain.timer`.

### Other caches

Leave the module cache (`go clean -modcache`) alone unless the owner agrees, because an offline guest may be unable to download it again. Other directories under `~/.cache` belong to the assignment that made them: check ownership, then remove that one directory. Never clear `~/.cache` as a whole. Prefer `--isolated-gocache` for one-off clean builds, since the launcher removes that cache itself.

### Scheduled maintenance

[`scheduled-maintenance.md`](scheduled-maintenance.md) covers the nightly Debian updates, the weekly tool discovery and activation, the restart, the lease shared with the workstation's backups, and recovery. "Guest maintenance is running" or "recovery hold" in a refused launch comes from there.

### Health mail

The guest can't send mail, and its egress stays that way. Instead, `ducklab-health-mail` on the owner workstation runs `ducklab-maintain summary` in the guest over the existing SSH alias. The summary is one JSON document of fixed condition names and whole numbers. The helper refuses anything else, and takes the message wording from its own list. No process, path, project, run or repository content is in the summary or the mail.

A condition is journalled at every check and mailed once, when it is new. It counts as new again only after a day's absence. If the relay refuses a message, the next check tries again. A healthy guest sends nothing, and neither does a maintenance run that succeeded, whatever it updated. A staged tool version that needs a decision is mailed once for each release. Three failed checks in a row are a condition too (`guest-unreachable`).

Install on the workstation, with the owner's approval, after the guest has the matching `ducklab-maintain`. `SENDMAIL` is the absolute path of the relay's sendmail-compatible command, which must accept `-i -t` and set the sender itself. The address goes only in this private file:

```sh
install -m 0755 bin/ducklab-health-mail ~/.local/bin/
install -d -m 0700 ~/.config/ducklab
(umask 077; cat > ~/.config/ducklab/health-mail.json) <<'JSON'
{"schema": "ducklab.health-mail.v1", "ssh_alias": "ducklab", "to": "OWNER_ADDRESS", "sendmail": "SENDMAIL"}
JSON
```

An optional `"ssh_config"` names a private ssh configuration to use instead of the account's and the system's, as in [scheduled maintenance](scheduled-maintenance.md#install).

Then verify real delivery once, by hand, before enabling anything. The first command sends one labelled test message through a transient unit, without contacting the guest. Exit 0 means only that the relay accepted it, so confirm that it arrived. The second runs one real check, which mails only if there is a condition:

```sh
systemd-run --user --wait --pipe --collect ~/.local/bin/ducklab-health-mail test
systemd-run --user --wait --pipe --collect ~/.local/bin/ducklab-health-mail check
```

Enable the hourly check, and read its results:

```sh
install -D -m 0644 -t ~/.config/systemd/user workstation/systemd/ducklab-health-mail.service workstation/systemd/ducklab-health-mail.timer
systemctl --user daemon-reload && systemctl --user enable --now ducklab-health-mail.timer
journalctl --user -u ducklab-health-mail.service -n 20 -o cat
```

To undo: `systemctl --user disable --now ducklab-health-mail.timer`, then remove the two units, the command, the settings file and `~/.local/state/ducklab/health-mail/`.
