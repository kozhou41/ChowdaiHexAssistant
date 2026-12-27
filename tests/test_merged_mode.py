"""Reconcile contradictory ordinary ARAM evidence without blocking new or custom queues."""
import unittest
import game_states as gs
import test_draft_mode_evidence as logs
import test_game_mode_confirmation as mode
from test_requests214 import replay, scenarios, steady


def scenario():
    t=logs.DraftModeEvidence()
    t.setUp()
    return t

class Conflicts(unittest.TestCase):
    def test_direct_selection(self):
        row=mode.ModeConfirmation().read(dict(queueId=450,gameMode='KIWI'))
        self.assertNotIn('gameMode',row)
    def test_direct_initial_pick_skips_optional_list(self):
        sample=dict(queueId=450,gameMode='KIWI',allowSubsetChampionPicks=True,
                    actions=[[dict(actorCellId=1,type='pick',completed=False)]])
        row=mode.ModeConfirmation().read(sample,subset=[11,24])
        self.assertFalse(row['draft'].get('initialChoices'))
        self.assertFalse(row['draft'].get('readInitialTitles'))
    def test_ambiguous_selection_same_id_flow_is_not_sufficient(self):
        packet=dict(phase='ChampSelect',gameData={'queue':{'id':450,'gameMode':'KIWI'}})
        self.assertNotIn('gameMode',mode.ModeConfirmation().read({'queueId':450},packet))
    def test_loading(self):
        packet=dict(phase='GameStart',gameData={'queue':{'id':450,'gameMode':'KIWI'}})
        self.assertIs(gs._flow_kiwi(packet,('GameStart',)),False)
    def test_live_payload(self):
        raw=dict(gameData=dict(gameMode='KIWI',gameTime=4.,queueId=450))
        self.assertIsNone(gs.live_mode(raw))
        self.assertIsNone(gs.sample_of(raw)['gameMode'])
    def test_live_separate_records(self):
        raw=dict(gameData=dict(gameMode='KIWI',gameTime=4.),queueId=450)
        self.assertIsNone(gs.live_mode(raw))
    def test_live_nested_queue(self):
        raw=dict(gameData=dict(gameMode='KIWI',gameTime=4.,queue={'id':450}))
        self.assertIsNone(gs.live_mode(raw))
    def test_log_initial_preview(self):
        d=scenario()
        d.phase('Matchmaking'); d.queue(450); d.phase('ReadyCheck')
        d.emit('rcp-be-lol-champ-select| Creating champ select session.')
        d.phase('ChampSelect')
        self.assertFalse(d.log.kiwi_confirmed)
        self.assertIsNone(d.log.draft)
    def test_log_matching_450_does_not_authorize(self):
        d=scenario()
        d.phase('Lobby'); d.queue(450); d.phase('ChampSelect')
        d.session(queueId=450,gameMode='KIWI')
        self.assertFalse(d.log.kiwi_confirmed)
        self.assertTrue(d.log.kiwi_rejected)
    def test_late_log_change_revokes(self):
        d=scenario()
        d.phase('ChampSelect'); d.session(queueId=2400)
        self.assertTrue(d.log.kiwi_confirmed)
        d.queue(450)
        self.assertFalse(d.log.kiwi_confirmed)
    def test_ordinary_to_valid_change(self):
        for queue,custom in ((2400,False),(3270,True)):
            d=scenario()
            d.phase('Lobby'); d.queue(450); d.queue(queue,custom=custom)
            d.phase('ChampSelect'); d.session(queueId=queue,isCustomGame=custom)
            self.assertTrue(d.log.kiwi_confirmed)
    def test_verified_queues_are_preserved(self):
        for queue,custom in ((2400,False),(3270,True),(8101,False),(8102,True)):
            fields=dict(queueId=queue,gameMode='KIWI',isCustom=custom)
            self.assertEqual(mode.ModeConfirmation().read(fields)['gameMode'],'KIWI')
            self.assertEqual(gs.live_mode({'gameData':fields}),'KIWI')
            session=dict(phase='ChampSelect',gameData=dict(queue=dict(id=queue,gameMode='KIWI',isCustom=custom)))
            self.assertEqual(mode.ModeConfirmation().read(dict(queueId=queue),session)['gameMode'],'KIWI')
            d=scenario()
            d.phase('Lobby');d.queue(queue,custom=custom);d.phase('ChampSelect')
            d.session(queueId=queue,isCustomGame=custom)
            self.assertTrue(d.log.kiwi_confirmed)
    def test_unknown_queue_alone_insufficient(self):
        self.assertNotIn('gameMode',mode.ModeConfirmation().read(dict(queueId=8101)))
    def test_unrelated_ids(self):
        self.assertTrue(gs._kiwi_evidence(dict(queueId=3270,gameMode='KIWI',isCustom=True,
                            id=450,mapId=450,gameTypeConfig={'id':450})))
        self.assertTrue(gs._kiwi_evidence(dict(gameMode='KIWI',isCustom=True)))

    def test_future_queue_steady_requests(self):
        for game_mode in ('ARAM','KIWI'):
            with self.subTest(mode=game_mode):
                frame=dict(steady()['ordinary'],qid=8101,mode=game_mode)
                calls,rows=replay([frame]*25)
                expected=['gameflow-phase','session','flow']
                if game_mode=='KIWI':
                    expected.append('subset-champion-list')
                self.assertEqual([k for _,k in calls],expected*25)
                self.assertTrue(all((r.get('gameMode')=='KIWI') == (game_mode=='KIWI') for _,r in rows))

    def test_future_queue_after_slow_live_miss(self):
        self._check_transition('slow_other', ['allgamedata','gameflow-phase','session','flow'])

    def test_future_queue_after_slow_launch(self):
        self._check_transition('late_launch', ['allgamedata','session','gameflow-phase','session','flow'])

    def _check_transition(self,case,expected):
        for game_mode in ('ARAM','KIWI'):
            with self.subTest(case=case,mode=game_mode):
                steps=scenarios()[case]
                steps[-1]=dict(steps[-1],qid=8101,mode=game_mode)
                calls,rows=replay(steps)
                tick,record=rows[-1]
                self.assertEqual(tick,len(steps)-1)
                self.assertEqual([k for t,k in calls if t==tick],
                                 expected+(['subset-champion-list'] if game_mode=='KIWI' else []))
                self.assertEqual(record['state'],gs.CHAMP_SELECT)
                self.assertEqual(record.get('gameMode')=='KIWI',game_mode=='KIWI')
                self.assertEqual(record['draft']['initialChoices'],[11,13] if game_mode=='KIWI' else [])
