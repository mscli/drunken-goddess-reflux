"""Next-shelf chance nodes and spawn-safe batches of seeded showdown playouts."""
import atexit
import bisect
import multiprocessing as mp
import os
import random
import sys
import threading
import time
from collections import deque
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
from itertools import accumulate, islice

import advisor
import game
import knowledge
import planner
import search
import sim


@lru_cache(maxsize=128)
def _permutation(seed, size, draw):
    # Independent permutations for successive offers. Using the same order for
    # rerolls would make a Change after a poor shelf produce another poor shelf.
    order = list(range(size))
    random.Random(f'{seed}/{size}/{draw}').shuffle(order)
    return order


class Shelves:
    """All possible sets and their probability intervals, conditional on the active rule."""
    def __init__(self, boards):
        self.boards = sorted(((p, b) for p, b in boards if p > 0),
                             key=lambda pair: sum(g['alc'] for g in pair[1]))
        self.cdf = list(accumulate(p for p, b in self.boards))
        self.cdf[-1] = 1.0

    def branches(self, seed, i, draw=0):
        """Samples 1, 2..3, 4..7, ... each cover the entire CDF in random order.
        For small budgets use one conditional draw within each equal-mass stratum.
        Once a block can cover every set, integrate boundary crossings exactly:
        each set's total weight across the block is its probability times block size.
        A random permutation makes even a deadline-truncated prefix unbiased.
        """
        size = 1 << (max(1, i).bit_length() - 1)
        slot = _permutation(seed, size, draw)[max(0, i - size)]
        if draw or size < len(self.boards):
            jitter = random.Random(f'{seed}/{i}/{draw}').random()
            j = bisect.bisect_right(self.cdf, (slot + jitter) / size)
            return [(1.0, self.boards[j][1])]
        lo, hi = slot / size, (slot + 1) / size
        j = bisect.bisect_right(self.cdf, lo)
        parts = []
        while lo < hi:
            end = min(hi, self.cdf[j])
            if end > lo: parts.append(((end - lo) * size, self.boards[j][1]))
            lo, j = end, j + 1
        return parts


class _Game(game.Game):
    """Keep the simulator's Lock In decision, paid Changes, shuffling and bonuses."""
    def new_board(self):
        if self.turns != 1 or self.chance is None:
            return super().new_board()
        self.draw += 1
        if self.draw < 0:  # pilot boards used only to estimate the Change threshold
            return super().new_board()
        board = self.first if self.draw == 0 else self.chance.branches(self.seed, self.index, self.draw)[0][1]
        boards = self.boards
        self.boards = [(1.0, board)]
        try:
            return super().new_board()
        finally:
            self.boards = boards

    def turn(self):
        if time.perf_counter() >= self.deadline: raise TimeoutError
        return super().turn()


class Decision:
    def __init__(self, base, prog, seed, stratify):
        self.base, self.prog, self.seed, self.stratify = base, prog, seed, stratify
        self.decks = {}

    def sample(self, line, i, deadline):
        def start():
            g = _Game(self.base, self.prog, rng=random.Random(self.seed * 100003 + i))
            g.apply(line)  # forced nonterminal outcome, including draws and the next rule
            g.deadline = deadline
            g.board_limits = sim.drink_modifier(g.s)
            key = repr(g.board_limits)
            if key not in self.decks:
                boards = planner.board_odds(g.s, g.prog, advisor.K)
                self.decks[key] = boards, Shelves(boards)
            g.boards, chance = self.decks[key]
            g.chance = chance if self.stratify else None
            g.draw, g.seed, g.index = -game.BAR_SAMPLES - 1, self.seed, i
            return g

        g = start()
        parts = g.chance.branches(self.seed, i) if g.chance else [(1, None)]
        value = wins = 0.0
        for j, (weight, board) in enumerate(parts):
            if j: g = start()
            g.first = board
            result = g.play()
            value += weight * search.playout_value(g, result)
            wins += weight * search.goal_hit(g, result)
        return value, wins, len(parts)


# Keep the worker entry point and pool outside mcts, which the overlay hot-reloads.
_local = threading.local()


def _batch(token, args, jobs, deadline):
    if getattr(_local, 'token', None) != token:
        if mp.parent_process():
            # The overlay refreshes game data while this process stays alive.
            try:
                stamp = os.stat(knowledge.PATH).st_mtime_ns
                if stamp != getattr(_local, 'stamp', None):
                    data = advisor._load_knowledge()
                    if data:
                        advisor.K = data
                        _local.stamp = stamp
            except OSError:
                pass
            advisor.PROGRESS = args[1]   # soul offsets, goal and endings seen come from the live progress
        _local.decision = Decision(*args)
        _local.token = token
    result = []
    for line, i in jobs:
        try:
            result.append(_local.decision.sample(line, i, deadline))
        except TimeoutError:
            break
    return result


