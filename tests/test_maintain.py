"""Black-box tests for bin/ducklab-maintain: fixture homes, a synthetic /proc, real Git and fake go and du."""

import fcntl
import hashlib
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import unittest
from unittest import mock

from test_health import HEALTH, HealthTest
from test_project_log import LAUNCHER, PROJECT, git

MAINTAIN = LAUNCHER.parent / "ducklab-maintain"
GIB_KIB = 2 ** 20  # one GiB in the KiB that du prints


class MaintainTest(HealthTest):
    def setUp(self):
        super().setUp()
        self.stubs = self.fixture.root / "stub"
        self.stubs.mkdir()
        self.fixture.env["PATH"] = f"{self.stubs}:{self.fixture.env['PATH']}"
        self.cache = self.fixture.home / ".cache/go-build"
        self.modules = self.fixture.home / "go/pkg/mod"
        self.toolchain = self.fixture.home / ".local/opt/go1"
        for path in (self.cache, self.modules, self.toolchain):
            path.mkdir(parents=True)
        (self.cache / "README").write_text("This directory holds cached build artifacts from the Go build system.\n")
        self.go_env(self.cache)
        # Reports a chosen size without a cache of that size; `go clean` drops it to 1 GiB.
        self.stub("du", f'[ "$*" = "-sxk -- {self.cache}" ] && exec cat "{self.stubs}/size"\n/usr/bin/du "$@"\n'
                        f'case "$*" in *--max-depth=1*) printf "%s\\t{self.cache}\\n" "$(cut -f1 "{self.stubs}/size")" ;; esac')
        self.size(0)

    def stub(self, name, script, folder=None):
        path = (folder or self.stubs) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"#!/bin/sh\n{script}\n")
        path.chmod(0o755)

    def go_env(self, cache, clean=""):
        self.stub("go", f'''echo "$GOCACHE|$*" >> "{self.stubs}/go.calls"
case "$1" in
env) printf '%s\\n' "{cache}" "{self.modules}" "{self.toolchain}" ;;
clean) {clean or f'printf "{GIB_KIB}\\tcache\\n" > "{self.stubs}/size"'} ;;
esac''', self.fixture.home / ".local/bin")

    def size(self, kib):
        (self.stubs / "size").write_text(f"{kib}\tcache\n")

    def maintain(self, *args):
        # The address-space limit turns runaway memory use into a failed test instead of an exhausted guest.
        return subprocess.run(["prlimit", f"--as={2 ** 30}", str(MAINTAIN), *map(str, args)], env=self.fixture.env, cwd=self.fixture.root,
                              capture_output=True, text=True, timeout=60)

    def cleans(self):
        calls = self.stubs / "go.calls"
        return [line for line in calls.read_text().splitlines() if "|clean" in line] if calls.exists() else []

    def rows(self, result, kind=None):
        rows = [json.loads(line) for line in result.stdout.splitlines()]
        return [row for row in rows if kind in (None, row["kind"])]

    def open_run(self, project=PROJECT, cwd=None, run="0123456789ab"):
        path = self.state / "projects" / project / "open-runs" / f"{run}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(dict(run=run, issue="#9", actor="writer", cwd=str(cwd or self.fixture.repo), at=0,
                                        boot="earlier", pid=1, start=0, child=None)))
        return path


