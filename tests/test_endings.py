"""Showdown route checks, timing, and spoiler-safe warnings."""
import unittest
from unittest.mock import patch

import advisor
import game
import mcts
import routes
import search
from test_advisor import snap


def cool(mx=3, cur=2, cards=(3,)):
    s = snap((cur, mx), (20, 72), [1, 5, 5], [(cid, 1, 2) for cid in cards])
    return dict(s, req_soul=0, lives=1, goal=routes.goal(6))


def advise(s):
    return advisor._advise(s, depth=1)


class CoolOff(unittest.TestCase):
    def test_first_use_ends_before_either_glass_or_draw(self):
        s = cool(cards=(3, 3))
        s.update(rule_gauge=2, trick_restriction={'TrickUseCoinCost': 100}, req_soul=-3)
        s['fam']['cur'] = 71
        a = advise(s)
        line = a['best']
        self.assertEqual(line.cards, [3])
        self.assertTrue(line.self_destruct)
        self.assertIsNone(line.take)
        self.assertEqual((line.drank, line.gain, line.p_bust, line.p_win), (0, (), 0, 0))
        self.assertFalse(any(l.cards == [3, 3] for l in a['all']))
        g = game.Game(s)
        self.assertEqual(g.apply(line), 'self_destruct')
        self.assertEqual((g.s['player']['max'], g.s['fam']['cur'], g.gauge), (0, 71, 2))
        self.assertEqual(g.s['coins'], 400)
        self.assertEqual(search.playout_value(g, 'self_destruct'), 1)
        g.s['goal'] = 'lose'
        self.assertLess(search.playout_value(g, 'self_destruct'), 0)

    def test_positive_max_on_third_use_is_safe(self):
        s = cool(16, 5)
        a = advisor._advise(s, cool_off_used=2, depth=1)
        l = next(l for l in a['all'] if l.cards == [3])
        self.assertFalse(l.self_destruct)
        self.assertIsNotNone(l.take)
        self.assertFalse(routes.warnings({}, None, a))

    def test_warning_requires_a_legal_move_and_unselected_ending(self):
        s = cool()
        a = advise(dict(s, goal=None))
        self.assertFalse(a['best'].self_destruct)
        self.assertIn('max to 0', routes.warnings({}, None, a)[0])
        self.assertEqual(routes.warnings({}, 6, a), [])
        s['hand'][0]['sealed'] = True
        self.assertFalse(routes.warnings({}, None, advise(s)))
        self.assertFalse(routes.warnings({}, None, advise(cool(4))))
        self.assertFalse(routes.warnings({}, None, advise(cool(cur=1))))

    def test_demo_or_unconfigured_trick_cannot_trigger(self):
        self.assertFalse(advisor.self_destruct_pending({'demo': True}, 0))
        with patch.object(advisor, 'K', {'main_rule': {'r': {'SelfDestructTrick': None}}}):
            self.assertFalse(advisor.self_destruct_pending({}, 0))

    def test_two_uses_with_lowered_requirements(self):
        s = dict(cool(6, 2, (3, 3)), req_soul=-3)
        a = advise(s)
        self.assertEqual(a['best'].cards, [3, 3])
        self.assertTrue(a['best'].self_destruct)
        self.assertIn('Two Cool Offs', routes.warnings({}, None, a)[0])

    def test_changing_max_during_cheer_is_a_bust(self):
        s = cool(6)
        s['fam_effects'] = [('PlayerMaxDownUnlessStronger', 10)]
        line = next(l for l in advise(s)['all'] if not l.cards and l.take == 0)
        self.assertEqual(game.Game(s).apply(line), 'loss')

    def test_lookahead_reaches_requirement_without_busting(self):
        s = cool(3, 1)
        a = advisor._advise(s, depth=2)
        self.assertEqual(a['best'].take, 0)
        g = game.Game(s)
        self.assertIsNone(g.apply(a['best']))
        g.s['glasses'] = s['glasses']
        self.assertEqual(g.turn(), 'self_destruct')

    def test_search_counts_terminal_as_route_success(self):
        a, rows = mcts.best_move(cool(), {}, workers=1, n_max=4)
        self.assertTrue(a['best'].self_destruct)
        self.assertIn('100%', a['notes'][0])
        self.assertEqual(rows[0][1:], (1, 1))

    def test_expired_search_never_prefers_unwanted_ending_to_untried_moves(self):
        a, _ = mcts.best_move(dict(cool(), goal=None), {}, workers=1, budget=0)
        self.assertFalse(a['best'].self_destruct)

    def test_trip_goal_does_not_reward_loss_at_zero_lp(self):
        s = dict(snap((4, 5), (10, 72), [11] * 3), goal='lose_overkill')
        g = game.Game(s, {'CurrentLP': 0})
        result = g.apply(advise(s)['best'])
        self.assertNotIn('trip_death_chance', g.s)
        self.assertFalse(search.goal_hit(g, result))

    def test_partial_credit_for_permanent_progress_only_on_target(self):
        s = cool(12)
        g = game.Game(s)
        before = search.playout_value(g, 'win')
        g.perm_lost = 3
        self.assertGreater(search.playout_value(g, 'win'), before)
        g.s['goal'] = None
        self.assertLess(search.playout_value(g, 'win'), 1)


