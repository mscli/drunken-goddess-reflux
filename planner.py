"""Decisions around the glass pick: whether a drink Change (reroll) is worth its cost, and whether to pay to
change the rule Femme offers. Rule severities are estimates (marked est.); costs and the rule pool come from
the game data (knowledge.json) and the live state."""

import bisect, math
from ctypes import c_float
from functools import lru_cache
import advisor, knowledge, modes

ABILITY_NAMES = {'MultiplyGlassAlcohol': 'Double/Triple', 'FamDrinkReducesAlcohol': "Demon's Decree",
                 'OverkillOnlyFinish': 'Last Call', 'PlayerMaxDownUnlessStronger': "Femme's Blessing",
                 'Astakila': 'Astaquila', 'HalveFamAlcoholAstequila': 'Astaquila', 'ChangeAllTricksRandom': 'Chaos Trick',
                 'LockRandomTrickType': 'Limit', 'ReplaceRandomTrick': 'Hangover', 'BrainFog': 'Brain Fog',
                 'SuddenDeath': 'Sudden Death', 'Armageddon': 'Armageddon', 'TrickTax': 'Trick Tax',
                 'InfernoSeven': 'Inferno Seven', 'Chaser': 'Water Chaser', 'HellSpiritus': 'Hellspirytus'}


RABBIT_COINS = 50  # CS_Search_Rabbit, AddCoin export


def coin_rabbit_odds(won, challenge, acquired, available, occupied=(), rule=None):
    """Spot probabilities for a fresh search after memo assignments (4e16b50, 4e1f108).
    Acquired includes tips. A saved search reuses its assignments instead.
    """
    rule = rule or {}
    appear = rule.get('RabbitAppearChance', .3)
    if appear <= 0: return {}
    if challenge:
        spots = (20, 21, 23) if won else (24,)
        chance = appear
    else:
        required = {f'Memo{i:03d}' for i in range(0, 150, 10) if i != 130}
        if not won or not required.issubset(acquired): return {}
        spots = rule.get('CoinRabbitSpots', (20, 22, 23, 25))
        chance = rule.get('CoinRabbitChance', .5)
    free = (set(spots) & set(available)) - set(occupied)
    return {spot: min(1, max(0, chance)) / len(free) for spot in sorted(free)}


