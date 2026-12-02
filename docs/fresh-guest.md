# Fresh guest bring-up

The checked-in path from a clean Debian 13 image to an accepted Ducklab guest. Every bring-up is **fresh**: a new state directory, a new qcow2 overlay over a verified clean image, and new guest-only SSH keys. A disk, overlay, key, home directory or auth file from an earlier guest never enters a fresh guest.

Files:

- [`guest/ducklab-guest-host`](../guest/ducklab-guest-host): host side, run as an ordinary user: `prepare`, `boot`, `pin`.
- [`guest/ducklab-guest-setup`](../guest/ducklab-guest-setup): guest side: `admin` (root, from the owner-admin account), `user` and `sanity` (the ordinary `ducklab` account).
- [`guest/proxy/`](../guest/proxy/): the host egress proxy config and allowlist.

## Boundary

- **Accounts.** `ducklab` is an ordinary account with no sudo; all agent work runs there. `ducklab-admin` holds sudo and belongs to the owner. Each account has its own key; `prepare` refuses a shared key.
- **Network.** QEMU user networking with `restrict=on`: the guest reaches neither the host nor the internet. Guest SSH is forwarded from host `127.0.0.1:SSH_PORT` only.
- **Egress.** The only way out is the `egress` SSH connection, which reverse-forwards guest `127.0.0.1:18080` to the host proxy on `127.0.0.1:HOST_PROXY_PORT`. The proxy's default-deny allowlist is the whole egress policy; there is no bridge, tap or NAT.
- **Host isolation.** No shared folders (9p/virtiofs), no SSH agent (`IdentityAgent none`, `ForwardAgent no`, and `AllowAgentForwarding no` in the guest), no X11. `ssh -F STATE/ssh_config` replaces the host's own SSH config for these connections.
- **Credentials.** The owner's GitHub credential stays on the host. Claude and Codex get fresh logins on each guest. A guest holds no GitHub credential. See [GitHub path](#github-path).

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

The guest never fetches this repository and holds no credential for it. The owner fetches the exact candidate on the host and hands over a bundle.

On the host, in `HOST_REPO`, with the owner's own credential:

```sh
git fetch origin "+refs/heads/BRANCH:refs/ducklab/candidate"
test "$(git rev-parse refs/ducklab/candidate)" = SHA
git bundle create STATE/candidate.bundle refs/ducklab/candidate
git update-ref -d refs/ducklab/candidate
sha256sum STATE/candidate.bundle
scp -F STATE/ssh_config STATE/candidate.bundle ducklab:
```

On the guest, as `ducklab`:

```sh
sha256sum ~/candidate.bundle      # same value as on the host
git init -q -b import ~/ducklab && cd ~/ducklab
git bundle verify ~/candidate.bundle
git fetch ~/candidate.bundle "refs/ducklab/candidate:refs/heads/BRANCH"
git switch BRANCH && test "$(git rev-parse HEAD)" = SHA && rm ~/candidate.bundle
```

### Publishing a result

Work leaves the same way, and only after the owner explicitly authorizes publishing that exact `SHA` (independently reviewed). In the guest, `git bundle create ~/result.bundle refs/heads/BRANCH`. Then on the host, in `HOST_REPO`, with the owner's own credential:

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

Expected last output: `true  BASE  SHA` (tab-separated). The push is never forced: a remote `BRANCH` that is not an ancestor of `SHA` rejects it. Any failed check stops before the next command; the last line cleans up either way. Report the PR link and that line to Scotty. Merging stays with [`engineering.md`](../engineering.md), run on the host.

## Vendor artifacts

Tool binaries are staged on the host, checksum-verified, and copied in; the guest proxy never needs a download host. Record each version and checksum on the tracking issue.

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
- **Project viewers.** `install -m 0755 bin/ducklab-project bin/ducklab-agent-output ~/.local/bin/`. They need `python3`, `tzdata` and `git`; the launcher views also need Herdr, and each project must be a primary checkout at `~/NAME`.

## GitHub path

