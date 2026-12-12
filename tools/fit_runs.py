"""Fit and evaluate the run model offline using decoded data.

Redirect collect 41 3500 and collect 72 3500 to separate ASCII files, then
pass both files to fit in that order. Compare policies on fresh paired runs
with compare 2201 600 and compare 3907 600. This compares the one-turn
playout policies, with identical shopping and bar policies on both sides.
The training distribution randomizes partial runs, not just fresh saves.
"""
import math
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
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
    return p


def simulate(p, target, seed, rows=None, fitted=False):
    rng = random.Random(seed)
    bar = False
    for _ in range(140 if p['CurrentGameLevel'] == 5 else 32):
        done = model.finished(p, target)
        if done is not None: return int(done)
        if rows is not None: rows.append(model.features(p))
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
        if not won:
            if not p['CurrentLP']: return int(target == 1)
            if rng.random() < g.s.get('trip_death_chance', 0): return int(target == 5)
            p['CurrentLP'] -= 1
        else:
            f = g.s['fam']
            if f['cur'] - f['max'] >= advisor.OVERKILL_MARGIN and routes.retreat_available(routes._p(p)):
                p['OneNightCount'] = p.get('OneNightCount', 0) + 1
            keys = set(p['OwnedKeyItemIDs'])
            if g.kiss_win and lv != 5: keys.add(model.FRAGMENT)
            if lv == 3 and w == 2: keys |= model.KEYS
            p.update(CurrentLevelWinCount=w+1, OwnedKeyItemIDs=sorted(keys))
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


if __name__ == '__main__' and (len(sys.argv) < 4 or sys.argv[1] not in ('collect', 'fit', 'compare')):
    sys.exit('Use collect SEED N, fit SAMPLE_A SAMPLE_B, or compare SEED N')
if __name__ == '__main__' and sys.argv[1] == 'collect':
    collect(int(sys.argv[2]), int(sys.argv[3]))


def fit(rows, group):
    # Ridge logistic regression by coordinate Newton updates, projecting resources
    # onto the monotone cone. Lower max is the explicit objective of route 6.
    if group == 0:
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
            if j in (1, 2, 3, 4) or (group == 0 and j in (8, 9, 10, 11, 13, 14, 15, 16, 17, 21)):
                new = min(new, 0) if group == 6 and j in (1, 2) else max(new, 0)
            z = [v + (new - beta[j]) * a for v, a in zip(z, x)]
            beta[j] = new
    beta[0] -= sum(m*v for m,v in zip(means, beta))
    return tuple(round(v, 6) for v in beta)


if __name__ == '__main__' and sys.argv[1] == 'fit':
    # Inputs are the redirected outputs of collect 41 3500 and collect 72 3500.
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


def compare(seed, n):
    import statistics
    rng = random.Random(seed)
    old, new, predictions = [], [], []
    for _ in range(n):
        p = start(rng, None)
        r = rng.getrandbits(48)
        predictions.append(model.run_value(p))
        old.append(simulate(p, None, r))
        new.append(simulate(p, None, r, fitted=True))
    for label, sample in [('predicted', predictions), ('old', old), ('new', new),
                          ('paired difference', [b-a for a,b in zip(old, new)])]:
        print(seed, label, n, statistics.mean(sample), statistics.stdev(sample)/math.sqrt(n))


if __name__ == '__main__' and sys.argv[1] == 'compare':
    compare(int(sys.argv[2]), int(sys.argv[3]))
