"""No native cursor calls, windows, process reads or keyboard input."""
import unittest
from unittest.mock import call, patch

import win_overlay as win


class ButtonCursorCopyTests(unittest.TestCase):
    OWNER = (111, 7)
    BUTTON = 333
    ARROW, FOREIGN, PRIVATE = 0x145, 0x323, 0x624

    def setUp(self):
        self.enterContext(patch.object(win, '_button_copy', None))
        self.enterContext(patch.object(win, '_panels', []))
        self.api = self.enterContext(patch.object(win, 'u32'))
        self.foreground = self.enterContext(patch.object(win, 'foreground', return_value=self.OWNER[0]))
        self.pid = self.enterContext(patch.object(win, '_window_pid', return_value=self.OWNER[1]))
        self.api.GetCursorInfo.side_effect = self.read_global
        self.api.GetCursor.side_effect = lambda: self.thread
        self.api.SetCursor.side_effect = self.apply
        self.api.CopyImage.return_value = self.PRIVATE
        self.api.IsIconic.return_value = False
        self.api.IsChild.return_value = False
        self.api.WindowFromPoint.return_value = self.OWNER[0]
        self.thread, self.displayed = self.ARROW, self.FOREIGN
        self.rejected = {self.FOREIGN}
        self.panel = win.Panel.__new__(win.Panel)
        p = self.panel
        p.target_kind = 'game'
        p.game = p.target_hwnd = self.OWNER[0]
        p._painted_owner = self.OWNER
        p.visible = p.over_game = p.preserve_game_cursor = True
        p.disabled = p.backgrounded = p.hidden_by_focus = False
        p.hwnd, p._game_cursor = 222, None
        p._inside_client = lambda hwnd, point: True
        p._controls = {self.BUTTON: ('open-book', (0, 0, 76, 76)),
                       444: ('gear-0', (0, 100, 70, 165)),
                       555: ('shop-routes', (0, 30, 70, 96))}

    def read_global(self, pointer):
        info = pointer._obj
        self.assertEqual(info.cbSize, win.ctypes.sizeof(info))
        info.flags = win.CURSOR_SHOWING if self.displayed else 0
        info.hCursor = self.displayed
        info.ptScreenPos = win.wt.POINT(20, 25)
        return True

    def apply(self, handle):
        # A rejected foreign handle leaves GetCursor unchanged. A null return
        # may also mean success when the thread previously hid its cursor.
        if handle in self.rejected:
            return None
        previous = self.thread
        self.thread = self.displayed = handle
        return previous

    def use(self, handle):
        return win._use_button_cursor(self.OWNER, handle, self.BUTTON)

    def enter(self, control):
        self.api.WindowFromPoint.return_value = control
        self.assertEqual(self.panel._wndproc(control, win.WM_SETCURSOR, control, 0x02000001), 1)

    def test_cross_process_rejection_uses_independent_native_size_copy(self):
        self.api.WindowFromPoint.return_value = self.BUTTON
        self.assertEqual(self.use(self.FOREIGN), 'copied')
        self.api.CopyImage.assert_called_once_with(self.FOREIGN, 2, 0, 0, 0)
        self.assertEqual(self.api.SetCursor.call_args_list, [call(self.FOREIGN), call(self.PRIVATE)])
        self.assertEqual(self.thread, self.PRIVATE)
        self.assertEqual(win._button_cursor(self.OWNER, self.FOREIGN), self.PRIVATE)
        self.assertEqual(win._button_cursor((111, 8), self.FOREIGN), self.FOREIGN)
        self.assertEqual(win._button_cursor(self.OWNER, self.ARROW), self.ARROW)
        win._release_button_copy()
        self.api.DestroyCursor.assert_not_called()
        self.thread = self.ARROW
        self.assertEqual(self.use(self.FOREIGN), 'reused')
        self.api.CopyImage.assert_called_once()
        self.assertEqual(self.thread, self.PRIVATE)
        self.assertEqual(self.use(None), 'direct')
        self.assertIsNone(self.thread)
        self.api.DestroyCursor.assert_called_once_with(self.PRIVATE)
        self.assertIsNone(win._button_copy)

    def test_badge_and_shop_reuse_without_learning_private_handle(self):
        p = self.panel
        self.assertTrue(p._update_game_cursor())
        self.assertEqual(p._game_cursor, (self.OWNER, self.FOREIGN))
        for control in (self.BUTTON, 444, 555, self.BUTTON):
            self.thread = self.displayed = self.ARROW
            self.enter(control)
            self.assertEqual(self.thread, self.PRIVATE)
            writes = self.api.SetCursor.call_count
            self.enter(control)
            self.assertTrue(p._update_game_cursor())
            self.assertEqual(self.api.SetCursor.call_count, writes)
            # Hit testing can return to the game before the displayed handle changes.
            self.api.WindowFromPoint.return_value = p.game
            self.assertTrue(p._update_game_cursor())
            self.assertEqual(p._game_cursor, (self.OWNER, self.FOREIGN))
        self.api.CopyImage.assert_called_once()
        self.api.DestroyCursor.assert_not_called()
        p._game_cursor = None
        self.assertTrue(p._update_game_cursor())
        self.assertIsNone(p._game_cursor)

    def test_game_hides_cursor_without_allocating_a_copy(self):
        self.displayed = None
        self.assertTrue(self.panel._update_game_cursor())
        self.assertEqual(self.panel._game_cursor, (self.OWNER, None))
        self.displayed = self.ARROW
        self.enter(self.BUTTON)
        self.api.SetCursor.assert_called_once_with(None)
        self.assertIsNone(self.thread)
        self.api.CopyImage.assert_not_called()

    def test_valid_foreign_handle_is_applied_directly_with_null_previous(self):
        self.thread = None
        self.rejected.clear()
        self.assertTrue(self.panel._update_game_cursor())
        self.enter(444)
        self.assertEqual(self.thread, self.FOREIGN)
        self.api.SetCursor.assert_called_once_with(self.FOREIGN)
        self.api.CopyImage.assert_not_called()
        self.api.DestroyCursor.assert_not_called()

    def test_unfocused_button_never_applies_a_cursor(self):
        self.assertTrue(self.panel._update_game_cursor())
        self.foreground.return_value = 999
        self.api.WindowFromPoint.return_value = self.BUTTON
        self.assertFalse(self.panel._update_game_cursor(self.BUTTON))
        self.assertIsNone(self.panel._game_cursor)
        self.api.SetCursor.assert_not_called()
        self.api.CopyImage.assert_not_called()

    def test_losing_focus_during_copy_discards_only_the_new_handle(self):
        self.api.WindowFromPoint.return_value = self.BUTTON
        def lose_focus(*args):
            self.foreground.return_value = 999
            return self.PRIVATE
        self.api.CopyImage.side_effect = lose_focus
        self.assertEqual(self.use(self.FOREIGN), 'left')
        self.api.SetCursor.assert_called_once_with(self.FOREIGN)
        self.api.DestroyCursor.assert_called_once_with(self.PRIVATE)
        self.assertIsNone(win._button_copy)

    def test_target_change_during_copy_does_not_apply_to_foreign_window(self):
        self.api.WindowFromPoint.return_value = self.BUTTON
        def leave(*args):
            self.api.WindowFromPoint.return_value = 999
            return self.PRIVATE
        self.api.CopyImage.side_effect = leave
        self.assertEqual(self.use(self.FOREIGN), 'left')
        self.api.SetCursor.assert_called_once_with(self.FOREIGN)
        self.api.DestroyCursor.assert_called_once_with(self.PRIVATE)
        self.assertIsNone(win._button_copy)

    def test_switched_owner_during_copy_discards_obsolete_duplicate(self):
        self.api.WindowFromPoint.return_value = self.BUTTON
        def restart(*args):
            self.pid.return_value = 8
            return self.PRIVATE
        self.api.CopyImage.side_effect = restart
        self.assertEqual(self.use(self.FOREIGN), 'left')
        self.api.SetCursor.assert_called_once_with(self.FOREIGN)
        self.api.DestroyCursor.assert_called_once_with(self.PRIVATE)
        self.assertIsNone(win._button_copy)

    def test_new_game_handle_retires_old_copy_after_success(self):
        self.api.WindowFromPoint.return_value = self.BUTTON
        self.assertEqual(self.use(self.FOREIGN), 'copied')
        other, second = self.FOREIGN + 1, self.PRIVATE + 1
        self.rejected.add(other)
        self.api.CopyImage.return_value = second
        self.assertEqual(self.use(other), 'copied')
        self.api.DestroyCursor.assert_called_once_with(self.PRIVATE)
        self.assertEqual(win._button_cursor(self.OWNER, self.FOREIGN), self.FOREIGN)
        self.assertEqual(win._button_cursor(self.OWNER, other), second)
        self.assertEqual(self.thread, second)

    def test_failure_to_select_duplicate_releases_it(self):
        self.api.WindowFromPoint.return_value = self.BUTTON
        self.rejected.add(self.PRIVATE)
        self.assertEqual(self.use(self.FOREIGN), 'unavailable')
        self.assertEqual(self.thread, self.ARROW)
        self.api.DestroyCursor.assert_called_once_with(self.PRIVATE)
        self.assertIsNone(win._button_copy)

    def test_missing_or_nonindependent_copy_is_never_destroyed(self):
        self.api.WindowFromPoint.return_value = self.BUTTON
        for result in (None, self.FOREIGN):
            self.api.CopyImage.return_value = result
            self.assertEqual(self.use(self.FOREIGN), 'unavailable')
            self.assertIsNone(win._button_copy)
        self.api.DestroyCursor.assert_not_called()
        self.assertEqual(self.api.SetCursor.call_args_list, [call(self.FOREIGN)] * 2)


if __name__ == '__main__':
    unittest.main()
