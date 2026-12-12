"""Run completion probabilities. Fit offline with tools/fit_runs.py, no live rollout tree."""
import math

import modes
import routes

FRAGMENT = 'KEY_GODDESS_FRAGMENT'
KEYS = {'KEY_SILVER', 'KEY_GOLD'}


def finished(p, target):
    """Assume the player takes available doors, paintings and final choices for the route."""
    level, w = p['CurrentGameLevel'], p['CurrentLevelWinCount']
    keys = p.get('OwnedKeyItemIDs') or ()
    # Once reached in a run, these are not offered again before a new run: the third One Night needs
    # !EndingReachedThisRun(2) (CS_EVENT_090_00), the door and close-Hell choices !EndingReachedThisRun(3 / 4 / 8)
    # (CS_EVENT_120_00). A Retry from the search keeps the run's list.
    if target in (2, 3, 4, 8) and target in (p.get('EndingIDsReachedThisRun') or ()): return False
    if target == 2 and p.get('OneNightCount', 0) >= 3: return True
    if target == 7:
        if 7 in (p.get('AchievedEndingIDs') or ()): return False
        if painting_stage(p) >= 3: return True
    if target in (3, 4, 8) and level > 3: return False
    if level == 3 and w >= 3 and KEYS.issubset(keys):
        cursed = sum(bool((p.get('AcquiredSoulCounts') or {}).get(i)) for i in routes.CURSED)
        if target == 3 and cursed < 3: return True
        if target == 4 and cursed == 3: return True
        if target == 8 and (FRAGMENT in keys or 3 in (p.get('AchievedEndingIDs') or ())): return True
    if level >= 4 and w >= (99 if level == 5 else 3):
        return target in (None, 0, 9, 10) if level == 4 else target in (None, 0, 11)
    return None


def advance(p, target):
    """Advance automatically when the chosen route no longer needs this level."""
    level = p['CurrentGameLevel']
    keys = set(p.get('OwnedKeyItemIDs') or ())
    if level == 3:
        if target in (2, 3, 4, 7, 8) or p['CurrentLevelWinCount'] < 3 or FRAGMENT not in keys:
            return p
    elif level > 3 or not modes.advance_condition_met(p):
        return p
    if level == 2: keys -= KEYS
    return dict(p, CurrentGameLevel=level + 1, CurrentLevelWinCount=0, OwnedKeyItemIDs=sorted(keys))


def features(p):
    lv, wins = p['CurrentGameLevel'], p.get('CurrentLevelWinCount') or 0
    keys = set(p.get('OwnedKeyItemIDs') or ())
    ranks = p.get('SkillItemRanks') or {}
    owned = p.get('AcquiredSoulCounts') or {}
    drinks = p.get('UnlockedDrinks') or ()
    passive = p.get('CachedPassiveTotals') or {}
    mx = modes.player_alcohol_max(p)
    return (1, (mx - 20) / 10, min(mx, 15) / 10, math.log1p(p.get('CurrentLP') or 0),
            math.log1p((p.get('CurrentCoins') or 0) / 50), lv == 1, lv == 2, lv == 3,
            min(wins, 3) / 3, lv == 4 and wins >= 2, FRAGMENT in keys,
            'DA_Drink_0070' in drinks, len(drinks) / 5, sum(ranks.values()) / 8,
            -(passive.get('RequiredAlcoholOffset') or 0), passive.get('FreeChangeCountBonus') or 0,
            passive.get('HandLimitBonus') or 0, modes.initial_hand_count(p),
            sum(bool(owned.get(i)) for i in routes.CURSED), p.get('OneNightCount') or 0,
            modes.is_hard(p), len(keys & KEYS), min(1, (p.get('CurrentPlayerLevel') or 1) / 20))


def group(target):
    return target if target in routes.ENDINGS else 0


def objective(p, target):
    if modes.is_challenge(p): return 11
    # Until Challenge is unlocked the prerequisite is route 10.
    return 10 if target == 11 else target


def painting_stage(p):
    # The next available painting identifies how far the sequence has gone.
    stage = p.get('PaintingStage', 0)
    for spot in (p.get('Search') or {}).get('spots') or ():
        index = {32: 0, 19: 1, 31: 2}.get(spot.get('id'))
        if index is not None: stage = max(stage, index + bool(spot.get('done')))
    return stage


