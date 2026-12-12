"""Move choice by whole-showdown playouts: every candidate move for this turn is followed by many simulated
showdowns (game.Game) played to the end, with the same random numbers for every move so the comparison is fair.
With live progress, terminal values estimate the chance of finishing the selected run."""
import itertools, math, random, time
import advisor, game, knowledge, planner, runmodel
from runmodel import run_value, max_point_value

LOSS, DRAW, WIN = 0.0, 0.35, 1.0
MAX_POINT = 0.02     # one point of permanent max, in showdown-win units (est.)


def boards_for(s, prog):
    return [(p, [dict(g) for g in b]) for p, b in planner.board_odds(s, prog or {}, knowledge.load(), 1)]


def goal_hit(g, res):
    """Success of this showdown's objective, before any follow-up script or random roll."""
    goal = g.s.get('goal')
    if goal == 'cool_off': return res == 'self_destruct'
    if goal == 'lose': return res == 'loss'
    if goal == 'lose_overkill':
        p = g.s['player']
        return res == 'loss' and g.s.get('lives') != 0 and p['cur'] - p['max'] >= advisor.OVERKILL_MARGIN
    if goal == 'overkill':
        f = g.s['fam']
        return res == 'win' and f['cur'] - f['max'] >= advisor.OVERKILL_MARGIN
    if goal == 'kiss': return res == 'win' and g.kiss_win
    return res == 'win'


def rate_note(s, rate):
    label = {'cool_off': 'reaches max 0 before drinking in', 'lose': 'loses',
             'lose_overkill': 'reaches the overkill loss in', 'overkill': 'wins by overkill in',
             'kiss': 'wins with Kiss in'}.get(s.get('goal'), 'wins')
    return f"{label} {rate:.0%} of simulated showdowns"


def playout_value(g, res):
    """what a finished simulated showdown is worth for the picked ending route (routes.py goal): 'kiss' a win with
    a Pukey Kiss, 'overkill' a win 10+ past her max, 'lose' any loss, 'lose_overkill' a loss 10+ past your max"""
    goal, F = g.s.get('goal'), g.s['fam']
    model = g.s.get('_forecast')
    if model:
        return model.value(res, g.s['coins'], g.perm_lost, g.kiss_win,
                           F['cur'] - F['max'] >= advisor.OVERKILL_MARGIN,
                           g.s.get('trip_death_chance', 0))
    if res == 'self_destruct': return 1.0 if goal == 'cool_off' else -1.0
    # A retry has zero baseline utility. A run-ending loss costs one win.
    if res == 'loss' and g.s.get('lives') == 0:
        return 1.0 if goal == 'lose' else -1.0
    if goal == 'cool_off':
        # A lower permanent limit carries into retries. Give partial credit for progress.
        v = min(0.7, g.perm_lost * 0.05) + (0.1 if res == 'win' else 0)
    else:
        v = {'win': WIN, 'draw': DRAW, 'loss': LOSS}[res]
    if res == 'win' and goal == 'kiss' and not g.kiss_win: v = 0.4   # won, but no Goddess Fragment
    if res == 'win' and goal == 'overkill' and F['cur'] - F['max'] < advisor.OVERKILL_MARGIN: v = 0.4   # a plain win
    if goal == 'lose':
        v = {'win': 0.0, 'draw': 0.3, 'loss': 1.0}[res]
    if goal == 'lose_overkill':   # a plain loss costs a life and the route needs one left; a win just goes on
        v = 1.0 if goal_hit(g, res) else {'win': 0.3, 'draw': 0.25, 'loss': 0.2}[res]
    if goal != 'cool_off': v = max(-1.0, v - MAX_POINT * g.perm_lost)
    if res == 'loss' and goal != 'lose_overkill':
        trip = g.s.get('trip_death_chance', 0)
        return (1 - trip) * v - trip
    return v


SEARCH = 'mcts'   # 'mcts': mcts.best_move (playouts spread over every line by need); compare: tools/eval_search.py


ENDGAME = True    # near the end of a showdown, solve the last turns exactly first (endgame.py)
BUDGET = 2.5      # seconds for the whole decision


