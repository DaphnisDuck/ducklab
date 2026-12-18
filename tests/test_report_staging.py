"""Black-box tests for automatic staging of owner-approved Ducklab reports (#9, #11).

Synthetic project stores only. The VM side is `ducklab-agent-output report-export`; the workstation side is
`ducklab-report-stage`, which reaches the VM through a fake `ssh` on PATH that runs the export locally.
"""

import hashlib
import json
import os
import shlex
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
import fcntl

from test_visibility_pilot import HELPER, PROJECT, REPORT, Fixture, seed_project_stores, tree

STAGER = Path(__file__).resolve().parent.parent / "bin" / "ducklab-report-stage"
OTHER_REPORT = "0a0b0c0d0e0f"
PRIVATE_REPORT = "fedcba987654"  # present in the ducklab source store, never approved

# Stands in for the owner's SSH route: accepts only the alias `ducklab`, logs its argv, and runs the
# remote command as a noninteractive VM login would: `sh -c` with the VM's HOME and a PATH that lacks
# ~/.local/bin, where the export is installed. MODE (a file beside it) can make it fail, hang or flood.
FAKE_SSH = """#!{python}
import os, shlex, sys, time
here = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(here, "ssh.log"), "a") as log:
    log.write(repr(sys.argv[1:]) + "\\n")
mode = open(os.path.join(here, "MODE")).read().strip() if os.path.exists(os.path.join(here, "MODE")) else ""
args = sys.argv[1:]
rest = args[args.index("--") + 1:]
if rest[0] != "ducklab" or mode == "fail":
    sys.stderr.write("ssh: connect to host failed\\n")
    sys.exit(255)
if mode == "hang":
    time.sleep(60)
if mode == "slow":  # a refresh still in flight when another operation starts
    time.sleep(2)
if mode.startswith("fail:") and mode[5:] in rest[-1]:  # only fetches of one report ID fail
    sys.exit(255)
if mode == "revoke":  # the owner revokes every approval while this fetch is in flight
    approvals = os.path.join(os.environ["HOME"], ".config/ducklab/report-stage.json")
    with open(approvals, "w") as file:
        file.write('{{"schema": "ducklab.report-approvals.v1", "ssh_alias": "ducklab", "approved": []}}')
if mode == "flood":
    while True:
        sys.stdout.write("x" * 65536)
remote = ["/bin/sh", "-c", " ".join(rest[1:])]
vm_env = dict(os.environ, HOME={vm!r}, PATH="/usr/bin:/bin")
if mode == "tamper":
    import json, subprocess
    out = subprocess.run(remote, env=vm_env, capture_output=True, check=True).stdout
    envelope = json.loads(out)
    envelope["report"]["body"] = envelope["report"]["body"].replace("cleanly", "quietly")
    sys.stdout.write(json.dumps(envelope))
    sys.exit(0)
os.execve(remote[0], remote, vm_env)
"""

# The VM's documented install, ~/.local/bin/ducklab-agent-output, run here with `python3 -B`.
VM_EXPORT = """#!/bin/sh
exec {python} -B {helper} "$@"
"""


class Workstation:
    """A throwaway owner-workstation HOME with a fake ssh and a private approvals file."""

    def __init__(self, vm_home):
        self.home = Path(tempfile.mkdtemp(prefix="ducklab-stage-test-")).resolve()
        self.bin = self.home / "bin"
        self.bin.mkdir()
        ssh = self.bin / "ssh"
        ssh.write_text(FAKE_SSH.format(python=sys.executable, helper=str(HELPER), vm=str(vm_home)))
        ssh.chmod(0o700)
        vm_bin = Path(vm_home) / ".local/bin"
        vm_bin.mkdir(parents=True, exist_ok=True)
        export = vm_bin / "ducklab-agent-output"
        export.write_text(VM_EXPORT.format(python=shlex.quote(sys.executable), helper=shlex.quote(str(HELPER))))
        export.chmod(0o700)
        self.config = self.home / ".config/ducklab"
        self.config.mkdir(parents=True, mode=0o700)
        self.approvals = self.config / "report-stage.json"
        self.state = self.home / ".local/state/ducklab/report-stage"
        self.state.mkdir(parents=True, mode=0o700)
        self.staged = self.state / "reports.json"
        self.env = {key: value for key, value in os.environ.items() if not key.startswith(("DUCKLAB_", "SSH_"))}
        self.env.update(HOME=str(self.home), PATH=f"{self.bin}:{os.environ['PATH']}")

    def cleanup(self):
        shutil.rmtree(self.home, ignore_errors=True)

    def approve(self, *entries, alias="ducklab", raw=None):
        body = raw if raw is not None else json.dumps(dict(
            schema="ducklab.report-approvals.v1", ssh_alias=alias,
            approved=[dict(project=project, report_id=identifier, sha256=digest)
                      for project, identifier, digest in entries]))
        self.approvals.write_text(body)
        self.approvals.chmod(0o600)

    def mode(self, value):
        (self.bin / "MODE").write_text(value)

    def run(self, *args, check=True):
        result = subprocess.run([sys.executable, "-B", str(STAGER), *args], env=self.env,
                                capture_output=True, text=True, timeout=120)
        if check and result.returncode:
            raise AssertionError(result.stdout + result.stderr)
        return result

    def refresh(self, *args, check=True):
        return self.run("refresh", *args, check=check)

    def lookup(self, project, identifier, check=True):
        return self.run("lookup", "--project", project, "--report", identifier, check=check)

    def staged_json(self):
        return json.loads(self.staged.read_text())


