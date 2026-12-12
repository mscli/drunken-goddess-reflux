"""Between showdowns: exact soul rules, bar-search decisions, and simulator-backed valuation.

Costs, appear conditions, pools, and effects match the game's data and native rules (DA_Soul_*,
SoulSubsystem::CanAppear / BuildSearchAssignments / GetEffectiveRequiredCoin). Soul values,
bar-drink trade-offs, and Challenge-mode round skips are measured by running whole simulated
showdowns (game.Game / search.playout_value) with and without each choice on paired random seeds."""
import math, random, time
import game, knowledge, modes, planner, routes, search

DRINK_CARD = {50: 8, 60: 5, 70: 9, 80: 6, 90: 4, 100: 10, 110: 7}   # special drink id -> card it gives
CARD_NAME = {1: 'Check', 2: 'Double-Fist', 3: 'Cool Off', 4: "Demon's Blessing", 5: 'Bell of Confusion',
             6: 'Breakthrough', 7: 'Doping', 8: 'Heaven or Hell', 9: 'Pukey Kiss', 10: 'Resetting Shot'}
ADJ = {'LUST': 'Lustful', 'ENVY': 'Envious', 'GREED': 'Greedy', 'GLUTTONY': 'Gluttonous', 'SLOTH': 'Slothful',
       'WRATH': 'Wrathful', 'PRIDE': 'Prideful', 'FAITH': 'Faithful', 'HOPE': 'Hopeful', 'CHARITY': 'Benevolent',
       'COURAGE': 'Courageous', 'JUSTICE': 'Just', 'PRUDENCE': 'Prudent', 'ORDER': 'Orderly', 'ICE': 'Cursed',
       'DAREKA': 'Lost', 'MISER': 'Miserly'}
ROMAN = {1: 'I', 2: 'II', 3: 'III', 4: 'IV', 5: 'V'}

# Fallback special drink IDs when knowledge.json is not loaded
SPECIAL_DRINK_IDS = frozenset((50, 60, 70, 80, 90, 100, 110, 120))
KEY_ASSET_TO_ID = modes.KEY_ASSET_TO_ID

_SIM_CACHE = {}


def _id(asset):
    try: return int(str(asset).split(' ')[0].rsplit('_', 1)[-1])
    except ValueError: return None


def soul_name(d, sid=''):
    """In-game name, or one in the game's style for souls not yet localized."""
    if d.get('SoulName') and not d['SoulName'].startswith('SOULS_'): return d['SoulName']
    parts = (d.get('SoulID') or sid).split('_')
    if len(parts) >= 3:
        word = ''.join(c for c in parts[-1] if c.isalpha())
        num = int(''.join(c for c in parts[-1] if c.isdigit()) or 0)
        name = f"{ADJ.get(word, word.capitalize())} Soul"
        return name + (f' {ROMAN.get(num, num)}' if parts[1] == 'UNIQUE' else '')
    return sid


def _unlocked_special_count(prog, k=None):
    unlocked = prog.get('UnlockedDrinks') or []
    drinks = (k or {}).get('drinks') or {}
    if drinks:
        spec = {f"DA_Drink_{v.get('DrinkID', 0):04d}" for v in drinks.values() if v.get('bIsSpecial')}
        return sum(1 for x in unlocked if str(x).split(' ')[0] in spec)
    return sum(1 for x in unlocked if _id(x) in SPECIAL_DRINK_IDS)


def available(d, prog, k=None, won=None):
    """Exact SoulSubsystem::CanAppear (normal and Challenge mode), plus optional AppearOn win/loss check."""
    if not d.get('bIsEnabled', True):
        return False
    prog = prog or {}
    sid = d.get('SoulID') or ''
    owned = prog.get('AcquiredSoulCounts') or {}
    if d.get('Category', 0) != 1 and owned.get(sid):
        return False   # Unique (0) and Special (2) souls are acquired once; Common (1) repeat
    if won is not None:
        ao = d.get('AppearOn', 0)
        if won and ao == 1:
            return False
        if not won and ao == 0:
            return False
    ac = d.get('AppearCondition') or {}
    if not all(owned.get(r) for r in ac.get('RequiredSoulIDs') or []):
        return False
    if modes.is_challenge(prog):
        # Challenge mode skips level, win count, special-drink count, and tip checks; excludes key-item souls
        if (d.get('AcquireEffect') or {}).get('GrantKeyItems'):
            return False
        return True
    lvl = prog.get('CurrentGameLevel') or 0
    if lvl and lvl < (ac.get('MinGameLevel') or 0):
        return False
    allowed = ac.get('AllowedGameLevels') or []
    if lvl and allowed and lvl not in allowed:
        return False
    req_wins = ac.get('RequiredLevelWinCount') or 0
    if req_wins and (prog.get('CurrentLevelWinCount') or 0) < req_wins:
        return False
    req_spec = ac.get('RequiredUnlockedSpecialDrinkCount') or 0
    if req_spec and _unlocked_special_count(prog, k) < req_spec:
        return False
    req_tip = ac.get('RequiredTipID')
    if req_tip and req_tip != 'None':
        tips = prog.get('AcquiredTipIDs')
        if tips is not None and req_tip not in tips:
            return False
    return True


def cost(d, prog, k=None):
    """Exact GetEffectiveRequiredCoin: clamp(floor(RequiredCoin * SoulCostMultiplier), 0, 2^31-1)."""
    mult = modes.hard_modifiers(prog, k=k).get('SoulCostMultiplier', 1.0)
    raw = max(0, d.get('RequiredCoin') or 0)
    return max(0, math.floor(raw * mult))


