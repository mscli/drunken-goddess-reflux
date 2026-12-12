"""Unit tests for between-showdown decisions, simulator-based soul valuation,
bar/search events, card ranks, and game modes (Levels 1-4, Hard, Challenge 99)."""
import os, random, sys, unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import advisor, game, knowledge, modes, planner, routes, souls
from test_advisor import snap


def _needs_knowledge(tc):
    k = knowledge.load()
    if not k.get('souls') or not k.get('cards'):
        tc.skipTest('needs knowledge.json from the game')
    return k


class GameModes(unittest.TestCase):
    def test_all_five_levels_fam_max_and_hard_multiplier(self):
        # Story levels 1-4 normal vs Hard (x1.5)
        expected = {
            1: ([6, 12, 18], [9, 18, 27]),
            2: ([36, 42, 48], [54, 63, 72]),
            3: ([66, 72, 78], [99, 108, 117]),
            4: ([108, 138, 168], [162, 207, 252]),
        }
        for lvl, (norm_vals, hard_vals) in expected.items():
            for w, (nv, hv) in enumerate(zip(norm_vals, hard_vals)):
                self.assertEqual(modes.fam_alcohol_max({'CurrentGameLevel': lvl, 'CurrentLevelWinCount': w}, k={}), nv)
                self.assertEqual(modes.fam_alcohol_max({'CurrentGameLevel': lvl, 'CurrentLevelWinCount': w, 'Difficulty': 'Hard'}, k={}), hv)
        # Level 5 (Challenge 99): HardModifiers always active (x1.5) even when Difficulty is Normal
        self.assertTrue(modes.is_challenge({'CurrentGameLevel': 5}))
        self.assertTrue(modes.is_hard({'CurrentGameLevel': 5, 'Difficulty': 'Normal'}))
        self.assertEqual(modes.fam_alcohol_max({'CurrentGameLevel': 5, 'CurrentLevelWinCount': 0}, k={}), 9)
        self.assertEqual(modes.fam_alcohol_max({'CurrentGameLevel': 5, 'CurrentLevelWinCount': 98}, k={}), 387)

    def test_reroll_cost_base_across_all_levels(self):
        self.assertEqual(modes.reroll_cost_base({'CurrentGameLevel': 1, 'CurrentLevelWinCount': 0}, k={}), 10)
        self.assertEqual(modes.reroll_cost_base({'CurrentGameLevel': 2, 'CurrentLevelWinCount': 0}, k={}), 20)
        self.assertEqual(modes.reroll_cost_base({'CurrentGameLevel': 3, 'CurrentLevelWinCount': 0}, k={}), 30)
        self.assertEqual(modes.reroll_cost_base({'CurrentGameLevel': 4, 'CurrentLevelWinCount': 0}, k={}), 40)
        # Challenge mode: 50 on rounds 1-10, override 60 on rounds 11-99
        self.assertEqual(modes.reroll_cost_base({'CurrentGameLevel': 5, 'CurrentLevelWinCount': 9}, k={}), 50)
        self.assertEqual(modes.reroll_cost_base({'CurrentGameLevel': 5, 'CurrentLevelWinCount': 10}, k={}), 60)
        self.assertEqual(modes.reroll_cost_base({'CurrentGameLevel': 5, 'CurrentLevelWinCount': 98}, k={}), 60)

    def test_challenge_fam_table_level_routing(self):
        # Rounds 1-26 -> L1, 27-53 -> L2, 54-99 -> L3; first battle of each new InternalLevel >= 2 -> L4
        p = {'CurrentGameLevel': 5, 'ChallengeHighestInternalLevel': 1}
        self.assertEqual(modes.fam_table_level(dict(p, CurrentLevelWinCount=0), k={}), 1)
        self.assertEqual(modes.fam_table_level(dict(p, CurrentLevelWinCount=8), k={}), 4)   # Round 9: InternalLevel 2 > 1
        self.assertEqual(modes.fam_table_level({'CurrentGameLevel': 5, 'ChallengeHighestInternalLevel': 2, 'CurrentLevelWinCount': 8}, k={}), 1)
        self.assertEqual(modes.fam_table_level({'CurrentGameLevel': 5, 'ChallengeHighestInternalLevel': 12, 'CurrentLevelWinCount': 26}, k={}), 2)
        self.assertEqual(modes.fam_table_level({'CurrentGameLevel': 5, 'ChallengeHighestInternalLevel': 12, 'CurrentLevelWinCount': 53}, k={}), 3)
        self.assertEqual(modes.fam_table_level({'CurrentGameLevel': 5, 'ChallengeHighestInternalLevel': 11, 'CurrentLevelWinCount': 98}, k={}), 4)

    def test_challenge_skip_options_exact_bounds(self):
        # 400c skip 5, 800c skip 10; requires (wins + 1) + n <= 99
        self.assertEqual(modes.challenge_skip_options({'CurrentGameLevel': 5, 'CurrentLevelWinCount': 0, 'CurrentCoins': 900}, k={}), [(5, 400), (10, 800)])
        self.assertEqual(modes.challenge_skip_options({'CurrentGameLevel': 5, 'CurrentLevelWinCount': 0, 'CurrentCoins': 500}, k={}), [(5, 400)])
        self.assertEqual(modes.challenge_skip_options({'CurrentGameLevel': 5, 'CurrentLevelWinCount': 0, 'CurrentCoins': 399}, k={}), [])
        # At wins=89 (round 90): 90+5=95 <= 99 ok, 90+10=100 > 99 blocked
        self.assertEqual(modes.challenge_skip_options({'CurrentGameLevel': 5, 'CurrentLevelWinCount': 89, 'CurrentCoins': 999}, k={}), [(5, 400)])
        # At wins=94 (round 95): 95+5=100 > 99 blocked
        self.assertEqual(modes.challenge_skip_options({'CurrentGameLevel': 5, 'CurrentLevelWinCount': 94, 'CurrentCoins': 999}, k={}), [])
        # Story mode never offers challenge skips
        self.assertEqual(modes.challenge_skip_options({'CurrentGameLevel': 3, 'CurrentLevelWinCount': 0, 'CurrentCoins': 999}, k={}), [])

    def test_advance_condition_all_levels(self):
        # L1 needs Silver Key, L2 needs Gold Key, L3 needs script approval + Goddess Fragment, L4 needs 3 wins, L5 needs 99 wins
        self.assertFalse(modes.advance_condition_met({'CurrentGameLevel': 1, 'OwnedKeyItemIDs': []}, k={}))
        self.assertTrue(modes.advance_condition_met({'CurrentGameLevel': 1, 'OwnedKeyItemIDs': ['KEY_SILVER']}, k={}))
        self.assertTrue(modes.advance_condition_met({'CurrentGameLevel': 2, 'OwnedKeyItemIDs': ['KEY_GOLD']}, k={}))
        self.assertFalse(modes.advance_condition_met({'CurrentGameLevel': 3, 'OwnedKeyItemIDs': ['KEY_GODDESS_FRAGMENT'], 'LevelAdvanceApproved': False}, k={}))
        self.assertTrue(modes.advance_condition_met({'CurrentGameLevel': 3, 'OwnedKeyItemIDs': ['KEY_GODDESS_FRAGMENT'], 'LevelAdvanceApproved': True}, k={}))
        self.assertFalse(modes.advance_condition_met({'CurrentGameLevel': 4, 'CurrentLevelWinCount': 2}, k={}))
        self.assertTrue(modes.advance_condition_met({'CurrentGameLevel': 4, 'CurrentLevelWinCount': 2}, extra_win=1, k={}))
        self.assertTrue(modes.advance_condition_met({'CurrentGameLevel': 5, 'CurrentLevelWinCount': 98}, extra_win=1, k={}))

    def test_xp_level_curves_normal_and_hard(self):
        self.assertEqual(modes.player_level_for_xp(0, hard=False), 1)
        self.assertEqual(modes.player_level_for_xp(30, hard=False), 2)
        self.assertEqual(modes.player_level_for_xp(30, hard=True), 1)
        self.assertEqual(modes.player_level_for_xp(33, hard=True), 2)
        self.assertEqual(modes.player_level_for_xp(482, hard=False), 11)
        self.assertEqual(modes.player_level_for_xp(1372, hard=False), 20)
        lv, need, nxt = modes.xp_to_next_level(29, hard=False)
        self.assertEqual((lv, need, nxt['level']), (1, 1, 2))

    def test_simulator_and_rule_offer_work_in_l1_and_challenge_mode(self):
        k = _needs_knowledge(self)
        # Level 1 rule pool & Change cost 10
        p1 = {'CurrentGameLevel': 1, 'CurrentLevelWinCount': 0, 'CurrentCoins': 100, 'BaseHandLimit': 2,
              'UnlockedDrinks': ['DA_Drink_0010', 'DA_Drink_0020']}
        s1 = snap((0, 15), (0, 6), [1, 1, 5], [], coins=100)
        g1 = game.Game(s1, p1, rng=random.Random(1))
        self.assertEqual(g1.change_base(), 10)
        self.assertIn(g1.play(), ('win', 'loss', 'draw'))

        # Challenge mode (L5) round 55: Hard x1.5, Reroll override 60, FamTableLevel 3 rule pool
        p5 = {'CurrentGameLevel': 5, 'CurrentLevelWinCount': 54, 'CurrentCoins': 500, 'BaseHandLimit': 5,
              'ChallengeHighestInternalLevel': 12,
              'UnlockedDrinks': ['DA_Drink_0010', 'DA_Drink_0020', 'DA_Drink_0050', 'DA_Drink_0060']}
        s5 = snap((4, 24), (20, 192), [1, 5, 5], [(2, 1, 2), (3, 1, 2), (5, 1, 10)], coins=500)
        g5 = game.Game(s5, p5, rng=random.Random(2))
        self.assertTrue(g5.s['hard'])
        self.assertEqual(g5.change_base(), 60)
        s5['offer'] = ('DA_FamSkillItem_0013', None)
        ro = planner.rule_offer_advice(s5, p5, k=k)
        self.assertIsNotNone(ro)
        self.assertEqual(ro['cost'], 200)


