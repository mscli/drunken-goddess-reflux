"""Native rule-offer, hand, deck and glass-assignment regressions."""
import random
import unittest
from unittest.mock import patch

import advisor
import endgame
import game
import modes
import planner
import sim
from test_advisor import snap
from test_search import needs_data


def position(*ids):
    return snap((10, 50), (41, 90), [1, 5, 9], [(i, 1, 1) for i in ids])


def apply(s, name, seed=3, prog=None):
    return sim.with_rules(s, [(name, 0)], random.Random(seed), prog)


def asset(i):
    return f'DA_FamSkillItem_{i:04d}'


DRINKS = {str(i): dict(DrinkID=i, Alcohol=v, bIsSpecial=i >= 50, bDrawOnlyByTransform=i in (30, 40, 120),
                       bAlcoholFollowsBartender=i == 120)
          for i, v in [(10, 1), (20, 5), (30, -3), (40, 9), (50, 1), (90, 5), (120, 1)]}


class Offers(unittest.TestCase):
    def test_offer_uses_live_partner_even_when_progress_lags(self):
        progress = dict(LastSuggestedFamRule=asset(14), LastSuggestedFamRulePartner=asset(9))
        current = (asset(17), asset(2))
        self.assertEqual(planner.current_offer(dict(offer=current), progress), current)
        self.assertEqual(planner.current_offer({}, progress), (asset(14), asset(9)))

    def test_partial_dump_gates_and_abilities(self):
        s = position()
        prog = dict(UnlockedDrinks=['DA_Drink_0120'])
        self.assertFalse(game.rule_ok(asset(6), prog, s, k={}))
        s['fam']['cur'] = 45
        self.assertTrue(game.rule_ok(asset(6), prog, s, k={}))
        self.assertFalse(game.rule_ok(asset(7), prog, s, k={}))
        prog['UnlockedDrinks'].append('DA_Drink_0050')
        self.assertTrue(game.rule_ok(asset(7), prog, s, k={}))
        for i in range(1, 20):
            if i in (5, 10, 16):
                self.assertFalse(game.rule_ok(asset(i), prog, s, k={}))
            else:
                self.assertTrue(planner.rule_abilities({}, asset(i)))

    def test_double_gauge_and_coins(self):
        s = sim.with_rules(position(), planner.rule_abilities({}, asset(1)))
        self.assertEqual((s['coin_use_mult'], planner.gain_multiplier(s)), (2, 2))
        g = game.Game(s)
        g.apply(advisor._advise(s, depth=1)['best'])
        self.assertEqual((g.gauge, g.s['coin_use_mult']), (2, 1))

    def test_scaling(self):
        for cur, mx, expected in [(49, 100, 1), (50, 100, 2), (50, 101, 1), (51, 101, 2), (0, 0, 1)]:
            self.assertEqual(game.rule_scale(2, cur, mx), expected)
        self.assertEqual(game.rule_scale(1, 1, 4), .25)
        self.assertEqual(game.rule_scale(1, 5, 4), 1)
        self.assertEqual(game.rule_scale(3, 5, 4), 1)

    def test_random_price_truncation_and_fixed_override(self):
        gl = dict(FamSkillItems=[dict(SkillItem=a, ChangeCost=c) for a, c in [('a', 100), ('b', 51)]],
                  RandomFamSkillPairCostPercent=70)
        self.assertEqual(planner.rule_price(gl, 'a', 'b'), 105)
        gl['FamSkillCombos'] = [dict(SkillItem='a', PartnerSkillItem='b', ChangeCost=80)]
        self.assertEqual(planner.rule_price(gl, 'b', 'a'), 80)

    def test_random_pair_uses_weight_products_and_rejects_conflicts(self):
        needs_data(self)
        gl = dict(FamSkillItems=[dict(SkillItem=asset(i), Weight=w) for i, w in [(8, 1), (11, 3), (9, 2)]],
                  FamSkillCombos=[dict(bRandomPair=True, Weight=1)], FamSkillComboBaseChance=0)
        combos, _, chance = game.offer_sources(advisor.K, gl, {}, position(), force_pair=True)
        self.assertEqual(len(combos), 4)
        self.assertAlmostEqual(chance, 1 - (1 - 16 / 36)**32)
        for ab, weight in combos:
            self.assertIn(('BrainFog', 0), ab)
            self.assertAlmostEqual(weight / chance, .375 if ('Armageddon', 0) in ab else .125)

    def test_all_enabled_tables_have_simulated_effects(self):
        needs_data(self)
        for level in range(1, 5):
            for row in modes.level_data(level, advisor.K)['FamSkillItems']:
                a = row['SkillItem']
                if not advisor.K['fam_rules'].get(a, {}).get('bIsEnabled', True): continue
                ab = planner.rule_abilities(advisor.K, a)
                self.assertTrue(ab, a)
                self.assertTrue(all(name in planner.SIMULATED for name, _ in ab), a)
        self.assertFalse(game.rule_ok(asset(16), {}, position()))
        self.assertFalse(game.rule_ok(asset(5), {}, position()))

    def test_rabbit(self):
        tips = {f'Memo{i:03}' for i in range(0, 150, 10) if i != 130}
        spots = [20, 21, 22, 23, 24, 25]
        odds = planner.coin_rabbit_odds
        self.assertEqual(odds(True, False, tips, spots, [20, 22]), {23: .25, 25: .25})
        self.assertEqual(odds(True, False, tips - {'Memo140'}, spots), {})
        self.assertEqual(odds(False, False, tips, spots), {})
        self.assertEqual(odds(False, True, [], spots), {24: .3})
        self.assertEqual(odds(True, True, [], [20, 23]), {20: .15, 23: .15})
        self.assertEqual(planner.RABBIT_COINS, 50)


