"""Offline monitor regressions. Fake process tree, no live collector or game."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

if os.name == 'nt':
    directory = Path(__file__).resolve().parent
    # In bundle checks the extracted vision folder is already first on sys.path.
    # Do not switch the whole test suite over to the source checkout.
    try:
        import assistant_monitor as monitor
    except ModuleNotFoundError as error:
        if error.name != 'assistant_monitor':
            raise
        src = next(p for p in (directory/'research', directory/'src', directory.parent/'src')
                   if (p/'assistant_monitor.py').is_file())
        sys.path.insert(0, str(src))
        try:
            import assistant_monitor as monitor
        finally:
            sys.path.pop(0)


@unittest.skipUnless(os.name == 'nt', 'Windows process identity')
class MonitorIdentity(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.exe = Path('D:/portable/My-Assistant-0.1.95.exe')
        self.home = monitor.BUNDLES / ('r6-'+'a'*20)
        self.worker = self.home / 'runtime/python/pythonw.exe'
        self.node = self.home / 'runtime/node/node.exe'
        self.link = monitor.APP_DIR / '0.1.95' / monitor.LINK_NAME
        self.rows, self.images, self.starts = {}, {}, {999: 1}
        self.dead, self.denied = set(), set()
        self.calls, self.closed, self.measured = [], [], []
        self.osapi = Mock()
        self.osapi.OpenProcess.side_effect = self.open_handle
        self.osapi.CloseHandle.side_effect = self.closed.append
        self.osapi.GetExitCodeProcess.side_effect = self.exit_status
        self.read_health = Mock(return_value=(0, None, {}))
        self.clock = 100
        self.temp = directory / 'nonexistent-test-monitor-path'
        stack.enter_context(patch.multiple(monitor, HANDLE=self.osapi,
            REQUESTED_EXE=self.exe, OUTPUT=self.temp, LOGS=self.temp,
            linked_helper=Mock(return_value=self.link), health=self.read_health,
            process_times=self.times, counters=self.counters,
            root_role=Mock(return_value='桌面（手动）'), last_line=Mock(return_value={})))
        stack.enter_context(patch.object(monitor.os, 'getpid', return_value=999))
        stack.enter_context(patch.object(monitor.time, 'monotonic', side_effect=lambda: self.clock))
        stack.enter_context(patch.multiple(monitor.win, processes=lambda: self.rows,
                                           path_for=self.images.__getitem__))
        self.collector = monitor.Collector()
        self.collector.root_build = Mock(return_value='BUILD')

    def add(self, pid, image, parent=0, created=None):
        self.rows[pid] = dict(name=image.name, parent=parent, pid=pid)
        self.images[pid] = str(image)
        self.starts[pid] = created if created is not None else pid

    def open_handle(self, access, inherit, pid):
        self.assertEqual(access, 0x1000)
        self.assertIs(inherit, False)
        self.calls.append(pid)
        return None if pid in self.denied else pid

    def exit_status(self, pid, result):
        result._obj.value = 0 if pid in self.dead else 259
        return True

    def times(self, handle):
        return self.starts[handle], self.clock / 10

    def counters(self, handle, times):
        self.measured.append(handle)
        return (*times, 10, 8, 1024*self.clock, 2048*self.clock, 7)

    def sample(self):
        self.calls.clear()
        self.closed.clear()
        self.measured.clear()
        result = self.collector.sample()
        self.clock += 5
        self.assertCountEqual(self.closed, set(self.calls) - self.denied)
        self.assertEqual(len(set(self.calls)), len(self.calls))
        return result

    def test_complete_tree_with_renamed_download_and_listener(self):
        self.add(10, self.link)
        self.add(11, self.exe)
        self.add(12, self.worker, 11)
        self.add(13, self.worker, 12)
        self.add(14, self.node, 13)
        self.add(999, self.worker, 11)
        self.read_health.return_value = (20, 12, {12: '监督器', 13: '推荐'})
        first = self.sample()
        self.assertEqual([p['role'] for p in first['roles']], ['启动监听','桌面（手动）','监督器','推荐','内部组件'])
        self.assertTrue(all(r['build'] == 'BUILD' for r in first['roles']))
        self.assertEqual(first['current']['privateWorkingSetMiB'], 35)
        self.assertEqual(first['monitor']['privateWorkingSetMiB'], 7)
        self.assertIsNone(first['current']['cpuPct'])
        second = self.sample()
        self.assertEqual(second['current']['readKiBs'], 5)
        self.assertEqual(second['current']['writeKiBs'], 10)
        self.assertGreater(second['current']['cpuPct'], 0)

    def test_external_names_unknown_bundle_and_mismatched_snapshot_are_not_sampled(self):
        self.add(10, self.exe)
        self.add(11, Path('D:/unrelated') / self.exe.name)
        self.add(12, Path('D:/unrelated') / monitor.ROOT_NAME)
        self.add(13, Path('D:/unrelated/pythonw.exe'), 10)
        self.add(14, self.home/'runtime/python/unknown.exe', 10)
        self.add(15, monitor.BUNDLES/'other/runtime/python/pythonw.exe', 10)
        self.add(16, self.worker, 10)
        self.images[16] = str(self.node)
        self.add(17, Path('D:/unrelated/other.exe'), 10)
        self.sample()
        self.assertCountEqual(self.measured, [10, 999])
        self.assertFalse(set(self.calls) & {12, 14, 17})

    def test_orphan_retained_until_pid_reused_even_for_same_runtime(self):
        self.add(10, self.exe)
        self.add(11, self.worker, 10)
        self.sample()
        del self.rows[10]
        self.assertEqual(self.sample()['roles'][0]['build'], 'BUILD')
        self.add(11, self.worker, 0, 41)
        self.read_health.return_value = (30, 11, {11:'监督器'})
        result = self.sample()
        self.assertEqual(result['roles'], [])
        self.assertEqual(result['departedPids'], [11])
        self.assertNotIn(11, self.measured)

    def test_stale_health_does_not_relabel_new_process_or_carry_over_rates(self):
        self.add(10, self.exe)
        self.add(11, self.worker, 10)
        self.add(12, self.worker, 11)
        self.read_health.return_value = (20, 11, {11:'监督器',12:'面板'})
        self.sample()
        self.add(12, self.worker, 11, 35)
        result = self.sample()
        self.assertEqual(result['roles'][-1]['role'], '内部组件')
        self.assertEqual(result['departedPids'], [12])
        self.assertIsNone(result['current']['cpuPct'])
        self.assertEqual(result['current']['privateMiB'], 30)

    def test_wrong_parent_creation_time_and_exited_process(self):
        self.add(10, self.exe)
        self.add(11, self.worker, 10, 1)
        self.add(12, self.worker, 10)
        self.dead.add(12)
        self.sample()
        self.assertCountEqual(self.measured, [10, 999])

    def test_incomplete_identity_or_missing_creation_time_skips_counters(self):
        self.add(10, self.exe)
        self.add(11, self.worker, 10, 0)
        self.add(12, self.worker, 10)
        self.read_health.return_value = (20, 10, {10:'监督器', 11:'检测', 12:'面板'})
        self.images[12] = ''
        result = self.sample()
        self.assertCountEqual(result['unavailablePids'], [11, 12])
        self.assertCountEqual(self.measured, [10, 999])
        self.assertIsNone(result['current']['privateMiB'])

    def test_no_escalation_on_denial_and_no_partial_zero(self):
        self.add(10, self.exe)
        self.add(11, self.worker, 10)
        self.sample()
        self.denied.add(11)
        result = self.sample()
        self.assertEqual(result['unavailablePids'], [11])
        self.assertIsNone(result['current']['privateMiB'])
        self.assertNotIn(11, self.measured)

    def test_all_bundle_locations_portable_and_installed_version(self):
        self.add(10, monitor.APP_DIR/'0.1.95.0'/monitor.DESKTOP_NAME)
        locations = [p/self.home.name for p in monitor.BUNDLE_PARENTS] + [self.exe.parent/'_internal']
        for pid, home in enumerate(locations, 11):
            self.add(pid, home/'runtime/python/python.exe', 10)
        self.assertEqual(len(self.sample()['roles']), 1 + len(locations))

    def test_health_recovery_without_launcher_and_reused_foreign_pid(self):
        self.add(10, self.worker)
        self.add(11, self.worker, 10)
        self.read_health.return_value = (20, 10, {10:'监督器', 11:'面板'})
        self.assertEqual(len(self.sample()['roles']), 2)
        self.add(10, Path('C:/other/other.exe'), 0, 50)
        self.add(11, Path('C:/other/other.exe'), 0, 60)
        self.assertEqual(self.sample()['roles'], [])
        self.assertEqual(self.calls, [999])


@unittest.skipUnless(os.name == 'nt', 'Windows process identity')
class HealthFile(unittest.TestCase):
    def test_only_fresh_live_workers(self):
        packet = dict(wall=100, state='running', pid=9,
                      workers=[dict(pid=2, name='推荐', alive=True),dict(pid=3, name='检测', alive=False)])
        with patch.object(monitor.time, 'time', return_value=101), patch.object(Path, 'read_text') as read:
            read.return_value = json.dumps(packet)
            self.assertEqual(monitor.health(), (116444737000000000, 9, {9:'监督器',2:'推荐'}))
            for change in ({'state':'stopped'}, {'wall':1}, {'pid':False}, {'workers':[{}]}):
                read.return_value = json.dumps({**packet, **change})
                self.assertEqual(monitor.health(), (0, None, {}))
