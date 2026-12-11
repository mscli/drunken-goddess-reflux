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


class Routes(unittest.TestCase):
    def test_picker_hides_unseen_names(self):
        names = dict(routes.picker({'AchievedEndingIDs': [3]}))
        self.assertIn('RIVEDER', names[3]); self.assertEqual(names[9], 'Ending 9 (true end)')

    def test_third_cool_off_warning(self):
        self.assertTrue(routes.warnings({}, None, cool_off_used=2))
        self.assertFalse(routes.warnings({}, 6, cool_off_used=2))


if __name__ == '__main__':
    unittest.main()