def rule_price(gl, offer, partner=None):
    prices = {x['SkillItem']: x['ChangeCost'] for x in gl.get('FamSkillItems') or []}
    if not partner: return prices.get(offer)
    for x in gl.get('FamSkillCombos') or []:
        if not x.get('bRandomPair') and {offer, partner} == {x['SkillItem'], x['PartnerSkillItem']}:
            return x['ChangeCost']
    # 4df3c9a: truncate after multiplying the sum by the level percentage.
    percent = max(0, gl.get('RandomFamSkillPairCostPercent', 70))
    return min(2147483647, sum(max(0, prices.get(a, 0)) for a in (offer, partner)) * percent // 100)


def rule_abilities(k, asset):
    d = (k.get('fam_rules') or {}).get(asset) or {}
    out = []
    for sd in (d.get('SkillDataMap') or {}).values():
        for rk in (sd.get('RankDataMap') or {}).values():
            for e in rk.get('SkillEffects') or []:
                if isinstance(e, dict) and e.get('FamAbilityClass'):
                    a = e['FamAbilityClass'].split(' <')[0].replace('class ', '')
                    out.append((a.replace('BCS_FamSkillAbility_', '').replace('GA_FamSkillEffect_', '').removesuffix('_C'),
                                e.get('EventMagnitude') or 0))
    return out or list(modes.FALLBACK_RULE_ABILITIES.get(asset, ()))


def rule_name(k, asset):
    d = (k.get('fam_rules') or {}).get(asset) or {}
    if d.get('ItemName'): return d['ItemName']
    ab = rule_abilities(k, asset)
    if ab and ab[0][0] == 'MultiplyGlassAlcohol': return {2: 'Double', 3: 'Triple'}.get(int(ab[0][1]), f'x{ab[0][1]:g}')
    return ' + '.join(ABILITY_NAMES.get(a, a) for a, m in ab) or asset or '?'


SIMULATED = {'FamDrinkReducesAlcohol', 'OverkillOnlyFinish', 'MultiplyGlassAlcohol', 'BrainFog', 'TrickTax', 'SuddenDeath',
             'Armageddon', 'Astakila', 'HalveFamAlcoholAstequila', 'PlayerMaxDownUnlessStronger', 'LockRandomTrickType',
             'ChangeAllTricksRandom', 'ReplaceRandomTrick', 'Hangover', 'SealRandomTricks', 'Chaser', 'HellSpiritus',
             'MultiplyCostCoin', 'ReverseGlassSelect'}


def severity(ability, mag, s):
    """est. cost of a rule for you, in Femme-intoxication points"""
    P, F = s['player'], s['fam']
    p_room, f_room = P['max'] - P['cur'], F['max'] - F['cur']
    cards = len(s.get('hand', []))
    if ability == 'FamDrinkReducesAlcohol': return 30
    if ability == 'OverkillOnlyFinish': return 10 + max(0, 20 - f_room)
    if ability == 'PlayerMaxDownUnlessStronger': return 14
    if ability in ('Astakila', 'HalveFamAlcoholAstequila'): return 4 + F['cur'] / 2
    if ability == 'BrainFog': return 3 + 2 * cards
    if ability == 'TrickTax': return 1 + 0.8 * cards
    if ability in ('LockRandomTrickType', 'ChangeAllTricksRandom', 'ReplaceRandomTrick', 'Hangover', 'SealRandomTricks'): return 3 + 0.5 * cards
    if ability == 'SuddenDeath': return 8 if p_room < 15 else 4
    if ability == 'Armageddon': return 6
    if ability == 'MultiplyGlassAlcohol':   # faster game: good when she has much more room than you, bad when you're tight
        return (mag - 1) * (3 if p_room < 12 else 1)
    if ability == 'InfernoSeven': return 3
    return 4


def current_offer(s, prog):
    """The snapshot updates on every swap. The progress poll can lag by a turn."""
    return s.get('offer') or (prog.get('LastSuggestedFamRule'), prog.get('LastSuggestedFamRulePartner'))


def rule_offer_advice(s, prog, k=None):
    """If Femme is offering a rule (LastSuggestedFamRule), say whether to pay to change it."""
    k = k or knowledge.load()
    offer, partner = current_offer(s, prog)
    if not offer: return None
    gl = modes.fam_rule_level_data(prog, k)
    if not gl: return None
    cost = rule_price(gl, offer, partner)
    if cost is None: return None
    mult = modes.hard_modifiers(prog, s, k).get('FamRuleChangeCostMultiplier', 1.0)
    cost = math.floor(cost * mult * (s.get('coin_use_mult') or 1))

    active = {a for a, m in s.get('fam_effects', [])}
    if all(a in active for a, m in rule_abilities(k, offer) + (rule_abilities(k, partner) if partner else [])):
        return None   # already accepted and running

    # judged by whole simulated showdowns: the next turn under her rule vs under a random other rule (a rule
    # lasts one turn), the rest played out to the end (search.py)
    import search
    import game
    # PayFamRuleChangeCost forces a combo attempt for a pair. It does
    # not blacklist either old item (4df3460, 4df65d0).
    combos, pool, chance = game.offer_sources(k, gl, prog, s, force_pair=bool(partner))
    others = game.offer_distribution(combos, pool, chance)
    offer_ab = rule_abilities(k, offer) + (rule_abilities(k, partner) if partner else [])
    gain, w_keep, w_swap, se = search.rule_swap_gain(s, prog, offer_ab, others, cost=cost) if others else (0.0, 0, 0, 0)
    name = rule_name(k, offer) + (' + ' + rule_name(k, partner) if partner else '')
    coins = s.get('coins', 0)
    noise = 1.5 * se   # only when the gain beats the playouts' noise, like Change
    # Both branches carry their resulting coin balance to the run forecast.
    price = 0 if search.runmodel.enabled(prog) else -search.runmodel.coin_value(coins, -cost, prog)
    worth = coins >= cost and gain > price + noise
    return dict(name=name, cost=cost, worth=worth, gain=gain,
                text=(f"Femme offers {name}: pay {cost:g} coins to swap it for another rule" if worth
                      else f"Femme offers {name}: accept it (swapping costs {cost:g}, not worth it)"))


# ---------- drink Change ----------
def random_board(prog, k, rng, abv_mult=1, s=None):
    boards = board_odds(s or {}, prog, k, abv_mult)
    board = list(rng.choices([b for _, b in boards], weights=[p for p, _ in boards])[0])
    rng.shuffle(board)
    return [dict(g, loc=(x, 0, 0)) for g, x in zip(board, (-26, 0, 26))]


_PLAIN_DRINK_IDS = frozenset((0, 10, 20, 30, 40))


def challenge_bonus(s, board, abv_mult=1):
    """Coins the shelf set pays (Challenge Bonus), from the game's CalcDrinkDeckBonus: (sum of ABV + 5 per house
    special) x 1.5 if two glasses share an ABV / x2 if all three do (truncated), then the coin multiplier."""
    if len(board) == 3:
        g0, g1, g2 = board
        a0, a1, a2 = g0['alc'], g1['alc'], g2['alc']
        special = (g0.get('drink_id', 0) not in _PLAIN_DRINK_IDS) + (g1.get('drink_id', 0) not in _PLAIN_DRINK_IDS) + (g2.get('drink_id', 0) not in _PLAIN_DRINK_IDS)
        same = 3 if (a0 == a1 == a2) else (2 if (a0 == a1 or a1 == a2 or a0 == a2) else 1)
        total = a0 + a1 + a2 + 5 * special
    else:
        from collections import Counter
        special = sum(1 for g in board if g.get('drink_id', 0) not in _PLAIN_DRINK_IDS)
        same = max(Counter(g['alc'] for g in board).values()) if board else 1
        total = sum(g['alc'] for g in board) + 5 * special
    total = int(total * 1.5) if same == 2 else total * 2 if same == 3 else total
    return math.floor(max(0, total) * gain_multiplier(s))


def gain_multiplier(s):
    fe = s.get('fam_effects')
    mult = 1
    if fe:
        for c, m in fe:
            if c.endswith('MultiplyCostCoin'):
                mult = m or 1
                break
    return (s.get('coin_gain_mult') or 1) * mult


def round_drink_boosts(totals):
    """The live round has an ID -> float map. Simulated soul purchases add asset rows."""
    # GetSpecialDrinkRateMultiplier (4e2e190) reads ActiveRoundTotals + 0x18.
    # Reflection stringifies integer map keys. AcquiredSoulCounts outlives the bonus.
    rates = totals.get('SpecialDrinkRateMultipliers') or {}
    return [(int(i), rate) for i, rate in rates.items() if str(i).isdigit()] + list(
        totals.get('SpecialDrinkRateBoosts') or ())


_ROLLS = range(32768)


def _float(x):
    return c_float(x).value


@lru_cache(maxsize=128)
def _range_cdf(stop, size):
    """P(RandHelper(size) < stop). The last 15-bit roll is capped at size - 1."""
    if stop >= size: return 1.0
    scale = _float(1 / 32767)
    return bisect.bisect_left(_ROLLS, stop, key=lambda r: _float(_float(r * size) * scale)) / len(_ROLLS)


@lru_cache(maxsize=128)
def _percent_cdf(stop):
    scale = _float(100 / 32767)
    return bisect.bisect_left(_ROLLS, stop, key=lambda r: _float(r * scale)) / len(_ROLLS)


@lru_cache(maxsize=128)
def _pool_odds(base_weight, weights):
    """PickDrink rolls for base first, then rolls again among specials (4df3d30)."""
    if not weights: return 1.0, ()
    total = base_weight + sum(weights)
    inv = _float(1 / total) if total else 0
    base = _percent_cdf(_float(100 * base_weight * inv)) if base_weight else 0.0
    normalized = [_float(100 * w * inv) for w in weights]
    mass = 0.0
    for w in normalized: mass = _float(mass + w)
    if not mass:
        cuts = [_range_cdf(i, len(weights)) for i in range(len(weights) + 1)]
    else:
        scale = _float(1 / 32767)
        last = max(i for i, w in enumerate(normalized) if w)

        def pick(r):
            left = _float(_float(r * scale) * mass)
            for i, w in enumerate(normalized):
                if left < w: return i
                left = _float(left - w)
            return last

        # Find bucket boundaries without enumerating every roll for every pool.
        cuts = [bisect.bisect_left(_ROLLS, i, key=pick) / len(_ROLLS) for i in range(len(weights) + 1)]
    return base, tuple((1 - base) * (b - a) for a, b in zip(cuts, cuts[1:]))


def slot_odds(k, unlocked_ids, strong, special_mult=1.0, modifier=None):
    """{drink id: probability} for one shelf glass of a strength class - the game's SetupDrinkDeck / PickDrink
    (read from its code): plain drinks weigh max(100 - 10 x specials, 60) together, each house special 50,
    then the transform rules (Hellmouth -> Water 30%, -> Hellspirytus 100%, first success wins)."""
    mr = next((v for v in (k.get('main_rule') or {}).values() if v.get('DrinkDeckPatterns')), {})
    drinks = {d['DrinkID']: d for d in (k.get('drinks') or {}).values() if 'DrinkID' in d}
    modifier = modifier or {}
    temporary = [int(x.split(' ')[0].split('_')[-1]) for x in modifier.get('TemporarilyDrawableDrinks') or []
                 if isinstance(x, str) and x.split(' ')[0].split('_')[-1].isdigit()]
    allowed = modifier.get('AllowedAlcohols')
    # InitDrinkDeckOption appends in unlock order. Weighted roll boundaries
    # can differ by one ticket between otherwise identical specials.
    cls = [i for i in dict.fromkeys([*unlocked_ids, *temporary])
           if i in drinks and drinks[i].get('bIsEnabled', True)
           and (i in temporary or not drinks[i].get('bDrawOnlyByTransform'))
           and (drinks[i]['Alcohol'] in allowed if allowed else (drinks[i]['Alcohol'] >= 4) == strong)]
    base = [i for i in cls if not drinks[i].get('bIsSpecial')]
    spec = [i for i in cls if drinks[i].get('bIsSpecial')]
    per, lo = mr.get('SpecialDrinkRatePerKind', 10), mr.get('BaseDrinkMinRate', 60)
    if modifier.get('bIgnoreBaseDrinkMinRate'): lo = 0
    B = min(max(100 - len(spec) * per, lo), 100) if base else 0
    boosts = {}
    for b in modifier.get('SpecialDrinkRateBoosts') or []:
        if isinstance(b, dict) and b.get('Drink'):
            did = str(b['Drink']).split(' ')[0].rsplit('_', 1)[-1]
            if did.isdigit():
                boosts[int(did)] = boosts.get(int(did), 1.0) * (b.get('RateMultiplier') or 1.0)
        elif isinstance(b, (tuple, list)) and len(b) == 2:
            boosts[int(b[0])] = boosts.get(int(b[0]), 1.0) * float(b[1])
    w = {i: (mr.get('StrongSpecialDrinkWeight', 50) if drinks[i]['Alcohol'] >= 4 else mr.get('WeakSpecialDrinkWeight', 50)) * special_mult * boosts.get(i, 1.0)
         for i in spec}
    if not cls: return {20 if strong else 10: 1.0}
    plain, special = _pool_odds(B, tuple(max(0, v) for v in w.values()))
    out = {i: plain * (_range_cdf(j + 1, len(base)) - _range_cdf(j, len(base)))
           for j, i in enumerate(base) if plain}
    out.update((i, q) for i, q in zip(spec, special) if q)
    res = {}
    for i, pr in out.items():
        left = 1.0
        for t in (modifier.get('AdditionalTransformRules') or []) + (mr.get('DrinkTransformRules') or []):
            if not left or not isinstance(t, dict) or not t.get('TargetDrink'): continue
            kind = t.get('SourceType', 0)
            if kind == 0:
                src = str(t.get('SourceDrink') or '').partition(' ')[0].rsplit('_', 1)[-1]
                if not src.isdigit() or int(src) != i: continue
            if kind == 1 and (drinks[i]['Alcohol'] >= 4) != t.get('SourceAlcoholType'): continue
            if kind not in (0, 1, 2): continue
            tgt = int(str(t['TargetDrink']).split('_')[-1].split()[0])
            if tgt == i or tgt not in drinks or not drinks[tgt].get('bIsEnabled', True): continue
            if allowed and drinks[tgt]['Alcohol'] not in allowed: continue
            if t.get('bRequireTargetUnlocked') and tgt not in unlocked_ids: continue
            rate = t.get('Rate', 0)
            q = 1.0 if rate >= 100 else _percent_cdf(rate)
            if q: res[tgt] = res.get(tgt, 0) + pr * left * q
            left *= 1 - q
        if left: res[i] = res.get(i, 0) + pr * left
    return res


def board_odds(s, prog, k, abv_mult=1):
    """[(probability, board)] for a fresh set of three drinks, exact from the game's SetupDrinkDeck: deck pattern
    (45/45/5/5 strong-weak mixes) x slot odds after filters and transforms."""
    import itertools
    drinks = {d['DrinkID']: d for d in (k.get('drinks') or {}).values() if 'DrinkID' in d}
    unl = [int(x.split('_')[-1]) for x in (prog.get('UnlockedDrinks') or []) if x.split('_')[-1].isdigit()] or [10, 20]
    import sim
    modifier = sim.drink_modifier(s)
    boosts = round_drink_boosts(prog.get('ActiveRoundTotals') or {})
    if boosts and 'SpecialDrinkRateBoosts' not in modifier:
        modifier = dict(modifier, SpecialDrinkRateBoosts=boosts)
    mult = modifier.get('SpecialDrinkRateMultiplier', 1.0)
    mult *= modes.hard_modifiers(prog, s, k).get('SpecialDrinkRateMultiplier', 1.0)
    S, W = slot_odds(k, unl, True, mult, modifier), slot_odds(k, unl, False, mult, modifier)
    pats = next((v['DrinkDeckPatterns'] for v in (k.get('main_rule') or {}).values()
                 if 'DrinkDeckPatterns' in v), None)
    if pats is None:
        pats = [dict(StrongDrinkCount=i, WeakDrinkCount=3-i, Weight=w)
                for i, w in ((1, 45), (2, 45), (0, 5), (3, 5))]
    # SetupDrinkDeck (4df7905) picks one pattern, then redraws from the full
    # pool for each slot. A Change clears the entire previous shelf.
    pats = [p for p in pats if p['Weight'] > 0 and p['StrongDrinkCount'] + p['WeakDrinkCount'] > 0]
    if not pats:  # no valid configured pattern, three independent fair rolls
        pats = [dict(StrongDrinkCount=i, WeakDrinkCount=3-i, Weight=w) for i, w in enumerate((1, 3, 3, 1))]
    tw = sum(p['Weight'] for p in pats)
    acc = {}
    cumulative = 0
    for p in pats:
        prob = _range_cdf(cumulative + p['Weight'], tw) - _range_cdf(cumulative, tw)
        cumulative += p['Weight']
        slots = [list(S.items())] * p['StrongDrinkCount'] + [list(W.items())] * p['WeakDrinkCount']
        for combo in itertools.product(*slots):
            pr = prob
            for i, q in combo: pr *= q
            key = tuple(sorted(i for i, q in combo))
            acc[key] = acc.get(key, 0) + pr
    out = []
    for key, pr in acc.items():
        out.append((pr, [dict(alc=(min(99, s['fam']['cur']) if drinks.get(i, {}).get('bAlcoholFollowsBartender')
                                  else drinks.get(i, {}).get('Alcohol', 1)) * abv_mult, mult=1.0, drink_id=i, loc=(x, 0, 0),
                              selected_by=None, opened=False, placed_by=None,
                              ignore_glass_effects=bool(drinks.get(i, {}).get('bIgnorePerGlassAlcoholEffects')))
                         for i, x in zip(key, (-26, 0, 26))]))
    return out


def change_advice(s, prog, adv, k=None):
    """Lock In vs Change, judged by whole simulated showdowns: this set played as it is against a random new set
    (same random numbers), with the Change price and both sets' Challenge Bonus coins."""
    import search
    if s.get('shelf_reroll'):
        prog = dict(prog, Reroll=s['shelf_reroll'])
    rr = prog.get('Reroll') or {}
    cost = rr.get('cost') or 0
    coins = s.get('coins', 0)
    if cost > coins or not adv: return None
    mult = adv['ctx'].abv_mult
    bonus = challenge_bonus(s, s['glasses'], mult)
    k = k or knowledge.load()
    avg_bonus = sum(pr * challenge_bonus(s, b, mult) for pr, b in board_odds(s, prog, k, mult))
    if search.runmodel.enabled(prog):
        gain, w_lock, w_new, se = search.change_value(s, prog, cost, bonus, avg_bonus, with_error=True)
        worth = gain > 1.5 * se
    else:
        gain, w_lock, w_new = search.change_value(s, prog, cost, bonus, avg_bonus)
        # only when the gain beats the playouts' noise (~1.5 standard errors of a win-rate difference)
        noise = 1.5 * ((w_lock * (1 - w_lock) + w_new * (1 - w_new)) / 30) ** 0.5   # >= ~30 runs each in the time budget
        worth = gain > max(0.03, noise)
    what = 'free' if not cost else f'{cost} coins'
    return dict(worth=worth, gain=gain, cost=cost, bonus=bonus, w_lock=w_lock, w_new=w_new,
                text=f"Change drinks ({what}): {'YES' if worth else 'no'} - win {w_new:.0%} vs {w_lock:.0%}")


def shelf_advice(snap, prog):
    """Before Lock In the three drinks sit on the shelf. They get shuffled when placed, so the plan is given by
    glass value, not position."""
    board = [dict(d, mult=1.0, loc=(x, 0, 0), selected_by=None, opened=False, placed_by=None)
             for d, x in zip(snap['deck'], (-26, 0, 26))]
    s2 = dict(snap, glasses=board,
              ranks=snap.get('ranks') or (prog or {}).get('SkillItemRanks') or {},
              hard=modes.is_hard(prog, snap))
    vals = ' / '.join(str(d['alc']) for d in snap['deck'])
    quick = advisor.advise(s2, depth=1)
    ch = change_advice(s2, prog, quick) if quick else None
    # the plan uses the same search as the board advice (so they agree) - only needed when you will Lock In
    adv = advisor.advise(s2) if quick and not (ch and ch['worth']) else quick
    plan = ''
    if adv:
        b = adv['best']
        steps = [st.split(' (')[0] if st.startswith('take ') else st for st in b.steps]
        plan = ', then ' + '; '.join(steps).replace('take LEFT', 'take').replace('take MIDDLE', 'take').replace('take RIGHT', 'take')
        if b.take is not None:
            plan = plan.rsplit('take', 1)[0] + f"take the {advisor.fmt(next(g['abv'] for g in adv['glasses'] if g['pos'] == b.take))}"
        if b.p_win >= 0.999: plan += ' -> wins'
    cost = 'free' if not ch or not ch['cost'] else f"{ch['cost']} coins"
    if adv and adv['best'].p_bust > 0.5 and snap.get('goal') not in ('lose', 'lose_overkill'):
        return [f'! every option with {vals} busts you', f'> Change ({cost})' if ch and ch['worth'] else '  no affordable Change']
    if ch and ch['worth']:
        return [f'> Change ({cost})', f"  a new set wins {ch['w_new']:.0%} of simulated showdowns, this one {ch['w_lock']:.0%}"]
    bonus = f" (+{ch['bonus']:g} coins)" if ch and ch.get('bonus') else ''
    return [f'> Lock In ({vals}){plan}{bonus}']


def discard_advice(snap, prog, use_search=True, budget=1.5):
    """Over the hand limit the game makes you discard (20 coins each). On a live snapshot, ranks candidate
    discard sets by paired whole-showdown playouts (noise-gated against advisor.keep_value)."""
    prog = prog or {}
    limit = (prog.get('BaseHandLimit') or snap.get('hand_limit') or 0) + \
        ((prog.get('CachedPassiveTotals') or {}).get('HandLimitBonus') or 0) + \
        ((prog.get('ActiveRoundTotals') or {}).get('HandLimitBonus') or 0)
    hand = snap.get('hand') or []
    extra = len(hand) - limit
    if not limit or extra <= 0: return None
    goal = advisor.default_goal(snap)
    if snap.get('player') and snap.get('fam'):
        ctx = advisor.Ctx(dict(snap, goal=goal, ranks=snap.get('ranks') or prog.get('SkillItemRanks') or {}))
        kiss_keep = goal == 'kiss' and not ctx.kiss_used
        def keep_key(h):
            cid = advisor.card_id(h)
            if cid == 9 and kiss_keep: return 99.0
            e = advisor.card_entry(cid) or {}
            return advisor.keep_value(ctx, {**e, **h, 'id': cid})
        order = sorted(hand, key=keep_key)
    else:
        keep = dict(advisor.CARD_KEEP)
        if goal == 'cool_off': keep[3] = 99
        if goal == 'kiss': keep[9] = 99   # a Pukey Kiss win is needed
        order = sorted(hand, key=lambda h: keep.get(advisor.card_id(h), 0.5))
    drop_ids = [advisor.card_id(h) for h in order[:extra]]
    note = ''
    if use_search and snap.get('player') and snap.get('fam') and knowledge.load().get('cards'):
        import search
        chosen, info = search.best_discard(snap, prog, limit, extra, default_drop=drop_ids, budget=budget)
        drop_ids = chosen
        if info.get('override'):
            if info['win_best'] > info['win_default'] + 0.005:
                note = f" - win {info['win_best']:.0%} vs {info['win_default']:.0%}"
            else:
                note = f" (+{info['gain']:.2f} val)"
    names = [advisor.card_name(c) for c in drop_ids]
    return f"> Discard {', '.join(names)} (hand {len(hand)}/{limit}){note}"
