"""Tests for workstation/ducklab-maintenance-host against the real guest helper and its simulated guest."""

import contextlib
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
import io
import json
import os
import re
import subprocess
import unittest
from unittest import mock

from test_guest_maintenance import GUEST_ID, ROOT, SUNDAY, Killed, MaintenanceTest

HOST = ROOT / "workstation/ducklab-maintenance-host"
DONE, OWNER, DEFERRED, UNSETTLED = 0, 3, 75, 1


class HostTest(MaintenanceTest):
    def setUp(self):
        super().setUp()
        loader = SourceFileLoader("ducklab_maintenance_host", str(HOST))
        self.host = module_from_spec(spec_from_loader(loader.name, loader))
        loader.exec_module(self.host)
        self.config = self.root / "maintenance.json"
        self.settings()
        self.up, self.asked, self.words, self.relayed = True, [], [], []
        self.stager = self.root / "ducklab-tool-stage"
        self.staged("exit 9")
        for name, value in dict(CONFIG=self.config, STAGE=self.stager, ssh=self.ssh, sleep=self.sleep, clock=lambda: self.guest.clock,
                                relay=lambda command: self.relayed.append(command)).items():
            self.assertTrue(hasattr(self.host, name), name)
            patch = mock.patch.object(self.host, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.taught = mock.patch.dict(os.environ, DUCKLAB_RECOVERY=f"{GUEST_ID} {int(self.guest.clock) - 3600}")
        self.taught.start()
        self.addCleanup(self.taught.stop)
        self.guest.on["start"] = lambda: self.command("run")
        self.guest.on["reboot"] = self.guest.restart

    def settings(self, mode=0o600, **changes):
        self.config.write_text(json.dumps({**dict(schema="ducklab.maintenance-host.v1", admin_alias="guest-admin", guest_alias="guest",
                                                  relay_ensure=["ensure"], relay_restart=["restart"]), **changes}))
        self.config.chmod(mode)

    def staged(self, script):
        """What the stager beside the host program does when it is asked for its offer."""
        self.stager.write_text(f'import subprocess, sys\nsys.exit(subprocess.run(["sh", "-c", {script!r}, *sys.argv]).returncode)\n')

    def sleep(self, seconds):
        self.guest.clock += seconds

    def ssh(self, alias, arguments, timeout):
        self.asked.append(arguments[0])
        self.words.append(arguments)
        if not self.up:
            return 255, ""
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status = self.module.main(arguments)
        return status, output.getvalue().splitlines()[-1] if output.getvalue() else ""

    def go(self, mode="scheduled"):
        with contextlib.redirect_stdout(io.StringIO()) as self.output:
            return self.host.main([mode])


class OutcomeTest(HostTest):
    def test_nothing_new_is_done_without_restart_or_verification(self):
        self.assertEqual(self.go(), DONE)
        self.assertEqual({"reboot", "verify"} & set(self.asked), set())

    def test_a_kernel_update_is_installed_restarted_reconnected_and_verified(self):
        self.guest.updates = {"linux-image-cloud-amd64": "2"}
        self.guest.on["install"] = lambda: setattr(self.guest, "kernels", ("6.12.1", "6.12.2"))
        self.assertEqual(self.go(), DONE)
        self.assertEqual(self.guest.boot, "boot-2")
        self.assertFalse(self.hold())
        self.assertEqual(self.relayed, [["ensure"], ["restart"]])

    def test_services_that_need_a_moment_after_the_restart_are_waited_for(self):
        self.guest.updates = {"linux-image-cloud-amd64": "2"}

        def slow():
            self.guest.restart()
            self.guest.problems = ["relay"]
        self.guest.on["reboot"] = slow
        self.guest.on["facts"] = lambda: self.guest.problems and self.asked.count("verify") > 2 and self.guest.problems.clear()
        self.assertEqual(self.go(), DONE)

    def test_a_restart_that_no_longer_fits_keeps_development_parked_and_asks_for_the_owner(self):
        self.guest.updates = {"linux-image-cloud-amd64": "2"}
        self.guest.took["install"] = 3000
        self.assertEqual(self.go(), OWNER)
        self.assertEqual(self.guest.boot, "boot-1")
        self.assertTrue(self.hold())
        self.assertEqual(self.asked.count("verify"), 1, "waiting does not help")
        self.guest.at(4)
        self.assertEqual(self.go(), DONE)
        self.assertEqual((self.guest.boot, self.hold()), ("boot-2", False))

    def test_without_an_image_an_interrupted_run_is_settled_but_nothing_is_changed(self):
        self.guest.updates = {"sudo": "2"}
        for value in ("", "not a receipt"):
            with mock.patch.dict(os.environ, DUCKLAB_RECOVERY=value):
                self.assertEqual(self.go(), DEFERRED)
        self.assertNotIn("update", self.guest.names())

    def test_a_preflight_reports_and_changes_nothing(self):
        self.guest.at(13)
        self.assertEqual(self.go("preflight"), DONE)
        self.assertEqual({"reboot", "verify"} & set(self.asked), set())
        self.guest.busy = ["agent-session"]
        self.assertEqual(self.go("preflight"), DEFERRED)

    def test_the_owner_is_told_without_being_logged_in_through_the_reviewed_mail_helper(self):
        home = self.root / "home"
        helper = home / ".local/bin/ducklab-health-mail"
        helper.parent.mkdir(parents=True)
        helper.write_text(f'#!/bin/sh\necho "$HOME $*" > "{self.root}/mailed"\n')
        helper.chmod(0o755)
        with mock.patch.object(self.host, "HOME", home), mock.patch.dict(os.environ, HOME="/elsewhere"):
            self.assertEqual(self.go("notify"), 0)
        self.assertEqual((self.root / "mailed").read_text().split(), [str(home), "check"])
        self.assertEqual(self.asked, [])

    def test_a_busy_or_unreachable_guest_is_deferred_and_keeps_no_block(self):
        self.guest.busy = ["agent-session"]
        self.assertEqual(self.go(), DEFERRED)
        self.up = False
        self.assertEqual(self.go(), DEFERRED)

    def test_the_owner_is_needed_but_the_guest_is_untouched(self):
        self.guest.policy = self.guest.policy.replace('Enable "0"', 'Enable "1"')
        self.assertEqual(self.go(), OWNER)

    def test_a_guest_that_does_not_come_back_or_qualify_stays_unsettled_and_can_recover_later(self):
        self.guest.updates = {"linux-image-cloud-amd64": "2"}
        self.guest.on["reboot"] = lambda: setattr(self, "up", False)
        self.assertEqual(self.go(), UNSETTLED)
        self.up = True
        self.guest.restart()
        self.guest.problems = ["policy"]
        self.guest.at(4)
        self.assertEqual(self.go(), UNSETTLED)
        self.guest.problems = []
        self.guest.at(4)
        self.assertEqual(self.go(), DONE)
        self.assertFalse(self.hold())

    def test_a_service_that_dies_in_the_transaction_is_unsettled(self):
        self.guest.updates = {"sudo": "2"}

        def die():
            self.guest.audit = "half configured"
            raise Killed

        def service():
            with contextlib.suppress(Killed):
                self.command("run")
        self.guest.on.update(start=service, install=die)
        self.assertEqual(self.go(), UNSETTLED)
        self.assertTrue(self.hold())

    def test_a_failed_transaction_is_unsettled_however_healthy_the_guest_looks(self):
        self.guest.updates = {"sudo": "2"}
        self.guest.upgrade_status = 100
        self.assertEqual(self.go(), UNSETTLED)
        self.assertTrue(self.hold())
        self.assertNotIn("reboot", self.asked)

    def test_a_lost_connection_while_starting_never_counts_as_not_started(self):
        self.guest.updates = {"sudo": "2"}

        def drop():
            self.command("run")
            self.up = False
        self.guest.on["start"] = drop
        original = self.host.ssh

        def ssh(alias, arguments, timeout):
            status, text = original(alias, arguments, timeout)
            return (255, "") if arguments[0] == "start" else (status, text)
        with mock.patch.object(self.host, "ssh", ssh):
            self.assertEqual(self.go(), UNSETTLED)

    def test_an_open_block_is_settled_only_by_what_the_guest_itself_confirms(self):
        with mock.patch.dict(os.environ, DUCKLAB_UNSETTLED="1"):
            self.guest.at(13)
            self.assertEqual(self.go("manual"), DONE, "outside the window, and the guest has no hold")
            self.guest.at(4)
            self.up = False
            self.assertEqual(self.go(), DEFERRED)
            self.up = True
            self.guest.updates = {"sudo": "2"}
            self.guest.upgrade_status = 100
            self.assertEqual(self.go(), UNSETTLED)
            self.guest.upgrade_status = 0
            self.guest.at(13)
            self.assertEqual(self.go("manual"), UNSETTLED)
            self.assertEqual(self.command("verify", "--repaired"), 0)
            self.assertEqual(self.go("manual"), DONE)

    def test_a_guest_that_is_lost_right_after_its_verification_is_not_done(self):
        self.guest.updates = {"sudo": "2"}
        original = self.host.ssh

        def ssh(alias, arguments, timeout):
            answer = original(alias, arguments, timeout)
            self.up = self.up and arguments[0] != "verify"
            return answer
        with mock.patch.object(self.host, "ssh", ssh):
            self.assertEqual(self.go(), UNSETTLED)

    def test_a_failed_tool_asks_for_the_owner(self):
        self.guest.at(4, 0, SUNDAY)
        self.approve()
        self.guest.tools = {"tools": [dict(name="glow", outcome="rolled-back")]}
        self.assertEqual(self.go(), OWNER)


class ToolOfferTest(HostTest):
    LINE = f"glow 3.2.0 {'a' * 64}"

    def tool_words(self):
        """The part of the last start that speaks about the automatic tool."""
        words = next(argv for argv in reversed(self.words) if argv[0] == "start")
        return [word for word in words if word in ("--tool", "--no-tool")]

    def test_a_missed_sunday_check_is_made_up_on_monday_and_activated_exactly_once(self):
        activated = {"tools": [dict(name="glow", outcome="activated", reason="")]}
        self.guest.tools = activated
        for day, answer, ran, word in (((2026, 12, 27), "exit 1", 0, []), ((2026, 12, 28), f"echo {self.LINE}", 1, ["--tool"]),
                                       ((2026, 12, 29), f"echo {self.LINE}", 0, [])):
            with self.subTest(day=day):
                self.staged(f'[ "$1" = offer ] && {answer}')
                self.guest.at(4, 0, day)
                self.guest.calls.clear()
                self.assertEqual(self.go(), DONE)
                self.assertEqual((len(self.offered()), self.tool_words()), (ran, word))
                self.assertFalse(self.hold())

    def test_a_checked_week_without_an_update_is_passed_on_and_quiet(self):
        self.guest.at(4, 0, SUNDAY)
        self.staged('[ "$1" = offer ] && echo none 2026-12-27')
        self.assertEqual(self.go(), DONE)
        self.assertEqual((self.tool_words(), self.offered(), self.status()["tools"]), (["--no-tool"], [], []))
        self.assertIsNone(json.loads((self.state / "weekly.json").read_text())["waiting"])

    def test_candidates_are_delivered_after_a_settled_run_and_never_change_its_result(self):
        self.staged(f'echo "$1" >> "{self.root}/asked"; exit 1')
        asked = self.root / "asked"
        self.assertEqual(self.go(), DONE)
        self.assertEqual(asked.read_text().split(), ["deliver"])
        self.guest.busy = ["agent-session"]
        self.assertEqual(self.go(), DEFERRED)
        self.assertEqual(asked.read_text().split(), ["deliver"] * 2, "copying a file disturbs nobody")
        self.guest.busy, self.guest.updates, self.guest.upgrade_status = [], {"sudo": "2"}, 100
        self.assertEqual(self.go(), UNSETTLED)
        self.assertEqual(asked.read_text().split(), ["deliver"] * 2, "an unsettled guest is left alone")

    def offered(self):
        return [argv[-1] for name, argv, _ in self.guest.calls if name == "tools"]

    def test_a_staged_glow_reaches_the_guests_weekly_run_by_digest_and_only_when_due(self):
        self.staged(f'[ "$1" = offer ] && echo "$1" >> "{self.root}/offers" && echo "{self.LINE}"')
        self.assertEqual(self.go(), DONE)
        self.assertFalse((self.root / "offers").exists(), "nothing weekly is due, so nothing is copied")
        self.assertEqual(self.tool_words(), [])
        self.guest.at(4, 0, SUNDAY)
        self.assertEqual(self.go(), DONE)
        manifest = json.loads((self.state / "tools.json").read_text())["tools"]
        self.assertEqual([(tool["name"], tool["version"], tool["files"]) for tool in manifest], [("glow", "3.2.0", {"glow": "a" * 64})])
        self.assertEqual(len(self.offered()), 1)

    def test_no_stager_or_a_strange_answer_never_costs_the_night(self):
        self.guest.updates = {"sudo": "2"}
        for number, script in enumerate(("exit 1", "echo glow; echo", f"echo '{self.LINE} --run x'", f"echo 'claude 2.1.360 {'a' * 64}'",
                                         f"echo '{self.LINE}'; exit 1", "echo none today",
                                         "echo 'none 2026-12-20 x'"), 3):
            with self.subTest(script=script):
                self.weekly()
                self.guest.updates = {"sudo": str(number)}
                self.guest.at(4)
                self.staged(script)
                self.assertEqual(self.go(), DONE)
                self.assertEqual((self.guest.packages["sudo"], self.offered()), (str(number), []))
        self.stager.unlink()
        self.weekly()
        self.guest.at(4)
        self.assertEqual(self.go(), DONE)

    def test_a_preflight_copies_nothing(self):
        self.guest.at(4, 0, SUNDAY)
        self.staged(f'touch "{self.root}/offers"')
        self.go("preflight")
        self.assertFalse((self.root / "offers").exists())


class InterfaceTest(HostTest):
    def test_settings_must_be_private_and_exact(self):
        for change in (dict(mode=0o644), dict(admin_alias="-oProxyCommand=x"), dict(guest_alias="guest-admin"), dict(relay_restart="systemctl"), dict(extra=1)):
            with self.subTest(change=change):
                self.settings(**change)
                self.assertEqual(self.go(), OWNER, "nothing was contacted, so nothing stays blocked")
        self.assertEqual(self.asked, [])

    def test_the_ssh_call_is_noninteractive_and_names_one_fixed_program(self):
        with mock.patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "{}", "")) as called:
            self.real_ssh(["--", "guest-admin"], ["reboot", "--run", "0" * 12], 5)
        argv = called.call_args.args[0]
        self.assertEqual(argv[-3:], ["--", "guest-admin", "sudo -n /usr/local/libexec/ducklab/ducklab-maintenance reboot --run " + "0" * 12])
        self.assertIn("BatchMode=yes", argv)

    def test_an_ssh_configuration_must_be_the_owners_own_private_file(self):
        config = self.root / "ssh_config"
        config.write_text("Host guest-admin\n")
        for mode, target, good in ((0o600, config, True), (0o644, config, True), (0o666, config, False), (0o620, config, False),
                                   (0o600, "ssh_config", False), (0o600, "/etc/passwd", False), (0o600, self.root / "missing", False)):
            with self.subTest(mode=oct(mode), target=str(target)):
                config.chmod(mode)
                self.settings(ssh_config=str(target))
                if good:
                    self.assertEqual(self.host.settings()["admin_route"], ["-F", str(config), "--", "guest-admin"])
                    self.assertEqual(self.host.settings()["guest_route"], ["-F", str(config), "--", "guest"])
                else:
                    with self.assertRaises((ValueError, OSError)):
                        self.host.settings()
        link = self.root / "link"
        link.symlink_to(config)
        config.chmod(0o600)
        self.settings(ssh_config=str(link))
        with self.assertRaises(OSError):
            self.host.settings()

    def test_the_documented_grammar_admits_every_command_that_is_sent_and_nothing_longer(self):
        guide = (ROOT / "docs/scheduled-maintenance.md").read_text()
        grammar = re.search(r"^ *(\^sudo -n /usr/local/libexec/ducklab/ducklab-maintenance .+\$)$", guide, re.M)[1]
        self.guest.updates = {"linux-image-cloud-amd64": "2"}
        self.guest.on["install"] = lambda: setattr(self.guest, "kernels", ("6.12.1", "6.12.2"))
        for mode, answer in (("scheduled", f"echo glow 3.2.0 {'a' * 64}"), ("manual", "echo none 2026-12-20"), ("preflight", "exit 1")):
            self.weekly()
            self.guest.at(4)
            self.staged(answer)
            self.go(mode)
        sent = {" ".join([self.host.HELPER, *words]) for words in self.words}
        self.assertEqual({command.split()[3] for command in sent}, {"status", "start", "reboot", "verify"})
        for flag in ("--tool", "--no-tool", "--recovery-target"):
            self.assertTrue(any(flag in command for command in sent), flag)
        for command in sent:
            self.assertRegex(command, grammar)
            for more in (" --accept", ";id", " --repaired", "\nid"):
                self.assertNotRegex(command + more, grammar)
        for other in ("pause 1", "run", "verify", "resume", "volatile", "start scheduled"):
            self.assertNotRegex(f"{self.host.HELPER} {other}", grammar)

    def real_ssh(self, *arguments):
        loader = SourceFileLoader("ducklab_maintenance_host_real", str(HOST))
        module = module_from_spec(spec_from_loader(loader.name, loader))
        loader.exec_module(module)
        return module.ssh(*arguments)