def best_move(s, prog, cool_off_used=0, seed=7, **kw):
    """returns (advise() result with 'best' replaced by the playout winner, [(line, win%, value)])"""
    t0 = time.time()
    if ENDGAME:
        import endgame
        if endgame.applicable(s):
            r = endgame.best_move(s, prog, cool_off_used=cool_off_used, seed=seed, budget=endgame.BUDGET,
                                  max_budget=min(endgame.BUDGET_MAX, kw.get('max_budget') or endgame.BUDGET_MAX))
            if r: return r
    if SEARCH == 'mcts':
        import mcts
        options = {k: kw[k] for k in ('budget', 'max_budget', 'workers', 'stratify', 'n_max', 'a') if k in kw}
        spent = time.time() - t0   # what the endgame solver used of the decision's time
        options.setdefault('budget', max(0.5, BUDGET - spent))
        options.setdefault('max_budget', max(0.5, mcts.BUDGET_MAX - spent))
        return mcts.best_move(s, prog, cool_off_used=cool_off_used, seed=seed, **options)
    return flat_move(s, prog, cool_off_used, seed=seed, **kw)


def flat_move(s, prog, cool_off_used=0, n=40, k=6, budget=2.5, seed=7, a=None):
    """the top k lines of the solver, n playouts each (same random numbers for every line)"""
    s = dict(s, goal=advisor.default_goal(s))
    a = a or advisor._advise(dict(s), cool_off_used=cool_off_used, depth=2)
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
            st[0] += playout_value(g, r); st[1] += goal_hit(g, r); st[2] += 1
        if time.time() - t0 > budget and i >= 3: break   # big hands make playouts slow: the time limit wins
    res = sorted(((l, stats[id(l)][1] / stats[id(l)][2], stats[id(l)][0] / stats[id(l)][2]) for l in pool), key=lambda x: -x[2])
    # playouts only overrule the solver's own ranking when the gap is bigger than their noise
    # (~1/sqrt(n) of the win rates); otherwise the solver's best line stands
    k_played = min(stats[id(l)][2] for l in pool)
    noise = 1.5 * (max(res[0][1] * (1 - res[0][1]), 0.02) / max(k_played, 1)) ** 0.5
    close = [x for x in res if x[2] >= res[0][2] - noise]
    best, w, v = max(close, key=lambda x: x[0].score)
    notes = [n for n in advisor.move_notes(a['ctx'], best) if 'chance this finishes' not in n]
    notes.insert(0, rate_note(s, w))
    a = dict(a, best=best, playouts=res, notes=notes)
    return a, res


def _runs(s, prog, n, seed, setup=None, budget=2.0, samples=None):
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
        value = playout_value(g, r)
        if samples is not None: samples.append(value)
        tot += value; w += r == 'win'; k += 1
        if time.time() - t0 > budget and k >= 8: break
    return tot / k, w / k


def coin_worth(coins, prog=None, target=None):
    if runmodel.enabled(prog): return runmodel.coin_backend(coins, prog, target)
    # Snapshot-only fallback for replays without a progression state.
    # near the 999 cap new coins are wasted, so spending is nearly free
    return 0.00005 if coins >= 900 else 0.0002 if coins >= 600 else 0.0005 if coins >= 300 else 0.001


def change_value(s, prog, cost, bonus_here=0, bonus_new=0, n=60, seed=11, budget=1.5, with_error=False):
    """(gain of a Change over Lock In in win units, win% lock in, win% change). The shelf set is played as it is,
    or replaced by a random new set (same seeds for both)."""
    here = dict(s, glasses=[dict(g, loc=g.get('loc') or (x, 0, 0)) for g, x in zip(s['glasses'], (-26, 0, 26))])
    here['coins'] = min(999, s.get('coins', 0) + bonus_here)
    lock, change = [], []
    v_lock, w_lock = _runs(here, prog, n, seed, budget=budget, samples=lock)
    changed = dict(s, glasses=[], coins=s.get('coins', 0) - cost,
                   changes_used=((prog or {}).get('Reroll') or {}).get('count', 0) + 1)
    v_new, w_new = _runs(changed, prog, n, seed, budget=budget, samples=change)
    # The terminal coin balance already includes the paid Change and the sampled bonus.
    if runmodel.enabled(prog):
        diffs = [b-a for a,b in zip(lock, change)]
        m = len(diffs)
        gain = sum(diffs)/m if m else v_new - v_lock
        if with_error:
            se = math.sqrt(sum((x-gain)**2 for x in diffs)/(m*(m-1))) if m > 1 else 1
            return gain, w_lock, w_new, se
        return gain, w_lock, w_new
    cw = coin_worth(s.get('coins', 0))
    gain = (v_new - v_lock) - cost * cw + (bonus_new - bonus_here) * cw
    return gain, w_lock, w_new


