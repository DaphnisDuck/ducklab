"""Black-box tests for guest/maintenance/ducklab-tools: fake tools in a throwaway HOME."""

import fcntl
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import time
import unittest

from test_health import HEALTH, HealthTest

TOOLS = HEALTH.parent.parent / "guest/maintenance/ducklab-tools"


class ToolsTest(HealthTest):
    def setUp(self):
        super().setUp()
        libexec = self.fixture.root / "libexec"
        libexec.mkdir()
        shutil.copy(HEALTH, libexec)
        self.shared = self.fixture.root / "maintenance"
        self.shared.mkdir()
        (self.shared / "launch.lock").touch()
        self.program = libexec / "ducklab-tools"
        self.program.write_text(TOOLS.read_text().replace('"/var/lib/ducklab-maintenance"', f'"{self.shared}"'))
        self.program.chmod(0o755)
        self.bin = self.fixture.home / ".local/bin"
        self.bin.mkdir(parents=True)
        self.kept = self.fixture.home / ".local/state/ducklab/tools"
        self.manifest = self.fixture.root / "tools.json"
        self.install("glow", self.script("glow version 3.1.0 (abc)"))

    @staticmethod
    def script(answer, extra="", render="sed 's/`//g' \"$5\""):
        """A tool that names its version and, as Glow does, renders a file given as `-s notty -w 60 FILE`."""
        return (f'#!/bin/sh\ncase "$*" in --version) ;; "-s notty -w 60 "*) {render}; exit;; *) exit 9;; esac\n'
                f'{extra}\necho "{answer}"\n')

    def install(self, name, text):
        path = self.bin / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        path.chmod(0o755)

    def stage(self, name, version, files, **entry):
        """Files handed over for one version, and the manifest entry that approves exactly them."""
        folder = self.fixture.home / "incoming/ducklab-tools" / f"{name}-{version}"
        for path, text in files.items():
            (folder / path).parent.mkdir(parents=True, exist_ok=True)
            (folder / path).write_text(text)
            (folder / path).chmod(0o755)
        digests = {path: hashlib.sha256(text.encode()).hexdigest() for path, text in files.items()}
        return dict(dict(name=name, version=version, approval="#1", acceptance="#1", files=digests), **entry)

    def activate(self, *entries):
        self.manifest.write_text(json.dumps(dict(schema="ducklab.tools.v1", tools=entries)))
        return self.run_it("activate", self.manifest)

    def execute(self, *arguments):
        return subprocess.run([str(self.program), *map(str, arguments)], env=self.fixture.env, cwd="/", capture_output=True,
                              text=True, timeout=60)

    def run_it(self, *arguments):
        result = self.execute(*arguments)
        self.assertEqual(result.returncode, 0, result.stderr)
        return [(row["name"], row["outcome"], row.get("reason", "")) for row in json.loads(result.stdout)["tools"]]

    def version(self, name="glow"):
        return subprocess.run([str(self.bin / name), "--version"], capture_output=True, text=True).stdout.strip()

    def test_an_approved_version_is_activated_once_and_can_be_rolled_back(self):
        entry = self.stage("glow", "3.2.0", {"glow": self.script("glow version 3.2.0 (def)")})
        self.assertEqual(self.activate(entry), [("glow", "activated", "")])
        self.assertIn("3.2.0", self.version())
        self.assertEqual(self.activate(entry), [("glow", "current", "")])
        self.assertEqual(self.run_it("rollback", "glow"), [("glow", "rolled-back", "requested")])
        self.assertIn("3.1.0", self.version())

    def test_nothing_unapproved_changed_older_or_not_automatic_is_activated(self):
        good = self.stage("glow", "3.2.0", {"glow": self.script("glow version 3.2.0")})
        older = self.stage("glow", "3.0.0", {"glow": self.script("glow version 3.0.0")})
        self.install("claude", self.script("2.1.355 (Claude Code)"))
        claude = self.stage("claude", "2.1.360", {"claude": self.script("2.1.360 (Claude Code)")}, acceptance="")
        herdr = self.stage("herdr", "0.9.6", {"herdr": self.script("herdr 0.9.6")}, acceptance="")
        for entry, reason in ((dict(good, approval=""), "not-approved"), (dict(good, files={"glow": "0" * 64}), "digest"),
                              (dict(good, version="3.3.0"), "not-staged"), (older, "newer-installed"),
                              (claude, "needs-acceptance"), (herdr, "needs-acceptance"), (dict(good, name="go"), "repository-pin"),
                              (dict(good, name="skills"), "needs-review"), (dict(good, name="other"), "unknown-tool"),
                              (dict(good, files={"../glow": "0" * 64}), "unexpected-files"),
                              (dict(good, files={"glow": "0" * 64, "claude": "0" * 64}), "unexpected-files")):
            with self.subTest(reason=reason):
                self.assertEqual(self.activate(entry), [(entry["name"], "held", reason)])
        self.assertIn("3.1.0", self.version())
        self.assertIn("2.1.355", self.version("claude"))

    def test_a_tool_in_use_is_held(self):
        entry = self.stage("glow", "3.2.0", {"glow": self.script("glow version 3.2.0")})
        self.proc.add(100, 60, "glow")
        self.assertEqual(self.activate(entry), [("glow", "held", "in-use")])

    def test_a_version_that_does_not_start_or_says_another_version_changes_nothing(self):
        for text in (self.script("", "exit 1"), self.script("glow version 3.2.01")):
            entry = self.stage("glow", "3.2.0", {"glow": text})
            self.assertEqual(self.activate(entry), [("glow", "failed", "does-not-start")])
            self.assertIn("3.1.0", self.version())

    def test_a_version_that_only_fails_once_in_place_is_rolled_back(self):
        entry = self.stage("glow", "3.2.0", {"glow": self.script("glow version 3.2.0", 'case "$0" in */.local/bin/*) exit 1;; esac')})
        self.assertEqual(self.activate(entry), [("glow", "rolled-back", "does-not-start")])
        self.assertIn("3.1.0", self.version())

    def test_a_glow_that_names_its_version_but_does_not_render_changes_nothing(self):
        for render in ("exit 1", "true", 'cat "$5"', "sleep 0; echo Ducklab"):
            with self.subTest(render=render):
                entry = self.stage("glow", "3.2.0", {"glow": self.script("glow version 3.2.0", render=render)})
                self.assertEqual(self.activate(entry), [("glow", "failed", "does-not-render")])
                self.assertIn("3.1.0", self.version())
        entry = self.stage("glow", "3.2.0", {"glow": self.script(
            "glow version 3.2.0", render='case "$0" in */.local/bin/*) exit 1;; esac; sed "s/\`//g" "$5"')})
        self.assertEqual(self.activate(entry), [("glow", "rolled-back", "does-not-render")])
        self.assertIn("3.1.0", self.version())
        self.assertFalse((self.fixture.home / ".config/glow").exists(), "a trial leaves the account's settings alone")

    def test_activated_files_do_not_stay_staged_but_nothing_else_is_removed(self):
        entry = self.stage("glow", "3.2.0", {"glow": self.script("glow version 3.2.0")})
        folder = self.fixture.home / "incoming/ducklab-tools/glow-3.2.0"
        (folder / "mine.txt").write_text("notes")
        self.activate(entry)
        self.assertEqual([path.name for path in folder.iterdir()], ["mine.txt"])
        (folder / "mine.txt").unlink()
        self.stage("glow", "3.2.0", {"glow": self.script("glow version 3.2.0")})
        self.assertEqual(self.activate(entry), [("glow", "current", "")])
        self.assertFalse(folder.exists())

    def test_activation_neither_reads_nor_removes_through_a_link_or_removes_a_changed_file(self):
        text = self.script("glow version 3.2.0")
        entry = self.stage("glow", "3.2.0", {"glow": text})
        incoming, outside = self.fixture.home / "incoming", self.fixture.root / "outside"
        for link in ("ducklab-tools/glow-3.2.0/glow", "ducklab-tools/glow-3.2.0", "ducklab-tools", ""):
            with self.subTest(link=link):
                shutil.rmtree(outside, ignore_errors=True)
                self.install("glow", self.script("glow version 3.1.0"))
                (incoming / link).rename(outside)
                (incoming / link).symlink_to(outside)
                kept = outside if outside.is_file() else next(outside.rglob("glow"))
                self.assertEqual(self.activate(entry), [("glow", "held", "not-staged")])
                self.install("glow", text)
                self.assertEqual(self.activate(entry), [("glow", "current", "")])
                self.assertEqual(kept.read_text(), text)
                outside.unlink() if outside.is_file() else None
                (incoming / link).unlink()
                self.stage("glow", "3.2.0", {"glow": text})
        self.stage("glow", "3.2.0", {"glow": "the owner's own"})
        self.assertEqual(self.activate(entry), [("glow", "current", "")])
        self.assertEqual((incoming / "ducklab-tools/glow-3.2.0/glow").read_text(), "the owner's own")

    def test_what_is_installed_can_be_asked_at_any_time_without_changing_anything(self):
        self.install("go", '#!/bin/sh\n[ "$*" = version ] && echo "go version go1.27.4 linux/amd64"\n')
        self.install("herdr", self.script("", "exit 1"))
        plugins = self.fixture.home / ".claude/plugins/installed_plugins.json"
        plugins.parent.mkdir(parents=True, exist_ok=True)
        rows = [dict(version=version, gitCommitSha=commit) for version, commit in (
            ("1.3.2", "a" * 40), ("1.3.3", "b" * 40), ("1.3.2", "a" * 40), ("1.3.2", "-x"), (None, "c" * 40))]
        plugins.write_text(json.dumps(dict(version=2, plugins={"mattpocock-skills@mattpocock": rows})))
        (self.shared / "hold.json").write_text("{}")
        with (self.shared / "launch.lock").open() as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            result = self.execute("installed")
        self.assertEqual(json.loads(result.stdout), dict(
            schema="ducklab.tools-installed.v1", skills=[dict(version="1.3.2", commit="a" * 40), dict(version="1.3.3", commit="b" * 40)],
            versions=dict(claude=None, codex=None, glow="3.1.0", go="1.27.4", herdr=None)))
        self.assertFalse(self.kept.exists())

    def test_codex_needs_its_matching_helpers_and_moves_as_one(self):
        for name in ("codex", "codex-code-mode-host"):
            self.install(name, self.script("codex-cli 0.179.0"))
        self.install("codex-resources/old", "old")
        alone = self.stage("codex", "0.180.0", {"codex": self.script("codex-cli 0.180.0")})
        self.assertEqual(self.activate(alone), [("codex", "held", "unexpected-files")])
        entry = self.stage("codex", "0.180.0", {"codex": self.script("codex-cli 0.180.0"), "codex-code-mode-host": "x",
                                                "codex-resources/new": "new"})
        self.assertEqual(self.activate(entry), [("codex", "activated", "")])
        self.assertEqual([path.name for path in (self.bin / "codex-resources").iterdir()], ["new"])
        self.run_it("rollback", "codex")
        self.assertEqual([path.name for path in (self.bin / "codex-resources").iterdir()], ["old"])
        self.assertIn("0.179.0", self.version("codex"))

    def codex(self, version, broken=False):
        """The staged files of one Codex version; BROKEN ones only fail once they are in place."""
        refuse = 'case "$0" in */.local/bin/*) exit 1;; esac' if broken else ""
        return self.stage("codex", version, {"codex": self.script(f"codex-cli {version}", refuse), "codex-code-mode-host": version,
                                             "codex-resources/data": version})

    def codex_is(self, version):
        self.assertIn(version, self.version("codex"))
        for path in ("codex-code-mode-host", "codex-resources/data"):
            self.assertEqual((self.bin / path).read_text(), version)

    def test_a_failed_later_version_leaves_an_honest_way_back(self):
        self.assertEqual(self.activate(self.codex("0.1.0"))[0][1], "activated")
        self.assertEqual(self.activate(self.codex("0.2.0"))[0][1], "activated")
        self.assertEqual(self.activate(self.codex("0.3.0", broken=True))[0][1], "rolled-back")
        self.codex_is("0.2.0")
        self.assertEqual(self.run_it("rollback", "codex"), [("codex", "rolled-back", "requested")])
        self.codex_is("0.1.0")
        self.assertNotEqual(self.execute("rollback", "codex").returncode, 0, "only one version is kept")
        self.codex_is("0.1.0")

    def test_a_way_back_that_is_missing_or_damaged_is_refused_before_anything_moves(self):
        for damage in (lambda kept: (kept / "codex-code-mode-host").unlink(), lambda kept: (kept / "codex-resources/data").write_text("x"),
                       lambda kept: shutil.rmtree(kept)):
            self.activate(self.codex("0.1.0"))
            self.activate(self.codex("0.2.0"))
            damage(self.kept / "previous/codex")
            self.assertNotEqual(self.execute("rollback", "codex").returncode, 0)
            self.codex_is("0.2.0")
            self.assertFalse((self.kept / "pending.json").exists())
            shutil.rmtree(self.kept)
            shutil.rmtree(self.bin / "codex-resources")
            for name in ("codex", "codex-code-mode-host"):
                (self.bin / name).unlink()

    STOPS = """
import sys
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
loader = SourceFileLoader("tools", sys.argv[1])
tools = module_from_spec(spec_from_loader("tools", loader))
loader.exec_module(tools)
left = int(sys.argv[2])
def counted(function):
    def step(*arguments, **options):
        global left
        left -= 1
        if left < 0:
            import os
            os._exit(77)
        return function(*arguments, **options)
    return step
from pathlib import Path
for name in ("rename", "replace", "unlink"):
    setattr(Path, name, counted(getattr(Path, name)))
sys.argv = sys.argv[1:2] + sys.argv[3:]
sys.exit(tools.main())
"""

    def test_a_switch_stopped_at_any_step_is_undone_or_done_as_a_whole(self):
        for action in (("activate", self.manifest), ("rollback", "codex")):
            for step in range(40):
                for path in (self.kept, self.bin / "codex-resources"):
                    shutil.rmtree(path, ignore_errors=True)
                for name in ("codex", "codex-code-mode-host"):
                    (self.bin / name).unlink(missing_ok=True)
                self.activate(self.codex("0.1.0"))
                self.activate(self.codex("0.2.0"))
                self.manifest.write_text(json.dumps(dict(schema="ducklab.tools.v1", tools=[self.codex("0.3.0")])))
                stopped = subprocess.run(["python3", "-c", self.STOPS, str(self.program), str(step), *map(str, action)],
                                         env=self.fixture.env, capture_output=True, text=True, timeout=60)
                self.assertIn(stopped.returncode, (0, 77), stopped.stderr)
                self.run_it("recover")
                now = self.version("codex").split()[-1]
                with self.subTest(action=action[0], step=step, now=now):
                    self.assertIn(now, ("0.2.0", "0.3.0") if action[0] == "activate" else ("0.1.0", "0.2.0"))
                    self.codex_is(now)
                    if self.execute("rollback", "codex").returncode == 0:
                        self.codex_is("0.2.0" if now == "0.3.0" else "0.1.0")
                    else:
                        self.codex_is(now)
                if stopped.returncode == 0:
                    break
            self.assertEqual(stopped.returncode, 0, "every step was tried")

    def test_an_interrupted_switch_is_undone_first(self):
        entry = self.stage("glow", "3.2.0", {"glow": self.script("glow version 3.2.0", 'case "$0" in */.local/bin/*) kill -9 $PPID;; esac')})
        self.manifest.write_text(json.dumps(dict(schema="ducklab.tools.v1", tools=[entry])))
        self.assertLess(self.execute("activate", self.manifest).returncode, 0)
        self.assertEqual(self.run_it("recover"), [("glow", "rolled-back", "interrupted")])
        self.assertIn("3.1.0", self.version())
        self.assertEqual(self.run_it("recover") + self.activate(), [])

    def test_a_recovery_that_cannot_prove_the_old_version_fails_and_can_be_repeated(self):
        entry = self.stage("glow", "3.2.0", {"glow": self.script("glow version 3.2.0", 'case "$0" in */.local/bin/*) kill -9 $PPID;; esac')})
        self.manifest.write_text(json.dumps(dict(schema="ducklab.tools.v1", tools=[entry])))
        self.execute("activate", self.manifest)
        kept = next(path for path in self.kept.rglob("glow") if path.is_file() and "3.1.0" in path.read_text())
        text = kept.read_text()
        kept.unlink()
        for _ in range(2):
            self.assertNotEqual(self.execute("recover").returncode, 0)
        kept.write_text(text)
        kept.chmod(0o755)
        self.run_it("recover")
        self.assertIn("3.1.0", self.version())

    def test_an_activation_that_outlived_its_caller_keeps_recovery_waiting(self):
        gate = self.fixture.root / "gate"
        entry = self.stage("glow", "3.2.0", {"glow": self.script(
            "glow version 3.2.0", f'touch "{gate}.reached"; while [ ! -e "{gate}" ]; do sleep 0.05; done')})
        self.manifest.write_text(json.dumps(dict(schema="ducklab.tools.v1", tools=[entry])))
        with (self.shared / "launch.lock").open() as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)  # maintenance
            child = subprocess.Popen([str(self.program), "activate", str(self.manifest)], env=self.fixture.env, cwd="/",
                                     stdout=subprocess.DEVNULL)
            deadline = time.monotonic() + 20
            while not Path(f"{gate}.reached").exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            early = self.execute("recover").returncode
            gate.touch()
            self.assertEqual(child.wait(timeout=30), 0)
            self.assertNotEqual(early, 0)
            self.assertEqual(self.run_it("recover"), [])

    def test_a_rollback_by_hand_keeps_out_launches_and_maintenance_and_respects_the_hold(self):
        self.activate(self.stage("glow", "3.2.0", {"glow": self.script("glow version 3.2.0")}))
        lock = self.shared / "launch.lock"
        for kind in (fcntl.LOCK_SH, fcntl.LOCK_EX):
            with lock.open() as other:
                fcntl.flock(other, kind)
                self.assertNotEqual(self.execute("rollback", "glow").returncode, 0)
        (self.shared / "hold.json").write_text("{}")
        self.assertNotEqual(self.execute("rollback", "glow").returncode, 0)
        (self.shared / "hold.json").unlink()
        self.assertIn("3.2.0", self.version())
        probe = self.STOPS.replace("left -= 1", f"""
        import fcntl
        with open("{lock}") as launch:
            try:
                fcntl.flock(launch, fcntl.LOCK_SH | fcntl.LOCK_NB)
                sys.exit("a launch could have started")
            except BlockingIOError:
                pass""")
        done = subprocess.run(["python3", "-c", probe, str(self.program), "1", "rollback", "glow"], env=self.fixture.env,
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("3.1.0", self.version())

    def test_one_held_tool_does_not_stop_the_next(self):
        self.install("herdr", self.script("herdr 0.9.5"))
        glow = self.stage("glow", "3.2.0", {"glow": self.script("glow version 3.2.0")}, approval="")
        herdr = self.stage("herdr", "0.9.6", {"herdr": self.script("herdr 0.9.6")})
        self.assertEqual([row[1] for row in self.activate(glow, herdr)], ["held", "activated"])

    def test_under_a_hold_the_owner_can_copy_the_kept_version_back(self):
        """The steps of docs/scheduled-maintenance.md, A tool that does not verify."""
        self.activate(self.codex("0.1.0"))
        self.activate(self.codex("0.2.0"))
        (self.shared / "hold.json").write_text("{}")
        self.assertNotEqual(self.execute("rollback", "codex").returncode, 0)
        steps = """set -eu
            cd ~/.local/state/ducklab/tools; test ! -e pending.json
            aside=$(mktemp -d ~/tool-set-aside.XXXXXXXX)
            for entry in $(jq -r '.entries[]' codex.json); do mv ~/.local/bin/$entry "$aside"/; done
            cp -a previous/codex/. ~/.local/bin/"""
        subprocess.run(["sh", "-c", steps], env=self.fixture.env, check=True)
        self.codex_is("0.1.0")
        self.assertEqual(self.run_it("recover"), [], "which verify needs")
        (self.shared / "hold.json").unlink()
        self.run_it("rollback", "codex")
        self.codex_is("0.1.0")


if __name__ == "__main__":
    unittest.main()
