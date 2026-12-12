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
    if target in (2, 7) and p.get('OneNightCount', 0) >= (3 if target == 2 else 1):
        return True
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
    if target in (2, 7): return 2
    if target in (3, 8): return 3
    return target if target in (1, 4, 5, 6) else 0



def story_features(x):
    # Progress must not become a liability when keys are returned or the
    # level counter resets. Use completed stages instead of level intercepts.
    a = list(x)
    a[8] = (3 - 3*x[5] - 2*x[6] - x[7] + x[8]) / 4
    a[5] = a[6] = a[7] = a[9] = a[21] = 0
    return a


def run_value(prog, target=None):
    """Probability at the start of a showdown, after the last shop."""
    target = prog.get('route') if target is None else target
    p = dict(CurrentGameLevel=1, CurrentLevelWinCount=0)
    p.update(prog)
    done = finished(p, target)
    if done is not None: return float(done)
    p = advance(p, target)
    x = features(p) if group(target) else story_features(features(p))
    beta = WEIGHTS[group(target)]
    z = sum(a*b for a, b in zip(x, beta))
    probability = 1 / (1 + math.exp(-max(-40, z)))
    if p['CurrentGameLevel'] == 5:
        # Extrapolate in blocks of three fights from hard-mode final-level runs.
        probability **= (99 - p['CurrentLevelWinCount']) / 3
    return probability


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
        return q
    level = p['CurrentGameLevel']
    n = q['CurrentLevelWinCount'] = p.get('CurrentLevelWinCount', 0) + 1
    keys = set(p.get('OwnedKeyItemIDs') or ())
    if kiss and level != 5: keys.add(FRAGMENT)
    if overkill and routes.retreat_available(routes._p(p)):
        q['OneNightCount'] = (p.get('OneNightCount') or 0) + 1
    if n >= 3:
        if level == 3: keys |= KEYS
        if level in (1, 2):
            keys.add('KEY_SILVER' if level == 1 else 'KEY_GOLD')
    q['OwnedKeyItemIDs'] = sorted(keys)
    done = finished(q, target)
    return float(done) if done is not None else advance(q, target)


class Forecast:
    """One per progress state. Precompute all but the max and coin terms."""
    def __init__(self, p, route):
        self.p, self.route = p, route
        import game
        self.mult = modes.level_data(p['CurrentGameLevel'], game._k()).get('VictoryCoinMultiplier') or 0
        self.bonus = game.main_rule('OverkillCoinPerAlcohol', 5)
        self.curves = {}
        self.beta = WEIGHTS[group(route)]

    def curve(self, result, kiss, overkill):
        q = after(self.p, self.route, result, kiss, overkill)
        if isinstance(q, float): return q
        x = features(q) if group(self.route) else story_features(features(q))
        intercept = sum(self.beta[i]*x[i] for i in range(len(x)) if i not in (1, 2, 4))
        power = (99-(q.get('CurrentLevelWinCount') or 0)) / 3 if q['CurrentGameLevel'] == 5 else 1
        return intercept, modes.player_alcohol_max(q), power

    def value(self, result, coins, lost=0, kiss=False, overkill=False, trip=0):
        key = result, kiss, overkill
        curve = self.curves.get(key)
        if curve is None:
            curve = self.curves[key] = self.curve(*key)
        if isinstance(curve, float): return curve
        z, mx, power = curve
        mx = max(1, mx - lost)
        b = self.beta
        z += b[1]*(mx-20)/10 + b[2]*min(mx, 15)/10 + b[4]*math.log1p(max(0, coins)/50)
        v = (1 / (1 + math.exp(-max(-40, z)))) ** power
        return (1-trip)*v + trip*(self.route == 5) if trip else v


def forecast(p, route=None):
    """Reuse within the overlay and each playout worker. Progress snapshots are immutable."""
    global _last
    cached = _last
    if cached is None or cached.p is not p or cached.route != route:
        cached = _last = Forecast(p, route)
    return cached


_last = None

