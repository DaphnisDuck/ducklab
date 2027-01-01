"""Black-box tests: Antigravity through the real dispatch, guard, observer, enrollment and Agent Output.

Only the agent is synthetic. The shipped launcher has no command for a real one; a copied launcher is given this
file's replay instead, in a throwaway HOME with the fake systemd of test_role_profiles. agy is never run.
"""

import fcntl
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time

from test_agent_output import Follow
from test_antigravity_stream import ID, OTHER, PRELUDE
from test_project_log import LAUNCHER, PROJECT, git
from test_role_profiles import BIN, DispatchCase

AGENT = PRELUDE + r'''
import pathlib
units = pathlib.Path(os.environ["UNITS"])
model, effort, resumed = sys.argv[1:]
with (units / "workloads").open("a") as file:
    file.write(json.dumps([os.getpid(), model, effort, resumed]) + "\n")
def begin(id=ID, **fields):
    init(resumed or id, **dict(dict(model=model), **fields))
    step(0, "DONE", "user_input", id=resumed or id, text="SECRET-prompt")
    step(1, "ACTIVE", id=resumed or id, text_delta="SECRET")
def finish(id=ID):
    while not (units / "finish").exists():
        time.sleep(0.02)
    step(1, "DONE", id=resumed or id); result(id=resumed or id)
exec((units / "turn").read_text())
'''
LOCK = "antigravity-claims/lock"
# The only way in: the shipped launcher offers no option, variable or file for this.
SEAM = 'PROVIDERS = {"claude": Claude}'
SYNTHETIC = '''class Synthetic(Antigravity):
    def workload(self):
        return [%r, "-B", %r, self.settings["model"], self.settings["effort"], self.continues or ""]


PROVIDERS = {"claude": Claude, "antigravity": Synthetic}'''


