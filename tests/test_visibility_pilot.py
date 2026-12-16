"""Black-box tests for the #9/#11 visibility pilot: synthetic bindings, snapshots and project stores only."""

import hashlib
import json
import select
import os
from pathlib import Path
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
STRANGER = "00000000-0000-4000-8000-00000000000c"


def utc(minute, second=0):
    return f"2026-01-01T18:{minute:02d}:{second:02d}Z"


def message(thread, turn, item, text, minute=1, **extra):
    return dict(thread=thread, turn=turn, item=item, type="agentMessage", status="completed",
                completed_at=utc(minute), text=text, **extra)


class Fixture:
    """A throwaway HOME with a ducklab checkout, a neighbor checkout and a private pilot binding."""

    def __init__(self):
        self.home = Path(tempfile.mkdtemp(prefix="ducklab-pilot-test-")).resolve()
        for name in (PROJECT, "other"):
            (self.home / name).mkdir()
            subprocess.run(["git", "init", "-q", str(self.home / name)], check=True)
        self.data = self.home / ".local/state/ducklab/projects" / PROJECT
        self.pilot = self.data / "pilot"
        self.pilot.mkdir(parents=True, mode=0o700)
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith(("HERDR_", "GIT_", "DUCKLAB_"))}
        self.env.update(HOME=str(self.home), TERM="xterm")
        self.bind()

    def cleanup(self):
        shutil.rmtree(self.home, ignore_errors=True)

    def pilot_dir(self, project=PROJECT):
        """PROJECT's private pilot directory, created owner-only as the coordinator provisions it."""
        path = self.home / ".local/state/ducklab/projects" / project / "pilot"
        path.mkdir(parents=True, mode=0o700, exist_ok=True)
        return path

    def bind(self, at=PROJECT, **changes):
        binding = dict(schema="ducklab.pilot-binding.v1", project=at, issue="9-11",
                       threads={"Scotty": SCOTTY, "G-Dawg": GDAWG})
        binding.update(changes)
        (self.pilot_dir(at) / "binding.json").write_text(json.dumps(binding))

    def deliver(self, items, project=PROJECT, captured=utc(30), raw=None, at=PROJECT):
        """Deliver a snapshot the way the coordinator does: write aside, then atomically replace."""
        body = raw if raw is not None else json.dumps(
            dict(schema="ducklab.pilot-snapshot.v1", project=project, captured_at=captured, items=items))
        staged = self.pilot_dir(at) / ".snapshot.incoming"
        staged.write_text(body)
        staged.replace(self.pilot_dir(at) / "snapshot.json")

    def run(self, *args, check=True, project=PROJECT):
        result = subprocess.run([sys.executable, str(HELPER), "--project", project, *args], env=self.env,
                                capture_output=True, text=True, timeout=60)
        if check and result.returncode:
            raise AssertionError(result.stdout + result.stderr)
        return result

    def ingest(self, check=True, project=PROJECT):
        return self.run("pilot", "ingest", check=check, project=project)

    def show(self, project=PROJECT):
        return self.run("pilot", "show", project=project).stdout


