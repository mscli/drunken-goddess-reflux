"""Dev tool: tune the turn policy's weights (advisor.TUNE, advisor.CARD_KEEP) by self-play - whole simulated
showdowns (game.py) from real start positions in logs/turns.jsonl, same random seeds for every candidate.
usage: python tools/tune.py [games_per_start] [rounds]"""
import json, os, random, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import advisor, game, search

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
LOG = os.environ.get('DGR_LOG') or os.path.join(ROOT, 'logs', 'turns.jsonl')
RANKS = {"1": 3, "2": 3, "3": 3, "7": 3, "6": 3, "4": 3, "5": 3, "8": 3, "10": 1, "9": 1}
PROG = {'CurrentGameLevel': 3, 'BaseHandLimit': 5, 'CachedPassiveTotals': {'HandLimitBonus': 2},
        'UnlockedDrinks': ["DA_Drink_0010", "DA_Drink_0020", "DA_Drink_0090", "DA_Drink_0080", "DA_Drink_0110",
                           "DA_Drink_0060", "DA_Drink_0050", "DA_Drink_0100", "DA_Drink_0070"]}


def starts(maxes=(16, 22, 29, 36)):
    L = [json.loads(l) for l in open(LOG, encoding='utf-8-sig')]
    seen, out = set(), []
    for d in L:
        if d['turn'] == 0 and len(d['glasses']) == 3 and not any(g['selected_by'] for g in d['glasses']) \
                and d['round'] not in seen and d['fam']['max'] > 50:
            seen.add(d['round']); out.append(dict(d, ranks=RANKS))
    goal = os.environ.get('DGR_GOAL') or None
    return [dict(d, player=dict(d['player'], max=m), goal=goal) for d in out[-2:] for m in maxes]


def score(sts, n, seed=1):
    tot = 0.0; w = 0
    for j, d in enumerate(sts):
        boards = search.boards_for(d, PROG)
        for i in range(n):
            g = game.Game(dict(d, hand_limit_total=7), PROG, rng=random.Random(seed * 7919 + j * 1009 + i), boards=boards)
            r = g.play()
            tot += search.playout_value(g, r); w += r == 'win'
    return tot / (n * len(sts)), w / (n * len(sts))


if __name__ == '__main__':
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 60
    rounds = int(sys.argv[2]) if len(sys.argv) > 2 else 2
    sts = starts()
    print('starts', len(sts), flush=True)
    only = os.environ.get('DGR_PARAMS')
    params = [('T', k) for k in advisor.TUNE] + [('K', c) for c in (2, 3, 4, 5, 6, 8, 9)]
    if only: params = [p for p in params if str(p[1]) in only.split(',')]
    T = advisor.TUNE_KISS if os.environ.get('DGR_GOAL') == 'kiss' else advisor.TUNE
    get = lambda p: T[p[1]] if p[0] == 'T' else advisor.CARD_KEEP[p[1]]
    def put(p, v):
        if p[0] == 'T': T[p[1]] = v
        else: advisor.CARD_KEEP[p[1]] = v
    best, bw = score(sts, n)
    print(f'base {best:.4f} win {bw:.3f}', flush=True)
    for r in range(rounds):
        for p in params:
            v0 = get(p)
            for f in (0.0, 0.5, 2.0) if v0 else (1.0, 5.0, 20.0):
                v = v0 * f if v0 else f
                put(p, v)
                sc, w = score(sts, n)
                if sc > best + 0.01:
                    best, bw, v0 = sc, w, v
                    print(f'  {p} -> {v:g}: {sc:.4f} win {w:.3f}', flush=True)
                put(p, v0)
        print('round', r, 'best', round(best, 4), 'TUNE', T, 'KEEP', advisor.CARD_KEEP, flush=True)
