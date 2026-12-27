"""Synthetic events from the existing lobby fixture. Do not touch the client."""
import test_lobby223 as base
import game_states as g
from unittest.mock import Mock,call

class Lifecycle(base.HomeLobby):
    def setUp(self):
        super().setUp()
        self.metrics=Mock()
        self.cache['request_metrics']=self.metrics

    def rate_limit(self, early, target, code):
        self.tick()
        job=self.display.job
        job.set_running_or_notify_cancel()
        failure=(None,'http_'+str(code),60.,.014)
        if early: job.set_result(failure)
        self.tick(.4,target)
        if not early: job.set_result(failure)
        self.tick(.4,target)
        self.tick(10.,'Matchmaking')
        self.assertEqual(self.pool.submit.call_count,1)
        self.metrics.record.assert_called_once_with('lcu_http_lobby',.014)
        self.metrics.count.assert_called_once_with('lcu_lobby_http_'+str(code))
        self.tick(49.,'Lobby')
        self.assertEqual(self.pool.submit.call_count,1)
        self.tick(2.,'Lobby')
        self.assertEqual(self.pool.submit.call_count,2)
        self.assertNotIn('phase_retry',self.cache)
        self.assertNotIn('route_pauses',self.cache)

    def test_completed_429_on_queue(self):self.rate_limit(True,'Matchmaking',429)
    def test_ongoing_429_on_queue(self):self.rate_limit(False,'Matchmaking',429)
    def test_completed_503_on_select(self):self.rate_limit(True,'ChampSelect',503)
    def test_ongoing_503_on_game_start(self):self.rate_limit(False,'GameStart',503)

    def test_stale_success_logged_not_applied(self):
        self.tick()
        job=self.display.job
        job.set_running_or_notify_cancel()
        self.tick(.4,'ReadyCheck')
        self.tick(.4,'Lobby')
        job.set_result(((3,'海克斯大乱斗'),'ok',0.,.012))
        self.assertEqual(self.tick(.4),dict(lobbyPhase='Lobby'))
        self.metrics.record.assert_called_once_with('lcu_http_lobby',.012)
        self.metrics.count.assert_called_once_with('lcu_lobby_ok')
        self.tick(10.)
        self.assertEqual(self.pool.submit.call_count,2)

    def test_cancel_before_dispatch_does_not_count(self):
        self.tick()
        job=self.display.job
        self.tick(.4,'ChampSelect')
        self.assertTrue(job.cancelled())
        self.metrics.record.assert_not_called()
        self.metrics.count.assert_not_called()

    def test_new_connection_does_not_inherit_wait(self):
        self.tick()
        self.display.job.set_result((None,'http_429',120.,.01))
        self.tick(.2,'ReadyCheck')
        self.cache.update(client_pair=(3,4),process_probe_ids=(4,),endpoint_owner=(4,),pt=('50003','fake2'))
        self.tick(10.)
        self.assertEqual(self.pool.submit.call_count,2)

    def test_renewal_bounded_ttl(self):
        self.cache['at']=self.t-580.3
        self.tick()
        self.assertIsNotNone(self.display.job)
        self.display.job.set_result(((1,'海克斯大乱斗'),'ok',0.,.012))
        self.assertEqual(self.tick(.4).get('partySize'),1)
        self.cache['discovery']=object()
        self.assertEqual(self.tick(10.).get('partySize'),1)
        self.assertEqual(self.pool.submit.call_count,1)
        self.assertEqual(self.tick(2.),dict(lobbyPhase='Lobby'))
        self.assertEqual(self.pool.submit.call_count,1)
        self.cache.pop('discovery')
        self.cache['at']=self.t
        self.tick(.4)
        self.assertEqual(self.pool.submit.call_count,2)

    def test_owner_change_never_shows_metadata(self):
        self.tick()
        self.display.job.set_result(((3,'海克斯大乱斗'),'ok',0.,.012))
        self.assertEqual(self.tick(.4).get('partySize'),3)
        self.cache.update(pt=('50001','new'))
        self.assertEqual(self.tick(.4),dict(lobbyPhase='Lobby'))
        self.assertEqual(self.pool.submit.call_count,1)

    def test_queue_and_cancel_at_recorded_intervals(self):
        self.tick()
        self.display.job.set_result(((1,'海克斯大乱斗'),'ok',0.,.012))
        self.assertEqual(self.tick(.4)['partySize'],1)
        self.assertEqual(self.tick(6.7,'Matchmaking'),dict(lobbyPhase='Matchmaking'))
        self.assertEqual(self.pool.submit.call_count,2)
        self.display.job.set_result(((2,'海克斯大乱斗'),'ok',0.,.012))
        self.assertEqual(self.tick(.4,'Matchmaking')['partySize'],2)
        self.tick(10.,'Matchmaking')
        self.display.job.set_result(((2,'海克斯大乱斗'),'ok',0.,.012))
        self.tick(.4,'Matchmaking')
        # Cancel 1.7 seconds after a normal metadata refresh.
        self.assertEqual(self.tick(1.3,'Lobby'),dict(lobbyPhase='Lobby'))
        self.assertIsNone(self.display.job)
        self.tick(.4,'Lobby')
        self.assertEqual(self.pool.submit.call_count,4)
        self.display.job.set_result(((1,'海克斯大乱斗'),'ok',0.,.012))
        self.assertEqual(self.tick(.4,'Lobby')['partySize'],1)

    def test_flapping_phases_never_trigger_a_request_per_tick(self):
        for step in range(25):
            self.tick(.4,'Lobby' if step%2==0 else 'Matchmaking')
            if self.display.job and not self.display.job.done():
                self.display.job.set_result(((1,'海克斯大乱斗'),'ok',0.,.012))
        self.assertLessEqual(self.pool.submit.call_count,2)
        self.assertEqual(self.metrics.record.call_count,self.pool.submit.call_count)

    def test_late_429_cannot_be_reset_by_new_transition(self):
        self.tick()
        self.display.job.set_result((None,'http_429',90.,.02))
        self.tick(.4,'Lobby')
        self.tick(4,'Matchmaking')
        self.tick(12,'Lobby')
        self.tick(55,'Matchmaking')
        self.assertEqual(self.pool.submit.call_count,1)
        self.tick(20,'Matchmaking')
        self.assertEqual(self.pool.submit.call_count,2)
