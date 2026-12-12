import os, random, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import advisor, knowledge

PROG = {'CurrentGameLevel': 3, 'BaseHandLimit': 5, 'CachedPassiveTotals': {'HandLimitBonus': 2},
        'UnlockedDrinks': ['DA_Drink_0010', 'DA_Drink_0020', 'DA_Drink_0050', 'DA_Drink_0090']}


def needs_data(t):
    if not knowledge.load().get('cards'): t.skipTest('needs knowledge.json from the game')


class Playouts(unittest.TestCase):
    def test_showdowns_end_and_max_matters(self):
        # whole simulated showdowns always end, and more max room wins more often
        needs_data(self)
        import game, search
        from test_advisor import snap
        rates = []
        for mx in (8, 40):
            s = snap((1, mx), (1, 78), [1, 5, 5], [(1, 1, 1)])
            s['hand_limit_total'] = 7
            boards = search.boards_for(s, PROG)
            res = [game.Game(s, PROG, rng=random.Random(i), boards=boards).play() for i in range(40)]
            self.assertTrue(all(r in ('win', 'loss', 'draw') for r in res))
            rates.append(sum(r == 'win' for r in res) / len(res))
        self.assertGreater(rates[1], rates[0])

    def test_takes_the_win_on_the_board(self):
        # Femme at 75/78 with a 5 she will drink: the planner's move wins on the spot
        needs_data(self)
        import search
        from test_advisor import snap
        s = snap((2, 30), (75, 78), [5, 5, 1], [(1, 1, 1)])
        a, res = search.best_move(s, PROG, n=10)
        self.assertGreaterEqual(a['best'].p_win, 0.99)

    def test_cool_off_max_loss_is_counted(self):
        # Cool Off's max loss is permanent, so a playout that uses it is charged for every point
        needs_data(self)
        import game, search
        from test_advisor import snap
        s = snap((9, 10), (1, 78), [5, 5, 5], [(3, 1, 2)]); s['hand_limit_total'] = 7
        g = game.Game(s, PROG, rng=random.Random(1), boards=search.boards_for(s, PROG))
        a = advisor._advise(dict(s), depth=1)
        cool = next(l for l in a['all'] if 3 in l.cards)
        g.apply(cool)
        self.assertGreater(g.perm_lost, 0)


class RouteGoals(unittest.TestCase):
    def test_playouts_value_the_picked_ending(self):
        # the live search ranks moves by playout_value, so every route goal must change what a result is worth
        import search
        class G: pass
        def g(goal, pc, pm, fc, fm=78):
            x = G(); x.s = dict(goal=goal, player=dict(cur=pc, max=pm), fam=dict(cur=fc, max=fm)); x.kiss_win = False; x.perm_lost = 0
            return x
        self.assertEqual(search.playout_value(g(None, 5, 20, 80), 'win'), 1.0)
        self.assertEqual(search.playout_value(g('overkill', 5, 20, 80), 'win'), 0.4)     # 2 past her max
        self.assertEqual(search.playout_value(g('overkill', 5, 20, 90), 'win'), 1.0)     # 12 past
        self.assertEqual(search.playout_value(g('lose', 25, 20, 30), 'loss'), 1.0)
        self.assertEqual(search.playout_value(g('lose', 5, 20, 80), 'win'), 0.0)
        self.assertEqual(search.playout_value(g('lose_overkill', 25, 20, 30), 'loss'), 0.2)   # 5 past your max
        self.assertEqual(search.playout_value(g('lose_overkill', 31, 20, 30), 'loss'), 1.0)   # 11 past


class DiscardSearch(unittest.TestCase):
    def setUp(self):
        needs_data(self)
        advisor.PLAYOUTS = False

    def test_same_seed_same_discard(self):
        import search
        from test_advisor import snap
        s = snap((4, 12), (25, 78), [], [(1, 1, 1), (2, 1, 2), (3, 1, 2), (4, 1, 10),
                                         (5, 1, 10), (7, 1, 4), (8, 1, 2), (9, 1, -4)])
        d1, i1 = search.best_discard(s, PROG, limit=7, extra=1, n=16, seed=11, budget=60)
        d2, i2 = search.best_discard(s, PROG, limit=7, extra=1, n=16, seed=11, budget=60)
        self.assertEqual(d1, d2)
        self.assertEqual(i1['override'], i2['override'])
        self.assertEqual(i1['gain'], i2['gain'])

    def test_overrides_bad_default_beyond_noise(self):
        # Femme at 70/78 and a lethal Pukey Kiss in hand: forcing Kiss as the default drop should be overruled
        import search
        from test_advisor import snap
        s = snap((8, 10), (70, 78), [], [(9, 1, -4), (4, 1, 10), (4, 1, 10), (1, 1, 1),
                                         (1, 1, 1), (1, 1, 1), (1, 1, 1), (1, 1, 1)])
        chosen, info = search.best_discard(s, PROG, limit=7, extra=1, default_drop=[9], n=64, seed=19, budget=60)
        self.assertTrue(info['override'])
        self.assertNotIn(9, chosen)
        self.assertGreater(info['gain'], info['z'] * info['se'])

    def test_noise_gate_keeps_default_when_indistinguishable(self):
        # at max 40 every discard wins ~100%: the noise gate keeps the heuristic default
        import search
        from test_advisor import snap
        s = snap((4, 40), (10, 78), [], [(1, 1, 1), (2, 1, 2), (3, 1, 2), (4, 1, 10),
                                         (5, 1, 10), (7, 1, 4), (8, 1, 2), (9, 1, -4)])
        s['goal'] = 'win'  # The automatic level goal also scores whether Kiss was played.
        chosen, info = search.best_discard(s, PROG, limit=7, extra=1, default_drop=[1], n=32, seed=19, budget=60)
        self.assertFalse(info['override'])
        self.assertEqual(chosen, [1])

    def test_respects_budget(self):
        import search, time
        from test_advisor import snap
        s = snap((5, 12), (20, 78), [], [(1, 1, 1), (2, 1, 2), (3, 1, 2), (4, 1, 10),
                                         (5, 1, 10), (6, 1, 2), (7, 1, 4), (8, 1, 2), (9, 1, -4)])
        t0 = time.time()
        chosen, info = search.best_discard(s, PROG, limit=7, extra=2, n=256, seed=19, budget=0.4)
        self.assertLess(time.time() - t0, 1.5)
        self.assertEqual(len(chosen), 2)
        self.assertGreater(info['playouts'], 0)


if __name__ == '__main__':
    unittest.main()