class LossCosts(unittest.TestCase):
    def scores(self, lives, drink, goal=None, seen=False):
        s = dict(snap((4, 5), (10, 72), [drink] * 3), lives=lives, goal=goal)
        prog = {'CurrentLP': lives, 'AchievedEndingIDs': [5] if seen else []}
        with patch.object(advisor, 'PROGRESS', prog):
            line = advise(s)['best']
            self.assertEqual(line.score, advisor._advise(s, depth=1, fast=True)['best'].score)
            self.assertEqual(line.score, advisor.plain_board_score(advisor.Ctx(s), s['glasses']))
            g = game.Game(s, prog)
            self.assertEqual(g.apply(line), 'loss')
            return line.ev, search.playout_value(g, 'loss')

    def test_retry_trip_and_final_loss(self):
        retry = self.scores(1, 1)
        seen = self.scores(1, 11, seen=True)
        trip = self.scores(1, 11)
        final = self.scores(0, 1)
        self.assertEqual(final, self.scores(0, 11))
        for a, b, c, d in zip(retry, seen, trip, final):
            self.assertGreater(a, b)
            self.assertGreater(b, c)
            self.assertGreater(c, d)
        self.assertEqual(trip[1], -0.5)
        self.assertEqual(seen[1], -0.05)

    def test_intentional_loss_respects_route(self):
        for goal in ('lose', 'lose_overkill'):
            normal, trip = self.scores(1, 1, goal), self.scores(1, 11, goal)
            for a, b in zip(normal, trip):
                if goal == 'lose': self.assertGreater(a, b)
                else: self.assertGreater(b, a)
        self.assertEqual(self.scores(0, 11, 'lose')[1], 1)

    def test_negative_leaf_values_survive_exact_search(self):
        import endgame
        leaf = endgame.Leaf({}, 0, 0, None, ())
        self.assertEqual(leaf.interval(), (-1, 1))
        leaf.vals = [-1] * 20
        lo, hi = leaf.interval()
        self.assertEqual(lo, -1)
        self.assertLess(hi, 0)


class OtherEndings(unittest.TestCase):
    def test_zero_lp_warns_on_loss_only(self):
        s = dict(snap((4, 5), (10, 72), [1, 1, 1]), lives=0)
        self.assertIn('100%', routes.warnings({}, None, advise(s))[0])
        self.assertFalse(routes.warnings({}, 1, advise(s)))
        s['fam']['cur'] = 71
        self.assertFalse(routes.warnings({}, None, advise(s)))  # draw
        s['player']['cur'] = 0
        self.assertFalse(routes.warnings({}, None, advise(s)))  # win

    def test_overkill_loss_at_threshold_and_prior_ending(self):
        s = dict(snap((4, 5), (10, 72), [11] * 3), lives=1)
        a = advise(s)
        self.assertIn('50%', routes.warnings({}, None, a)[0])
        self.assertIn('5%', routes.warnings({'AchievedEndingIDs': [5]}, None, a)[0])
        self.assertFalse(routes.warnings({}, 5, a))
        self.assertIsNone(routes.goal(5, {'CurrentLP': 0}))
        self.assertEqual(routes.goal(5, {'CurrentLP': 1}), 'lose_overkill')
        for glass in s['glasses']: glass['alc'] = 10
        self.assertFalse(routes.warnings({}, None, advise(s)))

    def test_story_retreat_exceptions(self):
        p = dict(CurrentGameLevel=3, CurrentLevelWinCount=2)
        self.assertIsNone(routes.goal(2, p))
        p['OwnedKeyItemIDs'] = ['KEY_GOLD', 'KEY_SILVER']
        self.assertEqual(routes.goal(2, p), 'overkill')
        self.assertIsNone(routes.goal(2, dict(p, CurrentGameLevel=4)))
        self.assertIsNone(routes.goal(2, dict(p, CurrentGameLevel=5)))
        self.assertIsNone(routes.goal(2, dict(p, CurrentGameLevel=2)))
        self.assertEqual(routes.goal(2, dict(CurrentGameLevel=4, CurrentLevelWinCount=1)), 'overkill')

    def test_final_win_warnings(self):
        a = advise(snap((0, 20), (71, 72), [1] * 3))
        for level, wins, target in [(4, 2, 9), (4, 2, 10), (5, 98, 11)]:
            p = dict(CurrentGameLevel=level, CurrentLevelWinCount=wins)
            self.assertTrue(routes.warnings(p, None, a))
            self.assertFalse(routes.warnings(p, target, a))
