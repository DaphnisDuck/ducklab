"""Black-box tests for bin/ducklab-agent-output against synthetic transcripts only."""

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
from unittest import mock
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader

HELPER = Path(__file__).resolve().parent.parent / "bin" / "ducklab-agent-output"
PROJECT = "sample"
SESSION = "0123abcd-0000-4000-8000-000000000001"
OTHER = "0123abcd-0000-4000-8000-000000000002"


def stamp(second):
    return f"2026-01-01T12:{second // 60 % 60:02d}:{second % 60:02d}.000Z"


class Fixture:
    """A throwaway HOME with one project checkout and enrolled synthetic sessions."""

    def __init__(self):
        self.home = Path(tempfile.mkdtemp(prefix="ducklab-test-"))
        self.repo = self.home / PROJECT
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        self.transcripts = self.home / ".claude/projects" / f"-{PROJECT}"
        self.transcripts.mkdir(parents=True)
        self.clock = 0
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith(("HERDR_", "GIT_", "DUCKLAB_"))}
        self.env.update(HOME=str(self.home), TERM="xterm")

    def cleanup(self):
        shutil.rmtree(self.home, ignore_errors=True)

    def transcript(self, session=SESSION):
        return self.transcripts / f"{session}.jsonl"

    def write(self, row, session=SESSION, newline=True, path=None):
        path = path or self.transcript(session)
        with path.open("a") as file:
            file.write(json.dumps(row) + ("\n" if newline else ""))

    def raw(self, text, session=SESSION):
        with self.transcript(session).open("a") as file:
            file.write(text)

    def row(self, kind, content, **extra):
        self.clock += 1
        return dict(type=kind, timestamp=stamp(self.clock), cwd=str(self.repo),
                    message=dict(role=kind, content=content), **extra)

    def say(self, text, session=SESSION, **kwargs):
        self.write(self.row("assistant", [dict(type="text", text=text)]), session, **kwargs)

    def bash(self, command, ident, stdout="", stderr="", content=None, session=SESSION, error=False):
        self.write(self.row("assistant", [dict(type="tool_use", id=ident, name="Bash",
                                               input=dict(command=command))]), session)
        result = dict(type="tool_result", tool_use_id=ident, content=content if content is not None else stdout,
                      is_error=error)
        self.write(self.row("user", [result], toolUseResult=dict(stdout=stdout, stderr=stderr)), session)

    def enroll(self, session=SESSION, issue="#1", actor="claude-a"):
        if not self.transcript(session).exists():
            self.say("hello", session)
        self.run("enroll", issue, actor, session)

    def run(self, *args, check=True):
        result = subprocess.run([sys.executable, str(HELPER), "--project", PROJECT, *args], env=self.env,
                                capture_output=True, text=True, timeout=60)
        if check and result.returncode:
            raise AssertionError(result.stderr)
        return result


