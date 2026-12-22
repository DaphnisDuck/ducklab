"""Tests for guest/maintenance/ducklab-maintenance: its real decisions and files, against a simulated guest.

Only the outside is replaced: the clock, the paths and the one function that runs other programs.
"""

from datetime import date, datetime, timedelta
import fcntl
import hashlib
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
HELPER = ROOT / "guest/maintenance/ducklab-maintenance"
CHICAGO = ZoneInfo("America/Chicago")
WEDNESDAY, SUNDAY = (2026, 12, 23), (2026, 12, 27)
KEYRING = "/usr/share/keyrings/debian-archive-keyring.gpg"
STABLE = [f"Debian|Debian|trixie|{KEYRING}|yes", f"Debian|Debian|trixie-updates|{KEYRING}|yes",
          f"Debian|Debian-Security|trixie-security|{KEYRING}|yes",
          f"Debian Backports|Debian Backports|trixie-backports|{KEYRING}|yes"]
GUEST_ID = "11111111-2222-3333-4444-555555555555"
INST = "Inst {} [{}] ({} Debian-Security:13/stable-security [amd64])"


# What `retention audit --json --totals` prints when it assessed everything.
AUDIT = [dict(level="INFO", kind="retention-project", project="sample", candidates=1, keep=2, reasons="active:1,recent:1"),
         dict(level="INFO", kind="retention-total", candidates=1, keep=2, planned=0, unassessed=0)]


class Killed(BaseException):
    """The helper is gone at this instant, as after SIGKILL or a power loss."""


class Guest:
    """What the helper can see and change outside its own files."""

    def __init__(self, module, root):
        self.module, self.root, self.calls, self.took, self.on = module, root, [], {}, {}
        self.packages, self.updates = {"sudo": "1", "linux-image-cloud-amd64": "1"}, {}
        self.busy, self.problems, self.audit, self.failed = [], [], "", []
        self.facts = dict(projects={"sample": {"head": "a"}}, timers=["ducklab-health.timer"])
        self.targets, self.policy = list(STABLE), (ROOT / "guest/maintenance/99ducklab-maintenance").read_text()
        self.units, self.boot, self.kernels, self.upgrade_status = {}, "boot-1", ("6.12.1", "6.12.1"), 0
        self.tools, self.clock = {"tools": []}, 0
        self.archives, self.kept, self.planned = root / "state/archives", {}, ""
        self.download_status, self.undo_status, self.broken = 0, 0, ""
        self.retention, self.retention_status = list(AUDIT), 0
        (root / "etc").mkdir()
        (root / "reboot-required").unlink(missing_ok=True)

    def at(self, hour, minute=0, day=WEDNESDAY):
        self.clock = datetime(*day, hour, minute, tzinfo=CHICAGO).timestamp()

    def restart(self):
        self.boot = "boot-2"
        self.kernels = (self.kernels[1],) * 2
        (self.root / "reboot-required").unlink(missing_ok=True)

    def names(self):
        return [name for name, _, _ in self.calls]

    def call(self, argv, timeout=None, **options):
        name, out, status = self.name(list(argv)), "", 0
        self.calls.append((name, argv, timeout))
        self.clock += self.took.get(name, 1)
        if name in self.on:
            self.on[name]()
        if name in ("simulate", "plan"):
            offered = {**self.updates, **(self.kept if name == "simulate" else {})}
            out = "\n".join(INST.format(package, self.packages[package], new) for package, new in offered.items()
                            if self.packages.get(package) != new) + self.planned * (name == "plan")
        elif name == "archives":
            out = "\n".join(f"'mirror+file:/x/{file}' {file} {len(data)} SHA256:{hashlib.sha256(data).hexdigest()}"
                            for file, data in self.files().items())
        elif name == "download":
            status = self.download_status
            if not status:
                self.fetch()
        elif name == "install":
            # As shown for apt 3.0: without its archives apt refuses, but it only looks at their size.
            missing = "--no-download" in argv and any(
                not (self.archives / file).exists() or (self.archives / file).stat().st_size != len(data)
                for file, data in self.files().items())
            status = 100 if missing else self.upgrade_status
            if not status:
                self.packages.update(self.updates)
        elif name == "check":
            status = 100 if self.broken else 0
        elif name == "packages":
            out = "".join(f"{package}\t{version}\tinstalled\n" for package, version in self.packages.items())
        elif name == "targets":
            out = "\n".join(self.targets)
        elif name == "apt-config":
            effective = self.policy if "-c" in argv or self.module.DROPIN.exists() else ""
            out = subprocess.run(["apt-config", "-c", self.write("apt.conf", effective), "dump"], capture_output=True,
                                 text=True, env={"PATH": "/usr/bin"}, check=True).stdout
        elif name == "audit":
            out = self.audit
        elif name == "failed":
            out = "\n".join(f"{unit} loaded failed failed x" for unit in self.failed)
        elif name == "unit-state":
            always = {"ssh.service", f"user@{self.module.account()[0]}.service"}
            out = self.units.get(argv[-1], "active" if argv[-1] in always else "inactive") + "\n"
        elif name == "quiescent":
            out = json.dumps(dict(busy=self.busy))
        elif name == "facts":
            out = json.dumps(dict(problems=self.problems, facts=self.facts))
        elif name == "undo":
            status, out = self.undo_status, json.dumps(dict(tools=[]))
            self.problems[:] = [problem for problem in self.problems if problem != "tool:claude"]
        elif name == "tools":
            out = json.dumps(self.tools)
        elif name == "retention":
            out, status = "\n".join(row if isinstance(row, str) else json.dumps(row) for row in self.retention), self.retention_status
        return subprocess.CompletedProcess(argv, status, out, "")

    def files(self):
        """The archive of every version that is offered and not installed."""
        return {f"{package}_{new}_amd64.deb": f"{package} {new}".encode() for package, new in self.updates.items()
                if self.packages.get(package) != new}

    def fetch(self):
        for file, data in self.files().items():
            self.archives.mkdir(exist_ok=True)
            (self.archives / file).write_bytes(data)

    def write(self, name, text):
        (self.root / name).write_text(text)
        return str(self.root / name)

    @staticmethod
    def name(argv):
        text = " ".join(map(str, argv))
        for mark, name in (("ducklab-maintenance-check quiescent", "quiescent"), ("ducklab-maintenance-check facts", "facts"),
                           ("ducklab-tools activate", "tools"),
                           ("ducklab-tools recover", "undo"), ("retention audit", "retention"), ("dist-upgrade", "simulate"),
                           ("indextargets", "targets"), ("apt-config", "apt-config"), ("--print-uris", "archives"),
                           ("--download-only", "download"), ("--no-download", "install"), ("-s upgrade", "plan"),
                           ("Error-Mode=any update", "update"), ("NoLocking=1 check", "check"),
                           ("unattended-upgrade", "install"), ("dpkg --audit", "audit"),
                           ("dpkg-query", "packages"), ("systemctl reboot", "reboot"), ("-p ActiveState", "unit-state"),
                           ("systemctl --failed", "failed"), ("systemctl start", "start")):
            if mark in text:
                return name
        raise AssertionError(f"unexpected command: {text}")


class MaintenanceTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, sys, "dont_write_bytecode", sys.dont_write_bytecode)
        sys.dont_write_bytecode = True
        self.root = Path(tempfile.mkdtemp(prefix="ducklab-maintenance-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        loader = SourceFileLoader("ducklab_maintenance", str(HELPER))
        self.module = module_from_spec(spec_from_loader(loader.name, loader))
        loader.exec_module(self.module)
        self.guest = Guest(self.module, self.root)
        self.state = self.root / "state"
        self.state.mkdir()
        (self.state / "launch.lock").touch()
        linger = self.root / "linger"
        linger.touch()
        (self.root / "dropin").touch()
        self.volatile = self.root / "volatile"
        self.volatile.mkdir()
        self.codename, self.recovery = "trixie", [GUEST_ID, 24]
        self.sources = self.root / "apt"
        self.sources.mkdir()
        for name, value in dict(STATE=self.state, ETC=self.root / "etc", REBOOT_REQUIRED=self.root / "reboot-required",
                                LINGER=linger, call=self.guest.call, now=lambda: self.guest.clock, account=lambda: (1000, "/home/x"),
                                boot_id=lambda: self.guest.boot, kernels=lambda: self.guest.kernels,
                                codename=lambda: self.codename,
                                guest_id=lambda: GUEST_ID, volatile_roots=lambda: [(self.volatile, "any")],
                                DROPIN=self.root / "dropin", APT=self.sources, free_bytes=lambda: 2 ** 40, rest=self.rest, require_root=lambda: None).items():
            patch = mock.patch.object(self.module, name, value, create=name == "APT")
            patch.start()
            self.addCleanup(patch.stop)
        self.guest.at(4)
        self.runs = 0
        self.weekly(**self.DONE)  # last Sunday's work is done

    def rest(self, seconds):
        self.guest.clock += seconds
        self.guest.on.get("rest", lambda: None)()

    def command(self, *arguments):
        with mock.patch("sys.stdout"):
            return self.module.main(list(arguments))

    def run_it(self, mode="scheduled", *offer):
        self.runs += 1
        self.id = f"{self.runs:012x}"
        self.assertEqual(self.command("start", mode, "--run", self.id, "--host-time", str(int(self.guest.clock)),
                                      *self.image(), *offer), 0)
        self.guest.calls.clear()
        self.command("run")
        return self.status()

    def image(self):
        """The recovery image as the workstation's lease describes it."""
        if not self.recovery:
            return []
        target, hours = self.recovery
        return ["--recovery-target", target, "--recovery-at", str(int(self.guest.clock - hours * 3600))]

    def approve(self, *tools):
        """The owner's manifest."""
        (self.root / "etc/tools.json").write_text(json.dumps(dict(schema="ducklab.tools.v1", tools=tools)))

    DONE = dict(tools="2026-12-20", automatic="2026-12-20", retention="2026-12-20", waiting=None)

    def weekly(self, **record):
        (self.state / "weekly.json").write_text(json.dumps(record))

    def status(self):
        return json.loads((self.state / "status.json").read_text())

    def hold(self):
        return (self.state / "hold.json").exists()

    def receipts(self):
        return [json.loads(line) for line in (self.state / "receipts.jsonl").read_text().splitlines()]


class WeeklyTest(MaintenanceTest):
    """Sunday's tools and retention audit stay due until a night has done them."""

    def setUp(self):
        super().setUp()
        (self.root / "etc/tools.json").write_text(json.dumps(dict(schema="ducklab.tools.v1", tools=[])))

    def night(self, day, hour=4, minute=0, verify=True, offer=None):
        """The weekly stages one night ran. Without another OFFER the workstation has checked and found nothing new."""
        self.guest.at(hour, minute, day)
        sunday = date(*day) - timedelta(days=date(*day).isoweekday() % 7)
        self.run_it("scheduled", *(["--no-tool", str(sunday)] if offer is None else offer))
        ran = [name for name in ("tools", "retention") if name in self.guest.names()]
        if verify:
            self.assertEqual(self.command("verify"), 0)
        return ran

    def waiting(self):
        return json.loads((self.state / "weekly.json").read_text())["waiting"]

    def test_a_missed_sunday_is_made_up_once_and_the_next_week_starts_on_sunday(self):
        self.guest.busy = ["agent-session"]
        for day in ((2026, 12, 27), (2026, 12, 28)):
            self.assertEqual(self.night(day), [])
        self.assertTrue(self.waiting())
        self.guest.busy = []
        self.assertEqual(self.night((2026, 12, 29)), ["tools", "retention"])
        self.assertIsNone(self.waiting())
        for day in ((2026, 12, 29), (2026, 12, 30), (2027, 1, 2)):  # the same night again, and over the new year
            self.assertEqual(self.night(day), [])
        self.assertEqual(self.night((2027, 1, 3)), ["tools", "retention"])

    def test_a_sunday_without_any_run_is_made_up_and_two_missed_ones_are_one(self):
        self.assertEqual(self.night((2027, 1, 5)), ["tools", "retention"])
        self.assertEqual(self.night((2027, 1, 6)), [])

    def test_the_week_follows_the_local_date_across_clock_changes(self):
        for sunday, monday in (((2027, 3, 14), (2027, 3, 15)), ((2027, 11, 7), (2027, 11, 8))):
            self.assertEqual(self.night(tuple([*sunday[:2], sunday[2] - 1])), ["tools", "retention"], "Saturday, last week's")
            self.assertEqual(self.night(sunday), ["tools", "retention"])
            self.assertEqual(self.night(monday), [])

    def test_a_long_package_transaction_leaves_only_what_did_not_fit(self):
        self.guest.updates = {"sudo": "2"}
        self.guest.took["install"] = 55 * 60
        self.assertEqual(self.night(SUNDAY), [])
        self.guest.took["install"] = 1
        self.guest.took["tools"] = 15 * 60
        self.assertEqual(self.night((2026, 12, 28), 4, 39), ["tools"])
        self.assertEqual(self.night((2026, 12, 29)), ["retention"])

    def test_an_owed_restart_comes_first_and_the_weekly_work_the_night_after(self):
        self.guest.updates = {"linux-image-cloud-amd64": "2"}
        self.guest.on["install"] = lambda: setattr(self.guest, "kernels", ("6.12.1", "6.12.2"))
        self.guest.took["install"] = 50 * 60
        self.assertEqual(self.night(SUNDAY, verify=False), [])
        self.assertEqual(self.night((2026, 12, 28), verify=False), [])
        self.assertTrue(self.status()["reboot_due"])
        self.assertEqual(self.command("reboot", "--run", self.id), 0)
        self.guest.restart()
        self.assertEqual(self.command("verify"), 0)
        self.assertEqual(self.night((2026, 12, 29)), ["tools", "retention"])

    def test_a_restart_stays_owed_even_when_the_status_and_the_signs_of_it_are_lost(self):
        self.guest.updates = {"libc6": "2"}
        self.guest.packages["libc6"] = "1"
        self.guest.took["install"] = 50 * 60
        self.night((2026, 12, 23), verify=False)
        self.assertEqual(self.command("verify"), 1)
        self.assertEqual(json.loads((self.state / "hold.json").read_text())["phase"], "restart-owed")
        (self.state / "status.json").write_text("{torn")
        self.guest.packages["libc6"] = "1"  # nothing but the hold remembers it
        for arguments in ((), ("--accept",), ("--repaired",), ("--accept", "--repaired")):
            self.assertEqual(self.command("verify", *arguments), 1, "no option talks it away")
        self.assertTrue(self.hold())
        self.guest.restart()  # by the owner
        self.assertEqual(self.command("verify", "--accept"), 0)
        self.assertFalse(self.hold())

    def test_a_tool_that_could_not_be_tried_is_tried_again_but_a_failed_one_waits_a_week(self):
        for reason in ("in-use", "not-staged", "digest"):
            self.weekly(**self.DONE)
            self.guest.tools = {"tools": [dict(name="glow", outcome="held", reason=reason)]}
            self.assertEqual(self.night(SUNDAY), ["tools", "retention"])
            self.assertEqual(self.night((2026, 12, 28)), ["tools"])
        self.guest.tools = {"tools": [dict(name="glow", outcome="failed", reason="does-not-start")]}
        self.assertEqual(self.night((2026, 12, 29)), ["tools"])
        self.assertEqual(self.night((2026, 12, 30)), [])

    GLOW = ("--tool", "glow", "3.2.0", "a" * 64)

    def activated(self):
        return [tool["name"] for tool in json.loads((self.state / "tools.json").read_text())["tools"]]

    def test_an_automatic_tool_stays_due_until_the_workstation_has_checked_this_week(self):
        (self.root / "etc/tools.json").unlink()
        self.assertEqual(self.night(SUNDAY, offer=()), ["retention"], "the workstation could not say, so nothing is settled")
        self.assertTrue(self.waiting())
        self.guest.tools = {"tools": [dict(name="glow", outcome="activated", reason="")]}
        self.assertEqual(self.night((2026, 12, 28), offer=self.GLOW), ["tools"])
        self.assertEqual(self.activated(), ["glow"])
        self.assertIsNone(self.waiting())
        self.assertEqual(self.night((2026, 12, 29), offer=self.GLOW), [], "exactly once")

    def test_a_checked_week_without_an_update_is_quiet_and_done(self):
        (self.root / "etc/tools.json").unlink()
        self.assertEqual(self.night(SUNDAY), ["retention"])
        self.assertIsNone(self.waiting())
        self.assertEqual(self.status()["tools"], [])

    def test_only_a_statement_about_this_very_week_counts(self):
        for stale in ("2026-12-20", "2027-01-03"):
            self.night(SUNDAY, offer=("--no-tool", stale))
            self.assertTrue(self.waiting())
        for wrong in (("--no-tool", "today"), ("--no-tool", "2026-12-27;x"), ("--no-tool", "2026-12-27", *self.GLOW)):
            with self.subTest(wrong=wrong), self.assertRaises((ValueError, SystemExit)), mock.patch("sys.stderr"):
                self.command("start", "scheduled", "--run", "0" * 12, "--host-time", str(int(self.guest.clock)), *wrong)

    def test_approved_tools_do_not_wait_for_the_automatic_one_nor_run_again_with_it(self):
        self.guest.tools = {"tools": [dict(name="herdr", outcome="failed", reason="does-not-start")]}
        self.assertEqual(self.night(SUNDAY, offer=()), ["tools", "retention"])
        self.assertEqual(self.night((2026, 12, 28), offer=()), [], "the owner's entries are done")
        self.guest.tools = {"tools": [dict(name="glow", outcome="held", reason="not-staged")]}
        self.assertEqual(self.night((2026, 12, 29), offer=self.GLOW), ["tools"])
        self.assertEqual(self.activated(), ["glow"])
        self.guest.tools = {"tools": [dict(name="glow", outcome="activated", reason="")]}
        self.assertEqual(self.night((2026, 12, 30), offer=self.GLOW), ["tools"])
        self.assertIsNone(self.waiting())

    def test_a_pinned_glow_waits_for_no_discovery(self):
        (self.root / "etc/tools.json").write_text(json.dumps(dict(schema="ducklab.tools.v1", tools=[
            dict(name="glow", version="3.1.0", approval="#1", acceptance="", files={"glow": "c" * 64})])))
        self.assertEqual(self.night(SUNDAY, offer=()), ["tools", "retention"])
        self.assertIsNone(self.waiting())

    def test_an_audit_counts_only_when_it_says_that_it_assessed_everything(self):
        project, total = AUDIT
        for case, rows, status in (
                ("no output", [], 0), ("nonzero", AUDIT, 2), ("cut short", [project], 0), ("not JSON", ["retention-total unassessed=0"], 0),
                ("torn", [project, json.dumps(total)[:-5]], 0), ("partial", [project, dict(total, unassessed=1)], 0),
                ("no count", [project, {key: value for key, value in total.items() if key != "unassessed"}], 0),
                ("not a number", [project, dict(total, unassessed=False)], 0), ("two totals", [total, total], 0),
                ("something after it", [total, project], 0),
                ("unreadable records", [dict(level="WARN", kind="retention-unsearched", records=1), *AUDIT], 0),
                ("a check failed", [dict(project, reasons="active:1,check-failed:1"), total], 0)):
            with self.subTest(case=case):
                self.weekly(**self.DONE)
                self.guest.retention, self.guest.retention_status = rows, status
                self.assertEqual(self.night(SUNDAY), ["tools", "retention"])
                self.assertEqual(self.night((2026, 12, 28)), ["retention"], "still due, and only that")
        self.guest.retention, self.guest.retention_status = list(AUDIT), 0
        self.assertEqual(self.night((2026, 12, 29)), ["retention"])
        self.assertEqual(self.night((2026, 12, 30)), [])

    def test_what_the_audit_said_stays_in_the_journal(self):
        self.guest.retention = ["not JSON", *AUDIT]
        self.guest.at(4, 0, SUNDAY)
        with mock.patch.object(self.module, "print", create=True) as printed:
            self.run_it()
        shown = "\n".join(str(call.args[0]) for call in printed.call_args_list if call.args)
        self.assertIn("not JSON\n" + json.dumps(AUDIT[0]), shown)

    def test_damaged_missing_or_future_records_mean_due_and_never_stop_debian_updates(self):
        for record in ("{torn", "[]", '{"tools": "2030-01-06", "retention": 7}', None):
            with self.subTest(record=record):
                (self.state / "weekly.json").unlink()
                if record:
                    (self.state / "weekly.json").write_text(record)
                self.assertEqual(self.night(WEDNESDAY), ["tools", "retention"])
                self.assertEqual(self.night(WEDNESDAY), [])

    def test_a_preflight_neither_does_nor_postpones_weekly_work(self):
        self.guest.at(4, 0, SUNDAY)
        before = (self.state / "weekly.json").read_text()
        self.run_it("preflight")
        self.assertEqual((self.state / "weekly.json").read_text(), before)


class OfferTest(MaintenanceTest):
    """The one tool the workstation may offer for activation without the owner, bound to its digest by the start itself."""

    OFFER = ("glow", "3.2.0", "a" * 64)

    def setUp(self):
        super().setUp()
        self.guest.at(4, 0, SUNDAY)

    def offer(self, *offer, mode="scheduled"):
        self.runs += 1
        self.id = f"{self.runs:012x}"
        status = self.command("start", mode, "--run", self.id, "--host-time", str(int(self.guest.clock)), *self.image(),
                              "--tool", *offer)
        self.assertEqual(status, 0)
        self.guest.calls.clear()
        self.command("run")

    def used(self):
        """The manifest the tools were activated from."""
        manifest, = [argv[-1] for name, argv, _ in self.guest.calls if name == "tools"]
        return Path(manifest), json.loads(Path(manifest).read_text())["tools"]

    def test_an_offered_glow_is_activated_by_exactly_that_digest(self):
        self.offer(*self.OFFER)
        path, tools = self.used()
        self.assertEqual(tools, [dict(name="glow", version="3.2.0", approval="automatic", acceptance="", files={"glow": "a" * 64})])
        self.assertEqual(path.parent, self.state, "root's own file, not one that the ordinary account could replace")
        self.assertTrue(self.hold())

    def test_the_owners_approvals_stay_and_an_entry_for_glow_pins_it(self):
        claude = dict(name="claude", version="2.1.360", approval="#1", acceptance="#1", files={"claude": "b" * 64})
        glow = dict(name="glow", version="3.1.0", approval="#1", acceptance="", files={"glow": "c" * 64})
        for owners, expected in (([claude], ["claude", "glow"]), ([claude, glow], ["claude", "glow"])):
            (self.root / "etc/tools.json").write_text(json.dumps(dict(schema="ducklab.tools.v1", tools=owners)))
            self.weekly()
            self.guest.at(4, 0, SUNDAY)
            self.offer(*self.OFFER)
            tools = self.used()[1]
            self.assertEqual([tool["name"] for tool in tools], expected)
            self.assertEqual(tools[:len(owners)], owners)
            self.command("verify")

    def test_nothing_else_can_be_offered(self):
        for offer in (("claude", "2.1.360", "a" * 64), ("go", "1.27.5", "a" * 64), ("glow", "../x", "a" * 64),
                      ("glow", "3.2.0", "A" * 64), ("glow", "3.2.0", "a" * 63)):
            with self.subTest(offer=offer), self.assertRaises(ValueError):
                self.command("start", "scheduled", "--run", "0" * 12, "--host-time", str(int(self.guest.clock)), "--tool", *offer)
        self.assertFalse((self.state / "request.json").exists())

    def test_an_unusable_owner_manifest_is_the_owners_to_repair_and_activates_nothing(self):
        (self.root / "etc/tools.json").write_text("{torn")
        self.offer(*self.OFFER)
        self.assertNotIn("tools", self.guest.names())
        self.assertEqual([tool["outcome"] for tool in self.status()["tools"]], ["failed"])


class DailyTest(MaintenanceTest):
    def test_an_update_is_held_until_verified_and_leaves_a_receipt(self):
        self.guest.updates = {"sudo": "2"}
        status = self.run_it()
        self.assertEqual((status["outcome"], status["packages"], status["reboot_due"]), ("changed", 1, False))
        self.assertTrue(self.hold())
        self.assertEqual(self.command("verify", "--run", self.id), 0)
        self.assertFalse(self.hold())
        self.assertEqual(self.receipts()[0]["versions"], {"sudo": ["1", "2"]})

    def test_an_unchanged_guest_starts_no_transaction_and_needs_no_hold(self):
        status = self.run_it()
        self.assertEqual((status["outcome"], status["packages"]), ("unchanged", 0))
        self.assertFalse(self.hold())
        for name in ("download", "install", "tools", "retention", "reboot"):
            self.assertNotIn(name, self.guest.names())

    def test_the_transaction_has_no_deadline_but_is_not_started_late(self):
        self.guest.updates = {"sudo": "2"}
        self.guest.took["install"] = 5400  # past 05:00
        self.assertEqual(self.run_it()["outcome"], "changed")
        self.assertEqual(self.guest.names()[self.guest.names().index("install") + 1:].count("install"), 0)
        self.assertEqual([timeout for name, _, timeout in self.guest.calls if name == "install"], [None])
        self.command("verify")
        self.guest.at(4)
        self.guest.updates = {"sudo": "3"}
        self.guest.took["download"] = 2700
        status = self.run_it()
        self.assertEqual((status["outcome"], status["reasons"]), ("deferred", ["insufficient-time"]))
        self.assertNotIn("install", self.guest.names())
        self.assertFalse(self.hold())

    def test_a_crash_in_the_transaction_blocks_everything_until_the_guest_qualifies(self):
        self.guest.updates = {"sudo": "2"}

        def crash():
            self.guest.audit = "sudo is half configured"
            raise Killed
        self.guest.on["install"] = crash
        with self.assertRaises(Killed):
            self.run_it()
        self.guest.on.clear()
        self.assertTrue(self.hold())
        self.guest.boot = "boot-2"  # and it was restarted
        self.guest.at(4)
        status = self.run_it()
        self.assertEqual((status["outcome"], status["reasons"]), ("failed", ["dpkg-interrupted"]))
        self.assertTrue(self.hold())
        self.assertNotIn("update", self.guest.names())
        self.guest.audit = ""  # the owner repaired it, but has not said so
        self.assertEqual(self.run_it()["reasons"], ["transaction-failed"])
        self.assertNotIn("update", self.guest.names())
        self.assertEqual(self.command("verify", "--repaired"), 0)
        self.assertEqual(self.run_it()["outcome"], "changed")


class GateTest(MaintenanceTest):
    def deferred(self, *reasons, outcome="deferred", mode="scheduled"):
        self.guest.updates = {"sudo": "2"}
        status = self.run_it(mode)
        self.assertEqual((status["outcome"], status["reasons"]), (outcome, list(reasons)))
        self.assertFalse(self.hold())
        self.assertEqual({"install", "tools", "reboot"} & set(self.guest.names()), set())

    def test_a_busy_or_unhealthy_guest_is_left_alone(self):
        self.guest.busy = ["parking:sample", "agent-session"]
        self.deferred("parking:sample", "agent-session")
        self.guest.busy, self.guest.problems = [], ["relay", "policy"]
        self.deferred("relay", "policy")
        self.guest.problems, self.guest.on["quiescent"] = [], lambda: (_ for _ in ()).throw(OSError())
        self.deferred("check-unavailable")

    def test_a_housekeeping_command_that_is_gone_in_a_moment_does_not_cost_the_night(self):
        self.guest.busy = ["parking:sample"]  # the hourly health report also runs git in every project
        self.guest.on["rest"] = self.guest.busy.clear
        self.guest.updates = {"sudo": "2"}
        self.assertEqual(self.run_it()["outcome"], "changed")

    def test_work_that_starts_during_the_download_still_stops_the_transaction(self):
        self.guest.on["download"] = lambda: self.guest.busy.append("agent-session")
        self.deferred("agent-session")

    def test_a_managed_launch_and_maintenance_exclude_each_other(self):
        with (self.state / "launch.lock").open() as launch:
            fcntl.flock(launch, fcntl.LOCK_SH)
            self.deferred("launch-active")

        def launch_now():
            with (self.state / "launch.lock").open() as launch, self.assertRaises(BlockingIOError):
                fcntl.flock(launch, fcntl.LOCK_SH | fcntl.LOCK_NB)
        self.guest.on["install"] = launch_now
        self.assertEqual(self.run_it()["outcome"], "changed")

    def test_only_the_window_and_only_with_time_left(self):
        for hour, minute, reason in ((3, 59, "outside-window"), (4, 41, "insufficient-time"), (5, 0, "outside-window"),
                                     (12, 0, "outside-window")):
            for mode in ("scheduled", "manual"):
                with self.subTest(hour=hour, minute=minute, mode=mode):
                    self.guest.at(hour, minute)
                    self.deferred(reason, mode=mode)
        self.guest.at(4, 0, (2026, 7, 1))  # the same local hour in summer
        self.assertEqual(self.run_it()["outcome"], "changed")

    def test_no_recent_image_of_this_guest_means_no_change(self):
        for recovery, reason in ((None, "no-recovery-image"), (["22222222-2222-3333-4444-555555555555", 1], "recovery-wrong-guest"),
                                 ([GUEST_ID, 193], "recovery-stale"), ([GUEST_ID, -2], "recovery-stale")):
            with self.subTest(reason=reason):
                self.recovery = recovery
                self.deferred(reason)
                self.assertNotIn("update", self.guest.names())
        with mock.patch.object(self.module, "guest_id", lambda: (_ for _ in ()).throw(OSError())):
            self.recovery = [GUEST_ID, 1]
            self.deferred("recovery-wrong-guest")

    def test_another_release_is_never_updated(self):
        self.codename = "forky"
        self.deferred("wrong-release", outcome="failed")

    def test_sources_and_policy_are_checked_again_once_the_lists_are_fresh(self):
        self.guest.on["update"] = lambda: self.guest.targets.append("Vendor|Vendor|trixie|/k.gpg|yes")
        self.deferred("apt-sources", outcome="failed")
        self.guest.targets = list(STABLE)
        self.guest.on["update"] = lambda: setattr(self.guest, "policy", "")
        self.deferred("apt-policy", outcome="failed")

    def test_an_update_that_will_need_a_restart_waits_until_that_would_lose_nothing(self):
        self.guest.packages["libc6"] = "1"
        (self.volatile / "only-copy").write_text("x")
        self.guest.updates = {"sudo": "2", "libc6": "2"}
        status = self.run_it()
        self.assertEqual((status["outcome"], status["reasons"]), ("deferred", ["volatile-files"]))
        self.assertNotIn("install", self.guest.names())
        with mock.patch.object(self.module, "volatile_roots", lambda: (_ for _ in ()).throw(OSError())):
            self.assertEqual(self.run_it()["reasons"], ["volatile-unknown"])
        self.guest.updates = {"sudo": "2"}  # needs none, so it does not wait
        self.guest.at(4)
        self.assertEqual(self.run_it()["outcome"], "changed")

    def test_an_update_that_will_need_a_restart_needs_time_for_both(self):
        self.guest.updates = {"linux-image-cloud-amd64": "2"}
        self.guest.at(4, 30)
        status = self.run_it()
        self.assertEqual((status["outcome"], status["reasons"]), ("deferred", ["insufficient-time"]))

    def test_another_updater_in_progress_or_a_full_disk(self):
        self.guest.units["apt-daily-upgrade.service"] = "activating"  # how systemd names a oneshot at work
        self.deferred("apt-busy")
        self.guest.units.clear()
        with mock.patch.object(self.module, "free_bytes", lambda: 2 ** 30):
            self.deferred("disk-space", outcome="failed")

    def test_untrusted_or_unreviewed_apt_configuration_is_refused(self):
        reviewed = self.guest.policy
        for change in (reviewed.replace('Enable "0"', 'Enable "1"'), reviewed.replace("codename=trixie-security", "codename=sid"),
                       reviewed + 'Unattended-Upgrade::Origins-Pattern:: "origin=Other";\n',
                       reviewed + 'Unattended-Upgrade::Allowed-Origins:: "Other:stable";\n',
                       reviewed.replace('Kernel-Packages "false"', 'Kernel-Packages "true"'),
                       *(f'{reviewed}{line};\n' for line in (
                           'APT::Get::AllowUnauthenticated "true"', 'apt::get::allowunauthenticated "yes"',
                           'Binary::apt-get::APT::Get::AllowUnauthenticated "1"', 'APT::Get::Fix-Missing "true"',
                           'Acquire::AllowInsecureRepositories "1"', 'Acquire::AllowWeakRepositories "true"',
                           'Acquire::AllowDowngradeToInsecureRepositories "yes"', 'APT::Get::Force-Yes "true"',
                           'APT::Get::allow-downgrades "true"', 'Acquire::Check-Valid-Until "false"',
                           'Acquire::https::Verify-Peer "false"', 'Acquire::https::deb.debian.org::Verify-Host "false"',
                           'DPkg::Options:: "--force-all"', 'Dir::Etc::sourceparts "elsewhere"'))):
            with self.subTest(change=change[-60:]):
                self.guest.policy = change
                self.deferred("apt-policy", outcome="failed")
        self.guest.policy = reviewed
        for target in ("Vendor|Debian|trixie|/usr/share/keyrings/vendor.gpg|yes", f"Debian|Debian|forky|{KEYRING}|yes",
                       "Debian|Debian|trixie|/usr/share/keyrings/vendor.gpg|yes", f"Debian|Debian|trixie|{KEYRING}|no"):
            with self.subTest(target=target):
                self.guest.targets = [*STABLE, target]
                self.deferred("apt-sources", outcome="failed")
        self.guest.targets = list(STABLE)
        (self.sources / "sources.list.d").mkdir()
        for name, text in (("sources.list", "deb [signed-by=/k trusted=yes] https://x trixie main\n"),
                           ("sources.list.d/a.sources", "Types: deb\nTrusted: yes\n"),
                           ("sources.list.d/b.list", "deb [allow-insecure=yes] https://x trixie main\n"),
                           ("sources.list.d/c.sources", "Types: deb\nCheck-Valid-Until: no\n")):
            with self.subTest(source=text):  # apt itself calls such a source trusted, like a signed one
                (self.sources / name).write_text(text)
                self.deferred("apt-sources", outcome="failed")
                (self.sources / name).write_text("# trusted=yes is only mentioned here\n")
        self.guest.targets = STABLE[:2]  # security updates would silently be missing
        self.deferred("apt-sources", outcome="failed")

    def test_a_pause_holds_every_mode_until_it_ends(self):
        self.command("pause", "24")
        self.deferred("paused")
        self.deferred("paused", mode="manual")
        self.guest.at(4, 5, (2026, 12, 24))
        self.assertEqual(self.run_it()["outcome"], "changed")
        self.command("verify")
        self.command("pause", "24")
        self.command("resume")
        self.guest.updates = {"sudo": "3"}
        self.guest.at(4)
        self.assertEqual(self.run_it()["outcome"], "changed")

    def test_a_run_needs_a_fresh_request_and_an_agreed_clock(self):
        self.assertEqual(self.command("start", "scheduled", "--run", "0" * 12, "--host-time", str(self.guest.clock + 600)), 75)
        with self.assertRaises(ValueError):
            self.command("run")
        self.command("start", "scheduled", "--run", "0" * 12, "--host-time", str(self.guest.clock))
        self.guest.clock += 600
        with self.assertRaises(ValueError):
            self.command("run")
        self.assertNotIn("update", self.guest.names())

    def test_a_run_in_progress_is_neither_started_again_nor_verified(self):
        self.guest.units["ducklab-maintenance.service"] = "activating"
        for command in (("start", "manual", "--run", "0" * 12, "--host-time", str(self.guest.clock)), ("verify",)):
            self.assertEqual(self.command(*command), 75)

    def test_packages_that_stay_behind_are_reported(self):
        self.guest.kept = {"sudo": "2"}  # for example, it could only be updated by removing something
        for self.guest.updates in ({}, {"linux-image-cloud-amd64": "2"}):
            self.assertEqual(self.run_it()["remaining"], ["sudo"])


class TransactionTest(MaintenanceTest):
    """The transaction has no deadline, so nothing slow, unknown or remote may be left for it to do."""

    def setUp(self):
        super().setUp()
        self.guest.updates = {"sudo": "2"}

    def not_started(self, *reasons, outcome="deferred"):
        status = self.run_it()
        self.assertEqual((status["outcome"], status["reasons"]), (outcome, list(reasons)))
        self.assertNotIn("install", self.guest.names())
        self.assertFalse(self.hold())

    def test_a_download_that_failed_or_did_not_finish_opens_no_transaction(self):
        self.guest.download_status = 100
        self.not_started("download-failed")
        self.guest.download_status = 0

        def late():
            raise subprocess.TimeoutExpired("apt-get", 1)
        self.guest.on["download"] = late
        self.not_started("download-late")

    def test_only_complete_and_correct_archives_open_a_transaction(self):
        with mock.patch.object(self.guest, "fetch", lambda: None):  # reported success all the same
            self.not_started("archives-incomplete")

        def damaged():
            self.guest.archives.mkdir(exist_ok=True)
            for file, data in self.guest.files().items():
                (self.guest.archives / file).write_bytes(data[:-1] + b"X")  # the same size, which satisfies apt
        with mock.patch.object(self.guest, "fetch", damaged):
            self.not_started("archives-incomplete")
        self.assertEqual(self.run_it()["outcome"], "changed", "the damaged one is fetched again")

    def test_the_transaction_itself_can_neither_fetch_nor_remove(self):
        self.run_it()
        argv, timeout = next((argv, timeout) for name, argv, timeout in self.guest.calls if name == "install")
        self.assertEqual(argv[0], "apt-get")
        self.assertLessEqual({"--no-download", "--no-remove"}, set(argv))
        self.assertFalse({"--ignore-missing", "--fix-missing", "-m", "--allow-unauthenticated"} & set(argv))
        self.assertIsNone(timeout)

    def test_a_removal_or_another_origin_in_the_plan_is_refused(self):
        for line in ("\nRemv sudo [1]", "\nInst x [1] (2 Debian Backports:13/stable-backports [amd64])", "\nInst y (1 Vendor:1/x [all])"):
            with self.subTest(line=line):
                self.guest.planned = line
                self.not_started("apt-plan", outcome="failed")

    def test_a_failed_transaction_stays_held_and_starts_nothing_else(self):
        self.approve()
        self.guest.at(4, 0, SUNDAY)
        self.guest.packages["libc6"] = "1"
        self.guest.upgrade_status = 100
        self.guest.on["install"] = lambda: self.guest.packages.update(libc6="2")  # part of it happened
        status = self.run_it()
        self.assertEqual((status["outcome"], status["reasons"]), ("failed", ["transaction-failed"]))
        self.assertEqual({"tools", "retention", "reboot"} & set(self.guest.names()), set())
        self.assertFalse(status["reboot_due"])
        self.assertEqual(self.receipts()[-1]["versions"], {"libc6": ["1", "2"]})
        # dpkg and every other check pass, and still only the owner can say that it is repaired.
        for command in (("verify",), ("verify", "--accept"), ("verify", "--run", self.id)):
            self.assertEqual(self.command(*command), 1)
            self.assertEqual(self.status()["problems"], ["transaction-failed"])
        self.guest.on.clear()
        self.assertEqual(self.run_it()["reasons"], ["transaction-failed"])
        self.assertEqual({"update", "install", "tools"} & set(self.guest.names()), set())
        self.guest.broken = "unmet dependencies"
        self.assertEqual(self.command("verify", "--repaired"), 1, "saying so is not enough")
        self.guest.broken = ""
        self.assertEqual(self.command("verify", "--repaired"), 1)
        self.assertEqual(self.status()["problems"], ["restart-owed"], "a core library did change")
        self.guest.restart()
        self.assertEqual(self.command("verify"), 0)
        self.assertFalse(self.hold())

    def test_an_interrupted_transaction_stays_held_even_if_dpkg_looks_fine(self):
        self.guest.on["install"] = lambda: (_ for _ in ()).throw(Killed())
        with self.assertRaises(Killed):
            self.run_it()
        self.guest.on.clear()
        self.assertEqual(self.command("verify"), 1)
        self.assertEqual(self.status()["problems"], ["transaction-failed"])
        self.assertEqual(self.command("verify", "--repaired"), 0)

    def test_a_shutdown_waits_for_the_transaction_and_nothing_follows_it(self):
        self.approve()
        self.guest.at(4, 0, SUNDAY)
        self.addCleanup(signal.signal, signal.SIGTERM, signal.getsignal(signal.SIGTERM))
        signal.signal(signal.SIGTERM, lambda *_: self.fail("the run would have ended here"))
        self.guest.on["install"] = lambda: os.kill(os.getpid(), signal.SIGTERM)
        self.guest.updates = {"linux-image-cloud-amd64": "2"}
        status = self.run_it()
        self.assertEqual((status["outcome"], status["packages"], status["reboot_due"]), ("changed", 1, False))
        self.assertEqual({"tools", "retention"} & set(self.guest.names()), set())
        self.assertTrue(self.hold())


class NativeAptTest(MaintenanceTest):
    """The same functions with the real apt-get: a synthetic repository and root, and a dpkg that only takes notes."""

    def setUp(self):
        super().setUp()
        self.apt = self.root / "apt-root"
        self.repository, self.notes = self.root / "repository", self.root / "dpkg.calls"
        for folder in ("etc/apt/apt.conf.d", "etc/apt/preferences.d", "etc/apt/sources.list.d", "var/lib/apt/lists/partial",
                       "var/cache/apt", "var/lib/dpkg", "var/log/apt"):
            (self.apt / folder).mkdir(parents=True)
        self.repository.mkdir()
        dpkg = self.root / "dpkg"
        dpkg.write_text(f'#!/bin/sh\necho "$*" >> "{self.notes}"\n')
        dpkg.chmod(0o755)
        installed = index = ""
        for name in ("sudo", "linux-image-cloud-amd64"):
            fields = "Package: {}\nVersion: {}\nArchitecture: all\nMaintainer: x <x@example.invalid>\nDescription: x\n"
            tree = self.root / name
            (tree / "DEBIAN").mkdir(parents=True)
            (tree / "DEBIAN/control").write_text(fields.format(name, 2))
            for path in (tree, tree / "DEBIAN"):
                path.chmod(0o755)
            archive = self.repository / f"{name}_2_all.deb"
            subprocess.run(["dpkg-deb", "-b", str(tree), str(archive)], check=True, capture_output=True)
            data = archive.read_bytes()
            index += fields.format(name, 2) + f"Filename: ./{archive.name}\nSize: {len(data)}\nSHA256: {hashlib.sha256(data).hexdigest()}\n\n"
            installed += fields.format(name, 1) + "Status: install ok installed\n\n"
        (self.apt / "var/lib/dpkg/status").write_text(installed)
        (self.repository / "Packages").write_text(index)
        (self.repository / "Release").write_text(
            "Origin: Debian\nLabel: Debian\nSuite: stable\nCodename: trixie\nVersion: 13\nDate: Tue, 22 Dec 2026 00:00:00 +0000\n"
            f"SHA256:\n {hashlib.sha256(index.encode()).hexdigest()} {len(index)} Packages\n")
        (self.apt / "etc/apt/sources.list").write_text(f"deb [trusted=yes] copy:{self.repository} ./\n")
        self.options = [part for option in (f"Dir={self.apt}", f"Dir::State::status={self.apt}/var/lib/dpkg/status",
                                            f"Dir::Bin::dpkg={dpkg}", "Debug::NoLocking=1", "APT::Sandbox::User=",
                                            "Acquire::Check-Date=false") for part in ("-o", option)]
        patch = mock.patch.object(self.module, "call", self.call)
        patch.start()
        self.addCleanup(patch.stop)
        self.assertEqual(self.call(["apt-get", "-q", "update"]).returncode, 0)

    def call(self, argv, timeout=None, **options):
        self.assertEqual(argv[0], "apt-get")
        options.pop("merge", None)
        return subprocess.run([argv[0], *self.options, *map(str, argv[1:])], capture_output=True, text=True, timeout=60,
                              env=dict(PATH=os.environ["PATH"], LC_ALL="C.UTF-8"), **options)

    def transactions(self):
        lines = self.notes.read_text().splitlines() if self.notes.exists() else []
        return [line for line in lines if "--unpack" in line or "--configure" in line]

    def install(self):
        with mock.patch("sys.stdout"), open(os.devnull) as lock:
            return self.module.install(lock.fileno())

    def test_the_real_apt_installs_only_what_was_completely_fetched_before(self):
        module, archive = self.module, self.state / "archives/sudo_2_all.deb"
        plan = module.plan()
        self.assertEqual(plan, {"sudo": "2", "linux-image-cloud-amd64": "2"})
        files = module.wanted(len(plan))
        self.assertEqual(set(files), {"sudo_2_all.deb", "linux-image-cloud-amd64_2_all.deb"})
        self.assertNotEqual(self.install(), 0, "nothing was fetched, and it does not fetch")
        source = self.repository / "sudo_2_all.deb"
        away = source.rename(self.root / "away.deb")
        with self.assertRaises(self.module.Deferred) as error:
            module.fetch(files, 60)
        self.assertEqual(error.exception.reasons, ["download-failed"])
        away.rename(source)
        self.assertNotEqual(self.install(), 0, "one is missing, and it neither fetches it nor goes on without it")
        self.assertFalse(archive.exists())
        self.assertEqual(self.transactions(), [])
        module.fetch(files, 60)
        self.assertTrue(all(module.is_complete(self.state / "archives" / name, expected) for name, expected in files.items()))
        self.assertEqual(self.transactions(), [], "fetching is not installing")
        shutil.rmtree(self.repository)  # and from here on there is nothing to fetch from
        self.install()
        self.assertIn(str(archive), self.transactions()[0])
        self.assertIn("--force-confold", self.transactions()[0])

    def test_an_archive_of_the_right_size_with_other_content_is_found_and_fetched_again(self):
        files = self.module.wanted(2)
        self.module.fetch(files, 60)
        archive = self.state / "archives/sudo_2_all.deb"
        good = archive.read_bytes()
        archive.write_bytes(good[:-1] + bytes([good[-1] ^ 1]))
        self.assertFalse(self.module.is_complete(archive, files[archive.name]))
        self.module.fetch(files, 60)
        self.assertEqual(archive.read_bytes(), good)


class RebootTest(MaintenanceTest):
    def kernel_update(self):
        self.guest.updates = {"linux-image-cloud-amd64": "2"}

        def installed():
            self.guest.kernels = ("6.12.1", "6.12.2")
            (self.root / "reboot-required").touch()
        self.guest.on["install"] = installed

    def reboot(self):
        self.guest.calls.clear()
        status = self.command("reboot", "--run", self.id)
        self.assertEqual("reboot" in self.guest.names(), status == 0)
        return status

    def test_a_kernel_update_restarts_once_and_is_verified_on_the_new_kernel(self):
        self.kernel_update()
        self.assertTrue(self.run_it()["reboot_due"])
        self.assertEqual(self.reboot(), 0)
        self.assertEqual(self.command("verify"), 1, "not restarted yet")
        self.assertIn("not-rebooted", self.status()["problems"])
        self.guest.restart()
        self.guest.kernels = ("6.12.1", "6.12.2")
        self.assertEqual(self.command("verify"), 1)
        self.assertEqual(self.status()["problems"], ["old-kernel"])
        self.guest.restart()
        self.assertEqual(self.command("verify"), 0)
        self.assertFalse(self.hold())
        self.assertFalse(self.status()["reboot_pending"])
        self.assertEqual(self.reboot(), 75, "one restart per run")

    def test_no_restart_when_late_busy_or_outside_the_window_and_the_next_night_does_it(self):
        self.kernel_update()
        self.run_it()
        self.guest.busy = ["agent-session"]
        self.assertEqual(self.reboot(), 75)
        self.guest.busy = []
        (self.volatile / "only-copy").write_text("x")  # appeared after the update
        self.assertEqual(self.reboot(), 75)
        (self.volatile / "only-copy").unlink()
        self.guest.at(4, 46)
        self.assertEqual(self.reboot(), 75)
        for command in (("verify",), ("verify", "--accept")):
            self.assertEqual(self.command(*command), 1)
            self.assertEqual(self.status()["problems"], ["restart-owed"])
            self.assertTrue(self.hold(), "development stays parked until the restart")
        self.guest.on.clear()
        self.guest.at(13)
        self.assertEqual(self.run_it("manual")["reasons"], ["outside-window"])
        self.assertTrue(self.hold())
        self.guest.at(4)
        self.guest.updates["sudo"] = "9"
        self.assertTrue(self.run_it()["reboot_due"])
        self.assertNotIn("update", self.guest.names(), "the restart comes first")
        self.assertEqual(self.reboot(), 0)
        self.guest.restart()
        self.assertEqual(self.command("verify"), 0)
        self.assertFalse(self.hold())

    def test_a_crash_after_installing_a_core_library_still_owes_the_restart(self):
        self.guest.packages["libc6"] = "1"
        self.guest.updates = {"libc6": "2"}
        self.guest.on["simulate"] = lambda: (_ for _ in ()).throw(Killed()) if self.guest.packages["libc6"] == "2" else None
        with self.assertRaises(Killed):
            self.run_it()
        self.guest.on.clear()
        self.assertEqual(self.command("verify"), 1)
        self.assertEqual(self.status()["problems"], ["restart-owed"])
        self.guest.restart()
        self.assertEqual(self.command("verify"), 0)

    def test_a_restart_by_the_owner_settles_a_pending_one(self):
        self.guest.updates = {"libc6": "2"}  # leaves no reboot-required file
        self.guest.packages["libc6"] = "1"
        self.guest.took["install"] = 3000
        self.run_it()
        self.assertEqual(self.command("verify"), 1)
        self.assertTrue(self.status()["reboot_pending"])
        self.guest.restart()
        self.guest.at(4)
        status = self.run_it()
        self.assertEqual((status["reboot_pending"], status["reboot_due"]), (False, False))

    def test_the_hold_stays_until_everything_that_must_return_has(self):
        self.guest.updates = {"sudo": "2"}
        self.run_it()
        guest = self.guest
        for reason, setup, undo in (
                ("relay", lambda: guest.problems.append("relay"), guest.problems.clear),
                ("unit-failed:x.service", lambda: guest.failed.append("x.service"), guest.failed.clear),
                ("timers-changed", lambda: setattr(guest, "facts", dict(guest.facts, timers=[])),
                 lambda: setattr(guest, "facts", dict(guest.facts, timers=["ducklab-health.timer"]))),
                ("project-changed:sample", lambda: setattr(guest, "facts", dict(guest.facts, projects={})),
                 lambda: setattr(guest, "facts", dict(guest.facts, projects={"sample": {"head": "a"}}))),
                ("package-removed:sudo", lambda: guest.packages.pop("sudo"), lambda: guest.packages.update(sudo="2")),
                ("inactive:ssh.service", lambda: guest.units.update({"ssh.service": "activating"}), guest.units.clear),
                ("linger", (self.root / "linger").unlink, (self.root / "linger").touch)):
            with self.subTest(reason=reason):
                setup()
                self.assertEqual(self.command("verify"), 1)
                self.assertEqual(self.status()["problems"], [reason])
                self.assertTrue(self.hold())
                undo()
        guest.facts = dict(guest.facts, projects={"sample": {"head": "b"}})  # the owner's own later commit
        guest.problems = ["relay"]
        self.assertEqual(self.command("verify", "--accept"), 1, "accepting changes does not accept a fault")
        guest.problems = []
        self.assertEqual(self.command("verify", "--accept"), 0)


class SundayTest(MaintenanceTest):
    def setUp(self):
        super().setUp()
        self.approve()

    def test_debian_first_then_tools_then_the_read_only_audit(self):
        self.guest.at(4, 0, SUNDAY)
        self.guest.updates = {"sudo": "2"}
        self.guest.tools = {"tools": [dict(name="glow", outcome="activated")]}
        status = self.run_it()
        order = [name for name in self.guest.names() if name in ("install", "tools", "retention")]
        self.assertEqual(order, ["install", "tools", "retention"])
        self.assertEqual((status["outcome"], len(status["tools"])), ("changed", 1))

    def test_other_days_never_touch_tools(self):
        self.guest.updates = {"sudo": "2"}
        self.run_it()
        self.assertEqual({"tools", "retention"} & set(self.guest.names()), set())

    def test_late_packages_leave_tools_and_audit_for_next_week(self):
        self.guest.at(4, 0, SUNDAY)
        self.guest.updates = {"sudo": "2"}
        self.guest.took["install"] = 3300
        status = self.run_it()
        self.assertEqual(status["tools"], [dict(name="tools", outcome="held", reason="insufficient-time")])
        self.assertEqual({"tools", "retention"} & set(self.guest.names()), set())

    def test_deferred_packages_stop_the_tools_as_well(self):
        self.guest.at(4, 0, SUNDAY)
        self.guest.busy = ["agent-session"]
        self.run_it()
        self.assertNotIn("tools", self.guest.names())

    def test_a_tools_run_that_dies_leaves_the_hold(self):
        self.guest.at(4, 0, SUNDAY)
        self.guest.on["tools"] = lambda: (_ for _ in ()).throw(Killed())
        with self.assertRaises(Killed):
            self.run_it()
        self.assertTrue(self.hold())
        self.guest.problems = ["tool:claude"]  # stopped between the two renames
        self.assertEqual(self.command("verify"), 0, "the half switch is undone before the guest is judged")
        self.assertFalse(self.hold())

    def test_the_hold_stays_when_the_tools_cannot_be_recovered_even_without_a_manifest(self):
        self.guest.at(4, 0, SUNDAY)
        self.run_it()
        (self.root / "etc/tools.json").unlink()
        self.guest.undo_status = 2
        for command in (("verify",), ("verify", "--accept")):
            self.assertEqual(self.command(*command), 1)
            self.assertEqual(self.status()["problems"], ["tools-recovery"])
        self.assertTrue(self.hold())
        self.guest.undo_status = 0
        self.assertEqual(self.command("verify"), 0)


class PreflightTest(MaintenanceTest):
    def test_it_checks_everything_before_activation_and_changes_nothing(self):
        self.module.DROPIN.unlink()
        self.guest.updates = {"sudo": "2"}
        self.assertEqual(self.run_it()["reasons"], ["apt-policy"], "inert until activated")
        self.guest.at(13)
        passed = self.state / "preflight-passed"
        self.assertEqual(self.run_it("preflight")["outcome"], "ready")
        self.assertTrue(passed.exists())
        self.assertEqual({"update", "download", "install", "tools", "reboot"} & set(self.guest.names()), set())
        self.assertFalse(self.hold())
        for break_it, reason in ((lambda: (self.volatile / "x").touch(), "volatile-files"),
                                 (lambda: setattr(self, "recovery", None), "no-recovery-image")):
            break_it()
            self.assertEqual(self.run_it("preflight")["reasons"], [reason])
            self.assertFalse(passed.exists(), "an earlier pass no longer counts")
            (self.volatile / "x").unlink(missing_ok=True)


class VolatileTest(MaintenanceTest):
    def test_user_files_count_and_what_the_system_recreates_does_not(self):
        folder = self.volatile
        for name in ("systemd-private-x", ".X11-unix", "empty/nested", "systemd"):
            (folder / name).mkdir(parents=True)
        (folder / "systemd/unit").touch()
        listener = socket.socket(socket.AF_UNIX)
        self.addCleanup(listener.close)
        listener.bind(str(folder / "bus"))

        def found(kind):
            with mock.patch.object(self.module, "volatile_roots", lambda: [(folder, kind)]):
                return sorted(path.name for path in self.module.volatile_files())
        self.assertEqual(found("session"), [])
        self.assertEqual(found("any"), ["unit"])
        (folder / "empty/nested/secret").touch()
        (folder / "link").symlink_to("/nowhere")
        self.assertEqual(found("session"), ["link", "secret"])
        self.assertEqual(found("system"), ["link", "secret", "unit"] if os.getuid() >= 1000 else [])
        (folder / "empty").chmod(0)
        self.addCleanup((folder / "empty").chmod, 0o700)
        if os.geteuid():
            with self.assertRaises(OSError):
                found("any")

    def test_every_memory_backed_mount_is_looked_at(self):
        mounts = self.root / "mounts"
        mounts.write_text("/dev/vda1 / ext4 rw 0 0\ntmpfs /run tmpfs rw 0 0\ntmpfs /run/user/1000 tmpfs rw 0 0\n"
                          "tmpfs /dev/shm tmpfs rw 0 0\nx /mnt/a\\040b ramfs rw 0 0\n")
        self.assertEqual(self.roots(mounts), {("/run", "system"), ("/run/user/1000", "session"), ("/dev/shm", "any"),
                                              ("/mnt/a b", "any"), ("/tmp", "any")})

    def roots(self, mounts):
        loader = SourceFileLoader("ducklab_maintenance_real", str(HELPER))
        module = module_from_spec(spec_from_loader(loader.name, loader))
        loader.exec_module(module)
        return {(str(path), kind) for path, kind in module.volatile_roots(mounts)}


class InstalledFilesTest(unittest.TestCase):
    def test_the_service_cannot_be_enabled_or_time_out_and_never_kills_a_transaction(self):
        unit = (ROOT / "guest/systemd/ducklab-maintenance.service").read_text()
        for line in ("TimeoutStartSec=infinity", "TimeoutStopSec=infinity", "KillMode=process",
                     "ExecStart=/usr/local/libexec/ducklab/ducklab-maintenance run"):
            self.assertIn(f"\n{line}\n", unit)
        self.assertNotIn("[Install]", unit)

    def test_the_policy_file_wins_over_the_native_ones_without_editing_them(self):
        with tempfile.TemporaryDirectory() as folder:
            parts = Path(folder, "parts")
            parts.mkdir()
            (parts / "50unattended-upgrades").write_text('Unattended-Upgrade::Origins-Pattern { "origin=Debian,codename=x"; };\n')
            (parts / "91ducklab-updates").write_text('Unattended-Upgrade::Origins-Pattern:: "origin=Other";\n')
            shutil.copy(ROOT / "guest/maintenance/99ducklab-maintenance", parts)
            Path(folder, "main").write_text(f'Dir::Etc::Parts "{parts}";\n')
            shown = subprocess.run(["apt-config", "dump"], capture_output=True, text=True, check=True,
                                   env=dict(PATH="/usr/bin", APT_CONFIG=f"{folder}/main")).stdout
        origins = [line.split('"')[1] for line in shown.splitlines() if line.startswith("Unattended-Upgrade::Origins-Pattern:: ")]
        self.assertEqual(origins, ["origin=Debian,codename=trixie,label=Debian", "origin=Debian,codename=trixie-updates,label=Debian",
                                   "origin=Debian,codename=trixie-security,label=Debian-Security"])


if __name__ == "__main__":
    unittest.main()
