"""Panel state changes only. No windows, system input, game or cursor API calls."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import win_overlay as w


class CursorTransitions(unittest.TestCase):
    GAME, PID, NATIVE, ARROW = 101, 77, 0x2abcde, 0x4aa
    BOUNDS = (0, 0, 3840, 2160)
    SHOP = {'shop-routes': (8, 6, 146, 148), 'gear-0': (10, 158, 140, 286)}

    def setUp(self):
        self.api = self.enterContext(patch.object(w, 'u32'))
        self.gdi = self.enterContext(patch.object(w, 'g32'))
        self.enterContext(patch.object(w, '_panels', []))
        self.enterContext(patch.object(w, '_button_copy', None))
        self.pid = self.enterContext(patch.object(w, '_window_pid', return_value=self.PID))
        self.focus = self.enterContext(patch.object(w, 'foreground', return_value=self.GAME))
        self.api.GetCursorInfo.side_effect = self.sample
        self.api.GetCursor.side_effect = lambda: self.local
        self.api.SetCursor.side_effect = self.set_cursor
        self.api.PeekMessageW.return_value = False
        self.api.IsChild.return_value = self.api.IsIconic.return_value = False
        self.api.DefWindowProcW.return_value = 99
        self.api.CreateWindowExW.side_effect = iter(range(500, 550))
        self.api.WindowFromPoint.return_value = self.GAME
        self.local, self.displayed = self.ARROW, self.NATIVE
        self.game_inside = True

    def sample(self, ptr):
        info = ptr._obj
        info.flags = int(bool(self.displayed))
        info.hCursor = self.displayed
        info.ptScreenPos = w.wt.POINT(3270, 600)
        return True

    def set_cursor(self, value):
        self.local = self.displayed = value

    def panel(self):
        panel = w.Panel.__new__(w.Panel)
        panel.hwnd = 201 + len(w._panels)
        panel._cls = 'offline'
        panel.target_kind = 'game'
        panel.game = panel.target_hwnd = self.GAME
        panel.target_rect = self.BOUNDS
        panel._painted_owner = None
        panel._game_cursor = panel._pressed = None
        panel.over_game = True
        panel.visible = panel.desired = panel.preserve_game_cursor = False
        panel.disabled = panel.hidden_by_focus = panel.backgrounded = False
        panel._controls, panel._actions = {}, []
        panel._inside_client = lambda *_: self.game_inside
        panel.pos = (0, 0)
        panel.place = lambda *_: panel.pos
        panel._present_foreground = lambda: True
        panel.follow_target = panel._check_visible = panel._log = lambda *_: None
        panel._upload, panel.watch = Mock(), Mock()
        w._panels.append(panel)
        return panel

    def show(self, p, badge=False):
        if badge:
            import game_status_badge as status
            image = SimpleNamespace(size=(84, 84), width=84, height=84)
            with patch.object(status, '_entry_image', return_value=image):
                status.GameStatusBadge._paint(p, None, (self.GAME, self.BOUNDS, 'game'),
                                              (3840, 2160), '运行中', 'entry', True, clickable=True)
            self.assertIn(('open-book', (4, 4, 80, 80)), p._controls.values())
            self.gdi.CreateEllipticRgn.assert_called_with(0, 0, 76, 76)
        else:
            self.assertTrue(p.show_image(SimpleNamespace(size=(150, 298)), hotspots=self.SHOP))
        return next(iter(p._controls))

    def hover(self, p, control):
        self.api.WindowFromPoint.return_value = control
        return p._wndproc(control, w.WM_SETCURSOR, control, w.HTCLIENT)

    def obscure(self, p):
        # The game was under the pointer before the panel was promoted. During
        # the next read hit testing already resolves to the overlay artwork.
        self.api.WindowFromPoint.return_value = p.hwnd
        self.displayed = self.ARROW
        return True

    def test_first_appearance_captures_only_verified_prepaint_game_sample(self):
        for badge in (False, True):
            with self.subTest(badge=badge):
                w._panels.clear()
                self.api.WindowFromPoint.return_value = self.GAME
                self.displayed, self.local = self.NATIVE, self.ARROW
                p = self.panel()
                p._present_foreground = lambda: self.obscure(p)
                self.api.SetCursor.reset_mock()
                button = self.show(p, badge)
                self.api.SetCursor.assert_not_called()
                self.hover(p, button)
                self.assertEqual(self.local, self.NATIVE)
                for control in list(p._controls) * 10:
                    self.hover(p, control)
                self.api.SetCursor.assert_called_once_with(self.NATIVE)

    def test_return_from_desktop_recovers_game_hidden_pointer_before_promotion(self):
        p = self.panel()
        button = self.show(p, True)
        self.focus.return_value = 909
        p.tick()
        self.assertFalse(p.visible)
        self.assertIsNone(p._game_cursor)
        self.focus.return_value = self.GAME
        self.api.WindowFromPoint.return_value = self.GAME
        self.displayed = None
        p._present_foreground = lambda: self.obscure(p)
        p.tick()
        self.assertTrue(p.visible)
        self.hover(p, button)
        self.api.SetCursor.assert_called_once_with(None)
        self.api.ShowCursor.assert_not_called()

    def test_unknown_pointer_never_inferred_from_badge_or_shop(self):
        p = self.panel()
        self.api.WindowFromPoint.return_value = p.hwnd
        button = self.show(p)
        for _ in range(10):
            self.hover(p, button)
            p.tick()
        self.assertIsNone(p._game_cursor)
        self.api.SetCursor.assert_not_called()
        self.api.WindowFromPoint.return_value = self.GAME
        p.tick()
        self.displayed = self.ARROW
        self.hover(p, button)
        self.api.SetCursor.assert_called_once_with(self.NATIVE)

    def test_focus_loss_invalidates_sibling_before_it_ticks(self):
        for lose_by_tick in (False, True):
            with self.subTest(tick=lose_by_tick):
                w._panels.clear()
                self.api.SetCursor.reset_mock()
                self.focus.return_value = self.api.WindowFromPoint.return_value = self.GAME
                self.displayed = self.NATIVE
                shop, badge = self.panel(), self.panel()
                item, disc = self.show(shop), self.show(badge, True)
                self.assertEqual(shop._game_cursor, badge._game_cursor)
                self.focus.return_value = 909
                if lose_by_tick:
                    shop.tick()
                else:
                    self.assertEqual(self.hover(shop, item), 99)
                self.assertIsNone(badge._game_cursor)
                self.focus.return_value = self.GAME
                self.local = self.displayed = self.ARROW
                self.hover(badge, disc)
                self.api.SetCursor.assert_not_called()

    def test_pointer_leaves_between_hit_and_direct_application(self):
        p = self.panel()
        button = self.show(p)
        def moved():
            self.api.WindowFromPoint.return_value = 909
            return self.ARROW
        self.displayed = self.ARROW
        self.api.GetCursor.side_effect = moved
        self.hover(p, button)
        self.api.SetCursor.assert_not_called()
        self.api.CopyImage.assert_not_called()

    def test_foreground_change_during_upload_cannot_reuse_early_sample(self):
        p = self.panel()
        def change(_):
            self.focus.return_value = 909
        p._upload.side_effect = change
        p._passive_game_visible = lambda: False
        self.assertFalse(p.show_image(SimpleNamespace(size=(150, 298)), hotspots=self.SHOP))
        self.assertIsNone(p._game_cursor)
        self.api.SetCursor.assert_not_called()

    def test_live_shop_layout_and_sibling_badge_on_repeated_hover(self):
        from PIL import Image
        import shop_dock
        from route_progress import Progress
        item = dict(id=6676, name='收集者')
        route = dict(id='a', title='甲', heroId=119, runes=[], items=[item])
        progress = Progress([route, dict(route, id='b', title='乙')])
        self.enterContext(patch.object(shop_dock.ui, 'icon',
                                       side_effect=lambda kind, ident, size: Image.new('RGBA', (size, size))))
        badge, shop = self.panel(), self.panel()
        disc = self.show(badge, True)
        self.hover(badge, disc)
        for drawer in (None, 'routes', 'gear-0', None):
            image, areas = shop_dock.render_dock(progress, 0, drawer, 2, 800)
            if drawer is None:
                self.assertEqual(areas, self.SHOP)
            if drawer == 'routes':
                self.assertIn('policy-auto', areas)
            self.assertTrue(shop.show_image(image, hotspots=areas))
            self.assertEqual(dict(shop._controls.values()), areas)
            for button in list(shop._controls):
                self.local = self.displayed = self.ARROW
                self.api.SetCursor.reset_mock()
                for _ in range(4):
                    self.hover(shop, button)
                    shop.tick()
                    self.hover(badge, disc)
                self.api.SetCursor.assert_called_once_with(self.NATIVE)
                self.assertEqual(shop._wndproc(button, w.WM_NCHITTEST, 0, 0), w.HTCLIENT)
            self.assertEqual(shop._wndproc(shop.hwnd, w.WM_NCHITTEST, 0, 0), w.HTTRANSPARENT)
        self.api.ShowCursor.assert_not_called()

    def test_prepaint_rejects_foreign_child_and_outside_game(self):
        for foreign_child in (False, True):
            with self.subTest(foreign_child=foreign_child):
                w._panels.clear()
                p = self.panel()
                self.api.WindowFromPoint.return_value = 881 if foreign_child else self.GAME
                self.api.IsChild.return_value = foreign_child
                self.pid.side_effect = lambda hwnd: self.PID if hwnd == self.GAME else 0
                self.game_inside = foreign_child
                self.displayed = self.NATIVE
                p._present_foreground = lambda: self.obscure(p)
                control = self.show(p, True)
                self.game_inside = True
                self.hover(p, control)
                self.assertIsNone(p._game_cursor)
                self.api.SetCursor.assert_not_called()


if __name__ == '__main__':
    unittest.main()
