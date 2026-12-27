"""Exercise the production detector decisions without opening MSS or a game."""
import ast
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from PIL import Image,ImageDraw
import scan_flow
from scan_gate import ScanGate


def decisions():
    path = Path(scan_flow.__file__).with_name('watch_slots.py')
    module = ast.parse(path.read_text(encoding='utf8'))
    due = next(n for n in module.body if isinstance(n,ast.FunctionDef) and n.name=='title_read_due')
    low = next(n for n in ast.walk(module) if isinstance(n,ast.If) and
               ast.unparse(n.test)=="st['lv'] < min(gate.nodes)")
    scope = dict(Image=Image, title_region=scan_flow.title_region)
    exec(compile(ast.Module(body=[due],type_ignores=[]),str(path),'exec'),scope)
    loop = ast.parse('for _ in range(1): pass').body[0]
    loop.body = [low]
    return scope['title_read_due'],compile(ast.Module(body=[loop],type_ignores=[]),str(path),'exec')


due, low_level = decisions()


class Band:
    def __init__(self, count):
        self.frames=[(i*120,0,100,140) for i in range(count)]
        self.band=Image.new('RGB',(120*count,32),'black')
        self.draw=ImageDraw.Draw(self.band)
        self.schedule=scan_flow.NameSchedule()
        for i in range(count):
            self.title(i)
        self.check(0)
        self.confirm(0)

    def title(self, index, dx=0):
        self.hide(index,False)
        for j in range(4):
            x=index*120+33+j*7+dx
            self.draw.rectangle((x,9,x+2,23),fill='white')

    def hide(self, index, light):
        x=index*120
        self.draw.rectangle((x+12,4,x+89,29),fill='white' if light else 'black')

    def check(self, now, covered=()):
        rerolls=self.schedule.observe_titles(self.band,self.frames,covered=covered)
        return due(self.schedule,self.band,self.frames,0,now),rerolls

    def confirm(self, now, missing=()):
        key=tuple(() if i in missing else (str(i),) for i in range(len(self.frames)))
        self.schedule.recognized(now,not missing,.01,key,not missing,
                                 verified_slots={i for i,x in enumerate(key) if x})


