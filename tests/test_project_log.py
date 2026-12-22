"""Black-box tests for `ducklab-project log` in a throwaway HOME with real Git checkouts."""

import fcntl
import os
from pathlib import Path
import shlex
import shutil
import signal
import subprocess
import tempfile
import unittest

LAUNCHER = Path(__file__).resolve().parent.parent / "bin" / "ducklab-project"
PROJECT = "sample"


def git(*args, cwd):
    subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                    "-c", "commit.gpgsign=false", *args],
                   cwd=cwd, check=True, capture_output=True)


class Fixture:
    """HOME with a primary checkout of PROJECT, one linked worktree, another project and a scratch dir."""

    def __init__(self):
        self.root = Path(tempfile.mkdtemp(prefix="ducklab-log-test-")).resolve()
        self.home = self.root / "home"
        self.repo = self.home / PROJECT
        self.repo.mkdir(parents=True)
        git("init", "-q", "-b", "main", cwd=self.repo)
        git("commit", "-q", "--allow-empty", "-m", "base", cwd=self.repo)
        self.worktree = self.home / "worktrees" / "sample-work"
        git("worktree", "add", "-q", "-b", "work", str(self.worktree), cwd=self.repo)
        self.other = self.home / "other"
        self.other.mkdir()
        git("init", "-q", "-b", "main", cwd=self.other)
        self.scratch = self.root / "scratch"
        self.scratch.mkdir()
        self.probe = self.root / "probe"
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith(("HERDR_", "GIT_", "DUCKLAB_", "GOCACHE"))}
        self.env.update(HOME=str(self.home), PROBE=str(self.probe), GIT_CEILING_DIRECTORIES=str(self.root))

    def cleanup(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def checkout(self, name):
        """Another primary checkout at ~/NAME (for the implicit ddsonic default)."""
        path = self.home / name
        path.mkdir()
        git("init", "-q", "-b", "main", cwd=path)
        git("commit", "-q", "--allow-empty", "-m", "base", cwd=path)
        return path

    def fake_git(self, directory, status, stderr):
        """A `git` first on the launcher's PATH that fails as given for DIRECTORY only."""
        bin_dir = self.home / ".local/bin"
        bin_dir.mkdir(parents=True, exist_ok=True)
        real = shutil.which("git")
        (bin_dir / "git").write_text(f"""#!/bin/sh
if [ "$1" = -C ] && [ "$2" = {shlex.quote(str(directory))} ]; then
  printf '%s\\n' {shlex.quote(stderr)} >&2
  exit {status}
fi
exec {shlex.quote(real)} "$@"
""")
        (bin_dir / "git").chmod(0o755)

    def log(self, cwd, *options, command=("sh", "-c", 'pwd -P > "$PROBE"'), project=PROJECT):
        prefix = ["--project", project] if project else []
        return subprocess.run([str(LAUNCHER), *prefix, "log", "#1", "writer", *options, "--", *command],
                              cwd=cwd, env=self.env, capture_output=True, text=True, timeout=60)

    def build_log(self, project=PROJECT):
        return (self.home / ".local/state/ducklab/projects" / project / "build.log").read_text()


class ScopedLogDirectoryTest(unittest.TestCase):
    def setUp(self):
        self.fixture = Fixture()
        self.addCleanup(self.fixture.cleanup)

    def test_refuses_another_projects_checkout_instead_of_running_in_the_primary(self):
        result = self.fixture.log(self.fixture.other)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(str(self.fixture.other), result.stderr)
        self.assertFalse(self.fixture.probe.exists(), "the command must not run anywhere")

    def test_runs_where_invoked_in_the_primary_or_a_linked_worktree_and_logs_it(self):
        for checkout in (self.fixture.worktree, self.fixture.repo):
            with self.subTest(checkout=checkout):
                inside = checkout / "pkg"
                inside.mkdir()
                result = self.fixture.log(inside)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.fixture.probe.read_text().strip(), str(inside))
                self.assertIn(f"cwd {inside}\n", result.stdout)
                self.assertIn(f"cwd {inside}\n", self.fixture.build_log())

    def test_a_non_git_directory_needs_an_explicit_scratch(self):
        refused = self.fixture.log(self.fixture.scratch)
        self.assertEqual(refused.returncode, 1, refused.stdout)
        self.assertFalse(self.fixture.probe.exists())

        result = self.fixture.log(self.fixture.scratch, "--scratch")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.fixture.probe.read_text().strip(), str(self.fixture.scratch))
        self.assertIn(f"cwd {self.fixture.scratch}\n", self.fixture.build_log())

    def test_scratch_never_accepts_a_checkout(self):
        for checkout in (self.fixture.other, self.fixture.worktree, self.fixture.repo):
            with self.subTest(checkout=checkout):
                result = self.fixture.log(checkout, "--scratch")
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn("outside every Git checkout", result.stderr)
                self.assertFalse(self.fixture.probe.exists())

    def test_scratch_fails_closed_when_git_cannot_prove_the_directory_is_outside_every_checkout(self):
        for status, stderr in ((128, f"fatal: detected dubious ownership in repository at '{self.fixture.scratch}'"),
                               (127, "git: not found"),
                               (128, "fatal: not a git repository (or any parent up to mount point /)")):
            with self.subTest(stderr=stderr):
                self.fixture.fake_git(self.fixture.scratch, status, stderr)
                result = self.fixture.log(self.fixture.scratch, "--scratch")
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn("--scratch cannot confirm", result.stderr)
                self.assertIn(stderr, result.stderr)
                self.assertFalse(self.fixture.probe.exists())

    def test_logged_cwd_is_shell_quoted(self):
        inside = self.fixture.worktree / "dir with 'quote"
        inside.mkdir()
        result = self.fixture.log(inside)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.fixture.probe.read_text().strip(), str(inside))
        self.assertIn(f"cwd {shlex.quote(str(inside))}\n", self.fixture.build_log())
        self.assertEqual(shlex.split(self.fixture.build_log().split(" cwd ", 1)[1].splitlines()[0]), [str(inside)])


