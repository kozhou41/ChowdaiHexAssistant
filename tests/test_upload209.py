"""Full-frame light uploads to real memory DCs. Never create a window or access a desktop DC."""
import ctypes as ct
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image

import win_overlay as win
from choice_glow_hud import ChoiceGlow
from layer_pixels import LayerPixels


class Offscreen(win.Panel):
    def __init__(self):
        # The original constructor would register a window class and create a window.
        self._memdc = self._hbmp = self._stock_bitmap = self._bitmap_size = self._bits = None
        self._glow_surface = None
        self.hwnd = None
        self.visible = self.desired = False
        self._controls = {}
        self._pressed, self._actions = None, []
        self.pos = (0,0)
        self.frames = []

    def show_decoration(self, image):
        self._upload(image)
        return True

    def _commit_bitmap(self, w, h):
        target = self._glow_surface or self
        assert target._bitmap_size == (w,h)
        self.frames.append(ct.string_at(target._bits, w*h*4))

    def close(self):
        self._free_bitmap()
        if self._memdc:
            win.g32.DeleteDC(self._memdc)
            self._memdc = None


def light(level, size=(137,83)):
    return LayerPixels(size, bytes((level,0,0,level))*(size[0]*size[1]))


def send(panel, image, stream=True):
    owner = SimpleNamespace(mon=None, target_hwnd=1, target_rect=(-1920,0,0,1080))
    return ChoiceGlow._present(panel,owner,(50,60),image,stream=stream)


