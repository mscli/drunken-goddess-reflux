"""Overlay lifecycle, hot-reload pool recycling, end-to-end latency, and passive-window checks.
Runs entirely offline against recorded game-state snapshots (never launches the game or Tk)."""
import json
import os
import sys
import time
import types
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import advisor
import mem
import overlay
import playouts
import state as state_mod
from test_search import PROG, needs_data

FIX_SNAPS = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fixtures', 'overlay_snaps.json')
PROG_LIVE = dict(PROG, OwnedKeyItemIDs=['KEY_GODDESS_FRAGMENT'], Reroll={'cost': 0, 'count': 0})


class FakeProc:
    def __init__(self, pid, alive_flag):
        self.pid = pid
        self._alive = alive_flag
        self.closed = False

    def alive(self):
        return self._alive[0] and not self.closed

    def close(self):
        self.closed = True


class FakeReader:
    def __init__(self, pid, alive_flag):
        self.u = types.SimpleNamespace(p=FakeProc(pid, alive_flag))


class FakeState:
    def __init__(self, pid, alive_flag):
        self.p = FakeProc(pid, alive_flag)


class GameLinkTests(unittest.TestCase):
    def test_starts_without_game_and_attaches_when_launched(self):
        now = [0.0]
        pid_box = [None]
        alive = [False]
        resets = []

        link = overlay.GameLink(
            reader_cls=lambda: FakeReader(pid_box[0], alive),
            state_cls=lambda: FakeState(pid_box[0], alive),
            find_pid_fn=lambda: pid_box[0],
            retry_interval=1.0,
            clock=lambda: now[0],
            logger=lambda _: None,
            on_reset=lambda: resets.append('reset'),
        )
        # Game absent at startup: never raises, waits cleanly
        self.assertFalse(link.ensure())
        self.assertFalse(link.attached())
        # Retry is rate-limited inside retry_interval
        pid_box[0], alive[0] = 1001, True
        now[0] = 0.5
        self.assertFalse(link.ensure())
        # Once retry interval elapses, attaches automatically
        now[0] = 1.1
        self.assertTrue(link.ensure())
        self.assertTrue(link.attached())
        self.assertEqual(link.pid, 1001)
        self.assertEqual(len(resets), 1)

    def test_game_close_and_reopen_reattaches_to_new_pid(self):
        now = [0.0]
        pid_box = [2001]
        alive = [True]
        resets = []

        link = overlay.GameLink(
            reader_cls=lambda: FakeReader(pid_box[0], alive),
            state_cls=lambda: FakeState(pid_box[0], alive),
            find_pid_fn=lambda: pid_box[0],
            retry_interval=1.0,
            clock=lambda: now[0],
            logger=lambda _: None,
            on_reset=lambda: resets.append('reset'),
        )
        self.assertTrue(link.ensure())
        old_rd, old_st = link.rd, link.st
        # Game closes
        alive[0] = False
        pid_box[0] = None
        now[0] = 5.0
        self.assertFalse(link.ensure())
        self.assertFalse(link.attached())
        self.assertTrue(old_rd.u.p.closed)
        self.assertTrue(old_st.p.closed)
        # Game reopens with a new PID
        pid_box[0], alive[0] = 2002, True
        now[0] = 6.5
        self.assertTrue(link.ensure())
        self.assertEqual(link.pid, 2002)
        self.assertGreaterEqual(len(resets), 3)

    def test_hot_reload_rebind_when_game_closed_never_stays_dead(self):
        # Regression for the bug where hot_reload calling State() while game is closed left the overlay dead
        now = [0.0]
        pid_box = [3001]
        alive = [True]

        def state_factory():
            if not pid_box[0]:
                raise RuntimeError('game not running')
            return FakeState(pid_box[0], alive)

        link = overlay.GameLink(
            reader_cls=lambda: FakeReader(pid_box[0], alive),
            state_cls=state_factory,
            find_pid_fn=lambda: pid_box[0],
            retry_interval=1.0,
            clock=lambda: now[0],
            logger=lambda _: None,
        )
        self.assertTrue(link.ensure())
        # Game closes just before hot_reload calls rebind()
        alive[0] = False
        pid_box[0] = None
        self.assertFalse(link.rebind(state_factory))
        self.assertFalse(link.attached())
        # Later the game starts again: next ensure() reattaches immediately
        pid_box[0], alive[0] = 3002, True
        now[0] = 2.0
        self.assertTrue(link.ensure())
        self.assertEqual(link.pid, 3002)

    def test_mid_startup_attach_failure_closes_partial_handle_and_retries(self):
        now = [0.0]
        alive = [True]
        created = []
        fail_state = [True]

        def mk_reader():
            r = FakeReader(4001, alive)
            created.append(r)
            return r

        def mk_state():
            if fail_state[0]:
                raise RuntimeError('module not found')
            return FakeState(4001, alive)

        link = overlay.GameLink(
            reader_cls=mk_reader,
            state_cls=mk_state,
            find_pid_fn=lambda: 4001,
            retry_interval=1.0,
            clock=lambda: now[0],
            logger=lambda _: None,
        )
        self.assertFalse(link.ensure())
        self.assertTrue(created[0].u.p.closed)
        fail_state[0] = False
        now[0] = 1.5
        self.assertTrue(link.ensure())
        self.assertTrue(link.attached())