def pool_odds(prog, won=True, k=None):
    """Exact SoulSubsystem::BuildSearchAssignments odds for one search visit.

    Returns dict(fixed=[(spots, sid)], unique_prob={sid: p}, common_prob={sid: p}, slots=n)."""
    k = k or knowledge.load()
    all_souls = (k.get('souls') or {}).values()
    fixed = []
    used_spots = set()
    for d in all_souls:
        spots = d.get('FixedSpotCandidates') or []
        if d.get('bGuaranteedWhenAvailable') and spots and available(d, prog, k, won=won):
            fixed.append((list(spots), d['SoulID']))
            if len(spots) == 1:
                used_spots.add(spots[0])
    if not won:
        return {'fixed': fixed, 'unique_prob': {}, 'common_prob': {}, 'slots': 0}

    gl = modes.level_data((prog or {}).get('CurrentGameLevel') or 1, k)
    cand_spots = [sp for sp in (gl.get('SoulSpotCandidates') or [8, 7, 3, 9]) if sp not in used_spots]
    slots = min(gl.get('SoulDropCount', 3), len(cand_spots))
    u_rate = min(max(gl.get('UniqueSoulDrawRate', 80), 0), 100) / 100.0

    u_pool, c_pool = [], []
    for d in all_souls:
        if (d.get('DrawWeight') or 0) <= 0 or (d.get('FixedSpotCandidates') or []):
            continue
        if d.get('AppearOn', 0) not in (0, 2):
            continue
        if not available(d, prog, k, won=True):
            continue
        cat = d.get('Category', 0)
        if cat == 0 and not d.get('bGuaranteedWhenAvailable'):
            u_pool.append(d)
        elif cat == 1:
            c_pool.append(d)

    # Unique pool groups by DrawSeriesID (group weight = max DrawWeight in group, uniform member inside group)
    groups = {}
    for d in u_pool:
        ser = d.get('DrawSeriesID')
        key = d['SoulID'] if not ser or ser == 'None' else ser
        groups.setdefault(key, []).append(d)
    g_weights = {g: max(x.get('DrawWeight') or 0 for x in members) for g, members in groups.items()}
    g_tot = sum(g_weights.values())
    c_tot = sum(x.get('DrawWeight') or 0 for x in c_pool)

    eff_u = u_rate if (u_pool and c_pool) else (1.0 if u_pool else 0.0)
    eff_c = (1.0 - eff_u) if c_pool else 0.0
    unique_prob = {}
    if g_tot > 0 and eff_u > 0:
        for g, members in groups.items():
            gp = eff_u * (g_weights[g] / g_tot) / len(members)
            for m in members:
                unique_prob[m['SoulID']] = gp
    common_prob = {}
    if c_tot > 0 and eff_c > 0:
        for m in c_pool:
            common_prob[m['SoulID']] = eff_c * ((m.get('DrawWeight') or 0) / c_tot)
    return {'fixed': fixed, 'unique_prob': unique_prob, 'common_prob': common_prob, 'slots': slots}


def _describe_soul(d, prog):
    """Human-readable list of a soul's exact effects."""
    ranks = {int(k): v for k, v in (prog.get('SkillItemRanks') or {}).items()}
    unlocked = {_id(x) for x in prog.get('UnlockedDrinks') or []}
    ae = d.get('AcquireEffect') or {}
    pe = d.get('PassiveEffect') or {}
    ne = d.get('NextRoundEffect') or {}
    why = []
    for drink in ae.get('UnlockDrinks') or []:
        did = _id(drink)
        if did in unlocked:
            continue
        cid = DRINK_CARD.get(did)
        why.append(f'unlocks {CARD_NAME.get(cid, "a drink")} in deck')
    rank_cards = ae.get('RankUpSkillItems') or []
    if rank_cards:
        to = ae.get('RankUpTo') or 0
        lv = 'MAX' if to >= 3 else to + 1
        upgraded = [_id(c) for c in rank_cards if ranks.get(_id(c), 0) < to]
        if len(upgraded) > 1:
            why.append(f'base cards Lv{lv}')
        elif len(upgraded) == 1:
            why.append(f'{CARD_NAME.get(upgraded[0], "card")} Lv{lv}')
    if pe.get('AlcoholMaxBonus'): why.append(f"+{pe['AlcoholMaxBonus']} max")
    if pe.get('FreeChangeCountBonus'): why.append(f"+{pe['FreeChangeCountBonus']} free Change")
    if pe.get('HandLimitBonus'): why.append(f"+{pe['HandLimitBonus']} hand limit")
    if pe.get('RequiredAlcoholOffset'): why.append(f"cards {pe['RequiredAlcoholOffset']:+d} req")
    if ne.get('AlcoholMaxBonus'): why.append(f"+{ne['AlcoholMaxBonus']} max next fight")
    if ne.get('RequiredAlcoholOffset'): why.append(f"cards {ne['RequiredAlcoholOffset']:+d} req next fight")
    if ne.get('FreeChangeCountBonus'): why.append(f"+{ne['FreeChangeCountBonus']} free Change next fight")
    if ne.get('DrawSkillItemCount'): why.append(f"+{ne['DrawSkillItemCount']} start card next fight")
    if (ne.get('CoinGainedMultiplier') or 1) > 1: why.append(f"x{ne['CoinGainedMultiplier']:g} coins next fight")
    boosts = ne.get('SpecialDrinkRateBoosts') or []
    if boosts:
        did = _id(boosts[0].get('Drink')) if isinstance(boosts[0], dict) else None
        cid = DRINK_CARD.get(did)
        why.append(f"{CARD_NAME.get(cid, 'special drink')} x2 rate next fight")
    if ae.get('GrantKeyItems'): why.append('key item')
    return why


