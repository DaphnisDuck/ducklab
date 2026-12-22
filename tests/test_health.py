"""Black-box tests for bin/ducklab-health: a synthetic /proc, real Git checkouts and a throwaway HOME."""

import json
import os
from pathlib import Path
import signal
import subprocess
import threading
import time
import unittest

from test_project_log import LAUNCHER, PROJECT, Fixture, git

HEALTH = LAUNCHER.parent / "ducklab-health"
HZ = os.sysconf("SC_CLK_TCK")
BOOT = "11111111-2222-3333-4444-555555555555"
SESSION_SCOPE = "/user.slice/user-1000.slice/session-9.scope"
SERVICE = "/user.slice/user-1000.slice/user@1000.service/app.slice/{}.service"


class Proc:
    """A synthetic /proc owned by the test user: PID 1, the user manager (50) and whatever a test adds."""

    def __init__(self, root):
        self.root = root
        (root / "sys/kernel/random").mkdir(parents=True)
        (root / "sys/kernel/random/boot_id").write_text(BOOT + "\n")
        (root / "stat").write_text("cpu  100 0 100 800 0 0 0 0 0 0\n")
        (root / "uptime").write_text("100000.00 1.00\n")
        self.add(1, 0, "systemd", cgroup="/init.scope")
        self.add(50, 1, "systemd", cgroup="/user.slice/user-1000.slice/user@1000.service/init.scope")

    def add(self, pid, ppid, name, argv=None, cwd="/", sid=None, tty=0, age=50000, ticks=0, cgroup=SESSION_SCOPE,
            stdin="/dev/pts/1"):
        folder = self.root / str(pid)
        folder.mkdir()
        self.stat(pid, ppid, name, sid or pid, tty, age, ticks)
        (folder / "cmdline").write_text("\0".join(argv or [name]) + "\0")
        (folder / "cgroup").write_text(f"0::{cgroup}\n")
        (folder / "cwd").symlink_to(cwd)
        (folder / "fd").mkdir()
        (folder / "fd/0").symlink_to(stdin if tty else "/dev/null")

    def stat(self, pid, ppid, name, sid, tty, age, ticks):
        fields = ["S", ppid, sid, sid, tty, -1, 0, 0, 0, 0, 0, ticks, 0, 0, 0, 20, 0, 1, 0, (100000 - age) * HZ]
        temporary = self.root / str(pid) / "stat.new"
        temporary.write_text(f"{pid} ({name}) " + " ".join(map(str, fields)) + " 0 0\n")
        temporary.replace(self.root / str(pid) / "stat")


class HealthTest(unittest.TestCase):
    def setUp(self):
        self.fixture = Fixture()
        self.addCleanup(self.fixture.cleanup)
        self.proc = Proc(self.fixture.root / "proc")
        self.state = self.fixture.home / ".local/state/ducklab"
        (self.state / "projects" / PROJECT).mkdir(parents=True)
        self.fixture.env["DUCKLAB_PROC"] = str(self.proc.root)

    def main_pids(self, script):
        """A systemctl whose answer to `show ... UNIT` is SCRIPT's output; calls are counted."""
        stub = self.fixture.root / "stub/systemctl"
        stub.parent.mkdir(exist_ok=True)
        stub.write_text(f'#!/bin/sh\necho "$@" >> "{stub}.calls"\n{script}\n')
        stub.chmod(0o755)
        self.fixture.env["PATH"] = f"{stub.parent}:{os.environ['PATH']}"
        return stub.with_suffix(".calls")

    def health(self, *args):
        return subprocess.run([str(HEALTH), *map(str, args)], env=self.fixture.env, cwd=self.fixture.root,
                              capture_output=True, text=True, timeout=60)

    def lines(self, result, kind):
        return [line for line in result.stdout.splitlines() if line.split()[1:2] == [kind]]


