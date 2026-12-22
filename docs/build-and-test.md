# Logged build and test commands

`ducklab-project log` runs one command, streams its output, and records it in the project's **Build & Test** view and in a per-run log that `build-log ID` replays. This page covers where a logged command runs and the options that change it. The examples use a project named `example` with its primary checkout at `~/example`.

```sh
ducklab-project [--project NAME] log ISSUE ACTOR [--scratch] [--isolated-gocache] -- COMMAND [ARGS...]
```

## Flag placement

- `--project NAME` comes first, before `log`. Without it, the launcher uses the project of the open Ducklab Herdr session, or else the default project.
- `--scratch` and `--isolated-gocache` go between `ACTOR` and `--`, in either order. Each one can appear only once.
- Everything after the first `--` is the command, passed through unchanged. If the command itself has arguments such as `--scratch` or `--`, they stay with the command.

The launcher refuses an unknown, duplicate, or misplaced option, or a missing command, before it runs anything.

```sh
cd ~/example
ducklab-project --project example log '#12' writer -- go test ./...
ducklab-project --project example log '#12' writer --isolated-gocache -- go test ./...
```

## Where the command runs

The command runs in the directory you start it from. The launcher never changes directory for you. It records that directory, shell-quoted, as a `cwd ...` line before the command:

```text
[2026-01-01 12:00:00 CST] #12 writer 0123456789ab cwd /home/user/example/pkg
[2026-01-01 12:00:00 CST] #12 writer 0123456789ab $ go test ./...
```

Without `--scratch`, that directory must be inside the selected project's primary checkout or one of its linked worktrees (for example, a worktree created with `git worktree add`). The same check applies whether you chose the project with `--project`, through the Herdr session, or by default. From anywhere else, including another project's checkout or a directory outside Git, the launcher refuses and runs nothing:

```text
Ducklab: /home/user/other is not in a example checkout or worktree; cd into one, or pass --scratch from a directory outside every Git checkout
```

**Changed behavior:** Earlier versions handled a wrong directory silently. If you named the project or used it from a Herdr session, the command ran in the primary checkout. If the project was the default, it ran wherever you were. Now that case is an error: `cd` into the checkout or worktree you mean to test, or use `--scratch`.

### `--scratch`

`--scratch` runs a command that belongs in no checkout, such as a throwaway experiment in a temporary directory. The launcher allows it only when Git itself reports that the current directory is outside every repository. Git runs with no inherited `GIT_*` variables and may look past filesystem boundaries. If Git can't prove this, the launcher refuses and names the reason. Examples are a directory inside any checkout, Git missing or timing out, a repository Git considers unsafe (dubious ownership), or any other unexpected Git result.

```sh
cd "$(mktemp -d)"
ducklab-project --project example log '#12' writer --scratch -- sh -c 'go version'
```

### Inherited Git overrides

The launcher refuses to run any logged command, with or without `--scratch`, if one of these variables is set in its environment, even to an empty value:

`GIT_DIR`, `GIT_WORK_TREE`, `GIT_COMMON_DIR`, `GIT_INDEX_FILE`, `GIT_OBJECT_DIRECTORY`, `GIT_ALTERNATE_OBJECT_DIRECTORIES`, `GIT_NAMESPACE`, `GIT_IMPLICIT_WORK_TREE`, `GIT_SHALLOW_FILE`, `GIT_GRAFT_FILE`, `GIT_REPLACE_REF_BASE`.

These variables would point the command's Git at a different repository or a different state than the directory the launcher checked. Even an empty value matters: with `GIT_INDEX_FILE=` set, `git status` compares the work tree against an empty index. Unset these variables and run from the checkout itself. Other Git settings pass through unchanged, such as `GIT_AUTHOR_NAME` or `GIT_CONFIG_COUNT` with its keys and values.

## Source and toolchain evidence

Every run records what it tested and with what, just before the command starts and after it ends:

```text
[...] #12 writer 0123456789ab $ go test ./...
[...] #12 writer 0123456789ab SOURCE start HEAD <commit> clean · files <tree> · worktree /home/user/example
[...] #12 writer 0123456789ab TOOLCHAIN /opt/go/bin/go: go version go1.27.5 linux/amd64 · matches mise.toml go 1.27.5
[...] #12 writer 0123456789ab SOURCE end unchanged
```

- **`HEAD`** is the full commit. **`files`** is the Git tree of the worktree's content as Git would commit it: tracked files, staged or not, plus new files that Git doesn't ignore.
- **`modified`** replaces `clean` when that content or the index differs from the commit, and adds **`index`**, the tree of what is staged (`unmerged` during a conflict). `HEAD` and `files` together identify the exact uncommitted diff. If that work is then committed whole, `git rev-parse COMMIT^{tree}` prints the same `files` ID.
- **`SOURCE end`** is `unchanged`, or `CHANGED` with the new identity.
- **`TOOLCHAIN`** is the tool that the command will run, asked for its version in the command's own directory and environment, and compared with the root `mise.toml` pin when there is one. Go is asked with downloads turned off and every tool with its proxies closed, so a Go toolchain that isn't installed is reported, not fetched. A custom shim that installs versions itself and ignores the proxy settings is outside that protection: put the real tool on `PATH` instead.
- **`NOT RECORDED`** and **`NOT VERIFIED`** give the reason that a fact is missing.