class AntigravityDispatchTest(DispatchCase):
    def setUp(self):
        super().setUp()
        tools = self.launcher.parent
        shutil.copy(BIN / "ducklab-antigravity-stream", tools)
        agent = self.fixture.root / "agent.py"
        agent.write_text(AGENT)
        shared = self.fixture.root / "maintenance"
        shared.mkdir()
        self.lock = (shared / "launch.lock").open("w")
        self.addCleanup(self.lock.close)
        text = LAUNCHER.read_text()
        self.assertEqual(text.count(SEAM), 1)
        self.launcher.write_text(text.replace(SEAM, SYNTHETIC % (sys.executable, str(agent)))
                                 .replace('"/var/lib/ducklab-maintenance"', f'"{shared}"')
                                 .replace("ENROLL_SECONDS = 60", "ENROLL_SECONDS = 5"))
        self.turn("begin(); finish()")
        self.add_model("synthetic-one", "low", "agy-one", "antigravity")
        self.add_model("synthetic-two", "high", "agy-two", "antigravity")

    def turn(self, body):
        (self.units / "turn").write_text(body)
        (self.units / "finish").unlink(missing_ok=True)

    def stop(self):
        """End every unit as systemd would, and prove that no synthetic agent outlives its own."""
        for unit in self.units.glob("*.pid"):
            subprocess.run([str(self.launcher.parent / "systemctl"), "--user", "stop", unit.stem], env=self.fixture.env)
        for pid, *_ in self.workloads():
            self.assertFalse(Path(f"/proc/{pid}").exists(), "a synthetic agent was left running")

    def workloads(self):
        path = self.units / "workloads"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def finish(self, unit="ducklab-writer-1"):
        (self.units / "finish").touch()
        self.until(lambda: not self.running(unit))

    def until(self, condition):
        deadline = time.monotonic() + 15
        while not condition():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.02)

    def guarded(self):
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(self.lock, fcntl.LOCK_UN)
        return False

    def follow(self):
        follow = Follow(self.fixture)
        self.addCleanup(follow.stop)
        return follow

    def test_a_guarded_turn_is_enrolled_and_visible_while_it_runs_and_replayed_on_reconnect(self):
        self.run_it("profiles", "select", "Writer", "agy-one")
        before = self.follow()
        before.until("Agent Output")
        said = self.write()
        self.assertIn(f"agy-one (antigravity · synthetic-one · low) · session {ID}", said)
        (pid, *settings), = self.workloads()
        self.assertEqual(settings, ["synthetic-one", "low", ""])
        live = before.until("step 1 · agent_response · active")
        self.assertTrue(Path(f"/proc/{pid}").exists(), "seen during the turn")
        self.assertIn(f"#1  Writer [{ID[:8]}]", live)
        self.assertIn("model synthetic-one · effort low requested, not reported", live)
        self.assertIn("#1  Writer", self.run_it("agent-output", "list"))
        self.assertTrue(self.guarded())
        self.finish()
        before.until("completed")
        self.assertFalse(self.guarded())
        again = self.follow().until("completed")
        self.assertIn("step 1 · agent_response · active", again)
        record, = self.records()
        self.assertEqual((record["state"], record["session"]), ("enrolled", ID))
        kept = "".join(path.read_text() for path in self.state.rglob("*.json*") if path.is_file())
        self.assertNotIn("SECRET", said + before.text + again + kept)

    def review(self, issue="#1", name="review", *extra, ok=True):
        return self.run_it("dispatch", issue, "Reviewer", str(self.worktree(name)), str(self.packet(name)), *extra, ok=ok)

    def resume(self, session=ID, issue="#1", ok=True):
        return self.run_it("dispatch", issue, "Writer", str(self.fixture.worktree), str(self.brief),
                           "--continue", session, ok=ok)

    def enrolled(self):
        return self.run_it("agent-output", "list").splitlines()

    def test_a_correction_continues_only_the_writer_conversation_it_names(self):
        self.run_it("profiles", "select", "Writer", "agy-one")
        self.write()
        self.finish()
        self.turn("begin(); finish()")
        self.assertIn(f"session {ID}", self.resume())
        self.assertEqual(self.workloads()[-1][1:], ["synthetic-one", "low", ID])
        self.finish()
        self.assertEqual(self.enrolled(), [f"{ID[:8]}  #1  Writer"])
        self.assertEqual(self.run_it("agent-output", "show", ID).count("completed"), 2, "both turns, one session")
        self.turn(f"resumed = ''; begin({OTHER!r}); finish()")  # the provider opens another conversation instead
        self.assertIn("not the conversation to continue", self.resume(ok=False))
        self.assertEqual(self.enrolled(), [f"{ID[:8]}  #1  Writer"])

    def test_a_continuation_that_is_not_exactly_the_named_writers_own_starts_nothing(self):
        for role in ("Writer", "Reviewer"):
            self.run_it("profiles", "select", role, "agy-one")
        self.write()
        self.finish()
        self.turn(f"begin({OTHER!r}); finish()")
        self.review()
        self.finish("ducklab-reviewer-1")
        started = len(self.launches())
        self.assertIn("always start fresh", self.review("#1", "again", "--continue", OTHER, ok=False))
        for session, issue in ((OTHER, "#1"), (ID, "#2"), (ID[:8], "#1"), ("latest", "#1"),
                               ("0123abcd-0000-4000-8000-000000000009", "#1")):
            with self.subTest(session=session, issue=issue):
                self.assertIn("can't be continued", self.resume(session, issue, ok=False))
        other = self.worktree("elsewhere")
        self.assertIn("can't be continued", self.run_it("dispatch", "#1", "Writer", str(other), str(self.brief), "--continue", ID,
                                              ok=False))
        self.assertEqual(len(self.launches()), started)
        self.assertIn("no pinned profiles", self.run_it("profiles", "show", "#2", ok=False), "a refusal pins nothing")
        self.run_it("profiles", "restore", "0")
        self.write("#3")
        claude, = (item["session"] for item in self.records() if item["issue"] == "#3")
        self.assertIn("can't continue a Claude session", self.resume(claude, "#3", ok=False))
        self.assertEqual(len(self.launches()), started + 1)

    def test_a_native_identity_seen_in_another_launch_is_refused(self):
        for role in ("Writer", "Reviewer"):
            self.run_it("profiles", "select", role, "agy-one")
        self.write()
        self.assertIn("already belongs to another launch", self.reviewed_as(ID), "not the Writer's conversation")
        self.turn(f"init({OTHER!r}, model=model); raw(b'SECRET\\n'); time.sleep(30)")
        self.write("#2", ok=False)  # never enrolled, but its identity was used
        self.assertIn("already belongs to another launch", self.reviewed_as(OTHER))
        self.assertEqual(self.enrolled(), [f"{ID[:8]}  #1  Writer"])
        self.assertTrue(self.running(), "the first launch is left alone")

    def reviewed_as(self, session):
        self.turn(f"begin({session!r}); finish()")
        text = self.review("#1", f"review-{session[-1]}", ok=False)
        self.assertFalse(self.running("ducklab-reviewer-1"))
        return text

    def test_the_shipped_launcher_refuses_before_anything_starts_whatever_was_chosen_or_pinned(self):
        self.run_it("profiles", "select", "Writer", "agy-one")
        self.write()
        self.finish()
        started = len(self.launches()), len(self.records())
        shutil.copy(LAUNCHER, self.launcher)  # the same state, read by the launcher as shipped
        self.assertIn("UNSUPPORTED: provider antigravity can't be dispatched", self.run_it("profiles"))
        for command in (("profiles", "select", "Reviewer", "agy-two"),
                        ("dispatch", "#1", "Writer", str(self.fixture.worktree), str(self.brief)),
                        ("dispatch", "#1", "Writer", str(self.fixture.worktree), str(self.brief), "--continue", ID),
                        ("dispatch", "#2", "Writer", str(self.fixture.worktree), str(self.brief))):
            with self.subTest(command=command):
                self.assertIn("provider antigravity can't be dispatched", self.run_it(*command, ok=False))
        self.assertEqual((len(self.launches()), len(self.records()), len(self.workloads())), (*started, 1))
        self.assertIn("completed", self.run_it("agent-output", "show", ID), "what it did stays readable")
        self.run_it("profiles", "restore", "0")
        self.write("#2")
        self.assertEqual(self.launched()[0], "claude-opus-5-6")

    def test_the_providers_and_what_each_cannot_do_are_listed(self):
        shutil.copy(LAUNCHER, self.launcher)
        providers = self.run_it("profiles").partition("Providers\n")[2]
        self.assertRegex(providers, r"claude +dispatched")
        self.assertRegex(providers, r"codex +refused: .*qualified")
        self.assertRegex(providers, r"antigravity +refused: .*effort")

    def test_each_role_takes_its_own_provider_and_model_and_rolls_back(self):
        self.run_it("profiles", "select", "Writer", "agy-one")
        self.write("#1")
        self.review("#1", "first")
        self.assertEqual(self.launched()[0], "claude-opus-5-6")
        self.stop()
        self.run_it("profiles", "select", "Writer", "claude-opus-medium")
        self.run_it("profiles", "select", "Reviewer", "agy-two")
        self.turn(f"begin({OTHER!r}); finish()")
        self.write("#2")
        self.assertEqual(self.launched()[0], "claude-opus-5-6")
        self.review("#2", "second")
        self.assertEqual(self.workloads()[-1][1:], ["synthetic-two", "high", ""])
        self.assertEqual(sorted(line.split("  ", 1)[1] for line in self.enrolled()),
                         ["#1  Reviewer", "#1  Writer", "#2  Reviewer", "#2  Writer"])
        self.stop()
        self.run_it("profiles", "restore", "1")
        self.assertIn("Writer    agy-one", self.run_it("profiles").partition("Previous")[0])
        self.run_it("profiles", "restore", "0")
        self.write("#3")
        self.assertEqual(self.launched()[0], "claude-opus-5-6")
        self.assertIn("Writer    agy-one", self.run_it("profiles", "show", "#1"), "pins outlast a rollback")

    def test_a_launch_that_proves_no_live_identity_is_stopped_and_never_enrolled(self):
        self.run_it("profiles", "select", "Writer", "agy-one")
        for name, turn, reason in (
                ("malformed", "raw(b'SECRET\\n'); time.sleep(30)", "rejected: malformed record"),
                ("elsewhere", "here = os.getcwd(); os.chdir('/'); init(id, model=model, cwd=here); time.sleep(30)",
                 "rejected: process is not in the worktree"),
                ("model", "init(id, model='SECRET'); time.sleep(30)", "rejected: unexpected model"),
                ("silent", "time.sleep(30)", "5 seconds|no live activity in time"),
                ("identity-only", "init(id, model=model); time.sleep(30)", "5 seconds|no live activity in time")):
            with self.subTest(name):
                self.turn(f"id = '0123abcd-0000-4000-8000-{len(name):012}'; {turn}")  # each its own conversation
                text = self.write(f"#{name}", ok=False)
                self.assertRegex(text, reason)
                self.assertNotIn("SECRET", text)
                self.assertFalse(Path(f"/proc/{self.workloads()[-1][0]}").exists())
                self.assertFalse(self.guarded())
        self.assertEqual(self.enrolled(), [])

    def test_a_session_is_enrolled_only_from_the_units_own_child(self):
        self.run_it("profiles", "select", "Writer", "agy-one")
        stranger = subprocess.Popen(["sleep", "60"], cwd=self.fixture.worktree)  # live and in the worktree, but not its own
        self.addCleanup(lambda: (stranger.kill(), stranger.wait()))
        (self.launcher.parent / "ducklab-antigravity-stream").write_text(f'''#!{sys.executable}
import json, os, sys, time
with open(sys.argv[sys.argv.index("--record") + 1], "w") as file:
    for record in (dict(kind="session", session={ID!r}), dict(kind="bound", session={ID!r}, process={stranger.pid})):
        file.write(json.dumps(record) + "\\n")
time.sleep(30)
''')
        self.assertIn("no session", self.write(ok=False))
        self.assertEqual(self.enrolled(), [])

    def test_cancelling_a_dispatch_stops_the_agent_and_frees_the_guard(self):
        self.run_it("profiles", "select", "Writer", "agy-one")
        self.turn("time.sleep(30)")
        process = subprocess.Popen([str(self.launcher), "--project", PROJECT, "dispatch", "#1", "Writer",
                                    str(self.fixture.worktree), str(self.brief)], cwd=self.fixture.repo,
                                   env=self.fixture.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.until(self.workloads)
        process.send_signal(signal.SIGTERM)
        self.assertEqual(process.wait(timeout=20), 128 + signal.SIGTERM)
        self.assertFalse(Path(f"/proc/{self.workloads()[0][0]}").exists())
        self.assertFalse(self.guarded())
        self.assertEqual([item["state"] for item in self.records()], ["stopped"])

    def test_how_an_enrolled_turn_ends_is_shown(self):
        self.run_it("profiles", "select", "Writer", "agy-one")
        follow = self.follow()
        broken = "begin(" + repr(OTHER) + ")\nwhile not (units / 'finish').exists(): time.sleep(0.02)\nraw(b'SECRET\\n'); time.sleep(30)"
        self.write("#1")
        self.stop()
        follow.until("Error  interrupted")
        self.turn(broken)
        self.write("#2")
        self.finish("ducklab-writer-2")
        self.assertNotIn("SECRET", follow.until("Error  rejected: malformed record"))

    def test_a_long_step_shows_its_progress_without_every_piece(self):
        self.run_it("profiles", "select", "Writer", "agy-one")
        self.write()
        self.finish()
        stream, = self.state.glob("projects/*/antigravity/*.jsonl")
        rows = [json.loads(line) for line in stream.read_text().splitlines()]
        piece = dict(kind="activity", step="agent_response", index=2, state="active", characters=100)
        extra = [dict(piece, at=rows[-1]["at"] + second) for second in range(25)]
        stream.write_text("".join(json.dumps(row) + "\n" for row in rows[:-1] + extra
                                  + [dict(piece, at=extra[-1]["at"], state="done", characters=0)]))
        shown = [line.strip() for line in self.run_it("agent-output", "show", ID).splitlines() if "step 2" in line]
        self.assertEqual(shown, [f"Step  step 2 · agent_response · {rest}" for rest in (
            "active · 100 characters", "active · 1,100 characters", "active · 2,100 characters", "done · 2,500 characters")])

    def elsewhere(self, session):
        """A fresh Writer of another project whose agent reports SESSION; what its dispatch said, and its enrollments."""
        repo = self.fixture.home / "second"
        if not repo.exists():
            self.fixture.checkout("second")
            git("worktree", "add", "-q", "--detach", str(self.fixture.home / "worktrees/second-work"), cwd=repo)
        self.turn(f"begin({session!r}); finish()")

        def run(*args):
            result = subprocess.run([str(self.launcher), "--project", "second", *args], cwd=repo, env=self.fixture.env,
                                    capture_output=True, text=True, timeout=60)
            return result.stdout + result.stderr
        text = run("dispatch", "#9", "Writer", str(self.fixture.home / "worktrees/second-work"), str(self.brief))
        self.finish("ducklab-writer-9")
        return text, run("agent-output", "list")

    def test_an_identity_belongs_to_one_launch_across_projects_and_its_own_writer_can_still_continue_it(self):
        self.run_it("profiles", "select", "Writer", "agy-one")
        self.write()
        self.finish()
        text, enrolled = self.elsewhere(ID)
        self.assertIn("already belongs to another launch", text)
        self.assertEqual(enrolled, "")
        self.assertNotIn("#1", text)
        self.assertNotIn(PROJECT, text, "another project's work isn't named")
        self.run_it("profiles", "select", "Reviewer", "agy-one")
        self.turn("begin(); finish()")
        self.review("#3", "duplicate", ok=False)
        self.turn("begin(); finish()")
        self.resume()  # the refused duplicates took nothing from it
        self.assertEqual(self.enrolled(), [f"{ID[:8]}  #1  Writer"])

    def test_an_identity_reported_by_a_rejected_launch_is_not_reusable(self):
        self.run_it("profiles", "select", "Writer", "agy-one")
        self.write("#base")
        self.finish("ducklab-writer-base")
        for number, (name, turn) in enumerate((
                ("model", "init(id, model='SECRET')"), ("cwd", "init(id, model=model, cwd='/')"),
                ("liveness", "here = os.getcwd(); os.chdir('/'); init(id, model=model, cwd=here)"),
                ("continuation", "init(id, model=model)")), 11):
            with self.subTest(name):
                session = f"0123abcd-0000-4000-8000-0000000000{number}"
                self.turn(f"id = {session!r}; {turn}; time.sleep(30)")
                if name == "continuation":
                    self.assertIn("not the conversation to continue", self.resume(ID, "#base", ok=False))
                else:
                    self.assertIn("rejected", self.write(f"#{name}", ok=False))
                text, enrolled = self.elsewhere(session)
                self.assertIn("already belongs to another launch", text)
                self.assertEqual(enrolled, "")

    BOUND_LATER = ("init(model=model)\nwhile not (units / 'bind').exists(): time.sleep(0.02)\n"
                   "step(0, 'DONE', 'user_input'); step(1, 'ACTIVE'); finish()")

    def dispatching(self, turn=BOUND_LATER):
        self.turn(turn)
        (self.units / "bind").unlink(missing_ok=True)
        process = subprocess.Popen([str(self.launcher), "--project", PROJECT, "dispatch", "#1", "Writer",
                                    str(self.fixture.worktree), str(self.brief)], cwd=self.fixture.repo,
                                   env=self.fixture.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.addCleanup(lambda: (process.poll() is None and process.kill(), process.wait(), process.stdout.close()))
        return process

    def hold(self):
        path = self.state / LOCK
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        lock = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(lock, fcntl.LOCK_EX)
        return lock

    def waiting_to_enroll(self):
        """(dispatch, held lock) once its live session is bound and only the lock keeps it from being enrolled."""
        process = self.dispatching()
        self.until(lambda: any('"session"' in path.read_text() for path in self.state.glob("projects/*/antigravity/*.jsonl")))
        lock = self.hold()
        (self.units / "bind").touch()
        self.until(lambda: any('"bound"' in path.read_text() for path in self.state.glob("projects/*/antigravity/*.jsonl")))
        time.sleep(1)
        self.assertIsNone(process.poll())
        return process, lock

    def nothing_enrolled(self, *states):
        self.assertEqual(self.enrolled(), [])
        self.assertIn([item["state"] for item in self.records()], [[state] for state in states])
        self.assertFalse(self.running())
        self.assertFalse(self.guarded())

    def test_a_held_lock_cannot_stretch_the_window(self):
        self.run_it("profiles", "select", "Writer", "agy-one")
        started = time.monotonic()
        process, lock = self.waiting_to_enroll()
        try:
            self.assertEqual(process.wait(timeout=12), 1)
        finally:
            os.close(lock)
        self.assertLess(time.monotonic() - started, 9)
        self.assertIn("within 5 seconds", process.stdout.read())
        self.nothing_enrolled("stopped")

    def test_a_lock_held_before_the_identity_is_claimed_cannot_stretch_it_either(self):
        self.run_it("profiles", "select", "Writer", "agy-one")
        lock = self.hold()
        try:
            self.assertEqual(self.dispatching("begin(); finish()").wait(timeout=12), 1)
        finally:
            os.close(lock)
        self.nothing_enrolled("stopped", "ended")

    def test_cancelling_works_while_the_lock_is_held(self):
        self.run_it("profiles", "select", "Writer", "agy-one")
        process, lock = self.waiting_to_enroll()
        try:
            process.send_signal(signal.SIGTERM)
            self.assertEqual(process.wait(timeout=3), 128 + signal.SIGTERM)
        finally:
            os.close(lock)
        time.sleep(0.5)
        self.nothing_enrolled("stopped")

    def test_an_agent_that_ends_while_its_enrollment_waits_is_not_enrolled(self):
        self.run_it("profiles", "select", "Writer", "agy-one")
        process, lock = self.waiting_to_enroll()
        try:
            self.finish()
        finally:
            os.close(lock)
        self.assertEqual(process.wait(timeout=12), 1)
        self.assertIn("no longer running", process.stdout.read())
        self.nothing_enrolled("ended")

    def test_a_slow_status_or_start_cannot_stretch_the_window_for_any_provider(self):
        for profile, name, session in (("agy-one", "slow-status", ID), ("claude-opus-medium", "slow-status", None),
                                       ("agy-one", "slow", OTHER)):
            with self.subTest(profile=profile, slow=name):
                self.run_it("profiles", "select", "Writer", profile)
                self.turn(f"begin({session!r}); finish()")
                (self.units / name).write_text("7")
                issue = f"#{profile[:3]}-{name}"
                self.assertIn("within 5 seconds", self.write(issue, ok=False))
                (self.units / name).unlink(missing_ok=True)
                self.assertEqual([item["state"] for item in self.records() if item["issue"] == issue], ["stopped"])
                self.assertEqual(self.enrolled(), [])

    def test_cancelling_works_while_a_status_answer_is_awaited(self):
        self.run_it("profiles", "select", "Writer", "agy-one")
        (self.units / "slow-status").write_text("4")
        process = self.dispatching("begin(); finish()")
        self.until(lambda: self.workloads() and not (self.units / "slow-status").exists())
        process.send_signal(signal.SIGTERM)
        self.assertEqual(process.wait(timeout=2.5), 128 + signal.SIGTERM)
        self.nothing_enrolled("stopped")

    def test_a_valid_identity_beside_an_invalid_one_is_refused_and_not_reusable(self):
        self.run_it("profiles", "select", "Writer", "agy-one")
        for number, (name, report) in enumerate((("body-invalid", "init(id, model=model, conversation_id='SECRET')"),
                                                 ("record-invalid", "init('SECRET', model=model, conversation_id=id)"),
                                                 ("not-text", "init([7], model=model, conversation_id=id)")), 21):
            with self.subTest(name):
                session = f"0123abcd-0000-4000-8000-0000000000{number}"
                self.turn(f"id = {session!r}; {report}; time.sleep(30)")
                self.assertIn("rejected: missing or invalid conversation ID", self.write(f"#{name}", ok=False))
                text, enrolled = self.elsewhere(session)
                self.assertIn("already belongs to another launch", text)
                self.assertEqual(enrolled, "")

    def test_a_mixed_record_during_a_continuation_leaves_the_conversation_to_its_writer(self):
        self.run_it("profiles", "select", "Writer", "agy-one")
        self.write()
        self.finish()
        self.turn("init(resumed, model=model, conversation_id='SECRET'); time.sleep(30)")
        self.assertIn("rejected: missing or invalid conversation ID", self.resume(ok=False))
        self.turn("begin(); finish()")
        self.resume()
        self.assertEqual(self.enrolled(), [f"{ID[:8]}  #1  Writer"])

    def test_a_new_identity_beside_another_launchs_is_not_reusable_and_the_owner_keeps_its_own(self):
        self.run_it("profiles", "select", "Writer", "agy-one")
        self.write()
        self.finish()
        for number, (name, report) in enumerate((("duplicate-first", f"init({ID!r}, model=model, conversation_id=id)"),
                                                 ("duplicate-last", f"init(id, model=model, conversation_id={ID!r})")), 31):
            with self.subTest(name):
                session = f"0123abcd-0000-4000-8000-0000000000{number}"
                self.turn(f"id = {session!r}; {report}; time.sleep(30)")
                self.assertIn("rejected: conversation already belongs to another launch", self.write(f"#{name}", ok=False))
                text, enrolled = self.elsewhere(session)
                self.assertIn("already belongs to another launch", text)
                self.assertEqual(enrolled, "")
        self.turn("begin(); finish()")
        self.resume()
        self.assertEqual(self.enrolled(), [f"{ID[:8]}  #1  Writer"])
