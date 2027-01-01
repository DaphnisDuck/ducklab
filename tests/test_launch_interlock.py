"""Black-box tests: managed launches and scheduled maintenance exclude each other through one root-owned lock."""

import fcntl
from pathlib import Path
import subprocess
import time
import unittest

from test_project_log import LAUNCHER, PROJECT, Fixture

INSTALLED = "/var/lib/ducklab-maintenance"


class LaunchInterlockTest(unittest.TestCase):
    def setUp(self):
        self.fixture = Fixture()
        self.addCleanup(self.fixture.cleanup)
        self.shared = self.fixture.root / "maintenance"
        # The path is fixed on purpose: no variable lets a launch look elsewhere. Tests run a copy with their own.
        text = LAUNCHER.read_text()
        self.assertTrue(f"\"{INSTALLED}\"" in text, "the launcher names the shared lock directory")
        self.launcher = self.fixture.root / "ducklab-project"
        self.launcher.write_text(text.replace(f'"{INSTALLED}"', f'"{self.shared}"'))
        self.launcher.chmod(0o755)

    def install(self):
        self.shared.mkdir()
        (self.shared / "launch.lock").touch(mode=0o444)

    def start(self, *args):
        return subprocess.Popen([str(self.launcher), "--project", PROJECT, *args], cwd=self.fixture.repo,
                                env=self.fixture.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def run_it(self, *args):
        child = self.start(*args)
        out, err = child.communicate(timeout=30)
        return child.returncode, out + err

    LAUNCHES = (("log", "#1", "writer", "--", "touch"), ("guard", "--", "touch"))

    def test_without_maintenance_installed_every_launch_works_as_before(self):
        for launch in self.LAUNCHES:
            self.assertEqual(self.run_it(*launch, str(self.fixture.probe))[0], 0)
            self.fixture.probe.unlink()

    def test_running_maintenance_or_a_recovery_hold_refuses_every_launch(self):
        self.install()
        self.fixture.home.joinpath(".local/bin").mkdir(parents=True)
        claude = self.fixture.home / ".local/bin/claude"
        claude.write_text('#!/bin/sh\ntouch "$PROBE"\n')
        claude.chmod(0o755)
        launches = (*((*launch, str(self.fixture.probe)) for launch in self.LAUNCHES), ("agent-view",), (),
                    ("dispatch", "#1", "Writer", str(self.fixture.worktree), str(claude)))
        with (self.shared / "launch.lock").open() as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            for launch in launches:
                with self.subTest(state="running", launch=launch):
                    status, text = self.run_it(*launch)
                    self.assertNotEqual(status, 0)
                    self.assertIn("maintenance is running", text)
        for damaged in ("{}", "not json"):
            (self.shared / "hold.json").write_text(damaged)
            for launch in launches:
                with self.subTest(state="hold", launch=launch):
                    status, text = self.run_it(*launch)
                    self.assertNotEqual(status, 0)
                    self.assertIn("recovery hold", text)
        self.assertFalse(self.fixture.probe.exists(), "nothing started")
        self.assertEqual(list(self.fixture.home.glob(".local/state/ducklab/projects/*/open-runs/*")), [])

    def test_a_guarded_agent_keeps_its_own_file_permissions(self):
        self.install()
        child = subprocess.run([str(self.launcher), "--project", PROJECT, "guard", "--", "sh", "-c", "umask"], umask=0o022,
                               cwd=self.fixture.repo, env=self.fixture.env, capture_output=True, text=True, timeout=30)
        self.assertEqual(child.stdout.strip(), "0022")

    def test_an_incomplete_installation_refuses_instead_of_guessing(self):
        self.shared.mkdir()
        status, text = self.run_it("guard", "--", "touch", str(self.fixture.probe))
        self.assertNotEqual(status, 0)
        self.assertIn("launch.lock", text)

    def test_a_launch_keeps_maintenance_out_for_as_long_as_it_lasts(self):
        self.install()
        for launch in self.LAUNCHES:
            with self.subTest(launch=launch[0]), (self.shared / "launch.lock").open() as lock:
                child = self.start(*launch[:-1], "sh", "-c", 'touch "$PROBE"; exec sleep 30')
                deadline = time.monotonic() + 20
                while not self.fixture.probe.exists() and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertEqual(self.run_it(*launch, "/dev/null")[0], 0, "launches never exclude each other")
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                if launch[0] == "guard":
                    self.assertEqual(Path(f"/proc/{child.pid}/comm").read_text().strip(), "sleep", "same process")
                    child.terminate()
                else:
                    subprocess.run(["pkill", "-P", str(child.pid)], check=True)
                child.communicate(timeout=20)
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.fixture.probe.unlink()


if __name__ == "__main__":
    unittest.main()
