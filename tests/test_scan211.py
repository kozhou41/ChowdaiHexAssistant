"""Offline title, tooltip and acquisition checks. Never run the live detector."""
import ast
from pathlib import Path
import json
import sys
import unittest
from unittest.mock import Mock, mock_open, patch

from PIL import Image, ImageDraw

if not any(Path(item).name == 'vision' for item in sys.path if item):
    sys.path.insert(0, str(Path(__file__).parent/'src'))
import scan_flow
from scan_gate import ScanGate


def miss_diagnostics(covered=(), count=3, *, missing=None, shard=False):
    path = Path(scan_flow.__file__).with_name('watch_slots.py')
    module = ast.parse(path.read_text(encoding='utf8'))
    decision = next(n for n in ast.walk(module) if isinstance(n, ast.If)
                    and 'now - last_miss' in ast.unparse(n.test))
    hits = [{'name':str(i)} for i in range(count) if i not in covered and i!=missing]
    band = Mock()
    env = dict(mode='scan', reader=Mock(shard_slots=shard), frames=list(range(count)), band=band,
               hits=hits, covered=set(covered), assistant_covered=set(covered),
               last_miss=0., now=20., stats={'ocr':1}, BASE='', F=1., st={'lv':7},
               lines=[], lines2=[], json=json)
    with patch('builtins.open', mock_open()) as opened:
        exec(compile(ast.Module(body=[decision],type_ignores=[]), str(path), 'exec'), env)
    return band.save.call_count, opened.call_count


def gate_visits():
    gate = ScanGate()
    gate.observe(0., 3)
    result = []
    last = None
    for i in range(7):
        now = round(i*.1, 3)
        gate.probe(now, .05)
        due = gate.frames_due(now, last)
        if due:
            last = now
        result.append(due)
    gate.probe(.7, .99)
    result.append(gate.frames_due(.7, last))
    gate.page(.7, True, button=True)
    gate.ordinary_seen = True
    close = [gate.page(t, False, button=v) for t,v in (
        (.82,False), (.94,None), (1.06,True), (1.18,False), (1.30,False), (1.42,False))]
    return result,close,sorted(gate.done)


class Scan211(unittest.TestCase):
    def test_deliberately_covered_titles_are_not_saved_as_misses(self):
        for count in (3, 4):
            for index in range(count):
                self.assertEqual(miss_diagnostics([index],count), (0,0))

    def test_uncovered_missing_names_still_recorded(self):
        self.assertEqual(miss_diagnostics(missing=1), (1,1))
        self.assertEqual(miss_diagnostics([0],missing=1), (1,1))
        self.assertEqual(miss_diagnostics(missing=1, shard=True), (0,0))
        self.assertEqual(miss_diagnostics(), (0,0))

    def test_hidden_button_does_not_block_rail_check_and_no_false_close(self):
        checks,close,done = gate_visits()
        self.assertEqual(checks,[True,False,True,False,True,False,True,True])
        self.assertEqual(close,[False]*5+[True])
        self.assertEqual(done,[3])

    def test_title_ink_tint_normalization_does_not_reuse_another_frame(self):
        for h in (16, 32, 64):
            for brightness in (120, 125, 142, 201, 255, 125, 255):
                patch = Image.new('L', (120,h), 0)
                draw = ImageDraw.Draw(patch)
                for x in range(20,80,8):
                    draw.rectangle((x,2,x+1,h-3),fill=brightness)
                ink = scan_flow._title_ink(patch)
                if brightness < 125:
                    self.assertIsNone(ink)
                else:
                    self.assertEqual(ink[0].getextrema(), (0,255))
                    self.assertEqual(ink[1], 16*(h-4)*255)

