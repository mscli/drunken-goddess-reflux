"""Heaven or Hell coin timing (state.coin_*): the game's face rule and the PRESS NOW hint. Runs without the game."""
import os, sys, unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))

import state


class Coin(unittest.TestCase):
    def test_face_rule_from_is_current_front(self):
        # WB_CoinFlip.IsCurrentFront?: InRange(Counter, 0, 5) or Counter >= 15; front = Water
        water = [c for c in range(1, 19) if state.coin_face(c) == 'Water']
        self.assertEqual(water, [1, 2, 3, 4, 5, 15, 16, 17, 18])
        self.assertTrue(state.coin_front(0))   # Counter is 0 only before the first frame and after Stop

    def test_each_face_holds_half_the_turn(self):
        self.assertEqual(sum(state.coin_front(c) for c in range(1, 19)), 9)

    def test_flipbook_rate_by_rank(self):
        # RotateSpeedPercent 100/50/25/10 -> Level100/50/25/LevelOther -> PF_COINFLIP_A_1212_0.._3
        self.assertEqual([state.coin_fps(a) for a in ('Level100', 'Level50', 'Level25', 'LevelOther')], [60, 40, 24, 12])
        self.assertEqual(state.coin_fps('EBCS_CoinFlipAnimation::Level50'), 40)
        self.assertEqual(state.coin_fps(4), 12)
        self.assertEqual(list(state.COIN_RANK_FPS), [60, 40, 24, 12])

    def test_measured_rate_unwraps_the_counter(self):
        changes = [(i / 40, i % 18 + 1) for i in range(30)]   # 40 fps, wrapping 18 -> 1
        self.assertAlmostEqual(state.coin_rate(changes), 40)
        self.assertIsNone(state.coin_rate(changes[:3]))

    def test_press_now_leads_by_the_reaction_time(self):
        fps, lead, mid = 60, 0.25, 0.5 / 60   # 0.25 s = 15 frames ahead; sampled halfway through each frame
        # a press 15 frames from Counter c lands on frame (c - 1 + 15) % 18
        hits = [c for c in range(1, 19) if state.coin_press_now(c, mid, 'Water', fps, lead)]
        for c in hits:
            self.assertEqual(state.coin_face((c - 1 + 15) % 18 + 1), 'Water')
        self.assertEqual(len(hits), 5)   # the middle 5 of Water's 9 frames
        hell = [c for c in range(1, 19) if state.coin_press_now(c, mid, 'Hellspirytus', fps, lead)]
        self.assertFalse(set(hits) & set(hell))
        for c in hell:
            self.assertEqual(state.coin_face((c - 1 + 15) % 18 + 1), 'Hellspirytus')

    def test_press_now_uses_the_time_into_the_frame(self):
        # no lead: Counter 3 just shown is inside Water; 0.1 s later at 60 fps it is 6 frames on (Hellspirytus)
        self.assertTrue(state.coin_press_now(3, 0.0, 'Water', 60, lead=0))
        self.assertFalse(state.coin_press_now(3, 0.1, 'Water', 60, lead=0))


if __name__ == '__main__':
    unittest.main()
