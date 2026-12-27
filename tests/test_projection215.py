"""Verify exact Win32 layer reconstruction and guard the source boundary."""
import ctypes
import unittest

import numpy as np

import choice_square_light as fx
from layer_pixels import InsetLayer, LayerPixels, write_layer


class EntryPadding(unittest.TestCase):
    def check(self, source, width, height, bounds, reduced):
        full,left,top=fx._project_image(source,width,height)
        prior,x,y=fx._upload(full,left,top,bounds)
        projected=fx._entry_projection(source,width,height)
        layer,x1,y1=fx._entry_upload(projected,width,height,bounds)
        self.assertEqual((x,y,prior.size),(x1,y1,layer.size))
        self.assertIsInstance(layer,InsetLayer if reduced else LayerPixels)
        size=prior.size[0]*prior.size[1]*4
        target=np.full(size+32,177,dtype=np.uint8)
        for fill in (255,111):
            target[16:-16]=fill
            write_layer(ctypes.c_void_p(target.ctypes.data+16),layer,True)
            self.assertTrue(np.array_equal(target[16:-16],np.frombuffer(prior.bgra,np.uint8)))
            self.assertTrue((target[:16]==177).all() and (target[-16:]==177).all())

    def test_projection_preserves_subpixel_grid_and_transparent_clips(self):
        rng=np.random.default_rng(215)
        source=np.zeros((1152,1008,4),np.uint8)
        source[:1070,:798]=rng.integers(0,256,(1070,798,4),dtype=np.uint8)
        for width,height in ((322,526),(444,730),(445,731),(645,1053),(701,1117)):
            for bounds in (None,(-158,-264,1000,1024)):
                self.check(source,width,height,bounds,width>=444)
        x,y,right,bottom=fx.project(645,1053)
        for bounds in [(x,y,x+240,y+90),(right-20,y,right,bottom),(x,bottom-50,right,bottom)]:
            self.check(source,645,1053,bounds,True)

    def test_nonzero_single_channel_disallows_omission(self):
        pixels=np.zeros((1152,1008,4),np.uint8)
        for y,x in ((0,798),(1070,0),(1071,799),(1151,1007)):
            for c in range(4):
                pixels[y,x,c]=1
                self.assertIsNone(fx._entry_projection(pixels,645,1053,fallback=fx.BlendScratch()))
                pixels[y,x,c]=0
        pixels[1070,12,0]=1
        self.check(pixels,645,1053,None,False)

    def test_clipping_does_not_pin_a_large_allocation(self):
        source=np.zeros((1152,1008,4),np.uint8)
        partial=fx._entry_projection(source,645,1053)
        self.assertLess(partial.nbytes,8*1024*1024)
        layer,x,y=fx._entry_upload(partial,645,1053,(0,0,100,100))
        self.assertFalse(np.shares_memory(layer.pixels,partial))
        with self.assertRaises(ValueError):
            fx._entry_upload(partial,645,1053,(-2000,0,-1000,200))

    def test_last_blend_drops_canvas_and_matches_unshared(self):
        self.addCleanup(fx.release_entry_cache,anchors=True)
        scratch=fx.BlendScratch()
        scratch.canvas=np.empty((1659,1465,4),np.uint8)
        k=dict(signal='route',index=fx.PEAK_FRAME['route']+64,protect=False,extend=True,
               bounds=(-858,-384,2982,1776),tier='gold',slot=0)
        expected,x,y=fx.render(645,1053,shared=False,**k)
        layer,x1,y1=fx.render(645,1053,shared=True,peers=(0,1),blend=scratch,**k)
        self.assertIsNone(scratch.canvas)
        self.assertEqual((x,y,expected.size),(x1,y1,layer.size))
        self.assertTrue(np.array_equal(np.frombuffer(layer.bgra,np.uint8),np.frombuffer(expected.bgra,np.uint8)))
