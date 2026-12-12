"""Rules closed from the game's code and data: Doping's Livers per glass, card numbers read from each card's
SkillDataMap, and the draw that restarts the showdown."""
import random
import unittest
from unittest.mock import patch

import advisor
import game
import mcts
import search
from test_turn_rules import board, move

PROG = {'CurrentGameLevel': 3, 'BaseHandLimit': 5}


def fake_cards(bell=50, df=10, mult=2, kiss=0):
    """a cards section shaped like knowledge.json, with chosen effect numbers"""
    def rank(*effects): return {'SkillEffects': [dict(e) for e in effects]}

    def card(*ranks): return {'SkillDataMap': {'1': {'RankDataMap': {str(i): r for i, r in enumerate(ranks)}}}}
    twice = {'_class': 'BP_SkillEffect_SelectGlassTwice_C'}
    reduce = {'_class': 'BP_SkillEffect_ReduceAlcoholResultRandom_C', 'RandomPercent': df, 'AlcoholMultiplier': 0.5}
    smash = {'_class': 'BP_SkillEffect_RemoveGlass_C'}

    def checks(pct, n):
        return {'_class': 'BP_SkillEffect_AddDrawCard_C', 'RandomPercent': pct,
                'Additional Skill Item Data Assets': ['DA_SkillItemV2_0001'] * n}
    cards = {
        '2': card(rank(twice), rank(twice, reduce)),
        '4': card(rank({'_class': 'BP_SkillEffect_SelectGlass_MultiplyAlcohol_C', 'Multiply': mult})),
        '5': card(rank({'_class': 'BP_SkillEffect_SelectGlassTwice_Fam_C', 'RandomPercent': bell})),
        '6': card(rank(smash), rank(smash, checks(50, 1)), rank(smash, checks(100, 1)), rank(smash, checks(100, 2))),
        '9': card(rank({'_class': 'BP_SkillEffect_ClearCards_C', 'ReplacementSkillItems': ['DA_SkillItemV2_0001'] * kiss})),
    }
    return dict(advisor.K or {}, cards=cards)


class CardData(unittest.TestCase):
    def test_numbers_come_from_the_card_data(self):
        with patch.object(advisor, 'K', fake_cards(bell=60, df=40, mult=7, kiss=2)):
            self.assertAlmostEqual(advisor.bell_fail(1), 0.4)
            self.assertEqual(advisor.double_fist_halving(1), (0.0, 0.5))
            self.assertEqual(advisor.double_fist_halving(2), (0.4, 0.5))
            self.assertEqual(advisor.blessing_mult(1), 7)
            self.assertEqual(advisor.bonus_checks(9, 1), (2, 0))
            self.assertEqual([advisor.bonus_checks(6, lv) for lv in (1, 2, 3, 4)], [(0, 0), (0, 0.5), (1, 0), (2, 0)])

    def test_fallbacks_match_the_game_without_data(self):
        with patch.object(advisor, 'K', {}):
            self.assertEqual([advisor.bell_fail(lv) for lv in (1, 2, 3, 4)], [.5, .3, .1, 0.0])
            self.assertEqual([advisor.double_fist_halving(lv)[0] for lv in (1, 2, 3, 4)], [0, .1, .25, .5])
            self.assertEqual([advisor.blessing_mult(lv) for lv in (1, 2, 3, 4)], [2, 3, 4, 5])
            self.assertEqual([advisor.bonus_checks(9, lv) for lv in (1, 2, 3, 4)], [(0, 0), (1, 0), (2, 0), (3, 0)])
            self.assertEqual([advisor.bonus_checks(6, lv) for lv in (1, 2, 3, 4)], [(0, 0), (0, 0.5), (1, 0), (2, 0)])

    def test_lines_use_the_data(self):
        with patch.object(advisor, 'K', fake_cards(bell=80, mult=6)):
            s = board(4, 5)
            bless = next(l for l in advisor._advise(s, depth=1)['all'] if l.cards == [4])
            self.assertIn('(x6 ->', bless.steps[0])
            bell = move(s, 5)
            self.assertIn('(20% fail)', bell.steps[-1])
            self.assertAlmostEqual(bell.outs[0][0], 0.8)