class UnitTest(unittest.TestCase):
    def test_the_timer_is_four_in_chicago_never_caught_up_and_the_service_holds_the_lease(self):
        folder = ROOT / "workstation/systemd"
        timer = (folder / "ducklab-maintenance@.timer").read_text()
        self.assertIn("\nOnCalendar=*-*-* 04:00:00 America/Chicago\n", timer)
        self.assertIn("\nPersistent=false\n", timer)
        self.assertNotIn("RandomizedDelaySec", timer)
        for name, mode in (("ducklab-maintenance@.service", "scheduled"), ("ducklab-maintenance-now@.service", "manual")):
            service = (folder / name).read_text()
            self.assertIn("\nExecStart=/usr/local/libexec/ducklab/ducklab-backup-lease maintenance -- runuser -u %i -- "
                          f"/usr/bin/python3 -I /usr/local/libexec/ducklab/ducklab-maintenance-host {mode}\n", service)
            self.assertIn("\nTimeoutStartSec=infinity\n", service)
            self.assertIn("\nExecStopPost=-runuser -u %i -- /usr/bin/python3 -I "
                          "/usr/local/libexec/ducklab/ducklab-maintenance-host notify\n", service)
            self.assertNotIn("[Install]", service)

    def test_tools_are_discovered_without_root_and_long_before_the_window(self):
        folder = ROOT / "workstation/systemd"
        service, timer = ((folder / f"ducklab-tool-stage@.{kind}").read_text() for kind in ("service", "timer"))
        for line in ("User=%i", "NoNewPrivileges=yes", "TimeoutStartSec=2h",
                     "ExecStart=/usr/bin/python3 -I /usr/local/libexec/ducklab/ducklab-tool-stage discover"):
            self.assertIn(f"\n{line}\n", service)
        self.assertIn("\nOnCalendar=*-*-* 00:30:00 America/Chicago\n", timer)
        self.assertIn("\nPersistent=false\n", timer)

    def test_the_calendars_mean_the_same_local_hours_in_winter_and_summer_and_on_the_days_between(self):
        for expression, base, expected in (
                ("04:00:00", "2026-12-23 00:00:00 UTC", "2026-12-23 10:00:00 UTC"), ("04:00:00", "2027-07-01 00:00:00 UTC", "2027-07-01 09:00:00 UTC"),
                ("04:00:00", "2027-03-14 06:00:00 UTC", "2027-03-14 09:00:00 UTC"), ("00:30:00", "2027-03-14 06:00:00 UTC", "2027-03-14 06:30:00 UTC"),
                ("04:00:00", "2027-11-07 05:00:00 UTC", "2027-11-07 10:00:00 UTC"), ("00:30:00", "2027-11-07 05:00:00 UTC", "2027-11-07 05:30:00 UTC")):
            expression = f"*-*-* {expression} America/Chicago"
            shown = subprocess.run(["systemd-analyze", "calendar", "--base-time", base, expression], capture_output=True, text=True,
                                   env=dict(os.environ, TZ="UTC", LC_ALL="C"), check=True).stdout
            self.assertIn(expected, re.sub(r" +", " ", shown))


if __name__ == "__main__":
    unittest.main()
