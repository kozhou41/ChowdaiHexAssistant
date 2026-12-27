"""Offline draft and mode evidence. No client, profile or network required."""
import io
import json
from types import SimpleNamespace
import unittest
from urllib.error import HTTPError
from unittest.mock import patch

import game_states as gs


def flow(**data):
    return dict(phase='ChampSelect', gameData=data)


class Draft211(unittest.TestCase):
    def test_session_error_closes_body_and_preserves_status(self):
        with io.BytesIO(b'error') as body:
            error = HTTPError(gs.URL, 404, 'gone', {}, body)
            with patch.object(gs._OPENER, 'open', side_effect=error) as get:
                with self.assertRaises(HTTPError) as failed:
                    gs._lcu_json('session', gs.URL, .1)
                self.assertEqual(gs._lcu_error(failed.exception), 'http_404')
                self.assertEqual(get.call_count, 1)
                self.assertTrue(body.closed)

    def test_live_error_closes_body_without_retry(self):
        with io.BytesIO(b'error') as body:
            error = HTTPError(gs.URL, 500, 'unavailable', {}, body)
            health = SimpleNamespace()
            with patch.object(gs._OPENER, 'open', side_effect=error) as get:
                self.assertIsNone(gs.fetch(health=health))
                self.assertEqual(health.error, 'http_error')
                self.assertEqual(get.call_count, 1)
                self.assertTrue(body.closed)

    def read(self, raw, response=None):
        calls = []
        packet = dict(localPlayerCellId=0, myTeam=[dict(cellId=0, championId=11)],
                      allowSubsetChampionPicks=True, benchEnabled=True)
        packet.update(raw)

        def serve(stage, *_):
            calls.append(stage)
            return dict(session=packet, flow=response, choices=[11, 23])[stage]

        with patch.dict(gs._draft, dict(at=0., data=None, phase=None), clear=True), \
                patch.dict(gs._champ), patch.dict(gs._pt_cache), \
                patch.object(gs, '_client_log', gs._LiveDraftLog(gs._parse_draft)), \
                patch.object(gs, 'lcu_phase', return_value='ChampSelect'), \
                patch.object(gs, 'lcu_port_token', return_value=('12345', 'fake')), \
                patch.object(gs, '_lcu_json', side_effect=serve):
            return gs.champ_select_payload(), calls

    def test_inconsistent_local_flags_skip_both_optional_reads(self):
        for local in (dict(isCustom=True, isCustomGame=False), dict(isCustom='false'),
                      dict(isCustomGame=1), dict(queueId=2400, isCustom=True, isCustomGame=False)):
            with self.subTest(local=local):
                result, calls = self.read(local, flow(queue=dict(id=2400, gameMode='KIWI')))
                self.assertEqual(calls, ['session'])
                self.assertNotIn('gameMode', result)
                self.assertNotIn('readInitialTitles', result['draft'])

    def test_selection_and_flow_disagree_no_subset_or_titles(self):
        for qid in (2400, 3270):
            response = flow(queue=dict(id=qid, isCustom=qid == 3270, gameMode='KIWI'))
            result, calls = self.read(dict(isCustomGame=qid != 3270), response)
            self.assertEqual(calls, ['session', 'flow'])
            self.assertNotIn('gameMode', result)
            self.assertNotIn('readInitialTitles', result['draft'])

    def test_future_id_fields_agree_with_explicit_mode(self):
        for response in (dict(flow(gameMode='KIWI'), queueId=8800),
                         flow(gameMode='KIWI', queueId=8800),
                         flow(queue=dict(queueId=8800, gameMode='KIWI')),
                         flow(queue=dict(id=8800, gameMode='KIWI'))):
            with self.subTest(flow=response):
                result, calls = self.read(dict(queueId=8800), response)
                self.assertEqual(result.get('gameMode'), 'KIWI')
                self.assertEqual(result['draft']['initialChoices'], [11, 23])
                self.assertEqual(calls, ['session', 'flow', 'choices'])

    def test_future_id_not_inferred_or_reused(self):
        for response in (None, flow(gameMode='KIWI'), flow(queueId=8800), flow(queueId=8801, gameMode='KIWI'),
                         flow(queueId=8800, queue=dict(id=8801, gameMode='KIWI')),
                         flow(queueId=8800, gameMode='KIWI', isSpectating=True),
                         dict(flow(queueId=8800, gameMode='KIWI'), phase='Lobby')):
            result, calls = self.read(dict(queueId=8800), response)
            self.assertEqual(calls, ['session', 'flow'])
            self.assertNotIn('gameMode', result)

    def test_known_queue_still_skips_flow(self):
        for qid in (2400, 3270):
            result, calls = self.read(dict(queueId=qid, isCustomGame=qid == 3270))
            self.assertEqual(result.get('gameMode'), 'KIWI')
            self.assertEqual(calls, ['session', 'choices'])

    def test_loading_respects_separate_queue_flag(self):
        for qid in (2400, 3270):
            data = dict(queue=dict(id=qid))
            for custom in (False, True):
                packet = dict(phase='GameStart', gameData=data, isCustomGame=custom)
                self.assertIs(gs._flow_kiwi(packet, ('GameStart',)), custom == (qid == 3270))

    def emit(self, prefix, **data):
        self.log._consume(b'1| ALWAYS| ' + prefix + json.dumps(data).encode(), 100.)

    def session(self, **data):
        self.emit(b'rcp-be-lol-champ-select| /lol-champ-select/v1/session: ',
                  localPlayerCellId=0, myTeam=[dict(cellId=0)], benchEnabled=True,
                  allowSubsetChampionPicks=True, **data)

    def queue(self, **data):
        self.emit(b'rcp-be-lol-gameflow| UpdateQueueData: ', **data)

    def test_late_log_conflict_revokes_and_new_selection_recovers(self):
        for qid in (2400, 3270):
            self.log = gs._LiveDraftLog(gs._parse_draft)
            self.log.phase = 'ChampSelect'
            self.session(queueId=qid)
            self.assertTrue(self.log.kiwi_confirmed)
            self.queue(isCustom=qid != 3270)
            self.assertTrue(self.log.kiwi_rejected)
            self.session(queueId=qid)
            self.assertFalse(self.log.kiwi_confirmed)
            self.log.reset()
            self.log.phase = 'ChampSelect'
            self.session(queueId=qid, isCustomGame=qid == 3270)
            self.assertTrue(self.log.kiwi_confirmed)

    def test_log_missing_session_id_still_respects_queue(self):
        for qid in (2400, 3270):
            self.log = gs._LiveDraftLog(gs._parse_draft)
            self.log.phase = 'ChampSelect'
            self.queue(id=qid, gameMode='KIWI')
            self.session(isCustomGame=qid != 3270)
            self.assertTrue(self.log.kiwi_rejected)
            self.assertFalse(self.log.kiwi_confirmed)

    def test_partial_session_cannot_erase_previous_conflict_checks(self):
        self.log = gs._LiveDraftLog(gs._parse_draft)
        self.log.phase = 'ChampSelect'
        self.session(queueId=2400)
        self.session()
        self.assertFalse(self.log.kiwi_confirmed)
        self.queue(id=3270, isCustom=True, gameMode='KIWI')
        self.assertTrue(self.log.kiwi_rejected)

    def test_partial_queue_cannot_relabel_selection(self):
        self.log = gs._LiveDraftLog(gs._parse_draft)
        self.log.phase = 'ChampSelect'
        self.queue(id=2400, isCustom=False, gameMode='KIWI')
        self.queue(gameMode='KIWI')
        self.session(queueId=3270, isCustomGame=True)
        self.assertTrue(self.log.kiwi_rejected)

    def test_only_session_custom_then_conflicting_queue(self):
        self.log = gs._LiveDraftLog(gs._parse_draft)
        self.log.phase = 'ChampSelect'
        self.session(isCustomGame=True)
        self.queue(id=2400, isCustom=False, gameMode='KIWI')
        self.assertTrue(self.log.kiwi_rejected)


if __name__ == '__main__':
    unittest.main()
