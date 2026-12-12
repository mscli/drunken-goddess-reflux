"""Run probability, progression and optimized solver checks."""
import random
import unittest
from unittest.mock import patch

import advisor
import game
import runmodel
import search
from test_advisor import snap


def progress(**kw):
    p = dict(CurrentGameLevel=3, CurrentLevelWinCount=1, CurrentAlcoholMax=20,
             CurrentCoins=200, CurrentLP=2, PersistentAlcoholMaxBonus=-3,
             CurrentPlayerLevel=6, OwnedKeyItemIDs=[], SkillItemRanks={'2': 1})
    return dict(p, **kw)


class ForecastTests(unittest.TestCase):
    def test_resources_are_monotone(self):
        for level in range(1, 6):
            p = progress(CurrentGameLevel=level)
            for attr, values in [('CurrentLP', range(4)), ('PersistentAlcoholMaxBonus', range(-15, 20)),
                                 ('CurrentCoins', range(0, 1000, 25))]:
                v = [search.run_value(dict(p, **{attr: i})) for i in values]
                self.assertEqual(v, sorted(v))
                self.assertTrue(0 <= v[0] < v[-1] <= 1)

    def test_run_end_and_retry(self):
        p = progress(CurrentGameLevel=4, CurrentLevelWinCount=2)
        f = runmodel.forecast(p)
        self.assertEqual(f.value('win', 0, 3), 1)
        self.assertEqual(search.max_point_value(p), 0)
        self.assertAlmostEqual(f.value('loss', 200), search.run_value(dict(p, CurrentLP=1)))
        self.assertAlmostEqual(f.value('draw', 200), search.run_value(p))
        self.assertEqual(runmodel.forecast(progress(CurrentLP=0)).value('loss', 200), 0)
        self.assertEqual(runmodel.forecast(progress(CurrentLP=0), 1).value('loss', 200), 1)

    def test_terminal_values_match_projected_progress(self):
        p = progress()
        f = runmodel.forecast(p)
        for result in ('win', 'draw', 'loss'):
            q = runmodel.after(p, None, result)
            q.update(CurrentCoins=150, PersistentAlcoholMaxBonus=-6)
            self.assertAlmostEqual(f.value(result, 150, 3), search.run_value(q))
        self.assertAlmostEqual(f.value('loss', 200, trip=.5), .5 * f.value('loss', 200))
        self.assertGreater(f.value('win', 200), f.value('win', 150))
        self.assertGreater(f.value('win', 150), f.value('win', 150, 3))
        self.assertGreater(runmodel.coin_backend(50, p), runmodel.coin_backend(500, p))

    def test_routes(self):
        p = progress(CurrentLevelWinCount=2)
        self.assertEqual(runmodel.after(p, None, 'win', kiss=True)['CurrentGameLevel'], 4)
        self.assertEqual(runmodel.after(p, None, 'win')['CurrentGameLevel'], 3)
        self.assertEqual(runmodel.after(p, 3, 'win'), 1)
        self.assertEqual(runmodel.after(p, 6, 'self_destruct'), 1)
        self.assertEqual(runmodel.after(p, 1, 'self_destruct'), 0)
        q = progress(OneNightCount=2)
        self.assertEqual(runmodel.after(q, 2, 'win', overkill=True), 1)
        f = runmodel.forecast(q, 5)
        self.assertGreater(f.value('loss', 100, trip=.5), f.value('loss', 100))
        self.assertEqual(p['OwnedKeyItemIDs'], [])

    def test_fast_slow_and_simulator_agree(self):
        rng = random.Random(98)
        for i in range(100):
            p = progress(CurrentLP=i % 3)
            s = snap((rng.randrange(17), 17), (rng.randrange(72), 72),
                     rng.choices([1, 5, 11], k=3), [(3, 1, 2), (2, 1, 2), (9, 1, -4)])
            with patch.object(advisor, 'PROGRESS', p):
                a, b = [advisor._advise(s, depth=1, fast=x)['best'] for x in (False, True)]
                self.assertEqual((a.score, a.outs, a.cards), (b.score, b.outs, b.cards))
                g = game.Game(s, p, rng=rng)
                res = g.apply(a)
                if res:
                    v = search.playout_value(g, res)
                    self.assertTrue(0 <= v <= 1)
                    self.assertEqual(v, search.playout_value(g, res))
