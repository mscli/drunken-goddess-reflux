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
        a, res = mcts.best_move(snap((5, 24), (68, 72), [5, 1, 1], [(2, 1, 2)]), PROG, budget=1.0)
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


if __name__ == '__main__':
    unittest.main()
