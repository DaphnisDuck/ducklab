"""Tests for bin/ducklab-maintenance-install below a throwaway root: files only, no unit is started or enabled."""

from pathlib import Path
import os
import shutil
import stat
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
INSTALL = ROOT / "bin/ducklab-maintenance-install"
LIBEXEC, STATE = "usr/local/libexec/ducklab", "var/lib/ducklab-maintenance"
DROPIN = "etc/apt/apt.conf.d/99ducklab-maintenance"


class InstallTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="ducklab-install-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        (self.root / "etc/apt/apt.conf.d").mkdir(parents=True)

    def install(self, *arguments, root=True):
        env = dict(os.environ, **({"DESTDIR": str(self.root)} if root else {}))
        return subprocess.run([str(INSTALL), *arguments], env=env, capture_output=True, text=True, timeout=30)

    def ok(self, *arguments):
        result = self.install(*arguments)
        self.assertEqual(result.returncode, 0, result.stderr)

    def files(self):
        return {str(path.relative_to(self.root)) for path in self.root.rglob("*") if path.is_file()}

    def test_the_guest_side_is_inert_until_activated_and_leaves_nothing_active_when_removed(self):
        self.ok("guest", "install")
        self.assertEqual(self.files(), {*(f"{LIBEXEC}/{name}" for name in (
            "ducklab-health", "ducklab-maintain", "ducklab-maintenance", "ducklab-maintenance-check", "ducklab-tools",
            "ducklab-maintenance-install", "99ducklab-maintenance")),
            "etc/systemd/system/ducklab-maintenance.service", f"{STATE}/launch.lock"})
        for name in self.files():
            mode = stat.S_IMODE((self.root / name).stat().st_mode)
            self.assertEqual(mode, 0o755 if name.startswith(LIBEXEC) and "/99" not in name else 0o644, name)
        passed = self.root / STATE / "preflight-passed"
        self.assertNotEqual(self.install("guest", "activate").returncode, 0, "Debian's own updates stay until a preflight passed")
        passed.touch()
        os.utime(passed, (0, 0))
        self.assertNotEqual(self.install("guest", "activate").returncode, 0, "and a recent one")
        self.assertNotIn(DROPIN, self.files())
        passed.touch()
        installed = subprocess.run([str(self.root / LIBEXEC / "ducklab-maintenance-install"), "guest", "activate"],
                                   env=dict(os.environ, DESTDIR=str(self.root)), capture_output=True, text=True)
        self.assertEqual(installed.returncode, 0, "the staging directory is no longer needed: " + installed.stderr)
        self.assertIn(DROPIN, self.files())
        (self.root / STATE / "receipts.jsonl").write_text("{}\n")
        self.ok("guest", "install")  # an update keeps the state
        self.assertTrue((self.root / STATE / "receipts.jsonl").exists())
        (self.root / STATE / "hold.json").write_text("{}")
        self.assertNotEqual(self.install("guest", "remove").returncode, 0)
        self.assertIn(DROPIN, self.files())
        (self.root / STATE / "hold.json").unlink()
        self.ok("guest", "remove")
        self.assertFalse((self.root / STATE).exists(), "launches no longer look for the lock")
        self.assertEqual([name.split(".removed-")[0] for name in self.files() if "receipts" in name], [STATE])
        self.assertFalse([name for name in self.files() if "libexec" in name or "systemd" in name or "apt" in name])

    def test_activation_needs_the_installation(self):
        self.assertNotEqual(self.install("guest", "activate").returncode, 0)
        self.assertEqual(self.files(), set())

    def test_the_workstation_side(self):
        self.ok("workstation", "install")
        programs = {f"{LIBEXEC}/ducklab-{name}" for name in ("backup-lease", "maintenance-host", "maintenance-install",
                                                             "maintenance-setup", "tool-stage")}
        self.assertEqual(self.files(), programs | {f"etc/systemd/system/ducklab-{name}" for name in (
            "maintenance@.service", "maintenance@.timer", "maintenance-now@.service", "tool-stage@.service", "tool-stage@.timer")})
        self.assertEqual({stat.S_IMODE((self.root / name).stat().st_mode) for name in programs}, {0o755})
        self.ok("workstation", "install")  # again, as for an update
        self.assertTrue((self.root / "var/lib/ducklab-lease").is_dir())
        (self.root / "var/lib/ducklab-lease/maintenance.marker").write_text("{}")
        self.assertNotEqual(self.install("workstation", "remove").returncode, 0)
        (self.root / "var/lib/ducklab-lease/maintenance.marker").unlink()
        dropin = self.root / "etc/systemd/system/some-backup.service.d/lease.conf"
        dropin.parent.mkdir()
        dropin.write_text("ExecStart=/usr/local/libexec/ducklab/ducklab-backup-lease backup vm -- x\n")
        self.assertNotEqual(self.install("workstation", "remove").returncode, 0, "that backup would stop working")
        dropin.unlink()
        self.ok("workstation", "remove")
        self.assertEqual(self.files(), set())

    @unittest.skipIf(os.geteuid() == 0, "only an ordinary account is refused")
    def test_without_a_test_root_it_needs_real_root(self):
        self.assertNotEqual(self.install("guest", "install", root=False).returncode, 0)


if __name__ == "__main__":
    unittest.main()
