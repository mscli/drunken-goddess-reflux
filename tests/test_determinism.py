"""Bit-for-bit determinism tests for playouts and the turn solver. Runs without the game."""
import hashlib, json, os, random, sys, unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import advisor, game, search, runmodel, routes
from test_advisor import snap
from test_search import PROG, needs_data

# Re-recorded after fast/full parity checks for all routes and Challenge.
# 1100 seeded playouts and 140 solver checks across both depths.
BASELINE_PLAYOUTS_SHA256 = '2ad775690c69d40f978233cae4a41570ec598848ba24fa27faef203ec2cafffe'
BASELINE_ADVISE_SHA256 = '19f7fe9d17a35d95b11f18c9ea658bad824aa19d0861d44d6ca373e1dd78791d'


def _playout_states():
    states = [
        snap((4, 24), (20, 72), [1, 5, 5], [(1, 1, 1), (2, 1, 2), (3, 1, 2), (4, 1, 10)]),
        snap((2, 10), (5, 78), [5, 5, 1], [(3, 1, 2), (5, 1, 10), (1, 1, 1)]),
        snap((11, 38), (3, 138), [5, 1, 5],
             [(3, 1, 2), (2, 1, 2), (8, 1, 2), (5, 1, 10), (6, 1, 2), (7, 1, 4)]),
        dict(snap((8, 18), (40, 78), [1, 5, 5], [(9, 1, -4), (2, 1, 2), (3, 1, 2), (4, 1, 10)]),
             goal='kiss'),
        dict(snap((6, 26), (30, 78), [3, 15, 3], [(1, 1, 1), (2, 1, 2), (5, 1, 10), (8, 1, 2)],
                  effects=[('MultiplyGlassAlcohol', 3.0), ('MultiplyCostCoin', 3.0)]),
             player=dict(cur=6, max=26, glasses_drunk=2,
                         buffs=[{'effect': 'OffsetAlcoholResult', 'value': -1, 'source': 'doping'}])),
        snap((16, 24), (55, 72), [1, 5, 9], [(3, 1, 2), (4, 1, 10), (6, 1, 2), (9, 1, -4)],
             effects=[('OverkillOnlyFinish', 0)], restriction={'TrickUseCoinCost': 100}),
    ]
    for s in states:
        s['hand_limit_total'] = 7
        s['ranks'] = {'1': 2, '2': 2, '3': 2, '4': 2, '5': 2, '6': 1, '7': 2, '8': 2, '9': 2}
    states.extend([
        dict(snap((2, 3), (20, 72), [1, 5, 5], [(3, 1, 2)]), goal='cool_off'),
        dict(snap((2, 6), (20, 72), [1, 5, 5], [(3, 1, 2)] * 2), goal='cool_off', req_soul=-3),
        dict(snap((1, 3), (20, 72), [1, 5, 5], [(3, 1, 2)]), goal='cool_off'),
        dict(snap((4, 5), (10, 72), [11] * 3), lives=0),
        dict(snap((4, 5), (10, 72), [11] * 3), lives=1),
    ])
    for route in routes.ENDINGS:
        level = 5 if route == 11 else 4 if route in (9, 10) else 3
        p = dict(PROG, CurrentGameLevel=level, CurrentLevelWinCount=98 if level == 5 else 1,
                 CurrentAlcoholMax=15, CurrentLP=2, CurrentCoins=300)
        state = snap((12, 15), (65, 72), [1, 5, 9], [(3, 1, 2), (2, 1, 2), (9, 1, -4)])
        states.append(dict(state, goal=routes.goal(route, p), route=route, game_level=level,
                           coins=300, _forecast=runmodel.forecast(p, route)))
    return states


def _advise_states():
    rng = random.Random(42)
    out = _playout_states()
    hands_pool = [
        [],
        [(1, 1, 1)],
        [(2, 1, 2), (3, 1, 2)],
        [(4, 1, 10), (5, 1, 10), (8, 1, 2)],
        [(1, 1, 1), (2, 1, 2), (3, 1, 2), (4, 1, 10), (5, 1, 10)],
        [(6, 1, 2), (7, 1, 4), (8, 1, 2), (9, 1, -4)],
        [(3, 1, 2), (3, 1, 2), (8, 1, 2), (4, 1, 10)],
        [(2, 1, 2), (5, 1, 10), (9, 1, -4), (1, 1, 1), (7, 1, 4)],
    ]
    effects_pool = [
        [],
        [('MultiplyGlassAlcohol', 2.0)],
        [('MultiplyGlassAlcohol', 3.0)],
        [('FamDrinkReducesAlcohol', 0)],
        [('OverkillOnlyFinish', 0)],
        [('PlayerMaxDownUnlessStronger', 10)],
    ]
    restr_pool = [
        {},
        {'RequiredAlcoholAddition': 20},
        {'TrickUseCoinCost': 100},
        {'bRequirePlayerAlcoholAtLeastBartender': True},
        {'RequiredAlcoholMultiplier': 1.5},
        {'bLockToFirstUsedSkillItemID': True},
    ]
    goals_pool = [None, 'kiss', 'overkill', 'lose']
    glasses_pool = [
        [1, 5, 5], [1, 1, 5], [5, 5, 5], [1, 1, 1], [-3, 5, 9], [1, 9, 5], [5, 1, 9]
    ]
    for i in range(48):
        pmax = rng.choice([10, 14, 20, 24, 30, 38])
        pcur = rng.randint(0, max(0, pmax - 1))
        fmax = rng.choice([48, 72, 78, 120])
        fcur = rng.randint(0, max(0, fmax - 1))
        gl = list(rng.choice(glasses_pool))
        hand = rng.choice(hands_pool)
        eff = rng.choice(effects_pool)
        restr = rng.choice(restr_pool)
        coins = rng.choice([0, 50, 250, 500, 999])
        s = snap((pcur, pmax), (fcur, fmax), gl, hand, effects=eff, coins=coins, restriction=restr)
        s['goal'] = rng.choice(goals_pool)
        s['req_soul'] = rng.choice([0, -2, -3])
        s['ranks'] = {'1': 2, '2': rng.randint(0, 3), '3': rng.randint(0, 3),
                      '4': rng.randint(0, 2), '5': rng.randint(0, 3), '6': rng.randint(0, 3),
                      '7': rng.randint(0, 2), '8': rng.randint(0, 3), '9': rng.randint(0, 2)}
        s['player']['glasses_drunk'] = rng.randint(0, 4)
        if i % 4 == 0:
            s['glasses'][1]['opened'] = True
        if i % 5 == 0:
            s['glasses'][0]['drink_id'] = 60
        if i % 7 == 0:
            s['glasses'][2]['drink_id'] = 160
        if i % 6 == 0:
            s['player']['buffs'] = [{'effect': 'OffsetAlcoholResult', 'value': rng.choice([-2, -1, 2])}]
        if i % 9 == 0:
            s['fam']['buffs'] = [{'effect': 'BP_DrinkResultEffect_AddAlcohol', 'value': 2}]
        out.append(s)
    return out


