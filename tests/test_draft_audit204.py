"""Offline regressions for initial selection and confirmed bench geometry."""
from concurrent.futures import Future
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from mss.exception import ScreenShotError
from PIL import Image, ImageDraw

import initial_draft_cards as initial
import draft_bench_geometry as geometry
import overlay


def screenshot(image):
    return SimpleNamespace(size=image.size, raw=image.tobytes('raw', 'BGRX'))


def scene(slots=(0,1,2)):
    picture = Image.new('RGB', (936,474), '#13162b')
    draw = ImageDraw.Draw(picture)
    for index in slots:
        left = 101 + 259 * index
        draw.line((left,49,left+215,49), fill='#e0d7ce')
    return screenshot(picture)


class DraftAudit204(unittest.TestCase):
    def setUp(self):
        self.reader = initial.InitialDraftCards()
        self.addCleanup(self.reader.close)
        self.target = (11,(-1600,7,-64,871),'client')
        self.capture = Mock()
        self.capture.return_value.grab.return_value = scene()
        self.release = Mock()
        self.paint = self.enterContext(patch.object(initial, 'render_readings', return_value=('drawn', (0,0))))
        self.submit = self.enterContext(patch.object(self.reader.worker, 'submit', side_effect=self.identify))

    @staticmethod
    def identify(_fn, image, frames, *_args):
        result = Future()
        result.set_result(tuple(10+i if f else None for i, f in enumerate(frames)))
        return result

    def probe(self, t, choices=()):
        return self.reader.find(self.target, choices, self.capture, now=t,
                                read_titles=not choices, release_capture=self.release)

    def test_failed_capture_or_partial_buffer_revokes_and_retries(self):
        for error in (ScreenShotError('mode changed'), MemoryError(),
                      SimpleNamespace(size=(936,474), raw=b'bad')):
            for ids in ((10,11,12), ()):
                with self.subTest(case=type(error).__name__,ids=ids):
                    self.reader.reset()
                    self.release.reset_mock()
                    self.release.side_effect = ScreenShotError('already detached')
                    grab = self.capture.return_value.grab
                    grab.side_effect = None
                    self.assertIsNone(self.probe(1.,ids))
                    self.assertIsNotNone(self.probe(1.1,ids))
                    grab.side_effect = [error,scene(),scene()]
                    self.assertIsNone(self.probe(1.3,ids))
                    self.assertIsNone(self.reader.painted)
                    self.assertFalse(self.reader.heroes)
                    self.release.assert_called_once_with()
                    self.assertIsNone(self.probe(1.5,ids))
                    self.assertIsNotNone(self.probe(1.6,ids))

    def test_no_ids_missing_slot_does_not_hide_other_two_or_reuse_old_text(self):
        for missing in range(3):
            with self.subTest(missing=missing):
                self.reader.reset()
                self.submit.reset_mock()
                grab = self.capture.return_value.grab
                grab.return_value = scene()
                self.assertIsNone(self.probe(1.))
                self.assertIsNotNone(self.probe(1.05))
                visible = tuple(i for i in range(3) if i != missing)
                grab.return_value = scene(visible)
                self.assertIsNotNone(self.probe(1.25))
                self.assertEqual(self.paint.call_args.args[1], tuple(10+i for i in visible))
                self.assertIsNone(self.reader.heroes[missing])
                for now in (1.42,1.65,1.91):
                    self.assertIsNotNone(self.probe(now))
                self.assertEqual(self.submit.call_count, 1)
                grab.return_value = scene()
                self.assertIsNotNone(self.probe(2.1))
                self.assertEqual(self.paint.call_args.args[1], tuple(10+i for i in visible))
                self.assertEqual(self.submit.call_count, 2)
                self.assertIsNotNone(self.probe(2.17))
                self.assertEqual(self.paint.call_args.args[1], (10,11,12))

    def test_no_ids_initially_covered_slot_no_repeated_ocr(self):
        self.capture.return_value.grab.return_value = scene((0,2))
        self.assertIsNone(self.probe(1.))
        for now in (1.05,1.3,1.8,2.6):
            self.assertIsNotNone(self.probe(now))
            self.assertEqual(self.paint.call_args.args[1], (10,12))
        self.assertEqual(self.submit.call_count, 1)

    def test_no_ids_single_bevel_or_background_cannot_start_ocr(self):
        for i, slots in enumerate(((), (0,), (1,), (2,))):
            self.capture.return_value.grab.return_value = scene(slots)
            self.assertIsNone(self.probe(1.+i*.2))
        self.submit.assert_not_called()
        self.paint.assert_not_called()

    def test_offset_and_standard_viewport_sizes(self):
        for h in range(203,2161):
            w = round(h * 16/9)
            rect = (-w-42, -64, -42, -64+h)
            box = initial.capture_box(rect)
            self.assertGreaterEqual(box['left'],rect[0])
            self.assertGreaterEqual(box['top'],rect[1])
            self.assertLessEqual(box['left']+box['width'],rect[2])
            self.assertLessEqual(box['top']+box['height'],rect[3])
        for w,h in ((0,0),(320,180),(180,400)):
            self.assertIsNone(initial.capture_box((0,0,w,h)))

    def test_narrow_layout_uses_measured_height_tiles_without_guessing(self):
        for w,h in ((390,300),(380,330),(388,270),(340,250),(300,272),(340,237)):
            with self.subTest(size=(w,h)):
                self.assertLess(round(60*w/1536),16)
                tile = round(60*h/864)
                self.assertGreaterEqual(tile, 16)
                frames = tuple((round((w-tile)/2+(i-4.5)*70.36*h/864),round(12*h/864),tile,tile)
                               for i in range(10))
                row = Image.new("RGB",(w,round(h*.10)),"#03131a")
                self.assertFalse(geometry.bench_slots(w,h))
                self.assertFalse(geometry.bench_slots(w,h,row))
                draw = ImageDraw.Draw(row)
                for i,(x,y,width,height) in enumerate(frames):
                    draw.line((x,y,x+width-1,y),fill="#424242")
                    if i==4:
                        self.assertFalse(geometry.bench_slots(w,h,row,measured_only=True))
                measured = geometry.bench_slots(w,h,row,measured_only=True)
                self.assertEqual(measured,frames)
                self.assertEqual(len(geometry.footer_boxes(measured,h)),10)
                self.assertFalse(geometry.footer_boxes([(x,y+5,width,height) for x,y,width,height in measured],h))

    def test_bench_grab_fault_releases_handle_and_retries_once_ready(self):
        dock = object.__new__(overlay.Shower)
        dock.draft_slot_layout = None
        dock._choice_capture = Mock()
        dock._choice_capture.grab.side_effect = ScreenShotError('display changed')
        dock._choice_capture.close.side_effect = ScreenShotError('detached')
        first = dock._choice_capture
        expected = geometry.bench_slots(1536,864)
        strip = Image.new('RGB', (1536,86), '#03131a')
        draw = ImageDraw.Draw(strip)
        for x,y,w,h in expected:
            draw.line((x-4,y,x+w-5,y),fill='#424242')
        with patch.object(overlay.HEAVY_WORK,'allow', return_value=True), patch.object(overlay.mss,'mss') as create:
            create.return_value.grab.return_value = screenshot(strip)
            self.assertEqual(dock._bench_layout(self.target,True,1.),expected)
            first.close.assert_called_once_with()
            self.assertIsNone(dock._choice_capture)
            self.assertEqual(dock._bench_layout(self.target,True,1.12),expected)
            create.assert_not_called()
            recovered = dock._bench_layout(self.target,True,1.19)
            self.assertEqual(recovered,tuple((x-4,y,w,h) for x,y,w,h in expected))
            dock._bench_layout(self.target,True,2.)
            create.return_value.grab.assert_called_once()


