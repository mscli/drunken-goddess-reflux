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
    """what a finished simulated showdown is worth for the picked ending route (routes.py goal): 'kiss' a win with
    a Pukey Kiss, 'overkill' a win 10+ past her max, 'lose' any loss, 'lose_overkill' a loss 10+ past your max"""
    v = {'win': WIN, 'draw': DRAW, 'loss': LOSS}[res]
    goal, P, F = g.s.get('goal'), g.s['player'], g.s['fam']
    if res == 'win' and goal == 'kiss' and not g.kiss_win: v = 0.4   # won, but no Goddess Fragment
    if res == 'win' and goal == 'overkill' and F['cur'] - F['max'] < advisor.OVERKILL_MARGIN: v = 0.4   # a plain win
    if goal == 'lose': v = {'win': 0.0, 'draw': 0.3, 'loss': 1.0}[res]
    if goal == 'lose_overkill':   # a plain loss costs a life and the route needs one left; a win just goes on
        v = 1.0 if res == 'loss' and P['cur'] - P['max'] >= advisor.OVERKILL_MARGIN else {'win': 0.1, 'draw': 0.15, 'loss': 0.2}[res]
    return v - MAX_POINT * g.perm_lost


SEARCH = 'mcts'   # 'mcts': mcts.best_move (playouts spread over every line by need); compare: tools/eval_search.py


ENDGAME = True    # near the end of a showdown, solve the last turns exactly first (endgame.py)
BUDGET = 2.5      # seconds for the whole decision


def best_move(s, prog, cool_off_used=0, seed=7, **kw):
    """returns (advise() result with 'best' replaced by the playout winner, [(line, win%, value)])"""
    t0 = time.time()
    if ENDGAME:
        import endgame
        if endgame.applicable(s):
            r = endgame.best_move(s, prog, cool_off_used=cool_off_used, seed=seed, budget=endgame.BUDGET)
            if r: return r
    if SEARCH == 'mcts':
        import mcts
        options = {k: kw[k] for k in ('budget', 'workers', 'stratify', 'n_max') if k in kw}
        options.setdefault('budget', max(0.5, BUDGET - (time.time() - t0)))   # what the endgame solver left
        return mcts.best_move(s, prog, cool_off_used=cool_off_used, seed=seed, **options)
    return flat_move(s, prog, cool_off_used, seed=seed, **kw)


def flat_move(s, prog, cool_off_used=0, n=40, k=6, budget=2.5, seed=7):
    """the top k lines of the solver, n playouts each (same random numbers for every line)"""
    s = dict(s, goal=advisor.default_goal(s))
    a = advisor._advise(dict(s), cool_off_used=cool_off_used, depth=2)
    if not a: return None, []
    pool, seen = [], set()
    for l in [a['best']] + sorted(a.get('all', a['alts']), key=lambda l: -l.score):
        key = tuple(l.steps)
        if key in seen: continue
        seen.add(key); pool.append(l)
        if len(pool) >= k: break
    # near your max, always let the playouts judge the best Cool Off line too: its permanent max price can hide a
    # line that is the only one that survives (a 0%-win line was once chosen over a 41-55% Cool Off)
    P = s['player']
    if P['max'] - P['cur'] <= 5 * advisor.Ctx(s).abv_mult + 1:
        cool = max((l for l in a.get('all', []) if 3 in l.cards), key=lambda l: l.score, default=None)
        if cool is not None and tuple(cool.steps) not in seen: pool.append(cool)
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
        if time.time() - t0 > budget and i >= 3: break   # big hands make playouts slow: the time limit wins
    res = sorted(((l, stats[id(l)][1] / stats[id(l)][2], stats[id(l)][0] / stats[id(l)][2]) for l in pool), key=lambda x: -x[2])
    # playouts only overrule the solver's own ranking when the gap is bigger than their noise
    # (~1/sqrt(n) of the win rates); otherwise the solver's best line stands
    k_played = min(stats[id(l)][2] for l in pool)
    noise = 1.5 * (max(res[0][1] * (1 - res[0][1]), 0.02) / max(k_played, 1)) ** 0.5
    close = [x for x in res if x[2] >= res[0][2] - noise]
    best, w, v = max(close, key=lambda x: x[0].score)
    notes = [n for n in a['notes'] if 'chance this finishes' not in n]
    notes.insert(0, f"wins {w:.0%} of simulated showdowns" + (' (counting only Kiss wins)' if s.get('goal') == 'kiss' else ''))
    a = dict(a, best=best, playouts=res, notes=notes)
    return a, res


