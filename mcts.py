"""Turn decision by whole-showdown playouts, with the samples spent where the choice is still open (search.best_move
played ~6 moves x 40 playouts each, so close moves were ranked by noise).

- Every legal line of the turn is a candidate, not just the solver's top few; they join in the solver's order and
  the open set doubles each round, so slow positions (long showdowns, ~80 ms a playout) spend the time on its top lines.
- A line is split into its exact outcomes (Femme's pick, Double-Fist halving, Bell of Confusion): a win, bust or draw this
  turn is scored exactly and only the outcomes where the showdown goes on are played forward (game.Game).
- Lines that reach the same state (same intoxication, max, cards used and draws) share it: one set of playouts.
- Playouts go out in rounds that double. After each round a line whose value is below the best by more than Z_DROP
  standard errors is dropped; the search ends when one is left, when the rest are all within EPS of it, at the
  sample cap or at the time budget.
- Sample i of every state uses the same random numbers, and lines are compared sample by sample (paired).
- The noise rule stays: the solver's own top line is kept unless a line beats it beyond the noise, and the bar
  rises with the number of lines compared (the best of 30 noisy lines looks good by chance)."""
import math, random, time
from statistics import NormalDist
import advisor, game, search, playouts

Z_DROP = 2.5      # standard errors below the best before a line is dropped
Z_CLOSE = 1.5     # one rival within this many standard errors is a tie, and the solver's ranking breaks it
EPS = 0.01        # stop once every line left is surely within this of the best (showdown-win units)
MIN_N = 2         # samples every open state of a line needs before the line can be chosen
PRUNE_N = 32      # early lucky streaks should not eliminate a move permanently
PRIOR_N, PRIOR_VAR = 2, 0.25   # 2 pseudo-samples of a coin-flip variance: few samples can't look certain
BUDGET_MAX = 4.0     # max seconds when the top two lines are within noise and the decision matters
BUDGET_EARLY = 0.6   # stop early after this many seconds once every arm is open and the leader is clear
CLOSE_STAKES = 0.03  # minimum plausible value swing (z_drop * se) before extending past budget


class Node:
    """a state after this turn where the showdown goes on; vals[i] = playout value with random numbers i"""
    __slots__ = ('line', 'vals', 'wins', 'rank')

    def __init__(self, line, rank):
        self.line, self.vals, self.wins, self.rank = line, [], 0, rank

    def mean(self):
        return sum(self.vals) / len(self.vals) if self.vals else 0.0

    def var(self):
        n, m = len(self.vals), self.mean()
        return (sum((v - m) ** 2 for v in self.vals) + PRIOR_N * PRIOR_VAR) / (n - 1 + PRIOR_N)


class Arm:
    """one line of the turn: exact value of its terminal outcomes plus its share of the open states"""
    def __init__(self, line):
        self.line, self.term, self.term_win, self.nodes = line, 0.0, 0.0, []

    def ready(self):
        return all(len(n.vals) >= MIN_N for p, n in self.nodes)

    def mean(self):
        return self.term + sum(p * n.mean() for p, n in self.nodes)

    def var(self):
        w = {}
        for p, nd in self.nodes: w[nd] = w.get(nd, 0.0) + p   # one state can come from two outcomes
        return sum(c * c * nd.var() / max(len(nd.vals), 1) for nd, c in w.items())

    def win_rate(self):
        return self.term_win + sum(p * n.wins / len(n.vals) for p, n in self.nodes if n.vals)


def _forced(line, out, index):
    """the line with one outcome made certain (game.Game.apply then plays exactly that outcome)"""
    m = advisor.Line.__new__(advisor.Line)
    m.__dict__.update(advisor.outcome_line(line, index).__dict__)
    m.fam_counts = (line.fam_counts[index],)
    m.outs = [(1.0,) + tuple(out[1:])]
    return m


def sig(line):
    """lines with the same cards, draws and outcomes are the same move"""
    return tuple(sorted((_state(advisor.outcome_line(line, i)), line.fam_counts[i], tuple(o))
                        for i, o in enumerate(line.outs)))


def _state(line):
    return (tuple(line.cards), tuple(line.gain), line.perm_lost, line.livers, line.bonus_chance)


def z_many(z, k):
    """z for a one-in-k comparison at the same false-alarm rate as z for one (Bonferroni)"""
    return NormalDist().inv_cdf(1 - (1 - NormalDist().cdf(z)) / k) if k > 1 and 0 < z < 8 else z