class DraftInk204(unittest.TestCase):
    def test_smallest_caption_keeps_all_ink(self):
        original = ImageDraw.ImageDraw.text
        with patch.object(initial,'hero_stats',return_value=dict(rank=173, total=173, wr=.889, games=300)):
            for h in (203,205,210,225,256,300,360,450,576,692,864):
                calls = []
                def record(draw,xy,*args,**kwargs):
                    calls.append((xy,args,kwargs))
                    return original(draw,xy,*args,**kwargs)
                frame = (16,18,round(h*224/864),round(h*362/864))
                with patch.object(ImageDraw.ImageDraw,'text',record):
                    im,(left,top) = initial.render_readings((frame,),(10,))
                padded = Image.new('RGBA', (im.width+32, im.height+32))
                draw = ImageDraw.Draw(padded)
                for (x,y),args,kw in calls:
                    draw.text((16+x,16+y),*args,**kw)
                l,t,r,b=padded.getbbox()
                self.assertGreaterEqual(min(l,t),16)
                self.assertLessEqual(r,im.width+16)
                self.assertLessEqual(b,im.height+16)
                self.assertGreaterEqual(left,frame[0])
                self.assertLessEqual(left+im.width,frame[0]+frame[2])
                self.assertLessEqual(top+im.height,frame[1]+frame[3])
