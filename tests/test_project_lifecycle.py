"""Black-box tests for the launcher's Claude defaults and for processes that outlive a logged command."""

import contextlib
import json
import os
from pathlib import Path
import pty
import select
import signal
import subprocess
import time
import unittest

from test_project_log import LAUNCHER, PROJECT, Fixture

MODEL = "claude-opus-5-6"
SUBAGENTS = {"CLAUDE_CODE_SUBAGENT_MODEL": MODEL, "CLAUDE_CODE_SUBAGENT_MODEL_FORCE": "1",
             "CLAUDE_CODE_SUBAGENT_EFFORT": "medium"}
HEALTH = LAUNCHER.parent / "ducklab-health"
ROOT = LAUNCHER.parent.parent


def alive(pid):
    try:
        return Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0] != "Z"
    except (FileNotFoundError, ProcessLookupError):  # gone before the open, or before the read
        return False


class ClaudeDefaultsTest(unittest.TestCase):
    def test_agent_view_pins_the_authorized_model_and_effort_without_a_fallback(self):
        fixture = Fixture()
        self.addCleanup(fixture.cleanup)
        stub = fixture.home / ".local/bin/claude"
        stub.parent.mkdir(parents=True)
        stub.write_text('#!/bin/sh\nprintf "%s\\n" "$@" "$CLAUDE_CODE_SUBAGENT_MODEL" '
                        '"$CLAUDE_CODE_SUBAGENT_MODEL_FORCE" "$CLAUDE_CODE_SUBAGENT_EFFORT" > "$PROBE"\n')
        stub.chmod(0o755)
        for name in SUBAGENTS:
            fixture.env.pop(name, None)
        subprocess.run([str(LAUNCHER), "--project", PROJECT, "agent-view"], cwd=fixture.repo, env=fixture.env,
                       check=True, capture_output=True, timeout=30)
        self.assertEqual(fixture.probe.read_text().splitlines(),
                         ["agents", "--cwd", str(fixture.repo), "--model", MODEL, "--effort", "medium",
                          *SUBAGENTS.values()])

    def test_guest_provisioning_and_the_detached_command_force_the_same_subagent_model_and_effort(self):
        setup = (ROOT / "guest/ducklab-guest-setup").read_text()
        guide = (ROOT / "docs/fresh-guest.md").read_text()
        for name, value in SUBAGENTS.items():
            self.assertIn(f"{name}={value}\\n", setup)
            self.assertIn(f"--setenv {name}={value} ", guide)

    def test_every_tracked_claude_launch_example_names_the_model(self):
        for name in ("README.md", "docs/fresh-guest.md"):
            text = (ROOT / name).read_text().replace("\\\n", " ")
            launches = [line for line in text.splitlines() if "claude " in line and "--effort" in line]
            self.assertTrue(launches, name)
            for line in launches:
                self.assertIn(f"--model {MODEL} --effort medium", line)
                self.assertNotIn("--fallback-model", line)


class LeftoverProcessTest(unittest.TestCase):
    """A logged command's surviving descendants are named and recorded, never stopped."""

    def setUp(self):
        self.fixture = Fixture()
        self.addCleanup(self.fixture.cleanup)
        self.pids = []
        self.addCleanup(self.stop)

    def stop(self):
        for pid in self.pids:
            if alive(pid):
                os.kill(pid, signal.SIGKILL)

    def records(self):
        path = self.fixture.home / ".local/state/ducklab/projects" / PROJECT / "leftovers.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def test_a_survivor_in_its_own_session_is_reported_and_keeps_running(self):
        script = 'setsid sleep 60 >/dev/null 2>&1 </dev/null & echo $! > "$PROBE"; exit 3'
        result = self.fixture.log(self.fixture.worktree, command=("sh", "-c", script))
        self.pids.append(int(self.fixture.probe.read_text()))
        self.assertEqual(result.returncode, 3, "the command's own status is kept")
        lines = result.stdout.splitlines()
        self.assertIn("LEFTOVER 1 process still running", lines[-2])
        self.assertIn(f"{self.pids[0]} sleep", lines[-2])
        self.assertIn("FAIL · exit 3", lines[-1])
        self.assertTrue(alive(self.pids[0]))
        record, = self.records()
        self.assertEqual((record["issue"], record["actor"], record["pid"], record["name"], record["cwd"]),
                         ("#1", "writer", self.pids[0], "sleep", str(self.fixture.worktree)))

    def test_a_clean_command_reports_nothing(self):
        result = self.fixture.log(self.fixture.worktree, command=("sh", "-c", "sleep 0.05 & wait"))
        self.assertNotIn("LEFTOVER", result.stdout)
        self.assertEqual(self.records(), [])

    def test_a_stopped_grandchild_is_reaped_while_the_command_still_runs(self):
        # The launcher adopts orphans to see them; a test polling for its orphan's death must not see a zombie.
        script = ('sh -c \'sleep 60 >/dev/null 2>&1 & echo $! > "$PROBE"\'; pid=$(cat "$PROBE"); kill $pid; '
                  'for i in $(seq 50); do kill -0 $pid 2>/dev/null || { echo gone; exit 0; }; sleep 0.1; done; exit 9')
        result = self.fixture.log(self.fixture.worktree, command=("sh", "-c", script))
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("gone", result.stdout)