def apply_soul(prog, d, k=None):
    """Return a shallow-copied progress dict with soul d's Acquire, Passive, and NextRound effects applied."""
    prog = prog or {}
    out = dict(prog)
    ae = d.get('AcquireEffect') or {}
    pe = d.get('PassiveEffect') or {}
    ne = d.get('NextRoundEffect') or {}

    owned = dict(prog.get('AcquiredSoulCounts') or {})
    sid = d.get('SoulID')
    if sid:
        owned[sid] = owned.get(sid, 0) + 1
    out['AcquiredSoulCounts'] = owned

    if ae.get('UnlockDrinks'):
        unl = list(prog.get('UnlockedDrinks') or ['DA_Drink_0010', 'DA_Drink_0020'])
        for drink in ae['UnlockDrinks']:
            dn = str(drink).split(' ')[0]
            if dn not in unl:
                unl.append(dn)
        out['UnlockedDrinks'] = unl

    if ae.get('RankUpSkillItems'):
        ranks = {str(k_): v for k_, v in (prog.get('SkillItemRanks') or {}).items()}
        to = ae.get('RankUpTo') or 0
        for c in ae['RankUpSkillItems']:
            cid = _id(c)
            if cid is not None:
                ranks[str(cid)] = max(ranks.get(str(cid), 0), to)
        out['SkillItemRanks'] = ranks

    if ae.get('GrantKeyItems'):
        keys = list(prog.get('OwnedKeyItemIDs') or [])
        key_items = (k or {}).get('key_items') or {}
        for ki in ae['GrantKeyItems']:
            asset = str(ki).split(' ')[0]
            kid = (key_items.get(asset) or {}).get('KeyItemID') or KEY_ASSET_TO_ID.get(asset)
            if kid and kid not in keys:
                keys.append(kid)
        out['OwnedKeyItemIDs'] = keys

    if pe:
        cpt = dict(prog.get('CachedPassiveTotals') or {})
        for field in ('AlcoholMaxBonus', 'FreeChangeCountBonus', 'HandLimitBonus', 'RequiredAlcoholOffset'):
            if pe.get(field):
                cpt[field] = (cpt.get(field) or 0) + pe[field]
        out['CachedPassiveTotals'] = cpt

    if ne:
        art = dict(prog.get('ActiveRoundTotals') or {})
        for field in ('AlcoholMaxBonus', 'FreeChangeCountBonus', 'HandLimitBonus', 'RequiredAlcoholOffset', 'DrawSkillItemCount'):
            if ne.get(field):
                art[field] = (art.get(field) or 0) + ne[field]
        if (ne.get('CoinGainedMultiplier') or 1) > 1:
            art['CoinGainedMultiplier'] = (art.get('CoinGainedMultiplier') or 1.0) * ne['CoinGainedMultiplier']
        if ne.get('DrawSkillItemCandidates'):
            art['DrawSkillItemCandidates'] = list(art.get('DrawSkillItemCandidates') or []) + list(ne['DrawSkillItemCandidates'])
        if ne.get('SpecialDrinkRateBoosts'):
            art['SpecialDrinkRateBoosts'] = list(art.get('SpecialDrinkRateBoosts') or []) + list(ne['SpecialDrinkRateBoosts'])
        out['ActiveRoundTotals'] = art

    return out


def _pending_next_round_totals(prog, k=None):
    """Sum effects of souls already queued in PendingNextRoundSoulIDs for the upcoming showdown."""
    sids = (prog or {}).get('PendingNextRoundSoulIDs') or []
    if not sids:
        return {}
    souls_map = (k or {}).get('souls') or {}
    art = {}
    for sid in sids:
        d = souls_map.get(sid)
        ne = (d or {}).get('NextRoundEffect') or {}
        if not ne:
            continue
        for field in ('AlcoholMaxBonus', 'FreeChangeCountBonus', 'HandLimitBonus', 'RequiredAlcoholOffset', 'DrawSkillItemCount'):
            if ne.get(field):
                art[field] = (art.get(field) or 0) + ne[field]
        if (ne.get('CoinGainedMultiplier') or 1) > 1:
            art['CoinGainedMultiplier'] = (art.get('CoinGainedMultiplier') or 1.0) * ne['CoinGainedMultiplier']
        if ne.get('DrawSkillItemCandidates'):
            art['DrawSkillItemCandidates'] = list(art.get('DrawSkillItemCandidates') or []) + list(ne['DrawSkillItemCandidates'])
        if ne.get('SpecialDrinkRateBoosts'):
            art['SpecialDrinkRateBoosts'] = list(art.get('SpecialDrinkRateBoosts') or []) + list(ne['SpecialDrinkRateBoosts'])
    return art