class Scan208(unittest.TestCase):
    def test_tooltip_animation_never_restarts_ocr_on_verified_neighbours(self):
        for count in (3,4):
            b=Band(count)
            launches=[]
            for i in range(1,26):
                b.hide(1,i%2)
                read,rerolls=b.check(.08*i,{1})
                self.assertFalse(rerolls)
                self.assertIsNone(b.schedule.visible_names[1])
                if read:
                    launches.append(i)
                    b.confirm(.08*i,{1})
            self.assertEqual(launches,[25])
            b.title(1,14)
            self.assertEqual(b.check(2.08),(True,[1]))
            self.assertIsNone(b.schedule.visible_names[1])

    def test_partial_unverified_title_keeps_retry_and_reroll_timing(self):
        for count in (3,4):
            b=Band(count)
            b.schedule.clear()
            b.hide(0,True)
            b.hide(1,False)
            self.assertTrue(b.check(.01,{0})[0])
            b.confirm(.01,{0,1})
            b.hide(0,False)
            self.assertFalse(b.check(.09,{0})[0])
            self.assertTrue(b.check(.22,{0})[0])
            b.confirm(.22,{0,1})
            b.title(1)
            self.assertTrue(b.check(.30,{0})[0])
            b.confirm(.30,{0})
            b.title(2,14)
            self.assertEqual(b.check(.38,{0}),(True,[2]))

    def test_all_hidden_and_reveal_without_prior_identity(self):
        b=Band(3)
        b.schedule.clear()
        for t in (0,.08,2.01,3.):
            self.assertEqual(b.check(t,{0,1,2}),(False,[]))
            self.assertEqual(b.schedule.visible_names,[None]*3)
        self.assertTrue(b.check(3.08,{1})[0])
        b.confirm(3.08,{1})
        # An unseen title must not wait for the neighbours' two-second audit.
        self.assertTrue(b.check(3.16)[0])

    def test_current_button_score_is_used_once_without_reopening_an_invalid_layout(self):
        rect=(0,0,3840,2160)
        cover=[(860,210,1430,1300)]
        with patch.object(scan_flow.choice_layout,'still_visible',return_value=False), \
             patch.object(scan_flow.choice_layout,'_visible_reroll',return_value=False) as glyph, \
             patch.object(scan_flow,'_open_button_visible',side_effect=AssertionError('second grab')):
            for score,n in ((.8599,0),(.86,3),(.864,3),(.87,3)):
                got=scan_flow.page_frames(None,rect,3,cover,active_count=3,
                                          button_visible=round(score,2)>=.87,button_score=score)
                self.assertEqual(len(got),n)
            glyph.return_value=True
            glyph.reset_mock()
            self.assertFalse(scan_flow.page_frames(None,rect,3,cover,active_count=3,button_score=.20))
            glyph.assert_not_called()
            self.assertEqual(len(scan_flow.page_frames(None,rect,3,cover,active_count=3,button_score=.92)),4)
            self.assertFalse(scan_flow.page_frames(None,rect,3,cover,button_score=.92))
            # The previous four-card row extends beyond the changed viewport.
            self.assertFalse(scan_flow.page_frames(None,(0,0,1200,1080),4,[(0,0,1200,1080)],
                                                   active_count=4,button_score=.99))

    def test_underlevel_sample_cannot_republish_old_shards_as_ordinary(self):
        gate=ScanGate()
        gate.observe(1,3)
        gate.page(1.1,True,button=True)
        gate.ordinary_seen=True
        b=Band(3)
        gate.observe(1.2,2)
        env=dict(st={'lv':2},gate=gate,frames=b.frames,now=1.2,last_hb=1.,HEARTBEAT=5.,
                 publish_names=Mock(),reader=Mock(),names_schedule=b.schedule,
                 PopupStateMachine=Mock(),time=Mock(),next_capture=4.,next_probe=3.)
        exec(low_level,env)
        self.assertFalse(gate.open)
        self.assertFalse(gate.done)
        self.assertFalse(env['frames'])
        self.assertFalse(b.schedule.known_names)
        self.assertFalse(b.schedule.verified_titles)
        self.assertEqual((env['next_capture'],env['next_probe']),(0.,0.))
        exec(low_level,env)
        env['reader'].clear.assert_called_once()
        self.assertTrue(gate.observe(1.6,3))
        self.assertEqual(gate.pending,{3})

    def test_fold_death_multiple_levels_reopen_and_confirm_close_once(self):
        gate=ScanGate()
        gate.observe(0,6,False)
        self.assertFalse(gate.observe(9,6,True))
        self.assertTrue(gate.observe(12,7,True))
        gate.probe(12,.96)
        self.assertFalse(gate.page(12,False,button=True))
        self.assertFalse(gate.open)
        gate.page(12.1,True,button=True)
        gate.ordinary_seen=True
        for i in range(20):
            self.assertFalse(gate.page(12.22+i*.12,False,button=True))
            self.assertTrue(gate.hidden and gate.open)
            self.assertEqual(gate.cur,7)
        gate.observe(15,11,True)
        gate.observe(16,11,False)
        self.assertEqual(gate.pending,{7,11})
        gate.page(16.1,True,button=True)
        self.assertFalse(gate.hidden)
        self.assertFalse(gate.page(16.22,False,button=False))
        self.assertFalse(gate.page(16.34,False,button=None))
        for t in (16.46,16.58):
            self.assertFalse(gate.page(t,False,button=False))
        self.assertTrue(gate.page(16.70,False,button=False))
        self.assertEqual(gate.pending,{11})
        self.assertFalse(gate.open)
        self.assertTrue(gate.observe(17,11,True))
        gate.page(17.1,True,button=True)
        self.assertEqual(gate.cur,11)


if __name__ == '__main__':
    unittest.main()
