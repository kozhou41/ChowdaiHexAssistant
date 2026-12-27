"""State journal recovery replay. All game interfaces, files and clocks are fake."""
from contextlib import ExitStack
import io
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

root = Path(__file__).resolve().parent
for src in (root / 'src', root.parent / 'src', root.parent, root, root / '项目资料/智库原项目/mvp/vision'):
    if (src / 'game_states.py').is_file() or (src / 'popup_state.py').is_file():
        sys.path.append(str(src))
import event_journal
import game_states as gs
import live_feed
from live_advisor import ObservedOffers
from overlay_policy import DisplayPolicy


class MemoryJournal(io.BytesIO):
    def close(self):
        pass  # One memory file used across append handles.


def replay(ticks, failures=(), lost=(), *, mode_first=False, loading=False, other=(), standalone=False):
    now = lambda: round(100 + .4 * tick, 3)
    tick = 0
    clock = SimpleNamespace(time=now, monotonic=now)
    file = MemoryJournal()
    state_rows, frames, modes, queries, roster_calls = [], [], [], [], []
    policy = DisplayPolicy()
    offers = ObservedOffers(lambda x: queries.append(tick) or {'heroId':238,'candidates':[{}]})

    def append(path, mode, **kwargs):
        assert path == 'in-memory' and mode in ('ab','a+b')
        if tick in failures:
            raise PermissionError('mock write denial')
        file.seek(0, 2)
        return file

    def fetch(**options):
        if loading or tick in lost:
            return None
        return dict(t=12+.4*tick, gameMode='ARAM' if tick in other else 'KIWI', heroId=238,
                    championName='Zed', hero='Zed', level=3, isDead=False, respawnTimer=0.)

    def observe(frame):
        if not frame or frame.get('gameMode') != 'KIWI' or tick == 0:
            return
        event = dict(frame, champion='Zed', event='choice_observation', state='OPEN', offerId='same',
                     t=now(), visible_slots=[['a'],['b'],['c']])
        answer = offers.feed(event)
        # overlay.sync_mode drains both channels while mode confirmation is absent.
        if policy.state:
            policy.observe_choice(event)
            if answer:
                policy.advice(answer, now())

    def sleep(delay):
        nonlocal tick
        assert delay == .4
        frame = None if standalone else live_feed._load(writer.page)
        frames.append(frame)
        if policy.state and not policy.confirmed_kiwi(policy.state, now()):
            policy.clear_choice(now())
            policy.update_state({}, now())
        if not mode_first:
            observe(frame)
        lines = file.getvalue().splitlines()
        for raw in lines[len(state_rows):]:
            row = json.loads(raw)
            state_rows.append((tick, row))
            if policy.confirmed_kiwi(row, now()):
                policy.update_state(row, row['wall'])
            else:
                policy.clear_choice(now())
                policy.update_state({}, now())
        if mode_first:
            observe(frame)
        modes.append(policy.choose(now()))
        tick += 1

    clock.sleep = sleep
    with ExitStack() as stack:
        stack.enter_context(patch.multiple(event_journal, open=append, time=clock, create=True))
        stack.enter_context(patch.multiple(live_feed, _open=lambda:bytearray(live_feed.SIZE), time=clock))
        stack.enter_context(patch.dict(gs._pt_cache, dict(phase='GameStart' if loading else 'InProgress',
            pt=(12345,'fixture'), phase_at=0.,log_phase=None), clear=True))
        stack.enter_context(patch.dict(gs._draft, dict(data=None,phase=None,at=0.), clear=True))
        stack.enter_context(patch.dict(gs._champ))
        network = Mock(side_effect=fetch)
        draft = Mock(return_value=None)
        stack.enter_context(patch.multiple(gs, os=SimpleNamespace(path=os.path, makedirs=Mock()),
            time=clock, progress=Mock(), Metrics=unittest.mock.MagicMock(), fetch=network,
            _matched_packet=lambda sample:(sample,sample), _sample_from_match=lambda packet,player:packet,
            sample_of=lambda x:x, champ_select_payload=draft,
            _client_log=SimpleNamespace(launch_at=None), _forget_draft=Mock(),
            lcu_champion=lambda:(238,'Zed') if tick<3 else (23,'Tryndamere'),
            lcu_draft=lambda:dict(kiwiConfirmed=True),
            _gameflow_session=lambda:roster_calls.append(tick) or {},
            _flow_kiwi=lambda *a:True, lcu_loading_roster=lambda *a,**k:dict(allies=[])))
        writer = None if standalone else live_feed.Publisher()
        gs._run_state('in-memory', .4, 5., ticks, writer)
    assert network.call_count == ticks
    return SimpleNamespace(frames=frames, states=state_rows, modes=modes, queries=queries,
                           draft_calls=draft.call_count, roster=roster_calls)