class ExportTest(unittest.TestCase):
    def setUp(self):
        self.fixture = Fixture()
        self.addCleanup(self.fixture.cleanup)
        self.digest = seed_project_stores(self.fixture)

    def export(self, *args, project=PROJECT, check=True):
        return self.fixture.run("report-export", *args, project=project, check=check)

    def test_export_carries_the_exact_canonical_report_for_its_approved_digest(self):
        roots = (self.fixture.home / ".local", self.fixture.home / PROJECT)
        before = tree(*roots)
        envelope = json.loads(self.export("--report", REPORT, "--report-sha256", self.digest).stdout)
        self.assertEqual(before, tree(*roots))
        self.assertEqual((envelope["schema"], envelope["project"]), ("ducklab.report-export.v1", PROJECT))
        self.assertRegex(envelope["exported_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        report = envelope["report"]
        canonical = (f"> Report `{REPORT}` · 8 · Scotty · 2026-01-01 10:05:03 CST\n\n"
                     "# Ducklab #8 · Parking receipt\n\nParked cleanly.\n")
        self.assertEqual(report["header"] + "\n\n" + report["body"], canonical)
        self.assertEqual((report["id"], report["sha256"], report["published_at"], report["issue"], report["actor"]),
                         (REPORT, self.digest, "2026-01-01T16:05:03Z", "8", "Scotty"))
        self.assertEqual(report["body_sha256"], hashlib.sha256(report["body"].encode()).hexdigest())
        self.assertNotIn("activity", envelope)
        self.assertNotIn("build", envelope)

    def test_export_refuses_foreign_projects_unapproved_digests_links_and_paths(self):
        other = self.fixture.home / ".local/state/ducklab/projects/other"
        (other / "reports").mkdir(parents=True, mode=0o700)
        link = self.fixture.data / "reports" / "abcdefabcdef.md"
        link.symlink_to(self.fixture.data / "reports" / f"{REPORT}.md")
        approved = ("--report-sha256", self.digest)
        cases = [
            (("--report", REPORT, *approved), "other", "no report"),           # another project's scope
            (("--report", REPORT, *approved), "absent", "primary Git checkout"),  # not a canonical project
            (("--report", "../" + REPORT, *approved), PROJECT, "report ID"),
            (("--report", "abcdefabcdef", *approved), PROJECT, "symbolic link"),
            (("--report", REPORT, "--report-sha256", "0" * 64), PROJECT, "digest"),
            (("--report", REPORT, "--report-sha256", self.digest.upper()), PROJECT, "64 lowercase hex"),
            (("--report", REPORT), PROJECT, "--report-sha256"),
        ]
        before = tree(self.fixture.home / ".local", self.fixture.home / PROJECT)
        for args, project, reason in cases:
            with self.subTest(args=args, project=project):
                result = self.export(*args, project=project, check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")
                self.assertIn(reason, result.stderr)
                self.assertNotIn("Parked cleanly", result.stderr)
        self.assertEqual(before, tree(self.fixture.home / ".local", self.fixture.home / PROJECT))
        implicit = subprocess.run([sys.executable, str(HELPER), "report-export", *approved, "--report", REPORT],
                                  env=self.fixture.env, capture_output=True, text=True, timeout=60)
        self.assertNotEqual(implicit.returncode, 0)
        self.assertEqual(implicit.stdout, "")
        self.assertIn("explicit --project", implicit.stderr)

    def test_another_canonical_project_exports_only_its_own_report(self):
        reports = self.fixture.home / ".local/state/ducklab/projects/other/reports"
        reports.mkdir(parents=True, mode=0o700)
        raw = b"> Report `0a0b0c0d0e0f` \xc2\xb7 3 \xc2\xb7 Scotty \xc2\xb7 2026-07-04 09:00:00 CDT\n\n# Other\n\nOther body.\n"
        (reports / "0a0b0c0d0e0f.md").write_bytes(raw)
        digest = hashlib.sha256(raw).hexdigest()
        report = json.loads(self.export("--report", "0a0b0c0d0e0f", "--report-sha256", digest,
                                        project="other").stdout)["report"]
        self.assertEqual((report["body"], report["published_at"]), ("# Other\n\nOther body.\n", "2026-07-04T14:00:00Z"))
        refused = self.export("--report", "0a0b0c0d0e0f", "--report-sha256", digest, check=False)
        self.assertNotEqual(refused.returncode, 0)
        self.assertEqual(refused.stdout, "")


def seed_other_project(fixture):
    reports = fixture.home / ".local/state/ducklab/projects/other/reports"
    reports.mkdir(parents=True, mode=0o700)
    raw = (f"> Report `{OTHER_REPORT}` · 3 · Scotty · 2026-07-04 09:00:00 CDT\n\n# Other\n\nOther body.\n").encode()
    (reports / f"{OTHER_REPORT}.md").write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


class StageTest(unittest.TestCase):
    def setUp(self):
        self.fixture = Fixture()
        self.addCleanup(self.fixture.cleanup)
        self.digest = seed_project_stores(self.fixture)
        self.other_digest = seed_other_project(self.fixture)
        self.station = Workstation(self.fixture.home)
        self.addCleanup(self.station.cleanup)

    def assertRefused(self, result, reason):
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertIn(reason, result.stderr)
        self.assertNotIn("Parked cleanly", result.stderr)

    def test_refresh_stages_only_approved_reports_and_lookup_is_scoped_by_project_and_id(self):
        self.station.approve((PROJECT, REPORT, self.digest), ("other", OTHER_REPORT, self.other_digest))
        source = tree(self.fixture.home / ".local", self.fixture.home / PROJECT)
        self.station.refresh()
        self.assertEqual(source, tree(self.fixture.home / ".local", self.fixture.home / PROJECT))
        self.assertEqual(stat.S_IMODE(self.station.staged.stat().st_mode), 0o600)
        staged = self.station.staged_json()
        self.assertEqual(staged["schema"], "ducklab.report-stage.v1")
        self.assertEqual(staged["status"], "ok")
        self.assertEqual({project: sorted(reports) for project, reports in staged["projects"].items()},
                         {PROJECT: [REPORT], "other": [OTHER_REPORT]})
        found = json.loads(self.station.lookup(PROJECT, REPORT).stdout)
        self.assertEqual((found["project"], found["report_id"], found["sha256"], found["published_at"]),
                         (PROJECT, REPORT, self.digest, "2026-01-01T16:05:03Z"))
        self.assertEqual(found["body"], "# Ducklab #8 · Parking receipt\n\nParked cleanly.\n")
        self.assertEqual(found["body_sha256"], hashlib.sha256(found["body"].encode()).hexdigest())
        self.assertEqual(json.loads(self.station.lookup("other", OTHER_REPORT).stdout)["body"],
                         "# Other\n\nOther body.\n")
        for project, identifier in (("other", REPORT), (PROJECT, OTHER_REPORT), (PROJECT, PRIVATE_REPORT),
                                    (PROJECT, "000000000000"), ("absent", REPORT)):
            with self.subTest(project=project, identifier=identifier):
                self.assertRefused(self.station.lookup(project, identifier, check=False),
                                   f"no approved report {project}/{identifier}")
        calls = (self.station.bin / "ssh.log").read_text()
        self.assertNotIn(PRIVATE_REPORT, calls)
        self.assertEqual(calls.count("report-export"), 2)

    def test_revoked_approval_is_withdrawn_even_when_the_refresh_fetch_fails(self):
        self.station.approve((PROJECT, REPORT, self.digest), ("other", OTHER_REPORT, self.other_digest))
        self.station.refresh()
        first = self.station.staged_json()
        self.station.approve((PROJECT, REPORT, self.digest))  # owner amendment: `other` revoked
        self.station.mode("fail")
        failed = self.station.refresh(check=False)
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn(f"{PROJECT}/{REPORT}: fetch failed", failed.stderr)
        self.assertNotIn("connect to host", failed.stderr)
        staged = self.station.staged_json()
        self.assertEqual(staged["status"], "failed")
        self.assertEqual(staged["failures"], [dict(project=PROJECT, report_id=REPORT, error="fetch failed")])
        self.assertEqual(list(staged["projects"]), [PROJECT])
        self.assertRefused(self.station.lookup("other", OTHER_REPORT, check=False),
                           f"no approved report other/{OTHER_REPORT}")
        kept = json.loads(self.station.lookup(PROJECT, REPORT).stdout)  # same approved bytes, aging visibly
        self.assertEqual(kept["checked_at"], first["projects"][PROJECT][REPORT]["checked_at"])
        self.assertEqual(kept["staged_status"], "failed")

    def test_changed_digest_or_invalid_approvals_withhold_previously_staged_bodies(self):
        self.station.approve((PROJECT, REPORT, self.digest))
        self.station.refresh()
        self.station.mode("fail")
        self.station.approve((PROJECT, REPORT, "1" * 64))  # a different approved digest: old bytes not carried
        self.assertNotEqual(self.station.refresh(check=False).returncode, 0)
        self.assertEqual(self.station.staged_json()["projects"], {})
        self.station.mode("")
        self.station.approve((PROJECT, REPORT, self.digest))
        self.station.refresh()
        for raw in ("{not json", json.dumps(dict(schema="ducklab.report-approvals.v1", ssh_alias="-oProxyCommand=x",
                                                 approved=[])),
                    json.dumps(dict(schema="ducklab.report-approvals.v1", ssh_alias="ducklab",
                                    approved=[dict(project="../x", report_id=REPORT, sha256=self.digest)]))):
            with self.subTest(raw=raw):
                self.station.approve(raw=raw)
                result = self.station.refresh(check=False)
                self.assertNotEqual(result.returncode, 0)
                staged = self.station.staged_json()
                self.assertEqual((staged["status"], staged["projects"]), ("withheld", {}))
                self.assertRefused(self.station.lookup(PROJECT, REPORT, check=False),
                                   f"no approved report {PROJECT}/{REPORT}")
                self.station.approve((PROJECT, REPORT, self.digest))
                self.station.refresh()
        self.assertNotIn("ProxyCommand", (self.station.bin / "ssh.log").read_text())

    def test_flooding_hanging_or_tampered_exports_stage_no_body(self):
        self.station.approve((PROJECT, REPORT, self.digest))
        for mode, reason in (("flood", "fetch output too large"), ("hang", "fetch timed out"),
                             ("tamper", "export failed verification")):
            with self.subTest(mode=mode):
                self.station.mode(mode)
                started = time.monotonic()
                result = self.station.refresh("--timeout", "3", check=False)
                self.assertLess(time.monotonic() - started, 20)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(f"{PROJECT}/{REPORT}: {reason}", result.stderr)
                self.assertEqual(self.station.staged_json()["projects"], {})
                self.assertNotIn("quietly", self.station.staged.read_text())

    def test_approvals_changed_during_fetch_publish_no_fetched_body(self):
        self.station.approve((PROJECT, REPORT, self.digest))
        self.station.mode("revoke")
        result = self.station.refresh(check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("approvals changed during refresh", result.stderr)
        self.assertNotIn("Parked cleanly", result.stderr)
        staged = self.station.staged_json()
        self.assertEqual((staged["status"], staged["projects"]), ("withheld", {}))
        self.assertNotIn("Parked cleanly", self.station.staged.read_text())
        self.assertRefused(self.station.lookup(PROJECT, REPORT, check=False), f"no approved report {PROJECT}/{REPORT}")

    def test_linked_destination_and_concurrent_refresh_are_refused_without_writing(self):
        self.station.approve((PROJECT, REPORT, self.digest))
        elsewhere = self.station.home / "elsewhere.json"
        elsewhere.write_text("untouched")
        self.station.staged.symlink_to(elsewhere)
        result = self.station.refresh(check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("reports.json must be a regular private file", result.stderr)
        self.assertTrue(self.station.staged.is_symlink())
        self.assertEqual(elsewhere.read_text(), "untouched")
        self.station.staged.unlink()
        self.station.refresh()
        before = self.station.staged.read_bytes()
        with open(self.station.state / ".reports.lock", "a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            busy = self.station.refresh(check=False)
        self.assertNotEqual(busy.returncode, 0)
        self.assertIn("another refresh is running", busy.stderr)
        self.assertEqual(before, self.station.staged.read_bytes())

    def test_withhold_atomically_removes_every_staged_body_without_network(self):
        self.station.approve((PROJECT, REPORT, self.digest))
        self.station.refresh()
        self.station.mode("fail")
        calls = (self.station.bin / "ssh.log").read_text()
        self.station.run("withhold")
        self.assertEqual(calls, (self.station.bin / "ssh.log").read_text())
        staged = self.station.staged_json()
        self.assertEqual((staged["status"], staged["projects"]), ("withheld", {}))
        self.assertEqual(stat.S_IMODE(self.station.staged.stat().st_mode), 0o600)
        self.assertRefused(self.station.lookup(PROJECT, REPORT, check=False), f"no approved report {PROJECT}/{REPORT}")



STANDING = "ddsonic"  # the only project the standing authority covers
REFERENCE = "0123456789ab"  # a synthetic owner-approval Report ID
INDIVIDUAL = "d0d0d0d0d0d0"  # an individually approved ddsonic report


def seed_standing_project(fixture, count=4, start=0):
    """A canonical ddsonic checkout on the fake VM with COUNT synthetic handoff reports: {ID: digest}."""
    checkout = fixture.home / STANDING
    reports = fixture.home / f".local/state/ducklab/projects/{STANDING}/reports"
    if not start:
        checkout.mkdir()
        subprocess.run(["git", "init", "-q", str(checkout)], check=True)
        reports.mkdir(parents=True, mode=0o700)
    digests = {}
    for number in range(start, start + count):
        identifier = INDIVIDUAL if number == 0 else f"{number:012x}".replace("0", "e", 1)
        raw = (f"> Report `{identifier}` · 4 · Scotty · 2026-07-04 09:{number % 60:02d}:00 CDT\n\n"
               f"# Handoff {number}\n\nCheckpoint {number} body.\n").encode()
        (reports / f"{identifier}.md").write_bytes(raw)
        digests[identifier] = hashlib.sha256(raw).hexdigest()
    return digests


class StandingTest(unittest.TestCase):
    def setUp(self):
        self.fixture = Fixture()
        self.addCleanup(self.fixture.cleanup)
        self.digest = seed_project_stores(self.fixture)
        self.handoffs = seed_standing_project(self.fixture)
        self.ids = [identifier for identifier in self.handoffs if identifier != INDIVIDUAL]
        self.station = Workstation(self.fixture.home)
        self.addCleanup(self.station.cleanup)
        self.station.approve((PROJECT, REPORT, self.digest), (STANDING, INDIVIDUAL, self.handoffs[INDIVIDUAL]))
        self.station.refresh()

    def admit(self, identifier, digest=None, project=STANDING, check=True):
        return self.station.run("admit", "--project", project, "--report", identifier,
                                "--report-sha256", digest or self.handoffs[identifier], check=check)

    def approved(self):
        return [(entry["project"], entry["report_id"], entry["sha256"])
                for entry in json.loads(self.station.approvals.read_text())["approved"]]

    def served(self, project, identifier):
        return self.station.lookup(project, identifier, check=False).returncode == 0

    def assertRefused(self, result, reason):
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertIn(reason, result.stderr)
        self.assertNotIn("body", result.stderr)

    def test_revoking_the_authority_withdraws_only_the_standing_set_and_blocks_readmission(self):
        first, second = self.ids[:2]
        self.assertRefused(self.admit(first, check=False), "no active standing authority")
        self.station.run("authorize", "--reference", REFERENCE)
        self.admit(first)
        self.admit(second)
        found = json.loads(self.station.lookup(STANDING, first).stdout)
        self.assertEqual((found["sha256"], found["body"]), (self.handoffs[first], "# Handoff 1\n\nCheckpoint 1 body.\n"))
        self.station.run("revoke", "--authority")
        self.assertFalse(self.served(STANDING, first) or self.served(STANDING, second))
        self.assertTrue(self.served(PROJECT, REPORT) and self.served(STANDING, INDIVIDUAL))
        self.assertEqual(self.approved(), [(PROJECT, REPORT, self.digest),
                                           (STANDING, INDIVIDUAL, self.handoffs[INDIVIDUAL])])
        self.assertRefused(self.admit(first, check=False), "no active standing authority")
        self.assertRefused(self.station.run("authorize", "--reference", REFERENCE, check=False), "revoked")
        self.station.run("authorize", "--reference", "0123456789ac")
        self.assertRefused(self.admit(first, check=False), "withdrawn")
        self.assertFalse(self.served(STANDING, first))
        source = self.fixture.home / f".local/state/ducklab/projects/{STANDING}/reports/{first}.md"
        self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), self.handoffs[first])


    def ledger_file(self):
        return self.station.config / "report-stage.standing.jsonl"

    def ledger(self):
        return [json.loads(line) for line in self.ledger_file().read_text().splitlines()]

    def staged_ids(self):
        return [(project, identifier, entry["sha256"])
                for project, reports in self.station.staged_json()["projects"].items()
                for identifier, entry in reports.items()]

    def test_at_capacity_admission_retires_the_oldest_standing_entry_and_never_an_individual_one(self):
        handoffs = seed_standing_project(self.fixture, count=34, start=4)
        self.handoffs.update(handoffs)
        extra = list(handoffs)
        individuals = [(PROJECT, REPORT, self.digest), (STANDING, INDIVIDUAL, self.handoffs[INDIVIDUAL])] + [
            (STANDING, identifier, handoffs[identifier]) for identifier in extra[:28]]
        self.station.approve(*individuals)
        self.station.run("authorize", "--reference", REFERENCE)
        oldest, middle, newest, later = self.ids[0], self.ids[1], self.ids[2], extra[28]
        self.admit(oldest)
        self.admit(middle)
        self.assertEqual(len(self.staged_ids()), 32)
        self.admit(newest)
        self.assertEqual(sorted(self.staged_ids()), sorted(individuals + [(STANDING, middle, self.handoffs[middle]),
                                                                          (STANDING, newest, self.handoffs[newest])]))
        self.assertEqual(self.approved(), individuals)  # the owner's file is never written
        self.assertFalse(self.served(STANDING, oldest))
        rotation = self.ledger()[-1]
        self.assertEqual((rotation["op"], rotation["report_id"], rotation["retired"]),
                         ("admit", newest, [dict(project=STANDING, report_id=oldest, sha256=self.handoffs[oldest])]))
        before = (self.station.approvals.read_bytes(), self.ledger())
        for identifier in (middle, newest):  # identical retries: no reorder, no rotation
            self.admit(identifier)
        self.assertEqual(before, (self.station.approvals.read_bytes(), self.ledger()))
        self.assertRefused(self.admit(oldest, check=False), "was retired")
        self.assertEqual(before, (self.station.approvals.read_bytes(), self.ledger()))
        self.admit(later)  # the next rotation retires middle, the oldest still active
        self.assertFalse(self.served(STANDING, middle))
        self.assertTrue(self.served(STANDING, newest) and self.served(STANDING, later))
        self.assertEqual(self.ledger()[-1]["retired"],
                         [dict(project=STANDING, report_id=middle, sha256=self.handoffs[middle])])

    def test_individual_approvals_filling_capacity_refuse_admission_without_disturbing_serving(self):
        handoffs = seed_standing_project(self.fixture, count=31, start=4)
        self.station.approve((PROJECT, REPORT, self.digest), (STANDING, INDIVIDUAL, self.handoffs[INDIVIDUAL]),
                             *[(STANDING, identifier, digest) for identifier, digest in handoffs.items()][:30])
        self.station.run("authorize", "--reference", REFERENCE)
        before = (self.station.approvals.read_bytes(), self.station.staged.read_bytes())
        self.assertRefused(self.admit(self.ids[0], check=False), "capacity")
        self.assertEqual(before, (self.station.approvals.read_bytes(), self.station.staged.read_bytes()))
        self.assertTrue(self.served(STANDING, INDIVIDUAL))
        self.assertEqual([record["op"] for record in self.ledger()], ["authorize"])


    def test_denials_leave_approvals_ledger_and_serving_untouched(self):
        self.station.run("authorize", "--reference", REFERENCE)
        self.admit(self.ids[0])
        files = (self.station.approvals, self.ledger_file(), self.station.staged)
        before = [path.read_bytes() for path in files]
        for result, reason in (
                (self.admit(self.ids[1], digest="1" * 64, check=False), "fetch failed"),  # digest mismatch
                (self.admit(REPORT, digest=self.digest, project=PROJECT, check=False), "covers only ddsonic"),
                (self.admit(INDIVIDUAL, check=False), "already approved individually"),
                (self.admit(self.ids[0], digest="2" * 64, check=False), "another digest"),
                (self.station.run("authorize", "--reference", "0123456789ac", check=False), "revoke it first"),
                (self.station.run("revoke", "--report", self.ids[1], check=False), "no active standing entry")):
            with self.subTest(reason=reason):
                self.assertRefused(result, reason)
                self.assertEqual(before, [path.read_bytes() for path in files])
        self.assertFalse(self.served(STANDING, self.ids[1]))  # an ordinary publication is never staged
        self.station.run("revoke", "--report", self.ids[0])
        self.assertFalse(self.served(STANDING, self.ids[0]))
        self.assertRefused(self.admit(self.ids[0], check=False), "was withdrawn")
        self.assertTrue(self.served(STANDING, INDIVIDUAL))

    def test_revocation_waits_for_an_in_flight_refresh_then_withdraws(self):
        self.station.run("authorize", "--reference", REFERENCE)
        self.admit(self.ids[0])
        self.station.mode("slow")
        timer = subprocess.Popen([sys.executable, "-B", str(STAGER), "refresh"], env=self.station.env,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(timer.wait)
        time.sleep(0.5)
        self.station.run("revoke", "--authority")
        self.assertEqual(timer.wait(timeout=60), 0)
        self.station.mode("")
        self.assertFalse(self.served(STANDING, self.ids[0]))
        self.station.refresh()  # the next timer run serves only what is still approved
        self.assertFalse(self.served(STANDING, self.ids[0]))
        self.assertTrue(self.served(STANDING, INDIVIDUAL) and self.served(PROJECT, REPORT))

    def test_partial_refresh_failure_keeps_serving_and_a_retry_changes_nothing(self):
        self.station.run("authorize", "--reference", REFERENCE)
        self.station.mode(f"fail:{REPORT}")
        result = self.admit(self.ids[0], check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(f"{PROJECT}/{REPORT}: fetch failed", result.stderr)
        self.assertTrue(self.served(STANDING, self.ids[0]) and self.served(PROJECT, REPORT))
        ledger = self.ledger()
        self.station.mode("")
        self.admit(self.ids[0])
        self.assertEqual(ledger, self.ledger())

    def test_an_admission_interrupted_after_its_record_is_served_by_the_next_refresh(self):
        self.station.run("authorize", "--reference", REFERENCE)
        approvals = self.station.approvals.read_bytes()
        with self.ledger_file().open("a") as file:  # killed right after recording, before any refresh
            file.write(json.dumps(dict(op="admit", at="2026-12-17T00:00:00Z", project=STANDING,
                                       report_id=self.ids[0], sha256=self.handoffs[self.ids[0]],
                                       reference=REFERENCE, privacy="operator designated the exact bytes",
                                       retired=[])) + "\n")
        self.station.refresh()
        self.assertTrue(self.served(STANDING, self.ids[0]))
        ledger = self.ledger()
        self.admit(self.ids[0])  # the retry recognizes the same admission and records nothing
        self.assertEqual((ledger, approvals), (self.ledger(), self.station.approvals.read_bytes()))

    # Review 932d0013 regressions.

    def test_f1_withdrawal_interrupted_after_its_record_is_never_republished_by_the_timer(self):
        self.station.run("authorize", "--reference", REFERENCE)
        first, second = self.ids[:2]
        self.admit(first)
        self.admit(second)
        withdrawn = dict(project=STANDING, report_id=first, sha256=self.handoffs[first])
        with self.ledger_file().open("a") as file:  # killed right after the durable withdrawal record
            file.write(json.dumps(dict(op="withdraw", at="2026-12-17T00:00:00Z", reference=REFERENCE,
                                       withdrawn=[withdrawn])) + "\n")
        self.station.refresh()  # the installed timer's ordinary run, nothing else
        self.assertFalse(self.served(STANDING, first))
        self.assertTrue(self.served(STANDING, second) and self.served(STANDING, INDIVIDUAL)
                        and self.served(PROJECT, REPORT))
        self.assertRefused(self.admit(first, check=False), "withdrawn")

    def test_f1_revoke_killed_mid_refresh_leaves_nothing_withdrawn_served_after_restart(self):
        self.station.run("authorize", "--reference", REFERENCE)
        self.admit(self.ids[0])
        self.station.mode("slow")
        revoke = subprocess.Popen([sys.executable, "-B", str(STAGER), "revoke", "--authority"], env=self.station.env,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(1)
        revoke.kill()
        revoke.wait()
        self.assertFalse(self.served(STANDING, self.ids[0]))
        self.station.mode("")
        self.station.refresh()
        self.assertFalse(self.served(STANDING, self.ids[0]))
        self.assertTrue(self.served(STANDING, INDIVIDUAL) and self.served(PROJECT, REPORT))

    def test_f2_identical_individual_approval_survives_authority_withdrawal(self):
        self.station.run("authorize", "--reference", REFERENCE)
        admitted = (STANDING, self.ids[0], self.handoffs[self.ids[0]])
        self.admit(self.ids[0])
        # The owner approves the same exact tuple individually; no refresh observes the edit.
        self.station.approve((PROJECT, REPORT, self.digest), (STANDING, INDIVIDUAL, self.handoffs[INDIVIDUAL]),
                             admitted)
        self.station.run("revoke", "--authority")
        self.assertIn(admitted, self.approved())
        self.assertTrue(self.served(STANDING, self.ids[0]))
        self.station.refresh()
        self.assertTrue(self.served(STANDING, self.ids[0]))

    def test_f2_identical_individual_approval_survives_rotation_at_capacity_and_withdrawal(self):
        handoffs = seed_standing_project(self.fixture, count=30, start=4)
        self.handoffs.update(handoffs)
        base = [(PROJECT, REPORT, self.digest), (STANDING, INDIVIDUAL, self.handoffs[INDIVIDUAL])] + [
            (STANDING, identifier, digest) for identifier, digest in list(handoffs.items())[:28]]
        self.station.approve(*base)
        self.station.run("authorize", "--reference", REFERENCE)
        promoted, displaced, newest = self.ids
        self.admit(promoted)
        self.admit(displaced)
        self.station.approve(*base, (STANDING, promoted, self.handoffs[promoted]))  # owner promotes one
        self.admit(newest)  # 31 individual + 2 standing: one standing entry must give way
        self.assertTrue(self.served(STANDING, promoted) and self.served(STANDING, newest))
        self.assertFalse(self.served(STANDING, displaced))
        self.assertEqual(self.ledger()[-1]["retired"],
                         [dict(project=STANDING, report_id=displaced, sha256=self.handoffs[displaced])])
        self.station.run("revoke", "--authority")
        self.assertFalse(self.served(STANDING, newest))
        self.assertTrue(all(self.served(project, identifier) for project, identifier, _ in base))
        self.assertTrue(self.served(STANDING, promoted))
        self.assertEqual(len(self.approved()), 31)

    def test_f2_individual_approval_with_other_bytes_is_served_and_the_standing_entry_is_diagnosed(self):
        self.station.run("authorize", "--reference", REFERENCE)
        identifier = self.ids[0]
        self.admit(identifier)
        source = self.fixture.home / f".local/state/ducklab/projects/{STANDING}/reports/{identifier}.md"
        source.write_bytes(source.read_bytes().replace(b"body.", b"body, revised."))
        revised = hashlib.sha256(source.read_bytes()).hexdigest()
        self.station.approve((PROJECT, REPORT, self.digest), (STANDING, INDIVIDUAL, self.handoffs[INDIVIDUAL]),
                             (STANDING, identifier, revised))
        result = self.station.refresh(check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(f"{STANDING}/{identifier}: standing digest differs", result.stderr)
        self.assertEqual(json.loads(self.station.lookup(STANDING, identifier).stdout)["sha256"], revised)
        self.station.run("revoke", "--report", identifier)
        self.station.refresh()
        self.assertEqual(json.loads(self.station.lookup(STANDING, identifier).stdout)["sha256"], revised)

    def test_f3_standing_state_is_bound_to_one_staging_path(self):
        self.station.run("authorize", "--reference", REFERENCE)
        self.admit(self.ids[0])
        elsewhere = self.station.home / "elsewhere"
        elsewhere.mkdir(mode=0o700)
        other = str(elsewhere / "reports.json")
        self.assertRefused(self.station.run("revoke", "--authority", "--staged", other, check=False),
                           "bound to another staging path")
        self.assertTrue(self.served(STANDING, self.ids[0]))
        self.station.refresh("--staged", other)
        staged = json.loads(Path(other).read_text())["projects"]
        self.assertNotIn(self.ids[0], staged.get(STANDING, {}))
        self.assertIn(INDIVIDUAL, staged[STANDING])

    def pilot(self):
        """A synthetic owner Documents pilot folder that G-Dawg reads: where the projection is installed."""
        folder = self.station.home / "Documents/pilot"
        folder.mkdir(parents=True, mode=0o700)
        return str(folder / "reports.json")

    def test_standing_records_stay_beside_the_private_approvals_not_the_readable_projection(self):
        staged = self.pilot()
        self.station.refresh("--staged", staged)
        self.station.run("authorize", "--reference", REFERENCE, "--staged", staged)
        for identifier in self.ids[:2]:
            self.station.run("admit", "--project", STANDING, "--report", identifier,
                             "--report-sha256", self.handoffs[identifier], "--staged", staged)
        self.station.run("revoke", "--report", self.ids[0], "--staged", staged)
        folder = Path(staged).parent
        self.assertEqual(sorted(path.name for path in folder.iterdir()), [".reports.lock", "reports.json"])
        projection = Path(staged).read_text()
        for private in (REFERENCE, self.ids[0], "privacy", "withdraw", "retired"):
            self.assertNotIn(private, projection)
        self.assertEqual(sorted(json.loads(projection)["projects"][STANDING]), sorted([INDIVIDUAL, self.ids[1]]))
        records = self.ledger()
        self.assertEqual([record["op"] for record in records], ["authorize", "admit", "admit", "withdraw"])
        self.assertEqual((records[0]["reference"], records[0]["staged"]), (REFERENCE, staged))
        self.assertEqual(records[-1]["withdrawn"][0]["report_id"], self.ids[0])
        self.assertEqual(stat.S_IMODE(self.ledger_file().stat().st_mode), 0o600)
        self.assertFalse((self.station.state / "standing.jsonl").exists())

    def test_a_sibling_or_alternate_staged_path_cannot_change_or_expose_the_bound_authority(self):
        staged = self.pilot()
        self.station.run("authorize", "--reference", REFERENCE, "--staged", staged)
        self.station.run("admit", "--project", STANDING, "--report", self.ids[0],
                         "--report-sha256", self.handoffs[self.ids[0]], "--staged", staged)
        sibling = str(Path(staged).with_name("copy.json"))
        before = (self.ledger_file().read_bytes(), Path(staged).read_bytes())
        for other in (sibling, str(self.station.staged)):
            for args in (("authorize", "--reference", REFERENCE), ("authorize", "--reference", "0123456789ac"),
                         ("admit", "--project", STANDING, "--report", self.ids[1],
                          "--report-sha256", self.handoffs[self.ids[1]]),
                         ("revoke", "--report", self.ids[0]), ("revoke", "--authority")):
                with self.subTest(other=Path(other).name, command=args[0]):
                    self.assertRefused(self.station.run(*args, "--staged", other, check=False),
                                       "bound to another staging path")
                    self.assertEqual(before, (self.ledger_file().read_bytes(), Path(staged).read_bytes()))
            self.station.refresh("--staged", other)  # an ordinary refresh there serves individual approvals only
            served = json.loads(Path(other).read_text())["projects"]
            self.assertNotIn(self.ids[0], served.get(STANDING, {}))
            self.assertIn(INDIVIDUAL, served[STANDING])
            self.assertEqual(before[0], self.ledger_file().read_bytes())
        self.assertEqual(sorted(path.name for path in Path(staged).parent.iterdir()),
                         [".copy.lock", ".reports.lock", "copy.json", "reports.json"])
        self.assertEqual(self.station.run("lookup", "--project", STANDING, "--report", self.ids[0],
                                          "--staged", staged).returncode, 0)
        self.station.run("revoke", "--authority", "--staged", staged)
        self.station.run("authorize", "--reference", "0123456789ac", "--staged", sibling)  # a new binding only now
        self.assertEqual(self.ledger()[-1]["staged"], sibling)

    def test_the_binding_lock_is_the_private_ledger_and_manual_runs_need_no_new_file(self):
        names = lambda: sorted(path.name for path in self.station.config.iterdir())
        self.station.run("withhold")
        self.station.refresh("--staged", self.pilot())
        self.station.refresh()
        self.assertEqual(names(), ["report-stage.json"])  # no standing file appears until the owner authorizes
        self.station.run("authorize", "--reference", REFERENCE)
        self.admit(self.ids[0])
        before = (self.ledger_file().read_bytes(), self.station.staged.read_bytes())
        with open(self.ledger_file(), "rb") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            busy = self.station.refresh(check=False)
            self.station.run("withhold")  # the owner's stop never waits on, or reads, the ledger
        self.assertNotEqual(busy.returncode, 0)
        self.assertIn("standing operation is running", busy.stderr)
        self.assertEqual(before[0], self.ledger_file().read_bytes())
        self.assertFalse(self.served(STANDING, self.ids[0]) or self.served(PROJECT, REPORT))
        self.assertEqual(names(), ["report-stage.json", "report-stage.standing.jsonl"])

    def test_f4_unreadable_ledger_fails_closed_on_the_timer_and_withhold_still_works(self):
        self.station.run("authorize", "--reference", REFERENCE)
        self.admit(self.ids[0])
        for damage in ("torn", "mode"):
            with self.subTest(damage=damage):
                ledger = self.ledger_file()
                good = ledger.read_bytes()
                if damage == "torn":
                    ledger.write_bytes(good + b'{"op": "withdraw"')
                else:
                    ledger.chmod(0o620)
                result = self.station.refresh(check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("standing ledger", result.stderr)
                self.assertFalse(self.served(STANDING, self.ids[0]))
                self.assertTrue(self.served(STANDING, INDIVIDUAL) and self.served(PROJECT, REPORT))
                self.assertNotEqual(self.station.run("revoke", "--authority", check=False).returncode, 0)
                self.station.run("withhold")
                self.assertFalse(self.served(STANDING, INDIVIDUAL))
                ledger.write_bytes(good)
                ledger.chmod(0o600)
                self.station.refresh()
                self.assertTrue(self.served(STANDING, self.ids[0]))

    def test_f7_retry_of_an_unserved_admission_does_not_report_success(self):
        handoffs = seed_standing_project(self.fixture, count=30, start=4)
        self.station.run("authorize", "--reference", REFERENCE)
        self.admit(self.ids[0])
        full = [(PROJECT, REPORT, self.digest), (STANDING, INDIVIDUAL, self.handoffs[INDIVIDUAL])] + [
            (STANDING, identifier, digest) for identifier, digest in handoffs.items()]
        self.station.approve(*full)  # manual approvals take every slot; no owner action on standing
        self.station.refresh()
        self.assertFalse(self.served(STANDING, self.ids[0]))
        self.assertTrue(all(self.served(project, identifier) for project, identifier, _ in full))
        retry = self.admit(self.ids[0], check=False)
        self.assertNotEqual(retry.returncode, 0)
        self.assertIn("not staged", retry.stderr)
        self.assertTrue(all(self.served(project, identifier) for project, identifier, _ in full))

    def test_a_ledger_record_without_an_active_authority_is_refused_as_a_whole(self):
        self.station.run("authorize", "--reference", REFERENCE)
        self.admit(self.ids[0])
        self.station.run("revoke", "--report", self.ids[0])
        self.station.run("revoke", "--authority")
        self.station.run("authorize", "--reference", "0123456789ac")  # a valid renewal still replays
        self.admit(self.ids[1])
        self.station.run("revoke", "--authority")
        good = self.ledger_file().read_bytes()
        entry = lambda identifier: dict(project=STANDING, report_id=identifier, sha256=self.handoffs[identifier])
        crafted = {"admit": dict(entry(self.ids[2]), op="admit", privacy="operator designated the exact bytes",
                                 retired=[]),
                   "withdraw": dict(op="withdraw", withdrawn=[entry(self.ids[1])]),
                   "revoke": dict(op="revoke", withdrawn=[])}
        for prefix in (good, b""):  # after a revoke, and with no authority ever recorded
            for op, record in crafted.items():
                with self.subTest(after_revoke=bool(prefix), op=op):
                    record = dict(record, at="2026-12-17T00:00:00Z", reference=None)
                    self.ledger_file().write_bytes(prefix + json.dumps(record).encode() + b"\n")
                    result = self.station.refresh(check=False)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("standing ledger is malformed", result.stderr)
                    self.assertTrue(self.served(STANDING, INDIVIDUAL) and self.served(PROJECT, REPORT))
                    self.assertRefused(self.station.run("authorize", "--reference", "0123456789ad", check=False),
                                       "standing ledger is malformed")
                    self.assertFalse(self.served(STANDING, self.ids[2]))
        self.ledger_file().write_bytes(good)
        self.station.run("authorize", "--reference", "0123456789ad")
        self.admit(self.ids[2])
        self.assertTrue(self.served(STANDING, self.ids[2]) and not self.served(STANDING, self.ids[1]))

    def test_a_ledger_record_of_the_wrong_shape_is_refused_and_withdraws_standing_service(self):
        self.station.run("authorize", "--reference", REFERENCE)
        self.admit(self.ids[0])
        good = self.ledger_file().read_bytes()
        authorize = json.loads(good.splitlines()[0])
        line = lambda record: json.dumps(record).encode() + b"\n"
        malformed = {"reference null": line(dict(authorize, reference=None)),
                     "reference number": line(dict(authorize, reference=12)),
                     "op list": good + line(dict(op=["revoke"], at="2026-12-17T00:00:00Z", reference=REFERENCE,
                                                 withdrawn=[])),
                     "op object": good + line(dict(op={}, at="2026-12-17T00:00:00Z"))}
        for name, ledger in malformed.items():
            with self.subTest(name):
                self.ledger_file().write_bytes(good)
                self.station.refresh()
                self.assertTrue(self.served(STANDING, self.ids[0]))
                self.ledger_file().write_bytes(ledger)
                result = self.station.refresh(check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("standing ledger is malformed", result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertNotIn("Error:", result.stderr)
                self.assertTrue(self.served(STANDING, INDIVIDUAL) and self.served(PROJECT, REPORT))
                self.assertFalse(self.served(STANDING, self.ids[0]))

    def test_standing_commands_refuse_a_staging_file_beside_or_above_the_private_ledger(self):
        config_names = lambda: sorted(path.name for path in self.station.config.iterdir())
        alias = self.station.home / "alias"
        alias.symlink_to(self.station.config)
        shared = [self.station.config / "reports.json", self.station.config.parent / "reports.json",
                  self.station.home / "reports.json", alias / "reports.json"]
        for staged in shared:
            with self.subTest(staged=str(staged.relative_to(self.station.home))):
                self.assertRefused(self.station.run("authorize", "--reference", REFERENCE, "--staged", str(staged),
                                                    check=False), "private ledger")
                self.assertEqual(config_names(), ["report-stage.json"])  # no ledger created
        bound = str(self.station.config / "reports.json")  # a binding recorded before this guard existed
        self.ledger_file().write_text(json.dumps(dict(op="authorize", at="2026-12-17T00:00:00Z", project=STANDING,
                                                      reference=REFERENCE, staged=bound)) + "\n")
        self.ledger_file().chmod(0o600)
        before = self.ledger_file().read_bytes()
        for args in (("admit", "--project", STANDING, "--report", self.ids[0],
                      "--report-sha256", self.handoffs[self.ids[0]]),
                     ("revoke", "--report", self.ids[0]), ("revoke", "--authority")):
            with self.subTest(command=args[0]):
                self.assertRefused(self.station.run(*args, "--staged", bound, check=False), "private ledger")
                self.assertEqual(before, self.ledger_file().read_bytes())
        self.ledger_file().unlink()
        self.station.refresh("--staged", bound)  # manual-only refresh and withhold keep working without a ledger
        self.assertIn(INDIVIDUAL, json.loads(Path(bound).read_text())["projects"][STANDING])
        self.station.run("withhold", "--staged", bound)
        self.assertEqual(json.loads(Path(bound).read_text())["projects"], {})
        self.assertEqual(config_names(), [".reports.lock", "report-stage.json", "reports.json"])


if __name__ == "__main__":
    unittest.main()
