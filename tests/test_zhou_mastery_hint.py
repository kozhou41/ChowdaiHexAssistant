"""Zhou's signature champions get a non-overlapping hint below their initial card."""
from unittest.mock import patch
import unittest

import initial_draft_cards as cards


FRAMES = ((95, 49, 224, 362), (354, 49, 224, 362))
TARGET = (1, (0, 0, 936, 640), 'client')
SHOT_BYTES = bytes([30, 24, 20, 255]) * (cards.CAPTURE_WIDTH * cards.CAPTURE_HEIGHT)


class Capture:
    def grab(self, box):
        size = (box['width'], box['height'])
        return type('Shot', (), {'size': size,
                                 'raw': SHOT_BYTES[:4 * size[0] * size[1]]})()


class ZhouMasteryHint(unittest.TestCase):
    def test_all_six_signature_champions_match_official_ids(self):
        self.assertEqual(cards.ZHOU_MASTERY_HEROES, frozenset((145, 17, 107, 106, 51, 22)))
        self.assertEqual(cards.ZHOU_MASTERY_HINT, '此英雄是周大拿手英雄，可以选择换给周大')

    def test_hint_sits_below_only_the_matching_card(self):
        plain, plain_anchor = cards.render_readings(FRAMES, (10, 432))
        marked, anchor = cards.render_readings(FRAMES, (145, 432))
        self.assertEqual(anchor[1], plain_anchor[1])
        self.assertGreaterEqual(plain_anchor[0] - anchor[0], 0)
        self.assertLessEqual(plain_anchor[0] - anchor[0], 12)
        self.assertGreater(marked.height, plain.height)
        self.assertEqual(anchor[0] + marked.width, plain_anchor[0] + plain.width)
        frame = FRAMES[0]
        hx, hy, hw, hh = cards._mastery_hint(frame)
        self.assertGreaterEqual(hy, frame[1] + frame[3])
        self.assertLessEqual(hx + hw, frame[0] + frame[2])
        below = marked.crop((hx - anchor[0], frame[1] + frame[3] - anchor[1],
                             hx + hw - anchor[0], hy + hh - anchor[1]))
        self.assertIsNotNone(below.getbbox())
        # The band below the non-matching card stays transparent.
        other = FRAMES[1]
        below_other = marked.crop((other[0] - anchor[0], other[1] + other[3] - anchor[1],
                                   other[0] + other[2] - anchor[0], marked.height))
        self.assertIsNone(below_other.getbbox())

    def test_hint_follows_card_position_and_offer_refresh(self):
        reader = cards.InitialDraftCards()
        offer = [(17, 10), (10, 432)]
        try:
            with patch.object(cards, 'locate_cards', return_value=FRAMES), \
                    patch.object(cards, 'identify_offer',
                                 side_effect=lambda image, frames, choices, directory, compact=False:
                                 offer[0] if 17 in choices else offer[1]), \
                    patch.object(cards, 'render_readings', wraps=cards.render_readings) as render:
                def step(now, choices):
                    result = reader.find(TARGET, choices, Capture, now=now)
                    if reader.future is not None:
                        reader.future.result(timeout=5)
                    return result

                step(1.0, (17, 10))
                first = step(1.2, (17, 10))
                step(1.4, (10, 432))
                second = step(1.6, (10, 432))
                self.assertIsNotNone(first)
                self.assertIsNotNone(second)
                self.assertEqual(render.call_args.args[1], (10, 432))
            self.assertLess(second[0].height, first[0].height)
        finally:
            reader.close()


if __name__ == '__main__':
    unittest.main()
