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


if __name__ == "__main__":
    unittest.main()