class GoCacheTest(MaintainTest):
    def gocache(self, *args):
        result = self.maintain("gocache", *args, "--json")
        self.assertIn(result.returncode, (0, 2), result.stderr)
        row, = self.rows(result, "gocache")
        return row, self.rows(result, "gocache-limit")

    def test_exact_thresholds(self):
        for kib, unattended, parked, warned in (
                (20 * GIB_KIB - 1, "none", "none", False),
                (20 * GIB_KIB, "eligible", "cleaned", False),
                (30 * GIB_KIB, "eligible", "cleaned", False),      # exactly 30 is still only eligible
                (30 * GIB_KIB + 1, "cleaned", "cleaned", False),
                (40 * GIB_KIB, "cleaned", "cleaned", False),       # exactly 40 is required, not yet a warning
                (40 * GIB_KIB + 1, "cleaned", "cleaned", True)):
            for expected, scope in ((unattended, ()), (parked, ("--at-parking", PROJECT))):
                with self.subTest(kib=kib, scope=scope):
                    self.size(kib)
                    before = len(self.cleans())
                    row, limit = self.gocache("--apply", *scope)
                    self.assertEqual(row["action"], expected, row)
                    self.assertEqual(len(self.cleans()) - before, expected == "cleaned")
                    self.assertEqual([line["level"] for line in limit], ["WARN"] * warned)

    def test_cleaning_is_native_on_the_verified_cache_and_records_the_delta(self):
        self.size(31 * GIB_KIB)
        self.gocache("--apply")
        self.assertEqual(self.cleans(), [f"{self.cache}|clean -cache"])
        record = json.loads((self.state / "maintenance/gocache.jsonl").read_text().splitlines()[-1])
        self.assertEqual((record["action"], record["before"], record["after"], record["delta"]),
                         ("cleaned", 31 * 2**30, 2**30, -30 * 2**30))
        self.assertTrue(record["reason"])

    def test_without_apply_nothing_is_cleaned_or_written(self):
        self.size(41 * GIB_KIB)
        row, limit = self.gocache()
        self.assertEqual((row["action"], len(limit)), ("would-clean", 1))
        self.assertEqual(self.cleans(), [])
        self.assertFalse((self.state / "maintenance").exists())

    def deferred(self, *scope):
        row, limit = self.gocache("--apply", *scope)
        self.assertEqual((row["action"], row["level"], self.cleans()), ("deferred", "WARN", []), row)
        return row["reason"], limit

    def test_any_unclosed_run_in_any_project_defers_even_an_unreadable_one(self):
        self.size(41 * GIB_KIB)
        path = self.open_run("no-longer-a-checkout")
        self.assertIn("no-longer-a-checkout", self.deferred()[0])
        path.write_text("{torn")
        self.assertEqual(len(self.deferred()[1]), 1, "the limit warning does not depend on cleaning")

    def test_standalone_go_builds_and_test_binaries_defer(self):
        self.size(31 * GIB_KIB)
        for pid, (name, argv) in enumerate((("go", ["go", "test", "secret"]), ("compile", ["/x/compile"]),
                                            ("averylongpackag", ["/tmp/elsewhere/averylongpackage.test", "-test.v"]),
                                            ("main", ["/tmp/go-build123/b001/exe/main"])), 300):
            with self.subTest(name=name):
                self.proc.add(pid, 60, name, argv)
                reason, _ = self.deferred()
                self.assertIn(str(pid), reason)
                self.assertNotIn("secret", reason)
                (self.proc.root / str(pid) / "stat").unlink()
        self.assertEqual(self.gocache("--apply")[0]["action"], "cleaned")

    def test_a_managed_run_holding_the_lock_defers_without_waiting(self):
        self.size(31 * GIB_KIB)
        with (self.state / "gocache.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_SH)
            self.assertIn("lock", self.deferred()[0])

    def test_the_lock_is_held_while_go_cleans(self):
        self.size(31 * GIB_KIB)
        self.go_env(self.cache, f'flock -n -s "{self.state}/gocache.lock" true || echo held > "{self.stubs}/held"')
        self.gocache("--apply")
        self.assertTrue((self.stubs / "held").exists())

    def test_a_blocked_parking_check_is_not_a_safe_point(self):
        self.size(25 * GIB_KIB)
        self.proc.add(400, 60, "claude", cwd=self.fixture.worktree)
        self.assertIn("parking", self.deferred("--at-parking", PROJECT)[0])

    def refused(self):
        self.size(41 * GIB_KIB)
        result = self.maintain("gocache", "--apply")
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertEqual(self.cleans(), [])

    def test_only_the_verified_standard_cache_is_ever_cleaned(self):
        with self.subTest("another GOCACHE"):
            self.go_env(self.modules)
            self.refused()
        with self.subTest("not a Go cache"):
            self.go_env(self.cache)
            (self.cache / "README").unlink()
            self.refused()
        with self.subTest("a link"):
            real = self.cache.rename(self.cache.with_name("real"))
            (real / "README").write_text("This directory holds cached build artifacts from the Go build system.\n")
            self.cache.symlink_to(real)
            self.refused()

    def test_a_failed_clean_is_reported_and_recorded(self):
        self.size(31 * GIB_KIB)
        self.go_env(self.cache, "exit 3")
        result = self.maintain("gocache", "--apply")
        self.assertEqual(result.returncode, 2)
        self.assertIn("action=failed", result.stdout)
        self.assertEqual(json.loads((self.state / "maintenance/gocache.jsonl").read_text())["action"], "failed")

    def test_a_clean_whose_result_cannot_be_measured_still_counts_as_cleaned(self):
        self.size(31 * GIB_KIB)
        self.go_env(self.cache, f'rm "{self.stubs}/size"')
        row, _ = self.gocache("--apply")
        self.assertEqual((row["action"], row["after"], row["delta"]), ("cleaned", "unknown", "unknown"))

    def test_a_full_disk_cannot_hide_the_warning_or_the_result(self):
        for expected in ("deferred", "cleaned"):
            with self.subTest(expected=expected):
                self.size(41 * GIB_KIB)
                run = self.open_run() if expected == "deferred" else None
                (self.state / "maintenance").mkdir(exist_ok=True)
                (self.state / "maintenance/gocache.tmp").symlink_to("/dev/full")
                result = self.maintain("gocache", "--apply", "--json")
                self.assertEqual(result.returncode, 2, "a lost record is a failure of its own")
                self.assertEqual([(row["level"], row["kind"], row.get("action")) for row in self.rows(result)][:2],
                                 [("WARN", "gocache-limit", None),
                                  ("WARN" if run else "INFO", "gocache", expected)], result.stderr)
                self.assertEqual(self.rows(result, "gocache-record")[0]["error"], "ENOSPC")
                self.assertFalse((self.state / "maintenance/gocache.jsonl").exists())
                self.assertEqual(len(self.cleans()), expected == "cleaned")
                if run:
                    run.unlink()

    @unittest.skipUnless(shutil.which("go"), "no Go toolchain on PATH")
    def test_the_real_go_command_accepts_the_same_calls(self):
        stub = self.fixture.home / ".local/bin/go"
        stub.unlink()
        stub.symlink_to(Path(shutil.which("go")).resolve())
        (self.cache / "00").mkdir()
        entry = self.cache / "00" / ("0" * 64 + "-a")
        entry.write_text("entry")
        module = self.modules / "kept"
        module.write_text("module")
        self.size(31 * GIB_KIB)
        self.assertEqual(self.gocache("--apply")[0]["action"], "cleaned")
        self.assertFalse(entry.exists())
        self.assertTrue(module.exists())


class RetentionTest(MaintainTest):
    def setUp(self):
        super().setUp()
        self.reports = self.state / "projects" / PROJECT / "reports"
        self.reports.mkdir()
        self.plan = self.fixture.root / "plan.json"

    def worktree(self, name):
        path = self.fixture.home / "worktrees" / name
        git("worktree", "add", "-q", "-b", name, str(path), cwd=self.fixture.repo)
        return path

    def audit(self, *args):
        result = self.maintain("retention", "audit", PROJECT, "--json", *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return {Path(row["path"]).name: row for row in self.rows(result, "retention")}

    def planned(self):
        self.audit("--plan", self.plan)
        return json.loads(self.plan.read_text())["items"]

    def remove(self, *args, digest=None):
        digest = digest or hashlib.sha256(self.plan.read_bytes()).hexdigest()
        return self.maintain("retention", "remove", "--plan", self.plan, "--sha256", digest, "--approval", "#9",
                             "--json", *args)

    def outcomes(self, result):
        return {Path(row["path"]).name: row["outcome"] for row in self.rows(result, "retention")}

    def test_audit_keeps_whatever_could_hold_or_lead_to_something_unique(self):
        paths = {name: self.worktree(name) for name in (
            "untracked", "ignored", "hidden", "ahead", "amended", "locked", "used", "opened", "logged", "cited", "noted",
            "recovery-copy", "candidate-2", "tagged", "operation", "linked")}
        repo = self.fixture.repo
        (repo / "file").write_text("one\n")
        (repo / ".gitignore").write_text("*.out\n")
        git("add", ".", cwd=repo)
        git("commit", "-q", "-m", "files", cwd=repo)
        for path in paths.values():
            git("merge", "-q", "--ff-only", "main", cwd=path)
        (paths["untracked"] / "notes").write_text("x")
        (paths["ignored"] / "evidence.out").write_text("x")
        git("update-index", "--skip-worktree", "file", cwd=paths["hidden"])
        (paths["hidden"] / "file").write_text("edited out of sight\n")
        git("commit", "-q", "--allow-empty", "-m", "unique", cwd=paths["ahead"])
        git("commit", "-q", "--allow-empty", "-m", "dropped", cwd=paths["amended"])
        git("reset", "-q", "--hard", "main", cwd=paths["amended"])  # now only the worktree's reflog has it
        git("worktree", "lock", str(paths["locked"]), cwd=repo)
        self.proc.add(400, 60, "claude", cwd=paths["used"])
        self.proc.add(401, 60, "vim", cwd="/")
        (self.proc.root / "401/fd/7").symlink_to(paths["opened"] / "file")
        self.open_run(cwd=paths["logged"] / "sub")
        (self.reports / "0123456789ab.md").write_text("> h\n\nKeep ~/worktrees/cited.\n")
        (self.state / "projects" / PROJECT / "activity.jsonl").write_text('{"message": "see\\nnoted"}\n')
        git("commit", "-q", "--allow-empty", "-m", "release", cwd=repo)
        git("merge", "-q", "--ff-only", "main", cwd=paths["tagged"])
        git("tag", "v1", cwd=paths["tagged"])
        git_dir = repo / ".git/worktrees/operation"
        (git_dir / "MERGE_HEAD").write_text("0" * 40)
        (self.fixture.home / ".local/bin/tool").symlink_to(paths["linked"] / "file")
        rows = self.audit()
        self.assertEqual({name: row["reasons"].partition(":")[0] for name, row in rows.items()}, {
            "sample-work": "", "untracked": "not-clean", "ignored": "not-clean", "hidden": "hidden-changes",
            "ahead": "unmerged", "amended": "unique-commits", "locked": "locked", "used": "in-use",
            "opened": "in-use", "logged": "unclosed-run", "cited": "cited", "noted": "cited",
            "recovery-copy": "protected-name", "candidate-2": "protected-name", "tagged": "tagged",
            "operation": "git-operation", "linked": "linked-command"})
        self.assertEqual([name for name, row in rows.items() if row["verdict"] == "candidate"], ["sample-work"])

    def test_a_name_is_found_behind_escapes_and_markup(self):
        activity = self.state / "projects" / PROJECT / "activity.jsonl"
        report = self.reports / "0123456789ab.md"
        name = "sample-work"
        texts = {activity: [json.dumps(dict(message=text)) for text in (
                     f"keep \u201c{name}\u201d", f"keep\u2014{name}\u2014", f"keep\u00a0{name}", f"\x1b[31m{name}\x1b[0m",
                     json.dumps(f"\u201c{name}\u201d"), "keep sample\u2011work, or sample-work\u2011now")],
                 report: [f"file:///x%2F{name}", f"%252F{name}%20", "sample%2Dwork", f"_{name}_", f"__{name}__",
                          f"**{name}**", f"~~{name}~~", f"`{name}`", f"[{name}](x)", f"--{name}--", f"main..{name}",
                          f"{name}.Then stop", f"\\_{name}\\_", f"\u201c{name}\u201d", f"&#8220;{name}&#8221;"]}
        for path, lines in texts.items():
            for line in lines:
                with self.subTest(line=line):
                    path.write_text(line + "\n")
                    self.assertTrue(self.audit()["sample-work"]["reasons"].startswith("cited:"), line)
            path.unlink()
        report.write_text("sample-workshop, resample-work2 and sample are other names\n")
        self.assertEqual(self.audit()["sample-work"]["verdict"], "candidate")

    def test_an_escaped_separator_does_not_hide_a_name_from_the_audit_or_an_approved_plan(self):
        self.worktree("snake_case")
        self.planned()
        store = self.state / "projects" / PROJECT / "release-evidence"
        store.mkdir()
        record = store / "notes.md"
        texts = ["snake\\_case", "snake\\\\_case", "snake\\u005fcase", "snake\\\\u005Fcase", "snake\\x5fcase", "snake\\137case",
                 "snake\\u{5f}case", "snake%5Fcase", "snake%255Fcase", "snake%5C_case", "snake&#95;case", "snake&#x5f;case",
                 "snake&amp;lowbar;case", "\\nsnake\\\\_case", "%5Cu201csnake\\_case", "\\u005cu201csnake_case",
                 "\\u0025255Fsnake_case", "\\u0073nake_case", "\\snake_case", "**snake\\_case**", "50%snake\\_case",
                 "\\e[1msnake_case\\e[0m", json.dumps(json.dumps(dict(text="\u201csnake\\_case\u201d")))]
        for data in [*(text.encode() for text in texts), "\ufeffsnake\\_case".encode("utf-16-le"), "snake_case".encode("utf-16-be")]:
            with self.subTest(data=data):
                record.write_bytes(b"keep " + data + b" for acceptance\n" if b"\0" not in data else data)
                rows = self.audit()
                self.assertEqual((rows["snake_case"]["reasons"], rows["sample-work"]["reasons"]), ("cited:evidence", ""))
        record.write_text("keep snake\\_case\n")
        self.assertEqual(self.outcomes(self.remove("--apply")), {"sample-work": "removed", "snake_case": "refused"})
        self.assertTrue((self.fixture.home / "worktrees/snake_case").is_dir())

    def test_a_name_starting_with_hex_digits_is_not_read_as_part_of_the_escape_before_it(self):
        data = self.state / "projects" / PROJECT
        run = "2026cafe0123"
        cache = data / "gocache" / f"{run}-abcdefgh"
        cache.mkdir(parents=True)
        (data / "runs").mkdir()
        (data / "runs" / f"{run}.log").write_text(f"[t] #1 writer {run} PASS · exit 0 · 1.0s\n")
        paths = [cache, *map(self.worktree, ("2026-review", "20261222-writer", "cafe-work", "a13f2f8-fix"))]
        self.assertEqual({item["path"] for item in self.planned()}, {str(path) for path in [*paths, self.fixture.worktree]})
        for before in ("\u201c", "\u2014", "\u00a0", "\U0001f600", "\\U0001f600", "\\u{201c}"):
            with self.subTest(before=before):
                message = " ".join(f"keep {before}{path.name}" for path in paths)
                (data / "activity.jsonl").write_text(json.dumps(dict(message=message)) + "\n")
                rows = self.audit()
                self.assertEqual({path.name: rows[path.name]["reasons"] for path in paths},
                                 {path.name: "cited:activity" for path in paths})
        result = self.remove("--apply")  # the plan approved before the citation
        self.assertEqual(self.outcomes(result),
                         {"sample-work": "removed", **{path.name: "refused" for path in paths}})
        self.assertTrue(all(path.is_dir() for path in paths))

    def test_a_long_dotted_record_is_searched_in_bounded_memory(self):
        self.worktree("snake_case")
        self.planned()
        store = self.state / "projects" / PROJECT / "release-evidence"
        store.mkdir()
        record = store / "dotted.txt"
        for text in ("a." * 200_000 + " keep snake\\_case\n", "a." * 200_000 + "snake\\_case" + ".b" * 200_000,
                     "a__" * 130_000 + "snake_case", "%2" * 200_000 + " snake_case", "&amp" * 100_000 + " snake_case"):
            with self.subTest(text=text[:6]):
                record.write_text(text)
                rows = self.audit()
                self.assertEqual((rows["snake_case"]["reasons"], rows["sample-work"]["reasons"]), ("cited:evidence", ""))
        self.assertEqual(self.outcomes(self.remove("--apply")), {"sample-work": "removed", "snake_case": "refused"})

    def test_an_escaped_name_is_found_wherever_a_read_boundary_cuts_it(self):
        spelled = "\\\\u201c{}\\\\_cut\\\\u201d"
        text, names = b"", []
        for number in range(1, 9):  # one mention across every MiB, cut a little later each time
            name = f"b{number}"
            self.worktree(f"{name}_cut")
            names.append(f"{name}_cut")
            text = text.ljust(number * 2 ** 20 - number * 2, b".") + spelled.format(name).encode()
        (self.reports / "0123456789ab.md").write_bytes(text)
        rows = self.audit()
        self.assertEqual({name: rows[name]["reasons"] for name in names}, dict.fromkeys(names, "cited:report"))

    def test_nesting_too_deep_to_decode_keeps_everything(self):
        report = self.reports / "0123456789ab.md"
        for text in ("\\" * 5000 + "u201cx", "%" + "25" * 5000 + "2Fx", "&" + "amp;" * 5000 + "#95;x",
                     "%5Cu0025" * 1 + "".join("5Cu0025" for _ in range(20)) + "41"):
            with self.subTest(text=text[:12]):
                report.write_text(text)
                self.assertEqual(self.audit()["sample-work"]["reasons"], "unsearched-record")

    def test_the_release_evidence_store_keeps_what_it_names_at_audit_and_at_the_recheck(self):
        self.planned()
        store = self.state / "projects" / PROJECT / "release-evidence/v1/acceptance"
        store.mkdir(parents=True)
        for change in (lambda: (store / "SHA256SUMS").write_text("0  worktrees/sample-work/out\n"),
                       lambda: (store / "sample-work").mkdir(),
                       lambda: (store / "latest").symlink_to("/x/sample-work")):
            change()
            self.assertEqual(self.audit()["sample-work"]["reasons"], "cited:evidence")
            result = self.remove("--apply")
            self.assertEqual(self.outcomes(result), {"sample-work": "refused"})
            self.assertEqual(self.rows(result, "retention")[0]["reasons"], "cited:evidence")
            for path in store.iterdir():
                path.rmdir() if path.is_dir() and not path.is_symlink() else path.unlink()

    def test_a_record_that_cannot_be_searched_keeps_everything(self):
        self.planned()
        store = self.state / "projects" / PROJECT / "release-evidence"
        (store / "closed").mkdir(parents=True)
        large = store / "large"
        recovery = self.state / "recovery/closed"
        recovery.mkdir(parents=True)
        for make, undo in ((lambda: (store / "closed").chmod(0), lambda: (store / "closed").chmod(0o700)),
                           (lambda: recovery.chmod(0), lambda: recovery.chmod(0o700)),
                           (lambda: (large.touch(), os.truncate(large, 2 ** 30)), large.unlink),
                           (lambda: (large.write_text("x"), large.chmod(0)), large.unlink),
                           (lambda: large.symlink_to(self.fixture.scratch), large.unlink)):
            make()
            try:
                result = self.maintain("retention", "audit", "--totals", "--json")
                self.assertEqual(result.returncode, 0, result.stderr)
                unsearched, = self.rows(result, "retention-unsearched")
                self.assertEqual((unsearched["level"], unsearched["records"]), ("WARN", 1))
                self.assertNotIn("closed", result.stdout)
                self.assertEqual(self.audit()["sample-work"]["reasons"], "unsearched-record")
                self.assertEqual(self.outcomes(self.remove("--apply")), {"sample-work": "refused"})
            finally:
                undo()
        self.assertEqual(self.audit()["sample-work"]["verdict"], "candidate")

    def test_worktree_private_git_state_is_kept_unless_provably_disposable(self):
        folder = self.fixture.repo / ".git/worktrees/sample-work"
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.fixture.repo, capture_output=True, text=True).stdout
        lost = subprocess.run(["git", "commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "lost"], cwd=self.fixture.repo,
                              env=dict(self.fixture.env, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
                                       GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid"),
                              capture_output=True, text=True, check=True).stdout.strip()
        original = (folder / "ORIG_HEAD").read_text() if (folder / "ORIG_HEAD").exists() else None
        for name, content, reason in (
                ("config.worktree", "[core]\n", "own-git-state"), ("info", None, "own-git-state"),
                ("MERGE_MSG", "draft", "own-git-state"), ("unheard-of", "x", "own-git-state"),
                ("ORIG_HEAD", head, ""), ("ORIG_HEAD", lost + "\n", "unique-commits"),
                ("ORIG_HEAD", "garbled", "own-git-state"),
                ("FETCH_HEAD", f"{head.strip()}\t\tbranch 'main' of /x\n", ""), ("FETCH_HEAD", "", ""),
                ("FETCH_HEAD", f"{head.strip()}\t\tx\n{lost}\tnot-for-merge\tx\n", "unique-commits")):
            with self.subTest(name=name, content=content):
                path = folder / name
                path.mkdir() if content is None else path.write_text(content)
                self.assertEqual(self.audit()["sample-work"]["reasons"], reason)
                path.rmdir() if content is None else path.unlink()
        if original:
            (folder / "ORIG_HEAD").write_text(original)

    def test_an_unreadable_process_keeps_everything(self):
        self.proc.add(400, 60, "claude")
        (self.proc.root / "400/cwd").unlink()
        self.assertIn("unreadable-process", self.audit()["sample-work"]["reasons"])

    def test_only_the_approved_plan_is_removed_and_refs_and_records_stay(self):
        self.worktree("second")
        report = self.reports / "0123456789ab.md"
        report.write_text("> h\n\nbody\n")
        refs = subprocess.run(["git", "for-each-ref"], cwd=self.fixture.repo, capture_output=True, text=True).stdout
        self.assertEqual({Path(item["path"]).name for item in self.planned()}, {"sample-work", "second"})
        plan = json.loads(self.plan.read_text())
        plan["items"] = [item for item in plan["items"] if item["path"].endswith("second")]  # the reviewer's cut
        self.plan.write_text(json.dumps(plan))

        self.assertEqual(self.remove(digest="0" * 64).returncode, 2)
        dry = self.remove()
        self.assertEqual((dry.returncode, self.outcomes(dry)), (0, {"second": "would-remove"}))
        self.assertTrue((self.fixture.home / "worktrees/second").is_dir())
        self.assertFalse((self.state / "maintenance").exists())

        done = self.remove("--apply")
        self.assertEqual((done.returncode, self.outcomes(done)), (0, {"second": "removed"}), done.stderr)
        self.assertFalse((self.fixture.home / "worktrees/second").exists())
        self.assertTrue(self.fixture.worktree.is_dir())
        self.assertEqual(refs, subprocess.run(["git", "for-each-ref"], cwd=self.fixture.repo, capture_output=True,
                                              text=True).stdout)
        self.assertTrue(report.exists())
        receipts = [json.loads(line) for line in
                    (self.state / "maintenance/receipts.jsonl").read_text().splitlines()]
        self.assertEqual([(row["outcome"], row["approval"]) for row in receipts], [("removing", "#9"), ("removed", "#9")])
        self.assertEqual(receipts[-1]["plan"], hashlib.sha256(self.plan.read_bytes()).hexdigest())

        again = self.remove("--apply")
        self.assertEqual((again.returncode, self.outcomes(again)), (1, {"second": "refused"}))

    def test_the_approving_report_may_list_the_plan_but_any_other_report_keeps_the_item(self):
        self.planned()
        digest = hashlib.sha256(self.plan.read_bytes()).hexdigest()
        approval = self.reports / ("a" * 12 + ".md")
        for text, status in (("remove sample-work", 1), (f"remove sample-work, plan {digest}", 0)):
            approval.write_text(text)
            result = self.remove("--approval", "a" * 12)
            self.assertEqual(result.returncode, status, result.stdout)
        (self.reports / ("b" * 12 + ".md")).write_text(f"keep sample-work, not plan {digest}")
        self.assertEqual(self.remove("--approval", "a" * 12).returncode, 1)

    def test_a_worktree_that_changed_after_the_audit_is_refused(self):
        self.planned()
        for change, undo in (
                (lambda: (self.fixture.worktree / "late").write_text("x"),
                 lambda: (self.fixture.worktree / "late").unlink()),
                (lambda: git("checkout", "-q", "--detach", cwd=self.fixture.worktree),
                 lambda: git("checkout", "-q", "work", cwd=self.fixture.worktree)),
                (lambda: (self.reports / "0123456789ab.md").write_text("keep sample-work"), lambda: None)):
            change()
            result = self.remove("--apply")
            self.assertEqual((result.returncode, self.outcomes(result)), (1, {"sample-work": "refused"}))
            undo()
        self.assertTrue(self.fixture.worktree.is_dir())

    def test_an_item_that_cannot_be_checked_is_refused_without_stopping_the_rest(self):
        self.worktree("aaa-broken")
        self.worktree("second")
        self.planned()
        (self.fixture.repo / ".git/worktrees/aaa-broken/index").write_text("not an index")
        result = self.remove("--apply")
        self.assertEqual((result.returncode, self.outcomes(result)),
                         (1, {"aaa-broken": "refused", "sample-work": "removed", "second": "removed"}), result.stderr)

    def test_a_plan_cannot_name_anything_outside_its_two_kinds(self):
        good = self.planned()[0]
        elsewhere = self.fixture.root / "precious"
        elsewhere.mkdir()
        for item in (dict(good, kind="directory"), dict(good, extra=1), "text", dict(good, path=str(elsewhere)),
                     dict(good, path=str(self.fixture.repo)),
                     dict(kind="gocache", project=PROJECT, path=str(elsewhere)),
                     dict(kind="gocache", project=PROJECT, path=str(self.reports))):
            with self.subTest(item=item):
                self.plan.write_text(json.dumps(dict(schema="ducklab.retention-plan.v1", created_at=0, items=[item])))
                self.assertIn(self.remove("--apply").returncode, (1, 2))
        self.assertTrue(elsewhere.is_dir() and self.reports.is_dir() and self.fixture.repo.is_dir())

    def test_only_a_finished_runs_abandoned_private_cache_is_an_artifact(self):
        data = self.state / "projects" / PROJECT
        names = {"0" * 12 + "-abcdefgh": "PASS · exit 0 · 1.0s", "1" * 12 + "-abcdefgh": "$ go test",
                 "2" * 12 + "-abcdefgh": "FAIL · exit 1 · 1.0s", "3" * 12 + "-abcdefgh": "PASS · exit 0 · 1.0s",
                 "unknown": None}
        (data / "runs").mkdir()
        for name, last in names.items():
            (data / "gocache" / name / "00").mkdir(parents=True)
            if last:
                (data / "runs" / f"{name[:12]}.log").write_text(f"[t] #1 writer {name[:12]} {last}\n")
        self.open_run(run="2" * 12)
        self.proc.add(400, 60, "leftover")
        (self.proc.root / "400/environ").write_text(f"GOCACHE={data}/gocache/{'3' * 12}-abcdefgh\0")
        artifacts = [item for item in self.planned() if item["kind"] == "gocache"]
        self.assertEqual([Path(item["path"]).name for item in artifacts], ["0" * 12 + "-abcdefgh"])
        self.assertEqual(self.remove("--apply").returncode, 0)
        self.assertEqual(sorted(path.name for path in (data / "gocache").iterdir()), sorted(names)[1:])

    def test_the_scheduled_audit_reports_totals_only_and_changes_nothing(self):
        (self.worktree("dirty") / "notes").write_text("x")
        (self.worktree("dirtier") / "notes").write_text("x")
        unit = (MAINTAIN.parent.parent / "guest/systemd/ducklab-retention.service").read_text()
        command, = [line.partition("=")[2].split() for line in unit.splitlines() if line.startswith("ExecStart=")]
        self.assertEqual(command[0], "%h/.local/bin/ducklab-maintain")

        def everything():
            return sorted((str(path), path.lstat().st_mtime_ns) for path in self.fixture.home.rglob("*"))
        before = everything()
        result = self.maintain(*command[1:])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(everything(), before)
        self.assertEqual(result.stdout.splitlines(), [
            f"INFO retention-project project={PROJECT} candidates=1 keep=2 reasons=not-clean:2",
            "INFO retention-total candidates=1 keep=2 planned=0 unassessed=0"])

    def test_scheduled_maintenance_accepts_only_a_complete_audit(self):
        """The guest's root program judges what this command really prints."""
        loader = SourceFileLoader("ducklab_maintenance", str(MAINTAIN.parent.parent / "guest/maintenance/ducklab-maintenance"))
        module = module_from_spec(spec_from_loader(loader.name, loader))
        with mock.patch.object(sys, "dont_write_bytecode", True):
            loader.exec_module(module)
        for extra, complete in (((), True), (("--max-seconds", "0"), False)):
            result = self.maintain("retention", "audit", "--json", "--totals", *extra)
            self.assertEqual((result.returncode, module.assessed_all(result.stdout)), (0, complete), result.stdout)

    def test_audit_is_bounded_and_unassessed_means_keep(self):
        self.assertIn("not-assessed", self.audit("--max-seconds", "0")["sample-work"]["reasons"])


class SummaryTest(MaintainTest):
    def summary(self):
        result = self.maintain("summary", "--interval", "0.1")
        self.assertEqual(result.returncode, 0, result.stderr)
        document = json.loads(result.stdout)
        self.assertEqual(set(document), {"schema", "captured_at", "conditions"})
        self.assertEqual(document["schema"], "ducklab.health-summary.v1")
        return result.stdout, document["conditions"]

    def test_it_carries_only_condition_names_and_numbers(self):
        self.proc.add(100, 1, "ffmpeg", ["ffmpeg", "-key", "hunter2"], cwd=self.fixture.worktree)
        self.proc.add(101, 1, "ffprobe", cwd=self.fixture.worktree)
        self.open_run()
        text, conditions = self.summary()
        self.assertEqual((conditions["orphan-processes"], conditions["unclosed-runs"]), (2, 1))
        self.assertTrue(all(type(value) is int for value in conditions.values()))
        for private in ("hunter2", "ffmpeg", PROJECT, str(self.fixture.home), "0123456789ab"):
            self.assertNotIn(private, text)

    def test_an_active_run_is_not_a_condition(self):
        self.proc.add(300, 60, "python3")
        path = self.open_run()
        start = int((self.proc.root / "300/stat").read_text().split()[21])
        path.write_text(json.dumps(dict(json.loads(path.read_text()), boot="11111111-2222-3333-4444-555555555555",
                                        pid=300, start=start)))
        self.assertNotIn("unclosed-runs", self.summary()[1])

    def test_the_go_cache_limit_stays_visible_after_an_immediate_clean(self):
        self.size(40 * GIB_KIB + 1)
        self.maintain("gocache", "--apply")
        conditions = self.summary()[1]
        self.assertEqual(conditions["go-cache-limit"], 41)
        self.assertNotIn("go-cache-uncleaned", conditions)

    def test_a_cache_over_the_limit_now_is_a_condition_without_any_record(self):
        for kib, expected in ((40 * GIB_KIB, None), (40 * GIB_KIB + 1, 41)):
            self.size(kib)
            self.assertEqual(self.summary()[1].get("go-cache-limit"), expected)
        records = self.state / "maintenance/gocache.jsonl"
        records.parent.mkdir()
        for damage in (b"{torn\n", b"\xff\xfe\x00 not text\n", b"[" * 100_000, b"[]\nnull\n7\n",
                       b'{"at": 1e999, "action": "cleaned", "before": 1e999}\n',
                       json.dumps(dict(at=time.time(), action="cleaned", before=10 ** 400)).encode()):
            with self.subTest(damage=damage[:60]):
                records.write_bytes(damage)
                self.assertEqual(self.summary()[1]["go-cache-limit"], 41)
                self.maintain("gocache", "--apply")  # and the next record can still be added
                self.assertEqual(json.loads(records.read_bytes().splitlines()[-1])["action"], "cleaned")
                self.size(40 * GIB_KIB + 1)
        records.unlink()
        records.mkdir()
        self.assertEqual(self.summary()[1]["go-cache-limit"], 41)
        records.rmdir()
        samples = self.state / "health/samples.jsonl"
        samples.parent.mkdir()
        now = time.time()
        for damage in (b"\xff\xfe\n", b"[" * 100_000, b'{"at": %d, "disk_used": 1e999}' % now,
                       b'{"at": %d, "disk_used": 1%s}' % (now, b"0" * 400), b'{"at": -1e999, "disk_used": 1}',
                       b'{"at": 1e999, "disk_used": 1}', b'{"at": NaN, "disk_used": 1}'):
            with self.subTest(samples=damage[:60]):
                samples.write_bytes(damage)
                self.assertEqual(self.summary()[1], {"go-cache-limit": 41})
        samples.unlink()
        samples.mkdir()
        self.assertEqual(self.summary()[1]["go-cache-limit"], 41)

    def test_a_due_clean_that_keeps_not_happening_is_a_condition(self):
        self.size(31 * GIB_KIB)
        self.open_run()
        for count in range(1, 4):  # one busy hour is normal; three in a row are not
            self.maintain("gocache", "--apply")
            self.assertEqual(self.summary()[1].get("go-cache-uncleaned"), 31 if count == 3 else None)


class MaintenanceSummaryTest(MaintainTest):
    def setUp(self):
        super().setUp()
        self.shared = self.fixture.root / "maintenance"
        self.shared.mkdir()
        folder = self.fixture.root / "commands"
        folder.mkdir()
        shutil.copy(HEALTH, folder)
        installed = '"/var/lib/ducklab-maintenance"'
        self.assertTrue(installed in MAINTAIN.read_text())
        self.program = folder / "ducklab-maintain"
        self.program.write_text(MAINTAIN.read_text().replace(installed, f'"{self.shared}"'))
        self.program.chmod(0o755)

    def conditions(self, hours=1, hold=None, **status):
        document = dict(state="finished", outcome="unchanged", finished_at=time.time() - hours * 3600, packages=0, tools=[])
        (self.shared / "status.json").write_text(json.dumps({**document, **status}))
        (self.shared / "hold.json").unlink(missing_ok=True)
        if hold is not None:
            (self.shared / "hold.json").write_text(json.dumps(dict(at=time.time() - hold * 3600)))
        result = subprocess.run([str(self.program), "summary", "--interval", "0.01"], env=self.fixture.env,
                                cwd=self.fixture.root, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        return {name: value for name, value in json.loads(result.stdout)["conditions"].items() if name.startswith("maintenance")}

    def test_quiet_unless_something_needs_someone(self):
        self.assertEqual(self.conditions(), {})
        self.assertEqual(self.conditions(outcome="deferred", reasons=["agent-session"]), {})
        self.assertEqual(self.conditions(packages=3, rebooted_at=time.time(), tools=[
            dict(outcome="activated", reason=""), dict(outcome="held", reason="needs-acceptance")]), {}, "success is only recorded")
        self.assertEqual(self.conditions(hold=0.2), {}, "a run in progress")
        self.assertEqual(self.conditions(hold=5), {"maintenance-hold": 5})
        for trouble in (dict(outcome="failed"), dict(remaining=["sudo"]), dict(tools=[dict(outcome="rolled-back")]),
                        dict(tools=[dict(outcome="held", reason="digest")]),
                        dict(reboot_pending=True, reboot_since=time.time() - 4 * 86400)):
            with self.subTest(trouble=trouble):
                self.assertEqual(self.conditions(**trouble), {"maintenance-owner-action": 1})
        self.assertEqual(self.conditions(reboot_pending=True, reboot_since=time.time() - 3600), {})
        self.assertEqual(self.conditions(hours=100), {"maintenance-stale": 4})
        (self.shared / "pause.json").write_text(json.dumps(dict(until=time.time() + 3600)))
        self.assertEqual(self.conditions(hours=100), {}, "the owner paused it")

    def test_weekly_work_that_keeps_waiting_is_reported(self):
        weekly = self.shared / "weekly.json"
        for waiting, expected in ((None, {}), (time.time() - 2 * 86400, {}), (time.time() - 5 * 86400, {"maintenance-weekly-late": 5})):
            weekly.write_text(json.dumps(dict(waiting=waiting)))
            self.assertEqual(self.conditions(), expected)
        weekly.write_text("{torn")
        self.assertEqual(self.conditions(), {}, "the next run does it all again and writes a new record")

    def test_damaged_state_is_something_for_the_owner(self):
        self.assertEqual(self.conditions(tools="many"), {"maintenance-owner-action": 1})


if __name__ == "__main__":
    unittest.main()
