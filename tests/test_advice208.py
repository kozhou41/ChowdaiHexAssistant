"""Bounded startup replay and recommendation recovery. No real network, game or input."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import live_advisor as advisor


class AdviceStartup(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.log = self.root/'slot-log.jsonl'
        self.enterContext(patch.object(advisor, 'STOP', self.root/'STOP'))
        self.enterContext(patch.object(advisor.live_feed, 'managed', return_value=True))
        self.enterContext(patch.object(advisor.time, 'time', return_value=100.5))
        self.frame = dict(gameMode='KIWI', champion='game_Smolder', liveSession='new', liveRecovery=1)
        self.signal = self.enterContext(patch.object(advisor.live_feed, 'detector_state', return_value=self.frame))
        self.row = dict(self.frame, event='choice_observation', t=100., gt=10, lv=3,
                        state='OPEN', visible_slots=[['珠光护手'], ['大法师'], ['玻璃大炮']], offerId='new-hand')

    def record(self, *rows):
        return b''.join(json.dumps(row,ensure_ascii=False).encode()+b'\n' for row in rows)

    def test_recover_only_latest_fresh_hand_and_keep_future_records(self):
        self.log.write_bytes(self.record(dict(self.row,offerId='earlier'))*500 +
                             self.record(self.row, {'gameMode':'KIWI','t':100.2,'m':'idle'}))
        rows = advisor.detector_rows(self.log, False)
        self.assertEqual(next(rows), self.row)
        self.assertIsNone(next(rows))
        later = dict(self.row, t=100.6, offerId='second')
        with self.log.open('ab') as out:
            out.write(self.record(later))
        self.assertEqual(next(rows), later)
        self.assertIsNone(next(rows))

    def test_starting_at_a_partial_multibyte_write(self):
        record = self.record(self.row)
        cut = record.index('珠'.encode()) + 1
        self.log.write_bytes(self.record(dict(self.row, offerId='previous')) + record[:cut])
        rows = advisor.detector_rows(self.log, False)
        self.assertIsNone(next(rows))
        with self.log.open('ab') as out:
            out.write(record[cut:])
        self.assertEqual(next(rows), self.row)
        self.assertIsNone(next(rows))

    def test_closed_stale_other_session_and_unconfirmed_do_not_resume(self):
        for marker in (dict(event='game_end'),dict(self.row,state='NONE'),dict(self.row,t=91.),
                       dict(self.row,t=156.),dict(self.row,liveSession='old'),dict(self.row,liveRecovery=0),
                       dict(self.row,gameMode='ARAM'),dict(self.row,champion='other')):
            with self.subTest(marker=marker):
                self.log.write_bytes(self.record(self.row,marker))
                self.assertIsNone(next(advisor.detector_rows(self.log,False)))
        self.signal.return_value = None
        self.log.write_bytes(self.record(self.row))
        self.assertIsNone(next(advisor.detector_rows(self.log,False)))

    def test_pre_start_warmup_and_standalone_history_boundary(self):
        ready = dict(t=100., gt=10, event='game_ready', gameMode='KIWI', champion='game_Smolder')
        self.log.write_bytes(self.record(ready))
        self.assertEqual(next(advisor.detector_rows(self.log,False)),ready)
        with patch.object(advisor.live_feed,'managed',return_value=False):
            self.assertIsNone(next(advisor.detector_rows(self.log,False)))
        self.assertEqual(list(advisor.detector_rows(self.log,True)),[ready])

    def test_stopped_reader_never_issues_a_catch_up_query(self):
        self.log.write_bytes(self.record(self.row))
        (self.root/'STOP').touch()
        self.assertEqual(list(advisor.detector_rows(self.log,False)),[])
        self.signal.assert_not_called()


class AdviceRecovery(unittest.TestCase):
    def setUp(self):
        self.tmp=Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(advisor,'STOP',self.tmp/'STOP'))
        self.enterContext(patch.object(advisor.live_feed,'managed',return_value=True))
        self.frame={'activePlayer':{'riotId':'local'},
                    'allPlayers':[{'riotId':'local','rawChampionName':'game_Smolder','championName':'斯莫德'}]}
        self.read=self.enterContext(patch.object(advisor,'fetch_live',return_value=self.frame))
        self.budget=self.enterContext(patch.object(advisor.HEAVY_WORK,'allow',return_value=True))
        self.enterContext(patch.object(advisor,'stats_revision',return_value='fixed'))
        self.cards=dict(event='choice_observation', state='OPEN', liveSession='one',liveRecovery=0,
                        offerId='hand',t=10.,gt=11,lv=3,gameMode='KIWI',champion='game_Smolder',
                        visible_slots=[['珠光护手'],['大法师'],['玻璃大炮']])
        self.fallback=self.enterContext(patch.object(advisor.subprocess,'run',
            return_value=SimpleNamespace(returncode=0,stdout=b'{"candidates":[]}')))

    def test_exchange_deadline_does_not_repeat_the_same_hand_as_one_shot(self):
        worker=advisor.OfferWorker()
        self.addCleanup(worker.close)
        worker.process=proc=Mock()
        proc.poll.return_value=None
        match=advisor.MatchAdvisor(worker,advisor.make_advise_fn(worker))
        with patch.object(worker,'_query',side_effect=[TimeoutError(),{'candidates':[]}]) as issue:
            try:
                match.observe(self.cards,10.)
            except TimeoutError:
                pass  # same recovery boundary as the live loop's OSError handler
            self.fallback.assert_not_called()
            self.assertIsNone(worker.process)
            proc.kill.assert_called_once_with()
            proc.stdin.close.assert_called_once_with()
            proc.stdout.close.assert_called_once_with()
            self.assertEqual(match.observe(self.cards,11.)['heroId'],901)
            self.assertIsNone(match.observe(self.cards,12.))
            self.assertEqual(issue.call_count,2)

    def test_fast_failure_has_one_retry_only_while_session_remains_live(self):
        worker=Mock()
        worker.query.return_value=None
        match=advisor.MatchAdvisor(worker,advisor.make_advise_fn(worker))
        self.read.side_effect=[self.frame,None]
        self.assertIsNone(match.observe(self.cards,10.))
        self.fallback.assert_not_called()
        self.read.side_effect=None
        self.assertEqual(match.observe(self.cards,11.)['heroId'],901)
        self.assertIsNone(match.observe(self.cards,12.))
        self.fallback.assert_called_once()

    def test_stop_after_failure_does_not_launch_another_child(self):
        worker=Mock()
        worker.query.side_effect=lambda *_:(self.tmp/'STOP').touch()
        match=advisor.MatchAdvisor(worker,advisor.make_advise_fn(worker))
        self.assertIsNone(match.observe(self.cards,10.))
        self.fallback.assert_not_called()

    def test_pressure_does_not_respawn_on_populated_frame_and_recovers_once(self):
        worker=Mock()
        advise=Mock(return_value={'heroId':901})
        match=advisor.MatchAdvisor(worker,advise)
        self.budget.return_value=False
        self.assertIsNone(match.observe(self.cards,10.))
        advise.assert_not_called()
        self.budget.return_value=True
        self.assertEqual(match.observe(self.cards,11.)['heroId'],901)
        self.assertIsNone(match.observe(self.cards,12.))
        self.assertIsNone(match.observe(dict(self.cards,gameMode='CLASSIC',offerId='next'),13.))
        self.assertIsNone(match.offers.last)
        advise.assert_called_once()

    def test_complete_bundled_hero_mapping_including_alias_precedence(self):
        data = Path(advisor.MVP)/'data'
        full = json.loads((data/'mvp-data.json').read_bytes())['heroes']
        compact = json.loads((data/'champion-names.json').read_bytes())
        expected = advisor._hero_lookup(full)
        self.assertEqual(expected,advisor._hero_lookup(dict(alias=k,id=v['id'],name=v['zh']) for k,v in compact.items()))
        index = advisor._bundled_hero_index()
        self.assertEqual(index,expected)
        for hero in full:
            for alias,name in [(hero['alias'].swapcase(),'not-a-match'), ('',hero['name'])]:
                self.frame['allPlayers'][0].update(rawChampionName='game_'+alias,championName=name)
                self.assertEqual(advisor.hero_from_live(self.frame,index,indexed=True),(hero['id'],hero['name']))

    def test_missing_or_damaged_compact_table_uses_existing_data(self):
        data=self.tmp/'data'
        data.mkdir()
        (data/'mvp-data.json').write_text('{"heroes":[{"id":9,"name":"稻草人","alias":"FiddleSticks"}]}',encoding='utf8')
        with patch.object(advisor,'MVP',str(self.tmp)):
            for payload in (None, b'{', b'[]', b'{"FiddleSticks":{"id":9}}'):
                if payload is not None:(data/'champion-names.json').write_bytes(payload)
                self.assertEqual(advisor._bundled_hero_index()[0]['fiddlesticks'],(9,'稻草人'))