class ChildExitTest(unittest.TestCase):
    def setUp(self):
        self.fixture = Fixture()
        self.addCleanup(self.fixture.cleanup)

    def test_child_status_is_returned_and_marked(self):
        for command, status in ((("sh", "-c", "exit 3"), 3),
                                (("ducklab-no-such-command",), 127),
                                (("sh", "-c", "kill -9 $$"), 137)):
            with self.subTest(command=command):
                result = self.fixture.log(self.fixture.worktree, command=command)
                self.assertEqual(result.returncode, status, result.stderr)
                self.assertIn(f"FAIL · exit {status} ·", result.stdout)
        result = self.fixture.log(self.fixture.worktree, command=("true",))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("PASS · exit 0 ·", result.stdout)

    def test_a_file_the_kernel_cannot_execute_is_126_and_closes_the_run(self):
        script = self.fixture.root / "no-shebang"
        script.write_text("echo never\n")
        script.chmod(0o755)
        result = self.fixture.log(self.fixture.worktree, command=(str(script),))
        self.assertEqual(result.returncode, 126, result.stderr)
        self.assertIn(f"Could not execute: {script}", result.stdout)
        self.assertIn("FAIL · exit 126 ·", result.stdout)
        self.assertEqual(list((self.fixture.home / ".local/state/ducklab/projects" / PROJECT / "open-runs").iterdir()), [])


