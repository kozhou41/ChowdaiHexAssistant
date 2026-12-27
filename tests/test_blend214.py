"""Lossless 4K queue storage. No windows, live game, microphone or network."""
import ctypes
from concurrent.futures import ThreadPoolExecutor
import hashlib
import unittest
from unittest.mock import patch

import numpy as np

from choice_glow_hud import ChoiceGlow
import choice_square_light as fx
from layer_pixels import InsetLayer, LayerPixels, write_layer


class BlendStorage(unittest.TestCase):
    def test_clock_does_not_skip_the_first_rim_or_retain_a_canvas_in_the_tail(self):
        for signal in fx.CLIPS:
            self.assertEqual([i-fx.PEAK_FRAME[signal] for i in range(fx.entry_frame_count(signal))
                              if fx.blending(signal,i)], list(range(46,65)))

    def test_smaller_projections_and_heavy_clipping_have_no_queue_penalty(self):
        for size in ((321,527),(430,702),(612,998)):
            self.assertFalse(fx.blend_storage(*size))
        self.assertTrue(fx.blend_storage(645,1053))
        img = np.zeros((1659,1465,4),np.uint8)
        scratch = np.empty((1152,1008,4),np.uint8)
        self.assertIsNone(fx._pack_layer(img,scratch,img.nbytes+1024**2))
        self.assertIsNone(fx._pack_layer(img[55:],scratch,img.nbytes))
        self.assertIsNone(fx._pack_layer(img,scratch[:,::-1]))

    def test_nonzero_colour_even_under_zero_alpha_must_keep_the_original(self):
        img = np.zeros((1659,1465,4),np.uint8)
        scratch = np.empty((1152,1008,4),np.uint8)
        for y,x in ((0,730),(1658,730),(500,292),(500,1172),(276,0),(1541,1464)):
            for c in range(4):
                img[y,x,c] = 128
                self.assertIsNone(fx._pack_layer(img,scratch))
                img[y,x,c] = 0
        self.assertIsNotNone(fx._pack_layer(img,scratch))
        self.assertIsNone(fx._pack_layer(img[:,:-1],scratch))
        self.assertIsNone(fx._pack_layer(img,scratch[:500]))
        self.assertIsNone(fx._pack_layer(img[:500],scratch))

    def test_restore_clears_the_previous_frame_and_preserves_guard_bytes(self):
        img = np.zeros((1659,1465,4),np.uint8)
        img[276:1541,293:1172] = [17,23,29,33]
        backing = np.empty((1152,1008,4),np.uint8)
        layer,x,y = fx._upload(img,-410,-384,None,scratch=backing)
        self.assertIsInstance(layer,InsetLayer)
        self.assertTrue(np.shares_memory(layer.pixels,backing))
        self.assertEqual((x,y),(-410,-384))
        dest = np.full(img.nbytes+32,133,np.uint8)
        for attempt in range(2):
            dest[16:-16] = 173-attempt
            write_layer(ctypes.c_void_p(dest.ctypes.data+16),layer,True)
            self.assertEqual(dest[16:-16].tobytes(),img.tobytes())
        self.assertEqual(layer.bgra,img.tobytes())
        self.assertTrue((dest[:16]==133).all() and (dest[-16:]==133).all())

    def test_clipped_projection_and_old_frame_are_safe_on_retry(self):
        bounds = (-858,-384,2982,1776)
        pool = fx.BlendScratch()
        original = np.zeros((1152,1008,4),np.uint8)
        original[440:620,310:600] = [36,43,60,101]
        expected = fx._upload(*fx._project_image(original,645,1053),bounds)
        first,x,y = pool.project(original.copy(),645,1053,bounds)
        self.assertIsInstance(first,InsetLayer)
        self.assertEqual((x,y,first.size),(expected[1],expected[2],expected[0].size))
        self.assertEqual(first.bgra,bytes(expected[0].bgra))
        full = np.full_like(original,32)
        second,_,_ = pool.project(full,645,1053,bounds)
        self.assertIsInstance(second,LayerPixels)
        self.assertIsNone(pool.canvas)
        digest = hashlib.sha256(second.bgra).hexdigest()
        pool.project(np.zeros_like(original),645,1053,bounds)
        self.assertEqual(digest,hashlib.sha256(second.bgra).hexdigest())
        self.assertEqual(first.bgra,bytes(expected[0].bgra))

    def test_interleaved_slots_same_clip_match_independent_decode(self):
        self.addCleanup(fx.release_entry_cache,anchors=True)
        def run(slot,shared):
            layer,x,y = fx.render(645,1053,'win',133,tier='gold',slot=slot,
                                   protect=False,extend=True,shared=shared,
                                   peers=(0,1,2) if shared else (),
                                   blend=fx.BlendScratch() if shared else None,
                                   bounds=(-858,-384,2982,1776))
            if shared:
                self.assertIsInstance(layer,InsetLayer)
            return (x,y,hashlib.sha256(layer.bgra).digest())
        expected = [run(s,False) for s in range(3)]
        self.assertEqual(len(set(expected)),3)
        with ThreadPoolExecutor(max_workers=3) as workers:
            results=[workers.submit(run,s,True) for s in [2,0,1]]
            self.assertEqual([f.result(timeout=7) for f in results],[expected[s] for s in [2,0,1]])
        self.assertIsNone(fx._source('win',133,'gold').pixels)

    def test_cancel_detaches_the_scratch_and_cancels_the_queue(self):
        slot = ChoiceGlow(self.fail)
        self.addCleanup(slot.close)
        old = slot.blend = fx.BlendScratch()
        with patch.object(fx,'_project_image',side_effect=AssertionError):
            slot._cancel_square()
        self.assertIsNone(slot.blend)
        self.assertIsNone(old.canvas)

    def test_invalid_dimensions_rejected_before_any_write(self):
        dest=(ctypes.c_ubyte*64)()
        for bad in (np.ones((5,4,4),np.uint8), np.ones((2,2,3),np.uint8), np.ones((1,1,4),np.int16)):
            with self.assertRaises(ValueError):
                write_layer(ctypes.c_void_p(ctypes.addressof(dest)),InsetLayer((4,4),(0,0),bad))
        self.assertFalse(any(dest))


if __name__=='__main__':
    unittest.main()