class Follow:
    """Run `follow` with a non-terminal stdout and collect what it prints."""

    def __init__(self, fixture):
        self.process = subprocess.Popen([sys.executable, str(HELPER), "--project", PROJECT, "follow"],
                                        env=fixture.env, stdin=subprocess.DEVNULL,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        os.set_blocking(self.process.stdout.fileno(), False)
        self.output = b""

    def until(self, needle, timeout=15):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            select.select([self.process.stdout], [], [], 0.2)
            self.output += self.process.stdout.read() or b""
            if needle in self.text:
                return self.text
            if self.process.poll() is not None:
                break
        raise AssertionError(f"{needle!r} not seen; output:\n{self.text[-3000:]}\n"
                             f"stderr: {self.process.stderr.read() if self.process.poll() is not None else ''}")

    def settle(self, polls=3):
        time.sleep(0.6 * polls + 0.3)
        self.output += self.process.stdout.read() or b""
        return self.text

    @property
    def text(self):
        return self.output.decode(errors="replace")

    def stop(self):
        self.process.kill()
        self.process.wait()
        self.process.stdout.close()
        self.process.stderr.close()


def large_output(count=2200):
    """Bash stdout whose JSONL record is larger than 2 MiB, ending in a final marker."""
    return "\n".join(f"LARGE-{index:04d} " + "w" * 1000 for index in range(count))


def numbered(prefix, count):
    return "\n".join(f"{prefix} line {index:03d}" for index in range(1, count + 1))


class AgentOutputTest(unittest.TestCase):
    def setUp(self):
        self.fixture = Fixture()
        self.addCleanup(self.fixture.cleanup)

    def follow(self):
        follow = Follow(self.fixture)
        self.addCleanup(follow.stop)
        return follow

    def test_show_replays_long_agent_text_without_clipping(self):
        self.fixture.enroll()
        self.fixture.say(numbered("agent", 20) + "\n" + "x" * 5000)
        output = self.fixture.run("show", SESSION[:8]).stdout
        self.assertIn("agent line 019", output)
        self.assertIn("agent line 020", output)
        self.assertIn("x" * 5000, output)
        self.assertNotIn("more in the native session", output)

    def test_show_replays_long_stdout_and_stderr_without_clipping(self):
        self.fixture.enroll()
        self.fixture.bash("make check", "toolu_1", stdout=numbered("out", 40), stderr=numbered("err", 40))
        self.fixture.bash("make quiet", "toolu_2", stdout=numbered("solo", 30) + "\n" + "y" * 3000)
        output = self.fixture.run("show", SESSION[:8]).stdout
        for needle in ("out line 040", "err line 040", "solo line 030", "y" * 3000):
            self.assertIn(needle, output)
        self.assertLess(output.index("out line 040"), output.index("stderr"))
        self.assertNotIn("more in the native session", output)

    def persisted(self, ident, path, body=None):
        if body is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body)
        preview = (f"<persisted-output>\nOutput too large (60KB). Full output saved to: {path}\n\n"
                   f"Preview (first 2KB):\nbig line 001\n...\n</persisted-output>")
        self.fixture.bash("make big", ident, stdout=preview, content=preview)

    def test_show_replays_output_claude_persisted_to_a_file(self):
        self.fixture.enroll()
        results = self.fixture.transcript().with_suffix("") / "tool-results"
        self.persisted("toolu_1", results / "kept.txt", numbered("big", 3000))
        self.persisted("toolu_2", results / "expired.txt")
        outside = self.fixture.home / "outside.txt"
        outside.write_text("outside secret line")
        self.persisted("toolu_3", outside)
        output = self.fixture.run("show", SESSION[:8]).stdout
        self.assertIn("big line 3000", output)
        self.assertIn(f"Full output saved to: {results / 'expired.txt'}", output)
        self.assertNotIn("outside secret line", output)

    def test_persisted_output_still_withholds_credentials(self):
        self.fixture.enroll()
        path = self.fixture.transcript().with_suffix("") / "tool-results" / "leak.txt"
        self.persisted("toolu_1", path, numbered("big", 100) + "\nAPI_KEY=abc\n")
        output = self.fixture.run("show", SESSION[:8]).stdout
        self.assertIn("[output withheld: possible credential]", output)
        self.assertNotIn("big line 050", output)

    def test_logged_commands_stay_routed_to_build_and_test(self):
        self.fixture.enroll()
        logged = "\n".join(["[2026-01-01 06:00:05 CST] #1 claude-a 0123456789ab $ make test",
                            *(f"[2026-01-01 06:00:05 CST] #1 claude-a 0123456789ab test output {n}" for n in range(40)),
                            "[2026-01-01 06:00:06 CST] #1 claude-a 0123456789ab PASS · exit 0 · 1.0s"])
        self.fixture.bash("ducklab-project log '#1' claude-a -- make test", "toolu_1", stdout=logged)
        build = self.fixture.home / ".local/state/ducklab/projects" / PROJECT / "build.log"
        build.write_text("[2026-01-01 06:00:07 CST] #2 codex-b fedcba987654 $ make lint\n")
        output = self.fixture.run("show", SESSION[:8]).stdout
        self.assertIn("PASS · exit 0 · 1.0s · Build & Test 0123456789ab", output)
        self.assertNotIn("test output 39", output)
        follow = self.follow()
        self.assertIn("$ make lint · Build & Test fedcba987654", follow.until("make lint"))

    def test_follow_streams_long_live_entries_in_full(self):
        self.fixture.enroll()
        follow = self.follow()
        follow.until("Agent  hello")
        self.fixture.say(numbered("live", 20))
        self.fixture.bash("make check", "toolu_1", stdout=numbered("out", 40), stderr=numbered("err", 40))
        self.fixture.say("z" * 300_000 + " end-of-huge")
        text = follow.until("end-of-huge")
        for needle in ("live line 019", "live line 020", "out line 040", "err line 040"):
            self.assertIn(needle, text)
        self.assertNotIn("more in the native session", text)

    def test_follow_startup_tail_counts_complete_entries_and_points_to_history(self):
        self.fixture.enroll()  # entry 1: "hello"
        self.fixture.write(self.fixture.row("assistant", [dict(type="tool_use", id="toolu_old", name="Bash",
                                                               input=dict(command="make slow"))]))
        for index in range(1, 101):
            self.fixture.say(f"older entry {index:03d} " + "p" * 4000)
        self.fixture.write(self.fixture.row("user", [dict(type="tool_result", tool_use_id="toolu_old",
                                                          content="slow-result-done")]))
        self.fixture.say("q" * 300_000 + " final-huge")
        follow = self.follow()
        text = follow.until("final-huge")
        # 104 entries in all; the newest 65 are shown and the 39 before them are one keypress away.
        self.assertIn("[39 earlier entries", text)
        self.assertIn("slow-result-done", text)  # its command was recorded > 256 KB earlier
        self.assertIn("older entry 100", text)
        self.assertIn("older entry 038", text)
        self.assertNotIn("older entry 037", text)
        self.assertNotIn("Agent  hello", text)

    def test_follow_waits_for_partial_records_and_never_repeats(self):
        self.fixture.enroll()
        follow = self.follow()
        follow.until("Agent  hello")
        self.fixture.say("partial-record-body", newline=False)
        self.assertNotIn("partial-record-body", follow.settle())
        self.fixture.raw("\n")
        follow.until("partial-record-body")
        self.fixture.say("after-partial")
        text = follow.until("after-partial")
        text = follow.settle()
        self.assertEqual(text.count("partial-record-body"), 1)
        self.assertEqual(text.count("Agent  hello"), 1)

    def test_follow_merges_every_enrolled_source_once(self):
        self.fixture.enroll(SESSION, "#1", "claude-a")
        self.fixture.enroll(OTHER, "#2", "claude-b")
        child = self.fixture.transcript().with_suffix("") / "subagents" / "agent-abc123.jsonl"
        child.parent.mkdir(parents=True)
        follow = self.follow()
        follow.until("#2  claude-b")
        self.fixture.say("from-first")
        self.fixture.say("from-second", OTHER)
        self.fixture.write(self.fixture.row("assistant", [dict(type="text", text="from-child")]), path=child)
        follow.until("from-child")
        text = follow.settle()
        for needle in ("from-first", "from-second", "from-child"):
            self.assertEqual(text.count(needle), 1, needle)
        self.assertIn("#2  claude-b [0123abcd]\n  Agent  from-second", text)

    def test_show_replays_a_record_larger_than_two_mebibytes(self):
        self.fixture.enroll()
        self.fixture.bash("make large", "toolu_1", stdout=large_output())
        self.fixture.say("COMPLETE-END")
        self.assertGreater(self.fixture.transcript().stat().st_size, 2 * 1024 * 1024)
        output = self.fixture.run("show", SESSION[:8]).stdout
        for needle in ("LARGE-0000", "LARGE-2199", "COMPLETE-END"):
            self.assertEqual(output.count(needle), 1, needle)

    def test_enroll_reads_a_very_large_first_record(self):
        self.fixture.write(self.fixture.row("assistant", [dict(type="text", text="v" * 3_000_000)]))
        self.fixture.enroll()
        self.assertIn("v" * 3_000_000, self.fixture.run("show", SESSION[:8]).stdout)

    def test_follow_reads_a_large_record_appended_in_several_writes(self):
        self.fixture.enroll()
        follow = self.follow()
        follow.until("Agent  hello")
        self.fixture.write(self.fixture.row("assistant", [dict(type="tool_use", id="toolu_1", name="Bash",
                                                               input=dict(command="make large"))]))
        follow.until("make large")
        line = json.dumps(self.fixture.row("user", [dict(type="tool_result", tool_use_id="toolu_1",
                                                         content=large_output())],
                                           toolUseResult=dict(stdout=large_output(), stderr="")))
        self.assertGreater(len(line), 4 * 1024 * 1024)
        pieces = range(0, len(line), 700_000)
        for begin in pieces:
            self.fixture.raw(line[begin:begin + 700_000])
            if begin in (pieces[1], pieces[-1]):
                self.assertNotIn("LARGE-0000", follow.settle(2))
        self.fixture.raw("\n")
        self.fixture.say("COMPLETE-END")
        text = follow.until("COMPLETE-END")
        text = follow.settle()
        for needle in ("LARGE-0000", "LARGE-2199", "COMPLETE-END", "Agent  hello"):
            self.assertEqual(text.count(needle), 1, needle)
        self.assertLess(text.index("LARGE-2199"), text.index("COMPLETE-END"))

    def test_follow_restarts_when_a_transcript_is_replaced_during_a_partial_record(self):
        self.fixture.enroll()
        follow = self.follow()
        follow.until("Agent  hello")
        self.fixture.say("stale-partial " + "s" * 3_000_000, newline=False)
        follow.settle(2)
        replacement = self.fixture.transcript().with_suffix(".new")
        self.fixture.write(self.fixture.row("assistant", [dict(type="text", text="fresh-start")]), path=replacement)
        replacement.replace(self.fixture.transcript())
        self.assertIn("fresh-start", follow.until("fresh-start"))
        self.fixture.transcript().write_text("")  # truncated in place
        self.fixture.say("after-truncate")
        text = follow.until("after-truncate")
        self.assertNotIn("stale-partial", text)
        self.assertEqual(text.count("fresh-start"), 1)


