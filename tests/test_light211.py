"""An interrupted entry may leave other cards playing. No game, UI or audio."""
import unittest
from threading import Event
from unittest.mock import patch

import choice_square_light as fx
from choice_glow_hud import ChoiceLights


class EarlyReroll(unittest.TestCase):
    def setUp(self):
        fx.release_entry_cache(anchors=True)
        self.addCleanup(fx.release_entry_cache, anchors=True)
        self.hud = ChoiceLights(self.fail)
        self.addCleanup(self.hud.close)

    def wait(self):
        self.hud.warmer.submit(lambda: None).result(timeout=10)

    def warm(self, *pairs):
        self.hud.prewarm([(i, 70+i, tier, signal) for i,(signal,tier) in enumerate(pairs)])
        self.wait()

    def test_three_interrupted_hands_do_not_accumulate_movies(self):
        for signal,tier in [('route','gold'),('both','gold'),('win','gold'),
                            ('win','silver'),('win','prismatic'),('route','gold')]:
            self.warm((signal,tier))
            self.assertEqual(fx._film.cache_info().currsize,1)
        self.hud.hide()
        self.hud.trim_idle(self.hud.trim_at+.01)
        self.wait()
        self.assertEqual(fx._film.cache_info().currsize,0)
        self.warm(('both','gold'))
        self.assertEqual(fx._film.cache_info().currsize,1)

    def test_unchanged_decoder_is_not_rewound_on_peer_replacement(self):
        self.warm(('route','gold'),('both','gold'))
        reader=fx._film(*fx.CLIPS['win'],'gold')
        reader.frame(45)
        self.warm(('route','gold'),('win','gold'))
        self.assertEqual(fx._film.cache_info().currsize,2)
        self.assertIs(reader,fx._film(*fx.CLIPS['win'],'gold'))
        self.assertEqual(reader.index,45)

    def test_released_source_does_not_touch_queued_upload_or_tail(self):
        self.warm(('route','silver'),('route','silver'))
        tail=fx._tail('win','silver',0)
        queued,_,_=fx.render(290,460,'win',25,tier='silver',protect=False,
                             slot=0,shared=True,peers=(0,1))
        old=bytes(queued.bgra)
        self.assertTrue(any(old))
        self.assertGreater(fx._source.cache_info().currsize,0)
        self.warm(('both','gold'))
        self.assertEqual(fx._source.cache_info().currsize,0)
        self.assertEqual(bytes(queued.bgra),old)
        self.assertIs(tail,fx._tail('win','silver',0))

    def test_reselected_clip_survives_waiting_retirement(self):
        self.warm(('route','gold'))
        reader=fx._film(*fx.CLIPS['win'],'gold')
        blocked=Event()
        retiring=fx.retire_replaced
        def intercept(active,cancelled):
            blocked.set()
            retiring(active,cancelled)
        with patch.object(fx,'retire_replaced',intercept):
            with fx._film_lock('win','gold'):
                self.hud.prewarm([(0,22,'prismatic','both')])
                self.assertTrue(blocked.wait(5))
                old_cancel=self.hud.retire_cancel
                self.hud.prewarm([(0,23,'gold','route')])
                self.assertTrue(old_cancel.is_set())
            self.wait()
        self.assertEqual(fx._film.cache_info().currsize,1)
        self.assertIs(reader,fx._film(*fx.CLIPS['win'],'gold'))

    def test_steady_hand_and_slot_only_change_do_not_schedule_trim(self):
        self.warm(('route','gold'))
        with patch.object(fx,'retire_replaced') as retire:
            self.warm(('route','gold'),('route','gold'))
            for _ in range(30):
                self.hud.prewarm([(1,55,'gold','route')])
            self.hud.prewarm([])
            self.wait()
        retire.assert_not_called()

    def test_cache_capacity_and_reopening(self):
        for n in range(9):
            fx._source('win',n,'gold')
        self.assertEqual(fx._source.cache_info().currsize,4)
        self.warm(('win','gold'))
        self.warm(('route','gold'))
        self.assertEqual(fx._source.cache_info().currsize,4)
        self.warm(('both','silver'))
        self.assertEqual(fx._source.cache_info().currsize,0)

if __name__ == '__main__':
    unittest.main()