def rule_value(s, prog, abilities, n=60, seed=13):
    """win units lost by playing the next turn with this rule instead of without it (rules last one turn)"""
    import sim
    base_v, base_w = _runs(dict(s, glasses=[]), prog, n, seed)
    def apply_rule(g, rng):
        g.s.update(sim.with_rules(g.s, abilities, rng, prog))
        g.rule_left = 1
    with_v, with_w = _runs(dict(s, glasses=[]), prog, n, seed, setup=apply_rule)
    return base_v - with_v, base_w, with_w


def rule_swap_gain(s, prog, offer_ab, others, n=400, seed=17, cost=0, budget=3.0):
    """(win units gained by paying to swap Femme's offered rule for a random other one, win% keep, win% swap,
    standard error of the gain). others: [(abilities, weight)]. Both sides play the next turn under a rule (it lasts
    one turn), then the rest of the showdown, in pairs with the same random numbers; the swap side has the price
    taken from its coins (coins buy Changes and Trick Tax cards later on)."""
    import sim
    overflow = s.get('rule_overflow', 0)
    s0 = dict(sim.expired(s), glasses=[], rule_gauge=min(overflow, game.GAUGE_MAX),
              rule_overflow=max(0, overflow - game.GAUGE_MAX), fam_effects=[])
    keep = sim.with_rules(s0, offer_ab, random.Random(seed), prog)
    s1 = dict(s0, coins=max(0, s0.get('coins', 0) - cost))
    boards = boards_for(s0, prog)
    keep_boards = boards_for(keep, prog) if sim.drink_modifier(keep) else boards
    hl = (prog or {}).get('BaseHandLimit') or s.get('hand_limit') or 0
    hl += ((prog or {}).get('CachedPassiveTotals') or {}).get('HandLimitBonus') or 0
    diffs, wk, ws = [], 0, 0
    t0 = time.time()
    for i in range(n):
        keep = sim.with_rules(s0, offer_ab, random.Random(seed * 7 + i), prog)
        g = game.Game(dict(keep, hand_limit_total=hl), prog, rng=random.Random(seed * 100003 + i), boards=keep_boards)
        r = g.play(); vk = playout_value(g, r); wk += r == 'win'
        rng = random.Random(seed * 7 + i)
        ab = rng.choices([a for a, w in others], weights=[w for a, w in others])[0]
        swapped = sim.with_rules(s1, ab, rng, prog)
        swap_boards = None if sim.drink_modifier(swapped) != sim.drink_modifier(s0) else boards
        g = game.Game(dict(swapped, hand_limit_total=hl), prog, rng=random.Random(seed * 100003 + i), boards=swap_boards)
        r = g.play(); ws += r == 'win'
        diffs.append(playout_value(g, r) - vk)
        if time.time() - t0 > budget and len(diffs) >= 30: break
    k = len(diffs); m = sum(diffs) / k
    se = (sum((d - m) ** 2 for d in diffs) / max(1, k - 1) / k) ** 0.5
    return m, wk / k, ws / k, se


def best_discard(s, prog, limit, extra, default_drop=None, n=256, seed=19, budget=1.5, k_max=16):
    """Rank candidate discard subsets by paired whole-showdown playouts, noise-gated against the heuristic default.
    Returns (chosen_drop_ids_list, stats_dict). Only overrides the default when the gain beats Bonferroni-adjusted noise."""
    old, advisor.PROGRESS = advisor.PROGRESS, prog
    try:
        return _best_discard(s, prog, limit, extra, default_drop=default_drop, n=n, seed=seed, budget=budget, k_max=k_max)
    finally:
        advisor.PROGRESS = old