class Deck(unittest.TestCase):
    # 90 base vs 50 special. The native percent test accepts 21,065 of 32,768 rolls.
    plain = 21065 / 32768

    def test_pattern_and_repeated_slots(self):
        k = dict(drinks=DRINKS)
        p = dict(UnlockedDrinks=['DA_Drink_0010', 'DA_Drink_0020', 'DA_Drink_0090'])
        mix = [0.0] * 4
        repeated = 0.0
        for prob, board in planner.board_odds(position(), p, k):
            ids = [g['drink_id'] for g in board]
            mix[3 - ids.count(10)] += prob
            if ids.count(90) == 3: repeated += prob
        self.assertEqual(mix, [n / 32768 for n in (1638, 14746, 14745, 1639)])
        self.assertAlmostEqual(repeated, mix[3] * (1 - self.plain)**3)

    def test_empty_pattern_table_rolls_each_class_independently(self):
        k = dict(drinks=DRINKS, main_rule={'rule': dict(DrinkDeckPatterns=[])})
        odds = planner.board_odds(position(), {}, k)
        mix = {sum(g['alc'] >= 4 for g in board): p for p, board in odds}
        self.assertEqual(mix, {0: 1/8, 1: 3/8, 2: 3/8, 3: 1/8})

    def test_shelf_change_cost_overrides_stale_progress(self):
        s = dict(position(), coins=10, shelf_reroll={'cost': 40, 'count': 3})
        self.assertIsNone(planner.change_advice(s, {'Reroll': {'cost': 0}}, True))

    def test_live_round_map_matches_simulated_boost_and_separates_cache(self):
        k = dict(drinks=dict(DRINKS, extra=dict(DrinkID=110, Alcohol=5, bIsSpecial=True)))
        p = dict(UnlockedDrinks=['DA_Drink_0010', 'DA_Drink_0020', 'DA_Drink_0090', 'DA_Drink_0110'],
                 AcquiredSoulCounts={'SOULS_COMMON_GLUTTONY05': 1})
        live = dict(p, ActiveRoundTotals={'SpecialDrinkRateMultipliers': {'110': 2.0}})
        simulated = dict(p, ActiveRoundTotals={'SpecialDrinkRateBoosts': [
            dict(Drink='DA_Drink_0110', RateMultiplier=2.0)]})
        s = position()
        boosted = planner.board_odds(s, live, k)
        plain = planner.board_odds(s, p, k)
        self.assertEqual(boosted, planner.board_odds(s, simulated, k))
        current = dict(s, drink_draw={'SpecialDrinkRateBoosts': [('110', 2.0)]})
        self.assertEqual(boosted, planner.board_odds(current, live, k))
        current['drink_draw']['SpecialDrinkRateBoosts'] = []
        self.assertEqual(plain, planner.board_odds(current, live, k))

        def count(boards):
            return sum(q * sum(g['drink_id'] == 110 for g in b) for q, b in boards)
        self.assertGreater(count(boosted), count(plain))
        self.assertAlmostEqual(count(boosted), 1.5 * 100 / 230, delta=.0001)
        with patch.object(game, '_k', return_value=k):
            for prog, expected in ((p, plain), (live, boosted), (p, plain)):
                g = game.Game(s, prog)
                self.assertEqual(g._ensure_boards(), expected)
                g.s = apply(g.s, 'Armageddon')
                self.assertEqual(g._ensure_boards(), planner.board_odds(g.s, prog, k))
                g.s = sim.expired(g.s)
                self.assertEqual(g._ensure_boards(), expected)

    def test_following_drink_clamped_after_glass_multiplier(self):
        s = snap((1, 150), (72, 200), [72, 72, 72])
        for g in s['glasses']: g.update(drink_id=120, mult=2)
        for fast in (True, False):
            line = advisor._advise(s, depth=1, fast=fast)['best']
            self.assertEqual(line.outs[0][1:4], (100, 150, 171))
            self.assertEqual(line.score, advisor.plain_board_score(advisor.Ctx(s), s['glasses']))

    def odds(self, ability, strong):
        mod = sim.drink_modifier(apply(position(), ability))
        return planner.slot_odds(dict(drinks=DRINKS), [10, 20, 50, 90], strong, modifier=mod)

    def test_sudden_death_pools_both_classes_but_keeps_special_weights(self):
        for strong in (False, True):
            self.assertEqual(self.odds('SuddenDeath', strong), {20: self.plain/2, 40: self.plain/2, 90: 1-self.plain})

    def test_armageddon_converts_even_specials(self):
        self.assertEqual(self.odds('Armageddon', False), {30: 1})
        self.assertEqual(self.odds('Armageddon', True), {40: 1})
        self.assertFalse(sim.allowed_alcohols(apply(position(), 'Armageddon')))

    def test_astaquila_halves_and_only_converts_plain_strong(self):
        s = apply(position(), 'Astakila')
        self.assertEqual(s['fam']['cur'], 20)
        self.assertEqual(self.odds('Astakila', True), {120: self.plain, 90: 1-self.plain})
        boards = planner.board_odds(s, {}, dict(drinks=DRINKS))
        self.assertEqual({g['alc'] for _, b in boards for g in b}, {1, 20})
        self.assertEqual(sim.expired(s)['fam']['cur'], 20)

    def test_first_level_transform_order(self):
        self.assertEqual(self.odds('HellSpiritus', True)[40], 6554/32768)
        self.assertEqual(self.odds('HellSpiritus', False), {40: self.plain, 50: 1-self.plain})
        rate = 9831/32768
        self.assertEqual(self.odds('Chaser', True)[30], rate)
        self.assertEqual(self.odds('Chaser', False)[30], self.plain/2 + rate * (1-self.plain/2))

    def test_cached_matches_fresh_after_each_change(self):
        with patch.object(game, '_k', return_value=dict(drinks=DRINKS)):
            g = game.Game(position())
            for key in ('SuddenDeath', 'Armageddon', 'Astakila', 'Chaser', 'Armageddon'):
                g.s = apply(sim.expired(g.s), key)
                self.assertEqual(g._ensure_boards(), planner.board_odds(g.s, {}, game._k()))


