"""Black-box tests for exact-report access: one reader-visible file per approved (project, report ID).

Synthetic stores only. The VM is the real `report-export` behind the staging tests' fake `ssh`; the reader is a
plain file read of ROOT/PROJECT/ID.json, which is all G-Dawg has.
"""

import fcntl
import hashlib
import json
import os
from pathlib import Path
import resource
import shutil
import signal
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import unittest

from test_report_staging import (INDIVIDUAL, OTHER_REPORT, PRIVATE_REPORT, REFERENCE, STANDING, Workstation,
                                 seed_other_project, seed_standing_project)
from test_visibility_pilot import PROJECT, REPORT, Fixture, seed_project_stores, tree

ACCESS = Path(__file__).resolve().parent.parent / "bin" / "ducklab-report-access"
SCOPE = "aaaaaaaaaaaa"  # a synthetic owner approval of the all-project scope
RESUME = "bbbbbbbbbbbb"
# Runs the tool unchanged, but stops it at the point of putting the cutover record in place until GATE/PID.go exists.
STOP_AT_BIND = """
import os, runpy, sys, time
from pathlib import Path
gate, replace = Path(sys.argv[1]), os.replace
def stop(source, target, **options):
    if Path(target).name == "report-access.cutover.json":
        (gate / str(os.getpid())).touch()
        deadline = time.monotonic() + 60
        while not (gate / f"{os.getpid()}.go").exists() and time.monotonic() < deadline:
            time.sleep(0.01)
    return replace(source, target, **options)
os.replace = stop
sys.argv = sys.argv[2:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""


def read_exact(root, project, identifier):
    """What a file reader does: open the exact path and recheck it with nothing but the file. None if absent."""
    try:
        document = json.loads((Path(root) / project / f"{identifier}.json").read_bytes())
    except (FileNotFoundError, NotADirectoryError):
        return None
    report = document["report"]
    raw = (report["header"] + "\n\n" + report["body"]).encode()
    assert (document["schema"], document["project"], report["id"]) == ("ducklab.report-export.v1", project, identifier)
    assert hashlib.sha256(raw).hexdigest() == report["sha256"] and len(raw) == report["bytes"]
    assert hashlib.sha256(report["body"].encode()).hexdigest() == report["body_sha256"]
    return report


class AccessTest(unittest.TestCase):
    def setUp(self):
        self.fixture = Fixture()
        self.addCleanup(self.fixture.cleanup)
        self.digest = seed_project_stores(self.fixture)
        self.handoffs = seed_standing_project(self.fixture)
        self.ids = [identifier for identifier in self.handoffs if identifier != INDIVIDUAL]
        self.other_digest = seed_other_project(self.fixture)
        self.station = Workstation(self.fixture.home)
        self.addCleanup(self.station.cleanup)
        self.station.approve((PROJECT, REPORT, self.digest), (STANDING, INDIVIDUAL, self.handoffs[INDIVIDUAL]))
        self.legacy("authorize", "--reference", REFERENCE)
        self.root = self.station.home / "Documents/PILOT/exact"
        self.root.mkdir(parents=True, mode=0o700)
        self.store = self.station.home / ".local/state/ducklab/report-access"

    def command(self, *args):
        return [sys.executable, "-B", str(ACCESS), *map(str, args)]

    def run_access(self, *args, check=True):
        result = subprocess.run(self.command(*args), env=self.station.env, capture_output=True, text=True, timeout=300)
        self.assertNotIn("Traceback", result.stderr)
        self.assertNotIn(" body.", result.stderr)
        if check and result.returncode:
            raise AssertionError(result.stdout + result.stderr)
        return result

    def activate(self, reference=SCOPE, root=None, check=True, *args):
        """The owner's command; the first one names the old files' digests unless ARGS say otherwise."""
        args = args or (() if self.record().exists() else self.pins())
        return self.run_access("activate", "--reference", reference, "--root", root or self.root, *args, check=check)

    def refresh(self, *args, check=True):
        return self.run_access("refresh", *args, check=check)

    def legacy(self, *args):
        return self.station.run(*args)

    def fetches(self):
        log = self.station.bin / "ssh.log"
        return log.read_text().count("report-export") if log.exists() else 0

    def read(self, project, identifier):
        return read_exact(self.root, project, identifier)

    def files(self):
        return sorted(str(path.relative_to(self.root)) for path in self.root.rglob("*") if not path.is_dir())

    def assertRefused(self, result, reason):
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(reason, result.stderr)

    def test_activation_serves_every_legacy_entry_at_its_exact_path_without_touching_the_old_files(self):
        withdrawn, active = self.ids[:2]
        for identifier in (withdrawn, active):
            self.legacy("admit", "--project", STANDING, "--report", identifier,
                        "--report-sha256", self.handoffs[identifier])
        self.legacy("revoke", "--report", withdrawn)
        def old_files():
            files = tree(self.station.approvals.parent, self.station.state)
            return {path: files[path] for path in files if path in (str(self.station.approvals), str(self.ledger()))
                    or path.startswith(str(self.station.state))}
        old = old_files()
        self.assertGreater(len(old), 3)
        fetched = self.fetches()
        self.activate()
        self.assertEqual(old, old_files())
        self.assertEqual(self.fetches(), fetched)  # verified staged bytes were reused
        self.assertEqual(self.files(), sorted([f"{PROJECT}/{REPORT}.json", f"{STANDING}/{INDIVIDUAL}.json",
                                               f"{STANDING}/{active}.json"]))
        report = self.read(STANDING, active)
        self.assertEqual((report["sha256"], report["body"]),
                         (self.handoffs[active], "# Handoff 2\n\nCheckpoint 2 body.\n"))
        path = self.root / STANDING / f"{active}.json"
        self.assertEqual((stat.S_IMODE(path.stat().st_mode), stat.S_IMODE(path.parent.stat().st_mode)), (0o600, 0o700))
        before = tree(self.root)
        self.refresh()
        self.assertEqual((before, fetched), (tree(self.root), self.fetches()))

    def admit(self, project, identifier, digest, check=True):
        return self.run_access("admit", "--project", project, "--report", identifier, "--report-sha256", digest,
                               check=check)

    def test_an_exact_admission_serves_any_canonical_project_and_nothing_else(self):
        early = self.admit("other", OTHER_REPORT, self.other_digest, check=False)
        self.assertRefused(early, "not activated")
        self.assertFalse(self.store.exists())
        self.activate()
        self.assertIsNone(self.read("other", OTHER_REPORT))  # published in a canonical project is not approved
        self.admit("other", OTHER_REPORT, self.other_digest)
        self.assertEqual(self.read("other", OTHER_REPORT)["body"], "# Other\n\nOther body.\n")
        fetched, before = self.fetches(), tree(self.root)
        self.admit("other", OTHER_REPORT, self.other_digest)  # an identical retry
        self.assertEqual((fetched, before), (self.fetches(), tree(self.root)))
        # A store without a primary checkout is not a canonical project, whatever it holds.
        reports = self.fixture.home / ".local/state/ducklab/projects/loose/reports"
        reports.mkdir(parents=True, mode=0o700)
        source = self.fixture.home / f".local/state/ducklab/projects/other/reports/{OTHER_REPORT}.md"
        (reports / f"{OTHER_REPORT}.md").write_bytes(source.read_bytes())
        for args, why in ((("loose", OTHER_REPORT, self.other_digest), "fetch failed"),
                          ((PROJECT, OTHER_REPORT, self.other_digest), "fetch failed"),
                          ((STANDING, self.ids[0], "1" * 64), "fetch failed"),
                          (("other", OTHER_REPORT, "1" * 64), "another digest"),
                          ((PROJECT, REPORT, "1" * 64), "another digest"),
                          (("../other", OTHER_REPORT, self.other_digest), "invalid project"),
                          (("other", "../" + OTHER_REPORT, self.other_digest), "invalid project")):
            with self.subTest(args=args):
                self.assertRefused(self.admit(*args, check=False), why)
        self.refresh()
        self.assertEqual(before, tree(self.root))
        self.assertNotIn(PRIVATE_REPORT, " ".join(self.files()))

    def test_approvals_past_every_old_ceiling_stay_readable_and_are_never_fetched_again(self):
        handoffs = seed_standing_project(self.fixture, count=131, start=4)
        individual, admitted = list(handoffs.items())[:30], list(handoffs.items())[30:]
        self.station.approve((PROJECT, REPORT, self.digest), (STANDING, INDIVIDUAL, self.handoffs[INDIVIDUAL]),
                             *[(STANDING, *item) for item in individual])  # the old file's full 32
        self.activate()
        for item in admitted:  # 101 more: past 32, and past the held candidate's 96
            self.admit(STANDING, *item)
        fetched, before = self.fetches(), tree(self.root)
        self.assertEqual((len(self.files()), fetched), (133, 133))
        self.station.mode("fail")  # a restart with no network at all
        self.refresh()
        self.assertEqual((fetched, before), (self.fetches(), tree(self.root)))
        for identifier, digest in handoffs.items():
            self.assertEqual(self.read(STANDING, identifier)["sha256"], digest)

    def withhold(self, *key, check=True):
        args = ("--project", key[0], "--report", key[1]) if key else ("--all",)
        return self.run_access("withhold", *args, check=check)

    def test_withholding_one_report_removes_its_bytes_for_good_whatever_approved_it(self):
        old, new, kept = self.ids
        self.legacy("admit", "--project", STANDING, "--report", old, "--report-sha256", self.handoffs[old])
        self.activate()
        for identifier in (new, kept):
            self.admit(STANDING, identifier, self.handoffs[identifier])
        self.admit("other", OTHER_REPORT, self.other_digest)
        gone = [(PROJECT, REPORT), (STANDING, old), (STANDING, new)]  # individual, legacy and standing
        self.station.mode("fail")  # withdrawal needs no network
        for key in gone:
            self.withhold(*key)
            self.assertIsNone(self.read(*key))
        self.withhold(*gone[0])  # a retry
        self.station.mode("")
        self.refresh()
        for (project, identifier), digest in zip(gone, (self.digest, self.handoffs[old], self.handoffs[new])):
            self.assertRefused(self.admit(project, identifier, digest, check=False), "was withdrawn")
        self.assertEqual(self.files(), sorted([f"{STANDING}/{INDIVIDUAL}.json", f"{STANDING}/{kept}.json",
                                               f"other/{OTHER_REPORT}.json"]))
        self.assertRefused(self.run_access("withhold", "--project", "..", "--report", REPORT, check=False), "invalid")

    def test_full_withholding_survives_refresh_until_a_new_owner_reference_and_keeps_exact_withdrawals(self):
        self.activate()
        for identifier in self.ids:
            self.admit(STANDING, identifier, self.handoffs[identifier])
        self.withhold(STANDING, self.ids[0])
        before = self.files()
        self.withhold()
        self.assertEqual(self.files(), [])
        self.refresh()
        self.assertEqual(self.files(), [])
        self.withhold()  # a retry
        self.assertRefused(self.admit("other", OTHER_REPORT, self.other_digest, check=False), "withheld")
        self.assertRefused(self.activate(check=False), "ended")
        self.assertEqual(self.files(), [])
        fetched = self.fetches()
        moved = self.station.home / "Documents/PILOT/moved"  # the owner may resume in another empty root
        moved.mkdir(mode=0o700)
        self.activate(RESUME, root=moved)
        self.assertEqual((self.files(), self.fetches()), ([], fetched))
        self.root = moved
        self.assertEqual(self.files(), before)
        self.assertRefused(self.activate("cccccccccccc", root=moved, check=False), "another authority")
        self.activate(RESUME, root=moved)  # an identical retry

    def test_a_withdrawal_does_not_wait_for_a_fetch_and_the_fetch_cannot_undo_it(self):
        for scope in ("exact", "all"):
            with self.subTest(scope=scope):
                target = self.ids[0] if scope == "exact" else self.ids[1]
                if scope == "exact":
                    self.activate()
                fetched = self.fetches()
                self.station.mode("slow")  # the fetch succeeds two seconds later, after the withdrawal
                job = subprocess.Popen(self.command("admit", "--project", STANDING, "--report", target,
                                                    "--report-sha256", self.handoffs[target]),
                                       env=self.station.env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                       text=True)
                deadline = time.monotonic() + 20
                while self.fetches() == fetched and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.withhold(*((STANDING, target) if scope == "exact" else ()))
                self.assertIsNone(job.poll())  # the withdrawal finished while the fetch was still running
                self.assertIn("was withdrawn" if scope == "exact" else "access is withheld",
                              job.communicate(timeout=30)[1])
                self.assertNotEqual(job.returncode, 0)
                self.assertIsNone(self.read(STANDING, target))
        self.station.mode("")
        self.refresh()
        self.assertEqual(self.files(), [])

    def test_a_withdrawal_that_cannot_be_recorded_still_removes_the_bytes_and_reports_failure(self):
        self.activate()
        holder = sqlite3.connect(self.store / "authority.sqlite3", isolation_level=None)
        self.addCleanup(holder.close)
        holder.execute("BEGIN IMMEDIATE")  # the store can be read but not written
        self.assertRefused(self.withhold(PROJECT, REPORT, check=False), "run it again")
        self.assertIsNone(self.read(PROJECT, REPORT))
        holder.execute("ROLLBACK")
        self.withhold(PROJECT, REPORT)
        self.refresh()
        self.assertIsNone(self.read(PROJECT, REPORT))

    def test_the_import_keeps_individual_precedence_and_every_withdrawal(self):
        individual_too, other_digest, withdrawn = self.ids
        self.seed_legacy(*self.ids)
        self.legacy("revoke", "--report", individual_too)
        self.legacy("revoke", "--report", withdrawn)
        staged = self.station.state / "reports.json"
        self.station.approve((STANDING, individual_too, self.handoffs[individual_too]),
                             (STANDING, other_digest, "1" * 64))  # not the digest that is staged and was admitted
        self.assertIn(self.handoffs[other_digest], staged.read_text())
        self.assertRefused(self.activate(REFERENCE, check=False), "narrower authority")
        result = self.activate(check=False)
        self.assertRefused(result, f"{STANDING}/{other_digest}: fetch failed")
        self.assertIn("1 standing admissions gave way", result.stdout)
        self.assertEqual(self.files(), [f"{STANDING}/{individual_too}.json"])
        self.assertRefused(self.admit(STANDING, withdrawn, self.handoffs[withdrawn], check=False), "was withdrawn")
        self.assertRefused(self.admit(STANDING, other_digest, self.handoffs[other_digest], check=False),
                           "another digest")

    def test_reports_of_a_revoked_old_authority_are_not_revived(self):
        handoffs = seed_standing_project(self.fixture, count=30, start=4)
        self.station.approve((PROJECT, REPORT, self.digest), *[(STANDING, *item) for item in handoffs.items()])
        retired, active = self.ids[:2]
        self.seed_legacy(retired, active)
        self.legacy("revoke", "--authority")  # the owner stopped the old standing set before the cutover
        result = self.activate()
        self.assertIn("31 approved and 1 withdrawn", result.stdout)
        self.assertIn("1 retired reports of a revoked authority were not imported", result.stdout)
        self.assertIsNone(self.read(STANDING, retired))
        self.assertRefused(self.admit(STANDING, active, self.handoffs[active], check=False), "was withdrawn")
        self.admit(STANDING, retired, self.handoffs[retired])  # never withdrawn itself, so a new screen may admit it

    def test_the_owner_can_pin_the_snapshot_and_confirm_that_there_was_no_ledger(self):
        self.seed_legacy(self.ids[0])
        pins = self.pins()
        for args, why in (((*pins[:3], "1" * 64), "approved snapshot"), ((*pins[:1], "1" * 64, *pins[2:]),
                          "approved snapshot"), (pins[:2], "needs both"), (pins[2:], "needs both"),
                          (("--timeout", "30"), "needs both"), ((*pins[:3], ""), "needs both"),
                          ((*pins[:3], pins[3].upper() + "0"), "needs both"), (("--no-ledger",), "needs both"),
                          ((*pins, "--no-ledger"), "needs both"),
                          ((*pins[:2], "--no-ledger"), "has records")):
            with self.subTest(args=args):
                self.assertRefused(self.activate(SCOPE, None, False, *args), why)
                self.assertRefused(self.refresh(check=False), "not activated")
        holder = self.ledger().open()
        self.addCleanup(holder.close)
        fcntl.flock(holder, fcntl.LOCK_EX)  # the old tool is recording a decision
        self.assertRefused(self.activate(SCOPE, None, False, *pins), "a standing operation is running")
        fcntl.flock(holder, fcntl.LOCK_UN)
        self.assertRefused(self.refresh(check=False), "not activated")
        self.activate(SCOPE, None, True, *pins)
        self.activate(SCOPE, None, True, *pins)  # an identical retry
        self.assertRefused(self.activate(SCOPE, None, False, "--ledger-sha256", "1" * 64), "approved snapshot")
        self.assertEqual(len(self.files()), 3)

    def test_a_workstation_without_standing_admissions_activates_only_with_the_owners_confirmation(self):
        self.ledger().unlink()
        self.assertRefused(self.activate(check=False), "--no-ledger")
        self.activate(SCOPE, None, True, *self.pins()[:2], "--no-ledger")
        self.assertFalse(self.ledger().exists())
        self.assertEqual(len(self.files()), 2)

    def test_unsafe_or_overlapping_roots_are_refused_before_anything_is_created(self):
        link = self.station.home / "link"
        link.symlink_to(self.root)
        shared = self.station.home / "shared"
        shared.mkdir()
        shared.chmod(0o770)
        full = self.station.home / "full"
        full.mkdir(mode=0o700)
        (full / "notes.txt").write_text("mine")
        inside = self.station.config / "reader"
        inside.mkdir(mode=0o700)
        self.station.home.chmod(0o700)
        cases = ((link, "real private directory"), (shared, "real private directory"),
                 (self.station.home / "absent", "missing"), (inside, "must not overlap"),
                 (self.station.home, "must not overlap"), (self.station.state, "staging folder"),
                 (full, "must be empty"))
        for root, why in cases:
            with self.subTest(why=why, root=root.name):
                self.assertRefused(self.activate(root=root, check=False), why)
                self.assertRefused(self.refresh(check=False), "not activated")
        self.assertEqual((full / "notes.txt").read_text(), "mine")
        self.activate()

    def test_links_leftovers_and_damage_in_the_root_are_repaired_without_a_fetch(self):
        self.activate()
        self.admit("other", OTHER_REPORT, self.other_digest)
        good, fetched = self.files(), self.fetches()
        outside = self.station.home / "outside"
        outside.mkdir()
        (outside / f"{REPORT}.json").write_text("untouched")
        exact = self.root / PROJECT / f"{REPORT}.json"
        exact.unlink()
        exact.symlink_to(outside / f"{REPORT}.json")
        (self.root / PROJECT / f".{self.ids[0]}.json.incoming").write_text("an interrupted write")
        (self.root / STANDING / f"{self.ids[0]}.json").write_text("never approved")
        (self.root / "linked").symlink_to(outside)
        (self.root / "other" / f"{OTHER_REPORT}.json").write_text("{}")
        self.refresh()
        self.assertEqual((self.files(), self.fetches()), (good, fetched))
        for project, identifier in ((PROJECT, REPORT), ("other", OTHER_REPORT)):
            self.assertIsNotNone(self.read(project, identifier))
        self.assertEqual((outside / f"{REPORT}.json").read_text(), "untouched")
        (self.root / PROJECT / "stranger.txt").write_text("someone else's")
        self.assertRefused(self.refresh(check=False), "holds 1 entries")
        self.assertRefused(self.withhold(check=False), "holds 1 entries")
        self.assertEqual(self.files(), [f"{PROJECT}/stranger.txt"])

    def test_a_killed_activation_recovers_and_fetches_each_report_once(self):
        self.station.mode("hang")
        job = subprocess.Popen(self.command("activate", "--reference", SCOPE, "--root", self.root, *self.pins()),
                               env=self.station.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 20
        while not self.fetches() and time.monotonic() < deadline:
            time.sleep(0.05)
        fetching = Path(f"/proc/{job.pid}/task/{job.pid}/children").read_text().split()
        job.kill()
        job.wait()
        for pid in fetching:  # the fake ssh runs in its own session
            os.kill(int(pid), signal.SIGKILL)
        self.assertEqual(self.files(), [])
        self.station.mode("")
        started = self.fetches()
        self.activate()  # the same command again
        self.assertEqual((len(self.files()), self.fetches() - started), (2, 2))

    def test_bad_exports_are_bounded_and_one_failure_does_not_block_the_rest(self):
        pins = self.pins()
        for mode, why in (("flood", "too large"), ("hang", "timed out"), ("tamper", "failed verification")):
            with self.subTest(mode=mode):
                self.station.mode(mode)
                command = ("activate", "--reference", SCOPE, "--root", self.root, "--timeout", "1", *pins)
                started = time.monotonic()
                self.assertRefused(self.run_access(*command, check=False), why)
                self.assertLess(time.monotonic() - started, 15)
                self.assertIsNone(self.read(PROJECT, REPORT))
        self.assertIsNotNone(self.read(STANDING, INDIVIDUAL))  # the fake alters only the other report's body
        self.station.mode("")
        self.refresh()
        self.assertIsNotNone(self.read(PROJECT, REPORT))

    def test_a_refresh_stops_at_its_time_limit_and_the_next_one_continues(self):
        self.station.approve(*[(STANDING, *item) for item in self.handoffs.items()])
        self.station.mode("slow")  # two seconds a fetch
        first = self.activate(SCOPE, None, False, *self.pins(), "--budget", "1")
        self.assertRefused(first, "3 reports left for the next refresh")
        self.assertEqual(len(self.files()), 1)
        self.station.mode("")
        self.refresh()
        self.assertEqual((len(self.files()), self.fetches()), (4, 4))

    def test_parallel_admissions_and_refreshes_all_land(self):
        self.activate()
        jobs = [subprocess.Popen(self.command("admit", "--project", STANDING, "--report", identifier,
                                              "--report-sha256", self.handoffs[identifier]), env=self.station.env,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for identifier in self.ids]
        jobs.append(subprocess.Popen(self.command("refresh"), env=self.station.env, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL))
        self.assertEqual([job.wait(timeout=60) for job in jobs], [0] * 4)
        self.assertEqual(len(self.files()), 5)

    def test_a_damaged_or_copied_private_store_changes_nothing(self):
        self.activate()
        self.admit(STANDING, self.ids[0], self.handoffs[self.ids[0]])
        copied = self.station.home / "copied"
        copied.mkdir(mode=0o700)
        store = self.store / "authority.sqlite3"
        (copied / store.name).write_bytes(store.read_bytes())
        (copied / store.name).chmod(0o600)
        self.withhold(STANDING, self.ids[0])
        before = self.files()
        self.assertRefused(self.refresh("--state", copied, check=False), "belongs to another directory")
        store.write_bytes(b"not a database" * 100)
        self.assertRefused(self.refresh(check=False), "private store is unusable")
        self.assertEqual(self.files(), before)

    def withdraw_then_withhold_all(self):
        """A finished cutover, then one exact withdrawal and a full withholding. Returns the withdrawn key."""
        gone = (STANDING, self.ids[0])
        self.seed_legacy(*self.ids[:2])
        self.activate(SCOPE, None, True, *self.pins())
        self.assertIsNotNone(self.read(*gone))
        self.withhold(*gone)
        self.withhold()
        self.assertEqual(self.files(), [])
        return gone

    def pins(self):
        digests = [hashlib.sha256(path.read_bytes() if path.exists() else b"").hexdigest()
                   for path in (self.station.approvals, self.ledger())]
        return ("--approvals-sha256", digests[0], "--ledger-sha256", digests[1])

    def test_a_lost_store_is_never_rebuilt_from_the_old_files(self):
        self.withdraw_then_withhold_all()
        store = self.store / "authority.sqlite3"
        good, fetched = store.read_bytes(), self.fetches()
        elsewhere = self.station.home / "elsewhere"
        copies = self.station.home / "copies"
        copies.mkdir(mode=0o700)
        for path in (self.station.approvals, self.ledger()):
            (copies / path.name).write_bytes(path.read_bytes())
            (copies / path.name).chmod(0o600)
        losses = {"empty": lambda: store.write_bytes(b""), "header only": lambda: store.write_bytes(good[:100]),
                  "first page only": lambda: store.write_bytes(good[:4096]),
                  "last page missing": lambda: store.write_bytes(good[:-4096]),
                  "malformed": lambda: store.write_bytes(b"x" * len(good)), "deleted": store.unlink,
                  "directory deleted": lambda: shutil.rmtree(self.store)}
        for name, lose in losses.items():
            lose()
            for reference in (SCOPE, RESUME):  # the ended reference, and a fresh one
                for extra in ((), ("--state", elsewhere), ("--approvals", copies / self.station.approvals.name)):
                    with self.subTest(loss=name, reference=reference, extra=extra[:1]):
                        result = self.activate(reference, None, False, *self.pins(), *extra)
                        self.assertNotEqual(result.returncode, 0)
                        self.assertNotIn("imported", result.stdout)
                        self.assertNotEqual(self.refresh(check=False).returncode, 0)
                        self.assertEqual((self.files(), self.fetches()), ([], fetched))
        self.assertFalse(elsewhere.exists())

    def record(self):
        return self.station.config / "report-access.cutover.json"

    def test_no_report_is_served_before_the_cutover_record_and_an_interrupted_import_can_be_retried(self):
        for name, lose in (("store kept", lambda: None), ("store lost", lambda: shutil.rmtree(self.store)),
                           ("nothing committed", lambda: (self.store / "authority.sqlite3").write_bytes(b""))):
            with self.subTest(after=name):
                self.station.config.chmod(0o500)  # the import commits, but its record can't be written
                try:
                    stopped = self.activate(SCOPE, None, False, *self.pins())
                    self.assertNotEqual(stopped.returncode, 0)
                    self.assertTrue((self.store / "authority.sqlite3").exists())
                    self.assertEqual((self.files(), self.fetches(), self.record().exists()), ([], 0, False))
                    self.assertNotEqual(self.refresh(check=False).returncode, 0)
                    if name == "store kept":  # a withdrawal that can't be recorded yet must not strand the retry
                        self.assertRefused(self.withhold(STANDING, INDIVIDUAL, check=False), "nothing is served until")
                    self.assertEqual(self.files(), [])
                finally:
                    self.station.config.chmod(0o700)
                lose()
        self.activate(SCOPE, None, True, *self.pins())  # the same command again
        self.assertEqual(len(self.files()), 2)
        self.assertEqual(stat.S_IMODE(self.record().stat().st_mode), 0o600)
        text = self.record().read_text()
        for private in (str(self.station.home), SCOPE, REPORT, "PILOT"):
            self.assertNotIn(private, text)

    def overlap_first_activations(self, kill_first=False):
        """Two first activations with their own stores and roots, both stopped as close to binding as they get. Then
        the first finishes, or is killed, before the second goes on."""
        gate = Path(tempfile.mkdtemp(dir=self.station.home))
        scopes = [(self.station.home / f"{gate.name}-store-{name}", self.station.home / f"{gate.name}-root-{name}")
                  for name in ("one", "two")]
        jobs, untouched = [], []

        def waits_for_a_lock(pid):
            return any(line.split()[1] == "->" and str(pid) in line.split()
                       for line in Path("/proc/locks").read_text().splitlines())
        for state, root in scopes:
            root.mkdir(mode=0o700)
            untouched.append(root.stat().st_mtime_ns)
            job = subprocess.Popen(
                [sys.executable, "-B", "-c", STOP_AT_BIND, str(gate), str(ACCESS), "activate", "--reference", SCOPE,
                 "--root", str(root), "--state", str(state), *self.pins()],
                env=self.station.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            self.addCleanup(lambda job=job: (job.poll() is None and job.kill(), job.communicate()))
            jobs.append(job)
            deadline = time.monotonic() + 30
            while not (gate / str(job.pid)).exists() and not (len(jobs) == 2 and waits_for_a_lock(job.pid)):
                self.assertIsNone(job.poll(), "an activation ended before the bind")
                self.assertLess(time.monotonic(), deadline, "an activation never reached the bind")
                time.sleep(0.01)
        self.assertEqual([self.record().exists(), *[os.listdir(root) for _, root in scopes]], [False, [], []])
        if kill_first:
            jobs[0].kill()
            jobs[0].wait()
        errors = []
        for job in jobs:
            (gate / f"{job.pid}.go").touch()
            errors.append(job.communicate(timeout=60)[1])
        return scopes, untouched, [job.returncode for job in jobs], errors

    def test_overlapping_first_activations_with_different_stores_bind_exactly_one_reader_root(self):
        scopes, untouched, codes, errors = self.overlap_first_activations()
        active = [index for index, (_, root) in enumerate(scopes) if os.listdir(root)]
        self.assertEqual(len(active), 1, "exactly one reader root may become active")
        won, lost = active[0], 1 - active[0]
        (state, root), (other_state, other_root) = scopes[won], scopes[lost]
        self.assertEqual(codes[won], 0, errors[won])
        self.assertNotEqual(codes[lost], 0)
        self.assertIn("does not match the cutover record", errors[lost])
        self.assertEqual(other_root.stat().st_mtime_ns, untouched[lost])  # nothing was ever put there, even briefly
        self.assertEqual(self.fetches(), 2)  # the winner's two reports only
        self.assertEqual(read_exact(root, PROJECT, REPORT)["sha256"], self.digest)
        for command in (("refresh",), ("activate", "--reference", SCOPE, "--root", other_root, *self.pins()),
                        ("activate", "--reference", RESUME, "--root", other_root),
                        ("admit", "--project", "other", "--report", OTHER_REPORT, "--report-sha256",
                         self.other_digest)):
            self.assertNotEqual(self.run_access(*command, "--state", other_state, check=False).returncode, 0, command)
        self.run_access("withhold", "--project", PROJECT, "--report", REPORT, "--state", state)
        self.refresh("--state", state)
        self.assertIsNone(read_exact(root, PROJECT, REPORT))
        self.assertIsNotNone(read_exact(root, STANDING, INDIVIDUAL))
        self.assertEqual(other_root.stat().st_mtime_ns, untouched[lost])

    def test_an_activation_killed_at_the_bind_never_blocks_another(self):
        scopes, _, codes, errors = self.overlap_first_activations(kill_first=True)
        self.assertEqual((codes[0], codes[1]), (-signal.SIGKILL, 0), errors)
        self.assertEqual([len(os.listdir(root)) for _, root in scopes], [0, 2])

    def test_an_interrupted_withdrawal_is_repeated_after_a_restore_even_if_refresh_works(self):
        self.activate()
        store = self.store / "authority.sqlite3"
        older = store.read_bytes()
        self.station.config.chmod(0o500)  # the store records the withdrawal, but the cutover record can't
        try:
            self.assertRefused(self.withhold(PROJECT, REPORT, check=False), "nothing is served until")
        finally:
            self.station.config.chmod(0o700)
        store.write_bytes(older)
        self.withhold(PROJECT, REPORT)  # accepted at once: the copy lacks nothing the record knows of
        self.refresh()
        self.assertEqual(self.files(), [f"{STANDING}/{INDIVIDUAL}.json"])

    def test_an_older_copy_of_the_store_serves_nothing_until_every_later_withdrawal_is_in_it(self):
        self.activate(SCOPE, None, True, *self.pins())
        for identifier in self.ids:
            self.admit(STANDING, identifier, self.handoffs[identifier])
        store = self.store / "authority.sqlite3"
        older = store.read_bytes()
        first, second, _ = self.ids
        self.withhold(STANDING, first)
        self.withhold(STANDING, second)
        self.withhold()
        self.activate(RESUME)
        served = self.files()
        shutil.rmtree(self.root)
        self.root.mkdir(mode=0o700)
        store.write_bytes(older)

        def nothing_served(result):
            self.assertRefused(result, "different copy")
            self.assertEqual(self.files(), [])
        nothing_served(self.refresh(check=False))
        nothing_served(self.admit("other", OTHER_REPORT, self.other_digest, check=False))
        nothing_served(self.activate(SCOPE, None, False))
        nothing_served(self.withhold(STANDING, first, check=False))
        nothing_served(self.withhold(check=False))
        nothing_served(self.activate(RESUME, None, False))
        nothing_served(self.activate("dddddddddddd", None, False))
        nothing_served(self.withhold(STANDING, second, check=False))
        self.activate(RESUME)  # the last thing the copy lacked
        self.assertEqual(self.files(), served)
        self.assertRefused(self.admit(STANDING, first, self.handoffs[first], check=False), "was withdrawn")

    def test_a_restored_store_serves_again_once_its_later_withdrawals_are_repeated(self):
        self.activate(SCOPE, None, True, *self.pins())
        for identifier in self.ids:
            self.admit(STANDING, identifier, self.handoffs[identifier])
        store = self.store / "authority.sqlite3"
        older = store.read_bytes()
        self.withhold(STANDING, self.ids[0])
        self.withhold(STANDING, self.ids[1])
        served, fetched = self.files(), self.fetches()
        self.withhold()
        store.write_bytes(older)
        self.assertRefused(self.withhold(check=False), "different copy")
        self.assertRefused(self.withhold(STANDING, self.ids[1], check=False), "different copy")
        self.withhold(STANDING, self.ids[0])  # nothing is missing any more
        self.refresh()
        self.assertEqual(self.files(), [])
        self.activate(RESUME)
        self.assertEqual((self.files(), self.fetches()), (served, fetched))
        exact = store.read_bytes()
        store.unlink()
        self.assertRefused(self.refresh(check=False), "restore it")
        store.write_bytes(exact)
        store.chmod(0o600)
        self.refresh()  # an exact copy needs nothing more
        self.assertEqual(self.files(), served)

    def test_a_damaged_or_unsafe_cutover_record_stops_serving_but_never_a_withdrawal(self):
        self.activate(SCOPE, None, True, *self.pins())
        self.withhold(STANDING, INDIVIDUAL)
        good, outside = self.record().read_bytes(), self.station.home / "outside.json"
        other = json.dumps(dict(json.loads(good), binding="1" * 64)).encode()
        outside.write_bytes(good)
        outside.chmod(0o600)
        damage = {"empty": lambda: self.record().write_bytes(b""), "cut": lambda: self.record().write_bytes(good[:-9]),
                  "another store's": lambda: self.record().write_bytes(other), "missing": self.record().unlink,
                  "shared": lambda: self.record().chmod(0o660), "linked": lambda: (
                      self.record().unlink(), self.record().symlink_to(outside))}
        for name, change in damage.items():
            with self.subTest(record=name):
                change()
                before = self.files()
                for command in (("refresh",), ("activate", "--reference", SCOPE, "--root", self.root),
                                ("activate", "--reference", RESUME, "--root", self.root),
                                ("admit", "--project", "other", "--report", OTHER_REPORT, "--report-sha256",
                                 self.other_digest)):
                    self.assertNotEqual(self.run_access(*command, check=False).returncode, 0, command)
                    self.assertEqual(self.files(), before)
                self.record().unlink(missing_ok=True)
                self.record().write_bytes(good)
                self.record().chmod(0o600)
                self.refresh()
        self.record().write_bytes(b"")
        self.assertRefused(self.withhold(PROJECT, REPORT, check=False), "nothing is served until this is fixed")
        self.assertIsNone(self.read(PROJECT, REPORT))
        self.record().write_bytes(good)
        self.refresh()  # the recorded withdrawal is finished
        self.assertIsNone(self.read(PROJECT, REPORT))

    def test_lookup_reads_only_the_exact_file(self):
        self.activate()
        self.station.mode("fail")
        find = ("lookup", "--root", self.root, "--project", PROJECT, "--report")
        self.store.rename(self.store.with_name("elsewhere"))  # lookup needs no private data
        found = json.loads(self.run_access(*find, REPORT).stdout)
        self.assertEqual((found["project"], found["report_id"], found["sha256"], found["body"]),
                         (PROJECT, REPORT, self.digest, "# Ducklab #8 · Parking receipt\n\nParked cleanly.\n"))
        self.assertRefused(self.run_access(*find, PRIVATE_REPORT, check=False), "no approved report")
        path = self.root / PROJECT / f"{REPORT}.json"
        path.write_text(path.read_text().replace("cleanly", "quietly"))
        self.assertRefused(self.run_access(*find, REPORT, check=False), "failed verification")
        path.write_text(path.read_text().replace("quietly", "cleanly"))
        path.rename(path.with_name(f"{PRIVATE_REPORT}.json"))  # right bytes, wrong ID
        self.assertRefused(self.run_access(*find, PRIVATE_REPORT, check=False), "failed verification")

    def test_a_recorded_withdrawal_whose_removal_failed_is_finished_by_the_next_refresh(self):
        self.activate()
        folder = self.root / PROJECT
        folder.chmod(0o500)
        self.addCleanup(lambda: folder.exists() and folder.chmod(0o700))
        self.assertRefused(self.withhold(PROJECT, REPORT, check=False), "withdrawal recorded, but")
        folder.chmod(0o700)
        self.refresh()
        self.assertIsNone(self.read(PROJECT, REPORT))

    def ledger(self):
        return self.station.config / "report-stage.standing.jsonl"

    def seed_legacy(self, *admitted):
        for identifier in admitted:
            self.legacy("admit", "--project", STANDING, "--report", identifier,
                        "--report-sha256", self.handoffs[identifier])

    def test_after_the_import_nothing_in_the_old_files_changes_what_is_served(self):
        withdrawn, kept, later = self.ids
        self.seed_legacy(withdrawn, kept)
        self.legacy("revoke", "--report", withdrawn)
        self.activate()
        before, recorded = tree(self.root), self.ledger().read_bytes()
        damage = {"torn": lambda: self.ledger().write_bytes(recorded[:-1]),
                  "older copy": lambda: self.ledger().write_bytes(b"".join(recorded.splitlines(True)[:3])),
                  "missing": self.ledger().unlink,
                  "approvals emptied": self.station.approve,
                  "approvals conflict": lambda: self.station.approve((STANDING, kept, "1" * 64),
                                                                     (STANDING, withdrawn, self.handoffs[withdrawn])),
                  "approvals torn": lambda: self.station.approve(raw="{not json"),
                  "approvals missing": self.station.approvals.unlink}
        for name, change in damage.items():
            with self.subTest(change=name):
                change()
                self.refresh()
                self.assertRefused(self.admit(STANDING, withdrawn, self.handoffs[withdrawn], check=False),
                                   "was withdrawn")
                self.assertEqual(before, tree(self.root))
        self.admit(STANDING, later, self.handoffs[later])  # routine work needs neither old file
        self.withhold(STANDING, kept)
        self.withhold()
        self.activate(RESUME)  # and neither does the owner's next approval
        self.assertEqual(self.files(), sorted([f"{PROJECT}/{REPORT}.json", f"{STANDING}/{INDIVIDUAL}.json",
                                               f"{STANDING}/{later}.json"]))
        self.withhold()
        self.assertRefused(self.activate(REFERENCE, check=False), "ended")  # the old authority stays ended

    def test_activation_refuses_a_ledger_it_cannot_replay_in_full(self):
        withdrawn, kept = self.ids[:2]
        self.seed_legacy(withdrawn, kept)
        self.legacy("revoke", "--report", withdrawn)
        recorded, away = self.ledger().read_bytes(), self.ledger().with_suffix(".away")
        cases = (("missing", lambda: self.ledger().rename(away), "standing ledger is missing"),
                 ("emptied", lambda: self.ledger().write_bytes(b""), "standing ledger is missing"),
                 ("torn", lambda: self.ledger().write_bytes(recorded[:-1]), "standing ledger is incomplete"),
                 ("shared", lambda: (self.ledger().write_bytes(recorded), self.ledger().chmod(0o644)),
                  "could not be locked"))
        for name, change, why in cases:
            with self.subTest(ledger=name):
                change()
                self.assertRefused(self.activate(check=False), why)
                self.assertEqual(self.files(), [])
                self.assertRefused(self.refresh(check=False), "not activated")
                if away.exists():
                    away.rename(self.ledger())
        self.ledger().chmod(0o600)
        self.activate()
        self.assertIsNotNone(self.read(STANDING, kept))
        self.assertIsNone(self.read(STANDING, withdrawn))

    def test_reports_the_old_tool_rotated_out_are_served_and_stay_served(self):
        handoffs = seed_standing_project(self.fixture, count=30, start=4)
        self.station.approve((PROJECT, REPORT, self.digest), *[(STANDING, *item) for item in handoffs.items()])
        retired, active, later = self.ids
        self.seed_legacy(retired, active)  # one spare slot, so the second admission retires the first
        self.assertIn("1 of the approved reports had been retired by the old tool only for capacity",
                      self.activate().stdout)
        for identifier in (retired, active):
            self.assertEqual(self.read(STANDING, identifier)["sha256"], self.handoffs[identifier])
        self.legacy("admit", "--project", STANDING, "--report", later, "--report-sha256", self.handoffs[later])
        self.refresh()
        self.assertIsNotNone(self.read(STANDING, active))  # another rotation there changes nothing here

    def test_a_failed_repair_leaves_no_bytes_the_store_does_not_vouch_for(self):
        self.activate()
        path = self.root / PROJECT / f"{REPORT}.json"
        good = path.read_bytes()
        path.write_bytes(good.replace(b"cleanly", b"quietly"))
        full = subprocess.run(self.command("refresh"), env=self.station.env, capture_output=True, text=True, timeout=60,
                              preexec_fn=lambda: resource.setrlimit(resource.RLIMIT_FSIZE, (64, 64)))  # a full disk
        self.assertRefused(full, f"{PROJECT}/{REPORT}: report access failed")
        self.assertEqual(self.files(), [f"{STANDING}/{INDIVIDUAL}.json"])  # no stale bytes, no partial file
        self.refresh()
        self.assertEqual(path.read_bytes(), good)

    def test_the_reader_proof_walks_through_with_synthetic_reports_only(self):
        proof = Path(__file__).with_name("report_access_reader_proof.py")
        result = subprocess.run([sys.executable, "-B", str(proof), str(self.root)], input="\n" * 3,
                                capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(str(self.root / "synthetic-a"), result.stdout)
        self.assertEqual(list(self.root.iterdir()), [])
        (self.root / "mine.txt").write_text("kept")
        refused = subprocess.run([sys.executable, "-B", str(proof), str(self.root)], input="", capture_output=True,
                                 text=True, timeout=120)
        self.assertNotEqual(refused.returncode, 0)
        self.assertEqual(self.files(), ["mine.txt"])
        (self.root / "mine.txt").unlink()

    def test_the_reader_proof_reports_what_it_could_not_remove(self):
        proof = Path(__file__).with_name("report_access_reader_proof.py")
        job = subprocess.Popen([sys.executable, "-B", str(proof), str(self.root)], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        for line in job.stdout:
            if line.startswith("Press Enter"):
                break
        (self.root / "synthetic-a/stranger.txt").write_text("not the tool's")
        output, errors = job.communicate(timeout=60)  # and the reader stops early
        self.assertNotEqual(job.returncode, 0)
        self.assertIn("still holds", errors)
        self.assertNotIn("cleared", output + errors)
        self.assertNotIn("Done", output)
        self.assertEqual(self.files(), ["synthetic-a/stranger.txt"])


if __name__ == "__main__":
    unittest.main()
