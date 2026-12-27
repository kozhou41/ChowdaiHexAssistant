"""Offline start supervisor replay. No real worker, filesystem writes, or sleeps."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

root = Path(__file__).resolve().parent
# Never override the extracted package with a neighbouring build tree.
if (root / 'src/start.py').is_file():
    sys.path.append(str(root / 'src'))
import start


class Replay:
    def __init__(self, stop=12, crash=(), denied=(), failed=(), stuck=()):
        self.stop, self.now = stop, 0.
        self.crash, self.denied, self.failed, self.stuck = set(crash), set(denied), set(failed), set(stuck)
        self.started, self.attempts, self.sinks, self.removed = {}, {}, {}, []
        self.steps, self.health, self.events, self.closed = [], [], [], []
        self.lifetime = {}
        self.close_error, self.poll_error, self.wait_error = set(), set(), set()
        self.clock = SimpleNamespace(time=lambda: self.now, monotonic=lambda: self.now, sleep=self.sleep,
                                     strftime=lambda fmt: 'mock')
        self.os = SimpleNamespace(
            getpid=lambda: 77, environ={}, urandom=lambda n: bytes(n), replace=Mock(), remove=self.removed.append,
            path=SimpleNamespace(join=os.path.join, exists=lambda p: p != 'STOP' or self.now >= self.stop))

    def sleep(self, delay):
        assert 0 < delay <= 2 and len(self.steps) < 100
        self.steps.append(delay)
        self.now += delay

    def open(self, path, mode='r', **kw):
        filename = os.path.basename(path)
        if filename in self.denied:
            self.events.append(('denied', filename))
            raise PermissionError(filename)
        replay = self
        class Stream(io.StringIO):
            def close(stream):
                if not stream.closed:
                    replay.closed.append(filename)
                    if filename == 'health.tmp':
                        replay.health.append((replay.now, json.loads(stream.getvalue())))
                super().close()
                if filename in replay.close_error:
                    raise OSError('mock close failure')
        return Stream()

    def spawn(self, argv, **kw):
        name = Path(argv[1]).stem
        self.attempts.setdefault(name, []).append(self.now)
        assert kw['creationflags'] == 0x08000000 and kw['stdin'] == subprocess.DEVNULL
        assert kw['stdout'] is kw['stderr']
        self.sinks[name] = kw['stdout']
        if name in self.failed:
            raise OSError('mock launch failure')
        self.started.setdefault(name, []).append(self.now)
        lifespan = self.lifetime.get(name)
        end = self.now + lifespan.pop(0) if lifespan else (self.now if name in self.crash else float('inf'))
        p = SimpleNamespace(pid=100+sum(map(len, self.started.values())), returncode=None)

        def poll():
            if name in self.poll_error:
                raise PermissionError('mock poll failure')
            if self.now >= end:
                p.returncode = 1
            return p.returncode

        def action(kind, timeout=None):
            self.events.append((kind, name))
            if kind == 'wait' and name in self.wait_error:
                raise PermissionError('mock wait failure')
            if name in self.stuck:
                if kind == 'wait':
                    self.now += timeout
                    raise subprocess.TimeoutExpired(name, timeout)
                raise PermissionError(kind)
            if kind in ('terminate', 'kill'):
                p.returncode = 0
            return p.returncode
        p.poll = poll
        p.terminate = lambda: action('terminate')
        p.wait = lambda timeout: action('wait', timeout)
        p.kill = lambda: action('kill')
        return p

    def run(self):
        with patch.multiple(start, os=self.os, time=self.clock, say=Mock(), OUT='out', HERE='src', LOCK='pid',
                            LOG='assistant.log', HEALTH='health', STOP='STOP'), \
             patch.object(start, 'open', self.open, create=True), patch.object(start.subprocess, 'Popen', self.spawn):
            self.result = start._run()
        return self


class StartRecoveryTest(unittest.TestCase):
    def test_healthy_keeps_two_second_poll_and_quiet_children(self):
        r = Replay().run()
        self.assertEqual(r.steps, [2.] * 6)
        self.assertEqual(len(r.started), 4)
        self.assertTrue(all(t == [0.] for t in r.started.values()))
        self.assertTrue(all(s.closed for s in r.sinks.values()))
        self.assertEqual([x['state'] for _, x in r.health], ['running'] * 6 + ['stopping', 'stopped'])
        self.assertEqual(r.removed, ['pid'])

    def test_errlog_denied_still_starts_worker_once(self):
        r = Replay(denied=['推荐-err.log']).run()
        self.assertEqual(r.started['live_advisor'], [0.])
        self.assertEqual(r.sinks['live_advisor'], subprocess.DEVNULL)
        self.assertTrue(r.sinks['game_states'].closed)
        self.assertEqual(r.removed, ['pid'])

    def test_stop_refusal_and_one_stuck_worker_do_not_skip_others(self):
        r = Replay(denied=['STOP', 'assistant.log', 'health.tmp'], stuck=['watch_slots']).run()
        self.assertIn(('denied', 'STOP'), r.events)
        self.assertIn(('kill', 'watch_slots'), r.events)
        self.assertEqual(r.removed, ['pid'])
        for name in r.started:
            self.assertIn(('terminate', name), r.events)
            self.assertIn(('wait', name), r.events)
        self.assertLessEqual(r.now - r.stop, 4.)

    def test_multiple_stuck_workers_share_one_shutdown_budget(self):
        r = Replay(stuck=['watch_slots', 'live_advisor', 'overlay', 'game_states']).run()
        self.assertLessEqual(r.now - r.stop, 4.)
        self.assertEqual(r.removed, ['pid'])
        self.assertEqual(r.health[-1][1]['state'], 'stopping')
        for name in r.started:
            self.assertIn(('kill', name), r.events)

    def test_sink_close_failure_cannot_duplicate_a_live_worker(self):
        r = Replay()
        r.close_error.add('推荐-err.log')
        r.run()
        self.assertEqual(r.started['live_advisor'], [0.])
        self.assertIn(('terminate', 'live_advisor'), r.events)
        self.assertEqual(r.removed, ['pid'])

    def test_unknown_liveness_and_wait_denial_do_not_duplicate_or_block_other_workers(self):
        r = Replay()
        r.poll_error.add('watch_slots')
        r.wait_error.add('watch_slots')
        r.run()
        self.assertEqual(r.started['watch_slots'], [0.])
        self.assertIn(('kill', 'watch_slots'), r.events)
        self.assertIn(('wait', 'game_states'), r.events)
        self.assertEqual(r.removed, ['pid'])

    def test_stop_command_never_reports_success_if_flag_cannot_be_written(self):
        r = Replay(denied=['STOP'])
        with patch.object(sys, 'argv', ['start.py', '--stop']), patch.object(start, 'say'), \
             patch.object(start, 'open', r.open, create=True), patch.object(start, 'STOP', 'STOP'):
            self.assertEqual(start.main(), 1)

    def test_independent_crash_delays_and_heartbeat(self):
        r = Replay(stop=40, crash=['watch_slots','live_advisor','game_states']).run()
        for name in r.crash:
            self.assertEqual(r.started[name], [0.,3.,7.,13.,23.,33.])
        self.assertEqual(r.started['overlay'], [0.])
        self.assertTrue(all(b[0]-a[0] <= 2 for a,b in zip(r.health, r.health[1:])))

    def test_launch_error_does_not_slow_an_unrelated_restart(self):
        r = Replay(stop=24, failed=['watch_slots'])
        r.lifetime['live_advisor'] = [1.]
        r.run()
        self.assertEqual(r.started['live_advisor'], [0.,3.])
        self.assertEqual(r.attempts['watch_slots'], [0.,2.,6.,14.,22.])
        self.assertEqual(r.started['overlay'], [0.])
        self.assertEqual(r.started['game_states'], [0.])

    def test_long_healthy_run_resets_backoff(self):
        r = Replay(stop=22)
        r.lifetime['watch_slots'] = [0.,0.,10.]
        r.run()
        self.assertEqual(r.started['watch_slots'], [0.,3.,7.,18.])

    def test_stop_before_retry(self):
        r = Replay(stop=2.5, crash=['watch_slots']).run()
        self.assertEqual(r.started['watch_slots'], [0.])
        self.assertEqual(r.now, 3.)
        self.assertEqual(r.removed, ['pid'])


if __name__ == '__main__':
    unittest.main()
