"""Read-only data activation gate using isolated journal snapshots."""
import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import data_update as update


class UpdateReadiness213(unittest.TestCase):
    def setUp(self):
        self.directory=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.state=self.directory/'states.jsonl'
        self.enterContext(patch.object(update,'time',SimpleNamespace(time=lambda:100.)))
        self.enterContext(patch.object(update,'os',SimpleNamespace(name='offline-replay')))

    def busy(self,data):
        self.state.write_bytes(data)
        return update.game_busy(self.directory)

    def test_pending_uncommitted_state_cannot_enable_updates(self):
        for end in [b'',b'\r',b' ']:
            self.assertTrue(self.busy(b'{"wall":99,"state":"offline"}'+end))
        self.assertTrue(self.busy(b'{"wall":99,"state":"in_game"}\n{"wall":100,"state":"offline"}'))

    def test_corrupt_state_cannot_enable_updates(self):
        for broken in [b'{}',b'[]',b'{"wall":NaN,"state":"offline"}',b'{"wall":99}',b'[ '*1200+b']'*1200]:
            self.assertTrue(self.busy(broken+b'\n'))
        self.assertFalse(self.busy(b'{"broken":"\xe7\x94!\n{"wall":99,"state":"offline"}\r\n'))

    def test_offline_activation_and_live_deferral(self):
        self.assertFalse(update.game_busy(self.directory))
        for phase in ['champ_select','loading','waiting','in_game','death','offline']:
            for stamp in [60.,99.]:
                value=json.dumps(dict(wall=stamp,state=phase)).encode()+b'\n'
                self.assertEqual(self.busy(value),stamp==99 and phase!='offline')

    def test_overlong_truncated_line_is_not_a_newer_idle_snapshot(self):
        apparent=b'{"wall":99,"state":"offline"}\n'
        self.assertTrue(self.busy(b'broken'+apparent.rjust(16384)))
        self.assertFalse(self.busy(b'X'*16389+b'\n'+apparent))
