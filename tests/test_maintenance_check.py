"""Black-box tests for guest/maintenance/ducklab-maintenance-check: a synthetic /proc, real Git, a fake relay."""

import json
from pathlib import Path
import shutil
import socket
import subprocess
import threading

import unittest

from test_health import HEALTH, HealthTest
from test_project_log import PROJECT, git

CHECK = HEALTH.parent.parent / "guest/maintenance/ducklab-maintenance-check"
PROXY = 'Acquire::https::Proxy::deb.debian.org "{}";'


class CheckTest(HealthTest):
    def setUp(self):
        super().setUp()
        self.libexec = self.fixture.root / "libexec"
        self.libexec.mkdir()
        shutil.copy(HEALTH, self.libexec)
        self.relay = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(self.relay.close)
        self.answer = b"HTTP/1.1 200 Connection established\r\n\r\n"
        threading.Thread(target=self.serve, daemon=True).start()
        self.check = Path(shutil.copy(CHECK, self.libexec))
        self.apt(PROXY.format(self.endpoint()))

    def endpoint(self):
        return "http://127.0.0.1:{}/".format(self.relay.getsockname()[1])

    def apt(self, line):
        """An apt-config that knows only LINE."""
        self.main_pids("exit 0")  # puts the stub directory on PATH
        stub = self.fixture.root / "stub/apt-config"
        stub.write_text(f"#!/bin/sh\ncat <<'X'\nAPT \"\";\n{line}\nX\n")
        stub.chmod(0o755)

    def serve(self):
        while True:
            try:
                connection, _ = self.relay.accept()
            except OSError:
                return
            with connection:
                self.asked = connection.recv(4096)
                connection.sendall(self.answer)

    def ask(self, action):
        result = subprocess.run([str(self.check), action], env=self.fixture.env, cwd="/", capture_output=True,
                                text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)


class QuiescentTest(CheckTest):
    def busy(self):
        return self.ask("quiescent")["busy"]

    def test_a_parked_guest_with_idle_panes_is_quiescent(self):
        self.proc.add(100, 1, "herdr", cwd=str(self.fixture.repo))
        self.proc.add(101, 100, "bash", ["bash", "-i"], cwd=str(self.fixture.repo), tty=34816)
        self.assertEqual(self.busy(), [])

    def test_anything_running_unclosed_or_unknown_is_busy(self):
        run = self.state / "projects" / PROJECT / "open-runs/0123456789ab.json"
        run.parent.mkdir()
        record = dict(run=run.stem, issue="#1", actor="writer", cwd=str(self.fixture.repo), at=0, boot="old", pid=9, start=1, child=None)
        run.write_text(json.dumps(record))
        self.assertEqual(self.busy(), [f"parking:{PROJECT}"])
        run.write_text("damaged")
        self.assertEqual(self.busy(), [f"parking-unknown:{PROJECT}"])
        run.unlink()
        # The run of a project whose checkout is gone is not covered by any parking check.
        lost = self.state / "projects/gone/open-runs/0123456789ab.json"
        lost.parent.mkdir(parents=True)
        lost.write_text("{}")
        self.assertEqual(self.busy(), ["open-run:gone"])
        lost.unlink()
        self.proc.add(100, 60, "python3", ["python3", "/x/ducklab-agent-output", "--project", PROJECT, "follow"])
        self.assertEqual(self.busy(), [f"parking:{PROJECT}"])
        shutil.rmtree(self.proc.root / "100")
        self.proc.add(101, 60, "claude", cwd="/tmp")  # an agent outside every project
        self.assertEqual(self.busy(), ["agent-session"])
        shutil.rmtree(self.proc.root / "101")
        self.proc.add(102, 1, "ffmpeg", cwd="/tmp")
        self.assertEqual(self.busy(), ["orphan-process"])
        shutil.rmtree(self.proc.root / "102")
        self.proc.add(103, 60, "thing", cwd="/tmp")
        (self.proc.root / "103/cwd").unlink()
        self.assertEqual(self.busy(), ["unreadable-process"])

    def test_no_project_to_check_is_not_an_all_clear(self):
        shutil.rmtree(self.state / "projects" / PROJECT)
        self.assertEqual(self.busy(), ["no-projects"])


