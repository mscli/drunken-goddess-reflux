"""Move choice by whole-showdown playouts: every candidate move for this turn is followed by many simulated
showdowns (game.Game) played to the end, with the same random numbers for every move so the comparison is fair.
A move's value is how often the showdown is won, minus the run-long cost of any max it gives up."""
import random, time
import advisor, game, knowledge, planner

LOSS, DRAW, WIN = 0.0, 0.35, 1.0
MAX_POINT = 0.02     # one point of permanent max, in showdown-win units (est.)


def boards_for(s, prog):
    return [(p, [dict(g) for g in b]) for p, b in planner.board_odds(s, prog or {}, knowledge.load(), 1)]


def playout_value(g, res):
    v = {'win': WIN, 'draw': DRAW, 'loss': LOSS}[res]
    return v - MAX_POINT * g.perm_lost


def best_move(s, prog, cool_off_used=0, n=40, k=6, budget=3.0, seed=7):
    """returns (advise() result with 'best' replaced by the playout winner, [(line, win%, value)])"""
    a = advisor._advise(dict(s), cool_off_used=cool_off_used, depth=2)
    if not a: return None, []
    pool, seen = [], set()
    for l in [a['best']] + sorted(a.get('all', a['alts']), key=lambda l: -l.score):
        key = tuple(l.steps)
        if key in seen: continue
        seen.add(key); pool.append(l)
        if len(pool) >= k: break
    boards = boards_for(s, prog)
    hl = (prog or {}).get('BaseHandLimit') or s.get('hand_limit') or 0
    hl += ((prog or {}).get('CachedPassiveTotals') or {}).get('HandLimitBonus') or 0
    base = dict(s, hand_limit_total=hl, cool_off_used=cool_off_used)
    stats = {id(l): [0.0, 0, 0] for l in pool}
    t0 = time.time()
    for i in range(n):
        for l in pool:
            g = game.Game(base, prog, rng=random.Random(seed * 100003 + i), boards=boards)
            g.cool_off_used = cool_off_used
            r = g.apply(l) or g.play()
            st = stats[id(l)]
            st[0] += playout_value(g, r); st[1] += r == 'win'; st[2] += 1
        if time.time() - t0 > budget and i >= 8: break
    res = sorted(((l, stats[id(l)][1] / stats[id(l)][2], stats[id(l)][0] / stats[id(l)][2]) for l in pool), key=lambda x: -x[2])
    best, w, v = res[0]
    notes = [n for n in a['notes'] if 'chance this finishes' not in n]
    notes.insert(0, f"wins {w:.0%} of simulated showdowns" + (f" (next best {res[1][1]:.0%})" if len(res) > 1 else ''))
    a = dict(a, best=best, playouts=res, notes=notes)
    return a, res
