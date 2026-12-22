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

## Child environment and exit status

The command inherits the launcher's environment, which is your environment plus the launcher's additions to `PATH` and its proxy defaults. Its standard output and standard error are merged into one stream. The launcher exits with the command's status: 127 if the command is not found, 126 if it can't be executed, and 128 + N if signal N killed it. The final marker line is `PASS · exit 0` or `FAIL · exit STATUS`.

## Processes that outlive the command

When the command ends, the launcher waits up to a second for its descendants to finish. If any are still running, even in their own session, it names them just before the result line:

```text
[2026-01-01 12:00:00 CST] #12 writer 0123456789ab LEFTOVER 1 process still running: 4242 ffmpeg
[2026-01-01 12:00:00 CST] #12 writer 0123456789ab PASS · exit 0 · 8.1s
```

The launcher doesn't stop them, and the exit status is still the command's own. It records them in the project's `leftovers.jsonl`, and the [parking check](operations.md#parking-check) blocks until they are gone. Stop the ones you own, and fix the test that left them behind.

To see these processes, the launcher becomes the parent of any descendant whose own parent exits while the command runs, in place of PID 1 or the user's service manager. Two cases are not caught: a launcher that is itself killed or interrupted with Ctrl+C records nothing, and a leftover that still holds the command's output open keeps the launcher waiting, as before.

## `--isolated-gocache`

By default, logged commands use whatever Go build cache they would normally use. With `--isolated-gocache`, the launcher creates a fresh, empty directory with mode `0700` for this run only. It creates the directory under the project's runtime state, at `~/.local/state/ducklab/projects/NAME/gocache/`, and sets `GOCACHE` to it in the command's environment. The run log records it:

```text
[2026-01-01 12:00:00 CST] #12 writer 0123456789ab GOCACHE /home/user/.local/state/ducklab/projects/example/gocache/0123456789ab-k2j4x9 (isolated, fresh, removed after the run)
```

Use it when a result must not depend on earlier builds, such as when checking a clean build or test run. The shared cache is neither read nor changed.

The cache reaches only processes that inherit the environment. A child that builds its own environment from scratch, such as with `env -i`, falls back to its own default cache. A child that sets `GOCACHE` itself also uses that value instead.

### Cleanup scope

The launcher removes the private cache when the command finishes, whether the command succeeds, fails, can't start, or is interrupted with Ctrl+C. Removal covers only that run's directory. Some cases are out of scope:

- If the launcher itself is killed, for example with `SIGKILL`, `SIGTERM`, or a closed terminal, its directory stays behind.
- A background process that outlives the command can still write to the directory while it is being removed, or recreate files in it after the removal.

When no isolated run is active, any directory left under `gocache/` is safe to delete:

```sh
rm -rf ~/.local/state/ducklab/projects/example/gocache/*
```

## Tests

`tests/test_project_log.py` covers this behavior using real Git checkouts and linked worktrees in a throwaway `HOME`. Only synthetic `sh` commands are logged, plus `go env` when Go is on `PATH`.

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover -s tests
```