class RunLifecycleTest(unittest.TestCase):
    """However a logged run ends, parking learns what is still running or that the run never closed."""

    def setUp(self):
        self.fixture = Fixture()
        self.addCleanup(self.fixture.cleanup)
        # The real process table is searched, so this project's name is this test's own.
        self.name = f"lifecycle-{os.getpid()}-{self.id().rpartition('.')[2][:24]}"
        self.repo = self.fixture.checkout(self.name)
        self.state = self.fixture.home / ".local/state/ducklab/projects" / self.name
        self.pids = []
        self.addCleanup(self.stop)

    def stop(self):
        for pid in self.pids:
            with contextlib.suppress(ProcessLookupError):  # it may be ending already
                os.kill(pid, signal.SIGKILL)
        deadline = time.monotonic() + 10
        while any(map(alive, self.pids)) and time.monotonic() < deadline:
            time.sleep(0.02)
        self.pids.clear()

    def argv(self, script, issue="#1"):
        return [str(LAUNCHER), "--project", self.name, "log", issue, "writer", "--", "sh", "-c", script]

    def start(self, script, issue="#1", **kwargs):
        process = subprocess.Popen(self.argv(script, issue), cwd=self.repo, env=self.fixture.env,
                                   **{"stdout": subprocess.PIPE, "stderr": subprocess.STDOUT, "text": True, **kwargs})
        self.addCleanup(lambda: (process.poll() is None and process.kill(), process.wait(),
                                 process.stdout and process.stdout.close()))
        return process

    def probe(self, count=1, name="probe"):
        path, deadline = self.fixture.root / name, time.monotonic() + 10
        while time.monotonic() < deadline:
            pids = path.read_text().split() if path.exists() else []
            if len(pids) == count:
                self.pids += map(int, pids)
                return [int(pid) for pid in pids]
            time.sleep(0.02)
        raise AssertionError("the command never reported its processes")

    def park(self, *scope):
        result = subprocess.run([str(HEALTH), "park", self.name, *scope], cwd=self.fixture.root,
                                env=self.fixture.env, capture_output=True, text=True, timeout=30)
        return result.returncode, result.stdout + result.stderr

    def log_text(self):
        return (self.state / "build.log").read_text()

    def test_on_a_terminal_a_survivor_holding_the_output_ends_the_log_and_blocks_parking(self):
        script = 'cd /; setsid sleep 60 & echo $! > "$PROBE"; echo last words; exit 3'
        pid, fd = pty.fork()
        if pid == 0:
            os.chdir(self.repo)
            os.execve(str(LAUNCHER), self.argv(script), self.fixture.env)
        self.pids.append(pid)
        self.addCleanup(os.close, fd)
        survivor, = self.probe()
        screen, deadline = b"", time.monotonic() + 15
        while b"exit 3" not in screen.partition(b"LEFTOVER")[2] and time.monotonic() < deadline:
            if select.select([fd], [], [], 0.1)[0]:
                try:
                    screen += os.read(fd, 65536)
                except OSError:
                    break
        self.assertIn(b"LEFTOVER 1 process still running", screen)
        self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), 3)
        self.pids.remove(pid)
        self.assertIn(b"last words", screen)
        self.assertTrue(alive(survivor))
        for scope in ((), ("--issue", "#1")):
            status, text = self.park(*scope)
            self.assertEqual(status, 1, text)
            self.assertIn(f"leftover pid={survivor} ", text)

    def test_output_written_before_and_just_after_the_command_ends_is_kept(self):
        script = ('setsid sleep 60 & echo $! > "$PROBE"; (sleep 0.4; echo late helper) & '
                  'i=0; while [ $i -lt 4000 ]; do echo "row $i ........................................"; i=$((i+1)); done; '
                  'printf unfinished')
        output, _ = self.start(script).communicate(timeout=30)
        self.probe()
        self.assertEqual(output.count("row "), 4000 + 1, "every row, plus the logged command line")
        self.assertIn("late helper", output)
        self.assertIn("unfinished", output)
        self.assertIn("PASS · exit 0", output.splitlines()[-1])

    def test_an_active_run_blocks_its_assignment_even_on_a_terminal(self):
        pid, fd = pty.fork()
        if pid == 0:
            os.chdir(self.repo)
            os.execve(str(LAUNCHER), self.argv('echo $$ > "$PROBE"; cd /; exec sleep 60'), self.fixture.env)
        self.addCleanup(lambda: (os.kill(pid, signal.SIGKILL), os.waitpid(pid, 0), os.close(fd)))
        self.probe()
        for scope in ((), ("--issue", "#1")):
            status, text = self.park(*scope)
            self.assertEqual(status, 1, text)
            self.assertIn("state=active", text)
        self.assertEqual(self.park("--issue", "#2")[0], 0)

    def test_an_interrupted_run_records_what_it_leaves_and_reports_the_signal(self):
        script = 'cd /; setsid sleep 60 >/dev/null 2>&1 </dev/null & echo $! $$ > "$PROBE"; exec sleep 61'
        for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            with self.subTest(signal=number.name):
                self.fixture.probe.unlink(missing_ok=True)
                process = self.start(script)
                orphan, direct = self.probe(2)
                process.send_signal(number)
                output, _ = process.communicate(timeout=15)
                self.assertEqual(process.returncode, 128 + number)
                self.assertIn(f"FAIL · exit {128 + number}", output.splitlines()[-1])
                self.assertTrue(alive(orphan) and alive(direct), "reported, never stopped")
                status, text = self.park("--issue", "#1")
                self.assertEqual(status, 1, text)
                self.assertIn(f"pid={orphan} ", text)
                self.assertIn(f"pid={direct} ", text)
                self.stop()
                self.assertEqual(self.park("--issue", "#1")[0], 0, "a closed run clears once its processes end")

    def test_a_killed_run_blocks_until_adjudicated_and_keeps_its_evidence(self):
        process = self.start('cd /; echo before; echo $$ > "$PROBE"; exec sleep 60')
        direct, = self.probe()
        run = process.stdout.readline().split()[5]
        process.kill()
        process.wait()
        for scope in ((), ("--issue", "#1")):
            status, text = self.park(*scope)
            self.assertEqual(status, 1, text)
            self.assertIn(f"run={run}", text)
            self.assertIn("state=unclosed", text)
        self.assertEqual(self.park("--issue", "#2")[0], 0)

        def adjudicate(issue="#1"):
            return subprocess.run([str(LAUNCHER), "--project", self.name, "adjudicate", issue, "writer", run,
                                   "killed by the test; nothing else left"], cwd=self.repo, env=self.fixture.env,
                                  capture_output=True, text=True, timeout=30)
        refused = adjudicate()
        self.assertEqual(refused.returncode, 1)
        self.assertIn(str(direct), refused.stderr)
        self.stop()
        self.assertEqual(self.park("--issue", "#1")[0], 1, "still unclosed after its processes end")
        self.assertEqual(adjudicate("#2").returncode, 1, "only under the run's own assignment")
        original = (self.state / "runs" / f"{run}.log").read_text()
        self.assertEqual(adjudicate().returncode, 0)
        self.assertEqual(self.park()[0], 0)
        kept = (self.state / "runs" / f"{run}.log").read_text()
        self.assertTrue(kept.startswith(original) and "ADJUDICATED" in kept[len(original):])
        self.assertNotIn("PASS", kept)

    def test_output_held_by_a_process_that_cannot_be_named_leaves_the_run_open(self):
        process = self.start('echo $$ > "$PROBE"; sleep 0.5; exit 5')
        direct, = self.probe()
        with open(f"/proc/{direct}/fd/1", "wb"):  # held here, by a process outside the run
            output, _ = process.communicate(timeout=15)
        self.assertEqual(process.returncode, 5)
        self.assertIn("UNRESOLVED", output)
        status, text = self.park("--issue", "#1")
        self.assertEqual(status, 1, text)
        self.assertIn("state=unclosed", text)

    def test_concurrent_runs_close_independently(self):
        killed = self.start('echo $$ > "$PROBE"; exec sleep 60')
        run = killed.stdout.readline().split()[5]
        self.probe()
        others = [self.start("sleep 0.3") for _ in range(4)]
        killed.kill()
        killed.wait()
        self.stop()
        self.assertEqual([other.wait(timeout=30) for other in others], [0] * 4)
        status, text = self.park()
        self.assertEqual(status, 1, text)
        self.assertEqual([line for line in text.splitlines() if " run " in line and run not in line], [], text)
        self.assertIn(run, text)

    def test_a_reader_that_goes_away_neither_loses_the_result_nor_leaves_the_run_open(self):
        process = self.start('echo $$ > "$PROBE"; sleep 0.5; echo unseen; exit 4')
        self.probe()
        process.stdout.close()
        self.assertEqual(process.wait(timeout=15), 4)
        self.assertIn("unseen", self.log_text())
        self.assertIn("FAIL · exit 4", self.log_text())
        self.assertEqual(self.park()[0], 0)


if __name__ == "__main__":
    unittest.main()