def excerpt(text, limit=30_000):
    """What Claude keeps as structured stdout for a persisted output: its start, cut at a line."""
    return text if len(text) <= limit else text[:limit].rsplit("\n", 1)[0]


class PersistedOutputTest(unittest.TestCase):
    """Bash output Claude moved to SESSION/tool-results/, recorded the way installed Claude records it."""

    def setUp(self):
        self.fixture = Fixture()
        self.addCleanup(self.fixture.cleanup)
        self.fixture.enroll()
        self.results = self.fixture.transcript().with_suffix("") / "tool-results"
        self.results.mkdir(parents=True)

    def saved(self, name, body, root=None):
        path = (root or self.results) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)
        return path

    def record(self, ident, path, full, *, stdout=None, stderr="", structured=True, size=None, marker=None,
               command="make big", ends=False):
        """A production-shaped tool_use / tool_result pair for a Bash output persisted to `path`."""
        size = len(full.encode()) if size is None else size
        if stdout is None:
            stdout = excerpt(full)
        marker = marker or f"Output too large ({size / 1024:.1f}KB). Full output saved to: {path}"
        preview = "\n".join(full.splitlines()[:20])
        content = f"<persisted-output>\n{marker}\n\nPreview (first 2KB):\n{preview}\n...\n</persisted-output>"
        session = dict(parentUuid=None, isSidechain=False, userType="external", sessionId=SESSION,
                       version="2.1.0", gitBranch="main")
        self.fixture.write(self.fixture.row("assistant", [dict(type="tool_use", id=ident, name="Bash",
                                                               input=dict(command=command, description="run"))],
                                            uuid=f"{ident}-use", **session))
        response = dict(stdout=stdout, stderr=stderr, interrupted=False, isImage=False, noOutputExpected=False)
        if structured:
            response.update(persistedOutputPath=str(path), persistedOutputSize=size)
            if ends:
                response["stdoutHoldsOutputEnd"] = True
        self.fixture.write(self.fixture.row("user", [dict(tool_use_id=ident, type="tool_result", content=content,
                                                          is_error=False)],
                                            uuid=f"{ident}-result", toolUseResult=response, **session))

    def show(self):
        return self.fixture.run("show", SESSION[:8]).stdout

    def test_structured_path_shows_every_line_instead_of_the_stdout_excerpt(self):
        full = numbered("big", 5000)
        path = self.saved("b1x2y3z4w.txt", full)
        self.record("toolu_1", path, full)
        output = self.show()
        self.assertLess(len(excerpt(full)), len(full))
        self.assertNotIn("big line 5000", excerpt(full))
        for needle in ("big line 001", "big line 2500", "big line 5000"):
            self.assertEqual(output.count(needle), 1, needle)
        self.assertNotIn("Preview (first 2KB)", output)
        self.assertNotIn("not retained", output)
        self.assertNotIn("kept only", output)

    def test_stdout_holding_its_end_is_replaced_by_the_whole_file_once(self):
        full = numbered("end", 5000)
        path = self.saved("ends.txt", full)
        lines = full.splitlines()
        stdout = "\n".join(lines[:200] + ["[... 4797 lines omitted ...]"] + lines[-3:])
        self.record("toolu_1", path, full, stdout=stdout, ends=True)
        output = self.show()
        self.assertEqual(output.count("end line 5000"), 1)
        self.assertEqual(output.count("end line 2500"), 1)
        self.assertNotIn("omitted", output)

    def test_content_marker_is_the_fallback_without_structured_metadata(self):
        full = numbered("fallback", 5000)
        path = self.saved("fallback.txt", full)
        self.record("toolu_1", path, full, structured=False)
        output = self.show()
        self.assertEqual(output.count("fallback line 5000"), 1)
        self.assertNotIn("Preview (first 2KB)", output)

    def test_content_marker_is_the_fallback_when_the_structured_path_is_unusable(self):
        full = numbered("second", 5000)
        path = self.saved("second.txt", full)
        self.record("toolu_1", path, full)
        self.fixture.transcript().write_text(self.fixture.transcript().read_text().replace(
            f'"persistedOutputPath": "{path}"', '"persistedOutputPath": "/elsewhere/x.txt"'))
        self.assertEqual(self.show().count("second line 5000"), 1)

    def test_temporary_task_file_named_in_stdout_is_never_read(self):
        """Above 8 MiB, structured stdout names a temporary task file outside the project."""
        temporary = self.fixture.home / "tmp/claude-1000/tasks/b1x2y3z4w.output"
        full = numbered("huge", 5000)
        self.saved(temporary.name, "temporary secret line\n", root=temporary.parent)
        stdout = (excerpt(full, 2000) + f"\n\nOutput truncated (9000 KB total). Full output saved to: {temporary}")
        path = self.saved("b1x2y3z4w.txt", full)
        self.record("toolu_1", path, full, stdout=stdout, size=9_216_000)
        self.record("toolu_2", self.results / "gone.txt", full, stdout=stdout, size=9_216_000)
        output = self.show()
        self.assertEqual(output.count("huge line 5000"), 1)
        self.assertNotIn("temporary secret line", output)
        # The second result's retained file is gone: say so and show the transcript excerpt, not the temp file.
        self.assertIn(f"[Full output (9,216,000 bytes) not retained: the saved file is missing", output)
        self.assertIn(f"Full output saved to: {temporary}", output)

    def test_ordinary_output_mentioning_a_saved_file_is_shown_as_is(self):
        mention = f"grep result: Full output saved to: {self.results / 'other.txt'}"
        self.fixture.bash("grep -r saved .", "toolu_1", stdout=mention)
        output = self.show()
        self.assertIn(mention, output)
        self.assertNotIn("not retained", output)

    def test_missing_file_is_marked_and_the_excerpt_is_shown(self):
        full = numbered("lost", 5000)
        self.record("toolu_1", self.results / "lost.txt", full)
        output = self.show()
        self.assertIn(f"[Full output (", output)
        self.assertIn("not retained: the saved file is missing", output)
        self.assertIn("transcript excerpt follows]", output)
        self.assertIn("lost line 001", output)
        self.assertNotIn("lost line 5000", output)

    def test_files_of_another_session_or_outside_are_not_read(self):
        other = self.fixture.transcripts / OTHER / "tool-results"
        foreign = self.saved("foreign.txt", "foreign secret line\n", root=other)
        project = self.fixture.home / ".claude/projects/-other/" / SESSION / "tool-results"
        elsewhere = self.saved("project.txt", "other project secret line\n", root=project)
        outside = self.saved("outside.txt", "outside secret line\n", root=self.fixture.home)
        for index, path in enumerate((foreign, elsewhere, outside, self.results / ".." / ".." / OTHER /
                                      "tool-results" / "foreign.txt")):
            self.record(f"toolu_{index}", path, numbered(f"excerpt{index}", 50))
        output = self.show()
        for secret in ("foreign secret line", "other project secret line", "outside secret line"):
            self.assertNotIn(secret, output)
        self.assertEqual(output.count("not in this session's tool results"), 4)
        self.assertIn("excerpt3 line 050", output)

    def test_symlinks_cannot_stand_in_for_the_results_root_or_a_file(self):
        other = self.fixture.transcripts / OTHER / "tool-results"
        self.saved("linked.txt", "linked secret line\n", root=other)
        # The results folder itself is a link to another session's results.
        self.results.rmdir()
        self.results.symlink_to(other)
        self.record("toolu_1", self.results / "linked.txt", numbered("rootlink", 50))
        output = self.show()
        self.assertNotIn("linked secret line", output)
        self.assertIn("is behind a symbolic link", output)
        self.assertIn("rootlink line 050", output)
        # A file in the real results folder is a link to another session's file.
        self.results.unlink()
        self.results.mkdir()
        (self.results / "file.txt").symlink_to(other / "linked.txt")
        self.record("toolu_2", self.results / "file.txt", numbered("filelink", 50))
        output = self.show()
        self.assertNotIn("linked secret line", output)
        self.assertIn("the saved file is a symbolic link or unreadable", output)
        self.assertIn("filelink line 050", output)
        # The session folder is a link to a folder elsewhere in the transcripts.
        session = self.fixture.transcript().with_suffix("")
        moved = self.fixture.transcripts / "moved"
        self.saved("moved.txt", "moved secret line\n", root=moved / "tool-results")
        shutil.rmtree(session)
        session.symlink_to(moved)
        self.record("toolu_3", self.results / "moved.txt", numbered("sessionlink", 50))
        output = self.show()
        self.assertNotIn("moved secret line", output)
        self.assertIn("sessionlink line 050", output)

    def test_stderr_is_kept_beside_the_full_file(self):
        full = numbered("both", 5000)
        path = self.saved("both.txt", full)
        self.record("toolu_1", path, full, stderr="warning: deprecated flag")
        output = self.show()
        self.assertEqual(output.count("both line 5000"), 1)
        self.assertLess(output.index("both line 5000"), output.index("stderr"))
        self.assertIn("warning: deprecated flag", output)

    def test_filters_still_apply_to_the_full_file(self):
        full = numbered("leak", 5000) + "\nAPI_KEY=abc"
        path = self.saved("leak.txt", full)
        self.record("toolu_1", path, full)
        secret = self.saved("secret.txt", numbered("secret", 5000))
        self.record("toolu_2", secret, numbered("secret", 5000), command="gh auth token")
        output = self.show()
        self.assertIn("[output withheld: possible credential]", output)
        self.assertNotIn("leak line 5000", output)
        self.assertIn("[result withheld: credential-related command]", output)
        self.assertNotIn("secret line", output)

    def test_logged_commands_route_to_build_and_test_using_the_full_file(self):
        lines = ["[2026-01-01 06:00:05 CST] #1 claude-a 0123456789ab $ make test",
                 *(f"[2026-01-01 06:00:05 CST] #1 claude-a 0123456789ab test output {n:04d} " + "t" * 60
                   for n in range(5000)),
                 "[2026-01-01 06:00:06 CST] #1 claude-a 0123456789ab FAIL · exit 2 · 9.5s"]
        full = "\n".join(lines)
        path = self.saved("logged.txt", full)
        self.record("toolu_1", path, full, command="ducklab-project log '#1' claude-a -- make test")
        output = self.show()
        self.assertIn("FAIL · exit 2 · 9.5s · Build & Test 0123456789ab", output)
        self.assertNotIn("test output", output)

    def test_truncation_is_reported_from_metadata(self):
        full = numbered("cut", 5000)
        path = self.saved("cut.txt", full)
        marker = f"Output exceeded the 64MB persist limit; only the first 64MB were saved to: {path}"
        self.record("toolu_1", path, full, size=70 * 1024 * 1024, marker=marker)
        output = self.show()
        self.assertEqual(output.count("cut line 5000"), 1)
        self.assertIn(f"[Claude kept only the first {len(full.encode()):,} of this output's 73,400,320 bytes]", output)

    def test_truncation_is_reported_from_the_marker_without_metadata(self):
        full = numbered("markcut", 5000)
        path = self.saved("markcut.txt", full)
        marker = f"Output exceeded the 64MB persist limit; only the first 64MB were saved to: {path}"
        self.record("toolu_1", path, full, structured=False, marker=marker)
        output = self.show()
        self.assertEqual(output.count("markcut line 5000"), 1)
        self.assertIn("[Claude recorded that this output exceeded its 64MB persist limit; "
                      "only the first 64MB were kept]", output)


    def test_notices_never_echo_untrusted_metadata(self):
        """Fallback notices omit the recorded path; invalid paths and marker text degrade safely."""
        full = numbered("meta", 50)
        hostile = self.results / "api_key=abc\x1b[31m.txt"  # missing, credential-shaped, with ESC
        self.record("toolu_1", hostile, full, stdout=numbered("meta", 20), stderr="warn: kept")
        self.record("toolu_2", str(self.results / "nul\x00.txt"), full, stdout=numbered("meta", 20))
        cut = self.saved("cut.txt", full)
        self.record("toolu_3", cut, full, structured=False,
                    marker=f"Output exceeded the 64\x1b[2JMB persist limit; only the first 64MB were saved to: {cut}")
        output = self.show()
        self.assertNotIn("\x1b", output)
        self.assertNotIn("api_key", output)
        self.assertIn("not retained: the saved file is missing · transcript excerpt follows]", output)
        self.assertIn("not retained: the saved file has an invalid path, so it was not read", output)
        self.assertRegex(output, r"stderr\n\s*warn: kept")
        self.assertEqual(output.count("meta line 050"), 1)  # only the readable file; excerpts stop at 20
        self.assertIn("exceeded its 64MB persist limit; only the first 64MB were kept]", output)
        self.assertEqual(output.count("meta line 020"), 3)


