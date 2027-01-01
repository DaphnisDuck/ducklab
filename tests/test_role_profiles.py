"""Black-box tests: the owner's role profiles, and the detached launch that pins and enrolls them.

A copied launcher runs in a throwaway HOME with fake systemd-run, systemctl and claude. Nothing real starts.
"""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import time
import unittest

from test_project_log import LAUNCHER, PROJECT, Fixture, git

BIN = LAUNCHER.parent
MODEL = "claude-opus-5-6"

# Runs the unit's command in the background as systemd would, and remembers its process.
SYSTEMD_RUN = r'''#!/usr/bin/env python3
import json, os, pathlib, subprocess, sys, time
args, units = sys.argv[1:], pathlib.Path(os.environ["UNITS"])
env, options, stdin = dict(os.environ), {}, None
while args[0].startswith("-"):
    name = args.pop(0)
    if name == "--user":
        continue
    value = args.pop(0)
    if name == "--setenv":
        key, _, env[key] = value.partition("=")
    elif name == "-p":
        stdin = value.removeprefix("StandardInput=file:")
    options.setdefault(name, []).append(value)
unit = options["--unit"][0]
with (units / "launches").open("a") as file:
    file.write(json.dumps(dict(options=options, command=args)) + "\n")
def pause():
    """Hold systemd-run itself open, as a slow or unanswered request would."""
    (units / "waiting").touch()
    if (units / "slow").exists():
        time.sleep(float((units / "slow").read_text()))
if (units / "refuse").exists():
    pause()
    sys.exit("Failed to start transient service unit: refused")
child = subprocess.Popen(args, cwd=options["--working-directory"][0], env=env, stdin=open(stdin),
                         stdout=open(units / (unit + ".journal"), "w"), stderr=subprocess.STDOUT, start_new_session=True)
with (units / "started").open("a") as file:
    file.write(f"{child.pid}\n")
other = units / "replaced-by"  # by the time anyone looks, another launch has the name and the directory
(units / (unit + ".description")).write_text(other.read_text() if other.exists() else options["--description"][0])
(units / (unit + ".pid")).write_text(str(child.pid))
pause()
'''
SYSTEMCTL = r'''#!/usr/bin/env python3
import contextlib, os, pathlib, signal, sys, time
units, unit = pathlib.Path(os.environ["UNITS"]), sys.argv[-1]
if (units / "no-answer").exists():
    sys.exit("Failed to connect to bus")
pid = units / (unit + ".pid")
pid = int(pid.read_text()) if pid.exists() else 0
def running(pid):
    try:
        return pathlib.Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0] != "Z"
    except OSError:
        return False
alive = running(pid)
slow = units / "slow-status"
if sys.argv[2] == "show" and slow.exists():  # one answer only
    delay = float(slow.read_text())
    slow.unlink()
    time.sleep(delay)
    alive = running(pid)
if sys.argv[2] == "stop":
    (units / "stopped").open("a").write(unit + "\n")
    for number in (signal.SIGTERM, signal.SIGKILL) if alive else ():  # as systemd does: ask, then force
        with contextlib.suppress(ProcessLookupError):
            os.killpg(pid, number)
        deadline = time.monotonic() + 12
        while running(pid) and time.monotonic() < deadline:
            time.sleep(0.02)
else:
    print("ActiveState=" + ("active" if alive else "inactive"))
    print(f"MainPID={pid if alive else 0}")
    print("Description=" + ((units / (unit + ".description")).read_text() if alive else unit))
'''
CLAUDE = r'''#!/usr/bin/env python3
import json, os, pathlib, sys, time, uuid
mode = pathlib.Path(os.environ["UNITS"], "claude-mode")
mode = mode.read_text() if mode.exists() else "normal"
folder = pathlib.Path.home() / ".claude/projects/-synthetic"
folder.mkdir(parents=True, exist_ok=True)
for _ in range({"silent": 0, "two": 2}.get(mode, 1)):
    cwd = "/elsewhere" if mode == "elsewhere" else os.getcwd()
    (folder / f"{uuid.uuid4()}.jsonl").write_text(json.dumps({"type": "queue-operation"}) + "\n"
        + json.dumps({"type": "user", "cwd": cwd, "timestamp": "2026-01-01T12:00:00.000Z",
                      "message": {"content": "synthetic"}}) + "\n")
if mode != "ends":
    time.sleep(60)
'''