def _runs(s, prog, n, seed, setup=None, budget=2.0):
    """average playout value and win rate of whole showdowns from s (setup(g, rng) adjusts each game first)"""
    boards = boards_for(s, prog)
    hl = (prog or {}).get('BaseHandLimit') or s.get('hand_limit') or 0
    hl += ((prog or {}).get('CachedPassiveTotals') or {}).get('HandLimitBonus') or 0
    tot = w = k = 0
    t0 = time.time()
    for i in range(n):
        rng = random.Random(seed * 100003 + i)
        g = game.Game(dict(s, hand_limit_total=hl), prog, rng=rng, boards=boards)
        if setup: setup(g, rng)
        r = g.play()
        tot += playout_value(g, r); w += r == 'win'; k += 1
        if time.time() - t0 > budget and k >= 8: break
    return tot / k, w / k


def coin_worth(coins):
    """showdown-win units per coin: coins buy Changes and rule swaps; with a big stack they matter little"""
    # near the 999 cap new coins are wasted, so spending is nearly free
    return 0.00005 if coins >= 900 else 0.0002 if coins >= 600 else 0.0005 if coins >= 300 else 0.001


def change_value(s, prog, cost, bonus_here=0, bonus_new=0, n=60, seed=11, budget=1.5):
    """(gain of a Change over Lock In in win units, win% lock in, win% change). The shelf set is played as it is,
    or replaced by a random new set (same seeds for both)."""
    here = dict(s, glasses=[dict(g, loc=g.get('loc') or (x, 0, 0)) for g, x in zip(s['glasses'], (-26, 0, 26))])
    here['coins'] = min(999, s.get('coins', 0) + bonus_here)
    v_lock, w_lock = _runs(here, prog, n, seed, budget=budget)
    changed = dict(s, glasses=[], coins=s.get('coins', 0) - cost,
                   changes_used=((prog or {}).get('Reroll') or {}).get('count', 0) + 1)
    v_new, w_new = _runs(changed, prog, n, seed, budget=budget)
    cw = coin_worth(s.get('coins', 0))
    gain = (v_new - v_lock) - cost * cw + (bonus_new - bonus_here) * cw
    return gain, w_lock, w_new


def rule_value(s, prog, abilities, n=60, seed=13):
    """win units lost by playing the next turn with this rule instead of without it (rules last one turn)"""
    import sim
    base_v, base_w = _runs(dict(s, glasses=[]), prog, n, seed)
    with_v, with_w = _runs(dict(sim.with_rules(dict(s, glasses=[]), abilities)), prog, n, seed,
                           setup=lambda g, rng: setattr(g, 'rule_left', 1))
    return base_v - with_v, base_w, with_w


def rule_swap_gain(s, prog, offer_ab, others, n=400, seed=17, cost=0, budget=3.0):
    """(win units gained by paying to swap Femme's offered rule for a random other one, win% keep, win% swap,
    standard error of the gain). others: [(abilities, weight)]. Both sides play the next turn under a rule (it lasts
    one turn), then the rest of the showdown, in pairs with the same random numbers; the swap side has the price
    taken from its coins (coins buy Changes and Trick Tax cards later on)."""
    import sim
    s0 = dict(s, glasses=[], rule_gauge=0, fam_effects=[])
    keep = sim.with_rules(s0, offer_ab)
    s1 = dict(s0, coins=max(0, s0.get('coins', 0) - cost))
    boards = boards_for(s0, prog)
    keep_boards = boards_for(keep, prog) if sim.allowed_alcohols(keep) else boards
    hl = (prog or {}).get('BaseHandLimit') or s.get('hand_limit') or 0
    hl += ((prog or {}).get('CachedPassiveTotals') or {}).get('HandLimitBonus') or 0
    diffs, wk, ws = [], 0, 0
    t0 = time.time()
    for i in range(n):
        g = game.Game(dict(keep, hand_limit_total=hl), prog, rng=random.Random(seed * 100003 + i), boards=keep_boards)
        r = g.play(); vk = playout_value(g, r); wk += r == 'win'
        g = game.Game(dict(s1, hand_limit_total=hl), prog, rng=random.Random(seed * 100003 + i), boards=boards)
        ab = random.Random(seed * 7 + i).choices([a for a, w in others], weights=[w for a, w in others])[0]   # own dice: the pair shares the rest
        g.s.update(sim.with_rules(dict(g.s, fam_effects=[]), ab)); g.rule_left = 1
        r = g.play(); ws += r == 'win'
        diffs.append(playout_value(g, r) - vk)
        if time.time() - t0 > budget and len(diffs) >= 30: break
    k = len(diffs); m = sum(diffs) / k
    se = (sum((d - m) ** 2 for d in diffs) / max(1, k - 1) / k) ** 0.5
    return m, wk / k, ws / k, se
