"""Offline entry queue races. No foreground access, UI, audio or sleep-based timing."""
from concurrent.futures import CancelledError
from threading import Event, current_thread
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import choice_glow_hud as hud
import choice_square_light as fx


class EntryLifecycle(unittest.TestCase):
    A = (0, 110, 'gold', 'route')  # fixed style uses the acquire movie
    B = (0, 111, 'gold', 'both')
    OWNER = NS(target_hwnd=91, target_kind='game', target_rect=(0, 0, 1920, 1080))
    LAYOUT = {'frames': [(300+i*350, 220, 220, 362) for i in range(4)]}

    def setUp(self):
        fx.release_entry_cache(anchors=True)
        self.addCleanup(fx.release_entry_cache, anchors=True)
        self.enterContext(patch.object(hud, 'Panel', side_effect=AssertionError('unexpected window')))
        self.enterContext(patch.object(hud, 'animations_enabled', return_value=True))
        self.enterContext(patch.object(hud, 'QueuedChoiceAudio'))
        self.lights = hud.ChoiceLights(lambda msg: self.fail(msg) if '失败' in msg else None)
        self.addCleanup(self.lights.close)
        self.gate = Event()
        self.addCleanup(self.gate.set)

    def barrier(self):
        self.lights.warmer.submit(lambda: None).result(timeout=8)

    def drain(self):
        for slot in self.lights.slots:
            if slot.worker:
                slot.worker.submit(lambda: None).result(timeout=8)

    def draw(self, choices, visit):
        self.lights.show(self.OWNER, self.LAYOUT, choices, (visit, 0), [{}]*4,
                         True, style=fx.DEFAULT_STYLE, sound=False)

    def films(self):
        with fx._film.lock:
            return sorted(k[0] for k in fx._film.items)

    def pause_old_frame(self, *, inside=False, keep=False):
        a = [self.A]
        if keep:
            a.append((1, 113, 'gold', 'both'))
        self.lights.prewarm(a)
        self.barrier()
        entered = Event()
        original = fx._Film.emission if inside else fx._film_lock

        def pause(*args, **kwargs):
            if (not entered.is_set() and current_thread().name.startswith('choice-light')
                    and (inside or args[0] == 'win')):
                entered.set()
                if not self.gate.wait(8):
                    raise AssertionError('gate timeout')
            return original(*args, **kwargs)

        self.enterContext(patch.object(fx._Film if inside else fx,
                                       'emission' if inside else '_film_lock', pause))
        self.draw(a, 'A')
        self.assertTrue(entered.wait(8))
        future = self.lights.slots[0].buffer[0][2]
        self.assertTrue(future.running())
        return future

    def race(self, show_first):
        old = self.pause_old_frame()
        self.lights.prewarm([self.B])
        if show_first:
            self.draw([self.B], 'B')
        self.barrier()
        self.assertEqual(self.films(), ['skill'])
        self.assertTrue(old.running())
        self.gate.set()
        self.drain()
        with self.assertRaises(CancelledError):
            old.result(timeout=8)
        self.assertEqual(self.films(), ['skill'])
        if not show_first:
            self.draw([self.B], 'B')
            self.drain()
        first = self.lights.slots[0].buffer[0][2].result(timeout=8)
        self.assertGreater(len(first[0].bgra), 0)
        self.assertEqual(self.films(), ['skill'])

    def test_expired_render_cannot_reopen_after_retirement(self):
        self.race(True)

    def test_retirement_can_run_before_next_show(self):
        self.race(False)

    def test_decoding_frame_finishes_before_its_stream_is_retired(self):
        old = self.pause_old_frame(inside=True)
        retiring = Event()
        original = fx.retire_replaced

        def mark(*args):
            retiring.set()
            return original(*args)

        with patch.object(fx, 'retire_replaced', mark):
            self.lights.prewarm([self.B])
            self.draw([self.B], 'B')
            self.assertTrue(retiring.wait(8))
            self.gate.set()
            self.assertGreater(len(old.result(timeout=8)[0].bgra), 0)
            self.drain()
            self.barrier()
        self.assertEqual(self.films(), ['skill'])

    def test_still_used_stream_survives_peer_retirement(self):
        retained = self.pause_old_frame(keep=True)
        self.lights.prewarm([self.A])
        self.barrier()
        self.assertEqual(self.films(), ['acquire'])
        self.assertIs(self.lights.slots[0].buffer[0][2], retained)
        self.gate.set()
        self.drain()
        self.assertGreater(len(retained.result(timeout=8)[0].bgra), 0)

    def test_trimmed_steady_hand_stays_cold_until_any_card_changes(self):
        hand = (1, [[110], [301], [302], [303]])
        self.lights.prewarm([self.A], hand=hand)
        self.barrier()
        # Mark this slot settled. Exercise the real end-of-entry trim.
        with patch.object(self.lights.slots[0], 'show', return_value=False):
            self.draw([self.A], 'A')
            self.barrier()
            self.assertEqual(self.films(), [])
            for _ in range(12):
                self.lights.prewarm([self.A], hand=(1, [[110], [301], [302], [303]]))
                self.draw([self.A], 'A')
            self.barrier()
            self.assertEqual(self.films(), [])
        self.lights.prewarm([self.A], hand=(1, [[110], [301], [502], [303]]))
        self.barrier()
        self.assertEqual(self.films(), ['acquire'])

    def test_same_slot_different_card_after_settle(self):
        self.lights.prewarm([self.A])
        self.barrier()
        with patch.object(self.lights.slots[0], 'show', return_value=False):
            self.draw([self.A], 'A')
        self.barrier()
        self.assertEqual(self.films(), [])
        self.lights.prewarm([(0, 152, 'gold', 'route')])
        self.barrier()
        self.assertEqual(self.films(), ['acquire'])


if __name__ == '__main__':
    unittest.main()
