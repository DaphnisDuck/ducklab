"""Black-box tests for Agent Output agent and role filters: synthetic enrollments, pilot data and preferences only."""

import json
import os
from pathlib import Path
import pty
import select
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HELPER = Path(__file__).resolve().parent.parent / "bin" / "ducklab-agent-output"
LAUNCHER = Path(__file__).resolve().parent.parent / "bin" / "ducklab-project"
PROJECT = "ducklab"
SCOTTY = "00000000-0000-4000-8000-00000000000a"
GDAWG = "00000000-0000-4000-8000-00000000000b"
WRITER = "0123abcd-0000-4000-8000-000000000001"
REVIEWER = "4567cdef-0000-4000-8000-000000000002"
LEGACY = "89ab0123-0000-4000-8000-000000000003"
OTHER_WRITER = "cdef4567-0000-4000-8000-000000000004"
# The second canonical project's own private conversations.
LEAD = "11111111-0000-4000-8000-00000000000a"
ADVISOR = "11111111-0000-4000-8000-00000000000b"


class Fixture:
    """A throwaway HOME with a ducklab checkout, enrolled Claude sessions and a pilot binding."""

    def __init__(self):
        self.home = Path(tempfile.mkdtemp(prefix="ducklab-filter-test-")).resolve()
        for name in (PROJECT, "other"):
            (self.home / name).mkdir()
            subprocess.run(["git", "init", "-q", str(self.home / name)], check=True)
        self.transcripts = self.home / ".claude/projects" / f"-{PROJECT}"
        self.transcripts.mkdir(parents=True)
        self.data = self.home / ".local/state/ducklab/projects" / PROJECT
        self.pilot = self.data / "pilot"
        self.pilot.mkdir(parents=True, mode=0o700)
        self.preferences = self.data / "preferences.json"
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith(("HERDR_", "GIT_", "DUCKLAB_"))}
        self.env.update(HOME=str(self.home), TERM="xterm")
        (self.pilot / "binding.json").write_text(json.dumps(dict(
            schema="ducklab.pilot-binding.v1", project=PROJECT, issue="9-11",
            threads={"Scotty": SCOTTY, "G-Dawg": GDAWG})))
        self.clock = 0

    def cleanup(self):
        shutil.rmtree(self.home, ignore_errors=True)

    def say(self, session, text, project=PROJECT):
        self.clock += 1
        row = dict(type="assistant", timestamp=f"2026-01-01T17:{self.clock // 60:02d}:{self.clock % 60:02d}.000Z",
                   cwd=str(self.home / project), message=dict(role="assistant", content=[dict(type="text", text=text)]))
        with (self.transcripts / f"{session}.jsonl").open("a") as file:
            file.write(json.dumps(row) + "\n")

    def enroll(self, session, actor, text, project=PROJECT):
        self.say(session, text, project)
        self.run("enroll", "9-11", actor, session, project=project)

    def bind_other(self):
        """The coordinator provisions the second project's own private binding (distinct conversations)."""
        pilot = self.home / ".local/state/ducklab/projects/other/pilot"
        pilot.mkdir(parents=True, mode=0o700, exist_ok=True)
        (pilot / "binding.json").write_text(json.dumps(dict(
            schema="ducklab.pilot-binding.v1", project="other", issue="42", threads={"Lead": LEAD, "Advisor": ADVISOR})))

    def deliver(self, *items, project=PROJECT):
        pilot = self.home / ".local/state/ducklab/projects" / project / "pilot"
        snapshot = dict(schema="ducklab.pilot-snapshot.v1", project=project, captured_at="2026-01-01T18:30:00Z",
                        items=[dict(thread=thread, turn=f"t{index}", item=f"i{index}", type="agentMessage",
                                    status="completed", completed_at=f"2026-01-01T18:{index:02d}:00Z", text=text)
                               for index, (thread, text) in enumerate(items, 1)])
        staged = pilot / ".snapshot.incoming"
        staged.write_text(json.dumps(snapshot))
        staged.replace(pilot / "snapshot.json")

    def run(self, *args, check=True, project=PROJECT):
        result = subprocess.run([sys.executable, str(HELPER), "--project", project, *args], env=self.env,
                                capture_output=True, text=True, timeout=60)
        if check and result.returncode:
            raise AssertionError(result.stdout + result.stderr)
        return result

    def mixed(self):
        """Claude Writer and Reviewer, a legacy custom actor, and Scotty and G-Dawg pilot threads.

        Each message names a different agent or role than its own, so text can never decide a filter.
        """
        self.enroll(WRITER, "Writer-Viewer", "writer says Reviewer Scotty")
        self.enroll(REVIEWER, "Claude-Reviewer-r2", "reviewer says Writer G-Dawg")
        self.enroll(LEGACY, "claude-a", "legacy says Writer Coordinator")
        self.deliver((SCOTTY, "scotty says Advisor Claude"), (GDAWG, "gdawg says Coordinator Writer"))