class SharedUpload(unittest.TestCase):
    def panel(self):
        panel = Offscreen()
        self.addCleanup(panel.close)
        return panel

    def test_two_slots_copy_whole_frame_and_release_when_last_hidden(self):
        a,b = self.panel(), self.panel()
        x,y = light(170), light(1)
        for _ in range(3):
            send(a,x)
            send(b,y)
        shared = a._glow_surface
        self.assertIsNotNone(shared)
        self.assertIs(b._glow_surface, shared)
        self.assertEqual(shared.users,2)
        self.assertEqual(a.frames,[x.bgra]*3)
        self.assertEqual(b.frames,[y.bgra]*3)
        self.assertIsNone(a._hbmp)
        a.hide()
        self.assertEqual(shared.users,1)
        send(b,x)
        self.assertEqual(b.frames[-1], x.bgra)
        b.close()
        self.assertIsNone(shared._memdc)
        self.assertIsNone(shared._bits)
        self.assertNotIn(x.size,win._glow_uploads.pool)

    def test_legacy_pil_private_and_partially_updated_panels_never_share(self):
        a,b = self.panel(), self.panel()
        x = light(90)
        send(a,x)
        send(b,x,False)
        self.assertIsNone(b._glow_surface)
        self.assertTrue(b._hbmp)
        b.view_kind = 'inline'
        send(b, x)
        self.assertIsNone(b._glow_surface)
        b.view_kind = 'playbook'
        send(b, Image.new('RGBA',x.size,(18,32,55,255)),False)
        self.assertIsNone(b._glow_surface)
        del b.view_kind
        send(b, x)
        self.assertIs(b._glow_surface,a._glow_surface)
        self.assertIsNone(b._hbmp)
        send(b,Image.new('RGBA',x.size,(255,0,0,255)))
        self.assertIsNone(b._glow_surface)
        self.assertTrue(b._hbmp)
        self.assertEqual(a._glow_surface.users,1)
        send(a,x,False)
        self.assertIsNone(a._glow_surface)
        self.assertTrue(a._hbmp)

    def test_resize_does_not_touch_a_lagging_slot_or_keep_old_sizes(self):
        a,b = self.panel(), self.panel()
        x,y = light(177), light(43,(79,121))
        send(a,x)
        send(b,x)
        old = b._glow_surface
        send(a,y)
        self.assertIsNot(a._glow_surface,old)
        self.assertEqual(old.users,1)
        self.assertEqual(ct.string_at(old._bits,len(x.bgra)), x.bgra)
        send(b,y)
        self.assertIs(a._glow_surface,b._glow_surface)
        self.assertIsNone(old._memdc)
        self.assertNotIn(x.size,win._glow_uploads.pool)

    def test_missing_bytes_failed_commit_and_retry(self):
        a,b = self.panel(), self.panel()
        x,y = light(7), light(28)
        send(a,x)
        with self.assertRaises(ValueError):
            send(b,LayerPixels(x.size,b''))
        self.assertFalse(a._glow_surface.writing)
        with patch.object(b,'_commit_bitmap',side_effect=OSError('offline failure')):
            with self.assertRaises(OSError):
                send(b,y)
        self.assertFalse(a._glow_surface.writing)
        self.assertFalse(b.frames)
        send(a,x)
        send(b,y)
        self.assertEqual(a.frames,[x.bgra]*2)
        self.assertEqual(b.frames,[y.bgra])

    def test_failed_allocation_leaves_no_pool_entry(self):
        a = self.panel()
        for call in ('CreateCompatibleDC','CreateDIBSection','SelectObject'):
            with self.subTest(call=call), patch.object(win.g32,call,return_value=0):
                with self.assertRaises(OSError):
                    send(a,light(1))
                self.assertIsNone(a._glow_surface)
                self.assertNotIn((137,83),win._glow_uploads.pool)
        send(a,light(2))
        self.assertEqual(a._glow_surface.users,1)

    def test_close_during_commit_defers_free_until_return_and_blocks_reentry(self):
        a,b = self.panel(), self.panel()
        x,y = light(33),light(202)
        def commit(*args):
            surface = a._glow_surface
            with self.assertRaises(RuntimeError):
                send(b,y)
            a.close()
            self.assertTrue(surface._hbmp)
            self.assertEqual(ct.string_at(surface._bits,len(x.bgra)),x.bgra)
        with patch.object(a,'_commit_bitmap',side_effect=commit):
            send(a,x)
        self.assertNotIn(x.size,win._glow_uploads.pool)
        send(b,y)
        self.assertEqual(b.frames,[y.bgra])

    def test_threads_and_pending_decodes_are_independent(self):
        a = self.panel()
        x = light(93)
        send(a,x)
        shared = a._glow_surface
        def other():
            b = Offscreen()
            try:
                send(b,light(255))
                self.assertIsNot(b._glow_surface,shared)
                self.assertNotEqual(b._glow_surface._memdc,shared._memdc)
                with self.assertRaises(RuntimeError):
                    a._upload(x)
            finally:
                b.close()
        with ThreadPoolExecutor(max_workers=1) as worker:
            worker.submit(other).result(3)
            pending = worker.submit(light,252)
            a.close()
            self.assertIsNone(shared._hbmp)
            queued = pending.result(3)
            send(a,queued)
            self.assertEqual(a.frames, [x.bgra,queued.bgra])
            self.assertIsNot(a._glow_surface,shared)

    def test_native_commit_uses_correct_dc_without_touching_the_desktop(self):
        a,b = self.panel(),self.panel()
        captured = []
        def commit(hwnd, hdc, pos, size, dc, src, key, blend, flags):
            panel = a if not captured else b
            target = panel._glow_surface or panel
            self.assertEqual(dc,target._memdc)
            captured.append(ct.string_at(target._bits,137*83*4))
            return True
        with (patch.object(Offscreen,'_commit_bitmap',win.Panel._commit_bitmap),
              patch.object(win.u32,'GetDC',return_value=7),
              patch.object(win.u32,'ReleaseDC'),
              patch.object(win.u32,'UpdateLayeredWindow',side_effect=commit)):
            send(a,light(15))
            send(b,light(38))
        self.assertEqual(captured,[light(15).bgra,light(38).bgra])