def _merge_pending(prog, k=None):
    """Merge already-pending next-round souls into ActiveRoundTotals for simulating the next showdown."""
    prog = dict(prog or {})
    pend = _pending_next_round_totals(prog, k)
    if not pend:
        return prog
    art = dict(prog.get('ActiveRoundTotals') or {})
    for field in ('AlcoholMaxBonus', 'FreeChangeCountBonus', 'HandLimitBonus', 'RequiredAlcoholOffset', 'DrawSkillItemCount'):
        if pend.get(field):
            art[field] = (art.get(field) or 0) + pend[field]
    if (pend.get('CoinGainedMultiplier') or 1) > 1:
        art['CoinGainedMultiplier'] = (art.get('CoinGainedMultiplier') or 1.0) * pend['CoinGainedMultiplier']
    if pend.get('DrawSkillItemCandidates'):
        art['DrawSkillItemCandidates'] = list(art.get('DrawSkillItemCandidates') or []) + list(pend['DrawSkillItemCandidates'])
    if pend.get('SpecialDrinkRateBoosts'):
        art['SpecialDrinkRateBoosts'] = list(art.get('SpecialDrinkRateBoosts') or []) + list(pend['SpecialDrinkRateBoosts'])
    prog['ActiveRoundTotals'] = art
    return prog


def _build_start_snap(prog, lvl, wins, fam_max, target=None, bar_drink=False, k=None):
    """Canonical starting snapshot of a showdown from progress dict."""
    prog_lv = dict(prog, CurrentGameLevel=lvl, CurrentLevelWinCount=wins)
    p_max = modes.player_alcohol_max(prog_lv, include_pending=False)
    cur = 1 if bar_drink else 0
    goal = routes.goal(target, prog_lv)
    if goal == 'kiss' and 'KEY_GODDESS_FRAGMENT' in (prog_lv.get('OwnedKeyItemIDs') or []):
        goal = None
    if goal is None and not modes.is_challenge(prog_lv) and lvl == 3:
        if 'KEY_GODDESS_FRAGMENT' not in (prog_lv.get('OwnedKeyItemIDs') or []):
            goal = 'kiss'
    art = prog_lv.get('ActiveRoundTotals') or {}
    cpt = prog_lv.get('CachedPassiveTotals') or {}
    req_soul = (cpt.get('RequiredAlcoholOffset') or 0) + (art.get('RequiredAlcoholOffset') or 0)
    hl = (prog_lv.get('BaseHandLimit') or 4) + (cpt.get('HandLimitBonus') or 0) + (art.get('HandLimitBonus') or 0)
    dd = {}
    boosts = planner.round_drink_boosts(art)
    if boosts:
        dd['SpecialDrinkRateBoosts'] = boosts
    return {
        'turn': 1,
        'phase': 0,
        'rule_gauge': 1 if bar_drink else 0,
        'reverse_select': False,
        'coin_gain_mult': art.get('CoinGainedMultiplier') or 1.0,
        'coin_use_mult': 1.0,
        'player': {'cur': cur, 'max': p_max, 'glasses_drunk': 0, 'buffs': []},
        'fam': {'cur': cur, 'max': fam_max, 'buffs': []},
        'coins': prog_lv.get('CurrentCoins') if prog_lv.get('CurrentCoins') is not None else 200,
        'game_level': lvl,
        'round': prog_lv.get('CurrentRound') or 1,
        'hand_limit': prog_lv.get('BaseHandLimit') or 4,
        'hand_limit_total': hl,
        'hand': [],
        'glasses': [],
        'fam_effects': [],
        'trick_restriction': {},
        'drink_draw': dd,
        'ranks': dict(prog_lv.get('SkillItemRanks') or {}),
        'req_soul': req_soul,
        'goal': goal, 'route': target,
        'hard': modes.is_hard(prog_lv),
        'challenge': modes.is_challenge(prog_lv),
    }


def _setup_starting_hand(g, rng, prog, extra_rng=None):
    """Populate starting hand at showdown Begin: initial active tricks + Blessed Soul DrawSkillItemCount."""
    n_init = modes.initial_hand_count(prog)
    for _ in range(n_init):
        cid = g.draw_base(g.s['hand'])
        e = game.card(cid)
        if e:
            g.s['hand'].append(e)
    art = prog.get('ActiveRoundTotals') or {}
    n_extra = art.get('DrawSkillItemCount') or 0
    if n_extra > 0:
        cands = art.get('DrawSkillItemCandidates') or []
        parsed = [(_id(c.get('SkillItem')), max(1, c.get('Weight') or 1)) for c in cands if isinstance(c, dict)]
        parsed = [(cid, w) for cid, w in parsed if cid]
        if not parsed:
            parsed = [(1, 1), (2, 1), (3, 1)]
        ids, ws = zip(*parsed)
        er = extra_rng or rng
        for _ in range(n_extra):
            cid = er.choices(ids, weights=ws)[0]
            e = game.card(cid)
            if e:
                g.s['hand'].append(e)