def se_diff(x, y):
    """standard error of x.mean() - y.mean(). Sample i of every state shares its random numbers, so the difference
    is taken sample by sample (shared states cancel, similar states move together); unpaired if too few samples"""
    w = {}
    for p, nd in x.nodes: w[nd] = w.get(nd, 0.0) + p
    for p, nd in y.nodes: w[nd] = w.get(nd, 0.0) - p
    w = {nd: c for nd, c in w.items() if abs(c) > 1e-12}
    if not w: return 0.0
    m = min(len(nd.vals) for nd in w)
    if m < MIN_N: return math.sqrt(x.var() + y.var())
    d = [sum(c * nd.vals[i] for nd, c in w.items()) for i in range(m)]
    md = sum(d) / m
    var = (sum((v - md) ** 2 for v in d) + PRIOR_N * PRIOR_VAR * sum(c * c for c in w.values())) / (m - 1 + PRIOR_N)
    return math.sqrt(var / m)


def time_budget(budget, ready, rivals, z_close, z_drop, k_open, n_arms, max_budget=None):
    """Adaptive time limit in seconds for live search. Extends up to max_budget (~4 s) when the top two lines
    are still within noise and the decision matters; shrinks to BUDGET_EARLY once every arm is open and clear."""
    if not ready:
        return budget
    if max_budget is None and not (1.0 <= budget <= 10.0):
        return budget
    cap = max(budget, BUDGET_MAX) if max_budget is None else max_budget
    lead = max(ready, key=Arm.mean)
    m = lead.mean()
    if k_open >= n_arms:
        if not rivals:
            return min(budget, BUDGET_EARLY)
        w = lead.win_rate()
        top_rival = max(rivals, key=Arm.mean)
        se = se_diff(lead, top_rival)
        if m - top_rival.mean() > z_drop * se:
            return min(budget, BUDGET_EARLY)
        if (w >= 0.98 or w <= 0.02) and (top_rival.mean() - m) + z_close * se <= CLOSE_STAKES:
            return min(budget, BUDGET_EARLY)
    if rivals and cap > budget:
        top_rival = max(rivals, key=Arm.mean)
        se = se_diff(lead, top_rival)
        gap = m - top_rival.mean()
        z_cmp = z_many(z_close, len(ready) - 1)
        w = lead.win_rate()
        if gap <= z_cmp * se and z_drop * se >= CLOSE_STAKES and (0.05 < w < 0.95 or se >= 0.02):
            return cap
    return budget


def best_move(s, prog, *args, **kw):
    """same shape as search.best_move: (advise() result with 'best' set, [(line, win rate, value)]). Local playouts
    and the workers both read the progress this search was given (soul offsets, goal, endings seen)"""
    old, advisor.PROGRESS = advisor.PROGRESS, prog
    try:
        return _best_move(s, prog, *args, **kw)
    finally:
        advisor.PROGRESS = old


