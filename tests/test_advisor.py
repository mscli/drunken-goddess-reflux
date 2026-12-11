"""Solver tests on hand-made boards; run without the game: python -m unittest"""
import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import advisor


def snap(p, f, glasses, hand=(), effects=(), coins=500, restriction=None):
    return dict(turn=1, coins=coins, coin_use_mult=1, fam_effects=list(effects), trick_restriction=restriction or {},
                player=dict(cur=p[0], max=p[1], buffs=[]), fam=dict(cur=f[0], max=f[1], buffs=[]),
                hand=[dict(id=c, icon='', level=lvl, req=r, rank_req=[r], req_relative=(c == 9), sealed=False,
                           facedown=False) for c, lvl, r in hand],
                glasses=[dict(alc=a, mult=1, drink_id=10, loc=(x, 0, 0), selected_by=None)
                         for a, x in zip(glasses, (-26, 0, 26))])


class Advisor(unittest.TestCase):
    def best(self, s):
        return advisor.advise(s)['best']

    def test_takes_weak_glass(self):
        self.assertEqual(self.best(snap((5, 24), (30, 72), [1, 5, 5])).take, 0)

    def test_double_fist_finishes_her_near_limit(self):
        b = self.best(snap((5, 24), (68, 72), [5, 1, 1], [(2, 1, 2)]))
        self.assertIn('Double-Fist', b.steps[-1]); self.assertEqual(b.p_win, 1.0)

    def test_blessing_on_her_glass(self):
        b = self.best(snap((12, 24), (40, 72), [1, 1, 5], [(4, 1, 10)]))
        self.assertIn("Demon's Blessing on RIGHT", b.steps[0])

    def test_cool_off_when_in_danger(self):
        self.assertEqual(self.best(snap((21, 24), (40, 72), [5, 5, 5], [(3, 1, 2)])).steps[0], 'Cool Off')

    def test_brain_fog_blocks_cards(self):
        s = snap((15, 27), (61, 78), [1, 1, 5], [(4, 1, 10), (2, 1, 2)], restriction={'RequiredAlcoholAddition': 20})
        self.assertEqual(self.best(s).cards, [])

    def test_never_busts_when_safe_line_exists(self):
        self.assertEqual(self.best(snap((20, 24), (30, 72), [1, 5, 9])).p_bust, 0)


if __name__ == '__main__':
    unittest.main()