def _sim_paired(prog0, prog1, lvl, wins, fam_max, target=None, bar_drink0=False, bar_drink1=False,
                n=24, seed=101, budget=0.8, k=None):
    """Run n paired whole-showdown playouts (same RNG seeds) comparing prog0 vs prog1.

    Returns (mean_val_diff, win_rate_0, win_rate_1, mean_coin_diff, count)."""
    p0 = dict(prog0, CurrentGameLevel=lvl, CurrentLevelWinCount=wins)
    p1 = dict(prog1, CurrentGameLevel=lvl, CurrentLevelWinCount=wins)
    s0 = _build_start_snap(p0, lvl, wins, fam_max, target=target, bar_drink=bar_drink0, k=k)
    s1 = _build_start_snap(p1, lvl, wins, fam_max, target=target, bar_drink=bar_drink1, k=k)
    b0 = search.boards_for(s0, p0)
    b1 = search.boards_for(s1, p1)
    # Run paired playouts with common random numbers for low-variance comparison
    dv = dc = w0 = w1 = cnt = 0
    t0 = time.time()
    for i in range(n):
        r0 = random.Random(seed * 100003 + i)
        e0 = random.Random(seed * 7919 + i)
        g0 = game.Game(s0, p0, rng=r0, boards=b0)
        _setup_starting_hand(g0, r0, p0, extra_rng=e0)
        res0 = g0.play()
        v0 = search.playout_value(g0, res0)
        c0 = g0.s.get('coins', 0) - g0.coins0

        r1 = random.Random(seed * 100003 + i)
        e1 = random.Random(seed * 7919 + i)
        g1 = game.Game(s1, p1, rng=r1, boards=b1)
        _setup_starting_hand(g1, r1, p1, extra_rng=e1)
        res1 = g1.play()
        v1 = search.playout_value(g1, res1)
        c1 = g1.s.get('coins', 0) - g1.coins0

        dv += (v1 - v0)
        dc += (c1 - c0)
        w0 += (res0 == 'win')
        w1 += (res1 == 'win')
        cnt += 1
        if time.time() - t0 > budget and cnt >= 8:
            break
    return dv / cnt, w0 / cnt, w1 / cnt, dc / cnt, cnt


def _cache_key(tag, prog, extra, target, n):
    prog = prog or {}
    cpt = prog.get('CachedPassiveTotals') or {}
    art = prog.get('ActiveRoundTotals') or {}
    return (
        tag, extra, target, n,
        prog.get('CurrentGameLevel'), prog.get('CurrentLevelWinCount'),
        prog.get('CurrentPlayerLevel'), prog.get('CurrentAlcoholMax'),
        prog.get('PersistentAlcoholMaxBonus'), prog.get('BaseHandLimit'),
        prog.get('InitialActiveTrickCount'), prog.get('InitialActiveTrickCountBonus'),
        prog.get('CurrentCoins'), prog.get('CurrentLP'), prog.get('OneNightCount'),
        modes.is_hard(prog), modes.is_challenge(prog),
        tuple(prog.get('UnlockedDrinks') or ()),
        tuple(sorted((str(k_), v) for k_, v in (prog.get('SkillItemRanks') or {}).items())),
        tuple(sorted((prog.get('OwnedKeyItemIDs') or []))),
        tuple(sorted((prog.get('PendingNextRoundSoulIDs') or []))),
        tuple(sorted((k_, v) for k_, v in cpt.items() if isinstance(v, (int, float)))),
        tuple(sorted((k_, v) for k_, v in art.items() if isinstance(v, (int, float)))),
        repr(planner.round_drink_boosts(art)),
        tuple(sorted((prog.get('AcquiredSoulCounts') or {}).items())),
    )


def coin_cost_in_wins(coins, price, prog=None, target=None):
    """Showdown-win units equal to spending `price` coins from stack `coins`."""
    if price <= 0:
        return 0.0
    return -search.runmodel.coin_value(coins, -price, prog, target)


def _is_next_round_only(d):
    ae, pe, ne = d.get('AcquireEffect') or {}, d.get('PassiveEffect') or {}, d.get('NextRoundEffect') or {}
    has_perm = bool(ae.get('UnlockDrinks') or ae.get('RankUpSkillItems') or ae.get('GrantKeyItems')
                    or any(pe.get(f) for f in ('AlcoholMaxBonus', 'FreeChangeCountBonus', 'HandLimitBonus', 'RequiredAlcoholOffset')))
    return bool(ne) and not has_perm