class GoCacheLockTest(unittest.TestCase):
    """A logged run shares the Go cache lock, so an exclusive cleanup never starts or continues under it."""

    def setUp(self):
        self.fixture = Fixture()
        self.addCleanup(self.fixture.cleanup)
        self.lock = self.fixture.home / ".local/state/ducklab/gocache.lock"

    def test_a_run_holds_the_lock_shared_so_runs_overlap_but_cleanup_cannot(self):
        command = ("sh", "-c", 'flock -n -s "$LOCK" true && echo shared-ok; flock -n -x "$LOCK" true || echo cleanup-kept-out')
        self.fixture.env["LOCK"] = str(self.lock)
        result = self.fixture.log(self.fixture.worktree, command=command)
        self.assertIn("\nshared-ok\ncleanup-kept-out\n", result.stdout)
        with self.lock.open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)  # released with the run

    def test_a_run_waits_for_a_cleanup_and_can_be_interrupted_while_it_waits(self):
        self.lock.parent.mkdir(parents=True)
        argv = [str(LAUNCHER), "--project", PROJECT, "log", "#1", "writer", "--", "touch", str(self.fixture.probe)]
        for interrupt in (False, True):
            with self.subTest(interrupt=interrupt), self.lock.open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                process = subprocess.Popen(argv, cwd=self.fixture.worktree, env=self.fixture.env,
                                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
                self.addCleanup(process.stdout.close)
                self.addCleanup(process.kill)
                while "WAITING" not in (line := process.stdout.readline()):
                    self.assertTrue(line, "the run never said it was waiting")
                self.assertFalse(self.fixture.probe.exists())
                if interrupt:
                    process.send_signal(signal.SIGTERM)
                else:
                    fcntl.flock(lock, fcntl.LOCK_UN)
                output, _ = process.communicate(timeout=15)
                self.assertEqual(process.returncode, 143 if interrupt else 0, output)
                self.assertEqual(self.fixture.probe.exists(), not interrupt)
                self.fixture.probe.unlink(missing_ok=True)


    def test_the_source_is_read_after_the_wait_and_the_command_is_logged_before_it(self):
        self.lock.parent.mkdir(parents=True)
        argv = [str(LAUNCHER), "--project", PROJECT, "log", "#1", "writer", "--", "ducklab-no-such-command"]
        with self.lock.open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            process = subprocess.Popen(argv, cwd=self.fixture.worktree, env=self.fixture.env,
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            self.addCleanup(process.stdout.close)
            self.addCleanup(process.kill)
            before = ""
            while "WAITING" not in before:
                line = process.stdout.readline()
                self.assertTrue(line, "the run never said it was waiting")
                before += line
            (self.fixture.worktree / "edited").write_text("during the wait\n")
            fcntl.flock(lock, fcntl.LOCK_UN)
            output, _ = process.communicate(timeout=15)
        self.assertIn(" $ ducklab-no-such-command\n", before)
        self.assertRegex(output, r" SOURCE start HEAD \w+ modified ")
        self.assertIn(" SOURCE end unchanged\n", output)
        self.assertRegex(output.splitlines()[-1], r" FAIL · exit 127 · 0\.0s$")


class ImplicitProjectDirectoryTest(unittest.TestCase):
    """Without --project, the default and the Herdr session's project get the same directory check."""

    def setUp(self):
        self.fixture = Fixture()
        self.addCleanup(self.fixture.cleanup)

    def assert_refused(self, cwd, *options):
        result = self.fixture.log(cwd, *options, project=None)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertFalse(self.fixture.probe.exists(), "the command must not run anywhere")
        return result

    def assert_runs(self, cwd, *options, project):
        result = self.fixture.log(cwd, *options, project=None)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.fixture.probe.read_text().strip(), str(cwd))
        self.assertIn(f"cwd {cwd}\n", self.fixture.build_log(project))
        self.fixture.probe.unlink()

    def test_default_ddsonic_outside_herdr_is_checked(self):
        ddsonic = self.fixture.checkout("ddsonic")
        self.assertIn("not in a ddsonic checkout", self.assert_refused(self.fixture.repo).stderr)
        self.assert_refused(self.fixture.other)
        self.assert_refused(self.fixture.scratch)
        self.assert_runs(ddsonic, project="ddsonic")
        self.assert_runs(self.fixture.scratch, "--scratch", project="ddsonic")

    def test_herdr_session_project_is_checked(self):
        self.fixture.env.update(HERDR_ENV="1", HERDR_CONFIG_PATH=str(
            self.fixture.home / ".local/state/ducklab/projects" / PROJECT / "herdr.toml"))
        self.assert_refused(self.fixture.other)
        self.assert_refused(self.fixture.scratch)
        self.assert_runs(self.fixture.worktree, project=PROJECT)
        self.assert_runs(self.fixture.scratch, "--scratch", project=PROJECT)


GIT_OVERRIDES = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
                 "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE", "GIT_IMPLICIT_WORK_TREE",
                 "GIT_SHALLOW_FILE", "GIT_GRAFT_FILE", "GIT_REPLACE_REF_BASE")