class TranscriptReaderTest(unittest.TestCase):
    """The reader never searches an unchanged partial record again."""

    def setUp(self):
        loader = SourceFileLoader("ducklab_agent_output", str(HELPER))
        self.module = module_from_spec(spec_from_loader(loader.name, loader))
        with mock.patch.object(sys, "dont_write_bytecode", True):  # leave no __pycache__ beside the helper
            loader.exec_module(self.module)
        self.fixture = Fixture()
        self.addCleanup(self.fixture.cleanup)

    def test_unchanged_partial_record_is_not_reread(self):
        path = self.fixture.transcript()
        self.fixture.say("first")
        line = json.dumps(self.fixture.row("assistant", [dict(type="text", text="p" * 3_000_000)]))
        self.fixture.raw(line[:-20])
        reader = self.module.Transcript((path, "label", False))
        self.assertEqual([block[4] for block in reader.read()], ["first"])
        with mock.patch.object(self.module.os, "pread", wraps=os.pread) as pread:
            self.assertEqual(list(reader.read()), [])
            # Only the end-of-record fingerprint and one empty read where the search stopped.
            self.assertEqual(sum(call.args[1] for call in pread.call_args_list), self.module.MARK + self.module.CHUNK)
            self.assertEqual(pread.call_args.args[2], path.stat().st_size)
            pread.reset_mock()
            self.fixture.raw(line[-20:-10])
            self.assertEqual(list(reader.read()), [])
            self.assertEqual(pread.call_args.args[2], path.stat().st_size)
            self.assertLessEqual(len(pread.call_args_list), 3)
            self.fixture.raw(line[-10:] + "\n")
            self.assertEqual([len(block[4]) for block in reader.read()], [3_000_000])

