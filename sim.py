"""Plays whole showdowns forward with the solver as the player, to measure what a rule really costs you
(win chance and turns) instead of guessing. Used for Femme's rule offers. Rules are applied with the same
effects the game uses (Brain Fog +20 card requirement, Trick Tax 100 coins per card, Sudden Death / Armageddon
drink limits, Double/Triple ABV, Demon's Decree, Last Call, Astaquila halving her intoxication)."""
import random

# CDO overrides for the drink-draw abilities. SourceType 1 matches a strength
# class, 2 matches every drink. Only Sudden Death builds an ABV whitelist.
TRANSFORMS = {
    'Armageddon': [(1, 1, 40, 100), (1, 0, 30, 100)],
    'Astakila': [(0, 20, 120, 100)],
    'Chaser': [(2, None, 30, 30)],
    'HellSpiritus': [(1, 1, 40, 20), (0, 10, 40, 100)],
}


RESTRICTIONS = {'BrainFog': dict(RequiredAlcoholAddition=20), 'TrickTax': dict(TrickUseCoinCost=100)}
_RULE_K = None
_RULE_DATA = ({}, {})


def _fallback_modifiers():
    out = {}
    for key, rules in TRANSFORMS.items():
        out[key] = dict(AdditionalTransformRules=[dict(
            SourceType=kind, SourceAlcoholType=source if kind == 1 else 0,
            SourceDrink=f'DA_Drink_{source:04d}' if kind == 0 else None,
            TargetDrink=f'DA_Drink_{target:04d}', Rate=rate, bRequireTargetUnlocked=False) for kind, source, target, rate in rules])
    out['SuddenDeath'] = dict(AllowedAlcohols=[5, 9], TemporarilyDrawableDrinks=['DA_Drink_0040'])
    out['Chaser']['TemporarilyDrawableDrinks'] = ['DA_Drink_0030']
    return out


def rule_data():
    """({ability: drink-draw modifier}, {ability: trick restriction}) for the Blueprint rule abilities: read from the
    rule CDOs in knowledge.json's rule_abilities (python knowledge.py --import-paks) when present, else the same
    numbers as constants. Cached per loaded knowledge.json."""
    global _RULE_K, _RULE_DATA
    import advisor
    k = advisor.K or {}
    if k is _RULE_K: return _RULE_DATA
    mods, restr = _fallback_modifiers(), {a: dict(r) for a, r in RESTRICTIONS.items()}
    for cls, cdo in (k.get('rule_abilities') or {}).items():
        if not isinstance(cdo, dict): continue
        key = cls.removesuffix('_C').split('_')[-1]
        m = cdo.get('Modifier')
        if isinstance(m, dict):
            mod = {}
            if m.get('AdditionalTransformRules'):
                mod['AdditionalTransformRules'] = [dict(
                    SourceType=t.get('SourceType', 0), SourceAlcoholType=t.get('SourceAlcoholType', 0) if t.get('SourceType') == 1 else 0,
                    SourceDrink=t.get('SourceDrink') if t.get('SourceType', 0) == 0 else None,
                    TargetDrink=t.get('TargetDrink'), Rate=t.get('Rate', 0), bRequireTargetUnlocked=bool(t.get('bRequireTargetUnlocked')))
                    for t in m['AdditionalTransformRules'] if isinstance(t, dict)]
            for f in ('AllowedAlcohols', 'TemporarilyDrawableDrinks'):
                if m.get(f): mod[f] = list(m[f])
            if mod: mods[key] = mod
        r = cdo.get('Restriction')
        if isinstance(r, dict) and key in restr:
            restr[key] = {f: v for f, v in r.items() if f in restr[key]} or restr[key]
    _RULE_K, _RULE_DATA = k, (mods, restr)
    return _RULE_DATA