def route_features(p, target):
    x = list(features(p))
    if target == 11:
        wins = p.get('CurrentLevelWinCount') or 0
        x[8] = wins / 99
        x[9] = math.log1p(max(0, 99 - wins))
    elif target == 7:
        x[9] = painting_stage(p)
    elif target in (5, 8):
        x[9] = (5 if target == 5 else 3) in (p.get('AchievedEndingIDs') or ())
    return story_features(x) if target in (0, None, 9, 10) else x


def paintings(p, won, retreat):
    # Room after night one or two, then restroom after a loss, then bar after a win.
    stage = painting_stage(p)
    if stage == 0 and retreat and p.get('OneNightCount') in (1, 2): return 1
    if stage == 1 and not won: return 2
    if stage == 2 and won: return 3
    return stage



def story_features(x):
    # Progress must not become a liability when keys are returned or the
    # level counter resets. Use completed stages instead of level intercepts.
    a = list(x)
    a[8] = (3 - 3*x[5] - 2*x[6] - x[7] + x[8]) / 4
    a[5] = a[6] = a[7] = a[9] = a[21] = 0
    return a


def run_value(prog, target=None):
    """Probability at the start of a showdown, after the last shop."""
    target = objective(prog, prog.get('route') if target is None else target)
    p = dict(CurrentGameLevel=1, CurrentLevelWinCount=0)
    p.update(prog)
    done = finished(p, target)
    if done is not None: return float(done)
    p = advance(p, target)
    x = route_features(p, target)
    beta = WEIGHTS[group(target)]
    z = sum(a*b for a, b in zip(x, beta))
    return 1 / (1 + math.exp(-max(-40, z)))



def enabled(p):
    # Partial snapshots without a run state are also used by replay tools.
    return bool(p and p.get('CurrentGameLevel') and p.get('CurrentLP') is not None
                and p.get('CurrentAlcoholMax'))


def after(p, target, result, kiss=False, overkill=False):
    """State entering the next search visit, or a terminal probability."""
    if result == 'self_destruct': return float(target == 6)
    if result == 'draw': return dict(p)
    if result == 'loss' and not p['CurrentLP']: return float(target == 1)
    q = dict(p)
    q.pop('ActiveRoundTotals', None)
    if result == 'loss':
        q['CurrentLP'] -= 1
        if target == 7: q['PaintingStage'] = paintings(q, False, False)
        return q
    level = p['CurrentGameLevel']
    n = q['CurrentLevelWinCount'] = p.get('CurrentLevelWinCount', 0) + 1
    keys = set(p.get('OwnedKeyItemIDs') or ())
    if kiss and level != 5: keys.add(FRAGMENT)
    retreat = overkill and routes.retreat_available(routes._p(p))
    if retreat:
        q['OneNightCount'] = (p.get('OneNightCount') or 0) + 1
    if target == 7: q['PaintingStage'] = paintings(q, True, retreat)
    if n >= 3:
        if level == 3: keys |= KEYS
        if level in (1, 2):
            keys.add('KEY_SILVER' if level == 1 else 'KEY_GOLD')
    q['OwnedKeyItemIDs'] = sorted(keys)
    done = finished(q, target)
    return float(done) if done is not None else advance(q, target)


