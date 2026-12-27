"""Offline playbook input replay. No windows or real key state."""
from types import SimpleNamespace as NS
from unittest import TestCase, main
from unittest.mock import Mock, patch

import overlay
import playbook_overlay as hud
import win_overlay as win
from playbook_interaction import BOOK_KEY, GuideInput


class ManualEdges(TestCase):
    def setUp(self):
        self.hold = win.ManualHold()
        self.api = self.enterContext(patch.object(win, 'u32'))
        self.api.RegisterRawInputDevices.return_value = True
        self.api.PeekMessageW.return_value = False
        self.keys = set()
        self.api.GetAsyncKeyState.side_effect = lambda k: 0x8000 if k in self.keys else 0
        self.active = Mock(return_value=100)
        for module in (win, overlay):
            self.enterContext(patch.object(module, 'foreground', self.active))
            self.enterContext(patch.object(module, '_window_pid', return_value=51))
            self.enterContext(patch.object(module, '_manual_hold', self.hold))
        self.guide = NS(identity=(100, 12), progress=NS(routes=[{}]), book=GuideInput(), hide=Mock())

    def sample(self, *keys, rearm=False, entry=False, tab=False, raw=False):
        self.keys = set(keys)
        self.hold.down = raw
        result = overlay._manual_input(self.guide, NS(pid=51), 1234, 100, self.api.GetAsyncKeyState,
                                       tab, entry, tab_switch=True, rearm=rearm)
        self.bound, self.reader, opened = result
        return opened

    def release_in_wait(self, *, tab=False):
        self.keys = {9} if tab else set()
        self.hold.down = False
        with patch.object(hud, 'time') as timer:
            timer.monotonic.side_effect = [0, 0]
            self.assertFalse(overlay._manual_wait(self.guide, 100, self.bound, .04, self.reader, tab, True))
            timer.sleep.assert_not_called()

    def test_press_after_escape_when_only_wait_saw_release(self):
        self.assertFalse(self.sample())
        self.assertTrue(self.sample(BOOK_KEY))
        self.assertFalse(self.sample(BOOK_KEY, 27))
        self.release_in_wait()
        self.assertTrue(self.sample(BOOK_KEY))
        self.assertTrue(self.sample(BOOK_KEY))
        self.assertEqual(self.guide.book.visit, 2)
        self.assertFalse(self.sample())

    def test_fresh_press_after_focus_rearm_raw_only(self):
        self.assertFalse(self.sample())
        self.guide.book.poll(self.guide, False, None, False)
        self.assertFalse(self.sample(rearm=True, raw=True))
        self.assertFalse(self.sample(raw=True))
        self.release_in_wait()
        self.assertTrue(self.sample(raw=True))
        self.assertEqual(self.guide.book.visit, 1)

    def test_polling_only_repress_after_modified_key(self):
        self.api.RegisterRawInputDevices.return_value = False
        self.assertFalse(self.sample())
        self.assertFalse(self.sample(BOOK_KEY, 17))
        self.assertFalse(self.bound)
        self.release_in_wait()
        self.assertTrue(self.sample(BOOK_KEY))
        self.assertFalse(self.sample())

    def test_release_does_not_close_pinned_or_replay_taps(self):
        self.assertFalse(self.sample())
        self.assertTrue(self.sample(BOOK_KEY, entry=True))
        self.release_in_wait()
        self.assertTrue(self.sample())
        self.assertTrue(self.guide.book.pinned)
        self.assertFalse(self.sample(BOOK_KEY))
        self.release_in_wait()
        self.assertFalse(self.sample())
        self.assertEqual(self.guide.book.visit, 1)

    def test_revoked_owner_inside_release_sample_is_not_a_key_up(self):
        self.assertFalse(self.sample())
        self.assertTrue(self.sample(raw=True))
        self.api.PeekMessageW.side_effect = [True, False]
        self.api.DispatchMessageW.side_effect = lambda _: self.hold.close()
        with patch.object(hud, 'time') as timer:
            timer.monotonic.side_effect = [0, 0]
            self.assertTrue(overlay._manual_wait(self.guide, 100, self.bound, .04, self.reader, False, True))
        self.assertIsNone(self.guide.book.identity)
        self.guide.hide.assert_called_once()
        self.api.PeekMessageW.side_effect = None
        self.assertFalse(self.sample(BOOK_KEY, rearm=True))
        self.assertFalse(self.sample(BOOK_KEY))

    def test_tab_cancel_does_not_replay_completed_hold(self):
        self.assertFalse(self.sample())
        self.assertFalse(self.sample(BOOK_KEY, tab=True))
        self.release_in_wait(tab=True)
        self.assertFalse(self.sample())
        self.assertEqual(self.guide.book.visit, 0)



