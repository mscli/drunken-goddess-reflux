"""Solver tests on hand-made boards; run without the game: python -m unittest"""
import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import advisor
advisor.PLAYOUTS = False   # rule tests check the exact solver; search.py has its own tests


def snap(p, f, glasses, hand=(), effects=(), coins=500, restriction=None):
    return dict(turn=1, coins=coins, coin_use_mult=1, fam_effects=list(effects), trick_restriction=restriction or {},
                player=dict(cur=p[0], max=p[1], buffs=[]), fam=dict(cur=f[0], max=f[1], buffs=[]),
                hand=[dict(id=c, icon='', level=lvl, req=r, rank_req=[r], req_relative=(c == 9), sealed=False,
                           facedown=False) for c, lvl, r in hand],
                glasses=[dict(alc=a, mult=1, drink_id=10, loc=(x, 0, 0), selected_by=None)
                         for a, x in zip(glasses, (-26, 0, 26))])


class Advisor(unittest.TestCase):
    def best(self, s):
        return advisor.advise(s)['best']

    def test_takes_weak_glass(self):
        self.assertEqual(self.best(snap((5, 24), (30, 72), [1, 5, 5])).take, 0)

    def test_double_fist_finishes_her_near_limit(self):
        b = self.best(snap((5, 24), (68, 72), [5, 1, 1], [(2, 1, 2)]))
        self.assertIn('Double-Fist', b.steps[-1]); self.assertEqual(b.p_win, 1.0)

    def test_blessing_now_on_single_turn(self):
        b = advisor.advise(snap((12, 24), (63, 72), [1, 1, 5], [(4, 1, 10)]), depth=1)['best']
        self.assertIn("Demon's Blessing on RIGHT", b.steps[0])

    def test_lookahead_keeps_blessing_when_next_turn_is_better(self):
        # bless now: 50% win. Keep it: she drinks 1 or 5 now, and next turn a blessed 5 or a plain 5
        # finishes her about 60% of the time, so holding the card is right
        b = self.best(snap((12, 24), (63, 72), [1, 1, 5], [(4, 1, 10)]))
        self.assertEqual(b.cards, [])

    def test_cool_off_when_in_danger(self):
        self.assertEqual(self.best(snap((21, 24), (40, 72), [5, 5, 5], [(3, 1, 2)])).steps[0], 'Cool Off')

    def test_brain_fog_blocks_cards(self):
        s = snap((15, 27), (61, 78), [1, 1, 5], [(4, 1, 10), (2, 1, 2)], restriction={'RequiredAlcoholAddition': 20})
        self.assertEqual(self.best(s).cards, [])

    def test_never_busts_when_safe_line_exists(self):
        self.assertEqual(self.best(snap((20, 24), (30, 72), [1, 5, 9])).p_bust, 0)




class FemmePick(unittest.TestCase):
    def board(self, alcs, opened=False):
        return [dict(alc=a, abv=a, pos=i, drink_id=10, placed_by=None, opened=opened) for i, a in enumerate(alcs)]

    def dist(self, picks):
        out = {}
        for p, g in picks: out[g['pos']] = out.get(g['pos'], 0) + p
        return out

    def ctx(self, s, opened):
        c = advisor.Ctx(s); c.opened = opened; return c

    def test_random_when_nothing_revealed(self):
        s = snap((10, 24), (30, 72), [1, 5, 5]); b = self.board([1, 5, 5])
        probs = [p for p, g in advisor.fam_pick(self.ctx(s, False), b, [b[0]])]
        self.assertEqual(probs, [0.5, 0.5])

    def test_uniform_after_check_and_near_her_limit(self):
        # GA_Fam_SelectGlass: Array_Random over the unselected glasses; a Check, a weak centre glass or her being
        # near her limit change nothing (the old centre-glass rules are a data asset the graph never calls)
        for fam in ((30, 72), (70, 72)):
            s = snap((2, 24), fam, [5, 1, 5]); b = self.board([5, 1, 5], opened=True)
            self.assertEqual(self.dist(advisor.fam_pick(advisor.Ctx(s), b, [b[0]])), {1: 0.5, 2: 0.5})

    def test_uniform_over_every_glass_left(self):
        s = snap((10, 24), (30, 72), [1, 5, 9]); b = self.board([1, 5, 9])
        b[2]['drink_id'] = 160   # no favourite drink either
        self.assertEqual(self.dist(advisor.fam_pick(advisor.Ctx(s), b, [])), {0: 1 / 3, 1: 1 / 3, 2: 1 / 3})
        self.assertEqual(self.dist(advisor.fam_pick(advisor.Ctx(s), b, [b[0], b[2]])), {1: 1.0})


