"""Test the playbook-only channel with simulated foreground and a real named Windows page."""
import ctypes
import mmap
import os
import uuid
import unittest
from unittest.mock import patch, Mock
import win_overlay as win
import test_hotkey207 as inputs
from playbook_interaction import BOOK_KEY

class PlaybookTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        inputs.ManualDispatch.setUpClass()

    def setUp(self):
        t = self.t = inputs.ManualDispatch()
        self.addCleanup(t.doCleanups)
        t.setUp()
        self.assertFalse(t.step())
        self.s = t.hold.session
        self.s.kernel = Mock()
        self.s.kernel.GetTickCount.return_value = 1600
        self.s.wake = 11
        self.s.words = [0, 0]
        self.assertFalse(t.step())

    def feed(self, down, *, seq=2, stamp=1600, pid=51):
        self.s.words[1] = (pid << 32) | stamp | seq | int(down)

    def test_six_real_hold_durations_under_no_normal_input(self):
        for i, duration in enumerate((421,1830,354,462,464,552),1):
            now = 1600 + 2500*i
            for ms in range(now,now+duration,20):
                self.s.kernel.GetTickCount.return_value = ms
                self.feed(True,seq=i*2,stamp=ms&~15)
                self.assertTrue(self.t.step())
            self.feed(False,seq=i*2,stamp=ms&~15)
            self.assertFalse(self.t.step())
        self.assertEqual(self.t.guide.book.visit,6)

    def test_absent_or_stale_falls_back(self):
        self.feed(True,pid=53)
        self.assertFalse(self.t.step())
        self.feed(True,stamp=1440)
        self.assertFalse(self.t.step())
        self.assertTrue(self.t.step(BOOK_KEY))
        self.assertFalse(self.t.step())

    def test_tab_priority_and_pin(self):
        self.feed(True)
        self.assertFalse(self.t.step(tab=True))
        self.assertTrue(self.t.step())
        self.feed(False)
        self.assertFalse(self.t.step())
        self.assertTrue(self.t.step(entry=True))
        self.feed(True,seq=4)
        self.assertFalse(self.t.step())

    def test_lost_foreground_forgets_the_whole_request(self):
        self.feed(True)
        self.assertTrue(self.t.step())
        self.assertFalse(self.t.step(focused=False))
        self.assertEqual(self.s.words,[0,0])
        self.assertFalse(self.t.step())
        self.feed(True,seq=4)
        self.assertFalse(self.t.step())
        self.feed(False,seq=4)
        self.assertFalse(self.t.step())
        self.feed(True,seq=6)
        self.assertTrue(self.t.step())
        self.assertFalse(self.t.step(live=False))
        self.assertEqual(self.s.words,[0,0])

    def test_release_then_make_between_frames(self):
        self.feed(True)
        self.assertTrue(self.t.step())
        self.feed(True,seq=4)
        self.assertTrue(self.t.step())
        self.assertEqual(self.t.guide.book.visit,2)

    def test_raw_registration_unavailable(self):
        self.t.hold.close()
        self.t.api.RegisterRawInputDevices.return_value=False
        self.assertFalse(self.t.step())
        self.feed(True)
        self.assertTrue(self.t.step())
        self.feed(False)
        self.assertFalse(self.t.step())

    def test_disconnect_and_tick_wrap(self):
        self.s.kernel.GetTickCount.return_value=16
        self.feed(True,stamp=0xfffffff0)
        self.assertTrue(self.t.step())
        self.s.kernel.GetTickCount.return_value=300
        self.assertFalse(self.t.step())

    def test_real_named_page_and_event(self):
        tag=uuid.uuid4().hex
        name='Local\\HaiDou.Playbook.'+tag
        k=ctypes.WinDLL('kernel32')
        k.CreateEventW.restype=ctypes.c_void_p
        ev=k.CreateEventW(None,False,False,name+'.wake')
        self.assertTrue(ev)
        self.addCleanup(k.CloseHandle,ctypes.c_void_p(ev))
        with mmap.mmap(-1,16,tagname=name) as m, patch.dict(os.environ,HAIDOU_PLAYBOOK_SESSION=tag):
            bridge=win.PlaybookSession()
            try:
                self.assertEqual(bridge.sample(51,100),(None,False))
                self.assertEqual(k.WaitForSingleObject(ctypes.c_void_p(ev),100),0)
                self.assertEqual(int.from_bytes(m[4:8],'little'),51)
                stamp=bridge.kernel.GetTickCount() & ~15
                m[8:16]=((51<<32)|stamp|3).to_bytes(8,'little')
                self.assertEqual(bridge.sample(51,100),(True,False))
                bridge.reset()
                self.assertEqual(m[:],bytes(16))
            finally:
                bridge.close()
