"""Decisions around the glass pick: whether a drink Change (reroll) is worth its cost, and whether to pay to
change the rule Femme offers. Rule severities are estimates (marked est.); costs and the rule pool come from
the game data (knowledge.json) and the live state."""

import math
import advisor, knowledge, modes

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
    return out or list(modes.FALLBACK_RULE_ABILITIES.get(asset, ()))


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


def rule_offer_advice(s, prog, k=None):
    """If Femme is offering a rule (LastSuggestedFamRule), say whether to pay to change it."""
    k = k or knowledge.load()
    offer, partner = s.get('offer') or (prog.get('LastSuggestedFamRule'), prog.get('LastSuggestedFamRulePartner'))
    if not offer: return None
    gl = modes.fam_rule_level_data(prog, k)
    if not gl: return None
    pool = [(x['SkillItem'], None, x['Weight'], x['ChangeCost']) for x in gl.get('FamSkillItems') or []]
    combos = [(x['SkillItem'], x['PartnerSkillItem'], x['Weight'], x['ChangeCost']) for x in gl.get('FamSkillCombos') or []
              if not x.get('bRandomPair')]
    single = {a: c for a, b, w, c in pool}
    if partner:
        # the game may list a pair in either order; a random pair has no listed price - every listed pair costs
        # RandomFamSkillPairCostPercent (70%) of its two rules' prices
        cost = next((c for a, b, w, c in combos if {a, b} == {offer, partner}), None)
        if cost is None and offer in single and partner in single:
            pct = (gl.get('RandomFamSkillPairCostPercent') or 70) / 100.0
            cost = round(pct * (single[offer] + single[partner]))
    else:
        cost = single.get(offer)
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
    others = [(rule_abilities(k, a), w) for a, b, w, c in pool if a not in (offer, partner) and game.rule_ok(a, prog, s)]
    others = [(ab, w) for ab, w in others if ab]
    offer_ab = rule_abilities(k, offer) + (rule_abilities(k, partner) if partner else [])
    gain, w_keep, w_swap, se = search.rule_swap_gain(s, prog, offer_ab, others, cost=cost) if others else (0.0, 0, 0, 0)
    name = rule_name(k, offer) + (' + ' + rule_name(k, partner) if partner else '')
    coins = s.get('coins', 0)
    noise = 1.5 * se   # only when the gain beats the playouts' noise, like Change
    # Both branches carry their resulting coin balance to the run forecast.
    price = 0 if search.runmodel.enabled(prog) else cost * search.coin_worth(coins)
    worth = coins >= cost and gain > price + noise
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


def slot_odds(k, unlocked_ids, strong, special_mult=1.0, modifier=None):
    """{drink id: probability} for one shelf glass of a strength class - the game's SetupDrinkDeck / PickDrink
    (read from its code): plain drinks weigh max(100 - 10 x specials, 60) together, each house special 50,
    then the transform rules (Hellmouth -> Water 30%, -> Hellspirytus 100%, first success wins)."""
    mr = next((v for v in (k.get('main_rule') or {}).values() if v.get('DrinkDeckPatterns')), {})
    drinks = {d['DrinkID']: d for d in (k.get('drinks') or {}).values() if 'DrinkID' in d}
    modifier = modifier or {}
    temporary = {int(x.split(' ')[0].split('_')[-1]) for x in modifier.get('TemporarilyDrawableDrinks') or []
                 if isinstance(x, str) and x.split(' ')[0].split('_')[-1].isdigit()}
    cls = [i for i in sorted(set(unlocked_ids) | temporary) if i in drinks and drinks[i].get('bIsEnabled', True) and (i in temporary or not drinks[i].get('bDrawOnlyByTransform'))
           and (drinks[i]['Alcohol'] >= 4) == strong]
    base = [i for i in cls if not drinks[i].get('bIsSpecial')]
    spec = sorted({i for i in cls if drinks[i].get('bIsSpecial')})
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
    w = {i: (mr.get('StrongSpecialDrinkWeight', 50) if strong else mr.get('WeakSpecialDrinkWeight', 50)) * special_mult * boosts.get(i, 1.0)
         for i in spec}
    tot = B + sum(w.values())
    if not tot: return {20 if strong else 10: 1.0}
    out = {}
    for i in base: out[i] = out.get(i, 0) + B / tot / len(base)
    for i, x in w.items(): out[i] = out.get(i, 0) + x / tot
    res = {}
    for i, pr in out.items():
        left = 1.0
        for t in (modifier.get('AdditionalTransformRules') or []) + (mr.get('DrinkTransformRules') or []):
            if not isinstance(t, dict) or not t.get('SourceDrink') or not t.get('TargetDrink'): continue
            src = int(str(t.get('SourceDrink', '')).split('_')[-1].split(' ')[0] or 0)
            tgt = int(str(t.get('TargetDrink', '')).split('_')[-1].split(' ')[0] or 0)
            if src == i and (tgt in unlocked_ids or not t.get('bRequireTargetUnlocked')):
                q = t.get('Rate', 0) / 100
                res[tgt] = res.get(tgt, 0) + pr * left * q; left *= 1 - q
        res[i] = res.get(i, 0) + pr * left
    return res


