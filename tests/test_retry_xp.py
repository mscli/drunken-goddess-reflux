"""Growth-screen Retry modes, XP and level-ups, the shared coin model, and endings a run cannot repeat."""
import os, random, sys, unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import advisor, game, modes, runmodel, souls
from test_advisor import snap


def run(**kw):
    p = dict(CurrentGameLevel=3, CurrentLevelWinCount=2, CurrentLP=0, CurrentMaxLP=3, CurrentAlcoholMax=26,
             CurrentPlayerLevel=12, CurrentTotalXP=600, CurrentCoins=420, BaseHandLimit=5, InitialActiveTrickCount=1,
             PersistentAlcoholMaxBonus=-3, AcquiredSoulCounts={'SOULS_UNIQUE_CHARITY01': 1},
             CachedPassiveTotals={'AlcoholMaxBonus': 5}, OwnedKeyItemIDs=['KEY_SILVER', 'KEY_GOLD'],
             EverAcquiredKeyItemIDs=['KEY_SILVER', 'KEY_GOLD'], SkillItemRanks={'1': 2},
             UnlockedDrinks=['DA_Drink_0010', 'DA_Drink_0020', 'DA_Drink_0050'], AchievedEndingIDs=[1, 3],
             EndingIDsReachedThisRun=[1], OneNightCount=1, Difficulty='Normal')
    return dict(p, **kw)


class Levels(unittest.TestCase):
    def test_level_up_applies_the_row_and_adds_only_new_lives(self):
        # level 5 (141 XP) -> 6 at 186: max 20, one starting card, hand limit 4, max LP 1 -> 2
        p = dict(CurrentPlayerLevel=5, CurrentTotalXP=150, CurrentLP=0, CurrentMaxLP=1, CurrentAlcoholMax=19,
                 BaseHandLimit=3, InitialActiveTrickCount=0)
        q = modes.gain_xp(p, 40)
        self.assertEqual((q['CurrentPlayerLevel'], q['CurrentTotalXP']), (6, 190))
        self.assertEqual((q['CurrentAlcoholMax'], q['InitialActiveTrickCount'], q['BaseHandLimit']), (20, 1, 4))
        self.assertEqual((q['CurrentMaxLP'], q['CurrentLP']), (2, 1))   # min(0 + (2 - 1), 2)
        self.assertEqual(modes.initial_hand_count(q), 1)

    def test_no_level_up_keeps_the_stats(self):
        p = dict(CurrentPlayerLevel=5, CurrentTotalXP=150, CurrentLP=1, CurrentMaxLP=1, CurrentAlcoholMax=19)
        q = modes.gain_xp(p, 10)
        self.assertEqual(q['CurrentTotalXP'], 160)
        self.assertEqual({k: q[k] for k in ('CurrentPlayerLevel', 'CurrentLP', 'CurrentAlcoholMax')},
                         {'CurrentPlayerLevel': 5, 'CurrentLP': 1, 'CurrentAlcoholMax': 19})

    def test_several_levels_at_once_and_hard_column(self):
        q = modes.gain_xp(dict(CurrentPlayerLevel=1, CurrentTotalXP=0, CurrentLP=0, CurrentMaxLP=0), 100)
        self.assertEqual(q['CurrentPlayerLevel'], 4)   # 30 + 33 + 37 = 100
        h = modes.gain_xp(dict(CurrentPlayerLevel=1, CurrentTotalXP=0, Difficulty='Hard'), 100)
        self.assertEqual(h['CurrentPlayerLevel'], 3)   # 33 + 38 = 71 <= 100 < 115
        self.assertEqual(modes.effective_xp(101, {'Difficulty': 'Hard'}), 101)   # XPMultiplier 1.0

    def test_drink_xp_counts_the_positive_drink_after_cool_off(self):
        s = snap((12, 24), (30, 72), [5, 5, 5], [(3, 1, 2)])
        g = game.Game(s, {}, rng=random.Random(1))
        ctx = advisor.Ctx(g.s)
        self.assertEqual(g.drink_xp(ctx, (), 17), 5)
        self.assertEqual(g.drink_xp(ctx, (), 10), 0)        # a Water glass lowers it: no XP
        self.assertEqual(g.drink_xp(ctx, (3,), 9), 5)       # Cool Off -8 first (12 -> 4), then +5

    def test_playouts_count_xp(self):
        s = snap((0, 24), (0, 30), [], [])
        g = game.Game(s, {}, rng=random.Random(3))
        g.play()
        self.assertGreater(g.xp, 0)


