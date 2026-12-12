"""Regression cases for turn resolution and state carried into playouts."""
import random
import unittest
from unittest.mock import patch

import advisor
import game
import mcts
import planner
import search
import sim
from test_advisor import snap


def board(*ids, cur=12, mx=30):
    s = snap((cur, mx), (20, 72), [1, 5, 5], [(cid, 1, 1) for cid in ids])
    s['req_soul'] = 0
    return s


def move(s, *cards, used=0):
    return next(l for l in advisor._advise(s, cool_off_used=used, depth=1)['all']
                if l.cards == list(cards))


class TurnRules(unittest.TestCase):
    def test_round_half_up_and_clamp_before_fog(self):
        s = board()
        s['trick_restriction'] = dict(RequiredAlcoholMultiplier=0.5, RequiredAlcoholAddition=20)
        ctx = advisor.Ctx(s)
        self.assertEqual(ctx.need(5, 2, False), 23)
        self.assertEqual(ctx.need(-4, 2, True), 20)

    def test_tax_is_per_play_not_per_candidate(self):
        s = sim.with_rules(board(1, 4, 5), [('TrickTax', 0), ('MultiplyCostCoin', 3)])
        s['coins'] = 300
        lines = advisor._advise(s, depth=1)['all']
        self.assertEqual({tuple(l.cards) for l in lines}, {(), (4,), (5,)})   # Check is no setup: Femme ignores it
        g = game.Game(s)
        g.apply(move(s, 4))
        self.assertEqual(g.s['coins'], 0)
        self.assertEqual(g.s['coin_use_mult'], 1)
        self.assertEqual(advisor.Ctx(g.s).trick_cost, 0)

    def test_limit_applies_within_sequence(self):
        s = board(4, 4, 5)
        s['trick_restriction'] = dict(bLockToFirstUsedSkillItemID=True)
        lines = advisor._advise(s, depth=1)['all']
        self.assertTrue(all(len(set(l.cards)) <= 1 for l in lines))
        self.assertTrue(any(l.cards == [4, 4] for l in lines))

    def test_unselectable_and_no_unopened_glass(self):
        s = board(1, 4)
        s['hand'][1]['can_select'] = False
        for g in s['glasses']: g['opened'] = True
        self.assertFalse(any(l.cards for l in advisor._advise(s, depth=1)['all']))

    def test_bell_gauge_uses_same_outcome_even_under_triple(self):
        s = sim.with_rules(board(5), [('MultiplyGlassAlcohol', 3)])
        s['ranks'] = {'5': 3}
        s['rule_gauge'] = 1
        line = move(s, 5)
        for i, expected in ((0, (3, 1)), (1, (1, 0))):
            g = game.Game(s)
            g.apply(mcts._forced(line, line.outs[i], i))
            self.assertEqual((g.s['rule_gauge'], g.s['rule_overflow']), expected)
            self.assertEqual(g.s['fam_effects'], [])

    def test_last_call_and_brain_fog_expire(self):
        s = sim.with_rules(board(), [('OverkillOnlyFinish', 0), ('BrainFog', 0)])
        s['fam']['buffs'] = [dict(effect='OverkillOnly')]
        g = game.Game(s)
        g.apply(move(s))
        ctx = advisor.Ctx(g.s)
        self.assertFalse(ctx.last_call)
        self.assertEqual(ctx.req_add, 0)

    def test_water_clamps_before_second_glass(self):
        ctx = advisor.Ctx(board(cur=1))
        out = advisor.resolve(ctx, [dict(abv=-3), dict(abv=5)], [(1, [])])
        self.assertEqual(out[0][1], 5)

    def test_cool_off_on_winning_turn_and_third_use(self):
        s = board(3)
        s['fam']['cur'] = 71
        g = game.Game(s)
        self.assertEqual(g.apply(move(s, 3, used=2)), 'win')
        self.assertEqual(g.perm_lost, 3)

    def test_blessing_does_not_hide_permanent_loss(self):
        s = sim.with_rules(board(3), [('PlayerMaxDownUnlessStronger', 10)])
        g = game.Game(s)
        g.apply(move(s, 3))
        self.assertEqual(g.perm_lost, 3)

    def test_doping_stacks_and_uses_level_at_play(self):
        s = board(7, 7, 3, cur=14)
        s['player']['glasses_drunk'] = 2
        for h in s['hand'][:2]: h.update(rank_req=[1, 13], level=2)
        g = game.Game(s)
        with patch.object(game, 'card', side_effect=lambda i: dict(id=i)):
            g.apply(move(s, 7, 7))
        self.assertEqual(advisor.Ctx(g.s).p_off, -4)
        self.assertEqual(sum(h['id'] == 102 for h in g.s['hand']), 2)
        self.assertEqual(move(s, 3, 7).livers, (1,))
        self.assertEqual(move(s, 7, 3).livers, (2,))

    def test_passive_card_expires_by_turn_and_removes_live_buff(self):
        s = board(101, 2)
        s['player']['buffs'] = [dict(effect='AddAlcohol', value=-1)]
        g = game.Game(s)
        g.apply(move(s, 2))
        self.assertEqual(advisor.Ctx(g.s).p_off, -1)
        g.apply(move(board()))
        self.assertEqual(advisor.Ctx(g.s).p_off, 0)
        self.assertNotIn(101, [h['id'] for h in g.s['hand']])

    def test_draw_pays_victory_coins_and_overkill(self):
        s = board(cur=29)
        s['fam']['cur'] = 71
        for glass in s['glasses']: glass['alc'] = 11
        g = game.Game(s)
        g.draws_left = 0   # no restart left: scored as a draw
        with patch.object(g, 'level_data', return_value=dict(VictoryCoinMultiplier=2)):
            self.assertEqual(g.apply(move(s)), 'draw')
        self.assertEqual(g.s['coins'], 500 + 2 * (40 + 82) + 50)

    def test_double_fist_history(self):
        s = board(2)
        g = game.Game(s)
        g.apply(move(s, 2))
        self.assertEqual(g.s['player']['glasses_drunk'], 2)

    def test_breakthrough_bonus_checks_without_drinking(self):
        s = board(6)
        s['hand'][0].update(rank_req=[1, 2, 3, 4], level=4)
        for cur, gain, chance in [(1, (), 0), (2, (), .5), (3, (1,), 0), (4, (1, 1), 0)]:
            s['player']['cur'] = cur
            line = move(s, 6)
            self.assertEqual((line.drank, line.gain, line.bonus_chance), (0, gain, chance))

    def test_kiss_uses_effective_rank_and_records_fragment_progress(self):
        s = board(9, 4, cur=27)
        s['hand'][0].update(rank_req=[-4, -3, -2, -1], req_relative=True)
        s['ranks'] = {'9': 3}
        g = game.Game(s)
        with patch.object(game, 'card', side_effect=lambda i: dict(id=i)):
            g.apply(move(s, 9))
        self.assertEqual(g.s['hand'], [dict(id=1)])
        self.assertTrue(advisor.Ctx(g.s).kiss_used)

    def test_coin_face_is_chosen_at_every_rank_and_forced_line_keeps_its_draws(self):
        s = board(8, 2)
        s['hand'][0].update(rank_req=[1, 2, 3, 4], level=4)
        hoh = [l for l in advisor._advise(s, depth=1)['all'] if 8 in l.cards]
        self.assertEqual({advisor.coin_want(l) for l in hoh}, {'Water', 'Hellspirytus'})
        line = next(l for l in hoh if advisor.coin_want(l) == 'Hellspirytus')
        self.assertFalse(hasattr(line, 'faces'))
        self.assertAlmostEqual(sum(o[0] for o in line.outs), 1.0)
        line.gain = (5, 0)
        forced = mcts._forced(line, line.outs[0], 0)
        self.assertEqual(forced.gain, (5, 0))
        self.assertEqual(forced.cards, line.cards)

    def test_kiss_drops_the_livers_queued_the_same_turn(self):
        # ApplyReplaceHandOnDraw (4dab890): a pending Pukey Kiss empties the hand and clears DrawCardEffects but itself
        s = board(9, 4, cur=27)
        s['hand'][0].update(rank_req=[-4, -3, -2, -1], req_relative=True)
        s['ranks'] = {'9': 3}
        g = game.Game(s)
        line = move(s, 9)
        line.livers = (2,)
        with patch.object(game, 'card', side_effect=lambda i: dict(id=i)):
            g.apply(line)
        self.assertEqual(g.s['hand'], [dict(id=1)])

    def test_draw_decay_from_predraw_hand(self):
        with patch.object(advisor, 'K', {'cards': {'2': dict(RandomDrawRate=1, HandCountDrawDecay=.7)}}):
            self.assertEqual(advisor.draw_weights([dict(id=2)]), [70, 14, 10])

    def test_limit_and_discard_reward_with_miser_and_triple(self):
        s = sim.with_rules(board(1, 2), [('MultiplyCostCoin', 3)])
        s.update(hand_limit=1, coins=800, coin_gain_mult=2)
        g = game.Game(s, dict(CachedPassiveTotals=dict(HandLimitBonus=1)))
        with patch.object(game, 'card', side_effect=lambda i: dict(id=i)):
            g.apply(move(s))
        # Triple has ended by DiscardCurrentSkillItems. Miser still doubles the 20 coins.
        self.assertEqual((len(g.s['hand']), g.s['coins']), (2, 840))

    def test_reroll_override_and_accept_bonus(self):
        s = sim.with_rules(board(), [('MultiplyCostCoin', 3)])
        level = dict(LevelIndex=4, RerollCostBase=40, Rounds=[dict(RerollCostBaseOverride=25)])
        g = game.Game(s, dict(CurrentGameLevel=4), boards=[(1, s['glasses'])])
        with patch.object(game, '_k', return_value={'game_levels': {'4': level}}):
            self.assertEqual(g.change_base(), 75)
            g.choose_board()
        self.assertEqual(g.s['coins'], 548)
        self.assertEqual(planner.challenge_bonus(s, [dict(alc=-3)] * 3), 0)

    def test_paid_change_is_charged_before_new_board(self):
        s = board()
        with patch.object(search, '_runs', return_value=(0, 0)) as run:
            search.change_value(s, {'Reroll': {'count': 2}}, 60, bonus_here=20)
        self.assertEqual(run.call_args_list[0].args[0]['coins'], 520)
        changed = run.call_args_list[1].args[0]
        self.assertEqual((changed['coins'], changed['changes_used']), (440, 3))

    def test_armageddon_enters_and_leaves_board_pool(self):
        s = board()
        k = {'drinks': {str(i): dict(DrinkID=i, Alcohol=v)
                        for i, v in [(10, 1), (20, 5), (30, -3), (40, 9)]}}
        g = game.Game(s, rng=random.Random(1), boards=planner.board_odds(s, {}, k))
        g.s['fam_effects'] = [('GA_FamSkillEffect_Armageddon_C', 0)]
        with patch.object(game, '_k', return_value=k):
            self.assertTrue(all(x['alc'] in (-3, 9) for x in g.new_board()))
            self.assertTrue(all(v in (-3, 9) for _, b in advisor.next_boards(g.s, advisor.Ctx(g.s)) for v in b))
            g.s = sim.expired(g.s)
            self.assertTrue(all(x['alc'] in (1, 5) for x in g.new_board()))

    def test_modifier_transforms_precede_default_and_allow_temporary_drinks(self):
        k = {'drinks': {str(i): dict(DrinkID=i, Alcohol=v, bDrawOnlyByTransform=i in (30, 40))
                        for i, v in [(10, 1), (30, -3), (40, 9)]}}
        transform = dict(SourceDrink='DA_Drink_0010', TargetDrink='DA_Drink_0040', Rate=100)
        k['main_rule'] = {'main': dict(DrinkDeckPatterns=[{}], DrinkTransformRules=[transform])}
        mod = dict(AdditionalTransformRules=[dict(transform, TargetDrink='DA_Drink_0030')],
                   TemporarilyDrawableDrinks=['DA_Drink_0040'])
        self.assertEqual(planner.slot_odds(k, [10], False, modifier=mod)[30], 1)
        self.assertEqual(planner.slot_odds(k, [10], True, modifier=mod)[40], 1)

    def test_trip_threshold_and_seen_ending(self):
        for seen, expected in (([], .5), ([5], .05)):
            s = board(cur=29)
            for glass in s['glasses']: glass['alc'] = 11
            g = game.Game(s, dict(AchievedEndingIDs=seen))
            self.assertEqual(g.apply(move(s)), 'loss')
            self.assertEqual(g.s['trip_death_chance'], expected)

    def test_disabled_and_locked_drinks_excluded(self):
        k = {'drinks': {'10': dict(DrinkID=10, Alcohol=1),
                        '50': dict(DrinkID=50, Alcohol=1, bIsEnabled=False, bIsSpecial=True),
                        '90': dict(DrinkID=90, Alcohol=5, bIsSpecial=True),
                        '20': dict(DrinkID=20, Alcohol=5)}}
        self.assertEqual(planner.slot_odds(k, [10, 50], False), {10: 1})
        s = sim.with_rules(board(), [('SuddenDeath', 0)])
        self.assertTrue(all(g['drink_id'] == 20 for _, b in planner.board_odds(s, {}, k) for g in b))

    def test_astaquila_follows_current_femme_on_cached_board(self):
        s = board()
        for x in s['glasses']: x['drink_id'] = 120
        g = game.Game(s, boards=[(1, s['glasses'])])
        g.s['fam']['cur'] = 65
        self.assertEqual([x['alc'] for x in g.new_board()], [65] * 3)