def drink_modifier(s):
    live = s.get('drink_draw') or {}
    if live.get('AllowedAlcohols') or live.get('AdditionalTransformRules'): return live
    mod = dict(live)
    seen = set()
    mods = rule_data()[0]
    for name, _ in s.get('fam_effects') or []:
        key = name.removesuffix('_C').split('_')[-1]
        if key in seen: continue
        seen.add(key)
        m = mods.get(key)
        if not m: continue
        for f in ('AllowedAlcohols', 'TemporarilyDrawableDrinks'):
            if f in m: mod[f] = list(m[f])
        for t in m.get('AdditionalTransformRules') or ():
            mod.setdefault('AdditionalTransformRules', []).append(dict(t))
    return mod


def allowed_alcohols(s):
    return drink_modifier(s).get('AllowedAlcohols') or []


def randomize_hand(hand, s, prog, rng):
    """4e08360: one uniform draw per selectable card, with replacement."""
    import advisor
    prog = prog or advisor.live_progress() or {}
    unlocked = prog.get('UnlockedSkillItems') or ['1', '2', '3']
    pool = set()
    cards = (advisor.K or {}).get('cards', {})
    for ref in unlocked:
        key = str(ref).split()[0].split('_')[-1]
        if not key.isdigit(): continue
        cid = int(key)
        data = cards.get(str(cid), {})
        if data.get('RandomDrawRate', int(cid in (1, 2, 3))) > 0 and data.get('bCanSelect', True):
            pool.add(cid)
    allowed = allowed_alcohols(s)
    for name in prog.get('UnlockedDrinks') or []:
        did = int(name.split()[0].split('_')[-1])
        cid = advisor.special_card(did)
        drink = (advisor.K or {}).get('drinks', {}).get(str(did), {})
        if cid and drink.get('bIsEnabled', True) and not drink.get('bDrawOnlyByTransform') and (
                not allowed or drink.get('Alcohol') in allowed):
            pool.add(cid)
    choices = sorted(pool)
    if not choices: return hand
    changed = [(advisor.card_entry(rng.choice(choices)) or h)
               if h.get('can_select', True) and h['id'] not in advisor.PASSIVE_OFFSETS else h for h in hand]
    if 'limit_type' in s: seal_other_types(changed, s['limit_type'])
    return changed


def seal_other_types(hand, keep):
    """Limit also listens for changes to the hand (4dd2db0)."""
    import advisor
    for i, h in enumerate(hand):
        if h['id'] != keep and h['id'] not in advisor.PASSIVE_OFFSETS and not h.get('sealed'):
            hand[i] = dict(h, sealed=True, rule_seal=True)


def alter_hand(s, ability, rng, prog):
    import advisor
    hand = s['hand']
    if not hand: return
    if ability == 'ChangeAllTricksRandom':
        s['hand'] = randomize_hand(hand, s, prog, rng)
    elif ability in ('Hangover', 'ReplaceRandomTrick'):
        candidates = [i for i, h in enumerate(hand) if h['id'] != 201]
        if not candidates: return
        i = rng.choice(candidates)
        old = hand[i]['id']
        del hand[i]
        buzz = advisor.card_entry(201) or dict(id=201, can_select=False, rank_req=[0], sealed=False, facedown=False)
        hand.append(buzz)
        buffs = list(s['player'].get('buffs', []))
        if old in advisor.PASSIVE_OFFSETS:
            for j, b in enumerate(buffs):
                if advisor.is_offset(b) and b['value'] == advisor.PASSIVE_OFFSETS[old]:
                    del buffs[j]
                    break
        buffs.append(dict(effect='OffsetAlcoholResult', value=1))
        s['player'] = dict(s['player'], buffs=buffs)
    elif ability in ('LockRandomTrickType', 'SealRandomTricks'):
        s['simulated_seal'] = True
        candidates = [i for i, h in enumerate(hand) if not h.get('sealed') and h['id'] not in advisor.PASSIVE_OFFSETS]
        if not candidates: return
        if ability == 'LockRandomTrickType':
            ctx = advisor.Ctx(s)
            usable = [i for i in candidates if ctx.usable(hand[i], ctx.P['cur'], ctx.P['max'], s.get('coins', 0))]
            types = list(dict.fromkeys(hand[i]['id'] for i in usable or candidates))
            keep = rng.choice(types)
            if keep == 1 and rng.choice((True, False, False)): keep = rng.choice(types)
            s['limit_type'] = keep
            seal_other_types(hand, keep)
        else:
            seal = [i for i in candidates if rng.choice(range(4 if hand[i]['id'] == 1 else 3)) == 0]
            if not seal: seal = [rng.choice(candidates)]
            for i in seal: hand[i] = dict(hand[i], sealed=True, rule_seal=True)


