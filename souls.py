"""Between showdowns: which souls are worth their coins, from the game's soul data (knowledge.json) and your
live progress. Values are in "Femme points" per showdown (est.); costs and effects are exact game data."""
import knowledge

# how much a card is worth to you with the overlay (it already shows every glass, so Check is weak)
CARD_POWER = {1: 0.2, 2: 0.6, 3: 0.7, 4: 0.9, 5: 1.0, 6: 0.5, 7: 0.5, 8: 0.6, 9: 1.0, 10: 0.3}
DRINK_CARD = {50: 8, 60: 5, 70: 9, 80: 6, 90: 4, 100: 10, 110: 7}   # special drink id -> card it gives


def _id(asset):
    try: return int(str(asset).split(' ')[0].rsplit('_', 1)[-1])
    except ValueError: return None


CARD_NAME = {1: 'Check', 2: 'Double-Fist', 3: 'Cool Off', 4: "Demon's Blessing", 5: 'Bell of Confusion',
             6: 'Breakthrough', 7: 'Doping', 8: 'Heaven or Hell', 9: 'Pukey Kiss', 10: 'Resetting Shot'}
ADJ = {'LUST': 'Lustful', 'ENVY': 'Envious', 'GREED': 'Greedy', 'GLUTTONY': 'Gluttonous', 'SLOTH': 'Slothful',
       'WRATH': 'Wrathful', 'PRIDE': 'Prideful', 'FAITH': 'Faithful', 'HOPE': 'Hopeful', 'CHARITY': 'Benevolent',
       'COURAGE': 'Courageous', 'JUSTICE': 'Just', 'PRUDENCE': 'Prudent', 'ORDER': 'Orderly', 'ICE': 'Cursed',
       'DAREKA': 'Lost', 'MISER': 'Miserly'}
ROMAN = {1: 'I', 2: 'II', 3: 'III', 4: 'IV', 5: 'V'}


def soul_name(d, sid=''):
    """in-game name, or one in the game's style for souls you haven't met yet (SOULS_UNIQUE_LUST01 -> Lustful Soul I)"""
    if d.get('SoulName') and not d['SoulName'].startswith('SOULS_'): return d['SoulName']
    parts = (d.get('SoulID') or sid).split('_')
    if len(parts) >= 3:
        word = ''.join(c for c in parts[-1] if c.isalpha())
        num = int(''.join(c for c in parts[-1] if c.isdigit()) or 0)
        name = f"{ADJ.get(word, word.capitalize())} Soul"
        return name + (f' {ROMAN.get(num, num)}' if parts[1] == 'UNIQUE' else '')
    return sid


def available(d, prog):
    owned = prog.get('AcquiredSoulCounts') or {}
    if d.get('Category') == 0 and owned.get(d['SoulID']): return False   # unique souls are taken once
    ac = d.get('AppearCondition') or {}
    lvl = prog.get('CurrentGameLevel') or 0
    if lvl < (ac.get('MinGameLevel') or 0): return False
    if ac.get('AllowedGameLevels') and lvl not in ac['AllowedGameLevels']: return False
    return all(owned.get(r) for r in ac.get('RequiredSoulIDs') or [])