class Forecast:
    """One per progress state. Precompute all but the max and coin terms."""
    def __init__(self, p, route, policy=False):
        self.p, self.route = p, objective(p, route)
        import game
        self.mult = modes.level_data(p['CurrentGameLevel'], game._k()).get('VictoryCoinMultiplier') or 0
        self.bonus = game.main_rule('OverkillCoinPerAlcohol', 5)
        self.curves = {}
        self.beta = WEIGHTS[group(self.route)]
        # XP already counted this showdown (CurrentRunAlcoholConsumed) is awarded at the growth screen with the rest
        self.xp0 = (p.get('CurrentTotalXP') or 0) + (p.get('CurrentRunAlcoholConsumed') or 0)
        self.level0 = p.get('CurrentPlayerLevel') or 1
        # Keep the one-turn rollout policy fixed when fitting its completion
        # probability. Search always judges the resulting endpoint with this
        # forecast, even when the rollout uses a different local policy.
        if policy:
            self.beta = POLICY_WEIGHTS[self.route]
            self.policy = self
        elif self.route in POLICY_WEIGHTS:
            self.policy = Forecast(p, self.route, policy=True)
        elif self.route in (1, 5, 6):
            self.policy = None  # direct pursuit of the loss or Cool Off condition
        else:
            self.policy = self

    def levels(self, xp):
        """Player levels the growth screen adds after this showdown for xp more intoxication gained in it."""
        if xp <= 0 or self.p.get('CurrentTotalXP') is None: return 0
        p = self.p
        return max(0, modes.player_level_for_xp(modes.effective_xp(self.xp0 + xp, p), modes.is_hard(p)) - self.level0)

    def curve(self, result, kiss, overkill, gained=0):
        q = after(self.p, self.route, result, kiss, overkill)
        if isinstance(q, float): return q
        if gained and result != 'draw':
            q = modes.apply_level(q, (q.get('CurrentPlayerLevel') or 1) + gained)
        x = route_features(q, self.route)
        intercept = sum(self.beta[i]*x[i] for i in range(len(x)) if i not in (1, 2, 4))
        return intercept, modes.player_alcohol_max(q)

    def value(self, result, coins, lost=0, kiss=False, overkill=False, trip=0, xp=0):
        key = result, kiss, overkill, self.levels(xp) if xp else 0
        curve = self.curves.get(key)
        if curve is None:
            curve = self.curves[key] = self.curve(*key)
        if isinstance(curve, float): return curve
        z, mx = curve
        mx = max(1, mx - lost)
        b = self.beta
        z += b[1]*(mx-20)/10 + b[2]*min(mx, 15)/10 + b[4]*math.log1p(max(0, coins)/50)
        v = 1 / (1 + math.exp(-max(-40, z)))
        return (1-trip)*v + trip*(self.route == 5) if trip else v


def forecast(p, route=None):
    """Reuse within the overlay and each playout worker. Progress snapshots are immutable."""
    global _last
    route = objective(p, route)
    cached = _last
    if cached is None or cached.p is not p or cached.route != route:
        cached = _last = Forecast(p, route)
    return cached


_last = None

# Projected logistic coefficients. Row 0 is ordinary story completion.
# Each other row was fitted separately to the matching route's outcomes.
# Training assumes the player takes available scripted choices for the route.
WEIGHTS = {
    0: (-1.163884, 0.32064, 0.742129, 0.693918, 0.009147, 0.0, 0.0, 0.0, 0.0, 0.0, 0.010076, 0.011939, 0.185073, 0.079664, 0.0, 0.006698, 0.0, 0.057913, -0.099428, 0.0, -1.277801, 0.0, -0.109089),
    1: (3.573731, 0.0, 0.004449, 0.0, 0.058703, -0.060629, 0.048175, 0.000116, 0.031106, -0.02483, 0.056774, -0.018013, 0.019402, -0.002409, 0.0, 0.029748, 0.0, 0.08247, 0.029748, 0.0, 0.048868, 0.048175, 0.026519),
    2: (-0.979467, 0.560698, 0.419445, 0.484359, 0.043254, 1.404914, 0.747291, 1.191898, 0.116514, -0.773217, -1.04847, -0.050291, 0.071062, 0.056827, 0.0, -0.015112, 0.0, -0.155099, -0.01499, 0.193426, -0.347599, 0.747291, -0.102833),
    3: (1.405646, 0.854277, 0.331556, 0.68625, 0.035543, 0.152261, -0.085147, -0.067114, 0.042407, 0.0, 0.09068, -0.024168, 0.063645, 0.010953, 0.0, 0.206143, 0.0, 0.022781, 0.206141, 0.0, -0.229933, -0.085147, 0.03222),
    4: (-2.472311, 0.0, 0.103092, 2.067055, 0.001384, -0.046115, -0.014369, 0.060517, 0.127321, 0.0, -0.070462, -0.015897, 0.018482, 0.019177, 0.0, 0.345251, 0.0, -0.336188, 0.340284, 0.0, 0.206782, -0.01437, -0.271879),
    5: (-0.978897, 0.081144, 0.037288, 0.929154, 0.052534, 0.224391, 0.033244, -0.050113, 0.026775, -1.413874, -0.157838, -0.099566, 0.028709, 0.043496, 0.0, 0.00823, 0.0, -0.255612, 0.008198, 0.0, -0.203131, 0.033244, -0.139842),
    6: (-2.168822, -0.011302, -0.029372, 0.413702, 0.077245, 0.266402, 0.122062, 0.016423, 0.092044, -0.18564, -0.332031, -0.108276, -0.000818, -0.021391, 0.0, -0.030922, 0.0, 0.020229, -0.030911, 0.0, -0.013656, 0.122062, -0.027749),
    7: (-1.382702, 0.444595, 0.317973, 1.134331, 0.046749, 0.991218, 0.556803, 0.798391, -0.247206, 0.693681, -0.798511, -0.051178, 0.164767, 0.083414, 0.0, 0.039787, 0.0, -0.20881, 0.039581, 0.313011, -0.359475, 0.556803, -0.206542),
    8: (0.282696, 0.094512, 0.462274, 0.556428, 0.026956, 0.066755, -0.112251, 0.045496, 0.004334, 0.404537, 0.518936, 0.178142, 0.149446, -0.02845, 0.0, 0.03667, 0.0, 0.234954, 0.036669, 0.0, 0.030311, -0.112251, 0.006089),
    9: (-0.760611, 0.384312, 0.357871, 0.54028, 0.018125, 0.0, 0.0, 0.0, 0.0, 0.0, 0.055384, 0.088964, 0.161957, 0.054752, 0.0, 0.001649, 0.0, 0.0573, -0.092521, 0.0, -0.697935, 0.0, -0.114828),
    10: (-0.85923, 0.447424, 0.378491, 0.606165, 0.043492, 0.0, 0.0, 0.0, 0.0, 0.0, 0.019841, 0.056416, 0.082968, 0.04185, 0.0, 0.0, 0.0, 0.038877, -0.166418, 0.0, -0.848701, 0.0, -0.019593),
    11: (1.273055, 0.822242, 0.036043, 0.689169, 0.092412, 0.0, 0.0, 0.0, -0.909066, 0.266595, 0.0, -0.019727, -0.024939, -0.01797, 0.0, -0.065094, 0.0, -0.973882, -0.061619, 0.0, 0.0, 0.0, -0.567483),
}