def expired(s):
    """Remove this turn's modifiers before the next offer."""
    if not s.get('fam_effects') and not s.get('reverse_select'): return s
    fam = dict(s['fam'], buffs=[b for b in s['fam'].get('buffs', []) if 'OverkillOnly' not in b['effect']])
    seal_rule = any('LockRandomTrickType' in a or 'SealRandomTricks' in a for a, _ in s.get('fam_effects', []))
    hand = [dict(h, sealed=False, rule_seal=False) if h.get('rule_seal') or
            (h.get('sealed') and seal_rule and not s.get('simulated_seal')) else h for h in s['hand']]
    draw = {k: v for k, v in (s.get('drink_draw') or {}).items() if k == 'SpecialDrinkRateBoosts'}
    s = dict(s)
    s.pop('limit_type', None)
    s.pop('simulated_seal', None)
    return dict(s, fam=fam, hand=hand, reverse_select=False, fam_effects=[], trick_restriction={}, drink_draw=draw,
                coin_use_mult=1, first_used_trick=-1)


def with_rules(s, abilities, rng=None, prog=None):
    """the snapshot with extra rule abilities [(name, magnitude)] switched on"""
    s2 = dict(s, fam_effects=list(s.get('fam_effects', [])) + list(abilities),
              trick_restriction=dict(s.get('trick_restriction') or {}), drink_draw=dict(s.get('drink_draw') or {}),
              fam=dict(s['fam']), hand=list(s['hand']))
    for a, m in abilities:
        if a == 'ReverseGlassSelect': s2['reverse_select'] = True
        elif a == 'MultiplyCostCoin': s2['coin_use_mult'] = m
        elif a == 'BrainFog':
            add = rule_data()[1]['BrainFog'].get('RequiredAlcoholAddition', 20)
            s2['trick_restriction']['RequiredAlcoholAddition'] = (s2['trick_restriction'].get('RequiredAlcoholAddition') or 0) + add
        elif a == 'TrickTax': s2['trick_restriction']['TrickUseCoinCost'] = rule_data()[1]['TrickTax'].get('TrickUseCoinCost', 100)
        elif a in ('Astakila', 'HalveFamAlcoholAstequila'):
            s2['fam']['cur'] //= 2
        elif a in ('LockRandomTrickType', 'ChangeAllTricksRandom', 'ReplaceRandomTrick', 'Hangover', 'SealRandomTricks'):
            alter_hand(s2, a, rng or random, prog)
    s2['drink_draw'] = drink_modifier(s2)
    return s2


def play(s, rng, max_turns=30):
    """one showdown from s with the solver playing; returns (won, turns)"""
    import game
    g = game.Game(dict(s, glasses=[]), rng=rng)
    for turn in range(1, max_turns + 1):
        result = g.turn()
        if result: return result == 'win', turn
    return False, max_turns


def win_rate(s, abilities=(), n=24, seed=1):
    """(win chance, average turns) over n simulated showdowns; the same seeds are used for every rule set so
    differences come from the rule, not luck"""
    wins = turns = 0
    for i in range(n):
        rng = random.Random(seed * 1000 + i)
        w, t = play(with_rules(s, abilities, rng), rng)
        wins += w; turns += t
    return wins / n, turns / n
