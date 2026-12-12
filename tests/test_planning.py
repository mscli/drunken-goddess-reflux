"""Soul planner and ending routes on hand-made progress. Runs without the game."""
import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import routes, souls

K = {'souls': {
    'SOULS_UNIQUE_LUST01': dict(SoulID='SOULS_UNIQUE_LUST01', SoulName='', Category=0, RequiredCoin=50,
                                AppearCondition={}, AcquireEffect={'UnlockDrinks': ['DA_Drink_0070']}),
    'SOULS_UNIQUE_ICE03': dict(SoulID='SOULS_UNIQUE_ICE03', SoulName='', Category=0, RequiredCoin=10, AppearOn=1,
                               AppearCondition={'RequiredSoulIDs': ['SOULS_UNIQUE_ICE02']},
                               PassiveEffect={'AlcoholMaxBonus': 12, 'FreeChangeCountBonus': 1}),
}}


class Souls(unittest.TestCase):
    def test_kiss_soul_is_top_for_fragment_route(self):
        a = souls.offer_advice('SOULS_UNIQUE_LUST01', {'CurrentCoins': 100}, target=9, k=K)
        self.assertTrue(a['take']); self.assertIn('Lustful Soul I', a['text'])

    def test_third_cursed_soul_is_refused_unless_that_ending_is_wanted(self):
        prog = {'CurrentCoins': 100, 'AcquiredSoulCounts': {'SOULS_UNIQUE_ICE01': 1, 'SOULS_UNIQUE_ICE02': 1}}
        self.assertFalse(souls.offer_advice('SOULS_UNIQUE_ICE03', prog, None, K)['take'])
        self.assertTrue(souls.offer_advice('SOULS_UNIQUE_ICE03', prog, 4, K)['take'])


class RuleOffers(unittest.TestCase):
    def test_decree_is_worth_swapping_and_trick_tax_is_not(self):
        # judged by simulated showdowns with and without the rule (sim.py), using the knowledge.json rule pool
        import planner, knowledge
        if not (knowledge.load().get('game_levels')): self.skipTest('needs knowledge.json from the game')
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from test_advisor import snap
        # max 12: with more room the simulated player wins ~90% under any rule (a draw restarts the showdown, it is
        # not a near-loss), so swapping Demon's Decree no longer beats the playouts' noise at max 15
        s = snap((6, 12), (20, 72), [1, 1, 1], [(2, 1, 2), (3, 1, 2), (4, 1, 10), (5, 1, 10)]); s['coins'] = 999
        s['offer'] = ('DA_FamSkillItem_0013', None)
        self.assertTrue(planner.rule_offer_advice(s, {'CurrentGameLevel': 3})['worth'])
        s['offer'] = ('DA_FamSkillItem_0019', None); s['coins'] = 250   # Trick Tax: not worth 200 of your last coins
        self.assertFalse(planner.rule_offer_advice(s, {'CurrentGameLevel': 3})['worth'])

    def test_pair_offer_in_either_order(self):
        # the game offered Limit + Triple with the pair reversed from its data table; the screen showed 210
        import planner, knowledge
        if not (knowledge.load().get('game_levels')): self.skipTest('needs knowledge.json from the game')
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from test_advisor import snap
        s = snap((5, 10), (3, 78), [1, 1, 1], [(5, 1, 10)]); s['coins'] = 569
        s['offer'] = ('DA_FamSkillItem_0012', 'DA_FamSkillItem_0002')
        self.assertEqual(planner.rule_offer_advice(s, {'CurrentGameLevel': 3})['cost'], 210)