# Projected logistic coefficients in features() order. The shared door and
# room models estimate prerequisites. Choice and painting execution are
# assumed successful. Challenge mode extrapolates from hard story fights.
WEIGHTS = {
    0: (-1.163884, 0.32064, 0.742129, 0.693918, 0.009147, 0.0, 0.0, 0.0, 0.0, 0.0, 0.010076, 0.011939, 0.185073, 0.079664, 0.0, 0.006698, 0.0, 0.057913, -0.099428, 0.0, -1.277801, 0.0, -0.109089),
    1: (3.708965, 0.027089, 0.001372, 0.0, 0.054795, 0.008771, 0.020385, 0.00283, 0.010239, -0.022455, -0.010278, 0.010666, 0.000677, -0.022033, 0.0, -0.002282, 0.0, 0.012506, -0.002282, 0.0, 0.027571, 0.020385, 0.001577),
    2: (-1.029697, 0.261692, 0.139663, 0.13483, 0.021671, 0.34442, 0.24009, 0.445153, -0.010841, -0.305147, -0.441899, 0.03404, 0.03792, 0.004959, 0.0, 0.064648, 0.0, -0.047921, 0.064648, 0.449378, -0.073246, 0.24009, -0.014337),
    3: (0.27927, 0.194751, 0.148954, 0.158922, 0.068188, 0.53506, 0.284444, 0.526158, 0.021303, -0.408311, -0.678025, -0.005692, 0.013456, -0.016591, 0.0, -0.010097, 0.0, -0.031476, -0.010097, 0.0, -0.089183, 0.284444, -0.020387),
    4: (-4.34661, 0.013016, 0.005267, 0.042796, 0.049172, -0.001632, -0.003917, 0.041055, 0.024432, -0.00942, 0.008779, 0.008465, 0.008615, 0.002557, 0.0, 0.062065, 0.0, 0.04249, 0.062065, 0.0, 0.034131, -0.003917, 0.011553),
    5: (-0.773984, 0.092441, 0.067505, 0.869773, 0.130032, 0.21728, 0.014324, -0.086382, 0.063156, -0.090947, 0.003044, -0.05614, -0.046263, 0.016433, 0.0, -0.05188, 0.0, -0.156257, -0.05188, 0.0, -0.087614, 0.014324, -0.067108),
    6: (-2.528888, -0.094135, -0.012583, 0.20791, 0.065554, 0.126478, 0.067535, -0.023372, 0.036682, -0.045449, -0.172545, -0.068683, 0.036145, 0.021041, 0.0, 0.073673, 0.0, 0.011638, 0.073673, 0.0, -0.051235, 0.067535, 0.005668),
}


def for_state(s, p):
    if s.get('run_model') is False or not enabled(p): return None
    target = s.get('route') or {'lose': 1, 'overkill': 2, 'lose_overkill': 5, 'cool_off': 6}.get(s.get('goal'))
    return forecast(p, target)


def coin_backend(coins, prog, target=None, k=None):
    """Marginal probability per coin for economy.set_backend."""
    p = dict(prog or {}, CurrentCoins=coins)
    v = run_value(p, target)
    b = WEIGHTS[group(target)][4]
    return v * (1 - v) * b / (50 + coins)


# The shared economy module can be installed independently of the solver.
try:
    import economy
except ModuleNotFoundError as e:
    if e.name != 'economy': raise
else:
    economy.set_backend(coin_backend)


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
    if result == 'draw':
        # The next decision is a fresh showdown. Use the same leaf estimate
        # as nonterminal boards, with the restarted counters and retained max.
        chance = min(1., max(0., (400 + advisor.leaf(ctx, 0, pm, 0)) / 600))
        win = f.value('win', coins, ctx.spent + ctx.perm_lost)
        retry = f.value('loss', coins, ctx.spent + ctx.perm_lost)
        return (retry + chance*(win-retry) - ctx.low)*ctx.scale - 400
    v = f.value(result, coins, ctx.spent + ctx.perm_lost, ctx.kiss_used or 9 in cards,
                margin >= advisor.OVERKILL_MARGIN, trip)
    return (v - ctx.low) * ctx.scale - 400


def leaf_cost(ctx, count):
    """Linearize nonterminal cost in log odds to avoid division by a tiny retry spread.

    Use the smooth max slope here. The terminal forecast also accounts for the kink
    below 15. The scale converts log odds to the policy's leaf points.
    """
    b = ctx.run.beta
    spend = ctx.trick_cost * count
    return 750 * (b[1] * ctx.perm_lost / 10 + b[4] * math.log1p(spend / (50 + max(0, ctx.coins - spend))))