_pool = None
_capacity = 0
_lock = threading.Lock()
_starting = False
_disabled = False
_generation = 0


def _worker_executable():
    """Prefer pythonw.exe on Windows so spawned workers never create or flash a console window."""
    exe = sys.executable
    if os.name == 'nt' and os.path.basename(exe).lower() == 'python.exe':
        pw = os.path.join(os.path.dirname(exe), 'pythonw.exe')
        if os.path.exists(pw):
            return pw
    return exe


def worker_count():
    """the owner plays while the overlay thinks: by default use at most half the logical CPUs (DGR_WORKERS overrides)"""
    available = getattr(os, 'process_cpu_count', os.cpu_count)() or 1
    try:
        return max(1, min(61, available - 1, int(os.environ.get('DGR_WORKERS', max(1, available // 2)))))
    except ValueError:
        return 1


def _below_normal():
    """workers run below normal priority, so the game always gets the CPU first"""
    if os.name != 'nt': return
    try:
        import ctypes
        k = ctypes.windll.kernel32
        k.GetCurrentProcess.restype = ctypes.c_void_p
        k.SetPriorityClass.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
        k.SetPriorityClass(k.GetCurrentProcess(), 0x4000)   # BELOW_NORMAL_PRIORITY_CLASS
    except Exception:
        pass


def _warm():
    _below_normal()
    return True


def _start(count, gen):
    global _pool, _capacity, _disabled, _starting
    pool = None
    try:
        ctx = mp.get_context('spawn')
        if os.name == 'nt':
            ctx.set_executable(_worker_executable())   # pythonw: no console window
        pool = ProcessPoolExecutor(count, mp_context=ctx, initializer=_below_normal)
        for f in [pool.submit(_warm) for _ in range(count)]: f.result()
        with _lock:
            if gen != _generation:
                stale, pool = pool, None
            else:
                _capacity, _pool = count, pool
                stale = None
        if stale is not None:
            stale.shutdown(wait=False, cancel_futures=True)
    except Exception:
        with _lock:
            if gen == _generation:
                _disabled = True
                _starting = False
        if pool: pool.shutdown(wait=False, cancel_futures=True)


def shutdown(wait=False):
    """Shut down the persistent worker pool (used on exit and before hot-reloading worker code)."""
    global _pool, _capacity, _starting, _generation
    with _lock:
        pool = _pool
        _pool = None
        _capacity = 0
        _starting = False
        _generation += 1
    if pool is not None:
        try:
            pool.shutdown(wait=wait, cancel_futures=True)
        except Exception:
            pass


def restart(workers=None):
    """Recycle the worker pool so spawned workers import updated modules."""
    shutdown(wait=False)
    warmup(workers=workers)


def warmup(workers=None):
    """Never make the overlay wait for process creation. Cold searches run locally."""
    global _starting
    count = min(workers or worker_count(), worker_count())
    if count <= 1 or mp.parent_process() or _disabled or not getattr(sys.modules['__main__'], '__file__', None):
        return
    with _lock:
        if not _starting:
            _starting = True
            gen = _generation
            try:
                threading.Thread(target=_start, args=(count, gen), daemon=True).start()
            except RuntimeError:
                _starting = False


atexit.register(shutdown)


class Runner:
    """Bound the queue and commit results in sample order regardless of scheduling."""
    def __init__(self, base, prog, seed, stratify, workers, deadline):
        self.args = (base, prog, seed, stratify)
        self.token = time.monotonic_ns()
        self.deadline = deadline
        if workers != 1: warmup(workers)
        count = min(workers or worker_count(), worker_count(), _capacity or worker_count())
        self.pool = _pool if count > 1 and not _disabled else None
        self.count = count if self.pool else 1

    def run(self, jobs):
        global _disabled
        pending = deque()
        jobs = iter(jobs)
        try:
            while time.perf_counter() < self.deadline:
                while len(pending) < (2 if self.count == _capacity else 1) * self.count:
                    batch = list(islice(jobs, 2 if self.pool else 1))
                    if not batch: break
                    args = self.token, self.args, [(nd.line, i) for nd, i in batch], self.deadline
                    try:
                        future = self.pool.submit(_batch, *args) if self.pool else None
                    except Exception:
                        self.pool, self.count, _disabled = None, 1, True
                        future = None
                    pending.append((batch, args, future))
                if not pending: return
                batch, args, future = pending.popleft()
                if future is not None:
                    try:
                        results = future.result(timeout=max(0, self.deadline - time.perf_counter()))
                    except TimeoutError:
                        future.cancel()
                        return
                    except Exception:
                        self.pool, self.count, _disabled = None, 1, True
                        results = _batch(*args)
                else:
                    results = _batch(*args)
                for (nd, i), result in zip(batch, results):
                    yield nd, result
                if len(results) != len(batch): return
        finally:
            for _, _, f in pending:
                if f: f.cancel()
