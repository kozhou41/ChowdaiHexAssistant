"""Backend startup races. No window, real game, user profile, or input."""
import threading
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import overlay
from overlay_policy import DisplayPolicy
import choice_glow_hud as hud


class LightStart(unittest.TestCase):
    def setUp(self):
        self.policy = DisplayPolicy()
        self.settings = NS(choice_effect_mode='full')
        self.glow = hud.ChoiceLights(self.fail)
        self.addCleanup(self.glow.close)

    def offer(self, stage='loading', mode='KIWI', target='game', focus=True, allowed=True,
              pressure=0, stamp=10., fx='full', window=None, suppressed=False):
        self.policy.state = dict(gameMode=mode, state=stage, wall=stamp)
        self.policy.suppressed = suppressed
        self.policy.window = window
        self.settings.choice_effect_mode = fx
        overlay._prepare_light_video(self.glow,self.policy,self.settings,
                                     (1,(0,0,1920,1080),target) if target else None,
                                     focus,allowed,pressure,10.)

    def test_no_backend_thread_for_nonmatch_or_ineligible_surface(self):
        with patch.object(hud,'Thread') as thread:
            for options in (dict(stage='champ_select'),dict(stage='waiting'),dict(stage='None'),
                            dict(mode='ARAM'),dict(mode='CLASSIC'),dict(mode=''),dict(mode=None),
                            dict(stamp=-10),dict(stamp=11),dict(focus=False),dict(target=None),
                            dict(target='client'),dict(pressure=1),dict(pressure=2),
                            dict(allowed=False),dict(suppressed=True),dict(fx='off'),
                            dict(fx='static'),dict(window='OPEN')):
                with self.subTest(options=options):
                    self.offer(**options)
                    self.assertFalse(self.glow.decoder_requested)
                    self.assertIsNone(self.glow.warmer)
                    thread.assert_not_called()

    def test_once_including_late_attach_and_death(self):
        for state in ('loading','in_game','death'):
            with self.subTest(stage=state),patch.object(hud,'Thread') as thread:
                self.glow.decoder_requested=False
                for _ in range(20):
                    self.offer(stage=state)
                self.glow.prepare_video()
                thread.assert_called_once()
                thread.return_value.start.assert_called_once()
                self.assertTrue(self.glow.decoder_requested)
                self.assertIsNone(self.glow.warmer)

    def test_slow_probe_does_not_hold_ui_close_or_open_a_clip(self):
        blocked, release = threading.Event(),threading.Event()
        refs=[]
        def backend():
            refs.append(threading.current_thread())
            blocked.set()
            release.wait(3)
        with patch.object(hud,'_load_video_backend',backend),patch.object(hud.square,'_film') as films:
            try:
                self.offer()
                self.assertTrue(blocked.wait(2))
                self.assertIsNot(refs[0],threading.current_thread())
                self.glow.close()
                self.assertTrue(refs[0].is_alive())
                films.assert_not_called()
                self.assertFalse(any(slot.worker for slot in self.glow.slots))
            finally:
                release.set()
                for worker in refs:worker.join(2)
            self.assertFalse(refs[0].is_alive())

    def test_missing_backend_probe_allows_normal_decode(self):
        with patch.object(hud.square,'cv2',NS(error=Exception)):
            hud._load_video_backend()
        with patch.object(hud,'Thread',side_effect=RuntimeError('no optional thread')):
            self.offer()
        with patch.object(hud.square,'prewarm') as play:
            self.glow.prewarm([(1,1,'gold','route')])
            self.glow.warmer.submit(bool).result(3)
            play.assert_called_once()
        self.assertIsNone(self.glow.slots[1].worker)

    def test_direct_open_orders_workers_before_first_decoder_and_only_once(self):
        calls=[]
        def record(effect,tier,slot,shared):
            calls.append((slot,tuple(i for i,g in enumerate(self.glow.slots) if g.worker)))
        hand=[(0,10,'gold','route'),(3,20,'silver','win')]
        with patch.object(hud.square,'prewarm',side_effect=record):
            self.glow.prewarm([])
            self.assertFalse(self.glow.decoder_requested)
            for i in range(12):
                self.glow.prewarm(hand)
            self.glow.warmer.submit(bool).result(3)
            self.assertEqual(calls,[(0,(0,3)),(3,(0,3))])
            self.assertFalse(any(g.buffer or g.panel for g in self.glow.slots))
        self.glow.close()
        self.assertFalse(any(g.worker for g in self.glow.slots))

    def test_direct_offer_does_not_trigger_second_probe(self):
        with patch.object(hud.square,'prewarm'),patch.object(hud,'Thread') as t:
            self.glow.prewarm([(1,1,'gold','route')])
            self.glow.warmer.submit(bool).result(3)
            self.offer(stage='in_game')
            t.assert_not_called()
