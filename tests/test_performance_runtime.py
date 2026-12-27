import atexit
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from PIL import Image
from perf_runtime import Metrics,CommitBudget
from card_reader import CardReader
from live_advisor import Advisor


class RuntimeBudget(unittest.TestCase):
    def test_low_commit_defers_work_with_hysteresis_and_resumes(self):
        now=[0.];remaining=[200.]
        budget=CommitBudget(lambda:remaining[0],lambda:now[0])
        self.assertFalse(budget.allow())
        remaining[0]=300;now[0]=1;self.assertFalse(budget.allow())
        remaining[0]=500;now[0]=2;self.assertTrue(budget.allow())
        remaining[0]=300;now[0]=3;self.assertTrue(budget.allow())

    def test_unknown_budget_is_not_falsely_reported_as_zero(self):
        budget=CommitBudget(lambda:None)
        self.assertTrue(budget.allow())

    def test_unchanged_log_is_not_reopened_each_frame(self):
        from overlay_policy import JsonTail
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'events.jsonl';path.write_text('{}\n')
            tail=JsonTail(path)
            with patch('builtins.open',side_effect=AssertionError('unchanged log reopened')):
                for _ in range(50):self.assertEqual(tail.read(),[])

    def test_metrics_are_throttled_bounded_and_rotate(self):
        with tempfile.TemporaryDirectory() as folder:
            now=[0.]
            m=Metrics('test',folder,True,lambda:now[0])
            try:
                for _ in range(1000):m.record('recognize',.01)
                self.assertEqual(len(m.stages['recognize']['recent']),128)
                m.flush();self.assertFalse(m.path.exists())
                now[0]=16;m.flush()
                report=json.loads(m.path.read_text().splitlines()[0])
                self.assertEqual(report['stages']['recognize']['count'],1000)
                self.assertEqual(report['stages']['recognize']['meanMs'],10)
                m.MAX_BYTES=1;now[0]=32;m.flush()
                self.assertTrue(m.path.with_suffix('.previous.jsonl').is_file())
                self.assertEqual(len(m.path.read_text().splitlines()),1)
            finally:m.close()

    def test_full_recent_exact_frame_reuses_but_reroll_and_expiry_retry(self):
        now=[0.];m=Metrics('test',enabled=False);reader=CardReader(m,lambda:now[0])
        image=Image.new('RGB',(560,30),'black')
        hits=[{'id':i,'name':str(i),'score':1.,'x':x} for i,x in enumerate((60,280,500))]
        def read():return reader.read(image,1,'burst',220,0,1000)[0]
        with patch('card_reader.ocr_lines',return_value=[]) as ocr,patch('card_reader.find_augments',side_effect=lambda *a:[dict(h) for h in hits]):
            first=read();first[0]['name']='changed by caller'
            now[0]=.25;self.assertEqual(read()[0]['name'],'0');self.assertEqual(ocr.call_count,1)
            image.putpixel((0,0),(1,0,0));read();self.assertEqual(ocr.call_count,2)
            now[0]=1.1;read();self.assertEqual(ocr.call_count,3)
            reader.clear();read();self.assertEqual(ocr.call_count,4)

    def test_incomplete_or_wrong_slot_results_never_enter_exact_cache(self):
        reader=CardReader(Metrics('test',enabled=False))
        image=Image.new('RGB',(560,30),'black')
        hits=[{'id':i,'name':str(i),'score':1.,'x':60} for i in range(3)]
        with patch('card_reader.ocr_lines',return_value=[]) as ocr,patch('card_reader.find_augments',return_value=hits):
            for _ in range(3):reader.read(image,1,'probe',220,0,1000)
            self.assertEqual(ocr.call_count,3)

    def test_advisor_long_popup_does_not_retain_all_frames(self):
        a=Advisor(lambda request:request)
        for i in range(2000):
            a.feed({'t':i*.25,'gt':i*.25,'lv':7,'sim':.99,'s1':['甲'],'s2':['乙'],'s3':['丙']})
        self.assertLessEqual(len(a.rows),8)
        self.assertEqual(a.last_key,('甲','乙','丙'))

if __name__=='__main__':unittest.main()