class GitOverrideTest(unittest.TestCase):
    def setUp(self):
        self.fixture = Fixture()
        self.addCleanup(self.fixture.cleanup)

    def test_inherited_repository_overrides_are_refused_on_normal_and_scratch_runs(self):
        target = str(self.fixture.other / ".git")
        for variable in GIT_OVERRIDES:
            for cwd, options in ((self.fixture.worktree, ()), (self.fixture.scratch, ("--scratch",))):
                with self.subTest(variable=variable, scratch=bool(options)):
                    self.fixture.env[variable] = target
                    try:
                        result = self.fixture.log(cwd, *options)
                    finally:
                        del self.fixture.env[variable]
                    self.assertEqual(result.returncode, 1, result.stdout)
                    self.assertIn(f"inherited Git repository overrides: {variable};", result.stderr)
                    self.assertFalse(self.fixture.probe.exists())

    def test_empty_overrides_are_refused_before_git_runs(self):
        # An empty value still changes behavior: GIT_INDEX_FILE='' makes git status use an empty index.
        command = ("sh", "-c", 'git status --porcelain > "$PROBE"')
        for variable in GIT_OVERRIDES:
            for cwd, options in ((self.fixture.worktree, ()), (self.fixture.scratch, ("--scratch",))):
                with self.subTest(variable=variable, scratch=bool(options)):
                    self.fixture.env[variable] = ""
                    try:
                        result = self.fixture.log(cwd, *options, command=command)
                    finally:
                        del self.fixture.env[variable]
                    self.assertEqual(result.returncode, 1, result.stdout)
                    self.assertIn(f"inherited Git repository overrides: {variable};", result.stderr)
                    self.assertFalse(self.fixture.probe.exists())

    def test_unrelated_git_settings_pass_through(self):
        self.fixture.env.update(GIT_AUTHOR_NAME="Kept Author",
                                GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="user.name", GIT_CONFIG_VALUE_0="Kept")
        command = ("sh", "-c", 'printf "%s|%s|%s\\n" "$GIT_AUTHOR_NAME" "$(git config user.name)" '
                               '"$(git rev-parse --show-toplevel)" > "$PROBE"')
        result = self.fixture.log(self.fixture.worktree, command=command)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.fixture.probe.read_text().strip(), f"Kept Author|Kept|{self.fixture.worktree}")

def output(*args, cwd):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


