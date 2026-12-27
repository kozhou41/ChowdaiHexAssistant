"""Low commit simulation. No native window, key, or capture API is used."""
import ast
import unittest
from pathlib import Path
from unittest.mock import Mock, patch, call
from perf_runtime import CommitBudget
import overlay

class PressureRecovery(unittest.TestCase):
    def test_probe_recovers_after_errors_and_hysteresis(self):
        clock = [0.]
        sensor = Mock(side_effect=[OSError(), 500, 7.89, MemoryError(), 320, 405, 8498.2])
        guard = CommitBudget(sensor, lambda: clock[0])
        for t, allowed, trim in ((0,True,False), (.2,True,False), (.51,True,True),
                                 (.62,False,True), (.73,False,True), (.84,False,True),
                                 (.95,True,True), (1.06,True,False)):
            clock[0] = t
            self.assertEqual((guard.allow(),guard.trim_idle),(allowed,trim))
        self.assertEqual(sensor.call_count,7)

    def test_soft_trim_preserves_visible_tab_and_choice(self):
        sh = overlay.Shower.__new__(overlay.Shower)
        sh._choice_capture = capture = Mock()
        sh.hide = Mock()
        sh.mode = 'pick'
        guide = Mock(context=(1,'tab'))
        with patch.object(overlay.hover_surface, 'cache_clear') as clear:
            sh.shed_surfaces(guide, critical=False)
            clear.assert_not_called()
        capture.close.assert_called_once_with()
        sh.hide.assert_not_called()
        guide.hide.assert_not_called()
        guide.invalidate_tab.assert_not_called()
        self.assertIsNone(sh._choice_capture)

    def test_critical_trim_releases_stale_work_and_capture_reopens(self):
        sh = overlay.Shower.__new__(overlay.Shower)
        sh._choice_capture = capture = Mock()
        sh.hide = Mock()
        task=Mock()
        sh._pending_choice_probe = (task, object())
        guide = Mock(context=None, identity=(12,27))
        sh.shed_surfaces(guide, critical=True)
        self.assertEqual(guide.identity, (12,27))
        sh.hide.assert_called_once_with()
        guide.hide.assert_called_once_with()
        guide.invalidate_tab.assert_called_once_with()
        task.cancel.assert_called_once_with()
        self.assertIsNone(sh._pending_choice_probe)
        self.assertIsNone(guide.shop_anchor)
        capture.close.assert_called_once_with()
        sh.release_capture()
        capture.close.assert_called_once_with()
        with patch.object(overlay.mss,'mss') as open_capture:
            self.assertIs(sh.choice_capture(),open_capture.return_value)
            self.assertIs(sh.choice_capture(),open_capture.return_value)
            open_capture.assert_called_once_with()

    def test_dec20_headroom_replay_skips_capture_once_and_resumes(self):
        # Exercise the production branch inside the overlay loop just like
        # the mode-gate tests, while never entering the native HUD code.
        module = ast.parse(Path(overlay.__file__).read_text('utf-8'))
        main = next(n for n in module.body if isinstance(n,ast.FunctionDef) and n.name=='main')
        loop = next(n for n in ast.walk(main) if isinstance(n,ast.While)
                    and ast.unparse(n.test)=='not os.path.exists(STOP)')
        def index(name):
            return next(i for i,n in enumerate(loop.body)
                        if isinstance(n,ast.Assign) and ast.unparse(n.targets[0])==name)
        start,end = index('front')+1,index('in_match')
        once = ast.parse("for _ in range(1): pass").body[0]
        once.body = loop.body[start:end]+ast.parse('render()').body
        script = compile(ast.fix_missing_locations(ast.Module(body=[once],type_ignores=[])), 'pressure','exec')
        ctx = {key:Mock() for key in ('sh','guide','status_badge','policy','previous_page','next_page',
                                    'ScoreboardProbe','LayoutRetry','time','pump','METRICS','render','_manual_hold')}
        ctx.update(memory_level=0,last_signature='previous hand')
        budget = CommitBudget(lambda:remaining, lambda:ctx['now'])
        ctx['HEAVY_WORK']=budget
        for t,remaining in enumerate((5003.96,3138.77,670.34,500.2,7.89,2.11,.01,3.02,8498.2)):
            ctx['now']=t
            counts=ctx['render'].call_count
            exec(script,ctx)
            self.assertEqual(ctx['render'].call_count-counts, int(t not in (4,5,6,7)))
        self.assertEqual(ctx['sh'].shed_surfaces.call_args_list,[
            call(ctx['guide'],critical=False),call(ctx['guide'],critical=True)])
        ctx['status_badge'].update.assert_called_once()
        self.assertIsNone(ctx['last_signature'])
        self.assertEqual(ctx['memory_level'],0)
        self.assertEqual(ctx['METRICS'].count.call_args_list.count(call('pressure_resume')),1)
        self.assertEqual(ctx['pump'].call_count,4)
        self.assertEqual(ctx['_manual_hold'].close.call_count,4)
