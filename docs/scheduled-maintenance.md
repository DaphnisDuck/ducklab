# Scheduled maintenance

Nightly Debian updates for the permanent guest, weekly tool updates, and a restart when one is needed and safe. The repository only provides the parts. Nothing runs until the owner [installs](#install) them.

## What happens

Every night at 04:00 America/Chicago, a system timer on the owner workstation:

1. Takes the **lease** that it shares with the backups. If a backup is running, or one was interrupted, or a named backup unit does not [use the lease](#recovery-image), or no recent recovery image of the guest is recorded, the night is deferred.
2. Starts one fixed, root-owned service in the guest over the existing owner-admin SSH alias, and waits for it. If Glow is still due this week, it first hands over a [verified new version](#tools), for at most 90 seconds, or tells the service that this week's check found none.
3. Restarts the guest if the guest says that is due and safe, reconnects the approved relay, and has the guest verify itself.
4. Runs the owner's mail helper once, whether or not anyone is logged in. It sends nothing after a normal night.

Before the mail, once the guest is settled and still under the lease, it copies new tool versions that wait for the owner into the guest's ordinary account, for at most ten minutes. That takes nothing from the window.

In the guest, the service:

| Stage | When | Needs left of the window |
| --- | --- | --- |
| Checks: pause, recovery image, window, Debian release, apt configuration and sources, dpkg, disk, all projects parked, guest healthy | every run | 20 min |
| Debian packages, kernels included | every run | 20 min, or 35 with a kernel or core library, checked again after the download |
| [Tools](#tools), approved or able to prove themselves | weekly | 10 min, plus the restart's 15 if one is due |
| Retention audit, which [only reads](operations.md#removing-worktrees) | weekly | 6 min, plus the restart's 15 if one is due |
| Restart | when a kernel or a core library changed | 15 min |

The window ends at 05:00 for the timer and for a [run by hand](#use) alike: no stage starts without its time, so none starts after it. Maintenance never stops a package transaction that is already running, whatever the time. The hourly health report and Go cache maintenance keep their own schedule.

**Weekly work waits for its turn.** Three things are due from Sunday on, each until a night has done it: the tools you approved, Glow, and the retention audit. A Sunday lost to a running backup, a busy guest, a long package transaction or an owed restart is made up on the next night with room, once. Packages always come first, so weekly work never costs a night its updates or restart. A tool that is in use, not handed over yet, or whose files are not the approved ones is tried again the next night; one that was tried and failed waits for the next Sunday. Glow is done only when a version was tried, when the workstation says that its check of this very week found no update, or when you [pinned](#tools) it. If discovery failed or didn't run on Sunday, Glow stays due, and a version found on Monday is activated in the next window, once. The audit is done only when it exits 0 and its own total says that nothing was left unassessed, unreadable or failed; what it printed is in the journal either way. Weeks follow the local date, so clock changes don't matter, and two missed Sundays are made up as one. The record is `weekly.json` in the guest's `/var/lib/ducklab-maintenance`; if it is lost, everything is due again. After more than three days of waiting you get a mail.

**Busy means deferred.** Any active or unclosed logged run, agent session, open Agent Output view, orphaned or unreadable process, or check that could not finish defers the night. Nothing is stopped to make room.

**A restart loses nothing.** Files in `/tmp`, `/dev/shm`, `/run/user` and any other memory-backed folder are gone after a restart. If one holds user files, or cannot be read, maintenance neither installs an update that needs a restart nor restarts. It checks once more just before the restart, with launches locked out. It never copies or deletes such a file, since it may be the only copy or a credential. `ducklab-maintenance volatile` lists the names. Whoever owns a file moves it to disk or removes it.

**An owed restart keeps development parked.** If an update needs a restart after all and that no longer fits, the recovery hold stays, with `restart-owed` as its reason, and you are told. The next night restarts first and installs nothing new. You can also restart the guest yourself, then `verify`.

**Packages.** Only Debian `trixie`, `trixie-updates` and `trixie-security`, signed with Debian's archive key, through Debian's own `apt-get`. Any other source, another installed release, or a changed apt policy stops the run until the owner looks. So does any setting or source option that weakens signatures, dates, TLS or dpkg, such as `trusted=yes`. Sources and policy are checked again once the package lists are fresh. Backports may stay configured, but a planned step from them, or a removal, stops the run as `apt-plan`. Old kernels stay. A configuration file you changed is kept, with the new one beside it as `.dpkg-dist`. There is no automatic downgrade: each receipt has the old and new versions, and the VM backup is the way back.

**Nothing slow is left for the transaction**, because it has no deadline. The download comes first and has one. Then every archive must match the SHA-256 in the signed package lists; apt itself only compares the size of one it already has. The plan is made again and must be the same, and the time left is checked last. Only then does `apt-get --no-download --no-remove` install from those files. It cannot fetch: with an archive missing it refuses. `unattended-upgrade` isn't used, because it reports success after a failed download and fetches again inside the transaction.

**A shutdown from outside is another matter.** If the guest is asked to shut down during a transaction, the service waits for it to end and starts nothing after it. systemd forces the shutdown after 30 minutes, and the hypervisor or a power loss can end the guest at once. Debian's `unattended-upgrades.service` coordinates only `unattended-upgrade` itself, so it doesn't help here. In each case the recovery hold stays, as for a [failed transaction](#a-failed-package-transaction).

**No AI.** Maintenance starts no agent session and uses no login. It runs `claude --version` and `codex --version`, and compares the saved model and effort with the approved ones.

## Interlocks

- **Launch lock**, `/var/lib/ducklab-maintenance/launch.lock` in the guest. `ducklab-project log`, the Claude tab and `ducklab-project guard` share it while they run; maintenance takes it alone. Opening the Herdr project checks it once.
- **Recovery hold**, `hold.json` beside it. It is written before the first change and removed only when the guest [verifies](#recovery). It survives a crash or a restart, and no managed launch starts while it exists.
- **Lease**, `/var/lib/ducklab-lease` on the workstation. Backups share it, maintenance holds it alone, and whichever comes second does not start. Each holder leaves a marker until it has ended properly, so a killed backup keeps maintenance out, and an unverified guest keeps guest backups out.

An agent started without `guard` in the `ducklab` account is still noticed as a running agent session. But nothing keeps it from starting in the middle of a run, so use `guard`. A session in another account isn't noticed at all: see Scotty's [sign-in](operations.md#sign-in).

## Recovery image

A free lease only says that no backup is running. Before anything changes, there must also be a record that the guest can be restored from an image no older than you allow, at most 192 hours. The record is one file, `/var/lib/ducklab-lease/recovery.json`, that only root writes. It comes from one of two places:

- **You.** `attest` records an image that you verified by hand. This is the default.
- **The backup itself**, only if you vouch for it. `/etc/ducklab-lease.json` names the one backup that covers the guest, by its exact command and the guest's libvirt UUID. With `"verified_command": true` there, success of that command under the lease records its start time. Without it, success proves nothing here.

Either record ends as soon as the backup that covers the guest starts again, since that run may replace the image it is about. That holds even if the run fails or `ducklab-lease.json` is damaged. So by default every new backup needs a new `attest`. Until then each night is deferred, Debian updates included, and you get a mail (`maintenance-attention`).

**The units must use the lease.** The record alone doesn't show that the next backup will stay out of the way. So `/etc/ducklab-lease.json` also lists the unit of the guest's backup and that of the workstation's own, and any other that takes the lease. Before every run, by timer, by hand or as a preflight, the lease asks systemd over D-Bus what it has loaded for each. `ExecStart` must be exactly the lease with the listed name, options and command, without an `ExecCondition`, `ExecStartPre` or `ExecStartPost` around it. The unit must not have changed on disk since, and must not be running without the lease. Otherwise nothing starts, and `status` names the unit under `units`. `ExecStop` and `ExecStopPost` are not judged: keep backup work out of them. The check knows only the listed units, so list every one that touches the guest. They must be system units, since only root can take the lease.

The guest compares the UUID with its own and checks the age again. A missing, old, future, damaged or foreign record, or another command or guest, means no maintenance. An unsettled earlier run is still verified, because guest backups wait for that.

**What the command must do.** Its exit status is the only thing maintenance sees. Set `verified_command` only if you have checked, in the command itself and in a complete run, that status 0 means that every step of the [backup procedure](operations.md#backup-and-recovery) succeeded: `qemu-img check` on the copy, the checksum manifest read back from the destination, and the generation published. A successful copy alone is not that. If it does less, or you can't show it, leave `verified_command` out and verify each image yourself:

1. In the published generation, `sha256sum -c MANIFEST` passes.
2. `qemu-img check DISK` on that copy finds no errors, and `qemu-img info --backing-chain DISK` shows no backing file.
3. The exported definition beside it has the UUID that `virsh -c qemu:///system domuuid VM` prints.
4. `sudo /usr/local/libexec/ducklab/ducklab-backup-lease attest 2026-12-20T05:30:00+00:00 GEN`, with the time the copy was started.

**Retention.** Your backup rotation stays as it is, with one rule: the generation behind the current record is not removed until a newer one is verified. That needs no extra copies beyond the current and the incoming one. Maintenance itself copies and deletes no image. A checked image is still not a [rehearsed restore](operations.md#backup-and-recovery).

## Install

By the owner, in this order. `COMMIT` is the approved landed commit, `GUEST_ADMIN` the owner-admin SSH alias, `GUEST` the alias of the guest's ordinary `ducklab` account, `OWNER` the workstation account. Do it at a parked, safe idle point. The real names go only into the private files below, never into this repository.

**Before you start**, these must exist already. Nothing here creates or widens them:

- Both SSH aliases work without a terminal and check the guest's host key against a `known_hosts` file. A route that needs a passphrase or a password prompt can't run at 04:00.
- `GUEST_ADMIN` may use `sudo` without a password for `/usr/local/libexec/ducklab/ducklab-maintenance`. The `ducklab` account has no `sudo` and never gets it. If your administrative account asks for a password, decide yourself, as a separate step on the guest's console, whether to allow that one root-owned program. The unattended run needs it; the rest of the installation can use your normal administrative session.
  If the account's `sudo` rule or an SSH forced command admits only named commands, this extended regular expression matches the whole remote command line of every unattended call, with single spaces and no quoting:

  ```text
  ^sudo -n /usr/local/libexec/ducklab/ducklab-maintenance (status|(reboot|verify) --run [0-9a-f]{12}|start (scheduled|manual|preflight) --run [0-9a-f]{12} --host-time [0-9]{1,12}( --recovery-target [0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12} --recovery-at [0-9]{1,12})?( --tool glow [0-9]{1,6}([.][0-9]{1,6}){1,3} [0-9a-f]{64}| --no-tool [0-9]{4}-[0-9]{2}-[0-9]{2})?)$
  ```
- The workstation has `gpg`, `git` and `tar`, and a backup that covers the guest.

1. **Ordinary parts.** In the guest as `ducklab`, from the updated `~/ducklab`; on the workstation, from the same commit. Take the workstation first: an older mail helper refuses a summary with the new conditions.

   ```sh
   install -m 0755 bin/ducklab-health-mail ~/.local/bin/                                     # workstation
   install -m 0755 bin/ducklab-project bin/ducklab-health bin/ducklab-maintain ~/.local/bin/ # guest
   ```

2. **Guest, as root.** The files come from the workstation's own checkout, not from the guest account's:

   ```sh
   git -C HOST_REPO archive COMMIT bin guest | ssh GUEST_ADMIN 'sudo sh -c "
     set -e; cd \$(mktemp -d /root/ducklab-maintenance.XXXXXXXX); pwd
     tar -x --no-same-owner; bin/ducklab-maintenance-install guest install"'
   ```

   Each time this uses a new private directory and prints its name. Nothing else needs it afterwards. Nothing has changed yet: the service has no timer, and Debian's own updates still run.

3. **Workstation, as root**, from the same commit:

   ```sh
   git -C HOST_REPO archive COMMIT bin workstation | sudo sh -c '
     set -e; cd "$(mktemp -d /root/ducklab-maintenance.XXXXXXXX)"; pwd
     tar -x --no-same-owner; bin/ducklab-maintenance-install workstation install'
   ```

4. **Private settings**, as `OWNER`. The two relay commands are yours: one that makes sure the approved relay is up, and one that reconnects it after a restart. Each is a list of arguments, or `[]` if the relay does that by itself. They run without a terminal, possibly while you are logged out. If `ssh` can't read the account's or the system's configuration in that context, for example because of an include, add `"ssh_config": "/ABSOLUTE/PATH"`: every helper then passes that file to `ssh -F`, which reads nothing else. It must be your own regular file that nobody else can write, and it must keep the same key, `UserKnownHostsFile` and strict host key checking for both aliases. The [health mail](operations.md#health-mail) settings take the same field.

   ```sh
   install -d -m 0700 ~/.config/ducklab
   (umask 077; cat > ~/.config/ducklab/maintenance.json) <<'JSON'
   {"schema": "ducklab.maintenance-host.v1", "admin_alias": "GUEST_ADMIN", "guest_alias": "GUEST",
    "relay_ensure": ["COMMAND", "ARGUMENT"], "relay_restart": ["COMMAND", "ARGUMENT"]}
   JSON
   ```

5. **Backups.** `ducklab-maintenance-setup draft` prints both files of this step from what systemd has loaded for your units now, and changes nothing. It refuses a unit that can't run under the lease as it is, and says why. Read the result, then install the parts yourself (`systemctl edit UNIT`, `sudoedit /etc/ducklab-lease.json`, `systemctl daemon-reload`). Name first the backup that stops or copies the guest, then the workstation's own and any other. Drafting again afterwards prints the same.

   ```sh
   systemctl list-timers --all                 # find the backup units
   virsh -c qemu:///system domuuid VM          # the guest's UUID
   /usr/local/libexec/ducklab/ducklab-maintenance-setup draft --guest-unit UNIT.service --target UUID HOST_UNIT.service
   ```

   What the files mean: every backup that stops or copies the guest takes the lease, through a drop-in for its own unit. `COMMAND` is that unit's present `ExecStart`, unchanged. Its schedule and timeout stay as they are, so choose a `--wait` that fits inside the timeout, with room for the copy itself. After that wait the backup exits 75 without having started.

   ```ini
   # systemctl edit UNIT
   [Service]
   ExecStart=
   ExecStart=/usr/local/libexec/ducklab/ducklab-backup-lease backup vm --wait 5400 -- COMMAND
   ```

   Use another name for each backup. One that neither stops nor copies the guest, such as the workstation's own, adds `--not-guest`: it waits for a live run, but an unresolved one doesn't hold it up. A backup of unrelated data needs nothing.

   The lease refuses `--not-guest`, with exit 75 and before anything runs, for the backup that covers the guest and for its exact command under any other name. It also refuses it whenever `/etc/ducklab-lease.json` is missing, damaged or not root's own, because then nothing says which backup that is. So install that file before the drop-ins take effect, or the workstation's own backup doesn't start. No second unit may have the guest's command; `draft` and the lease both refuse that. They compare commands word by word and can't see that another script copies the same guest: never give such a unit `--not-guest`.

   Then describe them, as root with mode 0644, in `/etc/ducklab-lease.json`. `backup` is the one that covers the guest, `command` is `COMMAND` as a list of arguments, exactly as in the drop-in, and `target` what `virsh -c qemu:///system domuuid VM` prints. See [Recovery image](#recovery-image) for what the command must guarantee. Then `attest` a verified image; only with `verified_command` does the backup's next success do that by itself. The draft leaves the field out.

   ```json
   {"schema": "ducklab.recovery.v1", "backup": "vm", "target": "UUID", "max_age_hours": 180,
    "command": ["COMMAND", "ARGUMENT"],
    "units": {"UNIT.service": ["vm", "--wait", "5400", "--", "COMMAND", "ARGUMENT"],
              "HOST_UNIT.service": ["host", "--not-guest", "--", "HOST_COMMAND"]}}
   ```

   `units` has every unit that takes the lease, at least the guest's backup and the workstation's own, each with all that follows `ducklab-backup-lease backup` in its drop-in. `ducklab-backup-lease status` then says `ok` for both `recovery` and `units`, or why not.

6. **Prerequisite check**, in the context that counts. A check from your terminal proves little: it can use your agent, your unlocked keyring and your session's environment. A transient system unit has none of them. This one runs as `OWNER`, with your `maintenance.json` and the restrictions of the discovery service:

   ```sh
   sudo systemd-run --wait --pipe --collect -p User=OWNER -p NoNewPrivileges=yes -p PrivateTmp=yes -p UMask=0077 \
     /usr/bin/python3 -I /usr/local/libexec/ducklab/ducklab-maintenance-setup check </dev/null; echo "exit $?"
   ```

   It prints one line for each prerequisite and exits 0 only if all hold: host key checking on both routes, both SSH routes themselves, no `sudo` for the ordinary account, the loaded backup units, the recovery image, nothing interrupted, and the programs that tool discovery needs. Both routes are taken exactly as maintenance takes them, `ssh_config` included. Its `sudo` test leaves one refused attempt in the guest's log.

   If a route fails here but works in your terminal, stop: maintenance stays inert until that route works unattended. The usual causes are a key that needs your agent, or an include that the service can't read; for the second, see `ssh_config` in step 4. Never answer it by relaxing host key checking.

7. **Notification with nobody logged in.** After each run the unit itself runs `ducklab-health-mail check` as `OWNER`, with the same private settings, so it needs no login session. Prove that the relay command works that way. This sends one test message, so check that it arrives:

   ```sh
   sudo systemd-run --wait --pipe -p User=OWNER /home/OWNER/.local/bin/ducklab-health-mail test
   ```

   If it only works while you are logged in, for example because it needs your keyring, or if a relay command from step 4 is a user unit, maintenance needs your user manager to be always up: `sudo loginctl enable-linger OWNER`. That is your decision. It also keeps the hourly health check running, which retries a message that the relay refused. Without lingering, a refused message is retried only at your next login or after the next night. Don't go on until one of the two works.

8. **First discovery**, by hand and before its timer. This is the real unit, as `OWNER` without privileges. It asks the vendors, and downloads and verifies what is newer into `~/.cache/ducklab/tool-stage` on the workstation. It installs and activates nothing, copies nothing to the guest, and has nothing to do with Debian's packages. The command returns when it has finished, after two hours at the latest:

   ```sh
   sudo systemctl start ducklab-tool-stage@OWNER.service; echo "exit $?"
   systemctl show -p Result -p ExecMainStatus ducklab-tool-stage@OWNER.service    # success and 0
   sudo journalctl -u ducklab-tool-stage@OWNER.service -o cat -n 20               # one line for each tool
   /usr/local/libexec/ducklab/ducklab-tool-stage show                             # as OWNER: what is staged
   ```

   Each tool must say `current` or `staged`. `failed` names the reason; `guest-unknown` means that the guest's ordinary route didn't answer from the service. Solve that, and start it again: only what failed is asked again. Then enable this timer alone. It still changes nothing in the guest:

   ```sh
   sudo systemctl enable --now ducklab-tool-stage@OWNER.timer
   ```

9. **Preflight.** At any hour, with the guest parked. A transient system unit runs what the timer's unit runs, with `preflight` in place of `scheduled`: root takes the real lease and starts the host program as `OWNER`. It makes every check, including the not yet active apt policy, but changes nothing and doesn't touch Debian's own updates. It must exit 0:

   ```sh
   sudo systemd-run --wait --pipe --collect /usr/local/libexec/ducklab/ducklab-backup-lease maintenance -- \
     runuser -u OWNER -- /usr/bin/python3 -I /usr/local/libexec/ducklab/ducklab-maintenance-host preflight </dev/null; echo "exit $?"
   ```

   The same command without `systemd-run` proves less: it would inherit your session.

   `launcher` means that `~/.local/bin/ducklab-project` is not byte for byte the one on a clean canonical `main`, or that it starts commands while maintenance holds the launch lock. Repeat step 1 from the landed commit. Every later run checks this too, so install the launcher whenever it changes on `main`.

10. **Activate** the package maintenance, within a day of that preflight. Only this step lets anything change the guest. The timer comes first: until the policy file is active, a night is refused as `apt-policy`, and Debian's own updates still run. The second command hands over, and refuses without a recent preflight. The third ends the separate weekly retention audit, which is now part of the weekly work. Until the second command has succeeded, Debian's own updates keep running.

   ```sh
   sudo systemctl enable --now ducklab-maintenance@OWNER.timer
   ssh GUEST_ADMIN 'sudo /usr/local/libexec/ducklab/ducklab-maintenance-install guest activate'
   ssh GUEST 'systemctl --user disable --now ducklab-retention.timer'
   systemctl list-timers ducklab-maintenance@OWNER.timer
   ```

   Read the first night's result in the morning: `journalctl -u ducklab-maintenance@OWNER.service -o cat`.

## Use

```sh
sudo systemctl start ducklab-maintenance-now@OWNER.service                      # workstation: a run now
ssh GUEST_ADMIN 'sudo /usr/local/libexec/ducklab/ducklab-maintenance pause 48'  # defer every run for 48 hours (up to 720)
ssh GUEST_ADMIN 'sudo /usr/local/libexec/ducklab/ducklab-maintenance resume'
ssh GUEST_ADMIN 'sudo /usr/local/libexec/ducklab/ducklab-maintenance status'
ssh GUEST_ADMIN 'sudo /usr/local/libexec/ducklab/ducklab-maintenance volatile'  # files a restart would lose
/usr/local/libexec/ducklab/ducklab-backup-lease status                          # workstation
```

A run by hand is the timer's run without the timer: the same lease, checks and window. Started at any other hour, it changes nothing. It only verifies a guest that an earlier run left unsettled, and reports `outside-window` in the guest's `status`, where `weekly_due` also names the weekly work still to do.

In the guest, `journalctl -u ducklab-maintenance` has the package output, and `/var/lib/ducklab-maintenance/receipts.jsonl` the last 400 results with versions.

**Mail** comes from the existing [health mail](operations.md#health-mail). It reports only what needs you: a failure or something left over, a recovery hold older than an hour, three deferrals in a row, weekly work that waits for more than three days, a missing recovery image, a blocked lease, three days without any run, a new tool version that waits for your decision, and tool vendors that couldn't be checked for three days. Each is mailed once while it lasts; a tool candidate once for each release. Updates, restarts and healthy nights send nothing: they are in the receipts and journals. `ducklab-health-mail test` is the only message without a problem behind it, and only you can start it. A paused guest keeps being counted as deferred.

## Recovery

The guest verifies when all of this holds:

- dpkg is consistent, no package was removed, and no unit failed that worked before.
- After a restart, it is a new boot on the newest installed kernel.
- SSH, the `ducklab` user manager, linger and the same `ducklab-*` timers are active.
- The relay reaches Debian's host. It is the proxy that apt's own configuration names for that host, and must be a plain HTTP one on the loopback address.
- The installed `ducklab-project` is the reviewed one and honours the launch lock.
- No tool switch is half done: `ducklab-tools recover` succeeded.
- Each project's Git history is complete, and its commits, refs, stashes, worktree list and uncommitted work are what they were.
- Both policy files match a clean canonical `main`, and the saved model and effort are the approved ones.
- `claude` and `codex` start.

If a run was interrupted or did not verify, the next one tries this first and changes nothing until it passes. To resolve it sooner:

1. `... ducklab-maintenance status` names what is wrong under `problems`. Repair that. For `transaction-failed` or `dpkg-interrupted`, see [below](#a-failed-package-transaction). For `tools-recovery`, run `ducklab-tools recover` as `ducklab` to see why (path under [Tools](#tools)).
2. `... ducklab-maintenance verify`. It removes the hold only if everything passes.
3. If only your own later work differs (`project-changed`, `timers-changed` or a `package-removed` you made), review it and use `verify --accept`. Every other check still applies.
4. For `restart-owed`, wait for the next night, or restart the guest yourself at a parked point after looking at `volatile`, reconnect the relay, and use `verify`.
5. `sudo systemctl start ducklab-maintenance-now@OWNER.service` on the workstation, at any hour. It lifts the block on guest backups once the guest itself has confirmed that the run ended and no hold is open. A run that cannot reach the guest, is refused or has unusable settings leaves the block, and so the recorded recovery image, as it was. Afterwards `ducklab-backup-lease status` no longer lists `maintenance` under `interrupted`.

### A failed package transaction

If apt reported an error, or was cut off, the run ends there: no tools, no audit, no restart, and no new package run on later nights. `transaction-failed` stays even when dpkg and every other check pass, because only the owner can judge what the failure left behind. Guest backups stay blocked too, so the recovery image from before the transaction is kept. You are told by mail.

As root in the guest:

1. Read what happened: `journalctl -u ducklab-maintenance`, `/var/log/apt/term.log`, and the versions that did change in the last line of `/var/lib/ducklab-maintenance/receipts.jsonl`.
2. Finish what was started: `dpkg --configure -a`. If `apt-get check` still complains, look at `apt-get -s -f install` first, and only then run it without `-s`.
3. `/usr/local/libexec/ducklab/ducklab-maintenance verify --repaired`. This says that you have dealt with the transaction. Every other check still applies, and an owed restart becomes `restart-owed`.
4. On the workstation, start a run by hand as in step 5 above, so that guest backups can go on.

If it cannot be repaired, restore the recovery image. That is a decision of its own: work since the image is lost.

### A tool that does not verify

If a newly activated tool works badly enough to keep the hold, `rollback` refuses, since the hold is open. Put the earlier version back yourself. These are the `ducklab` account's own files, so no step here needs root, except the one that edits the manifest.

1. As `ducklab`, from a plain shell with no agent, Herdr or logged run open, check that nothing is half done. This must exit 0: `/usr/bin/python3 -I /usr/local/libexec/ducklab/ducklab-tools recover`.
2. In `~/.local/state/ducklab/tools`, `NAME.json` has the SHA-256 of each file that was replaced, under `had`, and `previous/NAME/` has the files. Compare them with `sha256sum`. If there is no such record, or one differs, don't use them: [stage the vendor's files](fresh-guest.md#vendor-artifacts) of the earlier version again instead.
3. Set the new version aside and copy the earlier one back. The kept copy stays:

   ```sh
   set -eu; name=NAME
   cd ~/.local/state/ducklab/tools; test ! -e pending.json
   aside=$(mktemp -d ~/tool-set-aside.XXXXXXXX)
   for entry in $(jq -r '.entries[]' $name.json); do mv ~/.local/bin/$entry "$aside"/; done
   cp -a previous/$name/. ~/.local/bin/
   ```

4. Compare the files in `~/.local/bin` with the same digests, and check that `NAME --version` names the earlier version.
5. As root in the guest, take the tool out of `/etc/ducklab-maintenance/tools.json`, or the next weekly run activates it again. If it was Glow, put the earlier version there instead, as under [Tools](#tools). Then run `/usr/local/libexec/ducklab/ducklab-maintenance verify`. Every check applies as usual.
6. On the workstation, start a run by hand as in step 5 of [Recovery](#recovery).

### An interrupted backup

An interrupted backup is lifted by its own next good run. Or, once you have checked what it left, including that the guest is up: `sudo /usr/local/libexec/ducklab/ducklab-backup-lease clear NAME 'what you found'`.

## Tools

New versions are found, downloaded and verified without you. What happens next depends on whether a machine can judge the result.

**Discovery**, on the workstation. At 00:30 America/Chicago `ducklab-tool-stage discover` asks each vendor once a week for its stable version, as the ordinary workstation account, with no login and no AI. A vendor that couldn't be reached is asked again the next night. The guest is only asked which versions it has; if it is down for a backup, the last answer counts. A newer version is downloaded and checked, and everything else is refused:

| Tool | Source | Checked against |
| --- | --- | --- |
| Claude Code | `downloads.claude.ai`, `stable` | The manifest's SHA-256, after `gpg` has verified the manifest with the [published release key](https://code.claude.com/docs/en/setup), pinned by fingerprint. `stable` can be older than the installed version; that is never a candidate. |
| Codex | `openai/codex` releases, both `x86_64-unknown-linux-musl` archives | The SHA-256 that GitHub lists for each. Both must be of the same version. |
| Herdr | `herdrdev/herdr` releases | The SHA-256 that GitHub lists. |
| Glow | `charmbracelet/glow` releases | The SHA-256 that GitHub lists. |
| Go | `go.dev/dl` | The SHA-256 in Go's release list. The archive stays packed. |
| Engineering skills | `mattpocock/skills` releases | Git's own object IDs. The release has no files and its tag can move, so the tag must be the object that GitHub's API names. Staged are that commit's tree and its difference from each installed commit. The same version from another commit than the installed one is staged too, not called current. |

Files that were changed here since are staged again the next night. Only HTTPS to the vendors' own hosts is followed. Sizes, times and unpacked sizes are limited, and an archive with a link, a special file, a path outside itself or a name twice is refused as a whole. One version of each tool is kept in `~/.cache/ducklab/tool-stage`, and nothing is downloaded with less than 4 GiB free. The catalog and the last 400 results are in `~/.local/state/ducklab/tool-stage`. The guest's own egress is unchanged.

```sh
/usr/local/libexec/ducklab/ducklab-tool-stage show        # what is staged, every digest, and what each still needs
/usr/local/libexec/ducklab/ducklab-tool-stage push NAME   # copy a version to the guest now, or the skills' difference
```

| Tool | What it still needs |
| --- | --- |
| Glow | Nobody. The next night on which it is due activates it if it names its version and renders a fixed text, before and after the switch. |
| Claude Code, Codex | Your entry in `tools.json`, with `acceptance` naming the authorized check of that version with its login, model and effort. Starting proves none of that. |
| Herdr | The same, with `acceptance` naming a managed-pane smoke test. Its version alone says nothing about panes and layout. |
| Go | A reviewed change. The version is pinned in projects and in `ducklab-project`; nothing here changes a pin. |
| Engineering skills | Your review of the difference. They change how agents work, so they are never activated here. Read `changes-from-*.patch` as text and don't let an agent follow it. If the source no longer has an installed commit, a `no-changes-from-*.txt` says so and you compare `source.tar` with the installed files. The installed commit stays pinned either way, and you are asked once for each commit. |

**You never copy files.** Claude Code, Codex, Herdr and Go are copied into the guest's `~/incoming/ducklab-tools/NAME-VERSION/` after the night's run, and only then does the mail ask you about them. What you try there is what you approve. The guest gives the files a name only when every one has arrived and agrees with its digest, so a copy that was cut short leaves nothing and is simply repeated. A folder of that name that is already there is never changed: with the same files it counts as delivered, otherwise each attempt is recorded as `collision`, and you are told after three days. Move your folder aside, and the next night copies again. The guest needs 4 GiB free beyond the files, and keeps the two latest versions of each tool; of earlier ones only files that still are what was copied are removed. Comparing, copying, removing and activating never follow a link in `~/incoming` or below it: a link counts as yours, stays, and what it leads to is neither used nor changed. So keep `~/incoming` and `~/incoming/ducklab-tools` real folders; with a link in their place nothing is delivered, and you are told after three days.

**Who decides.** Nothing in the guest's `~/incoming` can approve itself. For Glow, the workstation names the version and the SHA-256, or the Sunday of the week it checked without finding an update, when it starts the root-owned service over the owner's route. Root writes a version into its own manifest; a statement about another week counts for nothing. The other tools need `/etc/ducklab-maintenance/tools.json`, which only root can write. `show` prints the entry with all digests; fill in `approval` and `acceptance`, and install the file with mode 0644:

```json
{"schema": "ducklab.tools.v1", "tools": [
  {"name": "herdr", "version": "0.9.6", "approval": "#12", "acceptance": "#12", "files": {"herdr": "SHA256"}}
]}
```

An entry for Glow in that file pins it: then only that version is ever activated, and its weekly work waits for no discovery. Do that too if you don't enable the discovery timer. The vendor files run only as `ducklab`, never as root.

A tool is activated only if every digest matches, it is not older than the installed one, it is not running, and it starts and names the approved version (Glow also renders), both before and after the switch. Otherwise the installed version stays or comes back. After an interruption, the next use puts the earlier files back and compares them with what they were; if they differ, it fails and the recovery hold stays.

One earlier version is kept, with a digest of every file. To go back to it, as `ducklab`: `/usr/bin/python3 -I /usr/local/libexec/ducklab/ducklab-tools rollback NAME`. It refuses while anything is running or a recovery hold is open, keeps launches out until it is done, and changes nothing if the kept version is missing or incomplete. A version that failed to activate does not use it up. Then take the entry out of the manifest, or the next weekly run tries it again. To stay on an earlier Glow, add an entry for that version, with its own digest (`sha256sum ~/.local/bin/glow`). Activation removes nothing from `~/incoming`; the copies there are limited as described above.

## Limits

- There is no automatic managed-pane check of Herdr. That is why its version needs your recorded `acceptance`.
- A Sunday backup that is still running at 04:00 defers that night. The weekly work follows on a later night.
- An approval that you add after a week's approved tools are done waits for the next Sunday. So does a Glow release that appears after that week's check.
- By default you attest each new image of the guest. How long the existing backup takes, and whether its success covers the check of the image and the readback, was not available to this repository.
- If the stager's last download is older than a vendor's withdrawal of that release, the withdrawn version stays staged until the next weekly check.
- Discovery trusts what each vendor publishes. For GitHub and Go that is the digest in the vendor's own release list over HTTPS, which protects against a damaged or swapped download, not against a vendor whose release account is taken over. Only Claude Code's manifest is also signed. A compromised Glow release would run as the ordinary `ducklab` account. To exclude that, pin Glow.
- Archive layouts were checked against earlier local copies and synthetic ones. A vendor that changes its layout is refused until the stager is changed.
- Nothing here has run against the real workstation units, a real package transaction or a real restart. The preflight and the first nights are that test.

## Remove

```sh
sudo systemctl disable --now ducklab-maintenance@OWNER.timer ducklab-tool-stage@OWNER.timer                 # workstation
ssh GUEST_ADMIN 'sudo /usr/local/libexec/ducklab/ducklab-maintenance-install guest deactivate'               # Debian's own updates again
ssh GUEST_ADMIN 'sudo /usr/local/libexec/ducklab/ducklab-maintenance-install guest remove'
sudo /usr/local/libexec/ducklab/ducklab-maintenance-install workstation remove                               # after the backup drop-ins
```

The first two lines are enough to stop it. `remove` refuses while a hold, a marker or a backup drop-in remains, and keeps the guest's receipts in a dated directory. Staged tools stay in the workstation account's `~/.cache/ducklab/tool-stage` and can be deleted.