def value(d, prog, target=None, k=None, n=24, seed=101, budget=1.2):
    """Simulator-based valuation of soul d in expected showdown-wins gained over the rest of the run.

    Returns (gain_in_win_units, reasons). Uses paired whole-showdown playouts (game.Game) with
    and without the soul's exact effects."""
    prog = prog or {}
    k = k or knowledge.load()
    why = _describe_soul(d, prog)
    sid = d.get('SoulID') or ''
    owned = prog.get('AcquiredSoulCounts') or {}

    # Ending-route trap: 3rd Cursed Soul turns the Level 3 escape door into Ending 4
    if sid == 'SOULS_UNIQUE_ICE03' and target != 4:
        if owned.get('SOULS_UNIQUE_ICE01') and owned.get('SOULS_UNIQUE_ICE02'):
            return -10.0, why + ['completes the Cursed set (bad-end trap)']

    ck = _cache_key('soul', prog, sid, target, n)
    if ck in _SIM_CACHE:
        return _SIM_CACHE[ck], why

    base_prog = _merge_pending(prog, k)
    with_prog = apply_soul(base_prog, d, k)
    ae = d.get('AcquireEffect') or {}
    ne = d.get('NextRoundEffect') or {}

    gain = 0.0
    if search.runmodel.enabled(base_prog):
        # Both endpoints already include later fights, purchases and earned coins.
        lvl = base_prog['CurrentGameLevel']
        wins = base_prog.get('CurrentLevelWinCount') or 0
        fmax = modes.fam_alcohol_max(base_prog, k, wins=wins)
        if ae.get('GrantKeyItems'):
            gain = search.run_value(with_prog, target) - search.run_value(base_prog, target)
        else:
            gain, _, _, dc, _ = _sim_paired(base_prog, with_prog, lvl, wins, fmax, target=target,
                                            n=n, seed=seed, budget=budget, k=k)
            if (ne.get('CoinGainedMultiplier') or 1) > 1:
                # The multiplier itself only changes income. Price the measured
                # extra coins once, excluding noise from diverging policies.
                gain = search.runmodel.coin_value(base_prog['CurrentCoins'], max(0, dc), base_prog, target)
    elif _is_next_round_only(d):
        # Next-round souls apply only to the immediate next showdown (cleared on win or loss)
        lvl = base_prog.get('CurrentGameLevel') or 3
        wins = base_prog.get('CurrentLevelWinCount') or 0
        fmax = modes.fam_alcohol_max(base_prog, k, wins=wins)
        dv, _, _, dc, _ = _sim_paired(base_prog, with_prog, lvl, wins, fmax, target=target, n=n, seed=seed, budget=budget, k=k)
        coins = base_prog.get('CurrentCoins') or 200
        # Miser Soul and other coin multipliers earn value via simulated extra coins gained
        coin_gain = search.runmodel.coin_value(coins, max(0, int(dc)), base_prog, target) if (ne.get('CoinGainedMultiplier') or 1) > 1 else 0.0
        gain = dv + coin_gain
    else:
        # Permanent soul: evaluate across representative remaining showdowns in the run
        fights = modes.upcoming_fights(base_prog, target=target, k=k)
        per_tier_n = max(10, n // max(1, len(fights)))
        per_tier_budget = budget / max(1, len(fights))
        for idx, (weight, lvl, w_idx, fmax) in enumerate(fights):
            dv, _, _, _, _ = _sim_paired(
                base_prog, with_prog, lvl, w_idx, fmax, target=target,
                n=per_tier_n, seed=seed + idx * 31, budget=per_tier_budget, k=k,
            )
            gain += weight * dv

        # Progression/route-mandatory unlocks that gate advancing levels or reaching the picked ending
        keys_owned = set(base_prog.get('OwnedKeyItemIDs') or [])
        if ae.get('GrantKeyItems'):
            gain += 1.0
        if 'DA_Drink_0070' in (ae.get('UnlockDrinks') or []):
            unlocked = {_id(x) for x in base_prog.get('UnlockedDrinks') or []}
            if 70 not in unlocked and not modes.is_challenge(base_prog):
                if target in (9, 10) or (target is None and 'KEY_GODDESS_FRAGMENT' not in keys_owned):
                    gain += 1.0
        if sid == 'SOULS_UNIQUE_ICE03' and target == 4:
            gain += 1.0

    if len(_SIM_CACHE) > 256:
        _SIM_CACHE.clear()
    _SIM_CACHE[ck] = gain
    return gain, why


def bar_drink_advice(prog, target=None, k=None, n=24, seed=203, budget=0.8):
    """Simulate taking vs skipping the optional bar drink at Femme's stool (P1/F1/gauge1/+1 XP vs P0/F0/gauge0).

    Only available after a win, once per search, free (never offered in restroom after a loss)."""
    prog = prog or {}
    se = prog.get('Search') or {}
    if se.get('won') is False or prog.get('BarDrinkUsed') or se.get('bar_drink_used'):
        return None
    k = k or knowledge.load()
    ck = _cache_key('bardrink', prog, 'stool', target, n)
    if ck in _SIM_CACHE:
        dv, w0, w1 = _SIM_CACHE[ck]
    else:
        base_prog = _merge_pending(prog, k)
        lvl = base_prog.get('CurrentGameLevel') or 3
        wins = base_prog.get('CurrentLevelWinCount') or 0
        fmax = modes.fam_alcohol_max(base_prog, k, wins=wins)
        dv, w0, w1, _, _ = _sim_paired(
            base_prog, base_prog, lvl, wins, fmax, target=target,
            bar_drink0=False, bar_drink1=True, n=n, seed=seed, budget=budget, k=k,
        )
        if len(_SIM_CACHE) > 256:
            _SIM_CACHE.clear()
        _SIM_CACHE[ck] = (dv, w0, w1)

    xp = prog.get('CurrentTotalXP')
    xp_note = ''
    xp_bonus = 0.0
    if xp is not None:
        _, need, nxt = modes.xp_to_next_level(xp, hard=modes.is_hard(prog), k=k)
        if need is not None and need <= 15:
            xp_bonus = 0.005
            if need == 1:
                xp_note = ' (+1 XP levels up!)'
                xp_bonus = 0.05
    if search.runmodel.enabled(prog):
        xp_bonus = 0.
        if xp is not None and need == 1:
            # the +1 XP is awarded with the showdown's own XP; it only matters when it alone reaches the next level
            xp_bonus = search.run_value(modes.gain_xp(prog, 1, k), target) - search.run_value(prog, target)
    total = dv + xp_bonus
    take = total >= 0.0
    diff_pct = (w1 - w0) * 100
    text = (f"Bar drink (free, P1/F1/g1 +1 XP): {'TAKE' if take else 'Skip'} "
            f"({w1:.0%} vs {w0:.0%}, {diff_pct:+.0f}%){xp_note}")
    return dict(take=take, gain=total, w_with=w1, w_without=w0, text=text)


def challenge_skip_advice(prog, k=None, n=20, seed=307, budget=0.8):
    """Advise whether to pay 400c (skip 5) or 800c (skip 10) in Challenge mode (Level 5: 99 Showdowns).

    Judged by simulated showdown survival rate over the skipped rounds vs coin cost."""
    prog = prog or {}
    if not modes.is_challenge(prog):
        return None
    opts = modes.challenge_skip_options(prog, k)
    if not opts:
        return None
    k = k or knowledge.load()
    wins = prog.get('CurrentLevelWinCount') or 0
    coins = prog.get('CurrentCoins') or 0
    lp = prog.get('CurrentLP') or 0

    ck = _cache_key('cskip', prog, wins, None, n)
    if ck in _SIM_CACHE:
        w_rate = _SIM_CACHE[ck]
    else:
        base_prog = _merge_pending(prog, k)
        fmax = modes.fam_alcohol_max(base_prog, k, wins=wins)
        _, w_rate, _, _, _ = _sim_paired(base_prog, base_prog, 5, wins, fmax, target=11, n=n, seed=seed, budget=budget, k=k)
        _SIM_CACHE[ck] = w_rate

    # Approximate probability of surviving k consecutive fights without losing all (lp + 1) lives
    def surv_prob(w, count, lives):
        # DP: prob of winning `count` fights before taking `lives + 1` losses
        dp = {(0, l): 1.0 for l in range(lives + 1)}
        for rem in range(1, count + 1):
            for l in range(lives + 1):
                lose_p = dp[(rem, l - 1)] if l > 0 else 0.0
                dp[(rem, l)] = w * dp[(rem - 1, l)] + (1.0 - w) * lose_p
        return dp[(count, lives)]

    best = None
    for skip_n, skip_cost in sorted(opts, reverse=True):
        risk_saved = 1.0 - surv_prob(max(0.01, min(0.99, w_rate)), skip_n, lp)
        # Keep a small reserve for rule swaps unless coins are near cap or survival risk is high
        price_val = coin_cost_in_wins(coins, skip_cost, prog, 11)
        net = risk_saved - price_val
        if search.runmodel.enabled(prog):
            skipped = dict(prog, CurrentCoins=coins-skip_cost, CurrentLevelWinCount=wins+skip_n)
            net = search.run_value(skipped, 11) - search.run_value(prog, 11)
        if best is None or net > best['net']:
            best = dict(skip=skip_n, cost=skip_cost, risk_saved=risk_saved, net=net, win_rate=w_rate)
    if best and best['net'] > (0 if search.runmodel.enabled(prog) else 0.02):
        best['take'] = True
        best['text'] = (f"Challenge skip +{best['skip']} rounds ({best['cost']}c): TAKE "
                        f"(avoids {best['risk_saved']:.0%} wipe risk at {w_rate:.0%}/fight)")
    else:
        top = best or {'skip': opts[0][0], 'cost': opts[0][1], 'risk_saved': 0.0, 'net': 0.0}
        best = dict(top, take=False,
                    text=f"Challenge skip ({top['cost']}c for +{top['skip']}): save coins ({w_rate:.0%}/fight)")
    return best


def offer_advice(soul_id, prog, target=None, k=None, n=24):
    """Advice for one soul being offered right now, judged by simulated run-win gain vs coin cost."""
    k = k or knowledge.load()
    d = (k.get('souls') or {}).get(soul_id)
    if not d:
        return None
    gain, why = value(d, prog, target, k=k, n=n)
    c = cost(d, prog, k)
    coins = (prog or {}).get('CurrentCoins') or 0
    threshold = coin_cost_in_wins(coins, c, prog, target)
    take = coins >= c and (gain > threshold if c > 0 else gain >= 0)
    name = soul_name(d, soul_id)
    if _is_next_round_only(d):
        tag = f" ({gain:+.1%} next)"
    elif -5.0 < gain < 5.0:
        tag = f" ({gain:+.1%} run chance)" if search.runmodel.enabled(prog) else f" ({gain:+.2f} wins)"
    else:
        tag = ''
    reason = f": {', '.join(why[:2])}" if why else ''
    return dict(take=take, gain=gain, cost=c,
                text=f"{'TAKE' if take else 'Skip'} {name} ({c:g}c){reason}{tag}")


def _search_event_lines(prog, target=None):
    """Advice for non-soul bar/search spots: rabbits, doors, paintings, and lose-search restroom notes."""
    se = (prog or {}).get('Search') or {}
    spots = se.get('spots') or []
    out = []
    # 1. Rabbits (coin and memo rabbits both pay +50 coins and spend 0 searches)
    rabbits = [x for x in spots if not x.get('done') and ('Rabbit' in (x.get('kind') or '') or x.get('id') in (20, 21, 22, 23, 24, 25, 28, 30))]
    if rabbits:
        from planner import RABBIT_COINS
        ids = ', '.join(str(x.get('id')) for x in rabbits if x.get('id') is not None)
        out.append(f"> Catch rabbit{'s' if len(rabbits) > 1 else ''}" + (f" (spot {ids})" if ids else '') + f": +{RABBIT_COINS} coins each, free (0 searches)")
    # 2. Femme's room door (when FamInRoom after overkill win at L3+)
    if (prog or {}).get('bFamInRoom'):
        nights = (prog or {}).get('OneNightCount') or 0
        if target == 2:
            out.append(f"> Femme's room door: enter room (One Night {nights + 1}/3)")
        else:
            out.append("> Femme's room door: choose 'Ready' to bring her back to the bar counter")
    # 3. Paintings (triptych: FamRoomPainting -> ToiletPainting -> BarPainting -> Ending 7 if not yet seen)
    achieved = set((prog or {}).get('AchievedEndingIDs') or [])
    painting_spots = [x for x in spots if not x.get('done') and x.get('id') in (19, 31, 32)]
    if painting_spots and not modes.is_challenge(prog):
        has_bar_painting = any(x.get('id') == 31 for x in painting_spots)
        if has_bar_painting and 7 not in achieved:
            if target == 7:
                out.append("> Inspect the Bar Painting (spot 31) -> Ending 7")
            else:
                out.append("! Do NOT inspect the Bar Painting (spot 31): it triggers Ending 7 and ends the run")
        elif target == 7:
            labels = {32: 'Room Painting', 19: 'Restroom Painting', 31: 'Bar Painting'}
            names = ', '.join(labels[x['id']] for x in painting_spots if x.get('id') in labels)
            if names:
                out.append(f"> Inspect {names} (triptych progress, 0 searches)")
    # 4. After-loss restroom search note
    if se.get('won') is False:
        out.append("  Restroom search after loss (no bar drink; spot 12 has the next Cursed Soul for 10c)")
    return out


def retry_targets(prog, target=None, k=None):
    """[(run_value, ending or None)] after pressing Retry, best first: the picked route and every ending not seen
    yet (runmodel.finished scores the endings a run cannot repeat as 0 while the run's list is kept)."""
    mode = modes.retry_mode(prog)
    state = modes.retry_state(prog, mode, k)
    if state is None or not search.runmodel.enabled(state): return mode, state, []
    seen = set(state.get('AchievedEndingIDs') or [])
    if modes.is_challenge(state):
        cands = {11}
    else:   # the Challenge ending is played from the title's Challenge mode, not from a story Retry
        cands = ({target} | {e for e in routes.ENDINGS if e not in seen}) - {11}
    out = [(search.run_value(state, e), e) for e in cands]
    out.sort(key=lambda x: (-x[0], x[1] or 0))
    return mode, state, out


def retry_advice(prog, target=None, k=None):
    """Lines for the growth screen after an ending (WB_GameOver): what Retry keeps and loses, and which ending the
    retried run is best placed for (runmodel.run_value of the state Retry restores)."""
    prog = prog or {}
    mode, state, ranked = retry_targets(prog, target, k)
    if mode == 'title':
        return ['  Growth screen: this ending has no Retry; Title is the only button']
    what, keeps, loses = modes.RETRY_EFFECT[mode]
    out = [f'> Retry: {what}', f'  keeps {keeps}', f'  loses {loses}']
    if not ranked: return out
    names = dict(routes.picker(prog))
    label = lambda e: names.get(e, 'run') if e else 'the story'
    best_v, best = ranked[0]
    picked = next((v for v, e in ranked if e == target), None)
    if picked is not None:
        out.append(f"  {label(target)} after Retry: ~{picked:.0%}")
    if best != target and best_v > (picked or 0):
        out.append(f"> then play for {label(best)} (~{best_v:.0%}, F10)")
    return out


def bar_advice(prog, target=None, k=None, n=24):
    """Lines for the bar/restroom search phase: progression, warnings, events, souls, bar drink, and skips."""
    k = k or knowledge.load()
    prog = prog or {}
    if prog.get('GrowthScreen'):
        return retry_advice(prog, target, k)
    se = prog.get('Search') or {}
    assign = {str(a): b for a, b in (se.get('assign') or {}).items()}
    spots = se.get('spots') or []
    cur = next((x for x in spots if x.get('name') and x.get('name') == se.get('interacting')), None)
    out = []
    seen = set()
    order = ([cur] if cur else []) + [x for x in spots if x is not cur]
    for x in order:
        sid = x.get('soul_id') or assign.get(str(x.get('id')))
        if not sid or sid in seen:
            continue
        if x.get('done') and x is not cur:
            continue
        seen.add(sid)
        a = offer_advice(sid, prog, target, k, n=n)
        if not a:
            continue
        tag = 'this soul: ' if x is cur else ''
        out.append(('> ' if a['take'] else '  ') + tag + a['text'])

    # Non-soul search events (rabbits, doors, paintings, restroom note)
    out = _search_event_lines(prog, target) + out

    # Bar drink advice (only after a win, when not yet used this search)
    if se.get('won') is not False and not (prog.get('BarDrinkUsed') or se.get('bar_drink_used')):
        bd = bar_drink_advice(prog, target, k, n=min(n, 20))
        if bd:
            out.append(('> ' if bd['take'] else '  ') + bd['text'])

    # Challenge mode skip advice (Level 5: 99 Showdowns)
    cs = challenge_skip_advice(prog, k, n=min(n, 20))
    if cs:
        out.append(('> ' if cs['take'] else '  ') + cs['text'])

    if se.get('left') is not None:
        mx = se.get('max')
        cnt = f"{se['left']}/{mx}" if mx else str(se['left'])
        out.append(f"  searches left: {cnt}")
    return routes.next_steps(prog) + out


def shopping_list(prog, target=None, k=None, n=4, sim_n=16):
    """Best souls still available, ranked by simulated run-win gain per coin."""
    k = k or knowledge.load()
    rows = []
    for sid, d in (k.get('souls') or {}).items():
        if not available(d, prog, k):
            continue
        if d.get('AppearOn') == 1 and sid not in ('SOULS_UNIQUE_ICE01', 'SOULS_UNIQUE_ICE02', 'SOULS_UNIQUE_ICE03'):
            continue
        gain, why = value(d, prog, target, k=k, n=sim_n, budget=0.4)
        if gain <= 0:
            continue
        c = cost(d, prog, k) or 1
        rows.append((gain / c, gain, c, soul_name(d, sid), why))
    rows.sort(reverse=True)
    return [f"{name} ({c:g}c, {gain:+.1%}): {', '.join(why[:2])}" for _, gain, c, name, why in rows[:n]]