class SourceEvidenceTest(unittest.TestCase):
    """A run records which source it started from, and whether that was still the source when it ended."""

    def setUp(self):
        self.fixture = Fixture()
        self.addCleanup(self.fixture.cleanup)
        self.work = self.fixture.worktree
        for name in ("staged", "unstaged", "deleted"):
            (self.work / name).write_text("base\n")
        (self.work / ".gitignore").write_text("ignored\n")
        self.commit("files")

    def commit(self, message):
        git("add", "-A", cwd=self.work)
        git("commit", "-q", "-m", message, cwd=self.work)

    def source(self, moment, *command, cwd=None):
        result = self.fixture.log(cwd or self.work, command=command or ("true",))
        self.assertIn(f" SOURCE {moment} ", result.stdout, result.stderr)
        line = next(line for line in result.stdout.splitlines() if f" SOURCE {moment} " in line)
        self.assertIn(line + "\n", self.fixture.build_log())
        return line.partition(f" SOURCE {moment} ")[2]

    def test_a_clean_checkout_is_its_full_commit_and_tree(self):
        head, tree = output("rev-parse", "HEAD", "HEAD^{tree}", cwd=self.work).split()
        self.assertEqual(self.source("start"), f"HEAD {head} clean · files {tree} · worktree {self.work}")

    def test_uncommitted_work_is_identified_by_the_tree_that_committing_it_gives(self):
        head = output("rev-parse", "HEAD", cwd=self.work)
        (self.work / "staged").write_text("staged\n")
        git("add", "staged", cwd=self.work)
        (self.work / "unstaged").write_text("unstaged\n")
        (self.work / "deleted").unlink()
        (self.work / "new").write_text("new\n")
        (self.work / "ignored").write_text("ignored\n")
        (self.work / "sub").mkdir()
        before = output("status", "--porcelain", cwd=self.work), output("count-objects", cwd=self.work)
        start = self.source("start", cwd=self.work / "sub")
        self.assertEqual((output("status", "--porcelain", cwd=self.work), output("count-objects", cwd=self.work)), before,
                         "recording leaves the index and object store alone")
        self.commit("all of it")
        tree = output("rev-parse", "HEAD^{tree}", cwd=self.work)
        self.assertIn(f"HEAD {head} modified · files {tree} · index ", start)

    def test_edits_git_was_told_or_led_to_overlook_still_count(self):
        clean = self.source("start")
        git("update-index", "--assume-unchanged", "staged", cwd=self.work)
        (self.work / "staged").write_text("edit\n")
        self.assertNotEqual(self.source("start"), clean)

    def test_a_forced_ignored_file_counts_once_tracked(self):
        (self.work / "ignored").write_text("one\n")
        git("add", "-f", "ignored", cwd=self.work)
        first = self.source("start")
        (self.work / "ignored").write_text("two\n")
        self.assertNotEqual(self.source("start"), first)

    def test_a_conflicted_index_is_named_and_the_files_are_still_identified(self):
        git("checkout", "-q", "-b", "side", cwd=self.work)
        (self.work / "staged").write_text("side\n")
        self.commit("side")
        git("checkout", "-q", "work", cwd=self.work)
        (self.work / "staged").write_text("work\n")
        self.commit("work")
        with self.assertRaises(subprocess.CalledProcessError):
            git("merge", "-q", "side", cwd=self.work)
        self.assertIn("UU staged", output("status", "--porcelain", cwd=self.work))
        self.assertRegex(self.source("start"), r"^HEAD \w+ modified · files \w{40} · index unmerged · ")

    def test_the_end_says_whether_the_source_changed_without_touching_the_result(self):
        self.assertEqual(self.source("end"), "unchanged")
        head = output("rev-parse", "HEAD", cwd=self.work)
        result = self.fixture.log(self.work, command=("sh", "-c", "echo edit > unstaged; exit 3"))
        self.assertEqual(result.returncode, 3)
        self.assertIn(f" SOURCE end CHANGED · HEAD {head} modified · files ", result.stdout)
        self.assertIn(" FAIL · exit 3 · ", result.stdout.splitlines()[-1])
        identity = ("git", "-c", "user.name=test", "-c", "user.email=test@example.invalid")
        self.assertIn("CHANGED", self.source("end", *identity, "commit", "-qam", "during the run"))

    def test_a_survivor_does_not_hide_a_change(self):
        result = self.fixture.log(self.work, command=("sh", "-c", "echo edit > unstaged; sleep 60 >/dev/null 2>&1 & echo pid $!"))
        self.addCleanup(os.kill, int(result.stdout.partition("\npid ")[2].split()[0]), signal.SIGKILL)
        self.assertIn(" SOURCE end CHANGED", result.stdout)
        self.assertIn("LEFTOVER 1 process", result.stdout.splitlines()[-2])

    def test_missing_provenance_is_named_and_the_command_still_runs(self):
        unborn = self.fixture.checkout("unborn")
        git("update-ref", "-d", "HEAD", cwd=unborn)
        result = self.fixture.log(unborn, project="unborn")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(" SOURCE start NOT RECORDED: ", result.stdout)
        self.assertIn(" SOURCE end NOT RECORDED: ", result.stdout)
        scratch = self.fixture.log(self.fixture.scratch, "--scratch")
        self.assertIn(" SOURCE start NOT RECORDED: --scratch", scratch.stdout)