class PersistLimitTest(unittest.TestCase):
    """Truncation is claimed only on evidence, never for an output of exactly the persist limit."""

    def setUp(self):
        loader = SourceFileLoader("ducklab_agent_output", str(HELPER))
        self.module = module_from_spec(spec_from_loader(loader.name, loader))
        with mock.patch.object(sys, "dont_write_bytecode", True):
            loader.exec_module(self.module)
        self.root = Path(tempfile.mkdtemp(prefix="ducklab-limit-")).resolve()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.results = self.root / "-sample" / SESSION / "tool-results"
        self.results.mkdir(parents=True)
        self.module.TRANSCRIPTS = self.root

    def test_output_of_exactly_the_limit_is_not_called_truncated(self):
        limit = 64 * 1024 * 1024
        path = self.results / "exact.txt"
        line = "x" * 1023 + "\n"
        path.write_text(line * (limit // len(line) - 1) + "x" * 1023 + "Z")
        self.assertEqual(path.stat().st_size, limit)
        marker = f"Output exceeded the 64MB persist limit; only the first 64MB were saved to: {path}"
        item = dict(type="tool_result", content=f"<persisted-output>\n{marker}\n\n</persisted-output>")
        response = dict(stdout="x" * 1023, stderr="", persistedOutputPath=str(path), persistedOutputSize=limit)
        body = self.module.bash_result("make exact", item, response, self.results)
        self.assertEqual(len(body), limit)
        self.assertTrue(body.endswith("xZ"))
        self.assertNotIn("kept only", body)
        self.assertNotIn("exceeded", body)
        response["persistedOutputSize"] = limit + 1
        self.assertTrue(self.module.bash_result("make exact", item, response, self.results).endswith(
            "\n[Claude kept only the first 67,108,864 of this output's 67,108,865 bytes]"))


class HistoryKeyTest(unittest.TestCase):
    """Pressing h in a terminal pane pages all retained output, then live output resumes."""

    def setUp(self):
        self.fixture = Fixture()
        self.addCleanup(self.fixture.cleanup)
        stub = self.fixture.home / "stub-bin"
        stub.mkdir()
        self.paged = self.fixture.home / "paged.txt"
        (stub / "less").write_text(f"#!/bin/sh\nprintf '%s\\n' \"$*\" > '{self.paged}.args'\n"
                                   f"cat > '{self.paged}.tmp' && mv '{self.paged}.tmp' '{self.paged}'\n")
        (stub / "less").chmod(0o755)
        self.fixture.env["PATH"] = f"{stub}:{self.fixture.env['PATH']}"

    def spawn(self):
        pid, fd = pty.fork()
        if pid == 0:
            os.execve(sys.executable, [sys.executable, str(HELPER), "--project", PROJECT, "follow"], self.fixture.env)
        self.addCleanup(lambda: (os.kill(pid, 9), os.waitpid(pid, 0), os.close(fd)))
        self.fd, self.screen = fd, b""

    def until(self, needle, timeout=15):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if select.select([self.fd], [], [], 0.2)[0]:
                self.screen += os.read(self.fd, 65536)
            if needle.encode() in self.screen:
                return self.screen.decode(errors="replace")
        raise AssertionError(f"{needle!r} not seen:\n{self.screen[-2000:]!r}")

    def test_history_key_pages_every_retained_entry_and_live_output_resumes(self):
        self.fixture.enroll()
        self.fixture.bash("make check", "toolu_1", stdout=numbered("out", 40), stderr=numbered("err", 40))
        for index in range(1, 101):
            self.fixture.say(f"older entry {index:03d}")
        self.spawn()
        screen = self.until("older entry 100")
        self.assertIn("Keys: h all retained history", screen)
        self.assertIn("press h for all retained history", screen)
        self.assertNotIn("out line 040", screen)
        os.write(self.fd, b"h")
        deadline = time.monotonic() + 15
        while not self.paged.exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        paged = self.paged.read_text()
        self.assertEqual((self.fixture.home / "paged.txt.args").read_text().strip(), "-R +G")
        for needle in ("Agent  hello", "out line 040", "err line 040", "older entry 001", "older entry 100"):
            self.assertEqual(paged.count(needle), 1, needle)
        self.assertLess(paged.index("older entry 001"), paged.index("older entry 100"))
        self.fixture.say("after-history")
        screen = self.until("after-history")
        self.assertEqual(screen.count("older entry 100"), 1)
        self.assertEqual(screen.count("after-history"), 1)


if __name__ == "__main__":
    unittest.main()
