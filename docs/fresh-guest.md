# Fresh guest bring-up

The checked-in path from a clean Debian 13 image to an accepted Ducklab guest. Every bring-up is **fresh**: a new state directory, a new qcow2 overlay over a verified clean image, and new guest-only SSH keys. A disk, overlay, key, home directory or auth file from an earlier guest never enters a fresh guest.

The bring-up steps, acceptance and live status describe new and disposable guests. For the persistent Ducklab guest, accounts and administration follow [Guest administration](operations.md#guest-administration). The handover, launch, enrollment and compliance sections apply to both; there, `STATE` is a private staging directory on the owner workstation, and `-F STATE/ssh_config` gives way to the owner's existing SSH route.

Files:

- [`guest/ducklab-guest-host`](../guest/ducklab-guest-host): host side, run as an ordinary user: `prepare`, `boot`, `pin`.
- [`guest/ducklab-guest-setup`](../guest/ducklab-guest-setup): guest side: `admin` (root, from the owner-admin account), `user` and `sanity` (the ordinary `ducklab` account).
- [`guest/proxy/`](../guest/proxy/): the host egress proxy config and allowlist.

## Boundary

- **Accounts.** `ducklab` is an ordinary account with no sudo; all agent work runs there. `ducklab-admin` holds sudo and belongs to the owner. Each account has its own key; `prepare` refuses a shared key.
- **Network.** QEMU user networking with `restrict=on`: the guest reaches neither the host nor the internet. Guest SSH is forwarded from host `127.0.0.1:SSH_PORT` only.
- **Egress.** The only way out is the `egress` SSH connection, which reverse-forwards guest `127.0.0.1:18080` to the host proxy on `127.0.0.1:HOST_PROXY_PORT`. The proxy's default-deny allowlist is the whole egress policy; there is no bridge, tap or NAT.
- **Host isolation.** No shared folders (9p/virtiofs), no SSH agent (`IdentityAgent none`, `ForwardAgent no`, and `AllowAgentForwarding no` in the guest), no X11. `ssh -F STATE/ssh_config` replaces the host's own SSH config for these connections.
- **Credentials.** The owner's GitHub credential stays on the host. Claude and Codex get fresh logins on each guest. A new or disposable guest holds no GitHub credential. See [GitHub path](#github-path).

## Inputs

Substitute these below. Keep every value machine-neutral in anything committed or posted.

- `STATE`: a new, empty directory for this guest (overlay, seed, console log, `ssh_config`, `known_hosts`, bundles).
- `KEYS`: a directory outside `STATE` for this guest's two key pairs.
- `IMAGES`: where the downloaded base image and `SHA512SUMS` live.
- `BUILD`: the dated Debian cloud build to pin, e.g. `20990101-1234`.
- `SSH_PORT`: a free host loopback port for guest SSH.
- `HOST_PROXY_PORT`: the host egress proxy's loopback port.
- `PROXY_DIR`: a host directory for the rendered proxy config.
- `HOST_REPO`: the owner's host checkout of this repository.

Host packages: `qemu-system-x86`, `qemu-utils`, `cloud-image-utils` (or `xorriso`/`genisoimage`), `openssh-client`, `tinyproxy`; the host user needs read-write access to `/dev/kvm`.

## Host egress

The proxy runs in the foreground in a host terminal, as the owner's ordinary user; it is not a system service. Render the tracked config, then run it:

```sh
sed -e "s|@PORT@|HOST_PROXY_PORT|" -e "s|@FILTER@|$PWD/guest/proxy/allow.filter|" \
  guest/proxy/tinyproxy.conf > PROXY_DIR/tinyproxy.conf
tinyproxy -d -c PROXY_DIR/tinyproxy.conf
```

It listens on `127.0.0.1` only, accepts only `127.0.0.1` clients, has no upstream, tunnels HTTPS only to port 443, and refuses every host not matched by [`allow.filter`](../guest/proxy/allow.filter): `deb.debian.org`, `github.com`, `api.github.com`, the Claude endpoints (`api.anthropic.com`, `platform.claude.com`, `claude.ai`), the Codex endpoints (`chatgpt.com`, `auth.openai.com`), and the Go module proxy and checksum database (`proxy.golang.org`, `sum.golang.org`). Changing the allowlist is an owner decision. Vendor downloads stay off it; see [Vendor artifacts](#vendor-artifacts).

## Steps

1. **Image (owner, host).** Download one dated genericcloud build and its checksum list from `https://cloud.debian.org/images/cloud/trixie/BUILD/`: `debian-13-genericcloud-amd64-BUILD.qcow2` and `SHA512SUMS`, both into `IMAGES`. Make the image read-only (`chmod a-w`). `prepare` checks the SHA-512 against `SHA512SUMS`, the file name, and that the image is a standalone qcow2 with no backing file. Never point `--image` at a used disk.
2. **Keys (owner, host).** Generate two new ed25519 pairs for this guest only:

   ```sh
   ssh-keygen -t ed25519 -C '' -f KEYS/ducklab
   ssh-keygen -t ed25519 -C '' -f KEYS/ducklab-admin
   ```

3. **Prepare.**

   ```sh
   guest/ducklab-guest-host prepare STATE \
     --image IMAGES/debian-13-genericcloud-amd64-BUILD.qcow2 --sums IMAGES/SHA512SUMS \
     --user-key KEYS/ducklab.pub --admin-key KEYS/ducklab-admin.pub \
     --ssh-port SSH_PORT --host-proxy-port HOST_PROXY_PORT
   ```

   Optional: `--guest-proxy-port` (default 18080), `--disk-size` (40G), `--cpus` (4), `--memory` (8G). Review `STATE/user-data` before booting.
4. **Boot.** `guest/ducklab-guest-host boot STATE` (`--dry-run` prints the QEMU command). The guest runs in the background; its serial console goes to `STATE/console.log`. The command keeps an emulated `-vga std` device even though `-display none` shows nothing on the host: in live boots without one, the dated image reset at GRUB repeatedly; `-vga std` booted the kernel and cloud-init with everything else unchanged.
5. **Pin.** When `STATE/console.log` shows cloud-init finished, `guest/ducklab-guest-host pin STATE` records the guest's ed25519 host key in `STATE/known_hosts` and prints its fingerprint. Every connection after this uses strict host-key checking.
6. **Egress.** With the host proxy running, in a host terminal kept open for as long as the guest needs the network:

   ```sh
   ssh -F STATE/ssh_config egress
   ```

7. **Admin bootstrap (owner).** With egress up:

   ```sh
   ssh -F STATE/ssh_config ducklab-admin 'sudo bash -s -- admin' < guest/ducklab-guest-setup
   ```

   It points apt at the proxy for `deb.debian.org` only, upgrades, installs `dbus-user-session`, `libpam-systemd`, `unattended-upgrades` and the base CLI packages, enables unattended upgrades and a persistent journal, enables linger for `ducklab`, and restarts `ducklab`'s user manager so it owns the user bus. Done when it ends with `admin setup done`. A rerun repeats the restart, which stops every running `ducklab` user unit: rerun only at a safe idle point, with no Writer or Reviewer running. For a non-default guest proxy port, use `sudo env DUCKLAB_GUEST_PROXY_PORT=PORT bash -s -- admin`.
8. **User setup.** In a **new** `ducklab` session:

   ```sh
   ssh -F STATE/ssh_config ducklab 'bash -s -- user' < guest/ducklab-guest-setup
   ```

   It writes the agent environment once, to `~/.config/environment.d/50-ducklab.conf`: the proxy in upper and lower case, `NO_PROXY`/`no_proxy`, the two Claude settings and `PATH` with `~/.local/bin`. User services read that file whenever the user manager starts; `~/.profile` sources it for login shells; `systemctl --user set-environment` loads it into the already-running manager. Then it runs `sanity`. Done when it ends with `user setup done`. Secrets never go in this file: it is shared by every `ducklab` process.
9. **Source.** See [Source handover](#source-handover).

`sanity` is read-only and repeatable: it checks the manager's environment and linger, then starts a transient unit with `systemd-run --user`, confirms it inherited the proxy and logged to `journalctl --user`, and stops it.

```sh
ssh -F STATE/ssh_config ducklab 'bash -s -- sanity' < guest/ducklab-guest-setup
```

Stop the guest with `ssh -F STATE/ssh_config ducklab-admin sudo poweroff`. To discard it, stop it and delete `STATE`; the base image stays clean.

## Source handover

The guest never fetches this repository. That includes the persistent guest after credential [delivery](public-pr-publication.md#deployment): its publication credentials aren't for fetching. The owner fetches on the host and hands over one bundle, `STATE/handover.bundle`, carrying refs with these literal names:

- `refs/ducklab/main`, always: the owner-approved landed `main`, at `COMMIT` with `engineering.md` hashing to `POLICY_SHA256` (both from [Install on a guest](../README.md#install-on-a-guest)).
- `refs/ducklab/candidate`, only when there is a candidate: the candidate branch `BRANCH`, at `SHA`. A **policy-only** bundle carries `refs/ducklab/main` alone.

Expected values come from the owner's approval and the assignment before any command runs: `COMMIT` and `POLICY_SHA256` always; with a candidate also `BRANCH`, `SHA`, and the shell variable `WRITER_WT` (the Writer's linked worktree, an absolute path outside `~/ducklab`; see [Workflow](#clean-guest-acceptance)). `BRANCH` is a branch name other than `main`.

Run every command below in order. On the first command that fails or prints a value other than the expected one, stop: run nothing further, leave the bundle and every `refs/ducklab/*` ref in place, and report to the owner. Cleanup runs only after every expected operation has passed.

On the host, in `HOST_REPO`, with the owner's own credential, after the [Hosted `main`](../README.md#install-on-a-guest) check prints `true COMMIT`, fetch and verify `main`:

```sh
git fetch origin "+refs/heads/main:refs/ducklab/main"
test "$(git rev-parse refs/ducklab/main)" = COMMIT
test "$(git show refs/ducklab/main:engineering.md | sha256sum | cut -d' ' -f1)" = POLICY_SHA256
```

Then create the bundle in one of two shapes. Policy-only:

```sh
git bundle create STATE/handover.bundle refs/ducklab/main
```

With a candidate:

```sh
test BRANCH != main && git check-ref-format --branch BRANCH
git fetch origin "+refs/heads/BRANCH:refs/ducklab/candidate"
test "$(git rev-parse refs/ducklab/candidate)" = SHA
git bundle create STATE/handover.bundle refs/ducklab/main refs/ducklab/candidate
```

Then, for either shape:

```sh
sha256sum STATE/handover.bundle   # BUNDLE_SHA256
scp -F STATE/ssh_config STATE/handover.bundle ducklab:
git update-ref -d refs/ducklab/main; git update-ref -d refs/ducklab/candidate
```

On the guest, as `ducklab`, every handover runs the same sequence: prepare `~/ducklab` ([Fresh guest](#fresh-guest) or [Existing offline guest](#existing-offline-guest)), [Bundle integrity](#bundle-integrity), [Main import](#main-import), [Candidate import](#candidate-import) when the bundle carries a candidate, then [Cleanup](#cleanup). The guest adds no remote and uses no network for any of it.

### Fresh guest

`~/ducklab` does not exist yet. Initialize it with an unborn `main`:

```sh
test ! -e ~/ducklab && git init -q -b main ~/ducklab
```

### Existing offline guest

A landed policy update, a new candidate, or both reach an existing guest over the same transport and the same sequence. The import waits for a safe idle point: `~/ducklab` is clean on `main` and no `ducklab-*` unit is running.

```sh
systemctl --user list-units 'ducklab-*'   # no unit running
git -C ~/ducklab worktree list            # inventory of existing worktrees
```

`git worktree list` is an inventory of linked worktrees and their branches, not a check for running work; the unit list is that check. If any unit is running, the update waits: existing worktrees, branches and units stay untouched, and `~/ducklab` is never forced or switched.

### Bundle integrity

Before every use of a bundle: its checksum equals the host's `BUNDLE_SHA256`, it verifies, and it lists exactly the refs of its shape and nothing else.

```sh
test "$(sha256sum ~/handover.bundle | cut -d' ' -f1)" = BUNDLE_SHA256
git -C ~/ducklab bundle verify ~/handover.bundle
```

Policy-only:

```sh
test "$(git bundle list-heads ~/handover.bundle)" = "COMMIT refs/ducklab/main"
```

With a candidate:

```sh
test "$(git bundle list-heads ~/handover.bundle)" = "$(printf '%s\n' 'COMMIT refs/ducklab/main' 'SHA refs/ducklab/candidate')"
```

### Main import

The same landed import serves a newly initialized and an existing guest. It fetches into the temporary ref `refs/ducklab/incoming-main`, never directly into the checked-out `main`, and fast-forwards a clean `main` (an unborn `main` fast-forwards too):

```sh
cd ~/ducklab
test -z "$(git for-each-ref refs/ducklab)"          # no leftover from a stopped run
test "$(git symbolic-ref HEAD)" = refs/heads/main
test -z "$(git status --porcelain)"
git fetch ~/handover.bundle "refs/ducklab/main:refs/ducklab/incoming-main"
test "$(git rev-parse refs/ducklab/incoming-main)" = COMMIT
test "$(git show refs/ducklab/incoming-main:engineering.md | sha256sum | cut -d' ' -f1)" = POLICY_SHA256
git merge --ff-only refs/ducklab/incoming-main
test "$(git rev-parse HEAD)" = COMMIT
test "$(sha256sum engineering.md | cut -d' ' -f1)" = POLICY_SHA256
```

A leftover `refs/ducklab/*` ref means an earlier run stopped; it is the owner's to inspect. `~/ducklab` stays the clean canonical `main` that [Install on a guest](../README.md#install-on-a-guest) copies from; policy is installed only from there.

### Candidate import

For either guest, after Main import has passed and only when the bundle carries a candidate. `BRANCH` lives only in `WRITER_WT`. The import creates a new assignment branch and a new worktree; it stops instead of reusing or replacing an existing branch `BRANCH` or an existing path `WRITER_WT`:

```sh
cd ~/ducklab
test BRANCH != main && git check-ref-format --branch BRANCH
test -z "$(git for-each-ref refs/heads/BRANCH)"    # BRANCH does not exist yet
test ! -e "$WRITER_WT"
git fetch ~/handover.bundle "refs/ducklab/candidate:refs/heads/BRANCH"
git worktree add "$WRITER_WT" BRANCH
test "$(git -C "$WRITER_WT" rev-parse HEAD)" = SHA
test "$(git -C "$WRITER_WT" rev-parse --path-format=absolute --git-common-dir)" = "$HOME/ducklab/.git"
```

The last `test` confirms `WRITER_WT` shares `~/ducklab`'s common Git directory. Assignment activity for `BRANCH` (the Writer unit, `git -C "$WRITER_WT"` commands, the result bundle) runs in `WRITER_WT`.

### Cleanup

Only after Main import and, where the bundle carries a candidate, Candidate import have passed:

```sh
git -C ~/ducklab update-ref -d refs/ducklab/incoming-main && rm ~/handover.bundle
```

Then run [Install on a guest](../README.md#install-on-a-guest) from its baseline check before copying.

### Publishing a result

This owner route is this repository's only publication route; the bot route for public projects does not apply here. The owner runs the steps below for every push and PR here, before and after [activation](public-pr-publication.md#deployment), because no guest credential covers them. A merge or release moves to Scotty only once the upstream credential is activated for this repository. Until then, and after a rollback, the owner runs that too.

Work leaves the same way, and only after the owner explicitly authorizes publishing that exact `SHA` (independently reviewed) and `BASE..SHA`, `TITLE` and `BODY_FILE` pass the [attribution preflight](../engineering.md#owner-attribution). In the guest, `git -C "$WRITER_WT" bundle create ~/result.bundle refs/heads/BRANCH`. Then on the host, in `HOST_REPO`, with the owner's own credential:

```sh
scp -F STATE/ssh_config ducklab:result.bundle STATE/
git bundle verify STATE/result.bundle
git fetch STATE/result.bundle "refs/heads/BRANCH:refs/ducklab/result"
test "$(git rev-parse refs/ducklab/result)" = SHA &&
  git push origin "SHA:refs/heads/BRANCH" &&
  test "$(git ls-remote origin refs/heads/BRANCH | cut -f1)" = SHA &&
  gh pr create --repo DaphnisDuck/ducklab --draft --base BASE --head BRANCH \
    --title "TITLE" --body-file BODY_FILE &&
  gh pr view BRANCH --repo DaphnisDuck/ducklab --json isDraft,baseRefName,headRefOid \
    --jq '[.isDraft, .baseRefName, .headRefOid] | @tsv'
git update-ref -d refs/ducklab/result; rm -f STATE/result.bundle
```

Expected last output: `true  BASE  SHA` (tab-separated). Then read the published commit identities back per the [attribution preflight](../engineering.md#owner-attribution). The push is never forced: a remote `BRANCH` that is not an ancestor of `SHA` rejects it. Any failed check stops before the next command; the last line cleans up either way. Report the PR link and that line to Scotty.

The PR stays a draft until the owner marks the draft ready, on the host and with the owner's own credential. Scotty can't: no guest credential covers it. Do this only while the PR's head is still the reviewed `SHA`, and before any merge:

```sh
test "$(gh pr view BRANCH --repo DaphnisDuck/ducklab --json headRefOid --jq .headRefOid)" = SHA &&
  gh pr ready BRANCH --repo DaphnisDuck/ducklab
gh pr view BRANCH --repo DaphnisDuck/ducklab --json isDraft,headRefOid --jq '[.isDraft, .headRefOid] | @tsv'
```

Expected last output: `false  SHA` (tab-separated). Marking it ready authorizes no merge. Merging follows [`engineering.md`](../engineering.md).

## Vendor artifacts

Tool binaries are staged on the host, checksum-verified, and copied in; the guest proxy never needs a download host. Record each version and checksum on the tracking issue. Once [scheduled maintenance](scheduled-maintenance.md#tools) is installed, `ducklab-tool-stage` does the finding, checking and staging of new versions; the steps here are for a new guest and for doing it by hand.

- **Claude Code** (official artifact host `downloads.claude.ai`), on the host:

  ```sh
  base=https://downloads.claude.ai/claude-code-releases
  v=$(curl -fsSL "$base/latest")
  curl -fsSLo manifest.json "$base/$v/manifest.json"
  curl -fsSLo claude "$base/$v/linux-x64/claude"
  test "$(jq -r '.platforms["linux-x64"].checksum' manifest.json)" = "$(sha256sum claude | cut -d' ' -f1)"
  scp -F STATE/ssh_config claude ducklab:claude-staged
  ```

  In the guest: `install -D -m 0755 ~/claude-staged ~/.local/bin/claude && rm ~/claude-staged && claude --version`. `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1` keeps the auto-updater off; updates repeat this step.
- **Codex**: two assets from the same `github.com/openai/codex/releases` tag. `codex-x86_64-unknown-linux-musl.tar.gz` holds the CLI; the matching `codex-app-server-package-x86_64-unknown-linux-musl.tar.gz` holds `codex-code-mode-host` and `codex-resources/`, which sit beside `codex` in `~/.local/bin`. Check each on the host against its published SHA-256 digest (`gh api repos/openai/codex/releases/tags/TAG --jq '.assets[] | select(.name == "ASSET") | .digest'`). In the guest, install the CLI as `~/.local/bin/codex` plus the two helper entries; check `codex --version`.
- **Go toolchain**, when a project needs one: the official `go.dev` Linux amd64 archive, checked against its published SHA-256.
- **Optional tools** (Herdr, Glow): the same pattern, each from its vendor's release with the vendor's published checksum.

Verified live: Claude Code 2.1.332, Codex 0.172.0 and Go 1.27.4, each installed this way from official SHA-verified artifacts.

## Agent tooling

As `ducklab`, after [Vendor artifacts](#vendor-artifacts).

Required:

- **Policy and agent settings.** Follow [Install on a guest](../README.md#install-on-a-guest) and [Agent settings](../README.md#agent-settings).
- **Claude login.** A fresh interactive login on this guest: run `claude`, use `/login`, open the printed URL in a host browser, paste the code back. Check `claude auth status`.
- **Codex login.** `codex login --device-auth`, completing the device code in a host browser. Check `codex login status`.
- **Project skills.** The repository side is checked in (`AGENTS.md` → `docs/agents/`). In each project's primary checkout:

  ```sh
  claude plugin marketplace add mattpocock/skills --scope local
  claude plugin install mattpocock-skills@mattpocock --scope local
  jq '{enabledPlugins, extraKnownMarketplaces}' .claude/settings.local.json
  ```

  Done when both keys name `mattpocock-skills@mattpocock` / `mattpocock`, and a Claude session in that checkout lists the `mattpocock-skills:` skills. Verified live with a fresh native local-scope install.
- **Per-project dependencies.** Only what the project's own docs and build need, as `ducklab`, through the proxy. Go modules use `GOPROXY=https://proxy.golang.org` with no `,direct` fallback.

  Optional Go tip: `proxy.golang.org` can redirect downloads to a shared CDN host that the allowlist blocks. Then stage modules on the host instead, without changing the allowlist. On the host, from only the project's `go.mod`, `go.sum` and any checked-in replacement `go.mod` manifests, fetch the public modules and checksum data into a scratch module cache (`GOMODCACHE=STAGE_MODCACHE go mod download`, which verifies them against `go.sum` and the checksum database). Copy only the validated `cache/download` tree into the guest's module cache (by default `~/go/pkg/mod/cache/download`), then build and test in the guest with `GOPROXY=off`. A focused baseline passed this way live.

Optional, for the interactive project views:

- **Herdr.** `herdr` in `~/.local/bin`, then `herdr integration install claude` and `herdr integration install codex`.
- **Glow.** `glow` in `~/.local/bin` renders reports and agent messages; without it, or without the agent-output style `~/.local/share/ducklab/agent-output-glow.json` (not in this repository), output stays plain.
- **Project viewers.** `install -m 0755 bin/ducklab-project bin/ducklab-agent-output bin/ducklab-health bin/ducklab-maintain ~/.local/bin/`, then the launcher's [role profile](role-profiles.md) catalog: `install -m 0644 bin/ducklab-role-profiles.json ~/.local/bin/`. They need `python3`, `tzdata` and `git`; the launcher views also need Herdr, and each project must be a primary checkout at `~/NAME`.
- **Health timer.** An hourly read-only report in the user journal ([Guest housekeeping](operations.md#guest-housekeeping)), after the project viewers:

  ```sh
  install -D -m 0644 -t ~/.config/systemd/user guest/systemd/ducklab-health.service guest/systemd/ducklab-health.timer
  systemctl --user daemon-reload && systemctl --user enable --now ducklab-health.timer
  systemctl --user start ducklab-health.service && journalctl --user -u ducklab-health.service -n 20 -o cat
  ```
- **Maintenance timer.** Hourly [Go build cache](operations.md#go-build-cache) maintenance. Look at a run without `--apply` first; `disable --now` undoes it:

  ```sh
  ducklab-maintain gocache
  install -D -m 0644 -t ~/.config/systemd/user guest/systemd/ducklab-maintain.service guest/systemd/ducklab-maintain.timer
  systemctl --user daemon-reload && systemctl --user enable --now ducklab-maintain.timer
  ```
- **Retention timer.** A weekly, read-only [retention audit](operations.md#removing-worktrees) in the user journal. It never removes anything:

  ```sh
  install -D -m 0644 -t ~/.config/systemd/user guest/systemd/ducklab-retention.service guest/systemd/ducklab-retention.timer
  systemctl --user daemon-reload && systemctl --user enable --now ducklab-retention.timer
  systemctl --user start ducklab-retention.service && journalctl --user -u ducklab-retention.service -n 20 -o cat
  ```

Optional, installed by the owner as root: [scheduled maintenance](scheduled-maintenance.md), which updates Debian every night and finds, verifies and, where that is safe, activates new tool versions every week. Until then Debian's own daily updates from the [admin bootstrap](#steps) stay in charge.

## GitHub path

- **Review and merge** follow [`engineering.md`](../engineering.md). For this repository, the push and draft PR run on the host ([Publishing a result](#publishing-a-result)), with the same SHA checks. So does the owner-authorized merge, until the owner [activates](public-pr-publication.md#deployment) it for Scotty.
- **Public projects, from the disposable spare guest.** The spare guest never holds a GitHub credential, before or after [activation](public-pr-publication.md#deployment). After the Reviewer approves the exact head `SHA`, it hands a checked bundle of that commit to the owner workstation, where publication follows [`public-pr-publication.md`](public-pr-publication.md). This repository is excluded from that route.

  ```sh
  # guest, as ducklab, in the reviewed checkout
  test "$(git rev-parse refs/heads/BRANCH)" = SHA
  git bundle create ~/reviewed.bundle refs/heads/BRANCH && sha256sum ~/reviewed.bundle
  # owner workstation, after copying the bundle across and matching the checksum
  git bundle verify reviewed.bundle
  git fetch reviewed.bundle "refs/heads/BRANCH:refs/ducklab/reviewed"
  test "$(git rev-parse refs/ducklab/reviewed)" = SHA   # then publish per public-pr-publication.md
  git update-ref -d refs/ducklab/reviewed
  ```

  The push and PR-opening credentials for this path stay in owner-side custody, on the owner workstation, as the private runbook sets out. Nothing is copied from the persistent guest for it.

  This path changes once the workstation's publication role is [retired](public-pr-publication.md#deployment). The owner then passes the bundle, its checksum and the review evidence to Scotty on the persistent guest. Scotty checks them as untrusted data and performs the work as a [publication request](public-pr-publication.md#publication-requests), on the owner's decision. An action that isn't activated for that project, or any action after a rollback, stays owner-run.

  Either way, the spare guest then reads the public PR back without credentials and checks its author, base and head `SHA`.
- **Public projects, from the persistent guest.** Until [delivery](public-pr-publication.md#deployment), the guest holds no GitHub credential; the owner [verifies that](operations.md#migration). Delivery alone changes no route: until the owner also activates an action, Scotty leaves the credentials unused, and the same checked bundle goes through the same owner-run steps. For an activated action, Scotty performs the [publication request](public-pr-publication.md#publication-requests) from the `scotty` account, and no bundle goes to the workstation.

## Clean-guest acceptance

Record each result on the tracking issue.

**Isolation**, on the host:

- `ss -ltn` shows the guest SSH port and the proxy port bound to `127.0.0.1` only.
- `ssh -F STATE/ssh_config ducklab true` succeeds against the pinned key; `ssh -F STATE/ssh_config -o User=ducklab-admin ducklab true` (the `ducklab` key against the admin account) is refused.

**Isolation**, as `ducklab`:

- `id` lists no `sudo`/`adm` group, and `sudo -n true` fails.
- `findmnt -t 9p,virtiofs` prints nothing; `echo "${SSH_AUTH_SOCK:-none}"` prints `none`.
- With egress down, `curl -sS -m 5 https://deb.debian.org/` fails. With egress up it succeeds, `curl -sS -m 5 https://example.com/` is refused by the proxy, and `curl -sS -m 5 --noproxy '*' https://deb.debian.org/` fails.
- `sanity` passes; `systemctl is-enabled unattended-upgrades` prints `enabled`.
- `cmp ~/ducklab/engineering.md ~/.claude/CLAUDE.md` and `cmp ~/ducklab/engineering.md ~/.codex/AGENTS.md` print nothing; `claude auth status` and `codex login status` report signed in.

**Workflow**, as `ducklab`, on a real assignment. Paths are absolute. Handoffs live in `HANDOFFS=$HOME/handoffs/ISSUE`, outside every worktree; the Writer works in `WRITER_WT` and the Reviewer in `REVIEW_WT`, both worktrees of `~/ducklab`.

Once the [role profiles](role-profiles.md) launcher is installed, `ducklab-project dispatch` replaces the `systemd-run` command in steps 1 and 3 and performs [Live enrollment](#live-enrollment), on the owner's selected profile. At the baseline profile, its Claude command and flags are exactly the ones below.

Both roles run as detached user services with the same Claude command:

- `--setting-sources user,project` keeps the guest policy and the repository `AGENTS.md`.
- `--permission-mode auto` is ordinary Claude auto mode, as the owner approved; never `bypassPermissions`.
- `--strict-mcp-config` with no `--mcp-config` loads no MCP servers.
- `--settings '{"enabledPlugins":{"mattpocock-skills@mattpocock":true}}'` enables the approved project skills explicitly, since `local` settings are not loaded.
- `--setenv CLAUDE_CODE_DISABLE_AUTO_MEMORY=1` turns off auto memory for that unit only.
- `--model claude-opus-5-6 --effort medium` is the owner-authorized exact model and effort for every Claude role, and the three `CLAUDE_CODE_SUBAGENT_*` variables hold subagents to the same. Every Writer and Reviewer keeps the exact flags on its own command line. Never add `--fallback-model` or raise the effort for a role. Details are in [Agent settings](../README.md#agent-settings).

`ducklab-project guard` keeps [scheduled maintenance](scheduled-maintenance.md) out while the agent runs, refuses to start it during maintenance or a recovery hold, and then becomes the agent's own process. For another project, name that project.

1. **Writer.** Scotty writes `$HANDOFFS/writer.md`, then:

   ```sh
   systemd-run --user --unit ducklab-writer-ISSUE --working-directory "$WRITER_WT" \
     --setenv CLAUDE_CODE_DISABLE_AUTO_MEMORY=1 \
     --setenv CLAUDE_CODE_SUBAGENT_MODEL=claude-opus-5-6 \
     --setenv CLAUDE_CODE_SUBAGENT_MODEL_FORCE=1 \
     --setenv CLAUDE_CODE_SUBAGENT_EFFORT=medium \
     -p StandardInput=file:"$HANDOFFS/writer.md" \
     ducklab-project --project ducklab guard -- \
     claude -p --output-format json --model claude-opus-5-6 --effort medium --setting-sources user,project \
       --permission-mode auto --strict-mcp-config \
       --settings '{"enabledPlugins":{"mattpocock-skills@mattpocock":true}}'
   ```

   Evidence: `systemctl --user status ducklab-writer-ISSUE`; `systemctl --user show ducklab-writer-ISSUE -p Environment` listing `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`; `journalctl --user -u ducklab-writer-ISSUE` holding the result and its `session_id`. That journal yields the `session_id` only on exit, so enroll each role, Writer and Reviewer, while it runs through [Live enrollment](#live-enrollment).
2. **Reconnect.** Close every interactive SSH session (keep egress up), reconnect, and show the unit still running or finished with its journal intact.
3. **Fresh Reviewer.** Scotty builds this round's [review packet](lean-duck.md#review-packet) in a new `PACKET=$HOME/review-packets/ISSUE-rN`, outside `$HANDOFFS`. The packet is all the Reviewer is given: no Writer brief, conversation, transcript, reasoning, summary or memory. Then `git -C ~/ducklab worktree add --detach "$REVIEW_WT" SHA`, and start `ducklab-reviewer-ISSUE` with the Writer's command, changing only the unit name, `--working-directory "$REVIEW_WT"` and `StandardInput=file:"$PACKET/brief.md"`; never `--resume`, `--continue` or `--fork-session`. Evidence: a `session_id` different from the Writer's; the unit's `Environment` listing `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`; `git -C "$REVIEW_WT" rev-parse HEAD` equal to `SHA` with `git -C "$REVIEW_WT" status --porcelain` empty.
4. **PR head.** The PR's head equals the reviewed `SHA`: for public projects, the preflight and verify checks in [`public-pr-publication.md`](public-pr-publication.md); for this repository, the `gh pr view` check in [Publishing a result](#publishing-a-result).
5. **Reboot.** `ssh -F STATE/ssh_config ducklab-admin sudo systemctl reboot`. Before any `ducklab` login or egress, as the admin:

   ```sh
   ssh -F STATE/ssh_config ducklab-admin \
     'loginctl show-user ducklab -p Linger -p State; systemctl is-active "user@$(id -u ducklab).service";
      sudo journalctl -b -1 _SYSTEMD_USER_UNIT=ducklab-writer-ISSUE.service -o cat | tail -n 3'
   ```

   Expected: `Linger=yes`, `State=lingering` and `active` (the user manager is up with nobody logged in), and the Writer's last lines from the previous boot. Use the `_SYSTEMD_USER_UNIT=` match: `--user-unit` returned nothing for root in a live guest. Then reconnect against the same pinned key, restart egress, and run `sanity`, proving the environment comes back from `environment.d` alone.

### Live enrollment

Applies to both roles, the Writer in `WRITER_WT` and the Reviewer in `REVIEW_WT`, with `ACTOR` naming the role, as soon as its unit starts. Each role has its own unique linked handoff worktree, which makes its transcript identifiable:

1. Find the newly written original native JSONL under `~/.claude/projects`, in the directory corresponding to that role's worktree.
2. Confirm its first recorded `cwd` equals that worktree's absolute path.
3. Take the session UUID from its filename (`UUID.jsonl`) and run `ducklab-project --project NAME agent-output enroll ISSUE ACTOR UUID`.
4. Confirm the enrollment is live: `ducklab-project --project NAME agent-output list` shows it and Agent Output shows the session's activity as it happens.

Done when both roles' sessions appear live. The original JSONL and its first recorded `cwd` can trail the unit's start: while `systemctl --user is-active` reports the unit `active`, recheck steps 1 and 2 for up to 60 seconds. After that bounded wait, if no JSONL or `cwd` has appeared, more than one JSONL matches, the recorded `cwd` differs, or discovery or enrollment fails, stop the affected assignment and report to Scotty and the owner. The unit's Claude command and flags stay as written above.

## Compliance checklist

The observable checks behind [Mandatory development environment compliance](../engineering.md#mandatory-development-environment-compliance). Scotty runs them for every assignment and execution mode. A failed check stops the affected execution. Scotty restores a [capture defect](../engineering.md#capture-recovery) without an owner prompt. Any other failed check parks the affected assignment for the owner's decision. Independent authorized work continues.

**Preflight**, before dispatch:

- `cmp ~/ducklab/engineering.md ~/.claude/CLAUDE.md` and `cmp ~/ducklab/engineering.md ~/.codex/AGENTS.md` print nothing, whichever project the assignment targets: the canonical Ducklab checkout `~/ducklab` is the reference. `sha256sum ~/ducklab/engineering.md` prints the `POLICY_SHA256` in the approved deployment receipt (the owner's approval and integration evidence for [Install on a guest](../README.md#install-on-a-guest)). The runtime copies are installed from it only after the owner approves integrating that policy; an unapproved candidate worktree is never their source. Once the [separate accounts](operations.md#accounts) exist, this holds in each of them, for the copies it has.
- The work runs under the project's standard identity: its primary checkout `~/NAME` or a linked worktree of it, with `--project NAME` where a command takes it.
- Agents launch with [Agent settings](../README.md#agent-settings) and, for detached roles, the [Workflow](#clean-guest-acceptance) command, including the enabled project skills.
- When the assignment publishes, the handoff names its route and prerequisites from [`public-pr-publication.md`](public-pr-publication.md).
- The handoff states the scope and any owner-approved exception with its record: requirement, authorization, justification, scope, and expiration or completion condition.

**During execution:**

- Each Writer and Reviewer session is enrolled while it runs through [Live enrollment](#live-enrollment) (`ducklab-project --project NAME agent-output enroll ISSUE ACTOR UUID`); `ducklab-project agent-output list` shows it, and Agent Output shows its activity as it happens.
- Every build and test runs through [`ducklab-project log`](build-and-test.md), exits with its command's actual status, and appears in Build & Test as it runs. Each result excluded under [Capture recovery](../engineering.md#capture-recovery) links to its replacement run ID.
- The Writer and Reviewer have distinct `session_id`s; each review round starts a fresh Reviewer from its own [review packet](lean-duck.md#review-packet).
- Original transcripts stay where the agent wrote them, unedited.

**Closeout:**

- The Reviewer's verdict names the exact head `SHA` and is recorded in the assignment evidence and Reports. Where the owner has authorized publication, it is also recorded in the applicable issue or PR; a private candidate's assignment material stays private.
- Every owner-facing deliverable is in Reports (`ducklab-project publish`); `ducklab-project reports` lists it.
- Every external publication, merge and release passed the [attribution preflight](../engineering.md#owner-attribution), with emitted identities read back; each existing disclosure found is recorded at a sanitized location awaiting the owner's remediation decision.
- Each exception is recorded as closed or expired in the assignment evidence.
- The [parking check](operations.md#parking-check) reports `result=clear` for the assignment, and for the whole project when it is parked. Checking completion and retained refs alone is not enough.
- Workspaces meet the [Workspace retention](operations.md#workspace-retention) obligation; interrupted or parked work keeps everything it needs to resume.
- Transcripts, Build & Test records and Reports are preserved for the owner.

### Night Duck

Defined in the shared policy: [Night Duck](../engineering.md#night-duck).

## Live status

Verified on a clean boot of a dated official Debian 13 genericcloud build with these scripts:

- Boot, serial host-key pin, admin bootstrap (packages, `dbus-user-session`, linger, apt timer, user journal), and `sanity` (a proxy-inheriting transient unit started, logged and stopped).
- Isolation: the `ducklab` key refused as admin, `ducklab` sudo denied, no shared folders or agent forwarding. Direct DNS and direct egress to a known-valid IP failed; allowed package and API hosts worked through the proxy; an unlisted `CONNECT` got `403`.
- Reboot: before any `ducklab` login, `State=lingering` with the user manager active; the pinned host key stayed valid; the previous boot's user-unit journal was readable with `_SYSTEMD_USER_UNIT=`.
- Vendor artifacts, fresh Claude subscription and Codex ChatGPT device logins, and the local-scope skills plugin.
- Writer unit: launched, and still active with an unchanged invocation ID after reconnect.

End-to-end trial, on a separate clean guest from the same dated image. That guest was launched with QEMU's default devices (no `-nodefaults`), which supplied an emulated VGA device implicitly; the updated QEMU launch (`-nodefaults` with an explicit `-vga std`) was clean-booted and reboot-tested separately.

- A detached Writer and a fresh Reviewer ran as `ducklab` user services with auto memory disabled. They had distinct sessions, distinct invocation IDs and fresh handoffs.
- The Writer finished after its SSH session disconnected. The Reviewer approved the exact head in a detached worktree. The project's Go tests passed in the guest with its CI's Linux native dependencies.
- Publication of a public project PR used the spare-guest path as it then stood (historic; the current route is [`public-pr-publication.md`](public-pr-publication.md)). The PR had the expected author, base and approved head. The guest verified it without credentials.
- [Publishing a result](#publishing-a-result) and its head check passed on the host for a PR in this repository.

Not claimed: publication without the coordinator, a hosted CI result, the skills plugin invoked in each role, or the optional tools.

Still open:

- The end-to-end trial on a guest booted with the updated launch.
- Optional Herdr, Glow and project viewers on a fresh guest.
