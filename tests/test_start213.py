"""Startup with absent journals. No real supervisor, files, or processes."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from test_start212 import Replay
from event_journal import DetectorJournal, EventJournal
from overlay_policy import JsonTail


class ColdStart213(unittest.TestCase):
    streams = ('states.jsonl', 'slot-log.jsonl', 'advice.jsonl')

    def missing(self, denied):
        sim = Replay(denied=denied)
        previous = sim.os.path.exists
        sim.os.path.exists = lambda p: Path(p).name not in self.streams and previous(p)
        return sim

    def test_missing_unwritable_journals_cannot_prevent_start(self):
        for blocked in [*[ [f] for f in self.streams], self.streams]:
            with self.subTest(blocked=blocked):
                sim = self.missing(blocked).run()
                self.assertEqual(len(sim.started),4)
                self.assertTrue(all(t==[0.] for t in sim.started.values()))
                self.assertEqual(sim.health[-1][1]['state'],'stopped')
                self.assertEqual(sim.removed,['pid'])

    def test_missing_journal_close_failure_does_not_interrupt_supervision(self):
        sim = self.missing([])
        sim.close_error.update(self.streams)
        sim.run()
        self.assertEqual(len(sim.started),4)
        self.assertEqual(sim.steps,[2.]*6)

    def test_first_append_after_a_missing_file_reaches_the_existing_reader_once(self):
        with TemporaryDirectory() as tmp:
            for f in self.streams:
                path=Path(tmp)/f
                reader=JsonTail(path)
                journal=(DetectorJournal if f=='slot-log.jsonl' else EventJournal)(path,Mock())
                self.assertEqual(reader.read(),[])
                self.assertTrue(journal.write({'t':10,'event':'fresh'}))
                self.assertEqual(reader.read(),[{'t':10,'event':'fresh'}])
                self.assertEqual(reader.read(),[])

    def test_identity_file_still_required(self):
        sim = self.missing(['pid.tmp', *self.streams])
        with self.assertRaises(PermissionError):
            sim.run()
        self.assertFalse(sim.started)

    def test_stop_failure_still_blocks_duplicate_start(self):
        sim = self.missing([])
        sim.stop=0.
        sim.os.remove=Mock(side_effect=PermissionError('STOP'))
        with self.assertRaises(PermissionError):
            sim.run()
        self.assertFalse(sim.started)