def _best_discard(s, prog, limit, extra, default_drop=None, n=256, seed=19, budget=1.5, k_max=16):
    import mcts
    t0 = time.time()
    prog = prog or {}
    goal = advisor.default_goal(s)
    ctx = advisor.Ctx(dict(s, goal=goal))
    raw_hand = s.get('hand') or []
    hand = [{**(game.card(advisor.card_id(h)) or {}), **h, 'id': advisor.card_id(h)} for h in raw_hand]
    extra = max(0, min(extra, len(hand)))
    cids = [h['id'] for h in hand]
    kiss_keep = goal == 'kiss' and not ctx.kiss_used

    def kv(h):
        if h['id'] == 9 and kiss_keep: return 99.0
        return advisor.keep_value(ctx, h)

    # Deduplicate candidate discard sets by discarded card multiset + visibility flags
    by_key = {}
    for drop_idx in itertools.combinations(range(len(hand)), extra):
        key = tuple(sorted((cids[i], bool(hand[i].get('sealed')), bool(hand[i].get('facedown'))) for i in drop_idx))
        if key not in by_key:
            by_key[key] = (sum(kv(hand[i]) for i in drop_idx), drop_idx, [cids[i] for i in drop_idx])
    ranked = sorted(by_key.values(), key=lambda x: x[0])
    if default_drop is not None:
        def_key = tuple(sorted(default_drop))
        pos = next((i for i, x in enumerate(ranked) if tuple(sorted(x[2])) == def_key), None)
        if pos is not None and pos > 0:
            ranked.insert(0, ranked.pop(pos))
    ranked = ranked[:k_max]
    default_ids = list(ranked[0][2])
    p, f = s.get('player') or {}, s.get('fam') or {}
    live = (p.get('max', 0) > 0 and f.get('max', 0) > 0
            and p.get('cur', 0) < p.get('max', 0) and f.get('cur', 0) < f.get('max', 0))
    if len(ranked) <= 1 or not live:
        return default_ids, dict(default_drop=default_ids, override=False, gain=0.0, se=0.0,
                                 win_best=0.0, win_default=0.0, playouts=0, candidates=len(ranked),
                                 samples=0, secs=time.time() - t0)

    reward = game.discard_reward(s, extra)
    live_glasses = [g for g in (s.get('glasses') or []) if not g.get('selected_by')]
    s0 = dict(s, glasses=list(s['glasses']) if len(live_glasses) >= 3 else [],
              coins=min(999, s.get('coins', 0) + reward), goal=goal, hand_limit_total=limit)
    boards = boards_for(s0, prog)
    cands = []
    for _, drop_idx, drop_cids in ranked:
        drop_set = set(drop_idx)
        kept = [hand[j] for j in range(len(hand)) if j not in drop_set]
        cands.append(dict(drop=list(drop_cids), state=dict(s0, hand=kept), vals=[], wins=0, dropped=False))

    def paired_diff(a, b):
        m = min(len(a['vals']), len(b['vals']))
        if m < 2: return 0.0, 1.0, m
        d = [a['vals'][j] - b['vals'][j] for j in range(m)]
        md = sum(d) / m
        var = (sum((v - md) ** 2 for v in d) + mcts.PRIOR_N * mcts.PRIOR_VAR) / (m - 1 + mcts.PRIOR_N)
        return md, math.sqrt(var / m), m

    z_close = mcts.z_many(mcts.Z_CLOSE, len(cands) - 1)
    z_drop = max(mcts.Z_DROP, z_close)
    played = 0
    out_of_time = False
    n_round = 8
    while True:
        active = [c for c in cands if not c['dropped']]
        for i in range(min(n_round, n)):
            for c in active:
                if len(c['vals']) <= i:
                    g = game.Game(c['state'], prog, rng=random.Random(seed * 100003 + i), boards=boards)
                    r = g.play()
                    c['vals'].append(playout_value(g, r)); c['wins'] += r == 'win'; played += 1
                    if time.time() - t0 > budget and len(cands[0]['vals']) >= 4:
                        out_of_time = True; break
            if out_of_time: break
        if len(cands[0]['vals']) < 2: break
        ready = [c for c in active if len(c['vals']) >= 2]
        lead = max(ready, key=lambda c: sum(c['vals']) / len(c['vals']))
        for c in active:
            if c is lead or c is cands[0]: continue   # always keep heuristic default for paired comparison
            md, se, m = paired_diff(lead, c)
            if m >= 8 and md > z_drop * se:
                c['dropped'] = True
        rivals = [c for c in active if c is not lead and not c['dropped']]
        if out_of_time or n_round >= n: break
        if not rivals and len(lead['vals']) >= 16: break
        if all(c['dropped'] or c is lead or (paired_diff(c, lead)[0] + z_drop * paired_diff(c, lead)[1] <= mcts.EPS
                                             and paired_diff(c, lead)[2] >= 16)
               for c in active):
            break
        n_round *= 2

    default_c = cands[0]
    eligible = [c for c in cands if not c['dropped'] and len(c['vals']) >= 4] or [default_c]
    lead = max(eligible, key=lambda c: sum(c['vals']) / len(c['vals']))
    gain, se, m = paired_diff(lead, default_c)
    override = lead is not default_c and m >= 8 and gain > z_close * se
    chosen = lead if override else default_c
    w_best = chosen['wins'] / len(chosen['vals']) if chosen['vals'] else 0.0
    w_def = default_c['wins'] / len(default_c['vals']) if default_c['vals'] else 0.0
    return list(chosen['drop']), dict(
        default_drop=default_ids, override=override, gain=gain, se=se, z=z_close,
        win_best=w_best, win_default=w_def, playouts=played, candidates=len(cands),
        samples=m, secs=time.time() - t0,
    )
