"""Decisions around the glass pick: whether a drink Change (reroll) is worth its cost, and whether to pay to
change the rule Femme offers. Rule severities are estimates (marked est.); costs and the rule pool come from
the game data (knowledge.json) and the live state."""
import random
import advisor, knowledge

ABILITY_NAMES = {'MultiplyGlassAlcohol': 'Double/Triple', 'FamDrinkReducesAlcohol': "Demon's Decree",
                 'OverkillOnlyFinish': 'Last Call', 'PlayerMaxDownUnlessStronger': "Femme's Blessing",
                 'Astakila': 'Astaquila', 'HalveFamAlcoholAstequila': 'Astaquila', 'ChangeAllTricksRandom': 'Chaos Trick',
                 'LockRandomTrickType': 'Limit', 'ReplaceRandomTrick': 'Hangover', 'BrainFog': 'Brain Fog',
                 'SuddenDeath': 'Sudden Death', 'Armageddon': 'Armageddon', 'TrickTax': 'Trick Tax',
                 'InfernoSeven': 'Inferno Seven'}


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
    return out


def rule_name(k, asset):
    d = (k.get('fam_rules') or {}).get(asset) or {}
    if d.get('ItemName'): return d['ItemName']
    ab = rule_abilities(k, asset)
    if ab and ab[0][0] == 'MultiplyGlassAlcohol': return {2: 'Double', 3: 'Triple'}.get(int(ab[0][1]), f'x{ab[0][1]:g}')
    return ' + '.join(ABILITY_NAMES.get(a, a) for a, m in ab) or asset or '?'


SIMULATED = {'FamDrinkReducesAlcohol', 'OverkillOnlyFinish', 'MultiplyGlassAlcohol', 'BrainFog', 'TrickTax', 'SuddenDeath',
             'Armageddon', 'Astakila', 'HalveFamAlcoholAstequila', 'PlayerMaxDownUnlessStronger', 'LockRandomTrickType',
             'ChangeAllTricksRandom', 'ReplaceRandomTrick'}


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
    if ability in ('LockRandomTrickType', 'ChangeAllTricksRandom', 'ReplaceRandomTrick'): return 3 + 0.5 * cards
    if ability == 'SuddenDeath': return 8 if p_room < 15 else 4
    if ability == 'Armageddon': return 6
    if ability == 'MultiplyGlassAlcohol':   # faster game: good when she has much more room than you, bad when you're tight
        return (mag - 1) * (3 if p_room < 12 else 1)
    if ability == 'InfernoSeven': return 3
    return 4


def coin_value(coins, cost):
    """est. Femme-points per coin: coins buy souls (50 each) between showdowns; scarcer coins are worth more"""
    spare = coins - cost
    return 0.04 if spare >= 300 else 0.08 if spare >= 100 else 0.2


def rule_offer_advice(s, prog, k=None):
    """If Femme is offering a rule (LastSuggestedFamRule), say whether to pay to change it."""
    k = k or knowledge.load()
    offer, partner = s.get('offer') or (prog.get('LastSuggestedFamRule'), prog.get('LastSuggestedFamRulePartner'))
    if not offer: return None
    level = prog.get('CurrentGameLevel')
    gl = next((g for g in (k.get('game_levels') or {}).values() if g.get('LevelIndex') == level), None)
    if not gl: return None
    pool = [(x['SkillItem'], None, x['Weight'], x['ChangeCost']) for x in gl.get('FamSkillItems') or []]
    combos = [(x['SkillItem'], x['PartnerSkillItem'], x['Weight'], x['ChangeCost']) for x in gl.get('FamSkillCombos') or []
              if not x.get('bRandomPair')]
    single = {a: c for a, b, w, c in pool}
    if partner:
        # the game may list a pair in either order; a random pair has no listed price - every listed pair costs
        # 0.7 x its two rules' prices (210 = 0.7 x 300, 280 = 0.7 x 400, 350 = 0.7 x 500)
        cost = next((c for a, b, w, c in combos if {a, b} == {offer, partner}), None)
        if cost is None and offer in single and partner in single:
            cost = round(0.7 * (single[offer] + single[partner]))
    else:
        cost = single.get(offer)
    if cost is None: return None
    mult = 1.0
    for v in (k.get('main_rule') or {}).values():
        if v.get('_name') == 'DA_MainGameRule' and (s.get('hard') or prog.get('hard')):
            mult = v['HardModifiers']['FamRuleChangeCostMultiplier']
    cost = cost * mult * (s.get('coin_use_mult') or 1)

    active = {a for a, m in s.get('fam_effects', [])}
    if all(a in active for a, m in rule_abilities(k, offer) + (rule_abilities(k, partner) if partner else [])):
        return None   # already accepted and running

    import sim
    base = sim.win_rate(s, (), n=24)

    def sev(assets):
        """cost of the rule(s) in Femme points: simulated showdowns with vs without it (win chance x200, plus
        3 per extra turn); rule effects the simulator doesn't model fall back to the rough estimate"""
        ab = [x for a in assets if a for x in rule_abilities(k, a)]
        modelled = [(a, m) for a, m in ab if a in SIMULATED]
        rest = sum(severity(a, m, s) for a, m in ab if a not in SIMULATED)
        if not modelled: return rest
        w, t = sim.win_rate(s, modelled, n=24)
        return (base[0] - w) * 200 + max(0.0, t - base[1]) * 3 + rest
    cur = sev([offer, partner])
    others = [(a, w) for a, b, w, c in pool if a not in (offer, partner)]
    tw = sum(w for a, w in others) or 1
    exp = sum(w * sev([a]) for a, w in others) / tw
    gain = cur - exp
    name = rule_name(k, offer) + (' + ' + rule_name(k, partner) if partner else '')
    coins = s.get('coins', 0)
    worth = coins >= cost and gain > cost * coin_value(coins, cost)
    return dict(name=name, cost=cost, worth=worth, gain=gain,
                text=(f"Femme offers {name}: pay {cost:g} coins to swap it for another rule" if worth
                      else f"Femme offers {name}: accept it (swapping costs {cost:g}, not worth it)"))


