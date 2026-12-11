"""Dev tool: compare move searches - the solver alone, search.flat_move's flat playouts ('old') and mcts.best_move
('new') - on real positions from logs/turns.jsonl against a high-sample reference, and time each decision.
Reference: every line any method picks plus the solver's top 3, each played REF_N times per open state (no early
drop, its own random numbers; at most REF_SECS per line). Reports how often each method picks the reference-best
of those lines, the value it loses against it (showdown-win units) and the seconds per decision.
Positions and reference values are cached (DGR_REF or the temp dir): the live log grows while playing.
usage: python tools/eval_search.py [positions] [seeds] [old,new]"""
import json, os, sys, tempfile, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import advisor, game, mcts, search
from tune import LOG, PROG, RANKS

advisor.PLAYOUTS = False
REF = os.environ.get('DGR_REF') or os.path.join(tempfile.gettempdir(), 'dgr_eval_ref.json')
REF_N, REF_SECS, REF_SEED = 1500, 300, 900001


def positions(k):
    """k turn starts spread over the log (3 untouched glasses, at least two different moves)"""
    L = [json.loads(l) for l in open(LOG, encoding='utf-8-sig')]
    seen, out = set(), []
    for d in L:
        key = (d['round'], d['turn'], d['player']['cur'], d['fam']['cur'])
        if len(d.get('glasses') or []) != 3 or any(g.get('selected_by') for g in d['glasses']) or key in seen: continue
        seen.add(key)
        s = game.normalize(dict(d, ranks=d.get('ranks') or RANKS))
        a = advisor._advise(dict(s, goal=advisor.default_goal(s)), depth=2)
        if a and len({mcts.sig(l) for l in a['all']}) >= 2: out.append(s)
    step = max(len(out) / k, 1)
    return [out[int(i * step)] for i in range(min(k, len(out)))]


def prog(s):
    return dict(PROG, CurrentGameLevel=s.get('game_level') or 3)


def load():
    return json.load(open(REF)) if os.path.exists(REF) else {}


def reference(i, s, a, lines):
    """{repr(sig): [value, standard error, playouts]} for the given lines (computed once, cached). Sample j of a state
    always uses the same random numbers, so lines evaluated in different calls stay comparable"""
    cache = load()
    ref = cache.setdefault('ref', {}).setdefault(str(i), {})
    todo = [l for k, l in {repr(mcts.sig(l)): l for l in lines}.items() if k not in ref]
    for l in todo:
        b, res = mcts.best_move(s, prog(s), seed=REF_SEED, budget=REF_SECS, n0=REF_N, n_max=REF_N, k0=1, z_drop=99,
                                z_close=0, eps=-1, a=dict(a, all=[l], best=l))
        ref[repr(mcts.sig(l))] = [res[0][2], b['search']['se'][id(l)], b['search']['playouts']]
    if todo: json.dump(cache, open(REF, 'w'))
    return ref


def main(k=50, seeds=3, methods=('old', 'new')):
    cache = load()
    if len(cache.get('positions') or []) != k:
        cache = dict(positions=positions(k)); json.dump(cache, open(REF, 'w'))
    pos = cache['positions']
    print('positions', len(pos), flush=True)
    stats = {m: dict(agree=0, lost=[], secs=[]) for m in ('solver',) + tuple(methods)}
    ses = []
    for i, s in enumerate(pos):
        a = advisor._advise(dict(s, goal=advisor.default_goal(s)), depth=2)
        top = []
        for l in sorted(a['all'], key=lambda l: -l.score):
            if all(mcts.sig(l) != mcts.sig(x) for x in top): top.append(l)
        picks = [('solver', a['best'], 0.0)]
        for m in methods:
            for sd in range(seeds):
                t = time.time()
                b, res = (search.flat_move if m == 'old' else mcts.best_move)(s, prog(s), seed=7 + sd)
                picks.append((m, b['best'], time.time() - t))
        ref = reference(i, s, a, top[:3] + [l for m, l, dt in picks])
        best = max(v for v, se, n in ref.values())
        ses += [se for v, se, n in ref.values()]
        row = []
        for m, l, dt in picks:
            lost = best - ref[repr(mcts.sig(l))][0]
            st = stats[m]
            st['agree'] += lost <= 1e-9; st['lost'].append(lost); st['secs'].append(dt)
            row.append(f'{m} {lost:.3f}' + (f' {dt:.1f}s' if m != 'solver' else ''))
        print(f"{i:2d} P{s['player']['cur']}/{s['player']['max']} F{s['fam']['cur']}/{s['fam']['max']} lines {len(top)} "
              f"ref {len(ref)} | " + ' | '.join(row), flush=True)
    ses.sort()
    print(f'reference: standard error per line median {ses[len(ses) // 2]:.4f} max {ses[-1]:.4f}')
    for m, st in stats.items():
        L, T = st['lost'], sorted(st['secs'])
        print(f"{m}: picks the reference-best {st['agree'] / len(L):.0%}, value lost mean {sum(L) / len(L):.4f} "
              f"max {max(L):.3f}, lost > 0.02 in {sum(x > 0.02 for x in L) / len(L):.0%}"
              + (f", time mean {sum(T) / len(T):.2f}s p90 {T[int(0.9 * (len(T) - 1))]:.2f}s max {T[-1]:.2f}s"
                 if m != 'solver' else ''), flush=True)


if __name__ == '__main__':
    main(*(int(x) for x in sys.argv[1:3]), *([sys.argv[3].split(',')] if len(sys.argv) > 3 else []))
