"""Plays whole showdowns forward with the solver as the player, to measure what a rule really costs you
(win chance and turns) instead of guessing. Used for Femme's rule offers. Rules are applied with the same
effects the game uses (Brain Fog +20 card requirement, Trick Tax 100 coins per card, Sudden Death / Armageddon
drink limits, Double/Triple ABV, Demon's Decree, Last Call, Astaquila halving her intoxication)."""
import random

DECK_LIMITS = {'SuddenDeath': [5, 9], 'Armageddon': [-3, 9]}


def allowed_alcohols(s):
    allowed = (s.get('drink_draw') or {}).get('AllowedAlcohols')
    if allowed: return allowed
    for name, _ in s.get('fam_effects') or []:
        key = name.removesuffix('_C').split('_')[-1]
        if key in DECK_LIMITS: return DECK_LIMITS[key]
    return []


def expired(s):
    """Remove this turn's modifiers before the next offer."""
    if not s.get('fam_effects'): return s
    fam = dict(s['fam'], buffs=[b for b in s['fam'].get('buffs', []) if 'OverkillOnly' not in b['effect']])
    return dict(s, fam=fam, fam_effects=[], trick_restriction={}, drink_draw={}, coin_use_mult=1,
                first_used_trick=-1)


def with_rules(s, abilities):
    """the snapshot with extra rule abilities [(name, magnitude)] switched on"""
    s2 = dict(s, fam_effects=list(s.get('fam_effects', [])) + list(abilities),
              trick_restriction=dict(s.get('trick_restriction') or {}), drink_draw=dict(s.get('drink_draw') or {}),
              fam=dict(s['fam']), hand=list(s['hand']))
    for a, m in abilities:
        if a == 'MultiplyCostCoin': s2['coin_use_mult'] = m
        elif a == 'BrainFog': s2['trick_restriction']['RequiredAlcoholAddition'] = (s2['trick_restriction'].get('RequiredAlcoholAddition') or 0) + 20
        elif a == 'TrickTax': s2['trick_restriction']['TrickUseCoinCost'] = 100
        elif a in DECK_LIMITS: s2['drink_draw']['AllowedAlcohols'] = DECK_LIMITS[a]
        elif a in ('Astakila', 'HalveFamAlcoholAstequila'): s2['fam']['cur'] = s2['fam']['cur'] // 2
        elif a in ('LockRandomTrickType', 'ChangeAllTricksRandom', 'ReplaceRandomTrick'):
            s2['hand'] = s2['hand'][::2]   # est.: about half your hand becomes unusable or useless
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
    s2 = with_rules(s, abilities)
    for i in range(n):
        w, t = play(s2, random.Random(seed * 1000 + i))
        wins += w; turns += t
    return wins / n, turns / n