class SoulsRulesAndSim(unittest.TestCase):
    def setUp(self):
        souls._SIM_CACHE.clear()

    def test_can_appear_story_vs_challenge(self):
        k = _needs_knowledge(self)
        s_map = k['souls']
        # Silver soul: L1 only, 3 wins, after win; excluded in Challenge mode
        self.assertFalse(souls.available(s_map['SOULS_SPECIAL_SILVER01'], {'CurrentGameLevel': 1, 'CurrentLevelWinCount': 2}, k, won=True))
        self.assertTrue(souls.available(s_map['SOULS_SPECIAL_SILVER01'], {'CurrentGameLevel': 1, 'CurrentLevelWinCount': 3}, k, won=True))
        self.assertFalse(souls.available(s_map['SOULS_SPECIAL_SILVER01'], {'CurrentGameLevel': 2, 'CurrentLevelWinCount': 3}, k, won=True))
        self.assertFalse(souls.available(s_map['SOULS_SPECIAL_SILVER01'], {'CurrentGameLevel': 5, 'CurrentLevelWinCount': 10}, k, won=True))
        # Cursed soul I: restroom mirror after loss only
        self.assertFalse(souls.available(s_map['SOULS_UNIQUE_ICE01'], {'CurrentGameLevel': 1}, k, won=True))
        self.assertTrue(souls.available(s_map['SOULS_UNIQUE_ICE01'], {'CurrentGameLevel': 1}, k, won=False))
        # Courage (MinGameLevel 5): blocked at L3, available in Challenge mode
        self.assertFalse(souls.available(s_map['SOULS_UNIQUE_COURAGE01'], {'CurrentGameLevel': 3}, k, won=True))
        self.assertTrue(souls.available(s_map['SOULS_UNIQUE_COURAGE01'], {'CurrentGameLevel': 5}, k, won=True))
        # Envy I needs 4 unlocked special drinks in story mode, skipped in Challenge mode
        self.assertFalse(souls.available(s_map['SOULS_UNIQUE_ENVY01'], {'CurrentGameLevel': 3, 'UnlockedDrinks': ['DA_Drink_0010', 'DA_Drink_0050']}, k, won=True))
        self.assertTrue(souls.available(s_map['SOULS_UNIQUE_ENVY01'], {'CurrentGameLevel': 5, 'UnlockedDrinks': ['DA_Drink_0010']}, k, won=True))
        # Common soul repeats even when already acquired; Unique soul does not
        self.assertTrue(souls.available(s_map['SOULS_COMMON_DRUNKARD01'], {'CurrentGameLevel': 3, 'AcquiredSoulCounts': {'SOULS_COMMON_DRUNKARD01': 2}}, k, won=True))
        self.assertFalse(souls.available(s_map['SOULS_UNIQUE_CHARITY01'], {'CurrentGameLevel': 3, 'AcquiredSoulCounts': {'SOULS_UNIQUE_CHARITY01': 1}}, k, won=True))

    def test_pool_odds_fixed_and_random_spots(self):
        k = _needs_knowledge(self)
        # After a loss: no random drops, guaranteed Cursed Soul I at spot 12
        loss_pool = souls.pool_odds({'CurrentGameLevel': 3, 'CurrentLevelWinCount': 1}, won=False, k=k)
        self.assertEqual(loss_pool['slots'], 0)
        self.assertEqual(loss_pool['fixed'], [([12], 'SOULS_UNIQUE_ICE01')])
        # After a win at L1 with 3 wins: Silver Soul guaranteed at spot 6 + 3 random slots
        win_pool = souls.pool_odds({'CurrentGameLevel': 1, 'CurrentLevelWinCount': 3}, won=True, k=k)
        self.assertEqual(win_pool['fixed'], [([6], 'SOULS_SPECIAL_SILVER01')])
        self.assertEqual(win_pool['slots'], 3)
        self.assertAlmostEqual(sum(win_pool['unique_prob'].values()) + sum(win_pool['common_prob'].values()), 1.0, places=6)

    def test_every_soul_in_game_data_is_handled(self):
        k = _needs_knowledge(self)
        self.assertEqual(len(k['souls']), 54)
        prog = {'CurrentGameLevel': 3, 'CurrentLevelWinCount': 1, 'CurrentPlayerLevel': 10,
                'CurrentAlcoholMax': 24, 'BaseHandLimit': 4, 'CurrentCoins': 400, 'CurrentLP': 2,
                'UnlockedDrinks': ['DA_Drink_0010', 'DA_Drink_0020'], 'SkillItemRanks': {},
                'CachedPassiveTotals': {}, 'OwnedKeyItemIDs': [], 'AcquiredSoulCounts': {}}
        for sid, d in k['souls'].items():
            name = souls.soul_name(d, sid)
            self.assertTrue(bool(name))
            p2 = souls.apply_soul(prog, d, k)
            self.assertIn(sid, p2['AcquiredSoulCounts'])
            self.assertGreaterEqual(souls.cost(d, prog, k), 0)
            why = souls._describe_soul(d, prog)
            self.assertIsInstance(why, list)

    def test_simulator_values_permanent_common_cursed_and_miser_souls(self):
        k = _needs_knowledge(self)
        prog = {
            'CurrentGameLevel': 3, 'CurrentLevelWinCount': 1, 'CurrentPlayerLevel': 10,
            'CurrentAlcoholMax': 24, 'PersistentAlcoholMaxBonus': -10, 'BaseHandLimit': 4,
            'CurrentCoins': 400, 'CurrentLP': 2, 'InitialActiveTrickCount': 1,
            'UnlockedDrinks': ['DA_Drink_0010', 'DA_Drink_0020', 'DA_Drink_0050', 'DA_Drink_0060'],
            'SkillItemRanks': {'1': 1, '2': 1, '3': 1},
            'CachedPassiveTotals': {}, 'OwnedKeyItemIDs': [], 'AcquiredSoulCounts': {},
        }
        charity = souls.offer_advice('SOULS_UNIQUE_CHARITY01', prog, None, k, n=20)
        cursed1 = souls.offer_advice('SOULS_UNIQUE_ICE01', prog, None, k, n=20)
        miser = souls.offer_advice('SOULS_COMMON_MISER01', prog, None, k, n=20)
        silver = souls.offer_advice('SOULS_SPECIAL_SILVER01', prog, None, k, n=16)
        self.assertTrue(charity['take'])
        self.assertGreater(charity['gain'], 0.2)
        self.assertTrue(cursed1['take'])
        self.assertGreater(cursed1['gain'], 0.2)
        self.assertEqual(cursed1['cost'], 10)
        self.assertEqual(charity['cost'], 50)
        self.assertGreater(miser['gain'], 0.0)
        self.assertTrue(silver['take'])
        # Sin V common soul doubles its specific special drink weight in slot_odds
        base_odds = planner.slot_odds(k, [10, 20, 60, 50], strong=False)
        boost_odds = planner.slot_odds(k, [10, 20, 60, 50], strong=False,
                                       modifier={'SpecialDrinkRateBoosts': [{'Drink': 'DA_Drink_0060', 'RateMultiplier': 2.0}]})
        self.assertGreater(boost_odds[60], base_odds[60])