def board_odds(s, prog, k, abv_mult=1):
    """[(probability, board)] for a fresh set of three drinks, exact from the game's SetupDrinkDeck: deck pattern
    (45/45/5/5 strong-weak mixes) x the slot odds of your unlocked drinks. A rule that limits the drinks
    (Sudden Death, Armageddon) is approximated by keeping only allowed ABVs."""
    import itertools
    drinks = {d['DrinkID']: d for d in (k.get('drinks') or {}).values() if 'DrinkID' in d}
    unl = [int(x.split('_')[-1]) for x in (prog.get('UnlockedDrinks') or []) if x.split('_')[-1].isdigit()] or [10, 20]
    import sim
    allowed = sim.allowed_alcohols(s)
    if allowed:   # rule-limited drinks: Water / Hellspirytus style sets (est. 50/50 per glass among allowed)
        # strong slots of the set pattern take the strong allowed drink (Hellspirytus 9), weak slots the weak one
        # (Water -3): logged Armageddon sets were always 2+1 mixes, as the 45/45 patterns give
        opts = [i for i, d in drinks.items() if d['Alcohol'] in allowed and d.get('bIsEnabled', True)
                and (i in unl or i in (30, 40))]
        if not opts: opts = [10]
        so = [i for i in opts if drinks[i]['Alcohol'] >= 4] or opts
        wo = [i for i in opts if drinks[i]['Alcohol'] < 4] or opts
        S, W = {i: 1 / len(so) for i in so}, {i: 1 / len(wo) for i in wo}
    else:
        modifier = s.get('drink_draw') or {}
        mult = modifier.get('SpecialDrinkRateMultiplier', 1.0)
        if modes.is_hard(prog, s):
            mult *= modes.hard_modifiers(prog, s, k).get('SpecialDrinkRateMultiplier', 1.0)
        S, W = slot_odds(k, unl, True, mult, modifier), slot_odds(k, unl, False, mult, modifier)
    pats = next((v['DrinkDeckPatterns'] for v in (k.get('main_rule') or {}).values() if v.get('DrinkDeckPatterns')), None)         or [{'StrongDrinkCount': 1, 'WeakDrinkCount': 2, 'Weight': 45}, {'StrongDrinkCount': 2, 'WeakDrinkCount': 1, 'Weight': 45},
            {'StrongDrinkCount': 0, 'WeakDrinkCount': 3, 'Weight': 5}, {'StrongDrinkCount': 3, 'WeakDrinkCount': 0, 'Weight': 5}]
    tw = sum(p['Weight'] for p in pats)
    acc = {}
    for p in pats:
        slots = [list(S.items())] * p['StrongDrinkCount'] + [list(W.items())] * p['WeakDrinkCount']
        for combo in itertools.product(*slots):
            pr = p['Weight'] / tw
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
