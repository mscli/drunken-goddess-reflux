"""Fit and evaluate the run model offline using decoded data.

Row zero keeps the original story fit. For the other rows, redirect
routes 510000 1600 1 2 3 4 5 6 7 8 9 10 and routes 510000 4800 11 to
separate ASCII files and pass both paths to fit. Rows 2, 4 and 7 from that
fit are rollout policies. Refit their forecasts with refit 720000 2400 2 4 7
and fit on that sample. Compare policies on fresh
paired story starts with compare 300000 16000. This compares the one-turn
playout policies, with identical shopping and bar policies on both sides.
The training distribution randomizes partial runs, not just fresh saves.
"""
import math
import os
import statistics
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import playouts
import advisor
import game
import knowledge
import modes
import routes
import runmodel as model
import souls

K = knowledge.load()


def shop(p, won, route, rng):
    offers = souls.pool_odds(p, won, K)
    ids = [sid for _, sid in offers['fixed']]
    weights = {**offers['unique_prob'], **offers['common_prob']}
    for _ in range(offers['slots']):
        if not weights: break
        sid = rng.choices(list(weights), list(weights.values()))[0]
        ids.append(sid)
        if sid in offers['unique_prob']: del weights[sid]
    # Prioritize the fragment unlock, then lasting upgrades. Keep a Change reserve.
    for sid in sorted(ids, key=lambda i: (i != 'SOULS_UNIQUE_LUST01', i in offers['common_prob'])):
        if sid == 'SOULS_UNIQUE_ICE03' and route != 4: continue
        d = K['souls'][sid]
        cost = souls.cost(d, p, K)
        reserve = 50 if sid in weights or sid in offers['unique_prob'] else 0
        if sid == 'SOULS_UNIQUE_LUST01': reserve = 0
        if p['CurrentCoins'] >= cost + reserve and souls.available(d, p, K, won):
            p = souls.apply_soul(p, d, K)
            p['CurrentCoins'] -= cost
    return p