class Doping(unittest.TestCase):
    def test_one_liver_per_glass_drunk_this_turn(self):
        s = board(7, 2, 6, cur=14)
        s['player']['glasses_drunk'] = 0   # no glass drunk earlier in the showdown: Doping still works
        self.assertEqual(move(s, 7).livers, (1,))
        self.assertEqual(move(s, 7, 2).livers, (1, 1))   # Double-Fist: two glasses, two Livers
        self.assertEqual(move(s, 7, 6).livers, ())       # Breakthrough: no glass, no Liver

    def test_double_fist_livers_reach_the_hand(self):
        s = board(7, 2, cur=14)
        g = game.Game(s)
        with patch.object(game, 'card', side_effect=lambda i: dict(id=i)):
            g.apply(move(s, 7, 2))
        self.assertEqual(sum(h['id'] == 101 for h in g.s['hand']), 2)
        self.assertEqual(advisor.Ctx(g.s).p_off, -2)

    def test_lookahead_counts_every_liver(self):
        s = board(7, 2, cur=14)
        a = advisor._advise(s, depth=2)
        line = next(l for l in a['all'] if l.cards == [7, 2])
        seen = []
        with patch.object(a['ctx'], 'cont', side_effect=lambda *x: seen.append(x[-1]) or 0.0):
            advisor.value(a['ctx'], [(1.0, 20, 30, 30, False, False)], (7, 2), line.gain, line.livers)
        self.assertEqual(seen, [(1, 1)])


class Discard(unittest.TestCase):
    def test_dead_cards_go_first_like_the_simulated_player(self):
        # at a max of 10, Bell of Confusion (needs 10) can never be played without busting: it goes before a Check
        import planner
        s = board(5, 1, 3, cur=2, mx=10)
        s['hand'][0].update(req=10, rank_req=[10, 22, 34, 46])
        prog = {'BaseHandLimit': 2}
        self.assertEqual(planner.discard_advice(s, prog, use_search=False), "> Discard Bell of Confusion (hand 3/2)")
        prog['ActiveRoundTotals'] = {'HandLimitBonus': 1}
        self.assertIsNone(planner.discard_advice(s, prog, use_search=False))


class DrawRestart(unittest.TestCase):
    def both_bust(self, *ids):
        s = board(*ids, cur=29)
        s['fam']['cur'] = 71
        for glass in s['glasses']: glass['alc'] = 11
        return s

    def test_draw_restarts_the_showdown_keeping_hand_and_max(self):
        s = self.both_bust(3, 2, 1)
        s['fam_effects'] = [('BrainFog', 0)]
        s['trick_restriction'] = dict(RequiredAlcoholAddition=20)
        s['rule_gauge'], s['kiss_done'] = 2, True
        g = game.Game(s)
        self.assertIsNone(g.apply(move(s)))
        P, F = g.s['player'], g.s['fam']
        self.assertEqual((P['cur'], P['max'], F['cur'], F['max']), (0, 30, 0, 72))
        self.assertEqual(sorted(h['id'] for h in g.s['hand']), [1, 2, 3])
        self.assertEqual((g.s['turn'], g.s['rule_gauge'], g.s['fam_effects'], g.s['glasses']), (0, 0, [], []))
        self.assertEqual(advisor.Ctx(g.s).req_add, 0)
        self.assertFalse(g.kiss_used or g.s['kiss_done'])
        self.assertEqual(g.draws_left, game.DRAW_RESTARTS - 1)

    def test_cards_played_in_the_drawn_turn_are_gone(self):
        s = self.both_bust(2, 1)
        g = game.Game(s)
        line = next(l for l in advisor._advise(s, depth=1)['all'] if l.cards == [2])
        self.assertGreater(line.p_bust, 0.99)
        self.assertIsNone(g.apply(line))
        self.assertEqual([h['id'] for h in g.s['hand']], [1])

    def test_restarted_showdown_plays_to_an_end(self):
        s = self.both_bust(1)
        boards = search.boards_for(s, PROG)
        for i in range(5):
            g = game.Game(s, PROG, rng=random.Random(i), boards=boards)
            r = g.apply(move(s)) or g.play()
            self.assertIn(r, ('win', 'loss', 'draw'))

    def test_search_plays_on_after_a_draw(self):
        # every glass busts you and her alike: a move is worth the restarted showdown, not a fixed draw score
        s = self.both_bust(1)
        a, res = mcts.best_move(s, PROG, n_max=8, budget=30)
        self.assertGreaterEqual(a['search']['states'], 1)
        self.assertTrue(any(abs(v - search.DRAW) > 1e-9 for l, w, v in res))


if __name__ == '__main__':
    unittest.main()