class PartialCloneTest(unittest.TestCase):
    """Reading the source of a checkout with a promisor remote never asks that remote for anything."""

    def setUp(self):
        self.fixture = Fixture()
        self.addCleanup(self.fixture.cleanup)
        origin = self.fixture.checkout("origin")
        for name in ("one", "two"):
            (origin / name).write_text(f"{name}\n")
        git("add", "-A", cwd=origin)
        git("commit", "-q", "-m", "files", cwd=origin)
        git("config", "uploadpack.allowFilter", "true", cwd=origin)
        self.fetches = self.fixture.root / "fetches"
        self.serve = self.fixture.root / "upload-pack"
        self.serve.write_text(f"""#!/bin/sh
echo fetch >> {shlex.quote(str(self.fetches))}
exec git upload-pack "$@"
""")
        self.serve.chmod(0o755)

    def clone(self, *options):
        """~/partial, cloned without file contents from the local origin, noting each later fetch."""
        git("clone", "-q", "--filter=blob:none", *options, f"file://{self.fixture.home / 'origin'}", "partial",
            cwd=self.fixture.home)
        git("config", "remote.origin.uploadpack", str(self.serve), cwd=self.fixture.home / "partial")
        return self.fixture.home / "partial"

    def test_absent_objects_are_not_recorded_or_fetched_and_the_command_can_still_fetch(self):
        partial = self.clone("--no-checkout")
        git("read-tree", "HEAD", cwd=partial)
        script = f"test ! -e {shlex.quote(str(self.fetches))} && git cat-file blob HEAD:one"
        result = self.fixture.log(partial, command=("sh", "-c", script), project="partial")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("\none\n", result.stdout)
        self.assertIn(" SOURCE start NOT RECORDED: ", result.stdout)
        self.assertIn(" SOURCE end NOT RECORDED: ", result.stdout)
        self.assertEqual(self.fetches.read_text(), "fetch\n", "only the command's own")

    def test_a_complete_checkout_is_recorded_from_local_objects(self):
        partial = self.clone()
        (partial / "one").write_text("edited\n")
        result = self.fixture.log(partial, command=("true",), project="partial")
        self.assertRegex(result.stdout, r" SOURCE start HEAD \w+ modified · files \w+ · index \w{40} ")
        self.assertIn(" SOURCE end unchanged\n", result.stdout)
        self.assertFalse(self.fetches.exists())


class ToolchainEvidenceTest(unittest.TestCase):
    """A run names the tool it will execute and compares it with the checkout's mise.toml pin."""

    def setUp(self):
        self.fixture = Fixture()
        self.addCleanup(self.fixture.cleanup)
        self.work = self.fixture.worktree
        self.default = self.tool(self.fixture.home / ".local/bin", "1.27.4")
        self.pinned = self.tool(self.fixture.root / "pinned", "1.27.5")
        self.pin('go = "1.27.5"')

    def tool(self, directory, version):
        """A `go` that reports VERSION and notes what a version probe was allowed to do."""
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "go"
        path.write_text(f"""#!/bin/sh
[ "$1" = version ] || exit 7
echo "${{GOTOOLCHAIN-unset}} $GOPROXY $HTTPS_PROXY $https_proxy [$NO_PROXY$no_proxy]" > "$PROBE"
echo "go version go{version} linux/amd64"
""")
        path.chmod(0o755)
        return path

    def pin(self, line):
        (self.work / "mise.toml").write_text(f"[tools]\n{line}\n")

    def toolchain(self, *command, status=7):
        result = self.fixture.log(self.work, command=command)
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        lines = [line for line in result.stdout.splitlines() if " TOOLCHAIN " in line]
        self.assertEqual(len(lines), 1, result.stdout)
        return lines[0].partition(" TOOLCHAIN ")[2]

    def test_a_tool_other_than_the_pin_is_a_mismatch_and_the_result_is_still_the_commands(self):
        self.assertEqual(self.toolchain("go", "test"),
                         f"{self.default}: go version go1.27.4 linux/amd64 · MISMATCH mise.toml pins go 1.27.5")

    def test_env_assignments_select_the_tool_the_command_will_use(self):
        path = f"PATH={self.pinned.parent}:/usr/bin:/bin"
        self.assertEqual(self.toolchain("env", path, "GOTOOLCHAIN=go1.99", "go", "test"),
                         f"{self.pinned}: go version go1.27.5 linux/amd64 · matches mise.toml go 1.27.5")
        self.assertEqual(self.toolchain(str(self.pinned), "test").partition(":")[0], str(self.pinned))

    def test_the_probe_keeps_the_commands_selection_but_can_fetch_nothing(self):
        self.fixture.env["NO_PROXY"] = "*"
        self.toolchain("env", "GOTOOLCHAIN=go1.99", "GOPROXY=https://proxy.example.invalid", "no_proxy=*", "go", "test")
        dead = "http://127.0.0.1:9"
        self.assertEqual(self.fixture.probe.read_text(), f"go1.99 off {dead} {dead} []\n")

    def test_go_choosing_its_toolchain_from_elsewhere_never_matches_the_pin(self):
        # Go picks the toolchain for the -C directory's module, or for the module named with @, not for this one.
        self.pin('go = "1.27.4"')
        self.assertIn(" matches mise.toml", self.toolchain("go", "test", "-count=1", "-cover"))
        for command in (("go", "-C", "nested", "test"), ("go", "test", "-C", "nested"), ("go", "-C=nested", "test"),
                        ("go", "mod", "tidy", "--C=nested"), ("env", "GOTOOLCHAIN=auto", "go", "--C", "nested", "vet"),
                        (str(self.default), "test", "-C=nested"), ("go", "run", "example.invalid/tool@v1.0.0")):
            with self.subTest(command=command):
                self.assertRegex(self.toolchain(*command), "^NOT VERIFIED: ")

    def test_a_pin_may_name_a_release_line_or_be_absent(self):
        for line, expected in (('go = "1.27"', "matches mise.toml go 1.27"), ('go = "1.2"', "MISMATCH"),
                               ('go = "latest"', "mise.toml pin 'latest' is not an exact version"),
                               ('node = "22"', "no go pin in mise.toml"), ("not toml", "mise.toml unreadable")):
            with self.subTest(line=line):
                self.pin(line)
                self.assertIn(f" · {expected}", self.toolchain("go", "test"))

    def test_what_cannot_be_determined_is_not_verified(self):
        self.assertIn("NOT VERIFIED: sh ", self.toolchain("sh", "-c", "go version", status=0))
        self.assertIn("NOT VERIFIED: env ", self.toolchain("env", "-i", "true", status=0))
        self.assertIn("NOT VERIFIED: ", self.toolchain("ducklab-no-such-command", status=127))
        self.default.write_text("#!/bin/sh\necho 'go: download go1.99: module lookup disabled' >&2\nexit 1\n")
        self.assertEqual(self.toolchain("go", "test", status=1),
                         f"NOT VERIFIED: {self.default}: go: download go1.99: module lookup disabled")

    @unittest.skipUnless(shutil.which("go"), "no Go toolchain on PATH")
    def test_real_go_reports_a_toolchain_it_lacks_instead_of_installing_it(self):
        self.default.unlink()
        (self.work / "go.mod").write_text("module example.invalid/x\ngo 1.99.0\n")
        self.fixture.env.update(GOPATH=str(self.fixture.root / "gopath"), GOPROXY="off")
        self.fixture.env.pop("GOTOOLCHAIN", None)
        self.assertRegex(self.toolchain("go", "version", status=1), r"^NOT VERIFIED: .*go1\.99\.0")
        installed = self.toolchain("env", "GOTOOLCHAIN=local", "go", "version", status=0)
        self.assertRegex(installed, r": go version go1\.\S+ .* · (matches|MISMATCH) ")
        self.assertEqual(list(self.fixture.root.glob("gopath/pkg/mod/golang.org/toolchain*")), [])

    def test_python_reports_its_version(self):
        self.assertRegex(self.toolchain("python3", "-c", "", status=0), r"^/\S+: Python 3\.\S+ · no python pin in mise.toml$")