class Hand(unittest.TestCase):
    def test_limit_can_choose_check_before_placement(self):
        s = position(1, 3)
        with patch.object(random, 'choice', side_effect=lambda choices: choices[0]):
            limited = sim.with_rules(dict(s, glasses=[]), [('LockRandomTrickType', 0)])
            self.assertEqual(limited['limit_type'], 1)
            for g in s['glasses']: g['opened'] = True
            limited = sim.with_rules(s, [('LockRandomTrickType', 0)])
            self.assertEqual(limited['limit_type'], 3)

    def test_triple_expires_before_discard_and_kept_cards_stay_in_order(self):
        s = sim.with_rules(position(1, 2, 4), planner.rule_abilities({}, asset(2)))
        s.update(hand_limit_total=2, coin_gain_mult=1.5)
        g = game.Game(s)
        line = next(l for l in advisor._advise(s, depth=1)['all'] if not l.cards)
        with patch.object(game, 'card', side_effect=lambda i: dict(id=i)), \
                patch.object(g, 'draw_base', return_value=1), patch.object(g, 'random_rule', return_value=[]), \
                patch.object(advisor, 'keep_value', side_effect=lambda ctx, h, mx: h['id']):
            g.apply(line)
        self.assertEqual([h['id'] for h in g.s['hand']], [2, 4])
        self.assertEqual(g.s['coins'], s['coins'] + 60)

    def test_double_fist_draws_interleave_in_board_array_order(self):
        s = position(2)
        s['glasses'][0]['drink_id'] = 70
        s['glasses'][1]['drink_id'] = 50
        s['glasses'].reverse()
        line = next(l for l in advisor._advise(s, depth=1)['all'] if l.cards == [2] and l.gain.count(0) == 2
                    and len(l.gain) == 4)
        self.assertEqual(line.gain, (8, 0, 9, 0))

    def test_house_special_then_liver_then_base(self):
        s = position(7)
        s['glasses'][0]['drink_id'] = 60
        line = next(l for l in advisor._advise(s, depth=1)['all'] if l.cards == [7] and l.take == 0)
        g = game.Game(s)
        with patch.object(game, 'card', side_effect=lambda i: dict(id=i)), patch.object(g, 'draw_base', return_value=1):
            g.apply(line)
        self.assertEqual([h['id'] for h in g.s['hand']], [5, 101, 1])

    def test_check_reroll_once_and_seal_probabilities(self):
        class Decisions:
            def __init__(self, indices):
                self.indices = iter(indices)
                self.sizes = []

            def choice(self, options):
                self.sizes.append(len(options))
                return options[next(self.indices)]
        rng = Decisions([0, 0, 1])
        s = sim.with_rules(position(1, 2, 2), [('LockRandomTrickType', 0)], rng)
        self.assertEqual((rng.sizes, s['limit_type']), ([2, 3, 2], 2))
        rng = Decisions([1, 2, 0])
        s = sim.with_rules(position(1, 2), [('SealRandomTricks', 0)], rng)
        self.assertEqual(rng.sizes, [4, 3, 2])
        self.assertEqual([h['sealed'] for h in s['hand']], [True, False])

    def test_limit_reapplies_after_chaos(self):
        needs_data(self)
        s = apply(position(2, 2), 'LockRandomTrickType')
        s = apply(s, 'ChangeAllTricksRandom', prog=dict(UnlockedSkillItems=['DA_SkillItemV2_0003']))
        self.assertEqual([(h['id'], h['sealed']) for h in s['hand']], [(3, True), (3, True)])
        self.assertFalse(any(h['sealed'] for h in sim.expired(s)['hand']))

    def test_hangover_replaces_one_card_and_adds_passive(self):
        s = position(1, 2, 201)
        changed = apply(s, 'Hangover')
        self.assertEqual([h['id'] for h in changed['hand']], [2, 201, 201])
        self.assertEqual(advisor.Ctx(changed).p_gain({'abv': 5}), 6)
        self.assertFalse(s['player']['buffs'])
        self.assertEqual(s['hand'][0]['id'], 1)
        self.assertEqual(apply(position(201), 'Hangover')['hand'], position(201)['hand'])

    def test_limit_keeps_whole_type_and_expires(self):
        s = position(1, 2, 2, 3)
        s['hand'][-1]['rank_req'] = [90]
        limited = apply(s, 'LockRandomTrickType', 0)
        self.assertEqual([h['sealed'] for h in limited['hand']], [True, False, False, True])
        self.assertFalse(any(h['sealed'] for h in sim.expired(limited)['hand']))
        for seed in range(12):
            self.assertTrue(any(h['sealed'] for h in apply(s, 'SealRandomTricks', seed)['hand']))

    def test_chaos_pool_and_passives(self):
        needs_data(self)
        prog = dict(UnlockedSkillItems=['DA_SkillItemV2_0001'], UnlockedDrinks=['DA_Drink_0050'])
        s = apply(position(3, 4, 201, 101), 'ChangeAllTricksRandom', 0, prog)
        self.assertEqual([h['id'] for h in s['hand']], [8, 8, 201, 101])

    def test_reset_changes_hand_and_still_draws(self):
        needs_data(self)
        s = position(10, 2, 101)
        s['hand'][0].update(level=4, rank_req=[1]*4)
        line = next(l for l in advisor._advise(s, depth=1)['all'] if l.cards == [10])
        self.assertEqual(line.reset_check, 1)
        g = game.Game(s, dict(UnlockedSkillItems=['DA_SkillItemV2_0003']), random.Random(2))
        g.apply(line)
        self.assertEqual([h['id'] for h in g.s['hand'][:3]], [3, 101, 1])
        self.assertEqual(len(g.s['hand']), 4)

    def test_endgame_enumerates_hand_branches(self):
        needs_data(self)
        s = position(1, 2)
        s['rule_gauge'] = 2
        solver = endgame.Solver(s, {}, budget=10)
        line = advisor._advise(s, depth=1)['best']
        with patch.object(game.Game, 'rule_sources', return_value=([], [([('Hangover', 0)], 1)], 0)):
            terms = solver.line_terms(s, 0, 0, line, 1, 'root')
        self.assertAlmostEqual(sum(p for p, _ in terms), 1)
        self.assertTrue(all(t.s['hand'][-1]['id'] == 201 for _, t in terms))