These lines never stop a command or change its result, exit status or duration. A `PASS` with a `MISMATCH` is still a `PASS`, and doesn't qualify a candidate that needs the pin.

### Qualifying runs

A run is evidence for candidate `SHA` when all of these hold:

1. `SOURCE start` names `HEAD SHA clean`, or its `files` equals `git rev-parse SHA^{tree}`. For a check that reads Git history or the index, only `HEAD SHA clean` will do.
2. `SOURCE end` is `unchanged`.
3. `TOOLCHAIN` shows the version the check requires, with no `MISMATCH` against a pin that applies.
4. It ended in the result the check needs.
5. The command tested the recorded worktree, and none of the [limits below](#what-the-record-cant-show) affects the check. Otherwise, add evidence that covers the gap, or repeat the check without it.

Before the first qualifying run, log the tool's own version command with the same prefix, such as `env PATH=... GOTOOLCHAIN=local go version`, and correct the environment until `TOOLCHAIN` is right. The launcher puts its default tools first on `PATH`, so select another toolchain after `--`.

The launcher can name `go`, `python` and `node`, run directly or behind plain `env NAME=VALUE ...`. Anything else, such as `sh -c`, `timeout` or `env -i`, is `NOT VERIFIED`, and so is `go` with `-C DIR` or `MODULE@VERSION`, which can select another toolchain. For those, `cd` into the directory first, run the tool directly, or have the script print the versions it uses into the log.

A run that misses a condition keeps its record and result. Cite it as excluded, with the reason and its replacement's run ID. Runs from before these lines existed need their source and toolchain established another way, or a repeat.

### What the record can't show

Judge these against the check in question:

- **Git's view of a file, not its bytes on disk.** `clean` and `files` see content after line-ending normalization and clean filters, such as Git LFS, and miss mode changes where `core.fileMode` is off. Files can differ on disk under the same ID. When a check depends on exact bytes, line endings or modes, don't rely on these lines alone: record those facts in a logged check as well.
- **Sparse checkouts.** Paths that sparse mode leaves off the disk can still count as present, so a run can read `clean` without them. When `git config core.sparseCheckout` prints `true`, or `git ls-files -t` marks any path `S`, these lines alone don't qualify a run: use a full checkout, or show in a logged check that the test needs none of the omitted paths.
- **Partial clones.** The source is read from local objects only. If one is missing, the line is `NOT RECORDED` and nothing is fetched. The logged command's own Git can still fetch.
- **Ignored files**, including generated code, build output and local configuration that Git ignores, aren't in `files`, and neither are empty directories.
- **Submodules and nested repositories** count by their commit, not by uncommitted work inside them.
- **External inputs**: module and build caches, system libraries, services, environment variables and data outside the worktree.
- **Another directory.** The record is of the worktree the run started in. A command that moves (`sh -c 'cd ...'`, `env -C`, `go -C`, `git -C`, `make -C`) or is given outside paths may test something else. Elsewhere in the same worktree, the source lines still apply. In another worktree or repository they don't: start the run there.
- **Concurrent edits**: the source is read just before and after the run. A file changed and restored in between goes unseen, as does what a leftover process writes later. Use a worktree that nothing else is editing.
- **Tools behind the tool**, such as a C compiler, and a tool replaced during the run.

## Child environment and exit status

The command inherits the launcher's environment, which is your environment plus the launcher's additions to `PATH` and its proxy defaults. Its standard output and standard error are merged into one stream. The launcher exits with the command's status: 127 if the command is not found, 126 if it can't be executed (no permission, or not an executable format), and 128 + N if signal N killed it or [interrupted the launcher](#interrupted-and-unclosed-runs). The final marker line is `PASS · exit 0` or `FAIL · exit STATUS`.

## Processes that outlive the command

The launcher's result follows the command itself, not its output. Once the command ends, anything it left running has up to two seconds to finish and close the output. Output written by then is kept. Any descendant still running, even in its own session or another directory, is named just before the result line:

```text
[2026-01-01 12:00:00 CST] #12 writer 0123456789ab LEFTOVER 1 process still running: 4242 ffmpeg
[2026-01-01 12:00:00 CST] #12 writer 0123456789ab PASS · exit 0 · 8.1s
```

The launcher doesn't stop these processes, and the exit status is still the command's own. It records them in the project's `leftovers.jsonl`, and the [parking check](operations.md#parking-check) blocks until they are gone. Stop the ones you own, and fix the test that left them behind. If a survivor still had the output open, the line says so: nothing it writes later is captured, and its next write to that output fails.

**Changed behavior:** Earlier versions waited for as long as anything held the output open. A command that ends while a background helper is still producing output you need must now wait for that helper itself.

To see these processes, the launcher becomes the parent of any descendant whose own parent exits while the command runs, in place of PID 1 or the user's service manager.

### Interrupted and unclosed runs

Ctrl+C, `SIGTERM` and a closed terminal (`SIGHUP`) end the run early. The launcher doesn't pass the signal on. It allows the same two seconds, records whatever is still running, including the command itself, and exits with 128 + N:

```text
[2026-01-01 12:00:00 CST] #12 writer 0123456789ab INTERRUPTED by SIGTERM
[2026-01-01 12:00:00 CST] #12 writer 0123456789ab LEFTOVER 1 process still running: 4243 go
[2026-01-01 12:00:00 CST] #12 writer 0123456789ab FAIL · exit 143 · 3.2s
```

Nothing can record a result for a launcher stopped by `SIGKILL`, a crash or a power loss. So each run has a small file in the project's `open-runs/` directory from before its command starts until its result is recorded. A file left behind blocks parking. The launcher also leaves one, with an `UNRESOLVED` line, when something held the output open but could not be identified.

To clear an unclosed run, first find out what it left:

1. Read what it did: `ducklab-project --project NAME build-log RUN_ID`.
2. Look for its processes. The parking check shows whether the command itself is still running, and `ducklab-health park NAME` lists orphans outside the project. Stop only what you can identify as that run's.
3. Record the decision under the run's own issue:

   ```sh
   ducklab-project --project example adjudicate '#12' writer 0123456789ab 'launcher killed by the runtime limit; no processes left'
   ```

This refuses while the launcher or its command is still running. It appends an `ADJUDICATED` line to the original log, moves the run's file to `adjudicated-runs/`, and changes nothing else. An adjudicated run has no result and never counts as a pass: repeat the check, and link the replacement as [Capture recovery](#capture-recovery) requires. Don't delete files from `open-runs/` by hand.

## Capture recovery

The procedure for a [capture defect](../engineering.md#capture-recovery): a run that skipped `ducklab-project log` or masked its command's exit status. The policy defines the defect and when it is a genuine stop instead.

1. Keep the original runs, output and every genuine failure they show, unedited.
2. Record the invalid result in the assignment evidence as excluded from qualifying evidence.
3. Repeat only the affected checks through `ducklab-project log`, each exiting with its command's actual status, and link each excluded result to its replacement run ID.
4. When a review relied on an excluded result, or its independence or validity otherwise needs re-establishing, start a fresh independent Reviewer round on the exact head.

Done when every excluded result links to a valid replacement, every genuine failure stays recorded and is dispositioned as a finding, and every review that step 4 requires carries an exact-head verdict from a fresh independent Reviewer round.

## `--isolated-gocache`

By default, logged commands use whatever Go build cache they would normally use. With `--isolated-gocache`, the launcher creates a fresh, empty directory with mode `0700` for this run only. It creates the directory under the project's runtime state, at `~/.local/state/ducklab/projects/NAME/gocache/`, and sets `GOCACHE` to it in the command's environment. The run log records it:

```text
[2026-01-01 12:00:00 CST] #12 writer 0123456789ab GOCACHE /home/user/.local/state/ducklab/projects/example/gocache/0123456789ab-k2j4x9 (isolated, fresh, removed after the run)
```

Use it when a result must not depend on earlier builds, such as when checking a clean build or test run. The shared cache is neither read nor changed.

Every logged run also shares a lock that keeps [Go build cache maintenance](operations.md#go-build-cache) from cleaning the shared cache under it. If a clean is already in progress, the run prints `WAITING for a Go build cache cleanup to finish` and starts right after it.

The cache reaches only processes that inherit the environment. A child that builds its own environment from scratch, such as with `env -i`, falls back to its own default cache. A child that sets `GOCACHE` itself also uses that value instead.

### Cleanup scope

The launcher removes the private cache when the command finishes, whether the command succeeds, fails, can't start, or is interrupted by one of the signals above. Removal covers only that run's directory. Some cases are out of scope:

- If the launcher itself is killed, for example with `SIGKILL`, its directory stays behind.
- A background process that outlives the command can still write to the directory while it is being removed, or recreate files in it after the removal.

`ducklab-maintain retention audit` lists what an ended run left under `gocache/`, and an [approved plan](operations.md#removing-worktrees) removes it.

## Tests

`tests/test_project_log.py` covers this behavior using real Git checkouts and linked worktrees in a throwaway `HOME`. Only synthetic `sh` commands are logged, plus `go env` when Go is on `PATH`.

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover -s tests
```