class Follow:
    """`follow` with a non-terminal stdout."""

    def __init__(self, fixture, *args):
        self.process = subprocess.Popen([sys.executable, str(HELPER), "--project", PROJECT, "follow", *args],
                                        env=fixture.env, stdin=subprocess.DEVNULL,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        os.set_blocking(self.process.stdout.fileno(), False)
        self.output = b""

    def settle(self, seconds=2.4):
        time.sleep(seconds)
        self.output += self.process.stdout.read() or b""
        return self.output.decode(errors="replace")

    def until(self, needle, timeout=15):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            select.select([self.process.stdout], [], [], 0.2)
            self.output += self.process.stdout.read() or b""
            if needle in self.output.decode(errors="replace"):
                return self.output.decode(errors="replace")
        raise AssertionError(f"{needle!r} not seen: {self.output.decode(errors='replace')[-2000:]}")

    def stop(self):
        self.process.kill()
        self.process.wait()
        self.process.stdout.close()
        self.process.stderr.close()


SPEAKERS = ("writer says", "reviewer says", "legacy says", "scotty says", "gdawg says")


class CommandLineFilterTest(unittest.TestCase):
    def setUp(self):
        self.fixture = Fixture()
        self.addCleanup(self.fixture.cleanup)
        self.fixture.mixed()

    def follow(self, *args):
        follow = Follow(self.fixture, *args)
        self.addCleanup(follow.stop)
        return follow

    def shown(self, text):
        return {speaker for speaker in SPEAKERS if speaker in text}

    def test_unfiltered_follow_is_unchanged_and_shows_every_source(self):
        text = self.follow("--pilot").until("gdawg says")
        self.assertEqual(self.shown(self.follow("--pilot").settle()), set(SPEAKERS))
        self.assertNotIn("Filter", text)

    def test_union_within_a_dimension_and_intersection_across_dimensions(self):
        text = self.follow("--pilot", "--role", "writer", "--role", "Coordinator").settle()
        self.assertEqual(self.shown(text), {"writer says", "scotty says"})
        self.assertIn("Filter: agents all · roles Writer, Coordinator", text)
        text = self.follow("--pilot", "--agent", "Claude", "--agent", "G-Dawg", "--role", "Reviewer").settle()
        self.assertEqual(self.shown(text), {"reviewer says"})

    def test_custom_and_unknown_actor_labels_are_role_other(self):
        text = self.follow("--pilot", "--role", "Other").settle()
        self.assertEqual(self.shown(text), {"legacy says"})
        self.assertIn("9-11  claude-a [89ab0123]", text)

    def test_no_match_says_so_and_live_entries_that_match_still_arrive(self):
        follow = self.follow("--pilot", "--agent", "G-Dawg", "--role", "Writer")
        text = follow.until("No entries match")
        self.assertEqual(self.shown(text), set())
        self.fixture.say(WRITER, "writer live entry")
        follow.settle()
        self.assertNotIn("writer live entry", follow.settle())
        live = self.follow("--pilot", "--role", "Writer")
        live.until("writer says")
        self.fixture.say(WRITER, "second writer entry")
        live.until("second writer entry")

    def test_unknown_role_name_is_refused(self):
        result = self.fixture.run("follow", "--role", "Tester", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unknown role Tester", result.stderr)
        self.assertIn("Writer, Reviewer", result.stderr)

    def test_filters_never_reach_the_ledger_or_projection(self):
        self.follow("--pilot", "--agent", "Claude").settle()
        shown = self.fixture.run("pilot", "show").stdout
        self.assertIn("scotty says", shown)
        self.assertIn("gdawg says", shown)
        self.assertFalse(self.fixture.preferences.exists())


class Pane:
    """The normal Agent Output pane: plain `follow` on a terminal, as the installed launcher starts it."""

    def __init__(self, test, fixture, project=PROJECT, *args, argv=None, env=None):
        argv = argv or [sys.executable, str(HELPER), "--project", project, "follow", *args]
        pid, fd = pty.fork()
        if pid == 0:
            os.execve(argv[0], argv, env or fixture.env)
        test.addCleanup(self.close)
        self.pid, self.fd, self.screen = pid, fd, b""

    def close(self):
        if self.pid:
            os.kill(self.pid, 9)
            os.waitpid(self.pid, 0)
            os.close(self.fd)
            self.pid = None

    def read(self, seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if select.select([self.fd], [], [], 0.1)[0]:
                try:
                    self.screen += os.read(self.fd, 65536)
                except OSError:
                    break
        return self.text

    @property
    def text(self):
        return self.screen.decode(errors="replace").replace("\r\n", "\n")

    def until(self, needle, timeout=15, after=0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if needle in self.text[after:]:
                return self.text[after:]
            self.read(0.2)
        raise AssertionError(f"{needle!r} not seen:\n{self.text[-3000:]}")

    def press(self, keys):
        os.write(self.fd, keys)

    def mark(self):
        return len(self.text)

    def answer(self, prompt, keys):
        """Press KEYS, wait for the chooser, answer it, and return the redrawn view once it settles."""
        start = self.mark()
        self.press(keys)
        self.until("Enter keeps", after=start)
        start = self.mark()
        self.press(prompt)
        self.until("Central time", after=start)
        self.read(1.5)
        return self.text[start:]


class PaneFilterTest(unittest.TestCase):
    def setUp(self):
        self.fixture = Fixture()
        self.addCleanup(self.fixture.cleanup)
        self.fixture.mixed()
        stub = self.fixture.home / "stub-bin"
        stub.mkdir()
        self.paged = self.fixture.home / "paged.txt"
        (stub / "less").write_text(f"#!/bin/sh\ncat > '{self.paged}.tmp' && mv '{self.paged}.tmp' '{self.paged}'\n")
        (stub / "less").chmod(0o755)
        self.fixture.env["PATH"] = f"{stub}:{self.fixture.env['PATH']}"

    def pane(self, *args, project=PROJECT):
        return Pane(self, self.fixture, project, *args)

    def shown(self, text):
        return {speaker for speaker in SPEAKERS if speaker in text}

    def test_pane_starts_unfiltered_with_key_help_and_saves_nothing(self):
        pane = self.pane()
        text = pane.until("legacy says")
        self.assertIn("a agents · r roles · c clear filters · p pilot threads on/off", text)
        self.assertNotIn("Filter:", pane.read(1.5))
        self.assertEqual(self.shown(text), {"writer says", "reviewer says", "legacy says"})
        self.assertFalse(self.fixture.preferences.exists())

    def test_role_choice_persists_for_the_project_and_clear_restores_everything(self):
        self.fixture.preferences.parent.mkdir(parents=True, exist_ok=True)
        self.fixture.preferences.write_text(json.dumps({"reports": {"sort": "newest"}}))
        self.fixture.preferences.chmod(0o600)
        pane = self.pane()
        pane.until("legacy says")
        text = pane.answer(b"2 7\n", b"r")
        self.assertIn("Filter: agents all · roles Reviewer, Other", text)
        self.assertEqual(self.shown(text), {"reviewer says", "legacy says"})
        start = pane.mark()
        self.fixture.say(WRITER, "writer live entry")
        self.fixture.say(REVIEWER, "reviewer live entry")
        self.assertNotIn("writer live entry", pane.until("reviewer live entry", after=start))
        saved = json.loads(self.fixture.preferences.read_text())
        self.assertEqual(saved["reports"], {"sort": "newest"})
        self.assertEqual(saved["agent_output"], dict(agents=[], roles=["Reviewer", "Other"], pilot=False))
        self.assertEqual(self.fixture.preferences.stat().st_mode & 0o777, 0o600)
        pane.close()

        reopened = self.pane()
        text = reopened.until("reviewer live entry")
        self.assertIn("Filter: agents all · roles Reviewer, Other", text)
        self.assertEqual(self.shown(text), {"reviewer says", "legacy says"})
        other = self.pane(project="other")
        self.assertNotIn("Filter:", other.until("other Agent Output"))

        start = reopened.mark()
        reopened.press(b"c")
        reopened.until("Central time", after=start)
        text = reopened.read(1.5)[start:]
        self.assertNotIn("Filter:", text)
        self.assertEqual(self.shown(text), {"writer says", "reviewer says", "legacy says"})
        self.assertEqual(json.loads(self.fixture.preferences.read_text())["agent_output"]["roles"], [])

    def test_pilot_toggle_and_agent_choice_persist_and_history_is_filtered(self):
        pane = self.pane()
        pane.until("legacy says")
        start = pane.mark()
        pane.press(b"p")
        text = pane.until("gdawg says", after=start)
        self.assertIn("enrolled sessions + pilot threads", text)
        text = pane.answer(b"3\n", b"a")  # Claude, G-Dawg, Scotty
        self.assertIn("Filter: agents Scotty · roles all", text)
        self.assertEqual(self.shown(text), {"scotty says"})
        pane.close()

        reopened = self.pane()
        text = reopened.until("scotty says")
        self.assertIn("+ pilot threads", text)
        self.assertEqual(self.shown(reopened.read(1.5)), {"scotty says"})
        reopened.press(b"h")
        deadline = time.monotonic() + 15
        while not self.paged.exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        paged = self.paged.read_text()
        self.assertIn("agents Scotty · roles all", paged)
        self.assertEqual(self.shown(paged), {"scotty says"})
        # The ledger is untouched by presentation: every record is still retained.
        shown = self.fixture.run("pilot", "show").stdout
        self.assertEqual(self.shown(shown), {"scotty says", "gdawg says"})

    def test_installed_agent_output_tab_keeps_its_view_across_restarts(self):
        """The launcher's own Agent Output tab (Herdr default shell, DUCKLAB_VIEW) runs the same pane."""
        bin_dir = self.fixture.home / ".local/bin"
        bin_dir.mkdir(parents=True)
        (bin_dir / "ducklab-agent-output").symlink_to(HELPER)
        env = dict(self.fixture.env, HERDR_ENV="1", DUCKLAB_VIEW="Agent Output",
                   HERDR_CONFIG_PATH=str(self.fixture.data / "herdr.toml"))

        def tab():
            return Pane(self, self.fixture, argv=[str(LAUNCHER)], env=env)
        pane = tab()
        text = pane.until("legacy says")
        self.assertIn("p pilot threads on/off", text)
        start = pane.mark()
        pane.press(b"p")
        pane.until("gdawg says", after=start)
        text = pane.answer(b"3\n", b"r")  # Coordinator
        self.assertEqual(self.shown(text), {"scotty says"})
        pane.close()
        reopened = tab()
        text = reopened.until("scotty says")
        self.assertIn("Filter: agents all · roles Coordinator", text)
        self.assertEqual(self.shown(reopened.read(1.5)), {"scotty says"})

    def test_second_bound_project_tab_keeps_its_own_pilot_view(self):
        """The launcher's Agent Output tab for another bound project: its own opt-in, view and threads only."""
        self.fixture.enroll(OTHER_WRITER, "Writer", "other writer says", project="other")
        self.fixture.bind_other()
        self.fixture.deliver((LEAD, "lead says"), (ADVISOR, "advisor says"), project="other")
        bin_dir = self.fixture.home / ".local/bin"
        bin_dir.mkdir(parents=True)
        (bin_dir / "ducklab-agent-output").symlink_to(HELPER)
        data = self.fixture.home / ".local/state/ducklab/projects/other"
        env = dict(self.fixture.env, HERDR_ENV="1", DUCKLAB_VIEW="Agent Output",
                   HERDR_CONFIG_PATH=str(data / "herdr.toml"))

        def tab():
            return Pane(self, self.fixture, argv=[str(LAUNCHER)], env=env)
        pane = tab()
        text = pane.until("other writer says")
        self.assertIn("other Agent Output · Central time · enrolled sessions\n", text)
        self.assertIn("p pilot threads on/off", text)
        self.assertNotIn("lead says", pane.read(1.5))  # legacy Claude output only until the opt-in
        start = pane.mark()
        pane.press(b"p")
        text = pane.until("advisor says", after=start)
        self.assertIn("enrolled sessions + pilot threads", text)
        self.assertIn("42  Lead [codex 11111111]", text)
        text = pane.answer(b"3\n", b"a")  # Advisor, Claude, Lead
        self.assertIn("Filter: agents Lead · roles all", text)
        self.assertIn("lead says", text)
        self.assertNotIn("advisor says", text)
        pane.close()
        self.assertEqual(json.loads((data / "preferences.json").read_text())["agent_output"],
                         dict(agents=["Lead"], roles=[], pilot=True))

        reopened = tab()
        text = reopened.until("lead says")
        text = reopened.read(1.5)
        self.assertIn("+ pilot threads", text)
        self.assertIn("Filter: agents Lead · roles all", text)
        for elsewhere in SPEAKERS + ("advisor says",):
            self.assertNotIn(elsewhere, text)
        # Ducklab's own pane is untouched: no saved view, its pilot off, its own sessions only.
        ducklab = self.pane()
        text = ducklab.until("legacy says")
        text = ducklab.read(1.5)
        self.assertIn("ducklab Agent Output · Central time · enrolled sessions\n", text)
        for elsewhere in ("lead says", "advisor says", "other writer says", "scotty says"):
            self.assertNotIn(elsewhere, text)
        self.assertFalse(self.fixture.preferences.exists())

    def test_unbound_project_stays_off_even_with_a_copied_preference(self):
        self.fixture.enroll(OTHER_WRITER, "Writer", "other writer says", project="other")
        data = self.fixture.home / ".local/state/ducklab/projects/other"
        pane = self.pane(project="other")
        text = pane.until("other writer says")
        self.assertNotIn("p pilot", text)
        start = pane.mark()
        pane.press(b"p")
        self.fixture.say(OTHER_WRITER, "after p", project="other")
        text = pane.until("after p", after=start)
        self.assertNotIn("pilot threads", text)
        pane.close()
        self.assertFalse((data / "pilot").exists())
        self.assertFalse((data / "preferences.json").exists())

        # Ducklab's saved view, pilot opt-in included, copied into the unbound project opens nothing there.
        (data / "preferences.json").write_text(json.dumps({"agent_output": dict(agents=[], roles=[], pilot=True)}))
        (data / "preferences.json").chmod(0o600)
        pane = self.pane(project="other")
        text = pane.until("other writer says")
        text = pane.read(1.5)
        self.assertIn("other Agent Output · Central time · enrolled sessions\n", text)
        self.assertIn("Pilot threads unavailable: no pilot binding", text)
        for elsewhere in ("reviewer says", "legacy says", "scotty says", "gdawg says", "+ pilot threads"):
            self.assertNotIn(elsewhere, text)
        self.assertIn("p pilot threads on/off", text)  # so the copied opt-in can be turned off
        start = pane.mark()
        pane.press(b"p")
        pane.until("Central time", after=start)
        self.assertFalse(json.loads((data / "preferences.json").read_text())["agent_output"]["pilot"])
        self.assertFalse((data / "pilot").exists())

    def test_one_off_filtered_pane_without_pilot_never_reads_pilot_state(self):
        """A one-off run needs --pilot to show pilot threads; p is the normal pane's control only."""
        def stored():
            return {path.relative_to(self.fixture.pilot): path.read_bytes()
                    for path in sorted(self.fixture.pilot.rglob("*")) if path.is_file()}
        before = stored()
        pane = self.pane("--role", "Writer", "--role", "Coordinator")  # Scotty would match if shown
        text = pane.until("writer says")
        self.assertIn("a agents · r roles · c clear filters", text)
        self.assertNotIn("p pilot", text)
        start = pane.mark()
        pane.press(b"p")
        self.fixture.say(WRITER, "writer after p")
        pane.until("writer after p", after=start)
        text = pane.read(2.0)[start:]
        self.assertNotIn("scotty says", text)
        self.assertNotIn("pilot threads", text)
        self.assertEqual(stored(), before)
        self.assertFalse(self.fixture.preferences.exists())

    def test_empty_match_is_explained_in_the_pane(self):
        pane = self.pane()
        pane.until("legacy says")
        text = pane.answer(b"4\n", b"r")  # Advisor, with the pilot off
        self.assertIn("No entries match the filter yet · c clears it", text)
        self.assertEqual(self.shown(text), set())

    def test_unreadable_preferences_are_never_rewritten(self):
        self.fixture.preferences.parent.mkdir(parents=True, exist_ok=True)
        self.fixture.preferences.write_text("{not json")
        self.fixture.preferences.chmod(0o600)
        pane = self.pane()
        text = pane.until("legacy says")
        self.assertIn("preferences.json is not valid JSON; using the unfiltered view, and changes are not saved", text)
        text = pane.answer(b"1\n", b"r")
        self.assertEqual(self.shown(text), {"writer says"})
        self.assertIn("(this session only)", text)
        self.assertEqual(self.fixture.preferences.read_text(), "{not json")

        target = self.fixture.home / "elsewhere.json"
        target.write_text("{}")
        self.fixture.preferences.unlink()
        self.fixture.preferences.symlink_to(target)
        pane = self.pane()
        text = pane.until("legacy says")
        self.assertIn("symbolic link", text)
        pane.answer(b"1\n", b"r")
        self.assertEqual(target.read_text(), "{}")

    def test_invalid_saved_view_is_replaced_and_other_sections_kept(self):
        self.fixture.preferences.parent.mkdir(parents=True, exist_ok=True)
        self.fixture.preferences.write_text(json.dumps({"agent_output": {"roles": ["Tester"]}, "keep": 1}))
        self.fixture.preferences.chmod(0o600)
        pane = self.pane()
        text = pane.until("legacy says")
        self.assertIn("the saved agent_output view is invalid; using the unfiltered view", text)
        self.assertEqual(self.shown(text), {"writer says", "reviewer says", "legacy says"})
        pane.answer(b"1\n", b"r")
        saved = json.loads(self.fixture.preferences.read_text())
        self.assertEqual(saved["keep"], 1)
        self.assertEqual(saved["agent_output"]["roles"], ["Writer"])

    def test_saved_pilot_with_a_broken_binding_keeps_the_pane_running(self):
        self.fixture.preferences.parent.mkdir(parents=True, exist_ok=True)
        self.fixture.preferences.write_text(json.dumps({"agent_output": {"pilot": True}}))
        self.fixture.preferences.chmod(0o600)
        (self.fixture.pilot / "binding.json").write_text("{}")
        pane = self.pane()
        text = pane.until("legacy says")
        self.assertIn("Pilot threads unavailable", text)
        self.assertIn("enrolled sessions\n", text)
        start = pane.mark()
        self.fixture.say(WRITER, "still following")
        pane.until("still following", after=start)
        pane.answer(b"1\n", b"r")
        saved = json.loads(self.fixture.preferences.read_text())["agent_output"]
        self.assertEqual(saved, dict(agents=[], roles=["Writer"], pilot=True))

    def test_p_turns_off_a_saved_pilot_opt_in_whose_binding_is_broken(self):
        """Rollback from the normal pane works even when the pilot could not open."""
        self.fixture.preferences.parent.mkdir(parents=True, exist_ok=True)
        self.fixture.preferences.write_text(json.dumps({"agent_output": {"pilot": True}, "keep": 1}))
        self.fixture.preferences.chmod(0o600)
        (self.fixture.pilot / "binding.json").write_text("{}")
        stored = {path.name: path.read_bytes() for path in self.fixture.pilot.iterdir()}
        pane = self.pane()
        pane.until("Pilot threads unavailable")
        pane.until("legacy says")
        start = pane.mark()
        pane.press(b"p")
        pane.until("Central time", after=start)
        saved = json.loads(self.fixture.preferences.read_text())
        self.assertEqual(saved["agent_output"], dict(agents=[], roles=[], pilot=False))
        self.assertEqual(saved["keep"], 1)
        self.assertEqual({path.name: path.read_bytes() for path in self.fixture.pilot.iterdir()}, stored)
        pane.close()

        reopened = self.pane()
        reopened.until("legacy says")
        text = reopened.read(1.5)
        self.assertIn("Central time · enrolled sessions\n", text)
        self.assertNotIn("Pilot threads unavailable", text)


if __name__ == "__main__":
    unittest.main()