# ---------- drink Change ----------
def random_board(prog, k, rng, abv_mult=1):
    drinks = k.get('drinks') or {}
    unlocked = [d for d in drinks.values() if f"DA_Drink_{d.get('DrinkID', 0):04d}" in (prog.get('UnlockedDrinks') or [])
                and not d.get('bDrawOnlyByTransform')]
    weak = [d for d in unlocked if d['Alcohol'] <= 1] or [{'DrinkID': 10, 'Alcohol': 1}]
    strong = [d for d in unlocked if d['Alcohol'] > 1] or [{'DrinkID': 20, 'Alcohol': 5}]
    pats = []
    for v in (k.get('main_rule') or {}).values():
        if v.get('DrinkDeckPatterns'): pats = v['DrinkDeckPatterns']
    pats = pats or [{'StrongDrinkCount': 1, 'WeakDrinkCount': 2, 'Weight': 45}, {'StrongDrinkCount': 2, 'WeakDrinkCount': 1, 'Weight': 45}]
    p = rng.choices(pats, weights=[x['Weight'] for x in pats])[0]

    def pick(pool):   # est.: base drink at least ~60%, specials share the rest
        base = [d for d in pool if not d.get('bIsSpecial')]
        spec = [d for d in pool if d.get('bIsSpecial')]
        if spec and (not base or rng.random() < min(0.4, 0.1 * len(spec))): return rng.choice(spec)
        return rng.choice(base or pool)
    ds = [pick(strong) for _ in range(p['StrongDrinkCount'])] + [pick(weak) for _ in range(p['WeakDrinkCount'])]
    rng.shuffle(ds)
    return [dict(alc=d['Alcohol'] * abv_mult, mult=1.0, drink_id=d['DrinkID'], loc=(x, 0, 0), selected_by=None,
                 ignore_glass_effects=d.get('bIgnorePerGlassAlcoholEffects', False)) for d, x in zip(ds, (-26, 0, 26))]


def challenge_bonus(s, board, abv_mult=1):
    """Coins the shelf set pays (Challenge Bonus), from the game's CalcDrinkDeckBonus: (sum of ABV + 5 per house
    special) x 1.5 if two glasses share an ABV / x2 if all three do (truncated), then the coin multiplier."""
    import math
    from collections import Counter
    special = sum(1 for g in board if g.get('drink_id', 0) not in (0, 10, 20, 30, 40))
    same = max(Counter(g['alc'] for g in board).values()) if board else 1
    total = sum(g['alc'] for g in board) + 5 * special
    total = int(total * 1.5) if same == 2 else total * 2 if same == 3 else total
    eff = dict((c, m) for c, m in s.get('fam_effects', []))
    cm = eff.get('MultiplyCostCoin') or s.get('coin_gain_mult') or 1
    return math.floor(total * cm)


def board_odds(s, prog, k, abv_mult=1):
    """[(probability, board)] for a fresh set of three drinks: deck pattern (game data) x drink pools from your
    unlocked drinks. Specials share about 10% per kind (est., capped at 40%)."""
    import itertools
    drinks = k.get('drinks') or {}
    unlocked = [d for d in drinks.values() if f"DA_Drink_{d.get('DrinkID', 0):04d}" in (prog.get('UnlockedDrinks') or [])
                and not d.get('bDrawOnlyByTransform')]
    allowed = (s.get('drink_draw') or {}).get('AllowedAlcohols') or []
    if allowed: unlocked = [d for d in unlocked if d['Alcohol'] in allowed] or unlocked

    def pool(strong):
        ds = [d for d in unlocked if (d['Alcohol'] > 1) == strong] or [{'DrinkID': 20 if strong else 10, 'Alcohol': 5 if strong else 1}]
        base = [d for d in ds if not d.get('bIsSpecial')]
        spec = [d for d in ds if d.get('bIsSpecial')]
        ps = min(0.4, 0.1 * len(spec)) if base else 1.0
        out = [(ps / len(spec), d) for d in spec] if spec else []
        out += [((1 - ps if spec else 1.0) / len(base), d) for d in base] if base else []
        return out
    pats = []
    for v in (k.get('main_rule') or {}).values():
        if v.get('DrinkDeckPatterns'): pats = v['DrinkDeckPatterns']
    pats = pats or [{'StrongDrinkCount': 1, 'WeakDrinkCount': 2, 'Weight': 45}, {'StrongDrinkCount': 2, 'WeakDrinkCount': 1, 'Weight': 45},
                    {'StrongDrinkCount': 0, 'WeakDrinkCount': 3, 'Weight': 5}, {'StrongDrinkCount': 3, 'WeakDrinkCount': 0, 'Weight': 5}]
    tw = sum(p['Weight'] for p in pats)
    acc = {}
    for p in pats:
        slots = [pool(True)] * p['StrongDrinkCount'] + [pool(False)] * p['WeakDrinkCount']
        for combo in itertools.product(*slots):
            pr = p['Weight'] / tw
            for q, d in combo: pr *= q
            key = tuple(sorted((d['DrinkID'], d['Alcohol']) for q, d in combo))
            acc[key] = acc.get(key, 0) + pr
    out = []
    for key, pr in acc.items():
        out.append((pr, [dict(alc=a * abv_mult, mult=1.0, drink_id=i, loc=(x, 0, 0), selected_by=None, opened=False,
                              placed_by=None, ignore_glass_effects=(a < 0)) for (i, a), x in zip(key, (-26, 0, 26))]))
    return out


