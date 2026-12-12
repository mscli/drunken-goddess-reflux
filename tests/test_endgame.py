import os, random, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import advisor
from test_search import PROG, needs_data
from test_advisor import snap

PROG9 = dict(PROG, UnlockedDrinks=['DA_Drink_0010', 'DA_Drink_0020', 'DA_Drink_0050', 'DA_Drink_0060', 'DA_Drink_0070',
                                   'DA_Drink_0080', 'DA_Drink_0090', 'DA_Drink_0100', 'DA_Drink_0110'])


class Endgame(unittest.TestCase):
    def setUp(self):
        needs_data(self)
        advisor.PLAYOUTS = False

    def test_applicable_near_the_end_only(self):
        import endgame
        self.assertTrue(endgame.applicable(snap((5, 24), (65, 72), [1, 5, 5])))
        self.assertTrue(endgame.applicable(snap((20, 24), (30, 72), [1, 5, 5])))
        self.assertFalse(endgame.applicable(snap((5, 24), (30, 72), [1, 5, 5])))

    def test_sure_win_is_exact(self):
        # Femme at 68/72 and a Double-Fist that hands her the 5: value 1, every path settled this turn
        import endgame
        a, rows = endgame.best_move(snap((5, 24), (68, 72), [5, 1, 1], [(2, 1, 2)]), PROG, budget=5)
        self.assertIn('Double-Fist', a['best'].steps[-1])
        self.assertEqual(a['search']['method'], 'endgame')
        best = next(r for r in a['exact'] if r[0] is a['best'])
        self.assertAlmostEqual(best[1], 1.0); self.assertAlmostEqual(best[2], 1.0); self.assertAlmostEqual(best[4], 1.0)

    def test_branches_sum_to_one_and_draws_follow_the_weights(self):
        # the outcomes, draws and rule of a line are enumerated through the simulator: their probabilities add up to 1,
        # and drinking one plain glass draws exactly one base card with the game's 70/20/10 weights
        import endgame
        s = dict(snap((5, 24), (65, 72), [1, 5, 5]), goal='win')
        sv = endgame.Solver(s, PROG, budget=30)
        a = advisor._advise(dict(s), depth=1)
        line = next(l for l in a['all'] if l.steps == ['take LEFT (1)'])
        terms = sv.line_terms(sv.base, 0, 0, line, 1, 'root')
        self.assertAlmostEqual(sum(p for p, t in terms), 1.0)
        drawn = {}
        for p, t in terms:
            if isinstance(t, endgame.State):
                new = [h['id'] for h in t.s['hand']]
                self.assertEqual(len(new), 1)
                drawn[new[0]] = drawn.get(new[0], 0) + p
        tot = sum(drawn.values())
        self.assertAlmostEqual(drawn[1] / tot, 0.7); self.assertAlmostEqual(drawn[2] / tot, 0.2); self.assertAlmostEqual(drawn[3] / tot, 0.1)

    def test_rule_offers_are_a_distribution(self):
        import game
        g = game.Game(snap((5, 24), (65, 72), [1, 5, 5]), PROG9)
        offers = g.rule_offers()
        self.assertTrue(offers)
        self.assertAlmostEqual(sum(p for p, ab in offers), 1.0)
        rng = random.Random(1)
        g.rng = rng
        picks = [g.random_rule() for _ in range(5)]
        self.assertTrue(all(any(r == ab for p, ab in offers) for r in picks))

    def test_changes_never_hurt(self):
        # with Changes allowed a set is kept only when it beats the Change, so the value cannot fall
        import endgame
        s = dict(snap((5, 24), (66, 72), [1, 5, 5]), goal='win')
        with_ = endgame.best_move(s, PROG, budget=10, policy_mode=True, changes=True)
        without = endgame.best_move(s, PROG, budget=10, policy_mode=True, changes=False)
        for r1 in with_[0]['exact']:
            r0 = next(r for r in without[0]['exact'] if r[0].steps == r1[0].steps)
            self.assertGreaterEqual(r1[1] + r1[2], r0[1] + r0[2] - 1e-9)

    def test_exact_value_matches_playouts(self):
        # policy mode and no Changes: the exact expectation of a line is what plain playouts of it average to
        import endgame, game, search
        s = dict(snap((5, 24), (67, 72), [1, 1, 5]), goal='win')
        keep = game.Game.choose_board
        game.Game.choose_board = lambda self: self.s.__setitem__('glasses', self.new_board())
        try:
            a, rows = endgame.best_move(s, PROG, budget=20, policy_mode=True, changes=False)
            line = a['best']
            lo, hi = next((r[1], r[2]) for r in a['exact'] if r[0] is line)
            boards = search.boards_for(s, PROG)
            n, tot = 300, 0.0
            for i in range(n):
                g = game.Game(dict(s, hand_limit_total=7), PROG, rng=random.Random(i), boards=boards)
                tot += search.playout_value(g, g.apply(line) or g.play())
        finally:
            game.Game.choose_board = keep
        m = tot / n
        se = (max(m * (1 - m), 0.01) / n) ** 0.5
        self.assertLessEqual(lo - 3 * se, m); self.assertGreaterEqual(hi + 3 * se, m)

    def test_hand_limit_discards_inside_the_tree(self):
        # a full hand drinking a house special draws two cards: every enumerated position is back at the limit, with
        # the simulator's own discard order (a dead Blessing goes before a Check at a max of 10)
        import endgame
        s = dict(snap((4, 10), (66, 72), [1, 5, 5], [(1, 1, 1), (1, 1, 1), (4, 1, 10), (2, 1, 2), (8, 1, 2), (3, 1, 2), (6, 1, 2)]), goal='win')
        s['glasses'][0]['drink_id'] = 60   # a weak house special: its card joins the hand
        sv = endgame.Solver(s, dict(PROG9, BaseHandLimit=7, CachedPassiveTotals={}), budget=30)
        a = advisor._advise(dict(s), depth=1)
        line = next(l for l in a['all'] if l.steps == ['take LEFT (1)'])
        terms = sv.line_terms(sv.base, 0, 0, line, 1, 'root')
        states = [t for p, t in terms if isinstance(t, endgame.State)]
        self.assertTrue(states)
        for st in states:
            self.assertLessEqual(len(st.s['hand']), 7)
            self.assertNotIn(4, [h['id'] for h in st.s['hand']])   # the Blessing (needs 10) is the dead card

    def test_terminal_values_use_the_run_model(self):
        # with a run state the exact value of a sure win is the run model's value of that win, as in playout_value
        import endgame, game, search
        prog = dict(PROG, CurrentLP=2, CurrentAlcoholMax=24)
        s = snap((5, 24), (68, 72), [5, 1, 1], [(2, 1, 2)])
        a, rows = endgame.best_move(s, prog, budget=5)
        line, lo, hi = next((r[0], r[1], r[2]) for r in a['exact'] if r[0].p_win == 1.0)   # the Double-Fist that hands her the 5
        g = game.Game(dict(s, goal=advisor.default_goal(s)), prog)
        self.assertIsNotNone(g.s['_forecast'])
        self.assertEqual(g.apply(line), 'win')
        want = search.playout_value(g, 'win')
        self.assertAlmostEqual(lo, want); self.assertAlmostEqual(hi, want)
        self.assertNotAlmostEqual(want, 1.0)   # the model prices the win below a plain 1

    def test_search_uses_it_near_the_end(self):
        import search
        a, res = search.best_move(snap((5, 24), (68, 72), [5, 1, 1], [(2, 1, 2)]), PROG)
        self.assertEqual(a['search'].get('method'), 'endgame')
        self.assertIn('Double-Fist', a['best'].steps[-1])


if __name__ == '__main__':
    unittest.main()
