"""Femme rule numbers read from the rule abilities' CDOs (knowledge.json rule_abilities, from the package import)."""
import random, unittest
from unittest.mock import patch

import advisor
import knowledge
import sim
from test_advisor import snap


def position():
    return snap((10, 50), (41, 90), [1, 5, 9], [(1, 1, 1)])


class RuleData(unittest.TestCase):
    def test_imported_cdo_numbers_override_the_constants(self):
        k = {'rule_abilities': {
            'GA_FamSkillEffect_Chaser_C': {'Modifier': {
                'AdditionalTransformRules': [dict(SourceType=2, SourceDrink=None, SourceAlcoholType=0,
                                                  TargetDrink='DA_Drink_0030', Rate=55, bRequireTargetUnlocked=False)],
                'TemporarilyDrawableDrinks': ['DA_Drink_0030']}},
            'GA_FamSkillEffect_TrickTax_C': {'Restriction': {'TrickUseCoinCost': 70}},
            'GA_FamSkillEffect_BrainFog_C': {'Restriction': {'RequiredAlcoholAddition': 15}}}}
        with patch.object(advisor, 'K', k):
            mod = sim.drink_modifier(sim.with_rules(position(), [('Chaser', 0)], random.Random(1)))
            self.assertEqual([t['Rate'] for t in mod['AdditionalTransformRules']], [55])
            self.assertEqual(mod['TemporarilyDrawableDrinks'], ['DA_Drink_0030'])
            s = sim.with_rules(position(), [('TrickTax', 0), ('BrainFog', 0)], random.Random(1))
            self.assertEqual(s['trick_restriction'], {'TrickUseCoinCost': 70, 'RequiredAlcoholAddition': 15})
            # rules without CDO data keep the constants (Hellspirytus: strong 20%, Hellmouth 100%)
            hs = sim.drink_modifier(sim.with_rules(position(), [('HellSpiritus', 0)], random.Random(1)))
            self.assertEqual([t['Rate'] for t in hs['AdditionalTransformRules']], [20, 100])

    def test_constants_match_the_extracted_cdos(self):
        data = knowledge.load().get('rule_abilities')
        if not data: self.skipTest('needs knowledge.json with the package import (knowledge.py --import-paks)')
        with patch.object(advisor, 'K', {}):
            fallback = sim.rule_data()
        with patch.object(advisor, 'K', {'rule_abilities': data}):
            imported = sim.rule_data()
        for key in ('Armageddon', 'Astakila', 'Chaser', 'HellSpiritus', 'SuddenDeath'):
            self.assertEqual(imported[0][key], fallback[0][key], key)
        self.assertEqual(imported[1], fallback[1])


if __name__ == '__main__':
    unittest.main()
