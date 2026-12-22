"""Black-box tests for workstation/ducklab-backup-lease: real locks and processes in a throwaway directory."""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
from unittest import mock

LEASE = Path(__file__).resolve().parent.parent / "workstation/ducklab-backup-lease"
INSTALLED, IDENTITY = '"/var/lib/ducklab-lease"', '"/etc/ducklab-lease.json"'
BUS = '"/usr/bin/busctl"'
WRAPPER = "/usr/local/libexec/ducklab/ducklab-backup-lease"
HOST_COPY = ["/usr/bin/host-copy", "--all"]
# Answers like busctl, from a file of {unit: {property: value}}.
BUSCTL = '''#!/usr/bin/python3 -I
import json, sys
units, words = json.load(open("{units}")), sys.argv[1:]
if "LoadUnit" in words:
    print(json.dumps(dict(type="o", data=["/unit/" + words[-1]])))
else:
    at = words.index("get-property")
    unit = units[words[at + 2].removeprefix("/unit/")]
    for name in words[at + 4:]:
        print(json.dumps(dict(type="?", data=unit[name])))
'''
TARGET = "11111111-2222-3333-4444-555555555555"
COPY = ["sh", "-c", "exit 0"]  # what the owner named as the backup that covers the guest


class LeaseTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="ducklab-lease-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.state, self.lease = self.root / "lease", self.root / "ducklab-backup-lease"
        self.state.mkdir()
        text = LEASE.read_text()
        self.assertTrue(INSTALLED in text)
        self.assertTrue(IDENTITY in text)
        self.identity = self.root / "ducklab-lease.json"
        self.lease.write_text(text.replace(INSTALLED, f'"{self.state}"').replace(IDENTITY, f'"{self.identity}"')
                              .replace(BUS, f'"{self.root}/busctl"'))
        self.units = {"vm-copy.service": self.unit("vm", "--wait", "5400", "--", *COPY),
                      "host-copy.service": self.unit("host", "--not-guest", "--", *HOST_COPY)}
        self.show_units()
        (self.root / "busctl").write_text(BUSCTL.replace("{units}", str(self.root / "units.json")))
        (self.root / "busctl").chmod(0o755)
        self.lease.chmod(0o755)
        self.identify()
        self.assertEqual(self.exit_of("attest", self.ago(1), "generation-1"), 0)

    def identify(self, **changes):
        self.identity.write_text(json.dumps({**dict(schema="ducklab.recovery.v1", backup="vm", target=TARGET,
                                                    max_age_hours=180, command=COPY, units={
                                                        "vm-copy.service": ["vm", "--wait", "5400", "--", *COPY],
                                                        "host-copy.service": ["host", "--not-guest", "--", *HOST_COPY]}, verified_command=True),
                                             **changes}))
        self.identity.chmod(0o644)

    @staticmethod
    def unit(*arguments, argv=None, **changes):
        """What systemd says of a unit that runs its backup under the lease."""
        argv = argv or [WRAPPER, "backup", *arguments]
        return {**dict(LoadState="loaded", NeedDaemonReload=False, ActiveState="inactive", ExecCondition=[], ExecStartPre=[],
                       ExecStart=[[argv[0], argv, False, 0, 0, 0, 0, 0, 0, 0]], ExecStartPost=[]), **changes}

    def show_units(self, **changes):
        (self.root / "units.json").write_text(json.dumps({**self.units, **changes}))

    def test_maintenance_needs_every_named_backup_unit_to_really_use_the_lease(self):
        self.assertIsNotNone(self.told())
        vm, host = "vm-copy.service", "host-copy.service"
        good = self.units[vm]
        cases = {
            "an old unit without the lease": {vm: self.unit(argv=COPY)},
            "an old workstation unit": {host: self.unit(argv=HOST_COPY)},
            "another command": {vm: self.unit("vm", "--wait", "5400", "--", "true")},
            "another wait": {vm: self.unit("vm", "--", *COPY)},
            "another wrapper": {vm: self.unit(argv=["/tmp/lease", "backup", "vm", "--wait", "5400", "--", *COPY])},
            "a second command": {vm: dict(good, ExecStart=good["ExecStart"] * 2)},
            "a command around it": {vm: dict(good, ExecStartPre=good["ExecStart"])},
            "ignored failures": {vm: dict(good, ExecStart=[[*good["ExecStart"][0][:2], True, *good["ExecStart"][0][3:]]])},
            "edited but not reloaded": {vm: dict(good, NeedDaemonReload=True)},
            "not installed": {vm: dict(good, LoadState="not-found")},
            "running outside the lease": {vm: dict(good, ActiveState="activating")},
            "no answer": {vm: {}}}
        for case, change in cases.items():
            with self.subTest(case=case):
                self.show_units(**change)
                self.assertIsNone(self.told(), "the recovery receipt alone is not enough")
                self.assertTrue(self.status()["owner_action"])
        self.show_units()
        self.assertIsNotNone(self.told())

    def test_the_identity_names_both_the_guest_backup_and_the_workstation_one(self):
        units = json.loads(self.identity.read_text())["units"]
        for case, change in (("none", {}), ("only the guest's", {"vm-copy.service": units["vm-copy.service"]}),
                             ("only the workstation's", {"host-copy.service": units["host-copy.service"]}),
                             ("another guest command", {**units, "vm-copy.service": ["vm", "--", "true"]}),
                             ("no command", {**units, "host-copy.service": ["host"]})):
            with self.subTest(case=case):
                self.identify(units=change)
                self.assertIsNone(self.told())

    def test_an_unsettled_guest_is_settled_but_not_changed_while_a_unit_is_wrong(self):
        self.exit_of("maintenance", "--", "false")
        self.show_units(**{"vm-copy.service": self.unit(argv=COPY)})
        self.assertEqual(self.told(), "")

    @staticmethod
    def ago(hours):
        return datetime.fromtimestamp(time.time() - hours * 3600, timezone.utc).isoformat()

    def told(self):
        """What a maintenance run learns about the recovery image, or None if it was not started."""
        output, status = self.run_it("maintenance", "--", "sh", "-c", 'echo "told:$DUCKLAB_RECOVERY"')
        return output.split("told:")[1].strip() if status == 0 else None

    def start(self, *arguments):
        return subprocess.Popen([str(self.lease), *arguments], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    def run_it(self, *arguments):
        child = self.start(*arguments)
        return child.communicate(timeout=30)[0], child.returncode

    def exit_of(self, *arguments):
        return self.run_it(*arguments)[1]

    def wait_for(self, name):
        deadline = time.monotonic() + 20
        while not (self.root / name).exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertTrue((self.root / name).exists())

    def holding(self, *arguments):
        """A lease holder that has certainly started its command."""
        child = self.start(*arguments, "--", "sh", "-c", f'touch "{self.root}/started"; exec sleep 30')
        self.addCleanup(child.stdout.close)
        self.wait_for("started")
        return child

    def finish(self, child):
        subprocess.run(["pkill", "-P", str(child.pid)], check=True)
        child.wait(timeout=20)

    def status(self):
        return json.loads(self.run_it("status")[0])

    def test_the_command_runs_with_its_own_status(self):
        self.assertEqual(self.exit_of("backup", "disk", "--", "true"), 0)
        self.assertEqual(self.exit_of("backup", "disk", "--", "sh", "-c", "exit 9"), 9)
        self.assertEqual(self.status()["interrupted"], [], "a backup that ended by itself has cleaned up after itself")

    def test_backups_share_and_maintenance_excludes_them_in_both_directions(self):
        backup = self.holding("backup", "host")
        self.assertEqual(self.exit_of("backup", "disk", "--", "true"), 0, "backups keep running side by side")
        self.assertEqual(self.exit_of("maintenance", "--", "touch", str(self.root / "ran")), 75)
        self.finish(backup)
        (self.root / "started").unlink()
        self.assertEqual(self.exit_of("clear", "host", "stopped by the test"), 0)
        maintenance = self.holding("maintenance")
        self.assertEqual(self.exit_of("backup", "disk", "--", "touch", str(self.root / "ran")), 75)
        self.assertFalse((self.root / "ran").exists())
        self.finish(maintenance)

    def test_a_backup_can_wait_for_maintenance_to_end(self):
        maintenance = self.start("maintenance", "--", "sh", "-c", f'touch "{self.root}/started"; sleep 1')
        self.wait_for("started")
        self.assertEqual(self.exit_of("backup", "disk", "--wait", "20", "--", "true"), 0)
        maintenance.communicate(timeout=20)

    def test_a_killed_holder_blocks_the_other_side_even_after_its_lock_is_gone(self):
        for holder, other in ((("backup", "disk"), ("maintenance",)), (("maintenance",), ("backup", "disk"))):
            with self.subTest(holder=holder):
                child = self.holding(*holder)
                leftover = subprocess.run(["pgrep", "-P", str(child.pid)], capture_output=True, text=True).stdout.split()
                child.send_signal(signal.SIGKILL)
                child.wait(timeout=20)
                self.assertEqual(self.exit_of(*other, "--", "true"), 75, "its command still runs and holds the lock")
                subprocess.run(["kill", *leftover], check=True)
                time.sleep(0.2)
                output, status = self.run_it(*other, "--", "true")
                self.assertEqual(status, 75)
                self.assertIn("interrupted", output)
                self.assertEqual(self.exit_of(*holder, "--", "true"), 0, "the same work may be finished")
                self.assertEqual(self.exit_of(*other, "--", "true"), 0)
                (self.root / "started").unlink()

    def test_only_maintenance_that_says_the_guest_is_settled_lifts_its_block(self):
        for status, blocked in ((0, False), (75, False), (3, False), (1, True), (2, True)):
            with self.subTest(status=status):
                self.assertEqual(self.exit_of("maintenance", "--", "sh", "-c", f"exit {status}"), status)
                self.assertEqual(self.exit_of("backup", "disk", "--", "true"), 75 if blocked else 0)

    def test_a_backup_that_does_not_copy_the_guest_only_avoids_live_maintenance(self):
        self.exit_of("maintenance", "--", "false")
        self.assertEqual(self.exit_of("backup", "disk", "--", "true"), 75)
        self.assertEqual(self.exit_of("backup", "host", "--not-guest", "--", "true"), 0)
        maintenance = self.holding("maintenance")
        self.assertEqual(self.exit_of("backup", "host", "--not-guest", "--", "true"), 75)
        self.finish(maintenance)

    def test_the_backup_that_covers_the_guest_can_never_claim_not_to_touch_it(self):
        self.exit_of("maintenance", "--", "false")  # an unresolved run, which that option would ignore
        receipt = (self.state / "recovery.json").read_text()
        for command in (COPY, ["touch", str(self.root / "ran")]):
            output, status = self.run_it("backup", "vm", "--not-guest", "--", *command)
            self.assertEqual((status, "covers the guest" in output), (75, True))
        self.assertFalse((self.root / "ran").exists())
        self.assertEqual((self.state / "recovery.json").read_text(), receipt)
        self.exit_of("maintenance", "--", "true")
        words = ["vm", "--not-guest", "--", *COPY]
        self.identify(units={"vm-copy.service": words, "host-copy.service": ["host", "--not-guest", "--", *HOST_COPY]})
        self.show_units(**{"vm-copy.service": self.unit(*words)})
        self.assertIsNone(self.told(), "nor as a reviewed unit")

    def test_the_guests_backup_command_is_recognized_under_any_name(self):
        ran = self.root / "ran"
        copy = ["touch", str(ran)]
        units = {"vm-copy.service": ["vm", "--", *copy], "host-copy.service": ["host", "--not-guest", "--", *HOST_COPY]}
        self.identify(command=copy, units=units)
        self.show_units(**{"vm-copy.service": self.unit("vm", "--", *copy)})
        self.assertEqual(self.exit_of("maintenance", "--", "false"), 1)
        receipt = (self.state / "recovery.json").read_text()
        self.assertEqual(self.exit_of("backup", "host", "--not-guest", "--", *copy), 75)
        self.assertEqual(self.exit_of("backup", "other", "--", *copy), 75, "held back by the unresolved run")
        self.assertEqual((ran.exists(), (self.state / "recovery.json").read_text()), (False, receipt))
        self.assertEqual(self.exit_of("backup", "host", "--not-guest", "--", "true"), 0, "the workstation's own still runs")
        self.assertEqual((self.state / "recovery.json").read_text(), receipt)
        self.exit_of("maintenance", "--", "true")
        self.assertEqual(self.exit_of("backup", "other", "--", *copy), 0)
        self.assertEqual((ran.exists(), (self.state / "recovery.json").exists()), (True, False), "it replaced that image")

    def test_the_guests_command_ends_an_attested_image_even_with_a_damaged_identity(self):
        self.identity.write_text("{torn")
        self.assertEqual(self.exit_of("backup", "other", "--", "true"), 0)
        self.assertTrue((self.state / "recovery.json").exists())
        self.assertEqual(self.exit_of("backup", "other", "--", *COPY), 0)
        self.assertFalse((self.state / "recovery.json").exists())

    def test_without_a_sound_identity_no_backup_can_claim_not_to_touch_the_guest(self):
        self.exit_of("maintenance", "--", "false")
        receipt, ran = (self.state / "recovery.json").read_text(), self.root / "ran"
        for case, damage in (("missing", self.identity.unlink), ("torn", lambda: self.identity.write_text("{torn")),
                             ("writable by others", lambda: self.identity.chmod(0o666)),
                             ("incomplete", lambda: self.identify(command=[])),
                             ("a link", lambda: (self.identity.rename(self.root / "x"), self.identity.symlink_to(self.root / "x")))):
            with self.subTest(case=case):
                self.identify()
                damage()
                for name in ("vm", "host"):
                    self.assertEqual(self.exit_of("backup", name, "--not-guest", "--", "touch", str(ran)), 75)
                self.assertEqual((ran.exists(), (self.state / "recovery.json").read_text()), (False, receipt))
        self.identity.unlink()
        self.identify()
        self.assertEqual(self.exit_of("backup", "host", "--not-guest", "--", *COPY[:2], "exit 7"), 7, "a distinct backup runs again")

    def test_the_guests_command_cannot_be_reviewed_for_a_second_unit(self):
        units = json.loads(self.identity.read_text())["units"]
        for options in (["--not-guest"], []):
            words = ["host", *options, "--", *COPY]
            self.identify(units={**units, "host-copy.service": words})
            self.show_units(**{"host-copy.service": self.unit(*words)})
            self.assertIsNone(self.told())
            self.assertIn("second unit", self.status()["units"])

    def test_the_command_may_have_its_own_double_dash(self):
        self.assertEqual(self.run_it("backup", "disk", "--", "printf", "%s ", "--", "a", "--", "b")[0], "-- a -- b ")

    def test_a_verified_backup_of_the_named_job_is_the_recovery_image(self):
        (self.state / "recovery.json").unlink()
        before = time.time()
        self.assertEqual(self.exit_of("backup", "vm", "--", *COPY), 0)
        target, taken = self.told().split()
        self.assertEqual(target, TARGET)
        self.assertTrue(before - 1 <= int(taken) <= time.time(), "as old as the start of the copy, not its end")

    def test_without_a_known_recent_image_of_this_guest_maintenance_does_not_start(self):
        receipt, good = self.state / "recovery.json", (self.state / "recovery.json").read_text()

        def refused(case):
            with self.subTest(case=case):
                self.assertIsNone(self.told())
                self.assertTrue(self.status()["owner_action"])
                self.assertNotEqual(self.status()["recovery"], "ok")
        receipt.unlink()
        refused("missing")
        for case, change in (("stale", dict(taken=time.time() - 181 * 3600)), ("future", dict(taken=time.time() + 7200)),
                             ("other guest", dict(target="other")), ("other job", dict(backup="host")), ("no time", dict(taken=None))):
            receipt.write_text(json.dumps({**json.loads(good), **change}))
            refused(case)
        receipt.write_text("damaged")
        refused("damaged")
        receipt.write_text(good)
        receipt.chmod(0o666)
        refused("writable by others")
        receipt.chmod(0o644)
        self.assertIsNotNone(self.told())
        for case, change in (("too generous", dict(max_age_hours=1000)), ("no target", dict(target="vm"))):
            self.identify(**change)
            refused(case)
        self.identity.unlink()
        refused("never identified")

    def test_only_a_success_of_exactly_that_command_counts_and_a_newer_failure_withdraws_the_last(self):
        for name, command, recoverable in (("host", ["true"], True), ("host", COPY, False), ("vm", ["true"], False), ("vm", COPY, True),
                                           ("vm", ["sh", "-c", "exit 1"], False)):
            with self.subTest(name=name, command=command):
                self.exit_of("backup", name, "--", *command)
                self.assertEqual(self.told() is not None, recoverable)
        self.exit_of("backup", "vm", "--", *COPY)
        self.identify(command=["another"], units={"vm-copy.service": ["vm", "--", "another"], "host-copy.service": ["host", "--", "x"]})
        self.show_units(**{"vm-copy.service": self.unit("vm", "--", "another"), "host-copy.service": self.unit("host", "--", "x")})
        self.assertIsNone(self.told(), "the receipt was for another command")
        self.assertEqual(self.exit_of("backup", "vm", "--", *COPY), 0)
        self.identity.write_text("damaged")
        self.assertEqual(self.exit_of("backup", "vm", "--", *COPY), 0, "a backup never depends on this")

    def test_a_backups_success_is_no_receipt_unless_the_owner_vouched_for_what_it_means(self):
        self.assertIsNotNone(self.told(), "attested")
        for vouched in (None, False, 1, "yes"):
            with self.subTest(vouched=vouched):
                self.identify(verified_command=vouched)
                document = json.loads(self.identity.read_text())
                if vouched is None:
                    del document["verified_command"]  # as `draft` writes it
                    self.identity.write_text(json.dumps(document))
                    self.assertEqual(self.exit_of("attest", self.ago(1), "generation-1"), 0)
                    self.assertIsNotNone(self.told(), "the owner's own receipt needs no such promise")
                self.assertEqual(self.exit_of("backup", "vm", "--", *COPY), 0)
                self.assertFalse((self.state / "recovery.json").exists(), "that run may have replaced the attested image")
                self.assertIsNone(self.told())
                self.assertTrue(self.status()["owner_action"], "and the owner is told")
        self.identify()
        self.assertEqual(self.exit_of("backup", "vm", "--", *COPY), 0)
        self.assertIsNotNone(self.told())
        self.identify(verified_command=False)
        self.assertIsNone(self.told(), "a receipt from before the promise was withdrawn")

    def test_an_attested_image_ends_when_its_backup_starts_whatever_becomes_of_the_identity(self):
        for case, damage in (("unreadable", lambda: self.identity.write_text("{torn")), ("missing", self.identity.unlink),
                             ("another backup named", lambda: self.identify(backup="host"))):
            with self.subTest(case=case):
                self.identify()
                self.assertEqual(self.exit_of("attest", self.ago(1), "generation-1"), 0)
                damage()
                self.assertEqual(self.exit_of("backup", "disk", "--", "true"), 0)
                self.assertTrue((self.state / "recovery.json").exists(), "another backup does not touch that image")
                self.assertEqual(self.exit_of("backup", "vm", "--", *COPY), 0, "and a backup never depends on this")
                self.identify()
                self.assertIsNone(self.told())

    def test_an_owner_receipt_is_bounded_and_dated(self):
        for taken in (self.ago(200), self.ago(-2), "2026-12-22T10:00:00", "yesterday"):
            self.assertNotEqual(self.exit_of("attest", taken, "generation-2"), 0)
        self.assertNotEqual(self.exit_of("attest", self.ago(1), "bad reference"), 0)

    def test_no_owner_receipt_while_that_backup_is_interrupted(self):
        child = self.holding("backup", "vm")
        self.finish(child)
        self.assertNotEqual(self.exit_of("attest", self.ago(1), "generation-2"), 0)

    def test_an_unsettled_guest_can_be_settled_without_an_image_so_that_a_backup_can_run_again(self):
        self.exit_of("maintenance", "--", "false")
        (self.state / "recovery.json").unlink()
        self.assertEqual(self.told(), "", "started, and told that there is none")
        self.assertEqual(self.exit_of("backup", "vm", "--", *COPY), 0)

    def test_the_owner_can_clear_an_interrupted_backup_but_not_a_live_one_or_maintenance(self):
        backup = self.holding("backup", "disk")
        self.assertNotEqual(self.exit_of("clear", "disk", "looked at it"), 0)
        self.finish(backup)
        self.assertEqual(self.exit_of("maintenance", "--", "true"), 75)
        self.assertEqual(self.exit_of("clear", "disk", "looked at it"), 0)
        self.assertEqual(self.exit_of("maintenance", "--", "false"), 1)
        self.assertNotEqual(self.exit_of("clear", "maintenance", "looked at it"), 0, "a passed verification does that")

    def test_deferrals_in_a_row_are_counted_for_the_mail_helper(self):
        for _ in range(3):
            self.exit_of("maintenance", "--", "sh", "-c", "exit 75")
        self.assertEqual(self.status()["deferred"], 3)
        backup = self.holding("backup", "disk")
        self.exit_of("maintenance", "--", "true")
        self.assertEqual(self.status()["deferred"], 4)
        self.finish(backup)
        self.exit_of("clear", "disk", "stopped by the test")
        self.exit_of("maintenance", "--", "true")
        self.assertEqual(self.status(), dict(schema="ducklab.lease.v1", deferred=0, owner_action=False, interrupted=[],
                                             recovery="ok", units="ok"))
        self.exit_of("maintenance", "--", "sh", "-c", "exit 3")
        self.assertTrue(self.status()["owner_action"])

    def test_an_open_block_outlasts_every_result_that_does_not_settle_the_guest(self):
        self.assertEqual(self.exit_of("maintenance", "--", "false"), 1)
        first = (self.state / "maintenance.marker").read_text()
        for status in (75, 3, 1, 2):
            self.assertEqual(self.exit_of("maintenance", "--", "sh", "-c", f"exit {status}"), status)
            self.assertEqual((self.state / "maintenance.marker").read_text(), first, "still about the run that left it")
            self.assertEqual(self.exit_of("backup", "vm", "--", *COPY), 75)
        self.assertEqual(self.exit_of("maintenance", "--", "true"), 0)
        self.assertEqual(self.exit_of("backup", "vm", "--", *COPY), 0)


HOST = LEASE.parent / "ducklab-maintenance-host"
HOME = "HOME = Path(pwd.getpwuid(os.getuid()).pw_dir)"
# The guest's answers over SSH, from guest.json; `start` is a run that ends at once with the given outcome.
SSH = '''#!/usr/bin/python3 -I
import json, sys
path = "{root}/guest.json"
guest, words = json.load(open(path)), sys.argv[-1].split()[3:]
if not guest["up"]:
    sys.exit(255)
if words[0] == "status":
    print(json.dumps(dict(guest["status"], hold=guest["hold"], active=guest["active"], boot="b")))
elif words[0] == "start":
    if guest["start"]:
        sys.exit(guest["start"])
    guest["status"] = dict(run=words[words.index("--run") + 1], state=guest["state"], outcome=guest["outcome"], reasons=[])
elif words[0] == "verify":
    if not guest["healthy"]:
        print(json.dumps(dict(failed=True, reasons=[guest["reason"]])))
        sys.exit(1)
    guest["hold"] = False
json.dump(guest, open(path, "w"))
'''


class SettlementTest(unittest.TestCase):
    """The real lease around the real host program. Only the guest behind ssh is simulated."""

    ago, unit = staticmethod(LeaseTest.ago), staticmethod(LeaseTest.unit)
    for name in ("identify", "show_units", "start", "run_it", "exit_of", "status"):
        locals()[name] = getattr(LeaseTest, name)

    def setUp(self):
        LeaseTest.setUp(self)
        text = HOST.read_text()
        self.assertEqual((text.count(HOME), text.count("\nPOLL = 10\n")), (1, 1))
        self.program = self.root / "host"
        self.program.write_text(text.replace(HOME, f'HOME = Path("{self.root}")').replace("\nPOLL = 10\n", "\nPOLL = 0\n"))
        self.config = self.root / ".config/ducklab/maintenance.json"
        self.config.parent.mkdir(parents=True)
        self.config.write_text(json.dumps(dict(schema="ducklab.maintenance-host.v1", admin_alias="guest-admin", guest_alias="guest",
                                               relay_ensure=[], relay_restart=[])))
        self.config.chmod(0o600)
        (self.root / "ssh").write_text(SSH.replace("{root}", str(self.root)))
        (self.root / "ssh").chmod(0o755)
        path = mock.patch.dict(os.environ, PATH=f"{self.root}:{os.environ['PATH']}")
        path.start()
        self.addCleanup(path.stop)
        self.good = dict(up=True, hold=False, active=False, healthy=True, start=0, state="finished", outcome="unchanged",
                         reason="transaction-failed", status={})

    def night(self, mode="scheduled", **guest):
        (self.root / "guest.json").write_text(json.dumps({**self.good, **guest}))
        return self.exit_of("maintenance", "--", "/usr/bin/python3", "-I", str(self.program), mode)

    def backup(self):
        """Whether the backup that replaces the recovery image may run."""
        receipt = (self.state / "recovery.json").read_text()
        status = self.exit_of("backup", "vm", "--", *COPY)
        if status:
            self.assertEqual((self.state / "recovery.json").read_text(), receipt, "the good image stays the recorded one")
        return status == 0

    def fail_a_run(self):
        self.assertEqual(self.night(hold=True, healthy=False, outcome="failed"), 1)
        self.assertFalse(self.backup())

    def test_after_a_failed_run_no_ambiguous_result_lets_a_backup_replace_the_image(self):
        self.fail_a_run()
        for case, status, guest in (("unreachable", 75, dict(up=False)), ("clock skew", 75, dict(start=75)),
                                    ("refused", 3, dict(start=1)), ("still held", 1, dict(hold=True, healthy=False, outcome="failed")),
                                    ("restart owed", 3, dict(hold=True, healthy=False, reason="restart-owed")),
                                    ("still at work", 75, dict(start=75, active=True)), ("ended early", 1, dict(state="running"))):
            with self.subTest(case=case):
                self.assertEqual(self.night(**guest), status)
                self.assertFalse(self.backup())
        settings = self.config.read_text()
        for case, change in (("open to others", lambda: self.config.chmod(0o644)), ("damaged", lambda: self.config.write_text("{")),
                             ("missing", self.config.unlink)):
            with self.subTest(settings=case):
                change()
                self.assertEqual(self.night(), 3)
                self.assertFalse(self.backup())
                self.config.write_text(settings)
                self.config.chmod(0o600)

    def test_a_proven_recovery_lets_the_backup_run_again_whatever_else_the_run_did(self):
        for case, mode, guest in (("verified by the guest's own run", "scheduled", {}),
                                  ("verified by hand, outside the window", "manual", dict(outcome="deferred")),
                                  ("verified through the host", "scheduled", dict(hold=True, outcome="failed")),
                                  ("healthy, but something else needs the owner", "scheduled", dict(outcome="failed"))):
            with self.subTest(case=case):
                self.fail_a_run()
                self.assertEqual(self.night(mode, **guest), 0)
                self.assertTrue(self.backup())

    def test_a_first_deferral_leaves_no_block(self):
        for guest, status in ((dict(up=False), 75), (dict(start=75), 75), (dict(outcome="deferred"), 75), (dict(start=1), 3),
                              (dict(outcome="failed"), 3)):
            with self.subTest(guest=guest):
                self.assertEqual(self.night(**guest), status)
                self.assertTrue(self.backup())


if __name__ == "__main__":
    unittest.main()
