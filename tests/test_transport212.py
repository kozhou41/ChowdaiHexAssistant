"""Offline recovery of JSONL events. Use worker functions without running the game."""
import ast
from contextlib import redirect_stdout
import errno
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import event_journal as ej
import live_advisor as advisor
from overlay_policy import JsonTail
from scan_flow import ChoiceObservation


def functions(name, selected, env):
    path = Path(ej.__file__).with_name(name)
    nodes = [n for n in ast.parse(path.read_text('utf8')).body
             if isinstance(n, ast.FunctionDef) and n.name in selected]
    assert len(nodes) == len(selected)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), 'exec'), env)
    return env


class Transport212(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.folder/'events.jsonl'
        self.path.touch()
        self.clock = 100.
        self.enterContext(patch.object(ej, 'time', Mock(monotonic=lambda: self.clock)))
        self.metrics = Mock()
        self.journal = ej.EventJournal(self.path, self.metrics)

    def detector(self):
        signal = Mock()
        return functions('watch_slots.py', ['log', 'publish_names', 'publish_unreadable'],
                         dict(OUT=str(self.path), json=json, slot_journal=ej.DetectorJournal(self.path, self.metrics),
                              observation=ChoiceObservation(), gate=Mock(), st={'gameMode':'KIWI'},
                              choice_reason=None, advice_signal=signal))

    def test_torn_record_at_startup_does_not_consume_first_good_event(self):
        for partial in [b'{"state":"OPEN"}', b'{"name":"\xe7\x8f', b'{"event":"partial"}\r']:
            with self.subTest(partial=partial):
                self.path.write_bytes(b'{"previous":1}\n' + partial)
                tail = JsonTail(self.path, from_start=True)
                self.assertEqual(tail.read(), [{'previous':1}])
                late = JsonTail(self.path)
                journal = ej.EventJournal(self.path, self.metrics)
                fresh = {'name':'珠光护手', 'offerId':'new'}
                self.assertTrue(journal.write(fresh))
                for reader in [tail,late]:
                    self.assertEqual(reader.read(), [fresh])
                    self.assertEqual(reader.read(), [])
                self.assertEqual(JsonTail(self.path, from_start=True).read(), [{'previous':1}, fresh])

    def test_short_write_does_not_wake_reader_or_revive_old_hand(self):
        d = self.detector()
        tail = JsonTail(self.path)
        class Partial:
            def __init__(self, *args, **kwargs):
                self.file = open(*args, **kwargs)
            def __getattr__(self, name):
                return getattr(self.file, name)
            def __enter__(self): return self
            def __exit__(self, *exc): self.file.close()
            def write(self, data): return self.file.write(data[:-2])
        with patch.object(ej, 'open', Partial, create=True):
            d['publish_names'](100., ['旧', '甲', '乙'])
        self.assertEqual(tail.read(), [])
        d['advice_signal'].notify.assert_not_called()
        self.clock += .14
        d['publish_names'](self.clock, ['新', '甲', '乙'])
        d['advice_signal'].notify.assert_called_once()
        self.assertEqual([r['visible_slots'] for r in tail.read()], [[['新'], ['甲'], ['乙']]])

    def test_recovered_same_hand_uses_new_capture(self):
        d = self.detector()
        hand = ['大法师','战争交响乐','玻璃大炮']
        with patch.object(ej, 'open', side_effect=PermissionError, create=True):
            d['publish_names'](100.,hand)
            d['publish_names'](100.04,hand)
        self.clock += .18
        d['publish_names'](self.clock,hand)
        self.assertEqual(JsonTail(self.path,from_start=True).read()[0]['captured_at'], 100.18)
        d['advice_signal'].notify.assert_called_once()

    def test_recover_unreadable_then_hide_instead_of_restoring_titles(self):
        d = self.detector()
        d['publish_names'](100., ['一','二','三'])
        with patch.object(ej, 'open', side_effect=OSError, create=True):
            d['publish_unreadable'](100.1,'cover')
        self.clock += .14
        d['publish_unreadable'](100.24,'cover')
        last = JsonTail(self.path,from_start=True).read()[-1]
        self.assertTrue(last['sourceUnavailable'])
        self.assertEqual(last['visible_slots'], [[],[],[]])

    def test_pending_close_is_bounded_and_cannot_cross_a_new_hand(self):
        for next_event in ['retry','timeout','game_ready','game_end','choice_observation']:
            with self.subTest(next_event=next_event):
                d = self.detector()
                j = d['slot_journal']
                tail = JsonTail(self.path)
                d['publish_names'](self.clock,['A','B','C'])
                with patch.object(ej, 'open', side_effect=OSError, create=True):
                    d['publish_names'](self.clock+.01, confirmed_close=True)
                self.assertIsNotNone(j.pending_close)
                self.clock += 1.1 if next_event=='timeout' else .11
                if next_event in ('retry','timeout'):
                    self.assertEqual(j.retry_close(),next_event=='retry')
                else:
                    d['log'](dict(event=next_event, state='OPEN',t=self.clock))
                self.assertIsNone(j.pending_close)
                end = [r for r in tail.read() if r.get('state')=='NONE']
                self.assertEqual(len(end),int(next_event=='retry'))
                if end:self.assertTrue(end[0]['confirmedClose'])

    def test_failure_backoff_only_blocks_faulty_writer(self):
        j = self.journal
        with patch.object(ej,'open',side_effect=OSError(errno.ENOSPC,'test'),create=True) as failed:
            for index in range(1001):
                self.clock = 100 + index*.01
                self.assertFalse(j.write({'n':index}))
            self.assertGreater(failed.call_count, 10)
            self.assertLessEqual(failed.call_count, 16)
        self.clock += .81
        self.assertTrue(j.write({'n':'new'}))
        self.assertTrue(j.write({'n':'newer'}))
        self.assertEqual(j.failures,0)
        self.assertEqual([r['n'] for r in JsonTail(self.path,from_start=True).read()],['new','newer'])

    def test_buffer_close_or_append_failure_is_not_success(self):
        for step in ['open','write','close']:
            with self.subTest(step=step):
                d = self.detector()
                sink=Mock()
                sink.seek.return_value=0
                sink.write.side_effect=len
                manager=Mock()
                manager.__enter__=Mock(return_value=sink)
                manager.__exit__=Mock(return_value=False)
                handle=Mock(return_value=manager)
                {'open':handle,'write':sink.write,'close':manager.__exit__}[step].side_effect=OSError
                with patch.object(ej,'open',handle,create=True):
                    self.assertFalse(d['log']({'event':'choice_observation','state':'OPEN'}))
                    d['advice_signal'].notify.assert_not_called()
                self.clock += .20
                self.assertTrue(d['log']({'event':'choice_observation','state':'OPEN'}))
                d['advice_signal'].notify.assert_called_once()

    def test_replay_surfaces_write_error_and_programming_errors_propagate(self):
        with patch.object(ej, 'open', side_effect=OSError, create=True), self.assertRaises(OSError):
            ej.EventJournal(self.path,self.metrics,strict=True).write({})
        with self.assertRaises(TypeError):
            self.journal.write(dict(bad=object()))

    def test_diagnostics_are_optional(self):
        path = self.folder/'overlay.log'
        env = functions('overlay.py',['log'],dict(time=Mock(strftime=lambda fmt:'now'),SELFCHECK_LOG=path))
        with patch('builtins.print',side_effect=OSError):
            ej.progress('game')
            env['log']('panel')
        self.assertIn('panel',path.read_text('utf8'))

    def test_headliner_never_cancels_close_and_failed_game_end_replaces_it(self):
        for event in ['headliner','game_end']:
            with self.subTest(event=event):
                d = self.detector()
                j = d['slot_journal']
                tail = JsonTail(self.path)
                d['publish_names'](self.clock,['A','B','C'])
                with patch.object(ej,'open',side_effect=OSError,create=True):
                    d['publish_names'](self.clock+.01,confirmed_close=True)
                    self.assertFalse(d['log'](dict(event=event,t=self.clock+.02)))
                self.clock += .12
                if event=='headliner':
                    self.assertTrue(d['log'](dict(event=event,t=self.clock)))
                self.assertTrue(j.retry_close())
                self.assertIsNone(j.pending_close)
                last=tail.read()[-1]
                if event=='headliner':
                    self.assertEqual(last['state'],'NONE')
                else:
                    self.assertEqual(last['event'],'game_end')

    def test_first_hand_confirmation_after_failed_publication(self):
        d = self.detector()
        same = ['A','B','C']
        with patch.object(ej,'open',side_effect=OSError,create=True):
            d['publish_names'](self.clock,same)
        for elapsed in (.16,.24,.32,.48):
            self.clock = 100.+elapsed
            d['publish_names'](self.clock,same)
        rows = JsonTail(self.path,from_start=True).read()
        self.assertEqual([r['captured_at'] for r in rows],[100.16,100.32])
        self.assertEqual(len({r['offerId'] for r in rows}),1)

    def test_retry_ready_only_before_hand_without_repeating_ocr(self):
        from test_detection_warmup import DetectionWarmupTests
        for scenario in ('ready','open','level'):
            with self.subTest(scenario=scenario):
                fixture=DetectionWarmupTests()
                try:
                    fixture.setUp()
                    fixture.log.side_effect=[False,True]
                    warmup=fixture.warmup
                    warmup.observe(1.,fixture.state,fixture.gate)
                    if scenario=='open':fixture.gate.open=True
                    if scenario=='level':fixture.state['lv']=3
                    warmup.observe(2.,fixture.state,fixture.gate)
                    warmup.observe(3.,fixture.state,fixture.gate)
                    self.assertTrue(warmup.ready)
                    self.assertEqual(fixture.log.call_count,2 if scenario=='ready' else 1)
                    fixture.engine.return_value.recognize.assert_called_once()
                finally:
                    fixture.doCleanups()

    def test_no_old_reply_after_write_error_on_replacement_or_close(self):
        from test_advice209 import InFlightOffers
        for scenario in ('same','reroll','closed'):
            with self.subTest(scenario=scenario):
                trial=InFlightOffers()
                try:
                    trial.setUp()
                    def wait(_):
                        if trial.signal.wait.call_count==1:
                            trial.send(trial.a)
                        elif trial.signal.wait.call_count==2:
                            self.clock += .14
                            trial.send(dict(trial.a,state='NONE',visible_slots=[]) if scenario=='closed'
                                       else trial.b if scenario=='reroll' else trial.a)
                        else:
                            trial.stop.touch()
                    trial.signal.wait.side_effect=wait
                    trial.query.side_effect=lambda req: dict(heroId=901,candidates=[],gt=req['gt'])
                    def fail_once(*a,**kw):
                        if handle.call_count==1: raise OSError('no space')
                        return open(*a,**kw)
                    with patch.object(ej,'open',side_effect=fail_once,create=True) as handle, redirect_stdout(io.StringIO()):
                        advisor.main()
                    records=[json.loads(row) for row in trial.results.read_text('utf8').splitlines()] if trial.results.exists() else []
                    expected=[] if scenario=='closed' else [trial.b['visible_slots'] if scenario=='reroll' else trial.a['visible_slots']]
                    self.assertEqual([r['slots'] for r in records],expected)
                    self.assertEqual(trial.query.call_count, 1 if scenario=='closed' else 2)
                finally:
                    trial.doCleanups()

    def test_same_offer_after_detector_timeout_and_expired_reply(self):
        from overlay_policy import DisplayPolicy
        for mode in ('silence','continuous','covered','brief'):
            with self.subTest(mode=mode):
                policy=DisplayPolicy()
                query=Mock(return_value=dict(heroId=11,candidates=[]))
                offers=advisor.ObservedOffers(query)
                def observe(t,hidden=False):
                    row=dict(t=t,gt=4.,event='choice_observation',gameMode='KIWI',lv=3,champion='A',
                             offerId='same',state='OPEN',visible_slots=[[],[],[]] if hidden else [['a'],['b'],['c']])
                    policy.observe_choice(row)
                    reply=offers.feed(row)
                    if reply: policy.advice(reply,t)
                    return policy.choose(t)
                self.assertEqual(observe(100.),'pick')
                self.assertEqual(observe(101.),'pick')
                if mode=='continuous':
                    for t in range(102,141): self.assertEqual(observe(t),'pick')
                elif mode=='brief':
                    self.assertIsNone(policy.choose(105.))
                    self.assertEqual(observe(106.),'pick')
                    self.assertEqual(query.call_count,1)
                    continue
                else:
                    self.assertIsNone(policy.choose(140.5))
                    self.assertIsNone(policy.pick)
                if mode=='covered': observe(140.8,True)
                self.assertEqual(observe(141.),'pick')
                self.assertEqual(observe(142.),'pick')
                self.assertEqual(query.call_count,1 if mode=='continuous' else 2)


if __name__ == '__main__':
    unittest.main()
