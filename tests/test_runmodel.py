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


class RouteModels(unittest.TestCase):
    def test_each_route_has_its_own_fit_and_cached_successors(self):
        import routes
        for route in routes.ENDINGS:
            p = progress(CurrentGameLevel=5 if route == 11 else 3)
            f = runmodel.forecast(p, route)
            self.assertIs(f, runmodel.forecast(p, route))
            self.assertIs(f.beta, runmodel.WEIGHTS[route])
            for result in ('win', 'draw', 'loss'):
                q = runmodel.after(p, route, result)
                q = dict(q, CurrentCoins=175, PersistentAlcoholMaxBonus=-5)
                self.assertAlmostEqual(f.value(result, 175, 2), runmodel.run_value(q, route))
        self.assertEqual(len(set(runmodel.WEIGHTS.values())), 12)

    def test_paintings_require_the_ordered_visits(self):
        p = progress()
        p = runmodel.after(p, 7, 'win', overkill=True)
        self.assertEqual(p['PaintingStage'], 1)
        p = runmodel.after(p, 7, 'loss')
        self.assertEqual(p['PaintingStage'], 2)
        self.assertEqual(runmodel.after(p, 7, 'win'), 1)
        self.assertEqual(runmodel.run_value(dict(p, AchievedEndingIDs=[7]), 7), 0)
        self.assertEqual(runmodel.painting_stage({'Search': {'spots': [{'id': 31}]}}), 2)

    def test_challenge_uses_round_and_ends_on_win_99(self):
        p = progress(CurrentGameLevel=5, CurrentLevelWinCount=98)
        f = runmodel.forecast(p)
        self.assertIs(f.beta, runmodel.WEIGHTS[11])
        self.assertEqual(f.value('win', 0), 1)
        self.assertNotEqual(runmodel.run_value(p), runmodel.run_value(dict(p, CurrentLevelWinCount=65)))
        self.assertEqual(runmodel.run_value(p), runmodel.run_value(p, 11))

    def test_long_challenge_does_not_time_out_after_40_turns(self):
        s = dict(snap((0, 40), (0, 387), [1, 1, 5]), game_level=5)
        g = game.Game(s)
        with patch.object(g, 'turn', side_effect=[None]*41 + ['win']):
            self.assertEqual(g.play(), 'win')

    def test_overlay_estimates_are_conditional_and_spoiler_free(self):
        self.assertEqual(runmodel.summary({}), '')
        p = progress(CurrentGameLevel=4, CurrentLevelWinCount=2, CurrentLP=0)
        self.assertIn('Run success ~', runmodel.summary(p))
        self.assertEqual(runmodel.summary(p, 9, {}), 'Route odds ~100% after win / 0% after loss')
        self.assertIn('Route success ~', runmodel.summary(p, 6))

    def test_priority_uses_a_pointer_sized_process_handle(self):
        import ctypes
        import playouts
        from unittest.mock import Mock
        dll = Mock()
        handle = ctypes.c_void_p(-1).value
        dll.kernel32.GetCurrentProcess.return_value = handle
        with patch.object(ctypes, 'windll', dll, create=True), patch.object(playouts.os, 'name', 'nt'):
            playouts._below_normal()
        self.assertIs(dll.kernel32.GetCurrentProcess.restype, ctypes.c_void_p)
        self.assertIs(dll.kernel32.SetPriorityClass.argtypes[0], ctypes.c_void_p)
        dll.kernel32.SetPriorityClass.assert_called_once_with(handle, 0x4000)