class Determinism(unittest.TestCase):
    def setUp(self):
        advisor.PLAYOUTS = False

    def test_seeded_playouts_bit_for_bit(self):
        needs_data(self)
        states = _playout_states()
        boards_list = [search.boards_for(s, s['_forecast'].p if s.get('_forecast') else PROG) for s in states]
        results = []
        for si, (s, boards) in enumerate(zip(states, boards_list)):
            for seed in range(50):
                prog = s['_forecast'].p if s.get('_forecast') else PROG
                g = game.Game(s, prog, rng=random.Random(si * 10000 + seed), boards=boards)
                r = g.play()
                results.append((
                    si, seed, r, g.turns, g.perm_lost, g.kiss_win,
                    g.s['player']['cur'], g.s['player']['max'], g.s['fam']['cur'],
                    g.s.get('coins', 0), g.cool_off_used, g.gauge, g.overflow
                ))
        digest = hashlib.sha256(json.dumps(results).encode()).hexdigest()
        self.assertEqual(digest, BASELINE_PLAYOUTS_SHA256)

    def test_advise_best_lines_bit_for_bit(self):
        needs_data(self)
        out = []
        for i, s in enumerate(_advise_states()):
            for depth in (1, 2):
                a = advisor._advise(dict(s), cool_off_used=i % 3, depth=depth)
                if a is None:
                    out.append((i, depth, None))
                else:
                    b = a['best']
                    out.append((
                        i, depth, b.steps, b.cards, b.take,
                        b.score, b.ev, b.p_win, b.p_bust,
                        a['n_lines'], [list(o) for o in b.outs], list(b.gain),
                        list(b.fam_counts),
                        b.perm_lost if hasattr(b, 'perm_lost') else None,
                        list(b.livers) if hasattr(b, 'livers') else None,
                        b.drank if hasattr(b, 'drank') else None,
                        b.bonus_chance if hasattr(b, 'bonus_chance') else None,
                    ))
        digest = hashlib.sha256(json.dumps(out).encode()).hexdigest()
        self.assertEqual(digest, BASELINE_ADVISE_SHA256)

    def test_fast_solver_matches_full_solver(self):
        for i, s in enumerate(_advise_states()):
            a1 = advisor._advise(dict(s), cool_off_used=i % 3, depth=1, fast=False)
            a2 = advisor._advise(dict(s), cool_off_used=i % 3, depth=1, fast=True)
            b1, b2 = a1['best'], a2['best']
            self.assertEqual(b1.score, b2.score)
            self.assertEqual(sorted(b1.cards), sorted(b2.cards))
            self.assertEqual(b1.outs, b2.outs)
            self.assertEqual(b1.gain, b2.gain)
            self.assertEqual(b1.fam_counts, b2.fam_counts)
            self.assertEqual(hasattr(b1, 'faces'), hasattr(b2, 'faces'))
            for j in range(len(b1.outs)):
                o1, o2 = advisor.outcome_line(b1, j), advisor.outcome_line(b2, j)
                self.assertEqual(sorted(o1.cards), sorted(o2.cards))
                self.assertEqual(o1.self_destruct, o2.self_destruct)
                self.assertEqual(o1.gain, o2.gain)
                self.assertEqual(o1.perm_lost, o2.perm_lost)
                self.assertEqual(o1.livers, o2.livers)
                self.assertEqual(o1.drank, o2.drank)
                self.assertEqual(o1.bonus_chance, o2.bonus_chance)
            s0 = dict(s, hand=[])
            sc1 = advisor._advise(s0, depth=1, fast=False)['best'].score
            sc2 = advisor.plain_board_score(advisor.Ctx(s0), s0['glasses'])
            self.assertEqual(sc1, sc2)


if __name__ == '__main__':
    unittest.main()