def _best_move(s, prog, cool_off_used=0, budget=2.5, seed=7, n_max=4096, n0=2, k0=6, z_drop=Z_DROP, z_close=Z_CLOSE,
               eps=EPS, a=None, stratify=True, workers=None, max_budget=None):
    t0 = time.perf_counter()
    limit = budget
    deadline = t0 + limit - min(0.06, limit * 0.1)
    s = dict(s, goal=advisor.default_goal(s))
    a = a or advisor._advise(dict(s), cool_off_used=cool_off_used, depth=2)
    if not a: return None, []
    hl = (prog or {}).get('BaseHandLimit') or s.get('hand_limit') or 0
    hl += ((prog or {}).get('CachedPassiveTotals') or {}).get('HandLimitBonus') or 0
    base = dict(s, hand_limit_total=hl, cool_off_used=cool_off_used, req_soul=a['ctx'].req_soul)

    # one arm per distinct move, in the solver's order (keeps its favourite wording)
    arms, by_sig, nodes = [], {}, {}
    for l in sorted(a.get('all') or [a['best']], key=lambda l: -l.score):
        sg = sig(l)
        if sg in by_sig: continue
        arm = by_sig[sg] = Arm(l)
        arms.append(arm)
        for i, o in enumerate(l.outs):
            if o[0] <= 0: continue
            f = _forced(l, o, i)
            # won or lost this turn: no playout needed. A draw (both bust) restarts the showdown, so it is played on
            if f.self_destruct or o[4] or o[5] and (o[3] < s['fam']['max'] or not game.DRAW_RESTARTS):
                g = game.Game(base, prog, rng=random.Random(seed * 100003))
                r = g.apply(f)
                arm.term += o[0] * search.playout_value(g, r); arm.term_win += o[0] * search.goal_hit(g, r)
                continue
            key = (tuple(o[1:4]), f.fam_counts, _state(f))
            nd = nodes.get(key) or nodes.setdefault(key, Node(f, len(arms)))
            arm.nodes.append((o[0], nd))
        # Several picks can lead to the same continuation. Allocate samples
        # by its total probability, not the largest individual pick.
        masses = {}
        for p, nd in arm.nodes: masses[nd] = masses.get(nd, 0) + p
        arm.nodes = [(p, nd) for nd, p in masses.items()]
    # near your max the best Cool Off line is always in the first round, as in search.flat_move: its permanent max
    # price ranks it low, yet it can be the only line that survives
    P = s['player']
    if P['max'] - P['cur'] <= 5 * advisor.Ctx(s).abv_mult + 1:
        cool = next((i for i, x in enumerate(arms) if 3 in x.line.cards), None)
        at = max(k0 - 1, 1)   # after the solver's own top line
        if cool is not None and cool > at:
            arms.insert(at, arms.pop(cool))
            for p, nd in arms[at].nodes: nd.rank = min(nd.rank, at + 1)

    runner = playouts.Runner(base, prog, seed, stratify, workers if nodes else 1, deadline)

    # lines join in the solver's order, the open set doubling each round: when playouts are slow the time goes to
    # the solver's top lines instead of a thin spread over all of them
    # a line is dropped only beyond the bar of the final noise rule, which then never brings it back
    n, k_open, dropped, played = n0, k0, set(), 0
    z_d = max(z_drop, z_many(z_close, len(arms) - 1))
    while True:
        active = [x for x in arms[:k_open] if id(x) not in dropped]
        # an open state gets samples by its weight in the lines still in play (a 10% branch needs fewer)
        need = {}
        for arm in active:
            for p, nd in arm.nodes:
                k = max(MIN_N, math.ceil(n * min(1.0, 2 * p)))
                if need.get(id(nd), (0,))[0] < k: need[id(nd)] = (k, nd)
        todo = sorted(need.values(), key=lambda x: x[1].rank)
        # sample index first, the solver's favourite lines first: if time runs out, the top lines are complete
        jobs = ((nd, i) for i in range(n) for k, nd in todo if len(nd.vals) <= i < k)
        for nd, (value, wins, count) in runner.run(jobs):
            nd.vals.append(value)
            nd.wins += wins
            played += count
        round_cut = time.perf_counter() >= deadline or any(len(nd.vals) < k for k, nd in todo)
        ready = [x for x in active if x.ready()]
        if not ready: break
        lead = max(ready, key=Arm.mean)
        m = lead.mean()
        if n >= PRUNE_N and not round_cut:
            dropped |= {id(x) for x in ready if x is not lead and m - x.mean() > z_d * se_diff(lead, x)}
        rivals = [x for x in active if x is not lead and id(x) not in dropped]
        new_limit = time_budget(budget, ready, rivals, z_close, z_drop, k_open, len(arms), max_budget)
        extended = new_limit > limit
        limit = new_limit
        deadline = t0 + limit - min(0.06, limit * 0.1)
        runner.deadline = deadline
        out_of_time = time.perf_counter() >= deadline or (round_cut and not extended)
        if out_of_time or (not round_cut and n >= n_max): break
        if not round_cut and k_open >= len(arms):
            if not rivals and n >= 16: break
            if (n >= PRUNE_N or not nodes) and all(
                    x.ready() and x.mean() - m + z_drop * se_diff(lead, x) <= eps for x in rivals): break
        if not round_cut:
            n, k_open = min(n_max, n * 2), k_open * 2
    # the noise rule: the playouts overrule the solver's ranking only beyond their noise. Among the lines within
    # z standard errors of the best, the solver's favourite stands; z rises with the number of lines compared
    ready = sorted((x for x in arms if x.ready()), key=lambda x: -x.line.score)
    # A zero-budget search can have a fully evaluated ending and no sampled alternatives.
    if s.get('goal') != 'cool_off' and all(getattr(x.line, 'self_destruct', False) for x in ready):
        ready = []
    ready = ready or arms[:1]
    judged = [x.line for x in ready]
    ready = [x for x in ready if id(x) not in dropped] or ready
    lead = max(ready, key=Arm.mean)
    m, z = lead.mean(), z_many(z_close, len(judged) - 1)
    lead = next(x for x in ready if m - x.mean() <= z * se_diff(lead, x))
    res = sorted(((x.line, x.win_rate(), x.mean()) for x in arms), key=lambda r: -r[2])
    w = lead.win_rate()
    notes = [x for x in advisor.move_notes(a['ctx'], lead.line) if 'chance this finishes' not in x]
    notes.insert(0, search.rate_note(s, w))
    stats = dict(playouts=played, rounds=n, arms=len(arms), states=len(nodes), open=min(k_open, len(arms)),
                 left=len(arms) - len(dropped), secs=time.perf_counter() - t0, budget=limit, workers=runner.count,
                 se={id(x.line): math.sqrt(x.var()) for x in arms},   # standard error of each line's value
                 judged=judged)   # the lines with enough playouts to be chosen
    return dict(a, best=lead.line, playouts=res, notes=notes, search=stats), res