class ReloadAndPoolTests(unittest.TestCase):
    def test_reload_lists_include_playouts_and_endgame(self):
        self.assertIn('playouts', overlay.RELOADABLE)
        self.assertIn('endgame', overlay.RELOADABLE)
        self.assertIn('playouts', overlay.WORKER_MODULES)
        self.assertIn('endgame', overlay.WORKER_MODULES)
        self.assertIn('playouts', advisor.PLANNER_MODULES)
        self.assertIn('endgame', advisor.PLANNER_MODULES)

    def test_reload_lists_include_the_run_model_modules(self):
        # game imports modes, search imports runmodel (which imports routes): workers must reload them too
        for m in ('modes', 'routes', 'runmodel'):
            self.assertIn(m, overlay.RELOADABLE)
            self.assertIn(m, overlay.WORKER_MODULES)
            self.assertIn(m, advisor.PLANNER_MODULES)
        order = overlay.RELOADABLE
        self.assertLess(order.index('modes'), order.index('runmodel'))
        self.assertLess(order.index('routes'), order.index('runmodel'))
        self.assertLess(order.index('runmodel'), order.index('search'))

    def test_reload_modules_recycles_worker_pool_before_reload(self):
        events = []
        fake_pl = types.ModuleType('playouts')
        fake_pl.shutdown = lambda wait=False: events.append(('shutdown', wait))
        fake_pl.warmup = lambda: events.append(('warmup',))
        fake_eg = types.ModuleType('endgame')

        def fake_reload(mod):
            events.append(('reload', mod.__name__))
            return mod

        with patch.dict(sys.modules, {'playouts': fake_pl, 'endgame': fake_eg}), \
             patch.object(overlay.importlib, 'reload', side_effect=fake_reload):
            reloaded = overlay.reload_modules(['endgame'], names=('playouts', 'endgame'), warmup_pool=True)
        self.assertEqual(reloaded, ['playouts', 'endgame'])
        self.assertEqual(events[0], ('shutdown', False))
        self.assertEqual(events[-1], ('warmup',))
        self.assertLess(events.index(('shutdown', False)), events.index(('reload', 'playouts')))

    def test_advisor_fresh_recycles_pool_when_endgame_or_playouts_changes(self):
        events = []
        fake_pl = types.ModuleType('playouts')
        fake_pl.shutdown = lambda wait=False: events.append('shutdown')
        fake_pl.warmup = lambda: events.append('warmup')
        fake_eg = types.ModuleType('endgame')
        mtimes = {'endgame': 100.0, 'playouts': 200.0}

        def fake_getmtime(path):
            name = os.path.splitext(os.path.basename(path))[0]
            return mtimes[name]

        old_mtimes = dict(advisor._MTIMES)
        try:
            advisor._MTIMES.clear()
            with patch.dict(sys.modules, {'playouts': fake_pl, 'endgame': fake_eg}), \
                 patch('os.path.getmtime', side_effect=fake_getmtime), \
                 patch('importlib.reload', side_effect=lambda m: (events.append(('reload', m.__name__)), m)[1]):
                # First call seeds mtimes without reloading
                self.assertFalse(advisor._fresh(('playouts', 'endgame')))
                self.assertEqual(events, [])
                # Touch endgame.py: pool must shut down, endgame reloads, pool re-warms
                mtimes['endgame'] = 101.0
                self.assertTrue(advisor._fresh(('playouts', 'endgame')))
                self.assertEqual(events, ['shutdown', ('reload', 'endgame'), 'warmup'])
        finally:
            advisor._MTIMES.clear()
            advisor._MTIMES.update(old_mtimes)

    def test_playouts_shutdown_clears_pool_and_bumps_generation(self):
        fake_pool = MagicMock()
        old_pool, old_cap, old_start, old_gen = playouts._pool, playouts._capacity, playouts._starting, playouts._generation
        try:
            playouts._pool = fake_pool
            playouts._capacity = 4
            playouts._starting = True
            playouts.shutdown(wait=False)
            self.assertIsNone(playouts._pool)
            self.assertEqual(playouts._capacity, 0)
            self.assertFalse(playouts._starting)
            self.assertGreater(playouts._generation, old_gen)
            fake_pool.shutdown.assert_called_once_with(wait=False, cancel_futures=True)
        finally:
            playouts._pool, playouts._capacity, playouts._starting, playouts._generation = old_pool, old_cap, old_start, old_gen


