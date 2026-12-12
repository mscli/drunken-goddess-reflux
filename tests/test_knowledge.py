"""knowledge.import_paks: merging an offline extraction of the game packages. Runs without the game."""
import json, os, sys, tempfile, unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))

import knowledge


class ImportPaks(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.kpath = os.path.join(self.dir, 'k.json')
        self.src = os.path.join(self.dir, 'import.json')
        live = {'game_levels': {'DA_GameLevel_03': {'_name': 'DA_GameLevel_03', 'LevelIndex': 3, 'RerollCostBase': 30}},
                'cards': {'8': {'_name': 'DA_SkillItemV2_0008', 'SkillItemID': 8, 'bIsSpecial': True}}}
        with open(self.kpath, 'w', encoding='utf-8') as f: json.dump(live, f)
        imp = {'_meta': {'source': 'offline extraction'},
               'game_levels': {'DA_GameLevel_01': {'_name': 'DA_GameLevel_01', 'LevelIndex': 1, 'RerollCostBase': 10},
                               'DA_GameLevel_03': {'_name': 'DA_GameLevel_03', 'LevelIndex': 3, 'RerollCostBase': 999}},
               'cards': {'8': {'_name': 'DA_SkillItem_0008', 'SkillItemID': 8, 'bIsEnabled': False}},
               'rule_abilities': {'GA_FamSkillEffect_TrickTax_C': {'Restriction': {'TrickUseCoinCost': 100}}}}
        with open(self.src, 'w', encoding='utf-8') as f: json.dump(imp, f)

    def load(self):
        with open(self.kpath, encoding='utf-8') as f: return json.load(f)

    def test_adds_only_what_the_live_reads_lack(self):
        added, refreshed = knowledge.import_paks(self.src, self.kpath)
        k = self.load()
        self.assertEqual((added, refreshed), (2, 0))
        self.assertEqual(k['game_levels']['DA_GameLevel_01']['_source'], 'paks')
        self.assertEqual(k['game_levels']['DA_GameLevel_03']['RerollCostBase'], 30)   # live value kept
        self.assertEqual(k['cards']['8']['_name'], 'DA_SkillItemV2_0008')            # no key clash overwrite
        self.assertEqual(k['rule_abilities']['GA_FamSkillEffect_TrickTax_C']['Restriction']['TrickUseCoinCost'], 100)

    def test_reimport_refreshes_earlier_imports_only(self):
        knowledge.import_paks(self.src, self.kpath)
        with open(self.src, encoding='utf-8') as f: imp = json.load(f)
        imp['game_levels']['DA_GameLevel_01']['RerollCostBase'] = 11
        with open(self.src, 'w', encoding='utf-8') as f: json.dump(imp, f)
        added, refreshed = knowledge.import_paks(self.src, self.kpath)
        self.assertEqual((added, refreshed), (0, 1))
        self.assertEqual(self.load()['game_levels']['DA_GameLevel_01']['RerollCostBase'], 11)

    def test_source_path_is_not_written(self):
        knowledge.import_paks(self.src, self.kpath)
        with open(self.kpath, encoding='utf-8') as f: text = f.read()
        self.assertNotIn(self.dir.replace('\\', '\\\\'), text)
        self.assertNotIn(os.path.basename(self.src), text)
        self.assertEqual(set(self.load()['_meta']['paks_import']), {'updated', 'added', 'refreshed'})


if __name__ == '__main__':
    unittest.main()
