"""Bounded detector queues and stale recommendation results. No desktop or game."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

if not any(Path(item).name == 'vision' for item in sys.path if item):
    sys.path.insert(0, str(Path(__file__).parent / 'src'))
import live_advisor as advisor


class InFlightOffers(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.log, self.results, self.stop = [root / p for p in ('slots', 'advice', 'STOP')]
        self.log.touch()
        self.clock = 100.
        self.enterContext(patch.multiple(advisor, LOG=self.log, ADVICE=self.results, STOP=self.stop))
        self.enterContext(patch.object(advisor.time, 'time', side_effect=lambda: self.clock))
        self.enterContext(patch.object(advisor.live_feed, 'managed', return_value=True))
        self.enterContext(patch.object(advisor.HEAVY_WORK, 'allow', return_value=True))
        self.enterContext(patch.object(advisor, '_metrics', return_value=Mock()))
        self.enterContext(patch.object(advisor, 'stats_revision', return_value='file'))
        self.enterContext(patch.object(advisor, 'OfferWorker', return_value=Mock(process=None)))
        self.signal = self.enterContext(patch.object(advisor.live_feed, 'OfferSignal', return_value=Mock())).return_value
        self.query = self.enterContext(patch.object(advisor, 'make_advise_fn', return_value=Mock())).return_value
        self.enterContext(patch.object(sys, 'argv', ['advisor']))
        self.old = [['珠光护手'], ['大法师'], ['玻璃大炮']]
        self.new = [self.old[0], ['最万用的瞄准镜'], self.old[2]]
        self.a = dict(event='choice_observation', t=99.9, gt=10., lv=3, gameMode='KIWI',
                      liveSession='one', liveRecovery=0, champion='Smolder', state='OPEN',
                      offerId='deal', visible_slots=self.old)
        self.b = dict(self.a, t=100., visible_slots=self.new)

    def send(self, *rows):
        with self.log.open('a', encoding='utf8') as out:
            for row in rows:
                out.write(json.dumps(row, ensure_ascii=False) + '\n')

    def observe(self, *, queued=(), arriving=(), elapsed=0., timeout=False):
        sent = False

        def wait(_seconds):
            nonlocal sent
            if sent:
                self.stop.touch()
            else:
                sent = True
                self.send(self.a, *queued)

        def reply(req):
            if self.query.call_count == 1:
                self.send(*arriving)
                self.clock += elapsed
                if timeout:
                    raise TimeoutError
            return dict(heroId=901, candidates=[], gt=req['gt'])

        self.signal.wait.side_effect = wait
        self.query.side_effect = reply
        with redirect_stdout(StringIO()):
            advisor.main()
        if not self.results.exists():
            return []
        return [json.loads(s) for s in self.results.read_text('utf8').splitlines()]

    def test_no_old_result_if_new_title_arrives_during_exchange(self):
        out = self.observe(arriving=[self.b])
        self.assertEqual([r['slots'] for r in out], [self.new])
        self.assertEqual(self.query.call_count, 2)

    def test_do_not_calculate_already_superseded_queued_cards(self):
        out = self.observe(queued=[{'m': 'idle'}, self.b, dict(self.b, visible_slots=self.old[::-1])])
        self.assertEqual([r['slots'] for r in out], [self.old[::-1]])
        self.assertEqual(self.query.call_count, 1)

    def test_no_reply_after_close_or_shards(self):
        out = self.observe(arriving=[dict(self.a, state='NONE'), dict(self.a, choiceKind='stat_shard')])
        self.assertEqual(out, [])
        self.assertEqual(self.query.call_count, 1)

    def test_new_hand_same_titles(self):
        out = self.observe(arriving=[dict(self.a, offerId='second')])
        self.assertEqual([r['offerId'] for r in out], ['second'])

    def test_game_end_and_next_match_same_hero_and_cards(self):
        out = self.observe(arriving=[dict(event='game_end'), dict(self.a, liveSession='two')])
        self.assertEqual([r.get('event', 'hand') for r in out], ['game_end', 'hand'])
        self.assertEqual(self.query.call_count, 2)

    def test_same_hand_after_temporary_outage(self):
        out = self.observe(arriving=[dict(self.a, liveRecovery=1)])
        self.assertEqual(len(out), 1)
        self.assertEqual(self.query.call_count, 2)

    def test_duplicate_and_tooltip_do_not_drop_or_repeat_valid_answer(self):
        out = self.observe(arriving=[dict(self.a, visible_slots=[self.old[0], [], self.old[2]]), self.a])
        self.assertEqual([r['slots'] for r in out], [self.old])
        self.assertEqual(self.query.call_count, 1)

    def test_timeout_then_burst_does_not_block_latest_hand_with_intermediate_ones(self):
        out = self.observe(arriving=[self.b, dict(self.b, visible_slots=self.old[::-1])], elapsed=2., timeout=True)
        self.assertEqual([r['slots'] for r in out], [self.old[::-1]])
        self.assertEqual(self.query.call_count, 2)

    def test_dequeued_old_frame_cannot_be_published_after_expiry(self):
        self.a['t'] = 97.1
        out = self.observe(elapsed=.2, arriving=[dict(self.a, t=100.)])
        self.assertEqual([r['capturedAt'] for r in out], [100.])


    def test_late_malformed_and_incomplete_rows_do_not_revoke_hand(self):
        out = self.observe(arriving=[dict(self.b, visible_slots=[None, None, None]),
                                     dict(self.b, t='bad'), dict(event='game_ready')])
        self.assertEqual([r['slots'] for r in out], [self.old])
        self.assertEqual(self.query.call_count, 1)

    def test_observation_bursts_preserve_order_and_do_not_grow_batch(self):
        rows = advisor.detector_rows(self.log, False)
        self.assertIsNone(next(rows))
        self.send(self.a, *[dict(m=i) for i in range(125)])
        first = next(rows)
        self.assertEqual(first, self.a)
        if hasattr(rows, 'superseded'):
            self.assertFalse(rows.superseded(first, after_query=True))
            self.assertLessEqual(len(rows.pending), 64)
        self.assertEqual([next(rows)['m'] for _ in range(125)], list(range(125)))
        self.assertIsNone(next(rows))

    def test_no_duplicate_tail_poll_on_idle_after_one_result(self):
        rows = advisor.detector_rows(self.log, False)
        self.assertIsNone(next(rows))
        self.send(self.a)
        first = next(rows)
        with patch.object(advisor.JsonTail, 'read', return_value=[]) as read:
            if hasattr(rows, 'superseded'):
                self.assertFalse(rows.superseded(first, after_query=True))
            self.assertIsNone(next(rows))
            self.assertEqual(read.call_count, 1)
        self.send(self.b)
        self.assertEqual(next(rows), self.b)

