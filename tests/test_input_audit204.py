"""Input safety regression checks. All Windows API calls are local doubles."""
import unittest
from unittest.mock import call, patch

import win_overlay as win
from playbook_interaction import BOOK_KEY


class ManualOwner(unittest.TestCase):
    def setUp(self):
        self.api = self.enterContext(patch.object(win, 'u32'))
        self.enterContext(patch.object(win, 'foreground', return_value=101))
        self.pid = self.enterContext(patch.object(win, '_window_pid', return_value=12))
        self.api.RegisterRawInputDevices.return_value = True
        self.api.PeekMessageW.return_value = False
        self.api.GetAsyncKeyState.return_value = 0
        self.signal = win.ManualHold()
        self.assertTrue(self.signal.sync(202, 101))

    def test_reused_hwnd_drops_hold_even_without_a_packet(self):
        self.signal.down = True
        self.pid.return_value = 13
        self.assertFalse(self.signal.sync(202, 101))
        self.assertFalse(self.signal.down)
        self.assertIsNone(self.signal.receiver)
        self.assertTrue(self.signal.sync(202, 101))
        self.assertEqual(self.signal.pid, 13)
        self.assertFalse(self.signal.key_state(BOOK_KEY))
        self.assertEqual(self.api.RegisterRawInputDevices.call_count, 3)

    def test_wait_for_edge_cancels_stale_hold_between_syncs(self):
        self.signal.down = True
        self.assertEqual(self.signal.key_state(BOOK_KEY), 0x8000)
        self.pid.return_value = 0
        self.assertEqual(self.signal.key_state(BOOK_KEY), 0)
        self.assertFalse(self.signal.down)
        self.assertIsNone(self.signal.receiver)
        self.api.GetAsyncKeyState.assert_not_called()

    def test_unregistration_failure_does_not_retain_input_or_double_bind(self):
        self.signal.down = True
        self.pid.return_value = 13
        self.api.RegisterRawInputDevices.return_value = False
        self.assertFalse(self.signal.sync(202, 101))
        self.assertIsNone(self.signal.game)
        self.assertFalse(self.signal.down)
        self.signal.receive(202, 777)
        self.api.GetRawInputData.assert_not_called()
        self.assertFalse(self.signal.sync(202, 101))
        self.assertEqual(self.api.RegisterRawInputDevices.call_count, 3)
        self.assertIsNone(self.signal.game)

    def test_normal_wait_does_not_probe_pid_on_idle_key_poll(self):
        self.pid.reset_mock()
        for _ in range(30):
            self.assertEqual(self.signal.key_state(BOOK_KEY), 0)
        self.pid.assert_not_called()
        self.assertEqual(self.api.RegisterRawInputDevices.call_count, 1)


