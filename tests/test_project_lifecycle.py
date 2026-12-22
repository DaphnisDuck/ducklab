"""Black-box tests for the launcher's Claude defaults and for processes that outlive a logged command."""

import json
import os
from pathlib import Path
import signal
import subprocess
import time
import unittest

from test_project_log import LAUNCHER, PROJECT, Fixture

MODEL = "claude-opus-5-6"
ROOT = LAUNCHER.parent.parent


def alive(pid):
    try:
        return Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0] != "Z"
    except FileNotFoundError:
        return False


class ClaudeDefaultsTest(unittest.TestCase):
    def test_agent_view_pins_the_authorized_model_and_effort_without_a_fallback(self):
        fixture = Fixture()
        self.addCleanup(fixture.cleanup)
        stub = fixture.home / ".local/bin/claude"
        stub.parent.mkdir(parents=True)
        stub.write_text('#!/bin/sh\nprintf "%s\\n" "$@" "subagent=$CLAUDE_CODE_SUBAGENT_MODEL" > "$PROBE"\n')
        stub.chmod(0o755)
        fixture.env.pop("CLAUDE_CODE_SUBAGENT_MODEL", None)
        subprocess.run([str(LAUNCHER), "--project", PROJECT, "agent-view"], cwd=fixture.repo, env=fixture.env,
                       check=True, capture_output=True, timeout=30)
        self.assertEqual(fixture.probe.read_text().splitlines(),
                         ["agents", "--cwd", str(fixture.repo), "--model", MODEL, "--effort", "medium",
                          f"subagent={MODEL}"])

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


if __name__ == "__main__":
    unittest.main()