CACHE_PROBE = ("sh", "-c", 'printf "%s\\n%s\\n%s\\n" "$GOCACHE" "$(stat -c %a "$GOCACHE")" "$(ls -A "$GOCACHE")" > "$PROBE"')


class IsolatedGoCacheTest(unittest.TestCase):
    def setUp(self):
        self.fixture = Fixture()
        self.addCleanup(self.fixture.cleanup)
        self.shared = self.fixture.root / "shared-gocache"
        self.shared.mkdir()
        (self.shared / "warm-entry").touch()
        self.fixture.env["GOCACHE"] = str(self.shared)

    def probe(self, *options):
        result = self.fixture.log(self.fixture.worktree, *options, command=CACHE_PROBE)
        self.assertEqual(result.returncode, 0, result.stderr)
        path, mode, contents = self.fixture.probe.read_text().split("\n")[:3]
        return result, Path(path), mode, contents

    def test_default_keeps_the_ordinary_cache(self):
        result, path, _, contents = self.probe()
        self.assertEqual(path, self.shared)
        self.assertEqual(contents, "warm-entry")
        self.assertNotIn("(isolated", result.stdout)

    def test_opt_in_gives_each_run_a_clean_private_cache_and_removes_it(self):
        result, first, mode, contents = self.probe("--isolated-gocache")
        self.assertNotEqual(first, self.shared)
        self.assertEqual((mode, contents), ("700", ""))
        self.assertIn(f"GOCACHE {first} (isolated, fresh, removed after the run)\n", self.fixture.build_log())
        self.assertFalse(first.exists(), "the private cache is removed after the run")

        _, second, _, _ = self.probe("--isolated-gocache")
        self.assertNotEqual(first, second)
        self.assertEqual(sorted(p.name for p in self.shared.iterdir()), ["warm-entry"])

    def test_private_cache_lives_under_the_projects_runtime_state(self):
        _, path, _, _ = self.probe("--isolated-gocache")
        self.assertEqual(path.parent, self.fixture.home / ".local/state/ducklab/projects" / PROJECT / "gocache")

    def test_private_cache_is_removed_when_the_child_fails(self):
        for command, status in ((CACHE_PROBE[:2] + (CACHE_PROBE[2] + "; exit 4",), 4),
                                (("ducklab-no-such-command",), 127)):
            with self.subTest(status=status):
                result = self.fixture.log(self.fixture.worktree, "--isolated-gocache", command=command)
                self.assertEqual(result.returncode, status, result.stderr)
                self.assertIn("(isolated, fresh, removed after the run)", result.stdout)
                self.assertEqual(list((self.fixture.home / ".local/state/ducklab/projects" / PROJECT
                                       / "gocache").iterdir()), [])
        self.assertEqual(sorted(p.name for p in self.shared.iterdir()), ["warm-entry"])

    @unittest.skipUnless(shutil.which("go"), "no Go toolchain on PATH")
    def test_go_children_use_it_unless_they_replace_their_environment(self):
        command = ("sh", "-c", 'go env GOCACHE > "$PROBE"; '
                               'env -i PATH="$PATH" HOME="$PROBE.home" go env GOCACHE >> "$PROBE"')
        result = self.fixture.log(self.fixture.worktree, "--isolated-gocache", command=command)
        self.assertEqual(result.returncode, 0, result.stderr)
        inherited, scrubbed = self.fixture.probe.read_text().split("\n")[:2]
        self.assertIn(f"GOCACHE {inherited} (isolated", result.stdout)
        # A child that rebuilds its environment from scratch does not see the isolated cache:
        # it falls back to whatever its own environment names (here, its own private HOME).
        self.assertEqual(scrubbed, f"{self.fixture.probe}.home/.cache/go-build")