def change_advice(s, prog, adv, k=None):
    """Compare this set's best play (plus its Challenge Bonus coins) with the expected best play of a fresh set,
    minus the Change cost. Exact over every possible set (weighted), not a sample."""
    k = k or knowledge.load()
    rr = prog.get('Reroll') or {}
    cost = rr.get('cost') or 0
    coins = s.get('coins', 0)
    if cost > coins or not adv: return None
    mult = adv['ctx'].abv_mult
    cv = coin_value(coins, cost)
    tot = 0.0
    for pr, board in board_odds(s, prog, k, mult):
        a2 = advisor.advise(dict(s, glasses=board), depth=1)
        tot += pr * ((a2['best'].score if a2 else 0) + cv * challenge_bonus(s, board, mult))
    here = advisor.advise(s, depth=1)
    now = (here['best'].score if here else 0) + cv * challenge_bonus(s, s['glasses'], mult)
    gain = tot - now
    worth = gain > cost * cv + 1.0
    what = 'free' if not cost else f'{cost} coins'
    return dict(worth=worth, gain=gain, cost=cost, bonus=challenge_bonus(s, s['glasses'], mult),
                text=f"Change drinks ({what}): {'YES' if worth else 'no'} - est. {gain:+.1f} vs this set")


def shelf_advice(snap, prog):
    """Before Lock In the three drinks sit on the shelf. They get shuffled when placed, so the plan is given by
    glass value, not position."""
    board = [dict(d, mult=1.0, loc=(x, 0, 0), selected_by=None, opened=False, placed_by=None)
             for d, x in zip(snap['deck'], (-26, 0, 26))]
    s2 = dict(snap, glasses=board)
    adv = advisor.advise(s2, depth=1)
    vals = ' / '.join(str(d['alc']) for d in snap['deck'])
    ch = change_advice(s2, prog, adv) if adv else None
    plan = ''
    if adv:
        b = adv['best']
        steps = [st.split(' (')[0] if st.startswith('take ') else st for st in b.steps]
        plan = ', then ' + '; '.join(steps).replace('take LEFT', 'take').replace('take MIDDLE', 'take').replace('take RIGHT', 'take')
        if b.take is not None:
            plan = plan.rsplit('take', 1)[0] + f"take the {advisor.fmt(next(g['abv'] for g in adv['glasses'] if g['pos'] == b.take))}"
        if b.p_win >= 0.999: plan += ' -> wins'
    cost = 'free' if not ch or not ch['cost'] else f"{ch['cost']} coins"
    if adv and adv['best'].p_bust > 0.5:
        return [f'! every option with {vals} busts you', f'> Change ({cost})' if ch and ch['worth'] else '  no affordable Change']
    if ch and ch['worth']:
        return [f'> Change ({cost})', f"  a new set is better (est. {ch['gain']:+.1f})"]
    bonus = f" (+{ch['bonus']:g} coins)" if ch and ch.get('bonus') else ''
    return [f'> Lock In ({vals}){plan}{bonus}']


def discard_advice(snap, prog):
    """Over the hand limit the game makes you discard (20 coins each). Keep the cards worth most to you:
    with the overlay a Check is nearly worthless, Pukey Kiss / Bell / Blessing are worth the most."""
    limit = (prog.get('BaseHandLimit') or snap.get('hand_limit') or 0) +         ((prog.get('CachedPassiveTotals') or {}).get('HandLimitBonus') or 0)
    hand = snap.get('hand') or []
    extra = len(hand) - limit
    if not limit or extra <= 0: return None
    order = sorted(hand, key=lambda h: advisor.CARD_KEEP.get(advisor.card_id(h), 0.5))
    names = [advisor.card_name(advisor.card_id(h)) for h in order[:extra]]
    return f"> Discard {', '.join(names)} (hand {len(hand)}/{limit})"
