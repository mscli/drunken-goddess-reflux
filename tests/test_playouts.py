"""Chance-node accounting and Windows spawn regression tests."""
import multiprocessing
import os
import random
import time
import unittest
from concurrent.futures import ProcessPoolExecutor
from unittest.mock import patch

import advisor
import game
import mcts
import playouts
from test_advisor import snap
from test_search import PROG, needs_data


def shelf(v):
    return [dict(alc=v, drink_id=10, mult=1, loc=(x, 0, 0)) for x in (-26, 0, 26)]


class Chance(unittest.TestCase):
    def test_exact_mass_including_rare_sets_across_full_block(self):
        dist = playouts.Shelves([(.01, shelf(9)), (.44, shelf(1)), (.55, shelf(5))])
        for seed in range(3):
            mass = {1: 0, 5: 0, 9: 0}
            for i in range(4, 8):
                branches = dist.branches(seed, i)
                self.assertAlmostEqual(sum(w for w, b in branches), 1)
                for w, b in branches: mass[b[0]['alc']] += w / 4
            for v, p in ((1, .44), (5, .55), (9, .01)):
                self.assertAlmostEqual(mass[v], p)

    def test_partial_block_spreads_samples_across_probability_mass(self):
        dist = playouts.Shelves([(1 / 16, shelf(v)) for v in range(16)])
        for draw in range(3):
            hits = [dist.branches(42, i, draw)[0][1][0]['alc'] for i in range(4, 8)]
            self.assertEqual(sorted(v // 4 for v in hits), list(range(4)))

    def test_change_uses_fresh_offer_and_charges_only_accepted_bonus(self):
        s = snap((2, 30), (10, 78), [1, 5, 5])
        g = playouts._Game(s, rng=random.Random(1), boards=[(1, shelf(5))])
        g.turns, g.draw = 1, -game.BAR_SAMPLES - 1
        g.seed, g.index = 7, 0
        g.first = shelf(1)
        g.chance = playouts.Shelves(g.boards)
        g.board_score = lambda b: b[0]['alc']
        g.choose_board()
        self.assertEqual(g.draw, 1)
        self.assertEqual(g.s['coins'], s['coins'] + 30)
        self.assertEqual([x['alc'] for x in g.s['glasses']], [5] * 3)

    def test_set_restriction_from_new_offer_not_old_board(self):
        needs_data(self)
        s = snap((2, 30), (10, 78), [1, 5, 5])
        s['rule_gauge'] = 2
        l = advisor._advise(s, depth=1)['best']
        d = playouts.Decision(s, PROG, 7, True)
        with patch.object(game.Game, 'random_rule', return_value=[('Armageddon', 0)]), \
             patch.object(game.Game, 'play', return_value='win'):
            d.sample(mcts._forced(l, l.outs[0], 0), 0, float('inf'))
        boards, _ = next(iter(d.decks.values()))
        self.assertEqual({g['alc'] for p, b in boards for g in b}, {-3, 9})


class Workers(unittest.TestCase):
    def setUp(self):
        needs_data(self)
        self.s = snap((4, 25), (65, 78), [1, 5, 5], [(2, 1, 2)])

    def run_search(self, workers):
        a, rows = mcts.best_move(self.s, PROG, seed=13, n_max=8, workers=workers, budget=30)
        return a['best'].steps, [(w, v) for l, w, v in rows], a['search']['playouts'], a['search']['workers']

    def test_worker_limit_reserves_a_cpu(self):
        cpu = 'process_cpu_count' if hasattr(os, 'process_cpu_count') else 'cpu_count'
        with patch.object(os, cpu, return_value=8), patch.dict(os.environ, DGR_WORKERS='16'):
            self.assertEqual(playouts.worker_count(), 7)

    def test_duplicate_outcomes_use_total_probability(self):
        a = advisor._advise(self.s, depth=1)
        line = next(l for l in a['all'] if not l.cards and l.take == 0)
        line.outs = [(.25,) + tuple(line.outs[0][1:])] * 4
        line.fam_counts = (1,) * 4
        b, _ = mcts.best_move(self.s, PROG, a=dict(a, all=[line], best=line),
                              workers=1, stratify=False, n0=8, n_max=8)
        self.assertEqual(b['search']['states'], 1)
        self.assertEqual(b['search']['playouts'], 8)

    def test_spawn_reuses_pool_and_preserves_sample_order(self):
        local = self.run_search(1)
        with ProcessPoolExecutor(2, mp_context=multiprocessing.get_context('spawn')) as pool, \
             patch.object(playouts, '_pool', pool), patch.object(playouts, '_disabled', False), \
             patch.object(playouts, 'worker_count', return_value=2), patch.object(playouts, 'warmup'):
            for _ in range(2):
                result = self.run_search(2)
                self.assertEqual(result[-1], 2)
                # same move and sample count; values may differ in a tie: string hashing is randomized per process,
                # so the simulated player can break an exact tie between equal lines differently in a worker
                self.assertEqual((result[0], result[2]), (local[0], local[2]))
                for (w1, v1), (w2, v2) in zip(result[1], local[1]):
                    self.assertAlmostEqual(w1, w2, delta=0.02); self.assertAlmostEqual(v1, v2, delta=0.02)

    def test_broken_pool_replays_locally(self):
        local = self.run_search(1)
        with patch.object(playouts, '_pool') as pool, patch.object(playouts, '_disabled', False), \
             patch.object(playouts, 'worker_count', return_value=2), patch.object(playouts, 'warmup'):
            pool.submit.side_effect = RuntimeError('unavailable')
            self.assertEqual(self.run_search(2), local)
            pool.submit.assert_called_once()

    def test_expired_budget_submits_no_work(self):
        runner = playouts.Runner(self.s, PROG, 1, True, 1, time.perf_counter() - 1)
        self.assertEqual(list(runner.run([(None, 0)])), [])
