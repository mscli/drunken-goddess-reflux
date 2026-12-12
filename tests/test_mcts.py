import os, sys, time, unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import advisor
from test_search import PROG, needs_data
from test_advisor import snap


class Search(unittest.TestCase):
    def setUp(self):
        needs_data(self)
        advisor.PLAYOUTS = False

    def test_same_seed_same_answer(self):
        # a sample cap far inside the time budget: the result depends only on the seed
        import mcts
        s = snap((6, 26), (30, 72), [1, 5, 5], [(5, 1, 10), (3, 1, 2), (1, 1, 1)])
        r1 = mcts.best_move(s, PROG, seed=3, n_max=8, budget=60)
        r2 = mcts.best_move(s, PROG, seed=3, n_max=8, budget=60)
        self.assertEqual(r1[0]['best'].steps, r2[0]['best'].steps)
        self.assertEqual([v for l, w, v in r1[1]], [v for l, w, v in r2[1]])

    def test_scores_every_move_within_budget(self):
        import mcts
        s = snap((11, 38), (3, 138), [5, 1, 5], [(3, 1, 2), (2, 1, 2), (8, 1, 2), (5, 1, 10), (1, 1, 1)])
        t = time.time()
        a, res = mcts.best_move(s, PROG, budget=0.5)
        self.assertLess(time.time() - t, 1.5)   # the budget plus the solver's own enumeration
        self.assertEqual(len(res), len({mcts.sig(l) for l in a['all']}))
        self.assertEqual([v for l, w, v in res], sorted((v for l, w, v in res), reverse=True))

    def test_takes_the_win_on_the_board(self):
        # Femme at 68/72 and a Double-Fist that hands her the 5: a sure win this turn
        import mcts
        s = snap((5, 24), (68, 72), [5, 1, 1], [(2, 1, 2)])
        kiss, _ = mcts.best_move(s, PROG, budget=1.0)
        self.assertIn('wins with Kiss in 0%', kiss['notes'][0])
        a, res = mcts.best_move(dict(s, goal='win'), PROG, budget=1.0)
        self.assertEqual(a['best'].p_win, 1.0)
        self.assertIn('Double-Fist', a['best'].steps[-1])
        self.assertIn('wins 100% of simulated showdowns', a['notes'][0])

    def test_cool_off_judged_near_max(self):
        # near your max the best Cool Off line gets playouts in the first round, however low the solver ranks it
        import mcts
        s = snap((9, 10), (1, 78), [5, 5, 5], [(3, 1, 2), (1, 1, 1), (2, 1, 2)])
        a, res = mcts.best_move(s, PROG, n_max=2, k0=2, budget=60)
        self.assertTrue(any(3 in l.cards for l in a['search']['judged']))

    def test_noise_rule_keeps_the_solver_line(self):
        # when no line beats it beyond the noise, the solver's own top line stands
        import mcts
        s = snap((6, 26), (30, 72), [1, 5, 5], [(5, 1, 10), (3, 1, 2), (1, 1, 1)])
        solver = advisor._advise(dict(s, goal=advisor.default_goal(s)), depth=2)['best']
        a, res = mcts.best_move(s, PROG, n_max=8, budget=60, z_close=1e9)
        self.assertEqual(a['best'].steps, solver.steps)


class AdaptiveBudget(unittest.TestCase):
    def _arm(self, vals, wins=None):
        import mcts
        nd = mcts.Node(None, 1)
        nd.vals = list(vals)
        nd.wins = sum(1 for v in vals if v > 0.5) if wins is None else wins
        arm = mcts.Arm(None)
        arm.nodes = [(1.0, nd)]
        return arm

    def test_extends_when_close_and_showdown_on_the_line(self):
        import mcts
        # two close arms around 50% win rate with large paired SE: should extend to BUDGET_MAX (~4 s)
        a = self._arm([1.0, 0.0] * 16)
        b = self._arm([0.0, 1.0] * 15 + [0.0, 0.0])
        self.assertEqual(mcts.time_budget(2.5, [a, b], [b], mcts.Z_CLOSE, mcts.Z_DROP, 2, 2), mcts.BUDGET_MAX)

    def test_stops_early_when_clear_or_blowout(self):
        import mcts
        # clear leader well beyond z_drop * se -> BUDGET_EARLY
        good = self._arm([1.0] * 32)
        bad = self._arm([0.0] * 32)
        self.assertEqual(mcts.time_budget(2.5, [good, bad], [bad], mcts.Z_CLOSE, mcts.Z_DROP, 2, 2), mcts.BUDGET_EARLY)
        # no rivals left -> BUDGET_EARLY
        self.assertEqual(mcts.time_budget(2.5, [good], [], mcts.Z_CLOSE, mcts.Z_DROP, 2, 2), mcts.BUDGET_EARLY)
        # blowout where both arms win 100% -> BUDGET_EARLY once SE is small
        good2 = self._arm([1.0] * 64)
        self.assertEqual(mcts.time_budget(2.5, [self._arm([1.0] * 64), good2], [good2], mcts.Z_CLOSE, mcts.Z_DROP, 2, 2),
                         mcts.BUDGET_EARLY)

    def test_leaves_non_live_budgets_unchanged(self):
        import mcts
        a = self._arm([1.0, 0.0] * 16)
        b = self._arm([0.0, 1.0] * 16)
        self.assertEqual(mcts.time_budget(0.5, [a, b], [b], mcts.Z_CLOSE, mcts.Z_DROP, 2, 2), 0.5)
        self.assertEqual(mcts.time_budget(60.0, [a, b], [b], mcts.Z_CLOSE, mcts.Z_DROP, 2, 2), 60.0)

    def test_clear_decision_stops_well_under_default_budget(self):
        needs_data(self)
        advisor.PLAYOUTS = False
        import mcts
        s = snap((1, 30), (60, 78), [1, 5, 5], [(1, 1, 1)])
        t0 = time.perf_counter()
        a, _ = mcts.best_move(s, PROG, budget=2.5, workers=1)
        elapsed = time.perf_counter() - t0
        self.assertLess(elapsed, 1.5)
        self.assertLessEqual(a['search']['budget'], mcts.BUDGET_EARLY)


if __name__ == '__main__':
    unittest.main()
