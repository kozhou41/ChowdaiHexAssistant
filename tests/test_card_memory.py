"""Pixel-equivalence checks for BGRX captures. No desktop reads or windows."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageDraw

import choice_layout
import overlay
import panel_tactical
import win_overlay


class CardMemoryTest(unittest.TestCase):
    def test_native_font_lookups_reuse_hits_only_and_follow_root(self):
        from pathlib import Path
        import os
        panel_tactical._native_font_path.cache_clear()
        self.addCleanup(panel_tactical._native_font_path.cache_clear)
        with patch.object(Path, 'is_file', side_effect=[False, True, True]) as check, \
                patch.object(panel_tactical, 'font_file', side_effect=lambda p,s: p), \
                patch.dict(os.environ, LOL_NATIVE_FONT_ROOT='first'):
            self.assertEqual(panel_tactical.font(22).name, 'HankenGrotesk-400.woff2')
            self.assertEqual(panel_tactical.font(22), Path('first/Spiegel_TT_Regular.ttf'))
            self.assertEqual(panel_tactical.font(28), Path('first/Spiegel_TT_Regular.ttf'))
            os.environ['LOL_NATIVE_FONT_ROOT'] = 'second'
            self.assertEqual(panel_tactical.font(28), Path('second/Spiegel_TT_Regular.ttf'))
            self.assertEqual(check.call_count, 3)

    def test_rail_mask_exact_thresholds(self):
        # All 16,777,216 possible RGB triples in bounded batches.
        g,b = np.indices((256,256), dtype=np.uint8)
        a = np.stack((g,g,b), axis=2)
        for channel in range(256):
            a[:,:,0] = channel
            r = a[:,:,0]
            gold = ((r>145)&(g>115)&(b>65)&(r>b*np.float32(1.18))&
                    (g>b*np.float32(1.08))&(r>g*np.float32(.98)))
            silver = (a.min(axis=2)>130)&((a.max(axis=2)-a.min(axis=2))<100)
            np.testing.assert_array_equal(choice_layout._frame_mask(a),gold | silver)

    def test_panel_mask_preserves_every_pixel(self):
        rng = np.random.default_rng(17)
        for scale in (.45, 1, 1.25, 1.5, 2, 4):
            with self.subTest(scale=scale):
                c = panel_tactical.Canvas(175, 125, scale)
                c.image = Image.frombytes('RGBA', c.image.size, rng.bytes(c.image.width*c.image.height*4))
                old = c.image.copy()
                mask = Image.new('L', old.size)
                ImageDraw.Draw(mask).polygon(c.corners((0, 0, c.w-1, c.h-1), 10), fill=255)
                old.putalpha(Image.composite(old.getchannel('A'), Image.new('L', old.size), mask))
                self.assertEqual(c.finish().tobytes(), old.tobytes())

    def test_full_capture_thumbnail_and_crops_match_rgb(self):
        rng = np.random.default_rng(172)
        for w, h in ((1024, 576), (1366, 768), (1920, 1080), (3440, 1440), (3840, 2160)):
            with self.subTest(size=(w, h)):
                raw = bytearray(rng.bytes(w*h*4))
                shot = SimpleNamespace(size=(w, h), raw=raw)
                expected = overlay._capture_rgb(shot)
                frame = overlay._card_frame(shot)
                self.assertTrue(np.shares_memory(frame.pixels, np.frombuffer(raw, np.uint8)))
                for box in ((3, h-7, w, h), (7, 51, 270, 174), (0, 0, w, 1)):
                    self.assertEqual(frame.crop(box).tobytes(), expected.crop(box).tobytes())
                self.assertEqual(win_overlay._visibility_sample(shot).tobytes(),
                                 expected.resize((48, 32)).tobytes())
                expected.thumbnail((1280, 720))
                with patch.object(choice_layout, '_locate_boxes', return_value=None) as detect:
                    choice_layout.locate(frame)
                np.testing.assert_array_equal(detect.call_args.args[0], np.asarray(expected))

    def test_preconverted_replay(self):
        shot = SimpleNamespace(size=(2, 1), rgb=bytes(range(6)))
        self.assertEqual(overlay._card_frame(shot).tobytes(), shot.rgb)

    def test_visibility_from_legacy_bgra(self):
        shot = SimpleNamespace(size=(2, 1), bgra=bytes(range(8)))
        expected = Image.frombytes('RGB', shot.size, shot.bgra, 'raw', 'BGRX').resize((48, 32))
        self.assertEqual(win_overlay._visibility_sample(shot).tobytes(), expected.tobytes())
