"""Black-box tests for workstation/ducklab-maintenance-setup: stubbed ssh and busctl in a throwaway directory."""

import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import unittest

import test_backup_lease  # as a module, so that its own tests are not collected here a second time
from test_backup_lease import BUS, BUSCTL, IDENTITY, INSTALLED, LEASE, WRAPPER

SETUP = LEASE.parent / "ducklab-maintenance-setup"
UUID = "11111111-2222-3333-4444-555555555555"
VM = ["/usr/local/sbin/copy-vm", "--name", "a guest", "100%"]
HOST = ["/usr/bin/host-copy", "--all"]


class SetupTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="ducklab-setup-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.home = self.root / "home"
        (self.root / "lease").mkdir()
        self.identity = self.root / "ducklab-lease.json"
        home = "HOME = Path(pwd.getpwuid(os.getuid()).pw_dir)"
        for name, changes in (("ducklab-backup-lease", {INSTALLED: f'"{self.root}/lease"', IDENTITY: f'"{self.identity}"',
                                                        BUS: f'"{self.root}/busctl"'}),
                              ("ducklab-maintenance-host", {home: f'HOME = Path("{self.home}")'}), ("ducklab-maintenance-setup", {})):
            text = (LEASE.parent / name).read_text()
            for old, new in changes.items():
                self.assertEqual(text.count(old), 1, old)
                text = text.replace(old, new)
            self.stub(name, text)
        self.stub("busctl", BUSCTL.replace("{units}", str(self.root / "units.json")))
        self.stub("gpg", "#!/bin/sh\n")
        config = self.home / ".config/ducklab/maintenance.json"
        config.parent.mkdir(parents=True)
        config.write_text(json.dumps(dict(schema="ducklab.maintenance-host.v1", admin_alias="guest-admin", guest_alias="guest",
                                          relay_ensure=[], relay_restart=[])))
        config.chmod(0o600)
        self.ssh()

    def stub(self, name, text):
        (self.root / name).write_text(text)
        (self.root / name).chmod(0o755)

    def ssh(self, keys="true", known="~/.ssh/known_hosts", user="ducklab", sudo="", admin='{"active": false}', status=0):
        self.stub("ssh", f"""#!/bin/sh
case "$*" in
    *-G*" -- "*) echo "$*" >> "{self.root}/routes"; printf '%s\\n' 'stricthostkeychecking {keys}' 'userknownhostsfile {known}';;
    *" -- guest "*) echo "{user}"; echo "{sudo}"; exit {status};;
    *" -- guest-admin "*) echo '{admin}'; exit {status};;
    *) exit 9;;
esac
""")

    def units(self, **changes):
        unit = test_backup_lease.LeaseTest.unit
        rows = {"vm-copy.service": unit(argv=VM, TimeoutStartUSec=12 * 3600 * 10 ** 6, User=""),
                "host-copy.service": unit(argv=HOST, TimeoutStartUSec=12600 * 10 ** 6, User="root")}
        for name, change in changes.items():
            rows[f"{name}-copy.service"].update(change)
        (self.root / "units.json").write_text(json.dumps(rows))

    def run_it(self, *arguments):
        return subprocess.run([str(self.root / "ducklab-maintenance-setup"), *arguments], capture_output=True, text=True, timeout=30,
                              env=dict(os.environ, PATH=f"{self.root}:{os.environ['PATH']}"))

    def draft(self, *more):
        return self.run_it("draft", "--guest-unit", "vm-copy.service", "--target", UUID, *more, "host-copy.service")

    @staticmethod
    def document(output):
        return json.loads(output[output.index("\n{") + 1:])

    def test_the_draft_wraps_the_commands_that_systemd_has_loaded(self):
        self.units()
        result = self.draft()
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = [line for line in result.stdout.splitlines() if line.startswith("ExecStart=/")]
        self.assertEqual([shlex.split(line.removeprefix("ExecStart=").replace("%%", "%")) for line in lines],
                         [[WRAPPER, "backup", "vm", "--wait", "5400", "--", *VM], [WRAPPER, "backup", "host", "--not-guest", "--", *HOST]])
        self.assertIn("100%%", result.stdout)
        document = self.document(result.stdout)
        self.assertEqual((document["command"], document["target"]), (VM, UUID))
        # Once installed as drafted, the lease itself accepts both units, and a second draft says the same.
        self.identity.write_text(json.dumps(document))
        self.identity.chmod(0o644)
        wrapped = {name: dict(ExecStart=test_backup_lease.LeaseTest.unit(*words)["ExecStart"]) for name, words in
                   (("vm", document["units"]["vm-copy.service"]), ("host", document["units"]["host-copy.service"]))}
        self.units(**wrapped)
        status = subprocess.run([str(self.root / "ducklab-backup-lease"), "status"], capture_output=True, text=True).stdout
        self.assertEqual(json.loads(status)["units"], "ok")
        self.assertEqual(self.draft().stdout, result.stdout)

    def test_a_unit_that_cannot_take_the_lease_as_it_is_gets_no_draft(self):
        exec_start = test_backup_lease.LeaseTest.unit(argv=VM)["ExecStart"]
        for case, change in (("another account", dict(User="backup")), ("a second command", dict(ExecStart=exec_start * 2)),
                             ("a command before it", dict(ExecStartPre=exec_start)), ("stale", dict(NeedDaemonReload=True)),
                             ("missing", dict(LoadState="not-found")), ("a wait beyond its timeout", dict(TimeoutStartUSec=5400 * 10 ** 6)),
                             ("a variable", dict(ExecStart=test_backup_lease.LeaseTest.unit(argv=["/bin/x", "$HOME"])["ExecStart"])),
                             ("ignored failures", dict(ExecStart=[[*exec_start[0][:2], True, *exec_start[0][3:]]]))):
            with self.subTest(case=case):
                self.units(vm=change)
                result = self.draft()
                self.assertEqual((result.returncode, result.stdout), (2, ""))
                self.assertIn("vm-copy.service", result.stderr)

    def test_the_guests_command_in_a_second_unit_gets_no_draft(self):
        unit = test_backup_lease.LeaseTest.unit
        for argv in (VM, [WRAPPER, "backup", "host", "--not-guest", "--", *VM]):
            self.units(host=dict(ExecStart=unit(argv=argv)["ExecStart"]))
            result = self.draft()
            self.assertEqual((result.returncode, result.stdout), (2, ""))
            self.assertIn("host-copy.service", result.stderr)

    def check(self):
        result = self.run_it("check")
        return result.returncode, [line.split()[1].rstrip(":") for line in result.stdout.splitlines() if line.startswith("NO")]

    def test_the_check_looks_at_the_ssh_configuration_that_will_be_used(self):
        config = self.home / ".config/ducklab/maintenance.json"
        own = self.root / "ssh_config"
        own.write_text("")
        own.chmod(0o600)
        config.write_text(json.dumps(dict(json.loads(config.read_text()), ssh_config=str(own))))
        self.run_it("check")
        self.assertEqual((self.root / "routes").read_text().splitlines(), [f"-F {own} -G -- guest-admin", f"-F {own} -G -- guest"])

    def test_the_check_passes_only_with_strict_keys_the_two_accounts_and_a_ready_lease(self):
        self.stub("ducklab-backup-lease", (self.root / "ducklab-backup-lease").read_text().replace(
            "def main():\n", "def main():\n    if sys.argv[1:] == ['status']:\n        print(open(__file__ + '.says').read())\n        return 0\n", 1))
        says = self.root / "ducklab-backup-lease.says"
        says.write_text(json.dumps(dict(recovery="ok", units="ok", interrupted=[])))
        self.assertEqual(self.check(), (0, []))
        for change, wrong in ((dict(keys="false"), "host-keys"), (dict(keys="accept-new"), "host-keys"), (dict(known="/dev/null"), "host-keys"),
                              (dict(user="root"), "guest-account"), (dict(sudo="sudo"), "guest-account"), (dict(status=255), "guest-account"),
                              (dict(admin="denied"), "guest-admin")):
            with self.subTest(change=change):
                self.ssh(**change)
                status, found = self.check()
                self.assertEqual(status, 1)
                self.assertIn(wrong, found)
        self.ssh()
        for change, wrong in ((dict(recovery="too old"), "recovery-image"), (dict(units="x"), "backup-units"), (dict(interrupted=["vm"]), "interrupted")):
            with self.subTest(change=change):
                says.write_text(json.dumps({**dict(recovery="ok", units="ok", interrupted=[]), **change}))
                self.assertEqual(self.check(), (1, [wrong]))


if __name__ == "__main__":
    unittest.main()