- **Review and merge** follow [`engineering.md`](../engineering.md). For this repository, the push, draft PR and owner-authorized merge run on the host ([Publishing a result](#publishing-a-result)), with the same SHA checks.
- **Public projects, from an ephemeral spare guest.** The guest holds no GitHub credential. After the Reviewer approves the exact head `SHA`, the guest hands a checked bundle of that commit to the credential-bearing coordinator. The coordinator publishes it as described in [`public-pr-publication.md`](public-pr-publication.md). This repository is excluded from that path.

  ```sh
  # guest, as ducklab, in the reviewed checkout
  test "$(git rev-parse refs/heads/BRANCH)" = SHA
  git bundle create ~/reviewed.bundle refs/heads/BRANCH && sha256sum ~/reviewed.bundle
  # coordinator, after copying the bundle across and matching the checksum
  git bundle verify reviewed.bundle
  git fetch reviewed.bundle "refs/heads/BRANCH:refs/ducklab/reviewed"
  test "$(git rev-parse refs/ducklab/reviewed)" = SHA   # then push and publish
  git update-ref -d refs/ducklab/reviewed
  ```

  The push and PR-opening credentials stay on the coordinator and pass its checks. No credential is copied anywhere. The guest then reads the public PR back without credentials and checks its author, base and head `SHA`.
- **Direct credential delivery into a guest** (untested). Placing GitHub credentials in a guest has not been exercised. Whatever path is used, credentials never go into the image, seed, `STATE`, environment files, a copied home directory, or an agent prompt.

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
- `cmp engineering.md ~/.claude/CLAUDE.md` and `cmp engineering.md ~/.codex/AGENTS.md` print nothing; `claude auth status` and `codex login status` report signed in.

**Workflow**, as `ducklab`, on a real assignment. Paths are absolute. Handoffs live in `HANDOFFS=$HOME/handoffs/ISSUE`, outside every worktree; the Writer works in `WRITER_WT` and the Reviewer in `REVIEW_WT`, both worktrees of `~/ducklab`.

Both roles run as detached user services with the same Claude command:

- `--setting-sources user,project` keeps the guest policy and the repository `AGENTS.md`.
- `--permission-mode auto` is ordinary Claude auto mode, as the owner approved; never `bypassPermissions`.
- `--strict-mcp-config` with no `--mcp-config` loads no MCP servers.
- `--settings '{"enabledPlugins":{"mattpocock-skills@mattpocock":true}}'` enables the approved project skills explicitly, since `local` settings are not loaded.
- `--setenv CLAUDE_CODE_DISABLE_AUTO_MEMORY=1` turns off auto memory for that unit only.

1. **Writer.** Scotty writes `$HANDOFFS/writer.md`, then:

   ```sh
   systemd-run --user --unit ducklab-writer-ISSUE --working-directory "$WRITER_WT" \
     --setenv CLAUDE_CODE_DISABLE_AUTO_MEMORY=1 \
     -p StandardInput=file:"$HANDOFFS/writer.md" \
     claude -p --output-format json --effort medium --setting-sources user,project \
       --permission-mode auto --strict-mcp-config \
       --settings '{"enabledPlugins":{"mattpocock-skills@mattpocock":true}}'
   ```

   Evidence: `systemctl --user status ducklab-writer-ISSUE`; `systemctl --user show ducklab-writer-ISSUE -p Environment` listing `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`; `journalctl --user -u ducklab-writer-ISSUE` holding the result and its `session_id`.
2. **Reconnect.** Close every interactive SSH session (keep egress up), reconnect, and show the unit still running or finished with its journal intact.
3. **Fresh Reviewer.** Scotty writes `$HANDOFFS/reviewer.md` from the assignment or spec and the exact `SHA` only: no Writer conversation, transcript, output or memory. Then `git -C ~/ducklab worktree add --detach "$REVIEW_WT" SHA`, and start `ducklab-reviewer-ISSUE` with the Writer's command, changing only the unit name, `--working-directory "$REVIEW_WT"` and `StandardInput=file:"$HANDOFFS/reviewer.md"`; never `--resume`, `--continue` or `--fork-session`. Evidence: a `session_id` different from the Writer's; the unit's `Environment` listing `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`; `git -C "$REVIEW_WT" rev-parse HEAD` equal to `SHA` with `git -C "$REVIEW_WT" status --porcelain` empty.
4. **PR head.** The PR's head equals the reviewed `SHA`: for public projects, the preflight and verify checks in [`public-pr-publication.md`](public-pr-publication.md); for this repository, the `gh pr view` check in [Publishing a result](#publishing-a-result).
5. **Reboot.** `ssh -F STATE/ssh_config ducklab-admin sudo systemctl reboot`. Before any `ducklab` login or egress, as the admin:

   ```sh
   ssh -F STATE/ssh_config ducklab-admin \
     'loginctl show-user ducklab -p Linger -p State; systemctl is-active "user@$(id -u ducklab).service";
      sudo journalctl -b -1 _SYSTEMD_USER_UNIT=ducklab-writer-ISSUE.service -o cat | tail -n 3'
   ```

   Expected: `Linger=yes`, `State=lingering` and `active` (the user manager is up with nobody logged in), and the Writer's last lines from the previous boot. Use the `_SYSTEMD_USER_UNIT=` match: `--user-unit` returned nothing for root in a live guest. Then reconnect against the same pinned key, restart egress, and run `sanity`, proving the environment comes back from `environment.d` alone.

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
- Publication of a public project PR used the spare-guest path above. The PR had the expected author, base and approved head. The guest verified it without credentials.
- [Publishing a result](#publishing-a-result) and its head check passed on the host for a PR in this repository.

Not claimed: publication without the coordinator, a hosted CI result, the skills plugin invoked in each role, or the optional tools.

Still open:

- The end-to-end trial on a guest booted with the updated launch.
- Direct credential delivery into a guest.
- Optional Herdr, Glow and project viewers on a fresh guest.