class DispatchCase(unittest.TestCase):
    """A throwaway installation whose dispatches run under the fakes above."""

    def setUp(self):
        self.fixture = Fixture()
        self.addCleanup(self.fixture.cleanup)
        self.units = self.fixture.root / "units"
        self.units.mkdir()
        self.addCleanup(self.stop)
        self.fixture.env["UNITS"] = str(self.units)
        tools = self.fixture.home / ".local/bin"
        tools.mkdir(parents=True)
        for name, text in (("systemd-run", SYSTEMD_RUN), ("systemctl", SYSTEMCTL), ("claude", CLAUDE)):
            (tools / name).write_text(text)
            (tools / name).chmod(0o755)
        self.launcher = tools / "ducklab-project"
        shutil.copy(BIN / "ducklab-agent-output", tools)
        self.launcher.write_text(LAUNCHER.read_text().replace("ENROLL_SECONDS = 60", "ENROLL_SECONDS = 3")
                                 .replace("START_SECONDS = 10", "START_SECONDS = 1"))
        self.launcher.chmod(0o755)
        self.catalog = tools / "ducklab-role-profiles.json"
        shutil.copy(BIN / "ducklab-role-profiles.json", self.catalog)
        self.brief = self.fixture.root / "writer.md"
        self.brief.write_text("synthetic brief")
        self.state = self.fixture.home / ".local/state/ducklab"

    def stop(self):
        started = self.units / "started"
        for pid in started.read_text().split() if started.exists() else ():
            try:
                os.killpg(int(pid), signal.SIGKILL)
            except ProcessLookupError:
                pass

    def add_model(self, model="claude-sonnet-5-6", effort="high", name="sonnet-high", provider="claude"):
        """What landing another model takes: catalog entries, no code."""
        catalog = json.loads(self.catalog.read_text())
        catalog["models"].setdefault(provider, {})[model] = [effort]
        catalog["profiles"][name] = dict(provider=provider, model=model, effort=effort)
        self.catalog.write_text(json.dumps(catalog))

    def run_it(self, *args, ok=True):
        result = subprocess.run([str(self.launcher), "--project", PROJECT, *args], cwd=self.fixture.repo,
                                env=self.fixture.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode == 0, ok, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def worktree(self, name):
        path = self.fixture.home / "worktrees" / name
        git("worktree", "add", "-q", "--detach", str(path), cwd=self.fixture.repo)
        return path

    def packet(self, name="packet"):
        folder = self.fixture.root / name
        folder.mkdir(mode=0o700)
        for part in ("brief.md", "spec.md", "evidence.md"):
            (folder / part).write_text("synthetic")
        return folder / "brief.md"

    def write(self, issue="#1", ok=True):
        return self.run_it("dispatch", issue, "Writer", str(self.fixture.worktree), str(self.brief), ok=ok)

    def launches(self):
        path = self.units / "launches"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def launched(self):
        """(model, effort, subagent variables) of the newest launch, read from its real command line."""
        launch = self.launches()[-1]
        command, setenv = launch["command"], dict(value.split("=", 1) for value in launch["options"]["--setenv"])
        return (command[command.index("--model") + 1], command[command.index("--effort") + 1],
                setenv["CLAUDE_CODE_SUBAGENT_MODEL"], setenv["CLAUDE_CODE_SUBAGENT_EFFORT"])

    def records(self):
        return [json.loads(path.read_text()) for path in (self.state / "projects" / PROJECT / "launches").glob("*.json")]

    def running(self, unit="ducklab-writer-1"):
        try:
            stat = Path(f"/proc/{(self.units / f'{unit}.pid').read_text()}/stat").read_text()
        except (FileNotFoundError, ProcessLookupError):  # it can end during the look
            return False
        return stat.rpartition(")")[2].split()[0] != "Z"


class RoleProfilesTest(DispatchCase):
    def test_an_assignment_keeps_both_its_profiles_when_the_owner_changes_them_later(self):
        self.add_model()
        self.write()
        self.assertEqual(self.launched(), (MODEL, "medium", MODEL, "medium"))
        self.stop()
        self.run_it("profiles", "select", "Writer", "sonnet-high")
        self.run_it("profiles", "select", "Reviewer", "sonnet-high")
        self.write()
        self.assertEqual(self.launched(), (MODEL, "medium", MODEL, "medium"), "a correction keeps the profile")
        self.run_it("dispatch", "#1", "Reviewer", str(self.worktree("review")), str(self.packet()))
        self.assertEqual(self.launched(), (MODEL, "medium", MODEL, "medium"), "so does its later Reviewer")
        self.stop()
        self.write("#2")
        self.assertEqual(self.launched(), ("claude-sonnet-5-6", "high", "claude-sonnet-5-6", "high"))

    def test_the_baseline_launch_is_the_documented_claude_command(self):
        text = self.write()
        launch, = self.launches()
        launch["options"].pop("--description", None)
        self.assertEqual(launch["options"], {
            "--unit": ["ducklab-writer-1"], "--working-directory": [str(self.fixture.worktree)],
            "--setenv": ["CLAUDE_CODE_DISABLE_AUTO_MEMORY=1", f"CLAUDE_CODE_SUBAGENT_MODEL={MODEL}",
                         "CLAUDE_CODE_SUBAGENT_MODEL_FORCE=1", "CLAUDE_CODE_SUBAGENT_EFFORT=medium"],
            "-p": [f"StandardInput=file:{self.brief}"]})
        self.assertEqual(launch["command"], [
            str(self.launcher), "--project", PROJECT, "guard", "--", "claude", "-p", "--output-format", "json",
            "--model", MODEL, "--effort", "medium", "--setting-sources", "user,project", "--permission-mode", "auto",
            "--strict-mcp-config", "--settings", '{"enabledPlugins":{"mattpocock-skills@mattpocock":true}}'])
        self.assertIn(f"claude-opus-medium (claude · {MODEL} · medium)", text)
        self.assertIn("#1  Writer", self.run_it("agent-output", "list"))

    def test_roles_switch_independently_persist_and_roll_back(self):
        self.add_model()
        original = self.run_it("profiles")
        self.assertIn("Current · revision 0", original)
        self.assertNotIn("Previous", original)
        self.run_it("profiles", "select", "Reviewer", "sonnet-high")
        self.run_it("profiles", "select", "Reviewer", "sonnet-high")  # a retry
        current, _, previous = self.run_it("profiles").partition("Previous")
        self.assertIn("Current · revision 1", current)
        self.assertIn("Writer    claude-opus-medium", current)
        self.assertIn("Reviewer  sonnet-high", current)
        self.assertIn("revision 0", previous.splitlines()[0])
        for _ in range(2):  # a retried rollback doesn't roll forward again
            self.assertIn("Current · revision 2", self.run_it("profiles", "restore", "0"))
        self.write()
        self.assertEqual(self.launched()[0], MODEL)
        self.assertIn("Writer    claude-opus-medium", self.run_it("profiles", "show", "#1"))

    def test_concurrent_changes_to_both_roles_both_hold(self):
        self.add_model()
        with ThreadPoolExecutor() as pool:
            list(pool.map(lambda role: self.run_it("profiles", "select", role, "sonnet-high"), ("Writer", "Reviewer")))
        current = self.run_it("profiles").partition("Previous")[0]
        self.assertIn("revision 2", current)
        self.assertEqual(current.count("sonnet-high"), 2)

    def test_another_model_also_governs_subagents_over_the_guests_user_settings(self):
        self.add_model()
        self.run_it("profiles", "select", "Writer", "sonnet-high")
        self.write()
        command = self.launches()[0]["command"]
        self.assertEqual(json.loads(command[command.index("--settings") + 1])["env"], {
            "CLAUDE_CODE_SUBAGENT_MODEL": "claude-sonnet-5-6", "CLAUDE_CODE_SUBAGENT_MODEL_FORCE": "1",
            "CLAUDE_CODE_SUBAGENT_EFFORT": "high"})

    def test_what_cannot_run_exactly_as_chosen_is_refused_by_name(self):
        self.add_model(provider="antigravity", model="synthetic-model", name="agy")
        self.add_model(provider="codex", model="synthetic-model", name="codex")
        catalog = json.loads(self.catalog.read_text())
        catalog["profiles"]["no-model"] = dict(provider="claude", model="claude-unlisted", effort="medium")
        catalog["profiles"]["no-effort"] = dict(provider="claude", model=MODEL, effort="high")
        self.catalog.write_text(json.dumps(catalog))
        for name, reason in (("agy", "synthetic replay"), ("codex", "qualified"), ("no-model", "claude-unlisted"),
                             ("no-effort", "effort high"), ("missing", "expected a role")):
            with self.subTest(profile=name):
                self.assertIn(reason, self.run_it("profiles", "select", "Writer", name, ok=False))
        self.assertIn("Current · revision 0", self.run_it("profiles"))

    def test_a_pinned_model_dropped_from_the_catalog_refuses_instead_of_substituting(self):
        self.write()
        self.stop()
        catalog = json.loads(self.catalog.read_text())
        catalog["models"]["claude"] = {}
        self.catalog.write_text(json.dumps(catalog))
        self.assertIn(MODEL, self.write(ok=False))
        self.assertEqual(len(self.launches()), 1)

    def test_damaged_profile_state_launches_and_changes_nothing(self):
        self.add_model()
        self.run_it("profiles", "select", "Writer", "sonnet-high")
        store = self.state / "role-profiles.json"
        good = store.read_text()
        for bad in ("{", "[]", '{"revisions": []}', good.replace('"revision": 1', '"revision": 7'),
                    good.replace('"Reviewer"', '"Other"')):
            with self.subTest(store=bad[:20]):
                store.write_text(bad)
                self.assertIn("damaged", self.write(ok=False))
                self.assertIn("damaged", self.run_it("profiles", "select", "Writer", "claude-opus-medium", ok=False))
                self.assertEqual(store.read_text(), bad)
        store.write_text(good)
        self.write()
        self.stop()
        (self.state / "projects" / PROJECT / "role-profiles/#1.json").write_text("{}")
        self.assertIn("damaged", self.write(ok=False))
        self.assertEqual(len(self.launches()), 1)

    def test_an_assignment_enrolled_before_profiles_existed_keeps_the_baseline(self):
        self.add_model()
        enrolled = self.state / "projects" / PROJECT / "agent-output"
        enrolled.mkdir(parents=True)
        (enrolled / "old.json").write_text(json.dumps(dict(issue="#1", actor="Writer", transcript="x/y.jsonl")))
        self.run_it("profiles", "select", "Writer", "sonnet-high")
        self.write()
        self.assertEqual(self.launched()[0], MODEL)

    def test_a_launch_that_is_not_enrolled_while_live_is_stopped(self):
        for mode, reason in (("silent", "no session"), ("ends", "ended before"), ("elsewhere", "no session"),
                             ("two", "can't tell")):
            with self.subTest(mode=mode):
                (self.units / "claude-mode").write_text(mode)
                self.assertIn(reason, self.write(f"#{mode}", ok=False))
                record, = (item for item in self.records() if item["issue"] == f"#{mode}")
                self.assertEqual(record["state"], "ended" if mode == "ends" else "stopped")
                self.assertFalse(self.running(f"ducklab-writer-{mode}"))
        self.assertEqual(self.run_it("agent-output", "list"), "")

    def test_cancelling_a_dispatch_stops_the_unit_it_started(self):
        (self.units / "claude-mode").write_text("silent")
        process = subprocess.Popen([str(self.launcher), "--project", PROJECT, "dispatch", "#1", "Writer",
                                    str(self.fixture.worktree), str(self.brief)], cwd=self.fixture.repo,
                                   env=self.fixture.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 10
        while not (self.units / "ducklab-writer-1.pid").exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        time.sleep(0.5)  # systemd-run has returned
        process.send_signal(signal.SIGTERM)
        self.assertEqual(process.wait(timeout=10), 128 + signal.SIGTERM)
        self.assertEqual((self.units / "stopped").read_text(), "ducklab-writer-1\n")
        self.assertEqual([item["state"] for item in self.records()], ["stopped"])

    def cancel_during_start(self, slow):
        """SIGTERM while systemd-run is still running; (exit status, what dispatch said)."""
        (self.units / "slow").write_text(str(slow))
        (self.units / "waiting").unlink(missing_ok=True)
        process = subprocess.Popen([str(self.launcher), "--project", PROJECT, "dispatch", "#1", "Writer",
                                    str(self.fixture.worktree), str(self.brief)], cwd=self.fixture.repo,
                                   env=self.fixture.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        deadline = time.monotonic() + 10
        while not (self.units / "waiting").exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        process.send_signal(signal.SIGTERM)
        out, _ = process.communicate(timeout=20)
        return process.returncode, out

    def test_cancelling_before_systemd_run_returns_stops_the_unit_it_started(self):
        for slow in (0.4, 8):  # it returns after the signal, or never in time
            with self.subTest(slow=slow):
                self.assertEqual(self.cancel_during_start(slow)[0], 128 + signal.SIGTERM)
                self.assertFalse(self.running())
                self.assertEqual({item["state"] for item in self.records()}, {"stopped"})

    def test_cancelling_a_refused_start_leaves_the_unit_that_has_the_name(self):
        self.write()
        (self.units / "refuse").touch()
        for slow, state in ((0.4, "not started"), (8, "unknown")):
            with self.subTest(slow=slow):
                status, out = self.cancel_during_start(slow)
                self.assertEqual(status, 128 + signal.SIGTERM)
                self.assertTrue(self.running())
                self.assertFalse((self.units / "stopped").exists())
                self.assertIn(state, [item["state"] for item in self.records()])
                self.assertEqual("may be running" in out, state == "unknown")

    def test_a_replacement_unit_with_the_same_name_and_directory_is_neither_enrolled_nor_stopped(self):
        (self.units / "replaced-by").write_text("Ducklab Writer #1 launch 0123456789ab")
        self.assertIn("another launch", self.write(ok=False))
        self.assertTrue(self.running())
        self.assertFalse((self.units / "stopped").exists())
        self.assertEqual(self.run_it("agent-output", "list"), "")
        self.assertEqual([item["state"] for item in self.records()], ["ended"])

    def test_a_unit_that_cannot_be_checked_is_recorded_as_unknown(self):
        (self.units / "no-answer").touch()
        self.assertIn("may be running", self.write(ok=False))
        self.assertEqual([item["state"] for item in self.records()], ["unknown"])

    def test_the_baseline_cannot_be_edited_from_the_catalog(self):
        self.add_model()
        good = json.loads(self.catalog.read_text())
        enrolled = self.state / "projects" / PROJECT / "agent-output"
        enrolled.mkdir(parents=True)
        (enrolled / "old.json").write_text(json.dumps(dict(issue="#1", actor="Writer", transcript="x/y.jsonl")))
        sonnet = good["profiles"]["sonnet-high"]
        for name, bad in (("another baseline", dict(good, baseline=dict.fromkeys(("Writer", "Reviewer"), "sonnet-high"))),
                          ("redefined", dict(good, profiles=dict(good["profiles"], **{"claude-opus-medium": sonnet}))),
                          ("removed", dict(good, profiles={"sonnet-high": sonnet}))):
            with self.subTest(edit=name):
                self.catalog.write_text(json.dumps(bad))
                for issue in ("#1", "#2"):  # enrolled before pins existed, and new
                    self.assertIn("unusable", self.write(issue, ok=False))
        self.assertEqual(self.launches(), [])

    def test_new_deployed_defaults_do_not_move_the_baseline(self):
        self.add_model()
        self.run_it("profiles", "select", "Reviewer", "sonnet-high")
        text = self.launcher.read_text()
        defaults = f'CLAUDE_MODEL, CLAUDE_EFFORT = "{MODEL}", "medium"'
        self.assertIn(defaults, text)
        self.launcher.write_text(text.replace(defaults, 'CLAUDE_MODEL, CLAUDE_EFFORT = "claude-sonnet-5-6", "high"'))
        self.run_it("profiles", "restore", "0")
        self.write()
        self.assertEqual(self.launched(), (MODEL, "medium", MODEL, "medium"))
        command = self.launches()[0]["command"]
        self.assertEqual(json.loads(command[command.index("--settings") + 1])["env"]["CLAUDE_CODE_SUBAGENT_MODEL"], MODEL,
                         "subagents must outrank the new defaults too")

    def refused_cleanly(self, reason, *args):
        text = self.run_it(*args, ok=False)
        self.assertIn(reason, text)
        self.assertNotIn("Traceback", text)

    def test_an_unclear_catalog_is_refused_before_anything_changes(self):
        good = json.loads(self.catalog.read_text())
        opus = good["profiles"]["claude-opus-medium"]

        def profile(**fields):
            return dict(good, profiles=dict(good["profiles"], other=dict(opus, **fields)))

        def models(value):
            return dict(good, models=value)
        cases = {"unknown schema": dict(good, schema="ducklab.role-profiles.v9"),
                 "no schema": {key: value for key, value in good.items() if key != "schema"},
                 "extra section": dict(good, fallback="other"), "not an object": [good],
                 "permission_mode": profile(permission_mode="bypassPermissions"), "context": profile(context="1m"),
                 "missing effort": dict(good, profiles=dict(good["profiles"], other=dict(provider="claude", model=MODEL))),
                 "numeric model": profile(model=5), "list provider": profile(provider=["claude"]),
                 "list effort": profile(effort=["medium"]), "null effort": profile(effort=None),
                 "flag as model": profile(model="--model"), "profile not an object": dict(
                     good, profiles=dict(good["profiles"], other="opus")), "profiles list": dict(good, profiles=[]),
                 "models list": models([]), "model list": models(dict(claude=[MODEL])),
                 "efforts string": models(dict(claude={MODEL: "medium"})), "no efforts": models(dict(claude={MODEL: []})),
                 "numeric effort": models(dict(claude={MODEL: ["medium", 1]})),
                 "repeated effort": models(dict(claude={MODEL: ["medium", "medium"]}))}
        cases = {name: json.dumps(value) for name, value in cases.items()}
        text = json.dumps(good)
        cases["repeated key"] = text[:-1] + ', "profiles": ' + json.dumps(good["profiles"]) + "}"
        cases["nested too deeply"] = "[" * 200000
        commands = (("profiles",), ("profiles", "select", "Writer", "claude-opus-medium"), ("profiles", "restore", "0"),
                    ("dispatch", "#1", "Writer", str(self.fixture.worktree), str(self.brief)))
        jobs = []
        for name, bad in cases.items():
            self.catalog.write_text(bad)
            with self.subTest(case=name), ThreadPoolExecutor() as pool:
                jobs = [pool.submit(self.refused_cleanly, "unusable", *command) for command in commands]
                for job in jobs:
                    job.result()
        self.assertEqual(self.launches(), [])
        self.assertFalse((self.state / "role-profiles.json").exists())
        self.assertFalse((self.state / "projects" / PROJECT / "role-profiles/#1.json").exists())

    def test_unclear_saved_state_is_refused_before_anything_changes(self):
        self.add_model()
        self.run_it("profiles", "select", "Writer", "sonnet-high")
        self.write()
        self.stop()
        project = self.state / "projects" / PROJECT
        store, pin = self.state / "role-profiles.json", project / "role-profiles/#1.json"
        dispatch = ("dispatch", "#1", "Writer", str(self.fixture.worktree), str(self.brief))
        fresh = ("dispatch", "#9", *dispatch[2:])

        def variants(good, *parts):
            """GOOD with each field of the object at PARTS dropped or mistyped, and one added."""
            yield dict(good, schema="other")
            for value in ("dropped", 5, True, None, [], "added"):
                target = json.loads(json.dumps(good))
                place = target
                for part in parts:
                    place = place[part]
                for name in list(place):
                    changed = json.loads(json.dumps(target))
                    inner = changed
                    for part in parts:
                        inner = inner[part]
                    if value == "dropped":
                        del inner[name]
                    elif value == "added":
                        inner["context"] = "1m"
                    elif isinstance(inner[name], (int, float)) and value == 5:
                        inner[name] = "5"
                    else:
                        inner[name] = value
                    yield changed

        for path, places, commands in (
                (store, ((), ("revisions", 1), ("revisions", 1, "roles"), ("revisions", 1, "roles", "Writer"),
                         ("revisions", 0, "roles", "Writer")), (("profiles", "restore", "0"), fresh)),
                (pin, ((), ("roles",), ("roles", "Reviewer")), (("profiles", "show", "#1"), dispatch))):
            good = path.read_text()
            bad = {json.dumps(item) for place in places for item in variants(json.loads(good), *place)} - {good}
            for text in sorted(bad):
                path.write_text(text)
                with self.subTest(file=path.name, text=text), ThreadPoolExecutor() as pool:
                    for job in [pool.submit(self.refused_cleanly, "damaged", *command) for command in commands]:
                        job.result()
                    self.assertEqual(path.read_text(), text)
            path.write_text(good)
        for folder, command in (("agent-output", fresh), ("launches", dispatch)):
            for text in ("{", "[]", "{}", '{"issue": 5, "role": "Writer", "worktree": "/x"}'):
                (project / folder / "bad.json").write_text(text)
                with self.subTest(folder=folder, text=text):
                    self.refused_cleanly("damaged", *command)
            (project / folder / "bad.json").unlink()
        self.assertEqual(len(self.launches()), 1)
        self.write()

    def test_a_failed_enrollment_stops_the_unit(self):
        (self.launcher.parent / "ducklab-agent-output").unlink()
        self.write(ok=False)
        self.assertEqual((self.units / "stopped").read_text(), "ducklab-writer-1\n")

    def test_a_refused_unit_name_never_stops_the_unit_that_has_it(self):
        self.write()
        (self.units / "refuse").touch()
        self.write(ok=False)
        self.assertFalse((self.units / "stopped").exists())
        self.assertEqual(sorted(item["state"] for item in self.records()), ["enrolled", "not started"])

    def test_a_launch_that_cannot_be_recorded_does_not_start(self):
        self.run_it("profiles", "select", "Writer", "claude-opus-medium")
        (self.state / "projects" / PROJECT / "launches").write_text("in the way")
        self.write(ok=False)
        self.assertEqual(self.launches(), [])

    def test_a_reviewer_needs_its_own_clean_detached_worktree_and_an_exact_packet(self):
        self.write()
        brief, review = self.packet(), self.worktree("review")

        def refuse(worktree, brief, reason):
            self.assertIn(reason, self.run_it("dispatch", "#1", "Reviewer", str(worktree), str(brief), ok=False))
        refuse(self.fixture.worktree, brief, "its own worktree")
        refuse(self.fixture.repo, brief, "linked")
        refuse(self.fixture.other, brief, "linked")
        refuse(review, self.brief, "review packet")
        (brief.parent / "writer.md").touch()
        refuse(review, brief, "review packet")
        (brief.parent / "writer.md").unlink()
        (review / "edit").touch()
        refuse(review, brief, "clean")
        (review / "edit").unlink()
        git("switch", "-q", "-c", "review", cwd=review)
        refuse(review, brief, "detached")
        self.assertEqual(len(self.launches()), 1)
        git("switch", "-q", "--detach", cwd=review)
        self.run_it("dispatch", "#1", "Reviewer", str(review), str(brief))
        self.assertEqual(self.launches()[-1]["options"]["--unit"], ["ducklab-reviewer-1"])


if __name__ == "__main__":
    unittest.main()
