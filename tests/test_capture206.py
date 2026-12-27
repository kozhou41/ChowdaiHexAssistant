"""Offline native-pixel regression checks for card placement. No desktop I/O."""
import unittest
from unittest.mock import patch

import choice_layout as cl
import cv2
import numpy as np
from PIL import Image


class Capture206(unittest.TestCase):
    def test_bgrx_footer_uses_pitch_and_ignores_padding_without_touching_source(self):
        # Include all channel threshold combinations, not only opaque shots.
        values = np.array([0, 1, 69, 70, 71, 254, 255], np.uint8)
        pixels = np.stack(np.meshgrid(*([values]*4)), axis=-1).reshape(49, 49, 4)
        area = np.full((55, 63, 4), 255, np.uint8)
        area[2:51, 7:56] = pixels
        area.flags.writeable = False
        sample = cl.CardSample((1920, 1080), (100, 220), area)
        box = (107, 222, 156, 271)
        expected = cl._bright_footer_pixels(np.asarray(sample.crop(box)))
        result = sample.bright_footer(box)
        self.assertEqual(result.dtype, np.uint8)
        np.testing.assert_array_equal(result, expected)
        np.testing.assert_array_equal(result, pixels[:,:,:3].max(axis=2) > 70)
        for outside in ((99,220,115,221), (101,219,114,230),
                        (100,220,164,240), (100,220,150,276)):
            with self.assertRaises(cl.OutsideCardSample):
                sample.bright_footer(outside)

    def test_native_fit_never_decodes_a_footer_to_pillow(self):
        from test_choice_layout import ChoiceLayout
        import panel_design
        frame = np.zeros((720, 1280, 4), np.uint8)
        frames = cl.viewport_frames(1280, 720)
        for i, (x, y, w, h) in enumerate(frames):
            frame[y+245:y+264+i*12, x+50:x+w-50, :3] = 245
            frame[y+313:y+325, x+45:x+90, :3] = 190
        frame[:,:,3] = 255
        sample = cl.CardSample((1280,720),(0,0),frame)
        rows = panel_design.normalize(ChoiceLayout().event((1087,1105,3052)), "popup")["rows"]
        base = cl.place_footers(frames,sample.size,[None]*3)
        expected = cl.fit_live_footers(sample.crop((0,0,*sample.size)),base,rows,"signOnly")
        with patch.object(sample,"crop",side_effect=AssertionError("unexpected copy")):
            result = cl.fit_live_footers(sample,base,rows,"signOnly")
        self.assertEqual(result,expected)

    def test_clear_offset_matches_all_integer_placements(self):
        rng = np.random.default_rng(137)
        for width, h in ((1,1),(7,5),(8,3),(9,12),(17,10),(101,33),(605,162)):
            for _ in range(13):
                # Non-contiguous views mimic the alpha bounds and native rows.
                ink = (rng.random((h,width+6)) < .23).astype(np.uint8)[:,4:4+width]
                lane = np.zeros((h+45,width+14), np.uint8)[:,7:7+width]
                lane[rng.integers(0,h+45,18),rng.integers(0,width,18)] = 1
                for lo,hi in ((0,45),(13,13),(11,35)):
                    free = [y for y in range(lo,hi+1) if not (lane[y:y+h]&ink).any()]
                    for anchor in (-15,0,16,27,50):
                        expected = min(free, key=lambda y: abs(y-anchor), default=None)
                        self.assertEqual(cl._clear_offset(lane,ink,lo,hi,anchor),expected)
        self.assertEqual(cl._clear_offset(np.array([[0],[1],[0]],np.uint8),
                         np.ones((1,1),np.uint8),0,2,1),0)

    def test_full_fallback_matches_every_pixel_including_strip_seams(self):
        rng = np.random.default_rng(27)
        for w,h in ((1000,600),(1280,720),(1600,900),(1920,1080),(2560,1440),
                    (3200,1800),(3840,2160),(1919,1079),(3440,1440)):
            with self.subTest(w=w,h=h):
                raw = rng.integers(0,256,(h,w,4),dtype=np.uint8)
                frame = cl.CardSample((w,h),(0,0),raw)
                ref = Image.frombuffer("RGBX",frame.size,raw,"raw","RGBX",0,1)
                ref.thumbnail((1280,720))
                rgb = cv2.cvtColor(np.asarray(ref),cv2.COLOR_BGRA2RGB)
                actual = cl._rgb_thumbnail(frame)
                np.testing.assert_array_equal(actual,rgb)
                expect = cl._frame_colors(rgb)
                mask = cl._frame_mask(actual)
                np.testing.assert_array_equal(mask,expect)
                kernel = np.ones((3,3),np.uint8)
                old = cv2.morphologyEx(expect.astype(np.uint8)*255,cv2.MORPH_CLOSE,kernel)
                new = cv2.morphologyEx(mask.view(np.uint8),cv2.MORPH_CLOSE,kernel)
                np.testing.assert_array_equal(old,new*255)
                del raw,frame,ref


if __name__ == "__main__":
    unittest.main()
