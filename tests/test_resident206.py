"""Offline checks for shared vs standalone readers. Never run watch_slots' capture loop."""
import ast
import io
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import game_cfg
import game_states
import live_advisor
import live_feed


VISION = Path(live_feed.__file__).resolve().parent


def detector():
    path = VISION / 'watch_slots.py'
    body = ast.parse(path.read_text(encoding='utf-8')).body
    imports = [n for n in body if isinstance(n, ast.ImportFrom) and
               n.module in {'game_states', 'data_update', 'live_feed'}]
    read = next(n for n in body if isinstance(n, ast.FunctionDef) and n.name == 'live')
    scope = {'live_feed': live_feed}
    exec(compile(ast.Module(body=imports + [read], type_ignores=[]), str(path), 'exec'), scope)
    return scope['live']


class ResidentWorkers(unittest.TestCase):
    def test_managed_workers_load_without_standalone_or_updater_modules(self):
        # Reject import-time side effects even if another test imported both modules.
        path = VISION / 'live_advisor.py'
        scope = {'__name__': '_offline_advisor', '__file__': str(path)}
        with patch.dict(os.environ, {live_feed.ENV: 'offline'}), \
                patch.dict(sys.modules, game_states=None, data_update=None), \
                patch.object(sys, 'path', list(sys.path)), \
                patch.object(sys, 'stdout', io.StringIO()), patch.object(sys, 'stderr', io.StringIO()), \
                patch.object(live_feed, 'detector_state', side_effect=[None, {'lv': 3}]) as read_slot, \
                patch.object(live_feed, 'advisor_state', side_effect=[None, {'ok': 1}]) as read_advice:
            exec(compile(path.read_bytes(), str(path), 'exec'), scope)
            live = detector()
            self.assertTrue(scope['ADVICE'].endswith('advice.jsonl'))
            self.assertTrue(scope['STOP'].endswith('STOP'))
            health = live_feed.LiveFeedHealth(None)
            self.assertIsNone(live(health))
            self.assertEqual(health.error, 'unavailable')
            self.assertIsNone(scope['fetch_live']('session', 2))
            self.assertEqual(live(), {'lv': 3})
            self.assertEqual(scope['fetch_live']('session', 3), {'ok': 1})
            read_advice.assert_called_with('session', 3)
            self.assertEqual(read_slot.call_count, 2)

    def test_standalone_uses_one_existing_reader_per_request(self):
        raw = {'gameData': {'gameTime': 10.2, 'gameMode': 'ARAM'}}
        me = {'level': 6, 'isDead': True, 'respawnTimer': 4.25, 'championName': 'Smolder'}
        with patch.dict(os.environ), patch.object(game_states, 'fetch_player', return_value=(raw, me)) as read:
            os.environ.pop(live_feed.ENV, None)
            self.assertIs(game_states.LiveFeedHealth, live_feed.LiveFeedHealth)
            health = game_states.LiveFeedHealth(None)
            frame = detector()(health)
            read.assert_called_once_with(health=health)
            self.assertEqual(frame, dict(gt=10, lv=6, dead=True, resp=4.2, gameMode='ARAM', champion='Smolder'))
            self.assertIs(live_advisor.fetch_live(), raw)
            self.assertEqual(read.call_count, 2)
            with patch.object(live_advisor, 'fetch_player', return_value=(None, None)):
                self.assertIsNone(live_advisor.fetch_live())
            self.assertEqual(read.call_count, 2)

    def test_version_probe_has_no_dependency_on_update_transport(self):
        with patch.dict(sys.modules, data_update=None), patch.object(game_cfg, 'find_cfg', return_value=None):
            self.assertIsNone(game_cfg.installed_game_build())
        import data_update
        with patch.object(data_update.os, 'name', 'posix'), patch.dict(sys.modules, game_cfg=None):
            self.assertIsNone(data_update.installed_game_build())
        if os.name != 'nt':
            return
        with patch.object(game_cfg, 'installed_game_build', return_value='16.24.12.4') as probe:
            self.assertEqual(data_update.installed_game_build(), '16.24.12.4')
            probe.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()