class ReportTest(HealthTest):
    def report(self, *args):
        result = self.health("report", "--interval", "0.1", *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def test_orphans_are_named_but_services_daemons_and_children_are_not(self):
        calls = self.main_pids("echo 110")
        self.proc.add(100, 50, "ffmpeg", ["ffmpeg", "-secret", "hunter2"], cwd=self.fixture.worktree, sid=90)
        self.proc.add(101, 1, "ffprobe", cwd=self.fixture.worktree)  # its own session, still orphaned
        self.proc.add(110, 50, "claude", cgroup=SERVICE.format("ducklab-writer-x"))
        self.proc.add(111, 110, "sleep")
        # Each leads its own session inside the unit, but neither is its main process.
        self.proc.add(114, 50, "ffmpeg", cwd="/tmp", cgroup=SERVICE.format("ducklab-writer-x"))
        self.proc.add(115, 50, "ffmpeg", cwd="/tmp", cgroup=SERVICE.format("ducklab-writer-x"))
        self.proc.add(112, 1, "herdr")
        self.proc.add(113, 1, "sleep", age=5)  # still settling
        result = self.report()
        orphans = self.lines(result, "orphan")
        self.assertEqual([line.split()[2] for line in orphans], ["pid=100", "pid=101", "pid=114", "pid=115"])
        self.assertTrue(all(line.startswith("WARN ") for line in orphans))
        self.assertIn("cwd=~/worktrees/sample-work", orphans[0])
        self.assertEqual(len(calls.read_text().splitlines()), 1, "one lookup per unit")
        self.assertNotIn("hunter2", result.stdout, "arguments may hold credentials and are never printed")

    def test_an_unknown_main_process_is_reported_not_hidden(self):
        self.main_pids("exit 1")
        self.proc.add(110, 50, "claude", cgroup=SERVICE.format("ducklab-writer-x"))
        self.assertIn("pid=110", self.lines(self.report(), "orphan")[0])

    def test_open_viewers_are_listed_with_their_project(self):
        self.proc.add(200, 60, "python3", ["python3", "/x/ducklab-agent-output", "--project", PROJECT, "follow"], tty=5)
        self.proc.add(201, 60, "python3", ["python3", "/x/ducklab-agent-output", "--project", PROJECT, "list"], tty=5)
        viewers = self.lines(self.report(), "viewer")
        self.assertEqual(len(viewers), 1)
        self.assertIn(f"pid=200 project={PROJECT}", viewers[0])

    def test_a_process_busy_for_a_long_time_is_flagged(self):
        self.proc.add(300, 60, "spinner", age=9000)
        self.proc.add(301, 60, "compile", age=30)
        stop = threading.Event()

        def burn():
            ticks = 0
            while not stop.wait(0.02):
                ticks += HZ // 50
                self.proc.stat(300, 60, "spinner", 300, 0, 9000, ticks)
                self.proc.stat(301, 60, "compile", 301, 0, 30, ticks)
        thread = threading.Thread(target=burn)
        thread.start()
        try:
            busy = self.lines(self.health("report", "--interval", "1"), "busy")
        finally:
            stop.set()
            thread.join()
        self.assertEqual([line.split()[2] for line in busy], ["pid=300"])

    def test_growth_needs_a_recorded_sample_and_plain_reports_write_nothing(self):
        self.report()
        self.assertFalse((self.state / "health").exists())
        self.report("--record")
        samples = self.state / "health/samples.jsonl"
        sample = json.loads(samples.read_text())
        sample.update(at=sample["at"] - 20 * 3600, disk_used=sample["disk_used"] - 30 * 2**30)
        samples.write_text(json.dumps(sample) + "\n")
        disk, = self.lines(self.report(), "disk")
        self.assertTrue(disk.startswith("WARN "), disk)
        self.assertRegex(disk, r"growth=\+(29|30)\.\dGiB/20h")

    def test_json_lines_carry_the_same_findings_for_forwarding(self):
        self.proc.add(100, 50, "ffmpeg", cwd=self.fixture.worktree, sid=90)
        rows = [json.loads(line) for line in self.report("--json").stdout.splitlines()]
        self.assertIn(("WARN", "orphan", 100), [(row["level"], row["kind"], row.get("pid")) for row in rows])


class ParkTest(HealthTest):
    def test_an_open_viewer_blocks_parking_its_project_only(self):
        self.assertEqual(self.health("park", PROJECT).returncode, 0)
        self.proc.add(200, 60, "python3", ["python3", "/x/ducklab-agent-output", "--project", PROJECT, "follow"], tty=5)
        blocked = self.health("park", PROJECT)
        self.assertEqual(blocked.returncode, 1, blocked.stdout)
        self.assertIn("pid=200", blocked.stdout)
        self.fixture.checkout("elsewhere")
        self.assertEqual(self.health("park", "elsewhere").returncode, 0)

    def test_processes_in_a_worktree_block_but_idle_shells_and_panes_do_not(self):
        self.proc.add(60, 1, "herdr", cwd=self.fixture.repo)
        self.proc.add(61, 60, "bash", cwd=self.fixture.repo, tty=5)
        self.proc.add(62, 60, "python3", ["python3", "/x/ducklab-project"], cwd=self.fixture.repo, tty=5)
        self.assertEqual(self.health("park", PROJECT).returncode, 0)
        self.proc.add(63, 1, "sh", cwd=self.fixture.worktree / "")  # an orphaned script is not an idle shell
        blocked = self.health("park", PROJECT)
        self.assertEqual(blocked.returncode, 1)
        self.assertEqual([line.split()[2] for line in self.lines(blocked, "process")], ["pid=63"])

    def test_a_terminal_does_not_excuse_a_logged_run_a_script_or_another_tail(self):
        build = self.state / "projects" / PROJECT / "build.log"
        quiet = (["bash", "-i"], ["-bash"], ["python3", "/x/ducklab-project", "--project", PROJECT, "reports-view"],
                 ["tail", "-n", "80", "-F", str(build)])
        busy = (["bash", "./release.sh"], ["sh", "-c", "make"], ["tail", "-f", "test.out"],
                ["python3", "/x/ducklab-project", "--project", PROJECT, "log", "#1", "writer", "--", "make"])
        self.proc.add(60, 1, "herdr")
        for pid, argv in enumerate((*quiet, *busy), 70):
            self.proc.add(pid, 60, Path(argv[0]).name.lstrip("-"), argv, cwd=self.fixture.worktree, tty=5)
        self.proc.add(90, 60, "bash", ["bash"], cwd=self.fixture.worktree, tty=5, stdin="/x/release.sh")
        blocked = self.health("park", PROJECT)
        self.assertEqual(blocked.returncode, 1)
        self.assertEqual([line.split()[2] for line in self.lines(blocked, "process")],
                         ["pid=74", "pid=75", "pid=76", "pid=77", "pid=90"])

    def test_a_run_left_open_before_a_reboot_still_blocks_its_worktree(self):
        runs = self.state / "projects" / PROJECT / "open-runs"
        runs.mkdir()
        (runs / "0123456789ab.json").write_text(json.dumps(dict(
            run="0123456789ab", issue="#9", actor="writer", cwd=str(self.fixture.worktree), at=0,
            boot="earlier", pid=1, start=0, child=None)))
        for scope, status in (((), 1), (("--issue", "#9"), 1), (("--worktree", self.fixture.worktree), 1),
                              (("--issue", "#1"), 0)):
            result = self.health("park", PROJECT, *scope)
            self.assertEqual(result.returncode, status, (scope, result.stdout, result.stderr))
        (runs / "0123456789ab.json").write_text("{torn")
        self.assertEqual(self.health("park", PROJECT, "--issue", "#1").returncode, 2)

    def test_assignment_scope_checks_its_worktree_and_leaves_other_work_alone(self):
        self.proc.add(200, 60, "python3", ["python3", "/x/ducklab-agent-output", "--project", PROJECT, "follow"], tty=5)
        self.proc.add(201, 60, "claude", cwd=self.fixture.repo, tty=5)
        scope = ("park", PROJECT, "--issue", "#1", "--worktree", self.fixture.worktree)
        clear = self.health(*scope)
        self.assertEqual(clear.returncode, 0, clear.stdout)
        self.assertIn("INFO viewer", clear.stdout)
        self.proc.add(202, 1, "ffmpeg", cwd=self.fixture.worktree)
        self.assertEqual(self.health(*scope).returncode, 1)
        self.assertEqual(self.health("park", PROJECT, "--worktree", self.fixture.other).returncode, 2)

    def test_a_leftover_recorded_by_the_log_launcher_blocks_until_it_is_gone(self):
        del self.fixture.env["DUCKLAB_PROC"]  # the real launcher and a real survivor, wherever it moved to
        script = 'cd /; setsid sleep 60 >/dev/null 2>&1 </dev/null & echo $! > "$PROBE"'
        self.fixture.log(self.fixture.worktree, command=("sh", "-c", script))
        pid = int(self.fixture.probe.read_text())
        try:
            blocked = self.health("park", PROJECT, "--issue", "#1")
            self.assertEqual(blocked.returncode, 1, blocked.stdout + blocked.stderr)
            self.assertIn(f"pid={pid}", blocked.stdout)
            self.assertEqual(self.health("park", PROJECT, "--issue", "#2").returncode, 0)
        finally:
            os.kill(pid, signal.SIGKILL)
        deadline = time.monotonic() + 10
        while (result := self.health("park", PROJECT, "--issue", "#1")).returncode and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_the_callers_own_pipeline_is_not_something_left_running(self):
        del self.fixture.env["DUCKLAB_PROC"]
        # The real process table: a name of its own keeps other tests' viewers of PROJECT out of the answer.
        name = f"pipeline-{os.getpid()}"
        result = subprocess.run(["sh", "-c", f'"{HEALTH}" park {name} | cat; true'], env=self.fixture.env,
                                cwd=self.fixture.checkout(name), capture_output=True, text=True, timeout=60)
        self.assertIn("result=clear", result.stdout)

    def test_an_orphan_outside_the_projects_trees_is_mentioned_without_blocking(self):
        self.proc.add(500, 1, "candidate", cwd="/elsewhere")
        result = self.health("park", PROJECT)
        self.assertEqual(result.returncode, 0)
        self.assertIn("INFO orphan pid=500", result.stdout)

    def test_unreadable_records_fail_closed(self):
        (self.state / "projects" / PROJECT / "leftovers.jsonl").write_text("{torn\n")
        self.assertEqual(self.health("park", PROJECT).returncode, 2)


class WorktreesTest(HealthTest):
    def test_only_merged_clean_unused_worktrees_are_flagged_and_nothing_is_removed(self):
        paths = {"merged": self.fixture.worktree}
        for name in ("dirty", "ahead", "used"):
            paths[name] = self.fixture.home / "worktrees" / name
            git("worktree", "add", "-q", "-b", name, str(paths[name]), cwd=self.fixture.repo)
        (paths["dirty"] / "notes").write_text("unsaved")
        git("commit", "-q", "--allow-empty", "-m", "unique", cwd=paths["ahead"])
        self.proc.add(400, 60, "claude", cwd=paths["used"])
        result = self.health("worktrees", PROJECT)
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = {line.split("path=")[1].split()[0]: line for line in self.lines(result, "worktree")}
        self.assertIn("verdict=review", rows["~/worktrees/sample-work"])
        for name, reason in (("dirty", "uncommitted"), ("ahead", "unmerged"), ("used", "in-use")):
            self.assertIn("verdict=keep", rows[f"~/worktrees/{name}"])
            self.assertIn(reason, rows[f"~/worktrees/{name}"])
        self.assertTrue(all(path.is_dir() for path in paths.values()))


if __name__ == "__main__":
    unittest.main()