class Discard(unittest.TestCase):
    def test_discards_checks_first(self):
        import planner
        s = {'hand': [dict(id=c, icon='') for c in (5, 1, 8, 1, 3, 2, 1, 5, 9)], 'hand_limit': 5}
        prog = {'BaseHandLimit': 5, 'CachedPassiveTotals': {'HandLimitBonus': 2}}
        # self-play: Pukey Kiss (it empties your hand) goes first, then Checks; kept when the ending needs a Kiss win
        self.assertEqual(planner.discard_advice(s, prog), '> Discard Pukey Kiss, Check (hand 9/7)')
        self.assertEqual(planner.discard_advice(dict(s, goal='kiss'), prog), '> Discard Check, Check (hand 9/7)')

    def test_live_discard_advice_uses_search(self):
        import planner, knowledge
        if not knowledge.load().get('cards'): self.skipTest('needs knowledge.json from the game')
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from test_advisor import snap
        from test_search import PROG
        s = snap((4, 14), (20, 78), [], [(1, 1, 1), (2, 1, 2), (3, 1, 2), (4, 1, 10),
                                         (5, 1, 10), (7, 1, 4), (8, 1, 2), (9, 1, -4)])
        line = planner.discard_advice(s, PROG, use_search=True, budget=0.4)
        self.assertTrue(line.startswith('> Discard '))
        self.assertIn('(hand 8/7)', line)
        fast_line = planner.discard_advice(s, PROG, use_search=False)
        self.assertTrue(fast_line.startswith('> Discard '))
        self.assertIn('(hand 8/7)', fast_line)


class Bonus(unittest.TestCase):
    def test_challenge_bonus_matches_the_game(self):
        import planner
        def b(vals, ids, triple=False):
            s = {'fam_effects': [('MultiplyCostCoin', 3.0)] if triple else []}
            return planner.challenge_bonus(s, [dict(alc=a, drink_id=i) for a, i in zip(vals, ids)], 3 if triple else 1)
        # values read off the game's Challenge Bonus panel
        self.assertEqual(b([5, 5, 1], [110, 110, 50]), 39)
        self.assertEqual(b([5, 1, 1], [80, 10, 60]), 25)
        self.assertEqual(b([15, 15, 3], [20, 110, 50], True), 192)
        self.assertEqual(b([15, 15, 15], [20, 20, 110], True), 300)
        self.assertEqual(b([9, 5, 1], [40, 20, 10]), 15)   # all different: no type bonus (from the game's code)


class Routes(unittest.TestCase):
    def test_picker_hides_unseen_names(self):
        names = dict(routes.picker({'AchievedEndingIDs': [3]}))
        self.assertIn('RIVEDER', names[3]); self.assertEqual(names[9], 'Ending 9 (true end)')

    def test_cool_off_steps_ignore_count(self):
        self.assertEqual(routes.steps(6, {}, 0), routes.steps(6, {}, 3))
        self.assertFalse(any(done for done, text in routes.steps(6, {}, 3)))



class Shelf(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from test_advisor import snap
        self.snap = snap
        self.prog = {'Reroll': {'cost': 0, 'count': 0}, 'UnlockedDrinks': ['DA_Drink_0010', 'DA_Drink_0020']}

    def test_lock_in_when_the_set_wins(self):
        import planner
        # the real game situation: Triple active; the game's Challenge Bonus panel showed +192 for this set
        s = self.snap((2, 13), (76, 78), [1, 1, 1], effects=[('MultiplyGlassAlcohol', 3.0), ('MultiplyCostCoin', 3.0)])
        s['deck'] = [dict(drink_id=20, alc=15), dict(drink_id=110, alc=15), dict(drink_id=50, alc=3)]
        self.assertEqual(planner.shelf_advice(s, self.prog), ['> Lock In (15 / 15 / 3), then take the 3 -> wins (+192 coins)'])

    def test_change_when_every_glass_busts(self):
        import planner, knowledge
        if not knowledge.load().get('cards'): self.skipTest('needs knowledge.json from the game')
        s = self.snap((2, 13), (60, 78), [1, 1, 1])
        s['deck'] = [dict(drink_id=20, alc=15)] * 3
        self.assertIn('> Change (free)', planner.shelf_advice(s, self.prog))


if __name__ == '__main__':
    unittest.main()