class RejectedPrivateCursor(unittest.TestCase):
    OWNER = (101, 12)
    GAME, PRIVATE, ARROW = 501, 601, 701
    BADGE, SHOP = 303, 404

    def setUp(self):
        self.api = self.enterContext(patch.object(win, 'u32'))
        self.focus = self.enterContext(patch.object(win, 'foreground', return_value=self.OWNER[0]))
        self.pid = self.enterContext(patch.object(win, '_window_pid', return_value=self.OWNER[1]))
        self.clock = self.enterContext(patch.object(win.time, 'monotonic', return_value=10.0))
        self.enterContext(patch.object(win, '_button_copy', (self.OWNER, self.GAME, self.PRIVATE)))
        self.enterContext(patch.object(win, '_panels', []))
        self.selected = self.ARROW
        self.reject = {self.PRIVATE, self.GAME}
        self.api.GetCursor.side_effect = lambda: self.selected
        self.api.SetCursor.side_effect = self.select
        self.api.GetCursorInfo.side_effect = self.info
        self.api.IsIconic.return_value = False
        self.api.IsChild.return_value = False
        self.api.CopyImage.return_value = self.PRIVATE + 1
        self.api.DestroyCursor.side_effect = self.release
        p = self.panel = win.Panel.__new__(win.Panel)
        p.hwnd, p._painted_owner = 202, self.OWNER
        p.game = p.target_hwnd = self.OWNER[0]
        p.target_kind = 'game'
        p._inside_client = lambda *_: True
        p.visible = p.over_game = p.preserve_game_cursor = True
        p.disabled = p.backgrounded = p.hidden_by_focus = False
        p._game_cursor = (self.OWNER, self.GAME)
        p._controls = {self.BADGE: ('open-book', (0, 0, 74, 74)),
                       self.SHOP: ('shop-routes', (0, 0, 100, 56))}

    def select(self, handle):
        if handle not in self.reject:
            self.selected = handle

    def info(self, ptr):
        data = ptr._obj
        data.flags = win.CURSOR_SHOWING
        data.hCursor = self.selected
        data.ptScreenPos = win.wt.POINT(20, 20)
        return True

    def release(self, handle):
        self.assertNotIn(handle, (self.selected, self.GAME, self.ARROW))
        return True

    def enter(self, control=BADGE):
        self.api.WindowFromPoint.return_value = control
        self.assertEqual(self.panel._wndproc(control, win.WM_SETCURSOR, control, 1), 1)

    def test_rebuild_then_reuse_without_throttling_valid_result(self):
        self.enter()
        self.assertEqual(self.selected, self.PRIVATE + 1)
        self.assertEqual(self.api.SetCursor.call_args_list, [call(self.PRIVATE), call(self.GAME), call(self.PRIVATE+1)])
        self.selected = self.ARROW
        self.enter(self.SHOP)
        self.assertEqual(self.selected, self.PRIVATE+1)
        self.api.DestroyCursor.assert_called_once_with(self.PRIVATE)
        self.api.CopyImage.assert_called_once_with(self.GAME, 2, 0, 0, 0)

    def test_native_becomes_valid_without_allocating(self):
        self.reject.remove(self.GAME)
        self.enter(self.SHOP)
        self.assertEqual(self.selected, self.GAME)
        self.api.CopyImage.assert_not_called()
        self.api.DestroyCursor.assert_called_once_with(self.PRIVATE)
        self.assertIsNone(win._button_copy)

    def test_denied_new_copy_is_disposed_once_retry_is_bounded(self):
        self.reject.add(self.PRIVATE+1)
        for _ in range(120):
            self.enter(self.SHOP)
        self.assertEqual(self.selected, self.ARROW)
        self.api.CopyImage.assert_called_once()
        self.api.DestroyCursor.assert_called_once_with(self.PRIVATE+1)
        self.assertEqual(win._button_copy, (self.OWNER, self.GAME, self.PRIVATE))
        self.clock.return_value += 0.25
        self.api.CopyImage.return_value = self.PRIVATE+2
        self.enter(self.SHOP)
        self.assertEqual(self.selected, self.PRIVATE+2)
        self.assertEqual(self.api.CopyImage.call_count, 2)
        self.assertEqual(self.api.DestroyCursor.call_args_list, [call(self.PRIVATE+1), call(self.PRIVATE)])

    def test_permanent_copy_failure_and_game_shape_change(self):
        win._button_copy = None
        self.api.CopyImage.return_value = 0
        for _ in range(50):
            self.enter()
        self.api.CopyImage.assert_called_once()
        self.panel._game_cursor = (self.OWNER, self.GAME+1)
        self.reject.add(self.GAME+1)
        self.api.CopyImage.return_value = self.PRIVATE+2
        self.enter()
        self.assertEqual(self.api.CopyImage.call_count, 2)
        self.assertEqual(self.selected, self.PRIVATE+2)
        self.api.DestroyCursor.assert_not_called()

    def test_aliased_copy_is_not_freed(self):
        self.api.CopyImage.return_value = self.PRIVATE
        self.enter()
        self.api.DestroyCursor.assert_not_called()
        self.assertEqual(self.selected, self.ARROW)
        self.assertEqual(win._button_copy, (self.OWNER, self.GAME, self.PRIVATE))

    def test_no_second_attempt_if_window_changed_during_first_failure(self):
        def changed(_):
            self.pid.return_value = 99
        self.api.SetCursor.side_effect = changed
        self.enter()
        self.api.SetCursor.assert_called_once_with(self.PRIVATE)
        self.api.CopyImage.assert_not_called()
        self.api.DestroyCursor.assert_not_called()

    def test_repeated_reuse_failure_does_not_churn_allocations(self):
        self.enter()
        self.assertEqual(self.selected, self.PRIVATE+1)
        self.selected = self.ARROW
        self.reject.add(self.PRIVATE+1)
        for _ in range(100):
            self.enter()
        self.api.CopyImage.assert_called_once()
        self.api.DestroyCursor.assert_called_once_with(self.PRIVATE)
        self.clock.return_value += 0.25
        self.api.CopyImage.return_value = self.PRIVATE+2
        self.enter()
        self.assertEqual(self.selected, self.PRIVATE+2)
        self.assertEqual(self.api.CopyImage.call_count, 2)
        self.assertEqual(self.api.DestroyCursor.call_args_list, [call(self.PRIVATE), call(self.PRIVATE+1)])

    def test_focus_loss_during_rebuild_releases_only_the_new_copy(self):
        def lose_focus(*args):
            self.focus.return_value = 505
            return self.PRIVATE+1
        self.api.CopyImage.side_effect = lose_focus
        self.enter()
        self.api.DestroyCursor.assert_called_once_with(self.PRIVATE+1)
        self.assertEqual(win._button_copy, (self.OWNER, self.GAME, self.PRIVATE))
        self.assertEqual(self.selected, self.ARROW)

    def test_unknown_sample_never_guesses_even_with_a_cached_copy(self):
        self.panel._game_cursor = None
        self.enter()
        self.api.SetCursor.assert_not_called()
        self.api.CopyImage.assert_not_called()
        self.api.DestroyCursor.assert_not_called()


if __name__ == '__main__':
    unittest.main()