# First pass fit used during the second pass of policy evaluation.
POLICY_WEIGHTS = {
    2: (-1.284874, 0.42871, 0.308956, 0.153541, 0.084727, 1.078001, 0.569052, 0.857043, 0.052408, -0.61482, -0.80015, 0.04749, 0.053063, 0.071071, 0.0, -0.014328, 0.0, 0.056307, -0.014297, 0.382677, -0.111254, 0.569051, -0.03207),
    4: (-4.102784, 0.0, 0.0, 0.296681, 0.055561, -0.112542, -0.078101, 0.190643, 0.05075, 0.0, 0.051061, 0.032957, -0.064738, -0.048106, 0.0, 0.209949, 0.0, 0.037121, 0.209949, 0.0, 0.236075, -0.078101, 0.017914),
    7: (-3.484942, 0.051227, 0.083372, 0.387013, 0.029599, 0.055521, 0.112701, 0.139847, -0.066276, 1.908842, -0.156557, -0.054701, 0.000279, -0.00587, 0.0, -0.011722, 0.0, -0.047641, -0.011716, 0.248892, -0.029885, 0.112701, -0.051464),
}


def for_state(s, p):
    if s.get('run_model') is False or not enabled(p): return None
    target = s.get('route') or {'lose': 1, 'overkill': 2, 'lose_overkill': 5, 'cool_off': 6}.get(s.get('goal'))
    return forecast(p, target)


# ---------- the one coin model ----------
# Coins are valued by what they do to the run forecast: every price, payout, soul, skip, swap and Change compares
# run_value with and without the coins. Only a snapshot without a run state (replays, partial tests) falls back to
# the per-coin table below, in showdown-win units.
FALLBACK_COIN_WORTH = ((900, 0.00005), (600, 0.0002), (300, 0.0005), (0, 0.001))   # near the 999 cap coins are wasted


def coin_backend(coins, prog, target=None, k=None):
    """Marginal run probability per coin at this balance (the derivative of run_value in coins)."""
    p = dict(prog or {}, CurrentCoins=coins)
    v = run_value(p, target)
    b = WEIGHTS[group(objective(p, target))][4]
    return v * (1 - v) * b / (50 + coins)