class Reverse(unittest.TestCase):
    def test_selection_owner_is_swapped_after_pick(self):
        s = apply(position(), 'ReverseGlassSelect')
        s['glasses'][1]['drink_id'] = 90
        a = advisor._advise(s, depth=1)
        line = next(l for l in a['all'] if l.take == 0)
        self.assertEqual([(o[0], o[1], o[3]) for o in line.outs], [(.5, 15, 42), (.5, 19, 42)])
        self.assertEqual(advisor.outcome_line(line, 0).gain, (4, 0))
        self.assertEqual(advisor.outcome_line(line, 1).gain, (0,))
        self.assertEqual(advisor._advise(s, depth=1, fast=True)['best'].score, a['best'].score)
        self.assertEqual(advisor.plain_board_score(advisor.Ctx(s), s['glasses']), a['best'].score)
        self.assertFalse(sim.expired(s)['reverse_select'])

    def test_double_and_bell_assign_actual_draws(self):
        s = apply(position(2, 5), 'ReverseGlassSelect')
        lines = advisor._advise(s, depth=1)['all']
        double = next(l for l in lines if l.cards == [2])
        self.assertEqual((double.drank, double.fam_counts), (1, (2,)))
        bell = next(l for l in lines if l.cards == [5])
        self.assertEqual([b.drank for b in bell.branches], [2, 1, 1])
