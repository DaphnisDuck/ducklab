"""The live view opens only what changed: quiet history costs no reads, and nothing live is missed."""

import os
from pathlib import Path
import sys
import unittest
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from unittest import mock

from test_agent_output import HELPER, OTHER, PROJECT, SESSION, Fixture

OPENED = None  # a list while a test records opened paths (an audit hook cannot be removed)


def record_open(event, args):
    if OPENED is not None and event == "open" and isinstance(args[0], (str, os.PathLike)):
        OPENED.append(str(args[0]))


sys.addaudithook(record_open)


class PollingTest(unittest.TestCase):
    def setUp(self):
        self.fixture = Fixture()
        self.addCleanup(self.fixture.cleanup)
        loader = SourceFileLoader("ducklab_agent_output", str(HELPER))
        self.module = module_from_spec(spec_from_loader(loader.name, loader))
        with mock.patch.object(sys, "dont_write_bytecode", True):
            loader.exec_module(self.module)
        home = self.fixture.home
        self.module.HOME, self.module.STATE = home, home / ".local/state/ducklab"
        self.module.TRANSCRIPTS = (home / ".claude/projects").resolve()
        for index in range(1, 6):
            self.fixture.enroll(self.session(index))
        self.child("agent-one", "child one")
        self.module.select(PROJECT)
        self.live = self.module.Live()
        self.age()
        self.poll()

    def session(self, index):
        return f"{SESSION[:-1]}{index}"

    def child(self, name, text, folder="subagents"):
        path = self.fixture.transcript().with_suffix("") / folder / f"{name}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        self.fixture.write(self.fixture.row("assistant", [dict(type="text", text=text)]), path=path)
        return path

    def age(self):
        """Make every file and directory look settled, as history that stopped changing a while ago."""
        for folder, _, files in os.walk(self.fixture.home / ".claude", topdown=False):
            for path in (*(os.path.join(folder, name) for name in files), folder):
                os.utime(path, (1_700_000_000, 1_700_000_000))

    def poll(self):
        return [block[4] for block in self.live.poll()[0]]

    def opened(self):
        global OPENED
        OPENED = []
        try:
            texts = self.poll()
            return texts, [path for path in OPENED if path.startswith(str(self.fixture.home))]
        finally:
            OPENED = None

    def test_a_quiet_tick_opens_nothing_and_an_append_opens_only_its_transcript(self):
        self.assertEqual(self.opened(), ([], []))
        self.fixture.say("fresh words", self.session(3))
        texts, opened = self.opened()
        self.assertEqual(texts, ["fresh words"])
        self.assertEqual(opened, [str(self.fixture.transcript(self.session(3)).resolve())])

    def test_a_session_enrolled_while_following_appears_on_the_next_tick(self):
        self.fixture.enroll(self.session(7))
        self.assertEqual(self.poll(), ["hello"])

    def test_new_and_nested_subagents_and_their_appends_appear_on_the_next_tick(self):
        self.child("agent-two", "child two")
        self.assertEqual(self.poll(), ["child two"])
        self.child("agent-deep", "child deep", "subagents/workflows/run")
        self.assertEqual(self.poll(), ["child deep"])
        self.child("agent-deep", "deep again", "subagents/workflows/run")
        self.child("agent-one", "one again")
        self.assertEqual(self.poll(), ["deep again", "one again"])

    def test_a_first_subagent_of_a_quiet_session_appears(self):
        path = self.fixture.transcript(self.session(2)).with_suffix("") / "subagents/agent-new.jsonl"
        path.parent.mkdir(parents=True)
        self.fixture.write(self.fixture.row("assistant", [dict(type="text", text="first child")]), path=path)
        self.assertEqual(self.poll(), ["first child"])

    def test_a_replaced_transcript_is_read_again_and_an_expired_one_can_return(self):
        path = self.fixture.transcript(self.session(4))
        saved = path.read_bytes()
        path.unlink()
        self.assertEqual(self.poll(), [])
        path.write_bytes(saved)
        self.assertEqual(self.poll(), ["hello"])

    def test_a_transcript_swapped_for_a_link_outside_is_never_read(self):
        path = self.fixture.transcript(self.session(5))
        outside = self.fixture.home / "outside.jsonl"
        self.fixture.write(self.fixture.row("assistant", [dict(type="text", text="outside")]), path=outside)
        path.unlink()
        path.symlink_to(outside)
        self.assertEqual(self.poll(), [])


if __name__ == "__main__":
    unittest.main()