class BarSearchAndEvents(unittest.TestCase):
    def setUp(self):
        souls._SIM_CACHE.clear()

    def test_bar_drink_only_offered_after_win_and_simulated(self):
        k = _needs_knowledge(self)
        prog = {
            'CurrentGameLevel': 3, 'CurrentLevelWinCount': 1, 'CurrentPlayerLevel': 10,
            'CurrentAlcoholMax': 24, 'PersistentAlcoholMaxBonus': -8, 'BaseHandLimit': 4,
            'CurrentCoins': 300, 'CurrentLP': 2, 'CurrentTotalXP': 412,
            'UnlockedDrinks': ['DA_Drink_0010', 'DA_Drink_0020'], 'Search': {'won': True, 'bar_drink_used': False},
        }
        bd = souls.bar_drink_advice(prog, None, k, n=16)
        self.assertIsNotNone(bd)
        self.assertIn('Bar drink', bd['text'])
        # After a loss: never offered (restroom door goes straight to showdown)
        self.assertIsNone(souls.bar_drink_advice(dict(prog, Search={'won': False}), None, k, n=16))
        # Already used this search: not offered again
        self.assertIsNone(souls.bar_drink_advice(dict(prog, BarDrinkUsed=True), None, k, n=16))

    def test_bar_advice_covers_rabbits_doors_paintings_and_challenge_skips(self):
        k = _needs_knowledge(self)
        prog = {
            'CurrentGameLevel': 3, 'CurrentLevelWinCount': 2, 'CurrentPlayerLevel': 10,
            'CurrentAlcoholMax': 24, 'BaseHandLimit': 4, 'CurrentCoins': 300, 'CurrentLP': 2,
            'bFamInRoom': True, 'OneNightCount': 1, 'AchievedEndingIDs': [],
            'UnlockedDrinks': ['DA_Drink_0010', 'DA_Drink_0020'],
            'Search': {
                'won': True, 'left': 2, 'max': 2, 'bar_drink_used': True,
                'spots': [
                    {'id': 20, 'kind': 'BP_InteractObject_Rabbit_C', 'done': False},
                    {'id': 31, 'kind': 'BP_InteractObjectReward_C', 'done': False},
                ],
            },
        }
        lines = souls.bar_advice(prog, target=None, k=k, n=12)
        joined = '\n'.join(lines)
        self.assertIn('Catch rabbit', joined)
        self.assertIn('+50 coins', joined)
        self.assertIn('bring her back', joined)
        self.assertIn('Do NOT inspect the Bar Painting', joined)
        self.assertIn('searches left: 2/2', joined)

        # When targeting Ending 2 (LUSSURIA) and Ending 7 (PANDORA'S BOX)
        lines2 = '\n'.join(souls.bar_advice(prog, target=2, k=k, n=12))
        self.assertIn('One Night 2/3', lines2)
        lines7 = '\n'.join(souls.bar_advice(prog, target=7, k=k, n=12))
        self.assertIn('Inspect the Bar Painting', lines7)

        # Challenge mode skip advice appears when affordable
        prog5 = {
            'CurrentGameLevel': 5, 'CurrentLevelWinCount': 54, 'CurrentPlayerLevel': 15,
            'CurrentAlcoholMax': 29, 'BaseHandLimit': 5, 'CurrentCoins': 850, 'CurrentLP': 0,
            'UnlockedDrinks': ['DA_Drink_0010', 'DA_Drink_0020'],
            'Search': {'won': True, 'left': 2, 'max': 2, 'bar_drink_used': True, 'spots': []},
        }
        lines5 = '\n'.join(souls.bar_advice(prog5, target=11, k=k, n=12))
        self.assertIn('Challenge 99', lines5)
        self.assertIn('Challenge skip', lines5)


