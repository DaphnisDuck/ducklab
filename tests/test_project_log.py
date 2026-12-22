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
