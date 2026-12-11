"""Between showdowns: which souls are worth their coins, from the game's soul data (knowledge.json) and your
live progress. Values are in "Femme points" per showdown (est.); costs and effects are exact game data."""
import knowledge

# how much a card is worth to you with the overlay (it already shows every glass, so Check is weak)
CARD_POWER = {1: 0.2, 2: 0.6, 3: 0.7, 4: 0.9, 5: 1.0, 6: 0.5, 7: 0.5, 8: 0.6, 9: 1.0, 10: 0.3}
DRINK_CARD = {50: 8, 60: 5, 70: 9, 80: 6, 90: 4, 100: 10, 110: 7}   # special drink id -> card it gives


def _id(asset):
    try: return int(str(asset).split(' ')[0].rsplit('_', 1)[-1])
    except ValueError: return None


def soul_name(d, sid=''):
    """in-game name, or a readable one from the id for souls you haven't seen yet (SOULS_UNIQUE_LUST01 -> Lust soul 1)"""
    if d.get('SoulName') and not d['SoulName'].startswith('SOULS_'): return d['SoulName']
    parts = (d.get('SoulID') or sid).split('_')
    if len(parts) >= 3:
        word = ''.join(c for c in parts[-1] if c.isalpha()).capitalize()
        num = ''.join(c for c in parts[-1] if c.isdigit()).lstrip('0')
        return f"{word} soul {num}".strip()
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
        if card == 9 and target in (9, 10): v += 25; why.append('needed for your ending route')
        pts += v; why.append(f'unlocks a drink that gives card #{card}')
    for card in ae.get('RankUpSkillItems') or []:
        cid = _id(card); to = ae.get('RankUpTo') or 0
        if ranks.get(cid, -1) < to:
            pts += 2.5 * CARD_POWER.get(cid, 0.5); why.append(f'card #{cid} -> level {to + 1}')
    if pe.get('AlcoholMaxBonus'): pts += 1.2 * pe['AlcoholMaxBonus']; why.append(f"+{pe['AlcoholMaxBonus']} max intoxication")
    if pe.get('FreeChangeCountBonus'): pts += 3 * pe['FreeChangeCountBonus']; why.append('+1 free Change')
    if pe.get('HandLimitBonus'): pts += 4 * pe['HandLimitBonus']; why.append('+1 hand size')
    if ne.get('AlcoholMaxBonus'): pts += 0.5 * ne['AlcoholMaxBonus']; why.append(f"+{ne['AlcoholMaxBonus']} max next showdown")
    if ne.get('RequiredAlcoholOffset'): pts += 2; why.append(f"cards need {-ne['RequiredAlcoholOffset']} less next showdown")
    if ne.get('DrawSkillItemCount'): pts += 2 * ne['DrawSkillItemCount']; why.append('extra card next showdown')
    if (ne.get('CoinGainedMultiplier') or 1) > 1: pts += 3; why.append(f"x{ne['CoinGainedMultiplier']:g} coins next showdown")
    if ne.get('SpecialDrinkRateBoosts'): pts += 1; why.append('special drink more likely next showdown')
    if ae.get('GrantKeyItems'): pts += 20; why.append('key item (needed to progress)')
    if d['SoulID'] == 'SOULS_UNIQUE_ICE03' and target != 4:
        owned = prog.get('AcquiredSoulCounts') or {}
        if owned.get('SOULS_UNIQUE_ICE01') and owned.get('SOULS_UNIQUE_ICE02'):
            pts -= 100; why.append('! completes the Cursed set: changes the door choice into a bad end')
    return pts, why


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
    take = pts > 0 and coins >= c and pts >= c / 25
    name = soul_name(d, soul_id)
    return dict(take=take, text=f"Soul: {name} ({c:g} coins) -> {'TAKE' if take else 'skip'}"
                                + (f" - {', '.join(why[:2])}" if why else ''))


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