def value(d, prog, target=None):
    """(points, reasons) for buying soul d now"""
    ranks = {int(k): v for k, v in (prog.get('SkillItemRanks') or {}).items()}
    unlocked = {_id(x) for x in prog.get('UnlockedDrinks') or []}
    ae, pe, ne = d.get('AcquireEffect') or {}, d.get('PassiveEffect') or {}, d.get('NextRoundEffect') or {}
    pts, why = 0.0, []
    for drink in ae.get('UnlockDrinks') or []:
        did = _id(drink)
        if did in unlocked: continue
        card = DRINK_CARD.get(did)
        v = 6 * CARD_POWER.get(card, 0.5)
        if card == 9 and target in (9, 10): v += 25
        pts += v; why.append(f'adds {CARD_NAME.get(card, "a card")} to the deck')
    for card in ae.get('RankUpSkillItems') or []:
        cid = _id(card); to = ae.get('RankUpTo') or 0
        if ranks.get(cid, -1) < to:
            pts += 2.5 * CARD_POWER.get(cid, 0.5)
            lv = 'MAX' if to >= 3 else to + 1
            why.append(f'{CARD_NAME.get(cid, "card")} Lv{lv}' if cid in CARD_NAME else f'cards Lv{lv}')
    # max is the run's key resource: whole simulated showdowns gain ~3% win chance per max point (search.py),
    # and a passive bonus counts in every showdown left in the run
    if pe.get('AlcoholMaxBonus'): pts += 5.0 * pe['AlcoholMaxBonus']; why.append(f"+{pe['AlcoholMaxBonus']} max")
    if pe.get('FreeChangeCountBonus'): pts += 3 * pe['FreeChangeCountBonus']; why.append('+1 free Change')
    if pe.get('HandLimitBonus'): pts += 4 * pe['HandLimitBonus']; why.append('+1 hand size')
    if ne.get('AlcoholMaxBonus'): pts += 2.0 * ne['AlcoholMaxBonus']; why.append(f"+{ne['AlcoholMaxBonus']} max next fight")
    if ne.get('RequiredAlcoholOffset'): pts += 2; why.append(f"cards -{-ne['RequiredAlcoholOffset']} req next fight")
    if ne.get('FreeChangeCountBonus'): pts += 1.5 * ne['FreeChangeCountBonus']; why.append('+1 free Change next fight')
    if ne.get('DrawSkillItemCount'): pts += 2 * ne['DrawSkillItemCount']; why.append('+1 card next fight')
    if (ne.get('CoinGainedMultiplier') or 1) > 1: pts += 3; why.append(f"x{ne['CoinGainedMultiplier']:g} coins next fight")
    if ne.get('SpecialDrinkRateBoosts'): pts += 1; why.append('its drink shows up more')
    if ae.get('GrantKeyItems'): pts += 20; why.append('key item')
    if (ae.get('RankUpSkillItems') or ae.get('UnlockDrinks')) and d.get('Category') == 0: pts += 0.5   # opens the next soul in its series
    if d['SoulID'] == 'SOULS_UNIQUE_ICE03' and target != 4:
        owned = prog.get('AcquiredSoulCounts') or {}
        if owned.get('SOULS_UNIQUE_ICE01') and owned.get('SOULS_UNIQUE_ICE02'):
            pts -= 100; why.append('completes the Cursed set (bad-end trap)')
    return pts, why


def coin_value(coins, cost):
    """est. worth of one coin in Femme points. Coins cap at 999 (MaxCoins) and are mainly needed for rule swaps
    (200-350) and Trick Tax, so with a big stack a soul is nearly free."""
    spare = coins - cost
    return 0.0 if spare >= 600 else 0.02 if spare >= 350 else 0.05 if spare >= 150 else 0.15


def bar_advice(prog, target=None, k=None):
    """lines for the bar search: the soul you're looking at first, then the other souls placed this visit"""
    k = k or knowledge.load()
    se = prog.get('Search') or {}
    assign = {str(a): b for a, b in (se.get('assign') or {}).items()}
    spots = se.get('spots') or []
    cur = next((x for x in spots if x.get('name') and x.get('name') == se.get('interacting')), None)
    out = []
    seen = set()
    order = ([cur] if cur else []) + [x for x in spots if x is not cur]
    for x in order:
        sid = x.get('soul_id') or assign.get(str(x.get('id')))
        if not sid or sid in seen: continue
        if x.get('done') and x is not cur: continue
        seen.add(sid)
        a = offer_advice(sid, prog, target, k)
        if not a: continue
        tag = 'this soul: ' if x is cur else ''
        out.append(('> ' if a['take'] else '  ') + tag + a['text'])
    if out and se.get('left') is not None:
        out.append(f"  searches left: {se['left']}")
    import routes
    return routes.next_steps(prog) + out


def cost(d, prog, k=None):
    mult = 1.0
    if prog.get('hard'):
        for v in ((k or {}).get('main_rule') or {}).values():
            mult = (v.get('HardModifiers') or {}).get('SoulCostMultiplier', 1.0)
    return (d.get('RequiredCoin') or 0) * mult


def offer_advice(soul_id, prog, target=None, k=None):
    """advice for one soul being offered right now"""
    k = k or knowledge.load()
    d = (k.get('souls') or {}).get(soul_id)
    if not d: return None
    pts, why = value(d, prog, target)
    c = cost(d, prog, k)
    coins = prog.get('CurrentCoins') or 0
    take = pts > 0 and coins >= c and pts >= c * coin_value(coins, c)
    name = soul_name(d, soul_id)
    return dict(take=take, text=f"{'TAKE' if take else 'Skip'} {name} ({c:g}c)" + (f": {', '.join(why[:2])}" if why else ''))


def shopping_list(prog, target=None, k=None, n=4):
    """best souls you could still get, ranked by value per coin"""
    k = k or knowledge.load()
    rows = []
    for sid, d in (k.get('souls') or {}).items():
        if not available(d, prog) or (d.get('AppearOn') == 1 and sid not in ('SOULS_UNIQUE_ICE01',)): continue
        pts, why = value(d, prog, target)
        if pts <= 0: continue
        c = cost(d, prog, k) or 1
        rows.append((pts / c, pts, c, soul_name(d, sid), why))
    rows.sort(reverse=True)
    return [f"{name} ({c:g}c): {', '.join(why[:2])}" for r, pts, c, name, why in rows[:n]]