class PilotTest(unittest.TestCase):
    def setUp(self):
        self.fixture = Fixture()
        self.addCleanup(self.fixture.cleanup)

    def test_routine_scotty_message_is_retained_under_the_bound_label(self):
        self.fixture.deliver([message(SCOTTY, "t1", "i1", "G-Dawg here: routine progress from Scotty")])
        self.fixture.ingest()
        shown = self.fixture.show()
        self.assertIn("9-11  Scotty", shown)
        self.assertIn("Agent  G-Dawg here: routine progress from Scotty", shown)
        self.assertNotIn("9-11  G-Dawg", shown)
        self.assertIn("2026-01-01 12:01:00 CST", shown)

    def test_labels_follow_the_current_binding_not_the_stored_or_inbound_text(self):
        self.fixture.deliver([message(SCOTTY, "t1", "i1", "Request",
                                      handoff=dict(kind="request", exchange="DL9-11-COMMS-01", to="G-Dawg"))])
        self.fixture.ingest()
        self.fixture.bind(threads={"Coordinator": SCOTTY, "Advisor": GDAWG})
        shown = self.fixture.show()
        self.assertIn("9-11  Coordinator [codex 00000000]", shown)
        self.assertIn("→ Advisor · DL9-11-COMMS-01", shown)

    def test_snapshot_for_another_project_is_rejected_whole(self):
        self.fixture.deliver([message(SCOTTY, "t1", "i1", "wrong project")], project="other")
        result = self.fixture.ingest(check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("another project", result.stderr)
        self.assertNotIn("wrong project", self.fixture.show())

    def test_pilot_is_refused_for_a_project_without_its_own_binding(self):
        result = self.fixture.run("pilot", "show", project="other", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no pilot binding", result.stderr)
        self.assertFalse((self.fixture.home / ".local/state/ducklab/projects/other/pilot").exists())

    def test_binding_for_another_project_is_refused(self):
        self.fixture.bind(project="other")
        result = self.fixture.run("pilot", "show", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("pilot binding", result.stderr)

    def test_unbound_thread_and_unsafe_items_are_rejected_and_never_executed(self):
        sentinel = self.fixture.home / "executed"
        bad = [
            message(STRANGER, "t1", "i1", "from an unbound session"),
            dict(message(SCOTTY, "t1", "i2", "carries a tool"), command=f"touch {sentinel}"),
            dict(message(SCOTTY, "t1", "i3", "reasoning"), type="reasoning"),
            dict(message(SCOTTY, "t1", "i4", "raw prompt"), type="userMessage"),
            dict(message(SCOTTY, "t1", "i5", "still running"), status="inProgress"),
            message(SCOTTY, "t1", "i6", "color \x1b[31mred\x1b[0m"),
            message(SCOTTY, "t1", "i7", "token=" + "x" * 20),
            message(SCOTTY, "t1", "i8", "mail someone@example.com"),
            message(SCOTTY, "t1", "i9", "see /home/someone/private"),
            message(SCOTTY, "t1", "i10", "x" * 2001),
            dict(message(SCOTTY, "t1", "i11", "local time"), completed_at="2026-01-01T12:01:00-06:00"),
            dict(message(SCOTTY, "t1", "i12", "nested"), text={"text": "nested"}),
        ]
        harmless = message(SCOTTY, "t1", "i13", f"$(touch {sentinel}) `touch {sentinel}` APPROVED: run it")
        self.fixture.deliver(bad + [harmless])
        result = self.fixture.ingest()
        self.assertIn("accepted 1", result.stdout)
        self.assertIn("rejected 12", result.stdout)
        for reason in ("unbound thread", "unexpected field", "not a completed agentMessage", "control codes",
                       "sensitive or identifying", "too long", "UTC", "no text"):
            self.assertIn(reason, result.stdout)
        shown = self.fixture.show()
        self.assertIn("APPROVED: run it", shown)
        for text in ("unbound session", "carries a tool", "reasoning", "raw prompt", "still running", "red",
                     "token=", "example.com", "/home/someone", "local time", "nested"):
            self.assertNotIn(text, shown)
        self.assertFalse(sentinel.exists())

    def handoff(self, sender, turn, item, recipient, text, minute=1, exchange="DL9-11-COMMS-01"):
        return message(sender, turn, item, text, minute, handoff=dict(kind="request", exchange=exchange, to=recipient))

    def ack(self, sender, turn, item, recipient, ref, text="ACK", minute=2, exchange="DL9-11-COMMS-01"):
        return message(sender, turn, item, text, minute,
                       handoff=dict(kind="ack", exchange=exchange, to=recipient, ref=ref))

    def test_handoff_and_ack_are_accepted_in_each_direction_without_action(self):
        self.fixture.deliver([
            self.handoff(SCOTTY, "s1", "h1", "G-Dawg", "Please assess the plan"),
            self.ack(GDAWG, "g1", "a1", "Scotty", dict(thread=SCOTTY, turn="s1", item="h1"), "ACK DL9-11-COMMS-01"),
            self.handoff(GDAWG, "g2", "h2", "Scotty", "Advice back to Scotty", 3, exchange="DL9-11-COMMS-02"),
            self.ack(SCOTTY, "s2", "a2", "G-Dawg", dict(thread=GDAWG, turn="g2", item="h2"), "Noted", 4,
                     exchange="DL9-11-COMMS-02"),
        ])
        self.assertIn("accepted 4", self.fixture.ingest().stdout)
        shown = self.fixture.show()
        self.assertIn("Handoff  → G-Dawg · DL9-11-COMMS-01 · advisory", shown)
        self.assertIn("ACK  → Scotty · DL9-11-COMMS-01 · re s1/h1", shown)
        self.assertIn("Handoff  → Scotty · DL9-11-COMMS-02 · advisory", shown)
        self.assertIn("ACK  → G-Dawg · DL9-11-COMMS-02 · re g2/h2", shown)
        self.assertLess(shown.index("Please assess"), shown.index("ACK DL9-11-COMMS-01"))

    def test_wrong_recipients_and_unmatched_acks_are_rejected(self):
        request = self.handoff(SCOTTY, "s1", "h1", "G-Dawg", "Request")
        ref = dict(thread=SCOTTY, turn="s1", item="h1")
        self.fixture.deliver([
            request,
            self.handoff(SCOTTY, "s1", "h2", "Scotty", "to itself"),
            self.handoff(SCOTTY, "s1", "h3", "Owner", "to an unbound recipient"),
            self.ack(GDAWG, "g1", "a1", "Scotty", None, "no reference"),
            self.ack(GDAWG, "g1", "a2", "Scotty", dict(thread=SCOTTY, turn="s1", item="nope"), "missing request"),
            self.ack(GDAWG, "g1", "a3", "Scotty", ref, "wrong exchange", exchange="DL9-11-COMMS-09"),
            self.ack(SCOTTY, "s1", "a4", "G-Dawg", ref, "own request"),
            self.ack(GDAWG, "g1", "a5", "Owner", ref, "wrong ack recipient"),
            self.ack(GDAWG, "g1", "a6", "Scotty", dict(thread=SCOTTY, turn="s0", item="r0"), "routine ref"),
            message(SCOTTY, "s0", "r0", "plain routine message"),
            dict(self.handoff(SCOTTY, "s1", "h4", "G-Dawg", "extra"),
                 handoff=dict(kind="request", exchange="DL9-11-COMMS-01", to="G-Dawg", action="dispatch")),
        ])
        result = self.fixture.ingest()
        self.assertIn("accepted 2", result.stdout)
        self.assertIn("rejected 9", result.stdout)
        self.assertIn("recipient", result.stdout)
        self.assertIn("ACK reference", result.stdout)
        shown = self.fixture.show()
        for text in ("to itself", "unbound recipient", "no reference", "missing request", "wrong exchange",
                     "own request", "wrong ack recipient", "routine ref", "extra"):
            self.assertNotIn(text, shown)

    def test_one_request_and_one_ack_per_exchange_despite_new_native_ids(self):
        ref = dict(thread=SCOTTY, turn="s1", item="h1")
        self.fixture.deliver([
            self.handoff(SCOTTY, "s1", "h1", "G-Dawg", "Please assess"),
            self.handoff(SCOTTY, "s1", "h1b", "G-Dawg", "Please assess"),
            self.handoff(SCOTTY, "s2", "h1c", "G-Dawg", "Different request, same exchange"),
            self.ack(GDAWG, "g1", "a1", "Scotty", ref, "ACK DL9-11-COMMS-01"),
            self.ack(GDAWG, "g1", "a1b", "Scotty", ref, "ACK DL9-11-COMMS-01"),
            self.ack(GDAWG, "g2", "a1c", "Scotty", dict(thread=SCOTTY, turn="s2", item="h1c"), "ACK copy"),
        ])
        result = self.fixture.ingest().stdout
        self.assertIn("accepted 2", result)
        self.assertIn("duplicate 2", result)
        self.assertIn("conflict 1", result)
        self.assertIn("rejected 1", result)  # the ACK of the unretained copy
        self.assertIn("s2/h1c: another request for exchange DL9-11-COMMS-01 is retained", result)

        # A refresh with new native IDs, plus a native replay, adds nothing.
        self.fixture.deliver([
            self.handoff(SCOTTY, "s1", "h1", "G-Dawg", "Please assess"),
            self.handoff(SCOTTY, "s9", "h9", "G-Dawg", "Please assess", 9),
            self.ack(GDAWG, "g9", "a9", "Scotty", ref, "Second ACK", 9),
            self.ack(SCOTTY, "s9", "a10", "G-Dawg", ref, "wrong direction", 9),
        ], captured=utc(40))
        result = self.fixture.ingest().stdout
        self.assertIn("accepted 0", result)
        self.assertIn("replayed 1", result)
        self.assertIn("duplicate 1", result)
        self.assertIn("conflict 1", result)
        self.assertIn("rejected 1", result)

        # Even a ledger that somehow holds a later logical copy shows only the first on reopen.
        ledger = self.fixture.pilot / "ledger.jsonl"
        first = json.loads(ledger.read_text().splitlines()[0])
        ledger.write_text(ledger.read_text() + json.dumps(dict(first, item="h-late", text="late copy")) + "\n")
        for shown in (self.fixture.show(), self.fixture.show()):
            self.assertEqual(shown.count("Handoff  "), 1)
            self.assertEqual(shown.count("ACK  "), 1)
            self.assertIn("re s1/h1", shown)
            for text in ("Different request", "ACK copy", "Second ACK", "wrong direction", "late copy"):
                self.assertNotIn(text, shown)

    def test_retained_ack_must_reference_the_retained_first_request(self):
        # The observed legacy ledger: request h1, a suppressed copy h1b, and an ACK of the hidden copy.
        self.fixture.deliver([self.handoff(SCOTTY, "s1", "h1", "G-Dawg", "Please assess")])
        self.fixture.ingest()
        ledger = self.fixture.pilot / "ledger.jsonl"
        request = json.loads(ledger.read_text().splitlines()[0])
        ack = dict(request, thread=GDAWG, turn="g1", item="a1", at=utc(2), text="ACK of the hidden copy",
                   handoff=dict(kind="ack", exchange="DL9-11-COMMS-01", to="Scotty", ref=[SCOTTY, "s1", "h1b"]))
        malformed = dict(ack, item="a0", text="malformed ACK", handoff=dict(ack["handoff"], ref=[SCOTTY, "s1"]))
        with ledger.open("a") as file:
            for record in (dict(request, item="h1b"), ack, malformed):
                file.write(json.dumps(record) + "\n")
        self.fixture.deliver([self.ack(GDAWG, "g2", "a2", "Scotty", dict(thread=SCOTTY, turn="s1", item="h1"),
                                       "ACK DL9-11-COMMS-01", 3)], captured=utc(40))
        self.assertIn("accepted 1", self.fixture.ingest().stdout)
        for shown in (self.fixture.show(), self.fixture.show()):
            self.assertEqual(shown.count("Handoff  "), 1)
            self.assertEqual(shown.count("ACK  "), 1)
            self.assertIn("re s1/h1\n", shown)
            self.assertIn("ACK DL9-11-COMMS-01", shown)
            self.assertNotIn("hidden copy", shown)
            self.assertNotIn("malformed ACK", shown)
            self.assertLess(shown.index("Please assess"), shown.index("ACK DL9-11-COMMS-01"))

    def test_ack_may_reference_a_request_retained_from_an_earlier_snapshot(self):
        self.fixture.deliver([self.handoff(SCOTTY, "s1", "h1", "G-Dawg", "Request")])
        self.fixture.ingest()
        self.fixture.deliver([self.ack(GDAWG, "g1", "a1", "Scotty", dict(thread=SCOTTY, turn="s1", item="h1"))])
        self.assertIn("accepted 1", self.fixture.ingest().stdout)

    def test_replayed_snapshot_and_reopened_viewer_show_each_retained_record_once(self):
        first = message(SCOTTY, "t1", "i1", "first progress")
        self.fixture.deliver([first])
        self.assertIn("accepted 1", self.fixture.ingest().stdout)
        self.fixture.deliver([first, message(SCOTTY, "t1", "i2", "second progress", 2)], captured=utc(31))
        result = self.fixture.ingest().stdout
        self.assertIn("accepted 1", result)
        self.assertIn("replayed 1", result)
        self.assertIn("replayed 2", self.fixture.ingest().stdout)  # the same snapshot, read again
        opened, reopened = self.fixture.show(), self.fixture.show()
        self.assertEqual(opened, reopened)
        self.assertEqual(opened.count("first progress"), 1)
        self.assertEqual(opened.count("second progress"), 1)

    def test_duplicate_ids_collapse_and_conflicting_updates_never_replace_the_retained_record(self):
        self.fixture.deliver([message(SCOTTY, "t1", "i1", "original"), message(SCOTTY, "t1", "i1", "original")])
        result = self.fixture.ingest().stdout
        self.assertIn("accepted 1", result)
        self.assertIn("duplicate 1", result)
        self.fixture.deliver([message(SCOTTY, "t1", "i1", "edited later")], captured=utc(31))
        result = self.fixture.ingest().stdout
        self.assertIn("conflict 1", result)
        self.assertIn("t1/i1: conflicts with the retained record", result)
        shown = self.fixture.show()
        self.assertEqual(shown.count("original"), 1)
        self.assertNotIn("edited later", shown)

    def test_ambiguous_ids_within_one_snapshot_are_not_retained(self):
        self.fixture.deliver([message(SCOTTY, "t1", "i1", "version A"), message(SCOTTY, "t1", "i1", "version B"),
                              message(GDAWG, "t1", "i1", "same IDs on another thread")])
        result = self.fixture.ingest().stdout
        self.assertIn("accepted 1", result)
        self.assertIn("ambiguous", result)
        shown = self.fixture.show()
        self.assertNotIn("version", shown)
        self.assertIn("same IDs on another thread", shown)

    def test_malformed_thread_values_are_rejected_without_a_traceback(self):
        self.fixture.deliver([dict(message(SCOTTY, "t1", "i1", "list thread"), thread=[SCOTTY]),
                              dict(message(SCOTTY, "t1", "i2", "dict thread"), thread={"id": SCOTTY}),
                              message(SCOTTY, "t1", "i3", "valid")])
        result = self.fixture.ingest()
        self.assertIn("accepted 1 · replayed 0 · duplicate 0 · conflict 0 · rejected 2", result.stdout)
        self.assertNotIn("Traceback", result.stderr)

    def test_binding_with_non_string_threads_fails_closed(self):
        self.fixture.bind(threads={"Scotty": [SCOTTY], "G-Dawg": GDAWG})
        result = self.fixture.run("pilot", "show", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("Traceback", result.stderr)
        self.assertIn("exactly two distinct threads", result.stderr)

    def test_corrupt_complete_ledger_records_are_skipped(self):
        self.fixture.deliver([message(SCOTTY, "t1", "i1", "kept")])
        self.fixture.ingest()
        with (self.fixture.pilot / "ledger.jsonl").open("a") as ledger:
            for corrupt in (dict(thread=[SCOTTY], turn="t", item="i", text="x", at=utc(1)),
                            dict(thread=SCOTTY, turn={"t": 1}, item="i", text="x", at=utc(1)),
                            dict(thread=SCOTTY, turn="t", item=["i"], text="corrupt", at=utc(1))):
                ledger.write(json.dumps(corrupt) + "\n")
        self.fixture.deliver([message(SCOTTY, "t1", "i1", "kept"), message(SCOTTY, "t1", "i2", "later", 2)])
        self.assertIn("accepted 1 · replayed 1", self.fixture.ingest().stdout)
        shown = self.fixture.show()
        self.assertIn("kept", shown)
        self.assertIn("later", shown)
        self.assertNotIn("corrupt", shown)

    def test_the_ingest_lock_must_be_a_private_regular_file(self):
        self.fixture.deliver([message(SCOTTY, "t1", "i1", "locked out")])
        lock = self.fixture.pilot / "ledger.lock"
        elsewhere = self.fixture.home / "elsewhere"
        lock.symlink_to(elsewhere)
        result = self.fixture.ingest(check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ledger.lock", result.stderr)
        self.assertFalse(elsewhere.exists())
        lock.unlink()
        lock.touch(mode=0o644)
        lock.chmod(0o644)
        result = self.fixture.ingest(check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ledger.lock must be a private regular file", result.stderr)
        self.assertNotIn("locked out", self.fixture.show())
        lock.chmod(0o600)
        self.assertIn("accepted 1", self.fixture.ingest().stdout)

    def test_a_torn_ledger_tail_is_skipped_and_later_records_still_land(self):
        self.fixture.deliver([message(SCOTTY, "t1", "i1", "before crash")])
        self.fixture.ingest()
        with (self.fixture.pilot / "ledger.jsonl").open("a") as ledger:
            ledger.write('{"thread": "' + SCOTTY)
        self.fixture.deliver([message(SCOTTY, "t1", "i2", "after crash", 2)])
        self.assertIn("accepted 1", self.fixture.ingest().stdout)
        shown = self.fixture.show()
        self.assertIn("before crash", shown)
        self.assertIn("after crash", shown)

    def follow(self, *args):
        process = subprocess.Popen([sys.executable, str(HELPER), "--project", PROJECT, "follow", *args],
                                   env=self.fixture.env, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        os.set_blocking(process.stdout.fileno(), False)
        self.addCleanup(lambda: (process.kill(), process.wait(), process.stdout.close(), process.stderr.close()))
        process.output = b""

        def until(needle, timeout=15):
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                select.select([process.stdout], [], [], 0.2)
                process.output += process.stdout.read() or b""
                if needle in process.output.decode():
                    return process.output.decode()
            raise AssertionError(f"{needle!r} not seen: {process.output.decode()[-2000:]}")

        def settle():
            time.sleep(2.1)
            process.output += process.stdout.read() or b""
            return process.output.decode()
        process.until, process.settle = until, settle
        return process

    def test_follow_shows_pilot_entries_only_when_opted_in(self):
        self.fixture.deliver([message(SCOTTY, "t1", "i1", "routine progress")])
        self.assertNotIn("routine progress", self.follow().settle())

        live = self.follow("--pilot")
        live.until("routine progress")
        self.fixture.deliver([message(SCOTTY, "t1", "i1", "routine progress"),
                              message(GDAWG, "t2", "i2", "later reply", 2)], captured=utc(31))
        live.until("later reply")
        self.fixture.deliver([message(SCOTTY, "t1", "i1", "routine progress edited")], captured=utc(32))
        text = live.until("conflict")
        text = live.settle()
        self.assertEqual(text.count("routine progress"), 1)
        self.assertEqual(text.count("later reply"), 1)
        self.assertIn("9-11  G-Dawg [codex 00000000]", text)

        self.fixture.deliver([dict(message(SCOTTY, "t9", "i9", "bad"), thread=[SCOTTY])], captured=utc(33))
        live.until("unbound thread")
        self.fixture.deliver([message(GDAWG, "t3", "i3", "after the bad delivery", 3)], captured=utc(34))
        live.until("after the bad delivery")
        self.assertIsNone(live.poll())

        reopened = self.follow("--pilot")
        reopened.until("later reply")
        text = reopened.settle()
        self.assertEqual(text.count("routine progress"), 1)
        self.assertEqual(text.count("later reply"), 1)

    def test_deeply_nested_snapshot_is_refused_without_stopping_the_viewer(self):
        self.fixture.deliver([message(SCOTTY, "t1", "i1", "before nesting")])
        live = self.follow("--pilot")
        live.until("before nesting")
        ledger = (self.fixture.pilot / "ledger.jsonl").read_bytes()
        deep = '{"schema": "ducklab.pilot-snapshot.v1", "items": ' + "[" * 100_000 + "]" * 100_000 + "}"
        self.assertLess(len(deep), 256 * 1024)
        self.fixture.deliver(None, raw=deep)
        text = live.until("snapshot not ingested")
        self.assertIn("nested too deeply", text)
        self.assertNotIn("[[[", text)
        self.assertIsNone(live.poll())
        self.assertEqual((self.fixture.pilot / "ledger.jsonl").read_bytes(), ledger)
        result = self.fixture.ingest(check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("Traceback", result.stderr)
        self.assertIn("nested too deeply", result.stderr)
        self.assertLess(len(result.stderr), 200)
        self.fixture.deliver([message(GDAWG, "t2", "i2", "after a valid replacement", 2)], captured=utc(31))
        live.until("after a valid replacement")
        self.assertIsNone(live.poll())

    def test_deeply_nested_ledger_line_and_binding_fail_safely(self):
        self.fixture.deliver([message(SCOTTY, "t1", "i1", "kept")])
        self.fixture.ingest()
        with (self.fixture.pilot / "ledger.jsonl").open("a") as ledger:
            ledger.write("[" * 50_000 + "]" * 50_000 + "\n")
        self.fixture.deliver([message(SCOTTY, "t1", "i2", "later", 2)], captured=utc(31))
        self.assertIn("accepted 1", self.fixture.ingest().stdout)
        shown = self.fixture.show()
        self.assertIn("kept", shown)
        self.assertIn("later", shown)
        (self.fixture.pilot / "binding.json").write_text("[" * 8000 + "]" * 8000)
        result = self.fixture.run("pilot", "show", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("Traceback", result.stderr)
        self.assertIn("pilot binding", result.stderr)


# A second canonical project's own private conversations (distinct from Ducklab's).
OTHER_LEAD = "11111111-0000-4000-8000-00000000000a"
OTHER_ADVISOR = "11111111-0000-4000-8000-00000000000b"


class ProjectScopeTest(unittest.TestCase):
    """Each canonical project with its own valid private binding has its own ledger; nothing crosses over."""

    def setUp(self):
        self.fixture = Fixture()
        self.addCleanup(self.fixture.cleanup)
        self.other = self.fixture.pilot_dir("other")

    def bind_other(self, **changes):
        self.fixture.bind(at="other", **dict(dict(issue="42", threads={"Lead": OTHER_LEAD, "Advisor": OTHER_ADVISOR}),
                                             **changes))

    def test_a_second_correctly_bound_project_keeps_a_disjoint_ledger(self):
        self.bind_other()
        self.fixture.deliver([message(SCOTTY, "t1", "i1", "ducklab routine progress")])
        self.assertIn("accepted 1", self.fixture.ingest().stdout)
        ducklab_ledger = (self.fixture.pilot / "ledger.jsonl").read_bytes()
        # Native turn and item IDs collide with Ducklab's on purpose.
        self.fixture.deliver([message(OTHER_LEAD, "t1", "i1", "other routine progress"),
                              message(OTHER_ADVISOR, "t2", "i2", "other advice", 2,
                                      handoff=dict(kind="request", exchange="OT42-01", to="Lead"))],
                             project="other", at="other")
        self.assertIn("accepted 2", self.fixture.ingest(project="other").stdout)
        shown = self.fixture.show(project="other")
        self.assertIn("42  Lead [codex 11111111]", shown)
        self.assertIn("Agent  other routine progress", shown)
        self.assertIn("Handoff  → Lead · OT42-01 · advisory", shown)
        self.assertNotIn("ducklab routine progress", shown)
        ducklab = self.fixture.show()
        self.assertIn("9-11  Scotty", ducklab)
        self.assertNotIn("other", ducklab)
        self.assertEqual((self.fixture.pilot / "ledger.jsonl").read_bytes(), ducklab_ledger)
        self.assertTrue((self.other / "ledger.jsonl").exists())
        self.assertIn("replayed 2", self.fixture.ingest(project="other").stdout)

    def test_one_conversation_bound_into_two_projects_fails_closed_in_both(self):
        self.fixture.deliver([message(SCOTTY, "t1", "i1", "ducklab routine progress")])
        self.fixture.ingest()
        self.bind_other(threads={"Lead": SCOTTY, "Advisor": OTHER_ADVISOR})
        self.fixture.deliver([message(SCOTTY, "t1", "i1", "ducklab routine progress")], project="other", at="other")
        for project in ("other", PROJECT):
            for action in ("ingest", "show"):
                result = self.fixture.run("pilot", action, project=project, check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("also bound in another project", result.stderr)
                self.assertNotIn("routine progress", result.stdout)
                self.assertNotIn(SCOTTY, result.stderr)
        self.assertFalse((self.other / "ledger.jsonl").exists())
        # Unbinding it from the second project restores Ducklab alone.
        self.bind_other()
        self.assertIn("ducklab routine progress", self.fixture.show())

    def test_misrouted_ledger_snapshot_and_binding_fail_closed(self):
        self.fixture.deliver([message(SCOTTY, "t1", "i1", "ducklab routine progress")])
        self.fixture.ingest()
        legacy = dict(thread=GDAWG, turn="t0", item="i0", source="G-Dawg", at=utc(0), text="ducklab legacy record",
                      handoff=None, digest="0" * 64)  # written before records named their project
        with (self.fixture.pilot / "ledger.jsonl").open("a") as ledger:
            ledger.write(json.dumps(legacy) + "\n")
        self.assertIn("ducklab legacy record", self.fixture.show())  # Ducklab's own legacy ledger stays readable
        # Ducklab's binding and ledger are copied into the other project, and the threads moved there.
        (self.other / "ledger.jsonl").write_bytes((self.fixture.pilot / "ledger.jsonl").read_bytes())
        (self.fixture.pilot / "binding.json").unlink()
        self.bind_other(threads={"Scotty": SCOTTY, "G-Dawg": GDAWG})
        shown = self.fixture.show(project="other")
        self.assertNotIn("ducklab", shown)
        # A Ducklab snapshot delivered to the other project is rejected whole.
        self.fixture.deliver([message(SCOTTY, "t2", "i2", "ducklab misrouted")], at="other")
        result = self.fixture.ingest(project="other", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("another project", result.stderr)
        self.assertNotIn("misrouted", self.fixture.show(project="other"))
        # A Ducklab binding copied into the other project opens nothing there.
        self.fixture.bind(at="other", project=PROJECT)
        result = self.fixture.run("pilot", "show", project="other", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("pilot binding must name project other", result.stderr)


REPORT = "a1b2c3d4e5f6"
RUN = "0123456789ab"


def seed_project_stores(fixture):
    """Synthetic Activity, Build & Test and Reports for the ducklab project, plus one ingested pilot item."""
    data = fixture.data
    (data / "reports").mkdir()
    (data / "runs").mkdir()
    events = [dict(at=1767290400.5, issue="8", actor="Scotty", kind="report", message=f"{REPORT} · Parking receipt"),
              dict(at=1767290460.0, issue="9-11", actor="Writer", kind="progress",
                   message="RAW-ACTIVITY-BODY /home/someone token=" + "x" * 20)]
    (data / "activity.jsonl").write_text("".join(json.dumps(event) + "\n" for event in events) + '{"torn')
    (data / "build.log").write_text(
        f"[2026-01-01 12:00:00 CST] 9-11 Writer {RUN} cwd /home/someone/ducklab\n"
        f"[2026-01-01 12:00:00 CST] 9-11 Writer {RUN} $ sh -c 'RAW-SHELL-COMMAND'\n"
        f"  9-11 Writer {RUN} | RAW-LOG-OUTPUT\n"
        f"[2026-01-01 12:00:02 CST] 9-11 Writer {RUN} PASS · exit 0 · 2.1s\n"
        f"[2026-01-01 12:05:00 CST] 9-11 Writer ba9876543210 $ false\n"
        f"[2026-01-01 12:05:01 CST] 9-11 Writer ba9876543210 FAIL · exit 1 · 0.4s\n")
    for source in (data / "activity.jsonl", data / "build.log"):
        source.chmod(0o600)  # canonical Activity and Build & Test logs are private
    (data / "runs" / f"{RUN}.log").write_text("RAW-LOG-OUTPUT\n")
    report = data / "reports" / f"{REPORT}.md"
    report.write_text(f"> Report `{REPORT}` · 8 · Scotty · 2026-01-01 10:05:03 CST\n\n# Ducklab #8 · Parking receipt\n\n"
                      "Parked cleanly.\n")
    (data / "reports" / "fedcba987654.md").write_text(
        "> Report `fedcba987654` · 8 · Scotty · 2026-01-01 10:06:00 CST\n\n# Private\n\nmail someone@example.com\n")
    fixture.deliver([message(SCOTTY, "t1", "i1", "routine progress", 1),
                     message(GDAWG, "g1", "i2", "Please review", 2,
                             handoff=dict(kind="request", exchange="DL9-11-COMMS-01", to="Scotty"))])
    fixture.ingest()
    return hashlib.sha256(report.read_bytes()).hexdigest()


def tree(*roots):
    """Every path under ROOTS with its type, size, modification time and inode."""
    seen = {}
    for root in roots:
        for path in [root, *root.rglob("*")]:
            status = path.lstat()
            seen[str(path)] = (status.st_mode, status.st_size, status.st_mtime_ns, status.st_ino)
    return seen


class ProjectionTest(unittest.TestCase):
    def setUp(self):
        self.fixture = Fixture()
        self.addCleanup(self.fixture.cleanup)
        self.digest = seed_project_stores(self.fixture)

    def project(self, *args, check=True, project=PROJECT):
        return self.fixture.run("projection", "--report", REPORT, *args, check=check, project=project)

    def test_envelope_carries_identity_freshness_and_only_safe_fields(self):
        before = tree(self.fixture.home / ".local", self.fixture.home / PROJECT)
        output = self.project("--report-sha256", self.digest).stdout
        self.assertEqual(before, tree(self.fixture.home / ".local", self.fixture.home / PROJECT))
        envelope = json.loads(output)
        self.assertEqual(envelope["schema"], "ducklab.projection.v1")
        self.assertEqual(envelope["project"], PROJECT)
        self.assertRegex(envelope["captured_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertRegex(envelope["generator"]["sha256"], r"^[0-9a-f]{64}$")
        report = envelope["report"]
        self.assertEqual((report["id"], report["sha256"], report["issue"], report["actor"]),
                         (REPORT, self.digest, "8", "Scotty"))
        self.assertEqual(report["title"], "Ducklab #8 · Parking receipt")
        self.assertEqual(report["published_at"], "2026-01-01T16:05:03Z")
        self.assertNotIn("body", report)
        self.assertEqual(envelope["activity"]["latest_at"], "2026-01-01T18:01:00Z")
        self.assertEqual(envelope["activity"]["events"][0],
                         dict(at="2026-01-01T18:00:00Z", issue="8", actor="Scotty", kind="report", report_id=REPORT))
        self.assertEqual(envelope["build"]["runs"][0],
                         dict(run=RUN, issue="9-11", actor="Writer", started_at="2026-01-01T18:00:00Z",
                              finished_at="2026-01-01T18:00:02Z", result="PASS", exit=0, seconds=2.1))
        self.assertEqual(envelope["build"]["runs"][1]["result"], "FAIL")
        pilot = envelope["agent_output"]
        self.assertEqual(pilot["snapshot_captured_at"], utc(30))
        self.assertEqual(pilot["entries"][0], dict(at=utc(1), source="Scotty", kind="message", turn="t1", item="i1",
                                                   text="routine progress"))
        self.assertEqual(pilot["entries"][1]["kind"], "handoff")
        self.assertEqual(pilot["entries"][1]["to"], "Scotty")
        for raw in ("RAW-ACTIVITY-BODY", "RAW-SHELL-COMMAND", "RAW-LOG-OUTPUT", "/home/someone", "token=",
                    SCOTTY, GDAWG, "Parked cleanly"):
            self.assertNotIn(raw, output)

    def test_report_body_only_when_selected_and_private_bodies_are_refused(self):
        body = json.loads(self.project("--report-body", "--report-sha256", self.digest).stdout)["report"]["body"]
        self.assertIn("Parked cleanly.", body)
        private = hashlib.sha256((self.fixture.data / "reports" / "fedcba987654.md").read_bytes()).hexdigest()
        refused = self.fixture.run("projection", "--report", "fedcba987654", "--report-body",
                                   "--report-sha256", private, check=False)
        self.assertNotEqual(refused.returncode, 0)
        self.assertEqual(refused.stdout, "")
        self.assertIn("sensitive or identifying", refused.stderr)
        self.assertNotIn("example.com", refused.stderr)

    def test_wrong_report_digest_project_or_link_produces_no_projection(self):
        self.fixture.home.joinpath(".local/state/ducklab/projects/other/reports").mkdir(parents=True)
        cases = [
            (("projection", "--report", "000000000000"), PROJECT, "no report"),
            (("projection", "--report", "../" + REPORT), PROJECT, "report ID"),
            (("projection", "--report", REPORT, "--report-sha256", "0" * 64), PROJECT, "digest"),
            (("projection", "--report", REPORT), "other", "only for project ducklab"),
        ]
        link = self.fixture.data / "reports" / "abcdefabcdef.md"
        link.symlink_to(self.fixture.data / "reports" / f"{REPORT}.md")
        cases.append((("projection", "--report", "abcdefabcdef"), PROJECT, "symbolic link"))
        for args, project, reason in cases:
            with self.subTest(args=args, project=project):
                result = self.fixture.run(*args, project=project, check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")
                self.assertIn(reason, result.stderr)

    def test_report_body_needs_the_approved_digest(self):
        result = self.project("--report-body", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertIn("--report-body needs --report-sha256", result.stderr)
        self.assertNotIn("body", json.loads(self.project().stdout)["report"])  # metadata-only lookup still works

    def test_exporter_refuses_shared_or_linked_activity_and_build_sources(self):
        data = self.fixture.data
        for name in ("activity.jsonl", "build.log"):
            with self.subTest(source=name):
                (data / name).chmod(0o640)
                result = self.project(check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")
                self.assertIn(f"{name} must be a private regular file", result.stderr)
                (data / name).chmod(0o600)
        (data / "build.log").rename(data / "build.real")
        (data / "build.log").symlink_to(data / "build.real")
        result = self.project(check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertIn("symbolic link", result.stderr)

    def test_projection_needs_an_explicit_project(self):
        result = subprocess.run([sys.executable, str(HELPER), "projection", "--report", REPORT],
                                env=self.fixture.env, capture_output=True, text=True, timeout=60)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("--project", result.stderr)

    def test_launcher_read_commands_leave_the_source_unchanged(self):
        bin_dir = self.fixture.home / ".local/bin"
        bin_dir.mkdir(parents=True)
        (bin_dir / "ducklab-agent-output").symlink_to(HELPER)
        before = tree(self.fixture.data, self.fixture.home / PROJECT)
        for args in (["agent-output", "projection", "--report", REPORT], ["reports"], ["report", REPORT, "--raw"],
                     ["build-log", RUN], ["agent-output", "pilot", "show"]):
            with self.subTest(args=args):
                result = subprocess.run([str(LAUNCHER), "--project", PROJECT, *args], env=self.fixture.env,
                                        capture_output=True, text=True, timeout=60)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(before, tree(self.fixture.data, self.fixture.home / PROJECT))


if __name__ == "__main__":
    unittest.main()
