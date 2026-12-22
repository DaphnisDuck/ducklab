"""Black-box tests for exact-report access: one reader-visible file per approved (project, report ID).

Synthetic stores only. The VM is the real `report-export` behind the staging tests' fake `ssh`; the reader is a
plain file read of ROOT/PROJECT/ID.json, which is all G-Dawg has.
"""

import hashlib
import json
import os
from pathlib import Path
import signal
import sqlite3
import stat
import subprocess
import sys
import time
import unittest

from test_report_staging import (INDIVIDUAL, OTHER_REPORT, PRIVATE_REPORT, REFERENCE, STANDING, Workstation,
                                 seed_other_project, seed_standing_project)
from test_visibility_pilot import PROJECT, REPORT, Fixture, seed_project_stores, tree

ACCESS = Path(__file__).resolve().parent.parent / "bin" / "ducklab-report-access"
SCOPE = "aaaaaaaaaaaa"  # a synthetic owner approval of the all-project scope
RESUME = "bbbbbbbbbbbb"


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

    def activate(self, reference=SCOPE, root=None, check=True):
        return self.run_access("activate", "--reference", reference, "--root", root or self.root, check=check)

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
        self.legacy("authorize", "--reference", REFERENCE)
        withdrawn, active = self.ids[:2]
        for identifier in (withdrawn, active):
            self.legacy("admit", "--project", STANDING, "--report", identifier,
                        "--report-sha256", self.handoffs[identifier])
        self.legacy("revoke", "--report", withdrawn)
        old = tree(self.station.config, self.station.state)
        fetched = self.fetches()
        self.activate()
        self.assertEqual(old, tree(self.station.config, self.station.state))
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
                          ((PROJECT, REPORT, self.digest), "already approved individually"),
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
        self.legacy("authorize", "--reference", REFERENCE)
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

    def test_the_old_files_keep_deciding_what_they_approved(self):
        self.legacy("authorize", "--reference", REFERENCE)
        first, second, third = self.ids
        for identifier in (first, second):
            self.legacy("admit", "--project", STANDING, "--report", identifier,
                        "--report-sha256", self.handoffs[identifier])
        self.assertRefused(self.activate(REFERENCE, check=False), "narrower authority")
        self.activate()
        self.admit(STANDING, second, self.handoffs[second])  # independent of the old ledger from now on
        self.legacy("revoke", "--report", first)  # the old tool still withdraws
        self.refresh()
        self.assertIsNone(self.read(STANDING, first))
        self.assertRefused(self.admit(STANDING, first, self.handoffs[first], check=False), "was withdrawn")
        # An individual approval wins over an admission; another digest is served from neither and reported.
        self.station.approve((STANDING, second, "1" * 64), (STANDING, INDIVIDUAL, self.handoffs[INDIVIDUAL]))
        self.assertRefused(self.refresh(check=False), f"{STANDING}/{second}: approvals name different digests")
        self.assertEqual(self.files(), [f"{STANDING}/{INDIVIDUAL}.json"])  # and the dropped approval is gone
        ledger = self.station.config / "report-stage.standing.jsonl"
        recorded = ledger.read_bytes()
        self.station.approve(raw="{not json")
        ledger.write_bytes(b"".join(recorded.splitlines(True)[:3]))  # an older copy, from before the withdrawal
        self.admit(STANDING, third, self.handoffs[third])
        broken = self.refresh(check=False)
        self.assertRefused(broken, "approvals file unusable")
        self.assertEqual(self.files(), [f"{STANDING}/{third}.json"])
        self.station.approve((PROJECT, REPORT, self.digest), (STANDING, first, self.handoffs[first]))
        ledger.write_bytes(recorded)
        self.refresh()  # only an individual approval may restore a legacy withdrawal, as before
        self.assertEqual(self.files(), sorted([f"{PROJECT}/{REPORT}.json"] +
                                              [f"{STANDING}/{identifier}.json" for identifier in self.ids]))

    def test_a_report_retired_only_for_capacity_needs_a_new_exact_admission(self):
        handoffs = seed_standing_project(self.fixture, count=30, start=4)
        self.station.approve((PROJECT, REPORT, self.digest), *[(STANDING, *item) for item in handoffs.items()])
        self.legacy("authorize", "--reference", REFERENCE)
        retired, active = self.ids[:2]
        for identifier in (retired, active):
            self.legacy("admit", "--project", STANDING, "--report", identifier,
                        "--report-sha256", self.handoffs[identifier])
        self.activate()
        self.assertIsNone(self.read(STANDING, retired))
        self.assertIsNotNone(self.read(STANDING, active))
        self.assertRefused(self.admit(STANDING, retired, "1" * 64, check=False), "another digest")
        self.admit(STANDING, retired, self.handoffs[retired])
        self.refresh()
        self.assertEqual(self.read(STANDING, retired)["sha256"], self.handoffs[retired])

    def test_an_approval_revoked_during_its_fetch_never_reaches_the_reader(self):
        self.station.mode("revoke")
        self.activate(check=False)
        self.assertEqual(self.files(), [])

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
        job = subprocess.Popen(self.command("activate", "--reference", SCOPE, "--root", self.root),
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
        for mode, why in (("flood", "too large"), ("hang", "timed out"), ("tamper", "failed verification")):
            with self.subTest(mode=mode):
                self.station.mode(mode)
                command = ("activate", "--reference", SCOPE, "--root", self.root, "--timeout", "1")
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
        first = self.run_access("activate", "--reference", SCOPE, "--root", self.root, "--budget", "1", check=False)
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

    def test_a_missing_legacy_ledger_stops_its_entries_and_is_reported(self):
        self.legacy("authorize", "--reference", REFERENCE)
        first, second = self.ids[:2]
        self.legacy("admit", "--project", STANDING, "--report", first, "--report-sha256", self.handoffs[first])
        self.activate()
        self.admit(STANDING, second, self.handoffs[second])
        ledger = self.station.config / "report-stage.standing.jsonl"
        ledger.rename(ledger.with_suffix(".away"))
        self.assertRefused(self.refresh(check=False), "legacy ledger no longer lists 1")
        self.assertIsNone(self.read(STANDING, first))
        self.assertIsNotNone(self.read(STANDING, second))
        fetched = self.fetches()
        ledger.with_suffix(".away").rename(ledger)
        self.refresh()
        self.assertIsNotNone(self.read(STANDING, first))
        self.assertEqual(self.fetches(), fetched)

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


if __name__ == "__main__":
    unittest.main()