class Goals(unittest.TestCase):
    def test_kiss_goal_prefers_winning_with_pukey_kiss(self):
        # Femme needs 6: a plain pick can win, but the Goddess Fragment route wants the win to include Pukey Kiss
        s = snap((20, 24), (66, 72), [1, 5, 5], [(9, 1, -4)])
        s['goal'] = 'kiss'
        self.assertIn(9, advisor.advise(s)['best'].cards)

    def test_overkill_goal_avoids_plain_win(self):
        # a plain 9 wins (80/72), a blessed 9 (18) is an Overkill (89 >= 72 + 10)
        s = snap((5, 30), (71, 72), [1, 5, 9], [(4, 1, 2)])
        s['goal'] = 'overkill'
        b = advisor.advise(s)['best']
        self.assertIn(4, b.cards)



class Regressions(unittest.TestCase):
    def test_kiss_needs_brain_fog_too(self):
        # seen in game: under Brain Fog Pukey Kiss needed 28 at max 12 (12 - 4 + 20); at 9/12 it is not playable
        s = snap((9, 12), (56, 78), [5, 1, 5], [(9, 1, -4)], restriction={'RequiredAlcoholAddition': 20})
        s['req_soul'] = 0
        self.assertFalse(any(9 in l.cards for l in advisor.advise(s, depth=1)['all']))
        s['trick_restriction'] = {}
        self.assertTrue(any(9 in l.cards for l in advisor.advise(s, depth=1)['all']))

    def test_fragment_needs_a_kiss_in_the_showdown(self):
        # Level 3 needs the Goddess Fragment, granted when Femme is defeated by Pukey Kiss: a plain win is not enough
        s = snap((7, 10), (74, 78), [5, 5, 1], [(9, 1, -4)]); s['req_soul'] = 0
        # a plain win (take the 1, she drinks a 5) is worth less than the Kiss finish
        plain = next(l for l in advisor.advise(dict(s, goal='kiss'), depth=1)['all'] if 9 not in l.cards and l.p_win == 1.0)
        self.assertLess(plain.score, advisor.advise(dict(s, goal='kiss'), depth=1)['best'].score)
        b = advisor.advise(dict(s, goal='kiss'), depth=1)['best']
        self.assertIn(9, b.cards); self.assertEqual(b.p_win, 1.0)

    def test_kiss_earlier_in_the_showdown_counts(self):
        # the game checks the showdown's used-card list: after a Kiss this showdown, any win grants the fragment
        s = snap((7, 10), (74, 78), [5, 5, 1], [(2, 1, 2)]); s['req_soul'] = 0
        b0 = advisor.advise(dict(s, goal='kiss'), depth=1)['best']
        b1 = advisor.advise(dict(s, goal='kiss', kiss_done=True), depth=1)['best']
        self.assertGreater(b1.score, b0.score)

    def test_breakthrough_you_drink_nothing(self):
        # logs (4/4): after a smash Femme drinks one of the two left, you drink nothing and draw nothing
        s = snap((5, 24), (30, 72), [9, 9, -3], [(6, 1, 2)]); s['req_soul'] = 0
        bt = [l for l in advisor.advise(s, depth=1)['all'] if l.cards == [6]]
        self.assertTrue(bt)
        self.assertTrue(all(o[1] == 5 for l in bt for o in l.outs)); self.assertEqual(bt[0].gain, ())

    def test_liver_never_takes_a_glass_below_zero(self):
        s = snap((5, 24), (30, 72), [1, 5, 5]); s['player']['buffs'] = [dict(effect='OffsetAlcoholResult', value=-3)]
        ctx = advisor.Ctx(s)
        self.assertEqual(ctx.p_gain(dict(abv=1)), 0); self.assertEqual(ctx.p_gain(dict(abv=5)), 2)

    def test_soul_offset_skips_pukey_kiss(self):
        # seen in game: max 10, Blessed Soul -3 active, Kiss still needed 6 - at 3/10 it is not playable
        s = snap((3, 10), (73, 78), [5, 9, 5], [(9, 1, -4)]); s['req_soul'] = -3
        self.assertFalse(any(9 in l.cards for l in advisor.advise(s, depth=1)['all']))

    def test_soul_offset_lowers_requirements(self):
        s = snap((8, 30), (30, 72), [1, 5, 5], [(5, 1, 10)])
        s['req_soul'] = 0
        self.assertFalse(any(5 in l.cards for l in advisor.advise(s, depth=1)['all']))
        s['req_soul'] = -3
        self.assertTrue(any(5 in l.cards for l in advisor.advise(s, depth=1)['all']))

    def test_card_after_cool_off_must_still_be_playable(self):
        # at 2 intoxication, Cool Off drops you to 0 and Heaven or Hell (needs 2) can no longer be played after it
        s = snap((2, 16), (66, 78), [5, 1, 5], [(3, 1, 2), (8, 1, 2)])
        for l in advisor.advise(s)['alts'] + [advisor.advise(s)['best']]:
            if 3 in l.cards and 8 in l.cards:
                self.assertLess(l.cards.index(8), l.cards.index(3), l.steps)

    def test_coin_face_is_a_choice(self):
        # the face is the one showing when you press (WB_CoinFlip.IsCurrentFront): each face is its own line
        s = snap((2, 16), (66, 78), [5, 1, 5], [(8, 1, 2)])
        a = advisor.advise(s, depth=1)
        hoh = [l for l in a['all'] if 8 in l.cards]
        self.assertTrue(any('-> Water (press on Water)' in l.steps[0] for l in hoh))
        self.assertTrue(any('-> Hellspirytus (press on Hellspirytus)' in l.steps[0] for l in hoh))
        for l in hoh:
            self.assertFalse(l.est)
            self.assertAlmostEqual(sum(o[0] for o in l.outs), 1.0)

    def test_prefers_the_house_special_that_gives_a_card(self):
        # two 1s: Belphemead (60) gives Bell of Confusion at the next draw, Hellmouth gives nothing special
        if not (advisor.K or {}).get('cards'): self.skipTest('needs knowledge.json from the game')
        s = snap((12, 24), (60, 72), [1, 1, 5])
        s['glasses'][1]['drink_id'] = 60
        self.assertEqual(advisor.advise(s)['best'].take, 1)

    def test_coin_want_is_the_better_face(self):
        # 2/16 vs 66/78: Water on the middle lets you drink -3 while she takes a 5; that is the face to aim for
        s = snap((2, 16), (66, 78), [5, 1, 5], [(8, 1, 2)])
        b = advisor.advise(s)['best']
        self.assertIn(advisor.coin_want(b), ('Water', 'Hellspirytus'))

    def test_femmes_blessing_compares_intoxication_gains(self):
        # from the rule's code: your max drops by 10 unless your gain this turn is strictly bigger than hers
        s = snap((5, 24), (30, 72), [1, 5, 5], effects=[('PlayerMaxDownUnlessStronger', 0)])
        ctx = advisor.Ctx(s)
        g = lambda v: dict(abv=v, alc=v)
        (_, pc, pm, fc, won, lost), = advisor.resolve(ctx, [g(5)], [(1.0, [g(5)])])
        self.assertEqual(pm, 14)   # tie -> max down
        (_, pc, pm, fc, won, lost), = advisor.resolve(ctx, [g(5)], [(1.0, [g(1)])])
        self.assertEqual(pm, 24)   # you drank more -> safe

    def test_demons_liver_buff_counts(self):
        # the game reports Demon's Liver as BP_DrinkResultEffect_AddAlcohol with value -1: a 1 then adds nothing
        s = snap((0, 16), (55, 78), [1, 1, 5])
        s['player']['buffs'] = [{'effect': 'BP_DrinkResultEffect_AddAlcohol', 'value': -1, 'source': None}]
        ctx = advisor.Ctx(s)
        self.assertEqual(ctx.p_gain({'abv': 1}), 0)


if __name__ == '__main__':
    unittest.main()
