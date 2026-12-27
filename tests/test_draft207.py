"""Initial-pick and bench regressions. No fixture directory or desktop access."""
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

import draft_bench_geometry as bench
import initial_draft_cards as cards


def frame(count=3, visible=None, size=(936,474)):
    image = Image.new('RGB', (936,474), '#13162b')
    draw = ImageDraw.Draw(image)
    for i in (range(count) if visible is None else visible):
        x = round(468+(i-(count-1)/2)*259)-108
        draw.line((x,49,x+215,49),fill='#e0d7ce')
    if size != image.size:
        image = image.resize(size,Image.Resampling.BILINEAR)
    return SimpleNamespace(size=size,raw=image.tobytes('raw','BGRX'))


def done(heroes):
    result = Future()
    result.set_result(heroes)
    return result


class Draft207(unittest.TestCase):
    def setUp(self):
        self.reader = cards.InitialDraftCards()
        self.addCleanup(self.reader.close)
        self.submit = self.enterContext(patch.object(self.reader.worker,'submit'))
        self.paint = self.enterContext(patch.object(cards,'render_readings',return_value='paint'))
        self.target = (11,(-1546,-42,-10,822),'client')
        self.grab = Mock(return_value=frame())
        self.release = Mock()

    def probe(self,t,ids=(54,41),titles=False):
        return self.reader.find(self.target,ids,lambda:SimpleNamespace(grab=self.grab),
            now=t,read_titles=titles,release_capture=self.release)

    def test_two_known_ids_on_triple_do_not_assign_or_reread_the_third(self):
        self.submit.return_value=done((41,None,54))
        self.assertIsNone(self.probe(0))
        self.assertEqual(self.probe(.05),'paint')
        fn, _, frames, ids, *_ = self.submit.call_args.args
        self.assertIs(fn,cards.identify_offer)
        self.assertEqual(len(frames),3)
        self.assertEqual(ids,(54,41))
        actual, heroes = self.paint.call_args.args
        self.assertEqual(heroes,(41,54))
        self.assertEqual(actual[1][0]-actual[0][0],518)
        for t in (.2,.6,1.25,2.):
            self.assertEqual(self.probe(t),'paint')
        self.submit.assert_called_once()
        self.submit.return_value=done((41,28,54))
        self.assertIsNone(self.probe(2.1,(54,28,41)))
        self.assertEqual(self.probe(2.15,(54,28,41)),'paint')
        self.assertEqual(self.paint.call_args.args[1],(41,28,54))

    def test_triple_ids_on_pair_require_both_alternate_edges(self):
        ids=(54,41,28)
        self.grab.return_value=frame(2,(1,))
        self.assertIsNone(self.probe(0,ids))
        self.submit.assert_not_called()
        self.grab.return_value=frame(2)
        self.submit.return_value=done((41,54))
        self.assertIsNone(self.probe(.15,ids))
        self.assertEqual(self.probe(.20,ids),'paint')
        self.assertEqual(self.paint.call_args.args[1],(41,54))
        self.submit.assert_called_once()

    def test_subset_exhaustion_skips_unassignable_title_and_sharpening(self):
        image=Image.new('RGB',(936,474))
        frames=((100,49,224,362),(359,49,224,362),(618,49,224,362))
        with patch.object(cards,'identify_cards',side_effect=[(41,None,54),(None,)]) as match, \
             patch.object(cards,'_read_card_title',return_value=None) as ocr:
            got=cards.identify_offer(image,frames,(54,41),Path('.'),compact=True)
        self.assertEqual(got,(41,None,54))
        ocr.assert_not_called()
        match.assert_called_once()

    def test_one_ocr_failure_does_not_discard_siblings_or_resolve_duplicates(self):
        image=Image.new('RGB',(936,474))
        frames=((100,49,224,362),(359,49,224,362),(618,49,224,362))
        with patch.object(cards,'identify_cards',return_value=(None,None,None)), \
             patch('game_status_badge.hero_titles',return_value={41:'a',54:'b',28:'c'}), \
             patch.object(cards,'hero_stats',return_value={}):
            for last,want in ((54,(41,None,54)),(41,(None,None,None))):
                with patch.object(cards,'_read_card_title',side_effect=[41,OSError(),last]):
                    self.assertEqual(cards.identify_offer(image,frames,(54,41,28),Path('.')),want)

    def test_reconnect_cannot_reuse_an_old_subset_or_start_without_permission(self):
        stale=Future()
        self.submit.side_effect=[stale,done((54,28,41))]
        self.assertIsNone(self.probe(0,(41,28,54)))
        self.assertEqual(self.submit.call_count,1)
        self.assertIsNone(self.probe(.04,()))
        stale.set_result((41,28,54))
        self.assertIsNone(self.probe(.07,()))
        self.assertEqual(self.grab.call_count,1)
        self.paint.assert_not_called()
        self.assertIsNone(self.probe(.08,(41,28,54)))
        self.assertEqual(self.probe(.1,(41,28,54)),'paint')
        self.paint.assert_called_once()
        self.assertEqual(self.paint.call_args.args[1],(54,28,41))

    def test_stale_dpi_buffer_is_dropped_before_new_grab(self):
        ids=(54,28,41)
        self.submit.return_value=done((54,28,41))
        self.probe(0,ids)
        self.assertEqual(self.probe(.04,ids),'paint')
        # One missing column but all bytes for the reported size are present.
        self.grab.return_value=frame(size=(935,474))
        self.assertIsNone(self.probe(.15,ids))
        self.release.assert_called_once()
        self.assertIsNone(self.reader.painted)
        self.grab.return_value=frame()
        self.assertIsNone(self.probe(.22,ids))
        self.assertEqual(self.grab.call_count,2)
        self.assertIsNone(self.probe(.31,ids))
        self.assertEqual(self.probe(.35,ids),'paint')

    def test_narrow_client_reads_only_visible_pixels_and_keeps_original_centers(self):
        self.submit.return_value=done((54,41,28))
        for width in (864,899,900,935,936,938,1536):
            with self.subTest(width=width):
                self.target=(11,(-width-30,-50,-30,814),'client')
                raw=frame()
                im=Image.frombytes('RGB',raw.size,raw.raw,'raw','BGRX')
                pad=max(0,(936-width+1)//2)
                cut=im.crop((pad,0,pad+min(width,936),474))
                self.grab.return_value=SimpleNamespace(size=cut.size,raw=cut.tobytes('raw','BGRX'))
                self.assertIsNone(self.probe(0,(54,41,28)))
                self.assertEqual(self.probe(.06,(54,41,28)),'paint')
                box=self.grab.call_args.args[0]
                self.assertGreaterEqual(box['left'],-width-30)
                self.assertLessEqual(box['left']+box['width'],-30)
                slots=self.paint.call_args.args[0]
                self.assertEqual([x+w//2 for x,y,w,h in slots],
                                 [width//2-259,width//2,width//2+259])

    def test_same_tile_size_different_pitch_and_real_outer_edges(self):
        for w,h in ((397,236),(400,237),(401,235),(399,235)):
            frames=bench._layout(w,h/864)
            self.assertEqual(frames[0][2],round(60*w/1536))
            row=Image.new('RGB',(w,round(h*.10)),'#03131a')
            draw=ImageDraw.Draw(row)
            for i,(x,y,size,_) in enumerate(frames):
                draw.line((x,y,x+size-1,y),fill='#505052')
                if i==4:
                    self.assertFalse(bench.bench_slots(w,h,row,measured_only=True))
            self.assertEqual(bench.bench_slots(w,h,row,measured_only=True),frames)
            self.assertTrue(bench.footer_boxes(frames,h))
            self.assertFalse(bench.footer_boxes(tuple((x,y+12,s,s) for x,y,s,_ in frames),h))


if __name__ == '__main__':
    unittest.main()
