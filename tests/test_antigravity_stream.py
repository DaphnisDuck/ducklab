"""Black-box tests: the Antigravity stream observer, replayed by synthetic processes only. agy is never run."""

import fcntl
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import termios
import time
import unittest

from test_project_log import LAUNCHER, PROJECT, Fixture

OBSERVER = LAUNCHER.parent / "ducklab-antigravity-stream"
ID = "0123abcd-0000-4000-8000-000000000001"
OTHER = "0123abcd-0000-4000-8000-000000000002"
MODEL = "synthetic-model"

# The record shapes observed in Phase 2A, written by a process that can also move its output or its directory.
PRELUDE = f'''
import json, os, subprocess, sys, time
ID, OTHER, MODEL = {ID!r}, {OTHER!r}, {MODEL!r}
out = 1
def raw(data):
    os.write(out, data)
def send(event, **fields):
    raw(json.dumps(dict(event=event, **fields)).encode() + b"\\n")
def init(id=ID, **fields):
    send("init", conversation_id=id, init=dict(dict(model=MODEL, cwd=os.getcwd(), tools=["SECRET-tool"],
                                                    permission_mode="SECRET-mode"), **fields))
def step(index, state, type="agent_response", id=ID, **fields):
    send("step_update", step_update=dict(conversation_id=id, step_index=index, state=state, step_type=type, **fields))
def result(status="SUCCESS", id=ID, **fields):
    send("result", result=dict(dict(conversation_id=id, status=status, response="SECRET-answer", usage=dict(turns=1)),
                               **fields))
def turn():
    step(0, "DONE", "user_input", text="SECRET-prompt")
    step(1, "ACTIVE", text_delta="SECRET-text")
    step(1, "DONE", text="SECRET-text")
'''


class AntigravityStreamTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="ducklab-stream-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.worktree = self.root / "SECRET-worktree"
        self.worktree.mkdir()
        self.probe = self.root / "probe"

    def command(self, body, seconds=5, model=MODEL):
        script = self.root / "replay.py"
        script.write_text(PRELUDE + body)
        return [str(OBSERVER), "--worktree", str(self.worktree), "--model", model, "--effort", "medium",
                "--bind-seconds", str(seconds), "--", sys.executable, "-B", str(script)]

    def start(self, body, **kwargs):
        process = subprocess.Popen(self.command(body, **kwargs), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   text=True, env=dict(os.environ, PROBE=str(self.probe)))
        self.addCleanup(lambda: (process.poll() is None and process.kill(), process.wait(),
                                 process.stdout.close(), process.stderr.close()))
        return process

    def observe(self, body, **kwargs):
        process = self.start(body, **kwargs)
        out, err = process.communicate(timeout=30)
        self.assertNotIn("SECRET", out + err, "no prompt, path, tool or text leaves the observer")
        self.assertEqual(err, "")
        return process.returncode, [json.loads(line) for line in out.splitlines()]

    def test_a_session_is_bound_while_its_process_is_still_live(self):
        process = self.start("init(); step(0, 'DONE', 'user_input')\n"
                             "while not os.path.exists(os.environ['PROBE']): time.sleep(0.02)\n"
                             "step(1, 'ACTIVE', text_delta='x'); step(1, 'DONE'); result()")
        session, activity, bound = (json.loads(process.stdout.readline()) for _ in range(3))
        self.assertIsNone(process.poll())
        self.assertEqual((session["kind"], session["session"], session["model"]),
                         ("session", ID, dict(requested=MODEL, observed=MODEL)))
        self.assertEqual(session["effort"], dict(requested="medium", observed=None), "never claimed from the request")
        self.assertEqual((activity["kind"], activity["step"]), ("activity", "user_input"))
        self.assertEqual(bound["kind"], "bound")
        self.probe.touch()
        rest = [json.loads(line) for line in process.stdout]
        self.assertEqual(rest[-1]["outcome"], "completed")
        self.assertEqual(process.wait(timeout=10), 0)

    def outcome(self, body, **kwargs):
        status, records = self.observe(body + "\ntime.sleep(0.4)", **kwargs)
        self.assertEqual(records[-1]["kind"], "ended")
        self.assertEqual(status == 0, records[-1]["outcome"] == "completed")
        return records[-1]["outcome"], records[-1]["reason"]

    def test_a_process_that_moves_its_output_to_another_descriptor_is_still_bound(self):
        body = ("out = os.dup2(1, 11); null = os.open(os.devnull, os.O_WRONLY); os.dup2(null, 1)\n"
                "init(); turn(); result()")
        self.assertEqual(self.outcome(body), ("completed", None))

    def test_identity_comes_from_the_kernel_not_from_what_the_process_reports(self):
        for body, reason in (
                ("here = os.getcwd(); os.chdir('/'); init(cwd=here); turn(); result()", "process is not in the worktree"),
                ("init(cwd='/'); turn(); result()", "reported directory is not the worktree"),
                # A child holds the output; the launched process itself has let it go.
                ("if os.fork():\n    os.close(1); time.sleep(5)\ntime.sleep(0.3); init(); turn(); result()",
                 "process does not hold its own output"),
                # The launched process has already ended when its records are read.
                ("if os.fork(): os._exit(0)\ntime.sleep(0.3); init(); turn(); result()",
                 "process could not be identified while live")):
            with self.subTest(reason=reason):
                self.assertEqual(self.outcome(body), ("rejected", reason))

    def test_ambiguous_malformed_and_premature_streams_are_rejected(self):
        for body, reason in (
                ("init(); step(0, 'DONE', 'user_input'); init()", "repeated init"),
                ("init(); init(OTHER)", "repeated init"),
                ("init(); step(0, 'DONE', 'user_input', id=OTHER)", "conflicting conversation IDs"),
                ("init(); turn(); result(id=OTHER)", "conflicting conversation IDs"),
                ("init(conversation_id=OTHER)", "conflicting conversation IDs"),
                ("init('SECRET')", "missing or invalid conversation ID"),
                ("raw(b'{\"event\":\"init\",\"event\":\"init\",\"init\":{}}\\n')", "malformed record"),
                ("init(model='SECRET-model')", "unexpected model"),
                ("step(0, 'DONE', 'user_input')", "first record is not init"),
                ("raw(b'SECRET\\n')", "malformed record"),
                ("raw(b'\\xff\\n')", "malformed record"),
                ("raw(b'[' * 200000 + b'\\n')", "malformed record"),
                ("init(); send('SECRET', SECRET={})", "unknown event"),
                ("init(); step(0, 'SECRET')", "malformed step"),
                ("init(); turn(); step(1, 'DONE')", "repeated step"),
                ("init(); turn(); step(1, 'ACTIVE')", "repeated step"),
                ("init(); result()", "premature result"),
                ("init(); step(0, 'DONE', 'user_input'); result()", "premature result"),
                ("init(); step(0, 'DONE', 'user_input'); step(1, 'ACTIVE'); result()", "premature result"),
                ("init(); turn(); result('SECRET')", "malformed result"),
                ("init(); turn(); result(); step(2, 'DONE')", "record after the result"),
                ("init(); turn()", "ended without a result"),
                ("init(); turn(); raw(b'{\"event\":\"result\"')", "truncated record"),
                ("init(); turn(); result(); time.sleep(0.2); sys.exit(1)", "exit status contradicts the result")):
            with self.subTest(body=body):
                self.assertEqual(self.outcome(body), ("rejected", reason))

    CHURN = ("import threading\n"
             "def churn():\n"
             "    while True:\n"
             "        files = [os.open(os.devnull, os.O_RDONLY) for _ in range(200)]\n"
             "        for file in files: os.close(file)\n"
             "threading.Thread(target=churn, daemon=True).start()\n")

    def test_unrelated_files_opening_and_closing_do_not_hide_a_valid_process(self):
        for attempt in range(6):
            with self.subTest(attempt=attempt):
                self.assertEqual(self.outcome(self.CHURN + "time.sleep(0.2); init(); time.sleep(0.05); turn(); result()\n"
                                                           "time.sleep(0.2); os._exit(0)"),
                                 ("completed", None))

    def test_churn_does_not_excuse_a_process_that_let_its_output_go(self):
        body = ("if os.fork():\n    os.close(1)\n" + "".join("    " + line + "\n" for line in self.CHURN.splitlines())
                + "    time.sleep(5)\ntime.sleep(0.3); init(); turn(); result()")
        self.assertEqual(self.outcome(body), ("rejected", "process does not hold its own output"))

    def test_a_reader_stalled_before_binding_does_not_outlast_the_deadline(self):
        reader, writer = os.pipe()
        self.addCleanup(os.close, reader)
        os.set_blocking(writer, False)
        try:
            while True:
                os.write(writer, b"x" * 4096)
        except BlockingIOError:
            os.set_blocking(writer, True)
        process = subprocess.Popen(self.command("open(os.environ['PROBE'], 'w').write(str(os.getpid()))\n"
                                                "init(); turn(); time.sleep(30)", seconds=0.5),
                                   stdout=writer, env=dict(os.environ, PROBE=str(self.probe)))
        os.close(writer)
        self.addCleanup(lambda: (process.poll() is None and process.kill(), process.wait()))
        self.assertEqual(process.wait(timeout=12), 1)
        self.assertFalse(Path(f"/proc/{self.probe.read_text()}").exists())

    def test_a_provider_error_and_its_interruption_stay_distinct(self):
        for fields, outcome in (("error='SECRET'", "failed"),
                                ("error='SECRET', finished_reason='interrupted'", "interrupted")):
            with self.subTest(outcome=outcome):
                body = f"init(); step(0, 'DONE', 'user_input'); result('ERROR', {fields}); time.sleep(0.2); sys.exit(1)"
                self.assertEqual(self.outcome(body), (outcome, None))

    def test_silence_or_identity_without_activity_is_stopped_at_the_deadline(self):
        for body in ("time.sleep(30)", "init(); time.sleep(30)"):
            with self.subTest(body=body):
                started = time.monotonic()
                self.assertEqual(self.outcome(body, seconds=0.5), ("rejected", "no live activity in time"))
                self.assertLess(time.monotonic() - started, 5)

    def test_a_command_that_cannot_start_is_reported_without_its_path(self):
        result = subprocess.run([str(OBSERVER), "--worktree", str(self.worktree), "--model", MODEL, "--effort", "medium",
                                 "--", "/SECRET/agy"], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("SECRET", result.stdout + result.stderr)
        self.assertIn("could not start", result.stdout)

    def test_lost_recording_stops_the_process(self):
        process = self.start("open(os.environ['PROBE'], 'w').write(str(os.getpid())); init(); step(0, 'DONE', 'user_input')\n"
                             "time.sleep(0.5); step(1, 'ACTIVE'); time.sleep(30)")
        process.stdout.readline()
        process.stdout.close()
        self.assertEqual(process.wait(timeout=15), 1)
        self.assertFalse(Path(f"/proc/{self.probe.read_text()}").exists())


class GuardLifetimeTest(unittest.TestCase):
    """Maintenance stays out until the whole workload has ended, however the observer itself ends."""

    def setUp(self):
        self.fixture = Fixture()
        self.addCleanup(self.fixture.cleanup)
        shared = self.fixture.root / "maintenance"
        shared.mkdir()
        self.lock = (shared / "launch.lock").open("w")
        self.addCleanup(self.lock.close)
        self.launcher = self.fixture.root / "ducklab-project"
        self.launcher.write_text(LAUNCHER.read_text().replace('"/var/lib/ducklab-maintenance"', f'"{shared}"'))
        self.launcher.chmod(0o755)
        self.observer = self.fixture.root / "observer"
        self.observer.write_text(OBSERVER.read_text().replace("OUTPUT_SECONDS = 30", "OUTPUT_SECONDS = 1"))
        self.observer.chmod(0o755)

    def start(self, body, observer=OBSERVER):
        script = self.fixture.root / "replay.py"
        script.write_text(PRELUDE + "open(os.environ['PROBE'], 'w').write(str(os.getpid()))\n" + body)
        process = subprocess.Popen(
            [str(self.launcher), "--project", PROJECT, "guard", "--", str(observer), "--worktree",
             str(self.fixture.worktree), "--model", MODEL, "--effort", "medium", "--", sys.executable, "-B", str(script)],
            cwd=self.fixture.repo, env=self.fixture.env, stdout=subprocess.PIPE, text=True)
        self.addCleanup(lambda: (process.poll() is None and process.kill(), process.wait(), process.stdout.close()))
        return process

    def free(self):
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        fcntl.flock(self.lock, fcntl.LOCK_UN)
        return True

    def test_cancellation_stops_a_slow_workload_before_the_guard_is_released(self):
        process = self.start("import signal\n"
                             "signal.signal(signal.SIGTERM, lambda *_: (time.sleep(1), os._exit(1)))\n"
                             "init(); step(0, 'DONE', 'user_input'); time.sleep(30)")
        while json.loads(process.stdout.readline())["kind"] != "bound":
            pass
        process.send_signal(signal.SIGTERM)
        time.sleep(0.4)
        self.assertFalse(self.free(), "the workload is still cleaning up")
        ended = json.loads(process.stdout.readlines()[-1])
        self.assertEqual(ended["outcome"], "interrupted")
        self.assertEqual(process.wait(timeout=10), 128 + signal.SIGTERM)
        self.assertTrue(self.free())

    def test_cancellation_works_while_the_reader_is_stalled(self):
        process = self.start("init(); step(0, 'DONE', 'user_input')\nwhile True: step(1, 'ACTIVE', text_delta='x')")
        output, filled, deadline = process.stdout.fileno(), -1, time.monotonic() + 15
        while time.monotonic() < deadline:  # until the pipe is full and stays so
            size = int.from_bytes(fcntl.ioctl(output, termios.FIONREAD, bytes(4)), sys.byteorder)
            if size == filled > 0:
                break
            filled = size
            time.sleep(0.3)
        self.assertFalse(self.free())
        workload = int(self.fixture.probe.read_text())
        self.addCleanup(lambda: Path(f"/proc/{workload}").exists() and os.kill(workload, signal.SIGKILL))
        process.send_signal(signal.SIGTERM)
        self.assertEqual(process.wait(timeout=12), 128 + signal.SIGTERM)
        self.assertFalse(Path(f"/proc/{workload}").exists())
        self.assertTrue(self.free())

    def test_a_reader_stalled_after_binding_cannot_keep_the_guard(self):
        steps = "init(); step(0, 'DONE', 'user_input')\nfor _ in range(200): step(1, 'ACTIVE', text_delta='x')\n"
        for name, body in (("workload ended", "step(1, 'DONE'); result(); time.sleep(0.3)"),
                           ("workload running", "time.sleep(20)")):
            for resumed in (False, True):
                with self.subTest(name, resumed=resumed):
                    self.fixture.probe.unlink(missing_ok=True)
                    process = self.start(steps + body, self.observer)
                    fcntl.fcntl(process.stdout, fcntl.F_SETPIPE_SZ, 8192)  # one page would stall it before binding
                    if resumed:  # once the stall has been given up, but before the observer stops waiting to say so
                        time.sleep(3)
                    else:
                        self.assertEqual(process.wait(timeout=10), 1)
                    records = [json.loads(line) for line in process.stdout]
                    self.assertIn("bound", [record["kind"] for record in records])
                    if resumed:
                        ended = records[-1]
                        self.assertEqual((ended["kind"], ended["outcome"], ended["reason"]),
                                         ("ended", "rejected", "activity could not be recorded"))
                    self.assertEqual(process.wait(timeout=10), 1)
                    self.assertFalse(Path(f"/proc/{self.fixture.probe.read_text()}").exists())
                    self.assertTrue(self.free())

    def test_a_rejected_workload_is_gone_before_the_guard_is_released(self):
        process = self.start("raw(b'SECRET\\n'); time.sleep(30)")
        self.assertEqual(json.loads(process.stdout.readlines()[-1])["outcome"], "rejected")
        self.assertEqual(process.wait(timeout=10), 1)
        self.assertFalse(Path(f"/proc/{self.fixture.probe.read_text()}").exists())
        self.assertTrue(self.free())

    def test_a_killed_observer_leaves_the_guard_with_the_workload(self):
        process = self.start("init(); step(0, 'DONE', 'user_input'); time.sleep(30)")
        while json.loads(process.stdout.readline())["kind"] != "bound":
            pass
        process.kill()
        process.wait()
        self.assertFalse(self.free())
        os.kill(int(self.fixture.probe.read_text()), signal.SIGKILL)
        deadline = time.monotonic() + 10
        while not (free := self.free()) and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertTrue(free)


if __name__ == "__main__":
    unittest.main()