def start(rng, target):
    lv = rng.randint(1, 4)
    pl = rng.randint(1, 16)
    row = modes.PLAYER_LEVELS[pl - 1]
    hard = rng.random() < 0.15
    keys = ['KEY_SILVER'] if lv == 2 else []
    if lv == 4 or rng.random() < 0.3: keys.append(model.FRAGMENT)
    p = dict(CurrentGameLevel=lv, CurrentLevelWinCount=rng.randrange(3), CurrentPlayerLevel=pl,
             CurrentAlcoholMax=row[3], PersistentAlcoholMaxBonus=rng.randint(4 if target != 6 else 2, 32) - row[3],
             CurrentTotalXP=sum(r[2 if hard else 1] for r in modes.PLAYER_LEVELS[:pl]),
             CurrentLP=rng.randrange(4), BaseHandLimit=row[5], CurrentCoins=rng.randrange(1000),
             OwnedKeyItemIDs=keys, UnlockedDrinks=['DA_Drink_0010', 'DA_Drink_0020'],
             SkillItemRanks={'1': rng.randrange(3), '2': rng.randrange(3), '3': rng.randrange(3)},
             OneNightCount=rng.randrange(3) if target == 2 else 0, hard=hard)
    for i in rng.sample(['LUST', 'PRIDE', 'WRATH', 'SLOTH', 'GREED', 'GLUTTONY'], rng.randrange(5)):
        p = souls.apply_soul(p, K['souls']['SOULS_UNIQUE_' + i + '01'], K)
    for i in range(rng.randrange(3)):
        p = souls.apply_soul(p, K['souls']['SOULS_UNIQUE_ICE0' + str(i+1)], K)
    if target == 11:
        wins = rng.choice([0, rng.randrange(99), rng.randrange(85, 99), 98])
        p.update(CurrentGameLevel=5, CurrentLevelWinCount=wins,
                 OwnedKeyItemIDs=[], hard=True, CurrentTotalXP=sum(r[2] for r in modes.PLAYER_LEVELS[:pl]))
        if wins:
            # Mature runs have had time to level up and acquire permanent upgrades.
            for _ in range(rng.randrange(min(12, wins)+1)):
                p = shop(dict(p, CurrentCoins=rng.randrange(200, 1000)), True, target, rng)
            pl = min(20, pl + wins//5)
            row = modes.PLAYER_LEVELS[pl-1]
            p.update(CurrentTotalXP=sum(r[2] for r in modes.PLAYER_LEVELS[:pl]),
                     CurrentPlayerLevel=pl, CurrentAlcoholMax=row[3], BaseHandLimit=row[5],
                     PersistentAlcoholMaxBonus=rng.randint(8, 99) - row[3]
                     - (p.get('CachedPassiveTotals') or {}).get('AlcoholMaxBonus', 0),
                     CurrentCoins=rng.randrange(1000))
    if target in (3, 4, 8) and lv == 4:
        p.update(CurrentGameLevel=3, CurrentLevelWinCount=2)
    if target == 7:
        p['PaintingStage'] = rng.randrange(3)
        p['OneNightCount'] = int(p['PaintingStage'] > 0)
    if target in (5, 8) and rng.randrange(2): p['AchievedEndingIDs'] = [5 if target == 5 else 3]
    return p


def simulate(p, target, seed, rows=None, fitted=False):
    rng = random.Random(seed)
    bar = False
    for _ in range(140 if p['CurrentGameLevel'] == 5 else 32):
        done = model.finished(p, target)
        if done is not None: return int(done)
        if rows is not None and not rows: rows.append(model.route_features(p, target) if target not in (0, None, 9, 10) else model.features(p))
        lv, w = p['CurrentGameLevel'], p['CurrentLevelWinCount']
        s = souls._build_start_snap(p, lv, w, modes.fam_alcohol_max(p, K), target, bar, K)
        s.update(route=target, run_model=fitted)
        g = game.Game(s, p, rng=rng)
        souls._setup_starting_hand(g, rng, p)
        result = g.play()
        if result == 'self_destruct': return int(target == 6)
        won = result == 'win'
        p = dict(p, CurrentCoins=g.s['coins'], PersistentAlcoholMaxBonus=p['PersistentAlcoholMaxBonus'] - g.perm_lost)
        if result == 'draw': continue
        retreat = False
        if not won:
            if not p['CurrentLP']: return int(target == 1)
            if rng.random() < g.s.get('trip_death_chance', 0): return int(target == 5)
            p['CurrentLP'] -= 1
        else:
            f = g.s['fam']
            if f['cur'] - f['max'] >= advisor.OVERKILL_MARGIN and routes.retreat_available(routes._p(p)):
                retreat = True
                p['OneNightCount'] = p.get('OneNightCount', 0) + 1
            keys = set(p['OwnedKeyItemIDs'])
            if g.kiss_win and lv != 5: keys.add(model.FRAGMENT)
            if lv == 3 and w == 2: keys |= model.KEYS
            p.update(CurrentLevelWinCount=w+1, OwnedKeyItemIDs=sorted(keys))
        if target == 7: p['PaintingStage'] = model.paintings(p, won, retreat)
        # Final intoxication approximates accumulated XP when a card removed alcohol.
        old = p['CurrentPlayerLevel']
        p['CurrentTotalXP'] += g.s['player']['cur']
        pl = modes.player_level_for_xp(p['CurrentTotalXP'], modes.is_hard(p))
        if pl > old:
            row = modes.PLAYER_LEVELS[pl - 1]
            p.update(CurrentPlayerLevel=pl, CurrentAlcoholMax=row[3], BaseHandLimit=row[5],
                     CurrentLP=p['CurrentLP'] + row[6] - modes.PLAYER_LEVELS[old-1][6])
        p.pop('ActiveRoundTotals', None)
        done = model.finished(p, target)
        if done is not None: return int(done)
        p = model.advance(shop(p, won, target, rng), target)
        if won and lv == 5 and w >= 60:  # build up first, then skip the hardest fights
            skips = modes.challenge_skip_options(p, K)
            if skips:
                count, cost = max(skips)
                p.update(CurrentCoins=p['CurrentCoins']-cost, CurrentLevelWinCount=w+1+count)
        bar = won and modes.player_alcohol_max(p) >= 10
    return 0


def collect(seed, n):
    rng = random.Random(seed)
    for i in range(n):
        target = rng.choice([None] * 8 + [1, 2, 3, 4, 5, 6])
        rows = []
        y = simulate(start(rng, target), target, rng.getrandbits(48), rows)
        for row in rows[:1]:  # later visits overrepresent stalled runs
            print(model.group(target), y, *map(float, row), flush=True)


if __name__ == '__main__' and (len(sys.argv) < (3 if sys.argv[1:2] == ['fit'] else 4) or sys.argv[1] not in ('collect', 'fit', 'compare', 'routes', 'refit')):
    sys.exit('Use routes or refit SEED N [IDs...], collect SEED N, fit SAMPLE..., or compare SEED N')
if __name__ == '__main__' and sys.argv[1] == 'collect':
    collect(int(sys.argv[2]), int(sys.argv[3]))


def fit(rows, group):
    # Ridge logistic regression by coordinate Newton updates, projecting resources
    # onto the monotone cone. Lower max is the explicit objective of route 6.
    if group in (0, 9, 10):
        rows = [(r[0], *model.story_features(r[1:])) for r in rows]
    y = [r[0] for r in rows]
    cols = list(zip(*(r[1:] for r in rows)))
    means = [0.] + [sum(c)/len(c) for c in cols[1:]]
    cols = [[a-m for a in c] for c, m in zip(cols, means)]
    beta = [0.] * len(cols)
    z = [0.] * len(rows)
    for _ in range(16):
        for j, x in enumerate(cols):
            prob = [1 / (1 + math.exp(-v)) for v in z]
            gradient = sum(a * (b - p) for a, b, p in zip(x, y, prob))
            hessian = sum(a*a*p*(1-p) for a, p in zip(x, prob))
            ridge = 0.1 if j == 0 else 8
            new = beta[j] + (gradient - ridge * beta[j]) / (hessian + ridge)
            if j in (1, 2, 3, 4) or (group in (0, 9, 10) and j in (8, 9, 10, 11, 13, 14, 15, 16, 17, 21)):
                new = min(new, 0) if group == 6 and j in (1, 2) else max(new, 0)
            z = [v + (new - beta[j]) * a for v, a in zip(z, x)]
            beta[j] = new
    beta[0] -= sum(m*v for m,v in zip(means, beta))
    return tuple(round(v, 6) for v in beta)


if __name__ == '__main__' and sys.argv[1] == 'fit':
    # One row per randomized start avoids overweighting stalled runs.
    data = {}
    for path in sys.argv[2:]:
        with open(path, encoding='ascii') as f:
            for line in f:
                group, *row = line.split()
                data.setdefault(int(group), []).append(tuple(map(float, row)))
    for group, rows in sorted(data.items()):
        # Average projected fits to dampen resource slopes near the constraint.
        fits = [fit(rows[i::6], group) for i in range(6)]
        beta = tuple(round(sum(c)/len(c), 6) for c in zip(*fits))
        print(f'    {group}: {beta},', flush=True)


def pair(seed):
    playouts._below_normal()
    rng = random.Random(seed)
    p = start(rng, None)
    r = rng.getrandbits(48)
    return simulate(p, None, r), simulate(p, None, r, fitted=True)


def parallel(fn, jobs):
    # Use the same Windows spawn pool and worker priority as the live advisor.
    count = min(playouts.worker_count(), max(1, (os.cpu_count() or 1) // 2))
    playouts._start(count)
    if playouts._pool is None: return list(map(fn, jobs))
    return list(playouts._pool.map(fn, jobs, chunksize=8))


def compare(seed, n):
    results = parallel(pair, range(seed, seed+n))
    for part in range(5):
        subset = results[part::4] if part < 4 else results
        if len(subset) < 2: continue
        old, new = zip(*subset)
        for label, sample in [('old', old), ('new', new),
                              ('difference', [b-a for a,b in subset])]:
            print(part, label, len(sample), sum(sample), statistics.mean(sample),
                  statistics.stdev(sample)/math.sqrt(len(sample)))


if __name__ == '__main__' and sys.argv[1] == 'compare':
    compare(int(sys.argv[2]), int(sys.argv[3]))


def route_sample(job):
    target, seed, fitted = job
    rng = random.Random(seed)
    rows = []
    p = start(rng, target)
    y = simulate(p, target, rng.getrandbits(48), rows, fitted=fitted)
    return (target, y, *map(float, rows[0])) if rows else None


if __name__ == '__main__' and sys.argv[1] in ('routes', 'refit'):
    seed, n = map(int, sys.argv[2:4])
    targets = list(map(int, sys.argv[4:])) or routes.ENDINGS
    jobs = ((target, seed + 11*i + target, sys.argv[1] == 'refit') for i in range(n) for target in targets)
    for row in parallel(route_sample, jobs):
        if row: print(*row)