class PhysicalCoordinates(TestCase):
    """Physical pixel model only. Test doubles never call the real OS."""
    def test_shop_and_circle_on_negative_monitor(self):
        from PIL import Image
        import game_status_badge as badge
        import shop_dock
        from route_progress import Progress

        api = self.enterContext(patch.object(win, 'u32'))
        self.enterContext(patch.object(win, 'foreground', return_value=100))
        self.enterContext(patch.object(win, '_window_pid', return_value=51))
        self.enterContext(patch.object(shop_dock.ui, 'icon',
            side_effect=lambda kind, ident, size: Image.new('RGBA', (size, size))))
        api.IsIconic.return_value = False
        api.WindowFromPoint.return_value = 70
        point = win.wt.POINT()

        def cursor(info):
            info._obj.flags, info._obj.hCursor, info._obj.ptScreenPos = 1, 777, point
            return True

        def position(p, x, y):
            p._obj.x, p._obj.y = x, y
            return True

        def bounds(hwnd, rect):
            rect._obj.right, rect._obj.bottom = w, h
            return True

        api.GetCursorPos.side_effect = lambda p: position(p, point.x, point.y)
        api.ClientToScreen.side_effect = lambda hwnd, p: position(p, left, top)
        api.GetClientRect.side_effect = bounds
        api.GetCursorInfo.side_effect = cursor
        route = dict(id='a', title='甲', heroId=119, runes=[], items=[dict(id=6676, name='收集者')])
        progress = Progress([route, dict(route, id='b', title='乙')])
        for w, h in ((1920, 1080), (2400, 1350), (2880, 1620), (3840, 2160)):
            with self.subTest(pixels=(w, h)):
                left, top = -w, -h//4
                panel = Mock(visible=True, backgrounded=False)
                target = (100, (left, top, left+w, top+h), 'game')
                badge.GameStatusBadge._paint(panel, None, target, (w, h), '运行中',
                                              'entry', True, rune_id=1, clickable=True)
                disc = panel.show_image.call_args.kwargs['hotspots']['open-book']
                dock, regions = shop_dock.render_dock(progress, 0, None, h/1080, w//4)
                for anchor, rect in ((panel.inline_anchor, disc),
                                     ((w-dock.width, h//4), regions['gear-0'])):
                    panel.pos = (left + anchor[0], top + anchor[1])
                    l, t, r, b = rect
                    x, y = (l+r)//2, (t+b)//2
                    point.x, point.y = panel.pos[0]+x, panel.pos[1]+y
                    self.assertEqual(win.cursor_local(panel), (x, y))
                    self.assertTrue(win._cursor_target_active((100, 51), 70, win.Panel._inside_client))
                    point.x = left+w
                    self.assertFalse(win._cursor_target_active((100, 51), 70, win.Panel._inside_client))
                    point.x, point.y = left, top+h
                    self.assertFalse(win._cursor_target_active((100, 51), 70, win.Panel._inside_client))
        api.SetCursor.assert_not_called()


if __name__ == '__main__':
    main()