def coin_worth(coins, prog=None, target=None):
    """Value of one more coin at this balance: run probability, or win units without a run state."""
    if enabled(prog): return coin_backend(coins, prog, target)
    return next(w for floor, w in FALLBACK_COIN_WORTH if coins >= floor)


def coin_value(coins, delta, prog=None, target=None):
    """Value of changing the balance from coins by delta (negative = spending), capped to 0..999 like the game.
    Run probability with a run state, else the fallback table integrated coin by coin (showdown-win units)."""
    new = min(modes.MAX_COINS, max(0, coins + delta))
    if new == coins: return 0.0
    if enabled(prog):
        return run_value(dict(prog, CurrentCoins=new), target) - run_value(dict(prog, CurrentCoins=coins), target)
    lo, hi = sorted((coins, new))
    total, edges = 0.0, sorted({lo, hi} | {f for f, _ in FALLBACK_COIN_WORTH if lo < f < hi})
    for a, b in zip(edges, edges[1:]):
        total += (b - a) * coin_worth(a)
    return total if new > coins else -total


def max_point_value(prog, route=None, **options):
    """Difference after winning the current showdown, excluding its own smaller max."""
    if not enabled(prog): return None
    f = forecast(prog, route)
    coins = prog.get('CurrentCoins') or 0
    return f.value('win', coins) - f.value('win', coins, 1)


def outcome(ctx, pc, pm, fc, cards):
    """Map run probabilities to the solver's leaf scale using this showdown's endpoints."""
    import advisor
    import planner
    f = ctx.run
    coins = ctx.coins - ctx.trick_cost * len(cards)
    margin = fc - ctx.F['max']
    lost = pc >= pm
    result = ('draw' if lost else 'win') if margin >= 0 else 'loss'
    if margin >= 0:
        reward = f.mult * (fc + pc) + (f.bonus * margin if margin >= advisor.OVERKILL_MARGIN else 0)
        coins = min(modes.MAX_COINS, coins + math.floor(reward * planner.gain_multiplier(ctx.s)))
    trip = advisor.trip_death_chance(f.p) if result == 'loss' and pc-pm >= advisor.OVERKILL_MARGIN else 0
    xp = max(0, pc - ctx.P['cur'])   # this turn's drink (the line's context is after its Cool Offs)
    if result == 'draw':
        # The next decision is a fresh showdown. Use the same leaf estimate
        # as nonterminal boards, with the restarted counters and retained max.
        chance = min(1., max(0., (400 + advisor.leaf(ctx, 0, pm, 0)) / 600))
        win = f.value('win', coins, ctx.spent + ctx.perm_lost, xp=xp)
        retry = f.value('loss', coins, ctx.spent + ctx.perm_lost, xp=xp)
        return (retry + chance*(win-retry) - ctx.low)*ctx.scale - 400
    v = f.value(result, coins, ctx.spent + ctx.perm_lost, ctx.kiss_used or 9 in cards,
                margin >= advisor.OVERKILL_MARGIN, trip, xp)
    return (v - ctx.low) * ctx.scale - 400


def leaf_cost(ctx, count):
    """Linearize nonterminal cost in log odds to avoid division by a tiny retry spread.

    Use the smooth max slope here. The terminal forecast also accounts for the kink
    below 15. The scale converts log odds to the policy's leaf points.
    """
    b = ctx.run.beta
    spend = ctx.trick_cost * count
    return 750 * (b[1] * ctx.perm_lost / 10 + b[4] * math.log1p(spend / (50 + max(0, ctx.coins - spend))))


def summary(prog, target=None, snapshot=None):
    """Short pre-showdown estimate or conditional stake at current resources."""
    if not enabled(prog): return ''
    if target == 11 and not modes.is_challenge(prog): return ''
    if snapshot is None:
        label = 'Route' if target else 'Run'
        return f'{label} success ~{run_value(prog, target):.0%}'
    f = forecast(prog, target)
    coins = snapshot.get('coins', prog.get('CurrentCoins') or 0)
    win = f.value('win', coins, kiss=snapshot.get('kiss_used') or snapshot.get('kiss_done', False))
    loss = f.value('loss', coins)
    label = 'Route' if target else 'Run'
    return f'{label} odds ~{win:.0%} after win / {loss:.0%} after loss'
