"""Offline transitions from the Dec 25 fourth hand and adverse controls."""
import unittest
from scan_gate import NODES, ScanGate, LEVEL_LAG_SECONDS


def begin(lv=14, *, dead=True, button=False, bonus=False, nodes=NODES):
    g = ScanGate(nodes)
    g.observe(0, lv, dead)
    g.probe(10, .98 if button else .02)
    g.page(10, True, button=button, bonus=bonus)
    return g


def close(g, t=30):
    assert not g.page(t-.24, False, button=False)
    assert not g.page(t-.12, False, button=False)
    return g.page(t, False, button=False)


class LateLevel(unittest.TestCase):
    def test_draven_card_before_level_retires_only_after_confirmed_close(self):
        g = begin()
        self.assertIsNone(g.cur)
        g.ordinary_seen = True  # +268 ms, first full title
        self.assertTrue(g.observe(10.420, 15, True))
        self.assertIsNone(g.cur)  # Feed alone never proves an offer
        g.page(10.5, True, button=False)
        self.assertEqual(g.cur, 15)
        self.assertEqual(g.pending, {15})
        g.page(12.533, True, button=True)
        self.assertTrue(g.observe(20, 15, False))
        self.assertEqual(g.probe_every(20), .12)
        self.assertTrue(close(g, 31.641))
        self.assertEqual(g.pending, set())
        self.assertEqual(g.acquisition[15], 'unknown')
        self.assertEqual(g.probe_every(39.640), .5)
        self.assertEqual(g.probe_every(39.642), 3.)
        self.assertFalse(g.observe(40, 15, True))
        self.assertTrue(g.frames_due(40, 39.99))
        g.page(40, True, button=False)
        self.assertTrue(g.open)  # Further rewards remain readable
        self.assertEqual(g.probe_every(40), .12)

    def test_bonus_never_spends_node_including_late_badge(self):
        for stage in ('before', 'during', 'after', 'already_pending'):
            with self.subTest(stage=stage):
                g = begin(15 if stage == 'already_pending' else 14, bonus=stage=='before')
                g.ordinary_seen = True
                g.observe(10.42, 15, True)
                g.page(10.42, True, button=True, bonus=stage in ('during','already_pending'))
                g.page(12, True, button=True, bonus=stage=='after')
                self.assertTrue(close(g))
                self.assertEqual(g.pending, {15})

    def test_ambiguous_hands_preserve_pending(self):
        for case in ('alive', 'folded', 'tab', 'stale', 'clock', 'respawn', 'skipped',
                     'bright', 'unknown', 'extra', 'late_title', 'prior_button'):
            with self.subTest(case=case):
                g = begin(dead=case!='alive', button={'bright':True, 'unknown':None}.get(case,False),
                          nodes=(*NODES, 18) if case=='extra' else NODES)
                g.ordinary_seen = case!='late_title'
                if case=='folded':
                    g.page(10.12, False, button=True)
                if case=='tab':
                    g.interrupt()
                if case=='prior_button':
                    g.suspend_page()
                    g.probe(10.1, .96)
                    g.page(10.2, True, button=False)
                    g.ordinary_seen = True
                t = {'stale':10+LEVEL_LAG_SECONDS+.001,'clock':9.9}.get(case,10.42)
                g.observe(t,16 if case=='skipped' else 15,case not in ('respawn','alive'))
                g.page(t, True, button=True)
                g.ordinary_seen = True
                g.page(12, True, button=True)
                self.assertTrue(close(g))
                self.assertEqual(g.pending, {15})

    def test_no_closure_without_visible_button_or_ordinary_title(self):
        for ordinary, seen in ((False, False),(False, True),(True, False)):
            g = begin()
            g.ordinary_seen = True
            g.observe(10.42, 15, True)
            g.page(10.42, True, button=seen)
            g.ordinary_seen = ordinary
            self.assertFalse(close(g))
            self.assertEqual(g.pending, {15})

    def test_earlier_debt_is_not_replaced(self):
        g = ScanGate()
        g.observe(0, 11, True)
        g.observe(3, 14, True)
        g.page(10, True, button=False)
        g.ordinary_seen = True
        g.observe(10.42, 15, True)
        g.page(10.42, True, button=True)
        self.assertTrue(close(g))
        self.assertEqual(g.pending, {15})

    def test_death_alone_does_not_rapid_poll_next_level(self):
        for lv in (6, 10, 14):
            g = ScanGate()
            g.observe(0, lv, False)
            self.assertFalse(g.observe(30, lv, True))
            self.assertEqual(g.probe_every(30), 3.)
            self.assertTrue(g.observe(55, lv+1, True))
            self.assertEqual(g.probe_every(55), .1)
            self.assertTrue(g.frames_due(55, None))
            self.assertFalse(g.frames_due(55.1, 55))
            self.assertTrue(g.observe(58, lv+1, False))
            self.assertEqual(g.probe_every(62), .1)
            self.assertEqual(g.probe_every(64), .5)
            self.assertFalse(g.open)

    def test_suspension_and_reset_revoke_late_candidate(self):
        for action in ('reset', 'suspend_page'):
            g = begin()
            getattr(g, action)()
            self.assertFalse(g.open)
            g.observe(10.42, 15, True)
            g.page(10.55, False, button=True)
            self.assertIsNone(g.cur)
            self.assertEqual(g.pending, {15})
