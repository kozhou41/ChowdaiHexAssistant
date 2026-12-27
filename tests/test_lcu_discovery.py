"""Regress LCU discovery when the client starts or its command line is delayed."""

import sys
import unittest
import os
import tempfile
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.append(str(Path(__file__).parent / 'src'))
import game_states as states


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.clock = 100.0
        self.processes = ()
        self.output = ''
        self.calls = []
        self.cache = patch.dict(states._pt_cache, {
            'pt': None, 'at': 0.0, 'phase': None, 'phase_at': 0.0, 'neg_at': 0.0,
        }, clear=True)
        self.cache.start()
        self.addCleanup(self.cache.stop)
        for p in (
            patch.object(states.time, 'time', side_effect=lambda: self.clock),
            patch.object(states, '_lcu_process_ids', side_effect=lambda: self.processes, create=True),
            patch.object(states.subprocess, 'run', side_effect=self.run_command),
        ):
            p.start()
            self.addCleanup(p.stop)

    def run_command(self, *args, **kwargs):
        self.calls.append(self.clock)
        return SimpleNamespace(stdout=self.output)

    def ready(self):
        self.output = '--app-port=12345 --remoting-auth-token=fixture-only'

    def test_new_client_invalidates_absent_negative_cache(self):
        self.assertIsNone(states.lcu_port_token())
        self.processes = (123,)
        self.ready()
        self.clock += 1.1
        self.assertEqual(states.lcu_port_token(), ('12345', 'fixture-only'))
        self.assertEqual(len(self.calls), 2)

    def test_running_client_command_line_retries_quickly_but_is_throttled(self):
        self.processes = (123,)
        self.assertIsNone(states.lcu_port_token())
        self.ready()
        self.clock += .5
        self.assertIsNone(states.lcu_port_token())
        self.assertEqual(len(self.calls), 1)
        self.clock += 1.6
        self.assertEqual(states.lcu_port_token(), ('12345', 'fixture-only'))
        self.assertEqual(len(self.calls), 2)

    def test_absent_client_retains_long_negative_cache(self):
        self.assertIsNone(states.lcu_port_token())
        for offset in (1.1, 5, 19):
            self.clock = 100 + offset
            self.assertIsNone(states.lcu_port_token())
        self.assertEqual(len(self.calls), 1)
        self.clock = 120.1
        self.assertIsNone(states.lcu_port_token())
        self.assertEqual(len(self.calls), 2)

    def test_failed_process_snapshot_falls_back_to_long_negative_cache(self):
        self.processes = None
        self.assertIsNone(states.lcu_port_token())
        self.clock += 3
        self.assertIsNone(states.lcu_port_token())
        self.assertEqual(len(self.calls), 1)

    def test_only_empty_arguments_can_use_same_pair_registration(self):
        for code in (40, 41, 42, 43, 44):
            for pair in (None, (7, 9)):
                with self.subTest(code=code, pair=pair), \
                        patch.object(states.subprocess, 'run', return_value=SimpleNamespace(returncode=code)), \
                        patch.object(states, '_registered_endpoint', return_value=('12345','fixture')) as read:
                    got, outcome = states._discover_endpoint(pair)
                    if code == 42 and pair:
                        read.assert_called_once_with(pair)
                        self.assertEqual((got, outcome), (('12345','fixture'),'discovery_registered'))
                    else:
                        read.assert_not_called()
                        self.assertIsNone(got)

    @unittest.skipUnless(os.name == 'nt', 'Windows client registration')
    def test_registration_is_a_fresh_single_local_record_from_matching_images(self):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder).resolve()
            path = home/'lockfile'
            valid = b'LeagueClient:7:12345:fixture-only:https'
            backend = home/'LeagueClient.exe'
            front = home/'LeagueClientUx.exe'
            def read(data=valid, pid=7, born=1, exe=backend, ui=front):
                path.write_bytes(data)
                with patch('league_draft_log._client_path', side_effect=[(exe, born),ui]):
                    return states._registered_endpoint((pid,9))
            self.assertEqual(read(), ('12345','fixture-only'))
            self.assertEqual(read(valid+b'\r\n'), ('12345','fixture-only'))
            for args in (dict(pid=42), dict(born=10**20), dict(ui=home/'sub'/front.name),
                         dict(ui=home/'wrong.exe'), dict(exe=home/'wrong.exe'), dict(ui=None)):
                self.assertIsNone(read(**args))
            for wrong in (b'', valid+b'\n'+valid, valid+b'\x00', b'a'*513, valid[:-1],
                          valid.replace(b'12345', b'0'), valid.replace(b'12345', b'65536'),
                          valid.replace(b'fixture-only', b'not:valid')):
                self.assertIsNone(read(wrong))
            with patch('league_draft_log._client_path', side_effect=PermissionError('fixture')):
                self.assertIsNone(states._registered_endpoint((7,9)))

    def test_registered_pair_cannot_survive_restart_or_lost_snapshot(self):
        for changed in ((8,9), None):
            for during in (True, False):
                pair = (7,9)
                future = Future()
                pool = SimpleNamespace(submit=lambda *a: future)
                self.processes = (9,)
                with self.subTest(changed=changed, during=during), patch.dict(states._pt_cache,
                        dict(pt=None, at=0., phase=None, phase_at=0., neg_at=0.,
                             lookup_pool=pool, client_pair=pair), clear=True):
                    self.assertIsNone(states.lcu_port_token())
                    future.set_result((('12345','fixture-only'),'discovery_registered'))
                    if not during:
                        self.assertEqual(states.lcu_port_token(), ('12345','fixture-only'))
                    states._pt_cache['client_pair'] = changed
                    if changed is None:
                        self.processes = None
                    self.clock += 1.2
                    self.assertIsNone(states.lcu_port_token())
                    self.assertIsNone(states._pt_cache['pt'])


if __name__ == '__main__':
    unittest.main()
