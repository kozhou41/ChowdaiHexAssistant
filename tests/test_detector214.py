"""Headliner capture lifetime regressions. No window, real capture or game."""
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image
import match_headliner


class AnnouncementCapture(unittest.TestCase):
    target = (5, (-1440, 40, -160, 760), 'game')

    def setUp(self):
        self.active = self.opened = self.closed = 0
        self.boxes, self.images = [], []
        self.owner = self.target
        self.loss_after = self.failure = None
        case = self

        class Capture:
            def __enter__(self):
                case.assertEqual(case.active, 0)
                case.active += 1
                case.opened += 1
                return self

            def __exit__(self, *exc):
                case.active -= 1
                case.closed += 1

            def grab(self, box):
                case.assertEqual(case.active, 1)
                case.boxes.append(box)
                if case.failure == 'grab':
                    raise OSError('synthetic capture failure')
                if len(case.boxes) == case.loss_after:
                    case.owner = None
                w, h = box['width'], box['height']
                return SimpleNamespace(size=(w, h), raw=bytearray([83, 45, 17, 128]) * (w*h))

        def read(image):
            self.assertEqual(self.active, 0)
            if self.failure == 'ocr':
                raise RuntimeError('synthetic read failure')
            self.images.append((image.size, image.getpixel((0, 0)), image.getpixel((40, 40))))
            return [{'text': str(len(self.images))}]

        overlay = SimpleNamespace(foreground_target=lambda: self.owner,
                                  passive_choice_target=lambda target, pid: None,
                                  visible_panel_rects=lambda: [(-1420, 48, -1395, 75)])
        self.enterContext(patch.dict(sys.modules, {
            'win_overlay': overlay, 'ocr_cards': SimpleNamespace(ocr_lines=read),
            'mss': SimpleNamespace(MSS=Capture),
        }))

    def tearDown(self):
        self.assertEqual(self.active, 0)
        self.assertEqual(self.opened, self.closed)

    def test_surface_is_closed_before_conversion_and_ocr(self):
        convert = Image.frombytes

        def checked(*args):
            self.assertEqual(self.active, 0)
            return convert(*args)

        with patch.object(Image, 'frombytes', checked):
            self.assertEqual(match_headliner.read_announcements(self.target), ['1', '2', '3'])
        self.assertEqual(self.closed, 3)
        self.assertEqual([(b['left'], b['top']) for b in self.boxes],
                         [(-1414, 54), (-1133, 278), (-1069, 515)])
        rgb = (17, 45, 83)
        self.assertEqual(self.images, [((998, 223), (0, 0, 0), rgb),
                                       ((704, 245), rgb, rgb), ((576, 180), rgb, rgb)])

    def test_unavailable_before_first_capture(self):
        self.owner = None
        self.assertEqual(match_headliner.read_announcements(self.target, 7), [])
        self.assertEqual(self.opened, 0)

    def test_owner_loss_after_second_grab_discards_first_region(self):
        self.loss_after = 2
        self.assertEqual(match_headliner.read_announcements(self.target, 7), [])
        self.assertEqual((len(self.boxes), len(self.images)), (2, 1))

    def test_failed_capture_closes_context(self):
        self.failure = 'grab'
        with self.assertRaisesRegex(OSError, 'synthetic capture'):
            match_headliner.read_announcements(self.target)
        self.assertEqual(self.closed, 1)

    def test_ocr_exception_does_not_retain_surface(self):
        self.failure = 'ocr'
        with self.assertRaisesRegex(RuntimeError, 'synthetic read'):
            match_headliner.read_announcements(self.target)
        self.assertEqual(self.closed, 1)


if __name__ == '__main__':
    unittest.main()