class Retry(unittest.TestCase):
    def test_mode_from_the_ending_script_and_the_flags(self):
        self.assertEqual(modes.retry_mode(run()), 'new_run')
        for e, m in ((3, 'search'), (6, 'last_battle'), (9, 'previous_search'), (10, 'title'), (11, 'title')):
            self.assertEqual(modes.retry_mode(run(EndingIDsReachedThisRun=[e])), m)
        flags = dict(bRetryFromSearch=False, bRetryFromLastBattle=False, bRetryFromPreviousSearch=False)
        self.assertEqual(modes.retry_mode(run(EndingIDsReachedThisRun=[3], **flags)), 'new_run')
        self.assertEqual(modes.retry_mode(run(**dict(flags, bRetryFromSearch=True, bRetrySnapshot=True))), 'search')
        self.assertEqual(modes.retry_mode(run(**dict(flags, bRetryFromSearch=True, bRetrySnapshot=True,
                                                     bRetryFromPreviousSearch=True))), 'previous_search')
        self.assertEqual(modes.retry_mode(run(**dict(flags, bRetryFromLastBattle=True))), 'last_battle')
        self.assertEqual(modes.retry_mode(run(bHideRetryButton=True)), 'title')
        self.assertEqual(modes.retry_mode(run(CurrentGameLevel=5)), 'challenge')

    def test_new_run_keeps_what_the_reset_restores(self):
        q = modes.retry_state(run(), 'new_run')
        self.assertEqual((q['CurrentGameLevel'], q['CurrentLevelWinCount'], q['CurrentCoins']), (1, 0, 420))
        self.assertEqual((q['CurrentTotalXP'], q['CurrentPlayerLevel'], q['CurrentAlcoholMax']), (600, 12, 26))
        self.assertEqual((q['CurrentLP'], q['CurrentMaxLP'], q['BaseHandLimit']), (3, 3, 5))   # LP refilled
        self.assertEqual((q['AchievedEndingIDs'], q['OneNightCount'], q['EndingIDsReachedThisRun']), ([1, 3], 1, []))
        for key in ('AcquiredSoulCounts', 'CachedPassiveTotals', 'SkillItemRanks'):
            self.assertFalse(q[key])
        self.assertEqual((q['OwnedKeyItemIDs'], q['EverAcquiredKeyItemIDs'], q['PersistentAlcoholMaxBonus']), ([], [], 0))
        self.assertEqual(q['UnlockedDrinks'], ['DA_Drink_0010', 'DA_Drink_0020'])

    def test_challenge_restarts_from_round_one(self):
        q = modes.retry_state(run(CurrentGameLevel=5, CurrentLevelWinCount=40), 'challenge')
        self.assertEqual((q['CurrentGameLevel'], q['CurrentLevelWinCount'], q['CurrentCoins']), (5, 0, 300))
        self.assertEqual((q['CurrentPlayerLevel'], q['CurrentTotalXP'], q['CurrentAlcoholMax']), (1, 0, 15))
        self.assertTrue(modes.is_hard(q))

    def test_search_keeps_the_run_and_title_has_none(self):
        p = run(EndingIDsReachedThisRun=[3])
        q = modes.retry_state(dict(p, Search={'spots': []}, GrowthScreen=True), 'search')
        self.assertEqual(q, p)
        self.assertIsNone(modes.retry_state(p, 'title'))
        self.assertEqual(modes.retry_state(run(CurrentGameLevel=4), 'previous_search')['CurrentLevelWinCount'], 2)

    def test_advice_lines(self):
        lines = souls.bar_advice(run(GrowthScreen=True), None)
        self.assertTrue(lines[0].startswith('> Retry: a new run from LEVEL 1'))
        self.assertTrue(any('after Retry: ~' in l for l in lines))
        self.assertIn('no Retry', souls.bar_advice(run(GrowthScreen=True, EndingIDsReachedThisRun=[10]), None)[0])

    def test_endings_reached_this_run_are_not_offered_again(self):
        p = run(CurrentLevelWinCount=3, CurrentLP=1, EndingIDsReachedThisRun=[3])
        self.assertEqual(runmodel.run_value(p, 3), 0.0)
        self.assertEqual(runmodel.run_value(dict(p, EndingIDsReachedThisRun=[]), 3), 1.0)
        mode, state, ranked = souls.retry_targets(dict(p, bRetryFromSearch=True, bRetrySnapshot=True), 3)
        self.assertEqual(mode, 'search')
        self.assertEqual(dict((e, v) for v, e in ranked)[3], 0.0)


class Coins(unittest.TestCase):
    def test_fallback_table_integrates_coin_by_coin(self):
        self.assertAlmostEqual(runmodel.coin_value(250, 100), 50 * 0.001 + 50 * 0.0005)
        self.assertAlmostEqual(runmodel.coin_value(350, -100), -(50 * 0.001 + 50 * 0.0005))
        self.assertAlmostEqual(runmodel.coin_value(990, 50), 9 * 0.00005)   # the 999 cap wastes the rest
        self.assertEqual(runmodel.coin_worth(950), 0.00005)

    def test_run_state_prices_coins_by_the_forecast(self):
        p = run(CurrentLP=2, EndingIDsReachedThisRun=[])
        d = runmodel.coin_value(200, -100, p)
        self.assertAlmostEqual(d, runmodel.run_value(dict(p, CurrentCoins=100)) - runmodel.run_value(dict(p, CurrentCoins=200)))
        self.assertLess(d, 0)
        self.assertAlmostEqual(souls.coin_cost_in_wins(200, 100, p), -d)

    def test_showdown_xp_levels_up_in_the_forecast(self):
        p = run(CurrentLP=1, CurrentTotalXP=480, CurrentPlayerLevel=10, CurrentMaxLP=3, CurrentRunAlcoholConsumed=0,
                EndingIDsReachedThisRun=[])
        f = runmodel.Forecast(p, None)
        self.assertEqual((f.levels(1), f.levels(2), f.levels(80)), (0, 1, 2))   # 482 reaches level 11
        self.assertNotEqual(f.value('win', 420, xp=2), f.value('win', 420))


if __name__ == '__main__':
    unittest.main()