class ReplayLatencyTests(unittest.TestCase):
    def setUp(self):
        needs_data(self)

    def test_recorded_snapshots_emit_fast_first_line_under_500ms(self):
        with open(FIX_SNAPS, encoding='utf-8') as f:
            fixtures = json.load(f)
        self.assertGreaterEqual(len(fixtures), 5)
        old_playouts = advisor.PLAYOUTS
        try:
            advisor.PLAYOUTS = True
            for item in fixtures:
                label = item['label']
                snap = dict(item['snap'])
                snap['fam_effects'] = [tuple(e) for e in snap.get('fam_effects') or []]
                stages = []
                t0 = time.perf_counter()

                def on_update(adv, lines, stage):
                    stages.append((stage, time.perf_counter() - t0, list(lines)))

                adv, lines, _ = overlay.compute_advice(snap, PROG_LIVE, on_update=on_update)
                total = time.perf_counter() - t0
                self.assertTrue(stages, label)
                first_stage, first_t, first_lines = stages[0]
                self.assertLess(first_t, 0.5, f'{label}: first useful line took {first_t:.3f}s')
                self.assertLess(total, 5.0, f'{label}: final advice took {total:.3f}s')
                if label.startswith('pick:'):
                    self.assertEqual(first_stage, 'fast', label)
                    self.assertEqual(stages[-1][0], 'final', label)
                    self.assertTrue(any('>' in l for l in first_lines), label)
                    self.assertIsNotNone(adv, label)
                elif label == 'discard:over_lim':
                    self.assertEqual(first_stage, 'fast', label)
                    self.assertTrue(any('Discard' in l for l in first_lines), label)
                elif label == 'offer:fam_rule':
                    self.assertEqual(first_stage, 'fast', label)
                    self.assertTrue(any('Femme offers' in l for l in first_lines), label)
                    self.assertTrue(any('Femme offers' in l for l in lines), label)
                elif label == 'shelf:lock_or_chg':
                    self.assertEqual(first_stage, 'fast', label)   # the Change verdict takes ~0.7 s of playouts
                    self.assertEqual(stages[-1][0], 'final', label)
                    self.assertTrue(any('Lock In' in l or 'Change' in l for l in lines), label)
        finally:
            advisor.PLAYOUTS = old_playouts

    def test_unsettled_board_does_not_emit_premature_pick_advice(self):
        with open(FIX_SNAPS, encoding='utf-8') as f:
            snap = dict(next(x['snap'] for x in json.load(f) if x['label'] == 'pick:first_tight'))
        snap['fam_effects'] = [tuple(e) for e in snap.get('fam_effects') or []]
        snap['board_settled'] = False
        adv, lines, _ = overlay.compute_advice(snap, PROG_LIVE)
        self.assertIsNone(adv)


class PassiveWindowAndCoinTests(unittest.TestCase):
    def test_mem_find_pid_uses_win32_snapshot_without_subprocess(self):
        self.assertFalse(hasattr(mem, 'subprocess'))
        self.assertIsNone(mem.find_pid('__nonexistent_dgr_test_process__.exe'))

    def test_playouts_prefers_pythonw_on_windows(self):
        if os.name != 'nt':
            self.skipTest('Windows-only')
        exe = playouts._worker_executable()
        pw = os.path.join(os.path.dirname(sys.executable), 'pythonw.exe')
        if os.path.exists(pw):
            self.assertEqual(os.path.basename(exe).lower(), 'pythonw.exe')

    def test_overlay_window_flags_are_passive_and_no_focus_or_input_calls(self):
        # WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        self.assertEqual(overlay.WS_EX_OVERLAY, 0x80000 | 0x20 | 0x80 | 0x08000000)
        self.assertEqual(overlay.SW_SHOWNOACTIVATE, 4)
        src_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'overlay.py')
        with open(src_path, encoding='utf-8') as f:
            src = f.read()
        for forbidden in ('focus_force', 'focus_set', 'grab_set', 'SetForegroundWindow',
                          'SendInput', 'mouse_event', 'keybd_event'):
            self.assertNotIn(forbidden, src)

    def test_coin_press_refresh_is_sub_millisecond(self):
        t0 = time.perf_counter()
        for f in range(1000):
            state_mod.coin_press_now(f % state_mod.COIN_FRAMES, 0.005, 'Water', 60.0)
        elapsed = time.perf_counter() - t0
        self.assertLess(elapsed, 0.015)   # 1000 evaluations faster than a single 15 ms coin tick


if __name__ == '__main__':
    unittest.main()
