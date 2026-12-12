import unittest

from tools.shelf_bias import counts, sequences


def frame(first_id, count=None, cost=0, board=False):
    row = dict(game_level=4, deck_all=[[20, 5], [20, 5], [10, 1]],
               deck_instance_ids=[first_id, first_id + 1, first_id + 2],
               glasses=[{}] * 3 if board else [])
    if count is not None:
        row['shelf_reroll'] = dict(count=count, cost=cost)
    return row


class ShelfLog(unittest.TestCase):
    def test_incomplete_turn_has_no_lock(self):
        missing_ids = frame(1, 0)
        del missing_ids['deck_instance_ids']
        stats = counts([frame(1, 0), missing_ids, frame(1, 0)])
        self.assertEqual(stats[4, 'all'][2], 1)
        self.assertNotIn((4, 'locked'), stats)

    def test_counter_leads_new_copies_even_when_drinks_repeat(self):
        rows = [frame(1), frame(1, 0), frame(1, 1, 40), frame(4, 1, 40),
                frame(4, 2, 80), frame(7, 2, 80), frame(7, board=True),
                frame(7, board=True), frame(7)]
        stats = counts(rows)
        self.assertEqual(stats[4, 'all'][2], 3)
        for key in ('counter 0', 'counter 1', 'counter 2', 'free Change', 'paid Change', 'locked'):
            self.assertEqual(stats[4, key][2], 1)

    def test_missing_first_and_counter_gap(self):
        stats = counts([frame(1, 1), frame(4, 1), frame(10, 3), frame(10, board=True)])
        self.assertEqual(stats[4, 'first visible'][2], 1)
        self.assertNotIn((4, 'counter 0'), stats)
        self.assertEqual(stats[4, 'counter 1'][2], 1)
        self.assertEqual(stats[4, 'counter 3'][2], 1)
        self.assertNotIn((4, 'free Change'), stats)

    def test_legacy_turn_boundary_and_late_lock(self):
        old = dict(turn=1, deck=[dict(drink_id=10, alc=1)] * 3)
        same = dict(turn=2, deck_all=[[10, 1]] * 3)
        locked = dict(turn=2, deck_all=[[20, 5]] * 3, glasses=[{}] * 3)
        returned = dict(turn=2, deck_all=[[20, 5]] * 5)
        rows = [old, same, locked, locked, returned, same, dict(same, glasses=[{}] * 3)]
        self.assertEqual([len(s) for s in sequences(rows)], [2, 1])
