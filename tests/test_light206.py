"""Real decoder and slot lifetime regressions. No game, window, audio or network."""
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import numpy as np

import choice_square_light as fx
from choice_glow_hud import ChoiceLights


class LightLifetime(unittest.TestCase):
    def setUp(self):
        fx.release_entry_cache(anchors=True)
        self.addCleanup(fx.release_entry_cache, anchors=True)

    def test_overlapping_bgr_expansion_even_on_partial_strips(self):
        rng = np.random.default_rng(206)
        for h, w in [(1, 4), (63, 33), (64, 127), (65, 11), (814, 528), (1152, 1008)]:
            src = rng.integers(256, size=(h, w, 3), dtype=np.uint8)
            for denoise in (True, False):
                out = np.empty((h, w, 4), dtype=np.uint8)
                aliased = out.reshape(-1)[:src.size].reshape(src.shape)
                aliased[:] = src
                expected = src.copy()
                if denoise:
                    expected[expected < 3] = 0
                result = fx._emission(aliased, denoise=denoise, dst=out)
                self.assertIs(result, out)
                self.assertTrue(np.array_equal(result[:, :, :3], expected))
                self.assertTrue(np.array_equal(result[:, :, 3], expected.max(axis=2)))

    def test_real_seek_repeat_and_warm_all_tiers(self):
        for tier in fx.TIERS:
            for name, count in [*fx.CLIPS.values(), ('idle', fx.IDLE_LENGTH[tier])]:
                with self.subTest(tier=tier, name=name):
                    reader = fx._Film(name, count, tier)
                    try:
                        for i in (1, 37, 38, 38, 0):
                            bgr = reader.frame(i)
                            expected = fx._emission(bgr, denoise=name == 'idle')
                            if i != 1:
                                reader.pixels = None
                            frame = reader.emission(i, denoise=name == 'idle')
                            self.assertTrue(np.array_equal(frame, expected))
                            self.assertIsNone(reader.pixels)
                    finally:
                        reader.reader.release()

    def test_prewarmer_updates_groups_on_same_clip(self):
        lights = ChoiceLights(self.fail)
        self.addCleanup(lights.close)
        rows = [(0, 105, 'silver', 'route'), (1, 213, 'silver', 'win'),
                (2, 334, 'silver', 'route'), (3, 122, 'gold', 'route')]
        with patch.object(fx, 'prewarm'):
            lights.prewarm(rows)
            self.assertEqual([s.source_slots for s in lights.slots], [(0, 2), (), (0, 2), ()])
            lights.prewarm(rows[:2])
            self.assertEqual(lights.slots[0].source_slots, ())
            self.assertFalse(lights.slots[0].shared_source)
            lights.warmer.submit(lambda: None).result(timeout=3)

    def test_delayed_projection_and_mixed_sizes_release_last_slot_only(self):
        kw = dict(tier='gold', protect=False, shared=True, peers=(0, 1, 2))
        key = 'win', 57, 'gold'
        with patch.object(fx, '_decode', wraps=fx._decode) as decode:
            layer, *_ = fx.render(283, 468, 'win', 57, slot=0, **kw)
            saved = bytes(layer.bgra)
            self.assertIsNotNone(fx._source(*key).pixels)
            for i in (58, 59):
                fx.render(283, 468, 'win', i, slot=0, **kw)
            projected = fx.render(283, 468, 'win', 57, slot=2, **kw)[0]
            self.assertEqual(bytes(projected.bgra), saved)
            self.assertIsNotNone(fx._source(*key).pixels)
            fx.render(285, 472, 'win', 57, slot=1, **kw)
            self.assertEqual(decode.call_count, 3)
            self.assertIsNone(fx._source(*key).pixels)
            self.assertEqual(bytes(layer.bgra), saved)
            # Changing geometry on a resumed hand must still retrieve a frame.
            resumed = fx.render(285, 472, 'win', 57, slot=0, **kw)[0]
            self.assertIsNotNone(fx._source(*key).pixels)
            self.assertEqual(decode.call_count, 4)
            self.assertNotEqual(resumed.size, layer.size)

    def test_shared_rim_blend_does_not_modify_sibling_pixels(self):
        def read(slot, shared):
            result = fx.render(320, 528, 'win', 135, slot=slot, extend=True, protect=False,
                               tier='prismatic', shared=shared, peers=(0, 1, 2) if shared else ())
            return bytes(result[0].bgra)

        expected = [read(i, False) for i in range(3)]
        self.assertGreater(len(set(expected)), 1)
        with ThreadPoolExecutor(max_workers=3) as pool:
            futures = [pool.submit(read, slot, True) for slot in range(3)]
            actual = [future.result(timeout=5) for future in futures]
        self.assertEqual(actual, expected)
        self.assertIsNone(fx._source('win', 135, 'prismatic').pixels)


if __name__ == '__main__':
    unittest.main()
