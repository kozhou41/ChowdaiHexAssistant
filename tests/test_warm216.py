"""Coalesced entry warmups. Real serial executor, no windows, audio or sleeps."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event, current_thread
from types import SimpleNamespace as NS
from unittest import TestCase, main
from unittest.mock import patch

import choice_glow_hud as hud


class LatestWarmups(TestCase):
    A = (0, 101, 'gold', 'route')
    B = (1, 102, 'silver', 'both')
    C = (2, 103, 'gold', 'route')
    D = (3, 104, 'prismatic', 'win')
    owner = NS(target_hwnd=13, target_kind='game', target_rect=(0,0,1920,1080))

    def setUp(self):
        self.enterContext(patch.object(hud, 'Panel', side_effect=AssertionError('unexpected window')))
        self.enterContext(patch.object(hud, 'QueuedChoiceAudio'))
        self.lights = g = hud.ChoiceLights(lambda _: None)
        # Occupy the actual single worker before the first offer. Its queue
        # must not accumulate a chain of superseded decodes or retire jobs.
        g.decoder_requested = True
        self.pool = g.warmer = ThreadPoolExecutor(max_workers=1)
        self.release = Event()
        self.started = Event()
        self.addCleanup(self.pool.shutdown, wait=True, cancel_futures=True)
        self.addCleanup(self.release.set)
        self.addCleanup(g.close)
        self.calls = []
        self.warm = self.enterContext(patch.object(hud.square, 'prewarm', side_effect=self.record))
        self.retire = self.enterContext(patch.object(hud.square, 'retire_replaced'))
        self.trim = self.enterContext(patch.object(hud.square, 'release_entry_cache'))
        self.blocked = self.pool.submit(self.block)
        self.assertTrue(self.started.wait(3))

    def block(self):
        self.started.set()
        return self.release.wait(6)

    def record(self, *pair, shared):
        self.calls.append((pair, shared, current_thread()))

    def flush(self):
        self.release.set()
        self.assertTrue(self.blocked.result(3))
        self.pool.submit(bool).result(3)
        self.assertTrue(all(worker is not current_thread() for _, _, worker in self.calls))
        return [(pair, shared) for pair, shared, _ in self.calls]

    def test_quick_rerolls_do_not_accumulate_submissions_or_stale_frames(self):
        g = self.lights
        with patch.object(self.pool, 'submit', wraps=self.pool.submit) as submit:
            for k in range(40):
                g.prewarm([self.A, self.B, self.C] if k % 2 else [self.D], hand=k)
            g.prewarm([self.A, self.D], hand=40)
            self.assertLessEqual(submit.call_count, 2)
        self.assertEqual(self.flush(), [(('win','gold',0),False),(('route','prismatic',3),False)])
        self.retire.assert_called_once()
        self.assertEqual(self.retire.call_args.args[0], {('win','gold'), ('route','prismatic')})
        self.assertEqual(g.warmed, {('win','gold',0), ('route','prismatic',3)})
        self.assertEqual(g.warm_hand, 40)

    def test_replaced_slot_drops_pending_and_recalculates_surviving_peers(self):
        g = self.lights
        g.prewarm([self.A,self.C])
        g.prewarm([self.C])
        self.assertEqual(self.flush(), [(('win','gold',2),False)])
        self.assertEqual(g.warmed, {('win','gold',2)})
        self.assertFalse(g.slots[2].shared_source)
        self.retire.assert_not_called()

    def test_shared_peers_join_before_dispatch(self):
        g = self.lights
        g.prewarm([self.A])
        for _ in range(5):
            g.prewarm([self.A,self.C])
        self.assertEqual(self.flush(), [(('win','gold',0),True),(('win','gold',2),True)])
        self.assertEqual(g.slots[0].source_slots, (0,2))
        self.assertEqual(g.slots[2].source_slots, (0,2))

    def test_hide_drops_queued_work_and_reentry_rearms_the_same_hand(self):
        g = self.lights
        g.prewarm([self.A], hand='same')
        g.hide()
        self.assertEqual(self.flush(), [])
        self.assertFalse(g.warmed)
        g.prewarm([self.A], hand='same')
        self.assertEqual(self.flush(), [(('win','gold',0),False)])
        self.assertIsNone(g.trim_at)

    def test_lost_recommendation_drops_obsolete_work(self):
        self.lights.prewarm([self.A,self.B])
        self.lights.prewarm([])
        self.assertEqual(self.flush(), [])

    def test_idle_then_reentry_behind_a_blocked_worker(self):
        g = self.lights
        g.prewarm([self.A,self.B])
        g.hide()
        g.trim_idle(g.trim_at+1)
        token = g.trim_cancel
        self.assertFalse(g.warmed)
        self.assertIsNone(g.warm_hand)
        g.prewarm([self.D])
        self.assertTrue(token.is_set())
        self.assertEqual(self.flush(), [(('route','prismatic',3),False)])

    def test_hidden_or_static_does_not_prewarm(self):
        g = self.lights
        for interactive, mode in [(False,'full'),(True,'static'),(True,'off')]:
            g.prewarm([self.A,self.B])
            with patch.object(hud.ChoiceGlow,'show',return_value=False):
                g.show(self.owner, {'frames':[]}, [self.A,self.B], (1,0), [{}]*4,
                       interactive, style=hud.square.DEFAULT_STYLE, sound=False, effect_mode=mode)
        self.assertEqual(self.flush(), [])

    def test_close_before_dispatch_is_final(self):
        g = self.lights
        g.prewarm([self.A])
        g.close()
        g.close()
        self.release.set()
        self.pool.shutdown(wait=True)
        self.assertFalse(self.calls)
        self.assertFalse(g.warmed or g.warm_clips or g.entry_cached)
        self.assertIsNone(g.warm_hand)
        self.assertIsNone(g.warmer)
        with patch.object(hud,'Thread') as backend:
            g.decoder_requested = False
            g.prepare_video()
            g.prewarm([self.D])
            backend.assert_not_called()
        self.assertIsNone(g.warmer)

    def test_repeated_background_frames_do_not_postpone_idle_release(self):
        g = self.lights
        g.prewarm([self.A])
        self.flush()
        with patch.object(hud.ChoiceGlow,'show',return_value=False):
            for _ in range(5):
                g.show(self.owner, {'frames':[]}, [self.A], (1,0), [{}]*4,
                       False, style=hud.square.DEFAULT_STYLE, sound=False)
                if _==0:
                    due = g.trim_at
                    self.assertIsNotNone(due)
                self.assertEqual(g.trim_at,due)
        g.trim_idle(due+1)
        self.flush()
        self.trim.assert_called_once()
        self.assertTrue(self.trim.call_args.kwargs['anchors'])
        self.assertFalse(g.warmed)
        self.assertIsNone(g.warm_hand)

    def test_settled_same_hand_skips_delayed_decode_until_new_hand(self):
        g = self.lights
        g.prewarm([self.A], hand=1)
        with patch.object(hud.ChoiceGlow,'show',return_value=False):
            g.show(self.owner, {'frames':[]}, [self.A], (1,0), [{}]*4,
                   True, style=hud.square.DEFAULT_STYLE, sound=False)
        for _ in range(12):
            g.prewarm([self.A], hand=1)
        self.assertEqual(self.flush(), [])
        self.trim.assert_called_once()
        g.prewarm([self.A], hand=2)
        self.assertEqual(self.flush(), [(('win','gold',0),False)])

    def test_layout_and_detection_pause_drop_only_waiting_slots(self):
        g = self.lights
        g.prewarm([self.A])
        g.entry_items.add(self.A)
        g.keep_during_layout()
        g.prewarm([self.B])
        g.suspend_detection()
        self.assertEqual(self.flush(), [])
        self.assertEqual(g.entry_items, {self.A})
        g.prewarm([self.B])
        self.assertEqual(self.flush(), [(('both','silver',1),False)])

    def test_inflight_kept_but_other_queued_slots_replaced(self):
        g = self.lights
        gate, began = Event(),Event()
        def slow(*args,**kwargs):
            self.record(*args,**kwargs)
            if len(self.calls)==1:
                began.set()
                gate.wait(4)
        self.warm.side_effect=slow
        self.release.set()
        g.prewarm([self.A,self.B])
        try:
            self.assertTrue(began.wait(2))
            g.prewarm([self.A,self.C])
            self.assertEqual(len(self.calls),1)
        finally:
            gate.set()
        self.assertEqual(self.flush(), [(('win','gold',0),False),(('win','gold',2),True)])

    def test_failed_optional_decode_does_not_strand_other_pending_slots(self):
        g = self.lights
        def fail_one(*args, **kwargs):
            if args[2]==0:
                raise OSError('optional prewarm unavailable')
            self.record(*args, **kwargs)
        self.warm.side_effect = fail_one
        g.prewarm([self.A,self.B])
        self.assertEqual(self.flush(), [(('both','silver',1),False)])
        g.hide()
        g.trim_idle(g.trim_at+1)
        self.flush()
        self.trim.assert_called_once()


if __name__ == '__main__':
    main()