class LogOptionTest(unittest.TestCase):
    def setUp(self):
        self.fixture = Fixture()
        self.addCleanup(self.fixture.cleanup)

    def assert_refused(self, args, message):
        result = subprocess.run([str(LAUNCHER), "--project", PROJECT, *args], cwd=self.fixture.scratch,
                                env=self.fixture.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(message, result.stderr)
        self.assertFalse(self.fixture.probe.exists())

    def test_invalid_duplicate_or_misplaced_options_are_refused(self):
        probe = ["sh", "-c", 'pwd -P > "$PROBE"']
        for options, message in ((["--scratch", "--scratch"], "duplicate log option --scratch"),
                                 (["--isolated-gocache", "--scratch", "--isolated-gocache"],
                                  "duplicate log option --isolated-gocache"),
                                 (["--bogus"], "unknown log option --bogus"),
                                 (["--scratch=yes"], "unknown log option --scratch=yes"),
                                 (["--project", PROJECT], "unknown log option --project")):
            with self.subTest(options=options):
                self.assert_refused(["log", "#1", "writer", *options, "--", *probe], message)
        self.assert_refused(["log", "#1", "writer", "--scratch", "--"], "Usage:")
        self.assert_refused(["log", "#1", "writer", "--scratch", *probe], "Usage:")
        self.assert_refused(["log", "--scratch", "#1", "writer", "--", *probe], "Usage:")

    def test_options_after_the_separator_belong_to_the_command(self):
        result = self.fixture.log(self.fixture.scratch, "--scratch",
                                  command=("sh", "-c", 'printf "%s\\n" "$@" > "$PROBE"', "sh", "--scratch", "--"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.fixture.probe.read_text(), "--scratch\n--\n")

    def test_usage_keeps_the_existing_report_commands(self):
        result = subprocess.run([str(LAUNCHER), "--help"], env=self.fixture.env, capture_output=True, text=True)
        self.assertIn("log ISSUE ACTOR [--scratch] [--isolated-gocache] -- COMMAND", result.stdout)
        self.assertIn("reports | report ID [--raw] | build-log ID", result.stdout)


if __name__ == "__main__":
    unittest.main()
