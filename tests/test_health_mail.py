"""Black-box tests for bin/ducklab-health-mail: a fake ssh and a fake sendmail in a throwaway HOME."""

from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

MAIL = Path(__file__).resolve().parent.parent / "bin/ducklab-health-mail"
OWNER = "owner@example.invalid"


class HealthMailTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="ducklab-mail-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.home, self.stubs, self.outbox = self.root / "home", self.root / "stub", self.root / "outbox"
        self.config = self.home / ".config/ducklab/health-mail.json"
        for path in (self.config.parent, self.stubs, self.outbox):
            path.mkdir(parents=True, mode=0o700)
        self.stub("ssh", f'printf "%s\\n" "$@" > "{self.root}/ssh.args"; cat "{self.root}/reply"; exit $(cat "{self.root}/ssh.exit")')
        self.stub("relay", f'[ -e "{self.root}/relay.down" ] && exit 75\n'
                           f'printf "%s\\n" "$@" > "{self.root}/relay.args"; cat > "{self.outbox}/$(ls "{self.outbox}" | wc -l)"')
        self.settings()
        self.reply({})
        installed = '"/usr/local/libexec/ducklab/ducklab-'
        self.assertEqual(MAIL.read_text().count(installed), 2)
        self.program = self.root / "ducklab-health-mail"
        self.program.write_text(MAIL.read_text().replace(installed, f'"{self.stubs}/ducklab-'))
        self.program.chmod(0o755)

    def stub(self, name, script):
        (self.stubs / name).write_text(f"#!/bin/sh\n{script}\n")
        (self.stubs / name).chmod(0o755)

    def settings(self, mode=0o600, **changes):
        document = dict(schema="ducklab.health-mail.v1", ssh_alias="guest", to=OWNER, sendmail=str(self.stubs / "relay"))
        self.config.write_text(json.dumps({**document, **changes}))
        self.config.chmod(mode)

    def reply(self, conditions, status=0, **changes):
        document = dict(schema="ducklab.health-summary.v1", captured_at="2026-01-01T00:00:00Z", conditions=conditions)
        self.raw(json.dumps({**document, **changes}), status)

    def raw(self, text, status=0):
        (self.root / "reply").write_text(text)
        (self.root / "ssh.exit").write_text(str(status))

    def lease(self, **changes):
        """Install the workstation's own lease, answering with these values."""
        document = dict(schema="ducklab.lease.v1", deferred=0, owner_action=False, interrupted=[])
        self.stub("ducklab-backup-lease", f"[ \"$*\" = status ] && echo '{json.dumps({**document, **changes})}'")

    def tools(self, **changes):
        """Install the workstation's tool stager, answering with these values."""
        document = dict(schema="ducklab.tool-stage.v1", failing=0, candidates=[])
        self.stub("ducklab-tool-stage", f"[ \"$*\" = status ] && echo '{json.dumps({**document, **changes})}'")

    def run_mail(self, *args):
        env = dict(os.environ, HOME=str(self.home), PATH=f"{self.stubs}:{os.environ['PATH']}")
        return subprocess.run([str(self.program), *(args or ["check"])], env=env, capture_output=True, text=True, timeout=30)

    def sent(self):
        return [path.read_text() for path in sorted(self.outbox.iterdir())]

    def forget_time(self, seconds):
        """Age everything the helper remembers."""
        path = self.home / ".local/state/ducklab/health-mail/state.json"
        state = json.loads(path.read_text())
        for row in state["conditions"].values():
            row["seen"] -= seconds
        path.write_text(json.dumps(state))

    def test_healthy_is_silent_and_a_condition_is_mailed_once_while_it_lasts(self):
        self.assertEqual(self.run_mail().returncode, 0)
        self.assertEqual(self.sent(), [])
        for percent in (86, 91, 88):  # the same condition with another number is not news
            self.reply({"disk-high": percent})
            result = self.run_mail()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("disk-high", result.stdout, "every check is journalled")
        message, = self.sent()
        self.assertIn(f"To: {OWNER}\n", message)
        self.assertIn("disk-high (86)", message)
        self.assertEqual((self.root / "relay.args").read_text().split(), ["-i", "-t"], "no address in arguments")
        self.assertNotIn(OWNER, result.stdout + result.stderr)
        self.reply({"disk-high": 88, "unclosed-runs": 1})
        self.run_mail()
        self.assertEqual(len(self.sent()), 2)
        self.assertNotIn("disk-high (", self.sent()[1].split("Already reported")[0])

    def test_a_flapping_condition_is_not_mailed_again_until_it_has_been_gone_a_day(self):
        for conditions in ({"orphan-processes": 1}, {}, {"orphan-processes": 2}):
            self.reply(conditions)
            self.run_mail()
        self.assertEqual(len(self.sent()), 1)
        self.forget_time(25 * 3600)
        self.reply({})
        self.run_mail()
        self.reply({"orphan-processes": 1})
        self.run_mail()
        self.assertEqual(len(self.sent()), 2)

    def test_a_failed_send_is_retried_and_only_a_sent_message_counts(self):
        self.reply({"disk-high": 90})
        (self.root / "relay.down").touch()
        for _ in range(2):
            self.assertEqual(self.run_mail().returncode, 1)
        (self.root / "relay.down").unlink()
        for _ in range(2):
            self.assertEqual(self.run_mail().returncode, 0)
        self.assertEqual(len(self.sent()), 1)

    def test_an_unreachable_guest_is_mailed_only_when_it_persists(self):
        self.raw("", 255)
        for count in range(1, 5):
            self.assertEqual(self.run_mail().returncode, 1)
            self.assertEqual(len(self.sent()), count >= 3)
        self.assertIn("guest-unreachable", self.sent()[0])

    def test_anything_outside_the_allowlist_is_refused_and_never_repeated(self):
        good = dict(schema="ducklab.health-summary.v1", captured_at="2026-01-01T00:00:00Z")
        for text in ("SECRET /home/x", json.dumps(dict(good, conditions={"SECRET": 1})),
                     json.dumps(dict(good, conditions={"disk-high": "SECRET"})),
                     json.dumps(dict(good, conditions={"disk-high": True})),
                     json.dumps(dict(good, conditions={}, extra="SECRET")),
                     json.dumps(dict(good, captured_at="SECRET", conditions={})), "[]", "x" * 70000):
            with self.subTest(text=text[:80]):
                self.raw(text)
                result = self.run_mail()
                self.assertEqual(result.returncode, 1)
                self.assertNotIn("SECRET", result.stdout + result.stderr + "".join(self.sent()))

    def test_a_successful_night_sends_nothing_whatever_it_changed(self):
        self.lease()
        self.tools()
        for _ in range(3):
            self.assertEqual(self.run_mail().returncode, 0)
        self.assertEqual(self.sent(), [])
        for success in ("maintenance-updated", "maintenance-tools", "maintenance-rebooted"):
            self.reply({success: 1})
            self.assertEqual(self.run_mail().returncode, 1, "a success is no longer a condition at all")
        self.assertNotIn("updated", "".join(self.sent()))

    def test_a_candidate_is_mailed_once_and_only_another_one_again(self):
        first, second, third = (letter * 64 for letter in "abc")
        for candidates, mails in (([], 0), ([first], 1), ([first], 1), ([first, second], 2), ([second], 2), ([third], 3), ([], 3)):
            with self.subTest(candidates=candidates):
                self.tools(candidates=candidates)
                self.assertEqual(self.run_mail().returncode, 0)
                self.assertEqual(len(self.sent()), mails)
        self.assertIn("tools-candidate (1)", self.sent()[0])
        self.assertNotIn(first, "".join(self.sent()))

    def test_a_candidate_whose_message_was_refused_is_mailed_later(self):
        self.tools(candidates=["a" * 64])
        self.run_mail()
        self.tools(candidates=["b" * 64])
        (self.root / "relay.down").touch()
        self.assertEqual(self.run_mail().returncode, 1)
        (self.root / "relay.down").unlink()
        self.run_mail()
        self.run_mail()
        self.assertEqual(len(self.sent()), 2)

    def test_a_candidate_outlives_days_of_checks_without_another_message(self):
        self.tools(candidates=["a" * 64])
        for _ in range(4):
            self.run_mail()
            self.forget_time(25 * 3600)
        self.assertEqual(len(self.sent()), 1)

    def test_tool_discovery_that_keeps_failing_is_mailed_and_a_strange_answer_counts_as_that(self):
        self.tools(failing=2)
        self.run_mail()
        self.assertIn("tools-discovery (2)", self.sent()[0])
        for script in ("echo SECRET", "exit 1", """echo '{"failing": 0, "candidates": ["SECRET"]}'"""):
            self.stub("ducklab-tool-stage", script)
            result = self.run_mail()
            self.assertIn("condition=tools-discovery", result.stdout)
            self.assertNotIn("SECRET", result.stdout + result.stderr + "".join(self.sent()))

    def test_the_workstations_own_side_is_reported_even_without_the_guest(self):
        self.lease()
        self.run_mail()
        self.lease(deferred=2)
        self.run_mail()
        self.assertEqual(self.sent(), [], "a night or two without maintenance is normal")
        self.raw("", 255)
        self.lease(deferred=3, interrupted=["maintenance"], owner_action=True)
        for _ in range(2):
            self.run_mail()
        message, = self.sent()
        for line in ("maintenance-deferred (3)", "maintenance-blocked (1)", "maintenance-attention (1)"):
            self.assertIn(line, message)
        self.stub("ducklab-backup-lease", "echo SECRET")
        self.assertNotIn("SECRET", self.run_mail().stdout)

    def test_the_guest_cannot_speak_for_the_workstation(self):
        self.reply({"maintenance-blocked": 1})
        self.assertEqual(self.run_mail().returncode, 1)

    def test_the_guest_and_the_workstation_share_one_vocabulary(self):
        self.addCleanup(setattr, sys, "dont_write_bytecode", sys.dont_write_bytecode)
        sys.dont_write_bytecode = True
        modules = []
        for path in (MAIL, MAIL.with_name("ducklab-maintain")):
            loader = SourceFileLoader(path.name.replace("-", "_"), str(path))
            module = module_from_spec(spec_from_loader(loader.name, loader))
            loader.exec_module(module)
            modules.append(module)
        self.assertEqual(set(modules[0].MEANING) - modules[0].LOCAL, set(modules[1].CONDITIONS))

    def test_the_ssh_call_is_fixed_and_noninteractive(self):
        self.run_mail()
        self.assertEqual((self.root / "ssh.args").read_text().splitlines(),
                         ["-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "--", "guest",
                          'exec "$HOME/.local/bin/ducklab-maintain" summary'])

    def test_the_owners_own_ssh_configuration_is_used_when_named_and_only_if_nobody_else_can_change_it(self):
        config = self.root / "ssh_config"
        config.write_text("Host guest\n")
        config.chmod(0o600)
        self.settings(ssh_config=str(config))
        self.assertEqual(self.run_mail().returncode, 0)
        self.assertEqual((self.root / "ssh.args").read_text().splitlines()[5:9], ["-F", str(config), "--", "guest"])
        (self.root / "ssh.args").unlink()
        for path, mode in ((config, 0o666), ("ssh_config", 0o600), (self.root / "missing", 0o600)):
            config.chmod(mode)
            self.settings(ssh_config=str(path))
            self.assertEqual(self.run_mail().returncode, 2)
        self.assertFalse((self.root / "ssh.args").exists())

    def test_settings_must_be_private_and_exact(self):
        for change in (dict(mode=0o644), dict(to="a@example.invalid\nBcc: b@example.invalid"), dict(ssh_alias="-oProxyCommand=x"),
                       dict(sendmail="relay"), dict(extra=1)):
            with self.subTest(change=change):
                self.settings(**change)
                result = self.run_mail()
                self.assertEqual(result.returncode, 2)
                self.assertFalse((self.root / "ssh.args").exists())

    def test_a_test_message_goes_through_the_relay_without_touching_the_guest_or_state(self):
        self.assertEqual(self.run_mail("test").returncode, 0)
        self.assertIn("test message", self.sent()[0])
        self.assertFalse((self.root / "ssh.args").exists())
        self.assertFalse((self.home / ".local/state").exists())


if __name__ == "__main__":
    unittest.main()