class CardRanksAndRoutes(unittest.TestCase):
    def test_game_and_shelf_use_prog_skill_ranks(self):
        _needs_knowledge(self)
        s = snap((24, 30), (20, 72), [5, 5, 1], [])
        s['hand'] = [game.card(4)]
        prog = {'CurrentGameLevel': 3, 'SkillItemRanks': {'4': 2}, 'Reroll': {'cost': 0, 'count': 0}}
        g = game.Game(s, prog, rng=random.Random(3))
        self.assertEqual(g.s['ranks'], {'4': 2})
        ctx = advisor.Ctx(g.s)
        # Card 4 (Demon's Blessing): thresholds [10, 22, 34, 46]; at cur=24 with rank 2 unlocked, effective level is 2 (x3)
        self.assertEqual(ctx.level(g.s['hand'][0], 24, 30), 2)
        self.assertEqual(ctx.level(g.s['hand'][0], 35, 40), 3)

    def test_routes_next_steps_and_exact_warnings(self):
        self.assertIn('Silver Soul', '\n'.join(routes.next_steps({'CurrentGameLevel': 1, 'CurrentLevelWinCount': 3})))
        self.assertIn('Golden Soul', '\n'.join(routes.next_steps({'CurrentGameLevel': 2, 'CurrentLevelWinCount': 3})))
        self.assertIn('Challenge 99', '\n'.join(routes.next_steps({'CurrentGameLevel': 5, 'CurrentLevelWinCount': 12})))
        # Cool Off exact trigger: showdown max <= 3 warns, high max with 2 uses does not falsely warn
        self.assertTrue(routes.warnings({}, None, cool_off_used=0, snap={'player': {'max': 3}}))
        self.assertFalse(routes.warnings({}, None, cool_off_used=2, snap={'player': {'max': 20}}))
        # Challenge 99 permadeath warning at 0 LP
        w5 = '\n'.join(routes.warnings({'CurrentGameLevel': 5, 'CurrentLP': 0}, None))
        self.assertIn('resets the entire 99-showdown run', w5)


if __name__ == '__main__':
    unittest.main()