class StateJournalRecovery(unittest.TestCase):
    def test_expired_mode_restores_same_hand_once_in_both_delivery_orders(self):
        for first in (True, False):
            with self.subTest(mode_first=first):
                result = replay(53, failures=range(13,36), mode_first=first)
                published = result.states[1][0]
                self.assertGreaterEqual(published,36)
                self.assertEqual(result.modes[30], 'pick')
                self.assertIsNone(result.modes[31])
                self.assertEqual(result.queries,[1,published+1])
                self.assertEqual(result.modes[-1], 'pick')
                self.assertEqual(result.draft_calls, 1)
                self.assertEqual([f['liveRecovery'] for f in result.frames],
                                 [int(t>published) for t in range(53)])
                self.assertEqual(len({f['liveSession'] for f in result.frames}),1)

    def test_initial_state_failure_with_observation_already_consumed(self):
        result = replay(12, failures=range(4))
        recovered = result.states[0][0]
        self.assertGreaterEqual(recovered,4)
        self.assertEqual(result.queries,[1,recovered+1])
        self.assertEqual(result.modes[-1], 'pick')

    def test_simultaneous_api_and_storage_recovery_coalesces(self):
        result = replay(23, failures=range(13,16), lost=[15])
        recovered = result.states[1][0]
        self.assertEqual(recovered,16)
        self.assertEqual(result.queries,[1,recovered+1])
        self.assertEqual(result.frames[-1]['liveRecovery'],1)
        self.assertEqual(result.modes[-1],'pick')

    def test_persistent_disk_fault_cannot_hold_a_recovered_live_frame(self):
        result = replay(30, failures=range(13,30), lost=[15])
        self.assertIsNone(result.frames[15])
        self.assertTrue(all(f and f['liveRecovery']==1 for f in result.frames[16:]))
        self.assertEqual(result.queries,[1,16])

    def test_no_false_recovery_when_healthy_no_mode_or_always_failing(self):
        for failed in ((),range(35)):
            result = replay(35, failures=failed)
            self.assertEqual({f['liveRecovery'] for f in result.frames},{0})
            self.assertEqual(result.queries,[1])
        result = replay(22, failures=range(13,15), other=range(15,21))
        self.assertTrue(all(f.get('gameMode') is None for f in result.frames[15:21]))
        self.assertEqual(result.frames[-1]['liveRecovery'],0)
        self.assertNotEqual(result.frames[1]['liveSession'],result.frames[-1]['liveSession'])

    def test_loading_request_budget_unchanged_even_across_champion_change(self):
        for failed in ((),range(5),range(13)):
            result = replay(13, failures=failed, loading=True)
            self.assertEqual(result.roster,[0,3,8])
            self.assertEqual(result.draft_calls,13)
            if failed==range(5):
                self.assertEqual(result.states[0][1]['heroId'],23)
                self.assertEqual(result.states[0][0],5)

    def test_standalone_state_writer_retries_without_a_feed(self):
        result = replay(8, failures=range(4), standalone=True)
        self.assertGreaterEqual(result.states[0][0],4)
        self.assertEqual(result.states[0][1]['gameMode'],'KIWI')


if __name__ == '__main__':
    unittest.main()