class FactsTest(CheckTest):
    def setUp(self):
        super().setUp()
        home = self.fixture.home
        self.ducklab = self.fixture.checkout("ducklab")
        (self.ducklab / "engineering.md").write_text("policy\n")
        git("add", ".", cwd=self.ducklab)
        git("commit", "-qm", "policy", cwd=self.ducklab)
        for path in (".claude/CLAUDE.md", ".codex/AGENTS.md"):
            (home / path).parent.mkdir()
            (home / path).write_text("policy\n")
        (home / ".codex/config.toml").write_text('model_reasoning_effort = "medium"\n')
        self.settings = home / ".claude/settings.json"
        self.settings.write_text(json.dumps(dict(model="claude-opus-5-6", effortLevel="medium")))
        (home / ".local/bin").mkdir(parents=True, exist_ok=True)
        for tool in ("claude", "codex"):
            self.tool(tool, "echo 1.0")
        self.launcher = home / ".local/bin/ducklab-project"
        # During a run maintenance holds the lock alone, so a launcher that honours it refuses.
        self.reviewed = '#!/bin/sh\necho "Ducklab: guest maintenance is running; start this again" >&2\nexit 1\n'
        self.install_launcher(self.reviewed)
        self.main_pids("echo 'ducklab-health.timer loaded active waiting x'")

    def install_launcher(self, reviewed, installed=None):
        canonical = self.ducklab / "bin/ducklab-project"
        canonical.parent.mkdir(exist_ok=True)
        canonical.write_text(reviewed)
        git("add", ".", cwd=self.ducklab)
        git("commit", "-qm", "launcher", "--allow-empty", cwd=self.ducklab)
        self.launcher.write_text(installed or reviewed)
        self.launcher.chmod(0o755)

    def test_the_installed_launcher_must_be_the_reviewed_one_and_honour_the_lock(self):
        for case, reviewed, installed in (("older copy", self.reviewed, "#!/bin/sh\nexit 1\n"),
                                          ("edited copy", self.reviewed, self.reviewed + "# local edit\n"),
                                          ("reviewed without a guard", "#!/bin/sh\necho usage >&2\nexit 2\n", None),
                                          ("ignores the lock", '#!/bin/sh\nshift 4\nexec "$@"\n', None)):
            with self.subTest(case=case):
                self.install_launcher(reviewed, installed)
                self.assertEqual(self.ask("facts")["problems"], ["launcher"])
        self.install_launcher(self.reviewed)
        self.assertEqual(self.ask("facts")["problems"], [])

    def test_the_relay_is_the_loopback_proxy_that_apt_uses_for_debian(self):
        port = self.relay.getsockname()[1]
        for line in ("", PROXY.format("DIRECT"), PROXY.format(f"https://127.0.0.1:{port}/"), PROXY.format("http://127.0.0.1/"),
                     PROXY.format(f"http://192.0.2.1:{port}/"), PROXY.format(f"http://relay.example:{port}/"),
                     PROXY.format(f"http://user:pass@127.0.0.1:{port}/"), PROXY.format(f"http://127.0.0.1:{port}/path"),
                     PROXY.format("http://127.0.0.1:x/"), 'Acquire::https::Proxy::other.example "{}";'.format(self.endpoint())):
            with self.subTest(line=line):
                self.apt(line)
                self.assertEqual(self.ask("facts")["problems"], ["relay"])
        self.apt(PROXY.format(self.endpoint()))
        self.assertEqual(self.ask("facts")["problems"], [])

    def test_an_unfinished_tool_switch_is_a_problem(self):
        pending = self.fixture.home / ".local/state/ducklab/tools/pending.json"
        pending.parent.mkdir(parents=True)
        pending.write_text("{}")
        self.assertEqual(self.ask("facts")["problems"], ["tools-unfinished"])

    def tool(self, name, script):
        path = self.fixture.home / ".local/bin" / name
        path.write_text(f'#!/bin/sh\n[ "$*" = --version ] || exit 9\n{script}\n')
        path.chmod(0o755)

    def test_a_healthy_guest_has_no_problems_and_stable_facts(self):
        first = self.ask("facts")
        self.assertEqual(first["problems"], [])
        self.assertEqual(first["facts"]["timers"], ["ducklab-health.timer"])
        self.assertIn(b"CONNECT deb.debian.org:443", self.asked)
        self.assertEqual(self.ask("facts"), first)
        self.fixture.repo.joinpath("new").touch()
        changed = self.ask("facts")
        self.assertEqual(changed["problems"], [], "unfinished work is no problem, but it must not change")
        self.assertNotEqual(changed["facts"]["projects"][PROJECT], first["facts"]["projects"][PROJECT])

    def test_each_broken_guarantee_is_named(self):
        def problem(expected, break_it, mend):
            with self.subTest(expected=expected):
                break_it()
                self.assertEqual(self.ask("facts")["problems"], [expected])
                mend()
        copy, original = self.fixture.home / ".codex/AGENTS.md", self.settings.read_text()
        problem("policy", lambda: copy.write_text("other"), lambda: copy.write_text("policy\n"))
        def dirty():
            (self.ducklab / "x").touch()
        with self.subTest("a canonical checkout with local changes vouches for nothing"):
            dirty()
            self.assertEqual(self.ask("facts")["problems"], ["launcher", "policy"])
            (self.ducklab / "x").unlink()
        problem("model-settings", lambda: self.settings.write_text(original.replace("medium", "high")),
                lambda: self.settings.write_text(original))
        problem("tool:codex", lambda: self.tool("codex", "exit 1"), lambda: self.tool("codex", "echo 1"))
        good = self.answer
        problem("relay", lambda: setattr(self, "answer", b"HTTP/1.1 403 Filtered\r\n\r\n"), lambda: setattr(self, "answer", good))
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.fixture.repo, capture_output=True, text=True).stdout.strip()
        blob = self.fixture.repo / ".git/objects" / head[:2] / head[2:]
        kept = blob.read_bytes()
        problem(f"git:{PROJECT}", blob.unlink, lambda: blob.write_bytes(kept))


if __name__ == "__main__":
    unittest.main()
