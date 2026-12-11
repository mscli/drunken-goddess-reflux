"""Plays whole showdowns forward with the solver as the player, to measure what a rule really costs you
(win chance and turns) instead of guessing. Used for Femme's rule offers. Rules are applied with the same
effects the game uses (Brain Fog +20 card requirement, Trick Tax 100 coins per card, Sudden Death / Armageddon
drink limits, Double/Triple ABV, Demon's Decree, Last Call, Astaquila halving her intoxication)."""
import random
import advisor

DECK_LIMITS = {'SuddenDeath': [5, 9], 'Armageddon': [-3, 9]}


def with_rules(s, abilities):
    """the snapshot with extra rule abilities [(name, magnitude)] switched on"""
    s2 = dict(s, fam_effects=list(s.get('fam_effects', [])) + list(abilities),
              trick_restriction=dict(s.get('trick_restriction') or {}), drink_draw=dict(s.get('drink_draw') or {}),
              fam=dict(s['fam']), hand=list(s['hand']))
    for a, m in abilities:
        if a == 'BrainFog': s2['trick_restriction']['RequiredAlcoholAddition'] = (s2['trick_restriction'].get('RequiredAlcoholAddition') or 0) + 20
        elif a == 'TrickTax': s2['trick_restriction']['TrickUseCoinCost'] = 100
        elif a in DECK_LIMITS: s2['drink_draw']['AllowedAlcohols'] = DECK_LIMITS[a]
        elif a in ('Astakila', 'HalveFamAlcoholAstequila'): s2['fam']['cur'] = s2['fam']['cur'] // 2
        elif a in ('LockRandomTrickType', 'ChangeAllTricksRandom', 'ReplaceRandomTrick'):
            s2['hand'] = s2['hand'][::2]   # est.: about half your hand becomes unusable or useless
    return s2


def play(s, rng, max_turns=30):
    """one showdown from s with the solver playing; returns (won, turns)"""
    s = dict(s, player=dict(s['player']), fam=dict(s['fam']), hand=list(s['hand']))
    for turn in range(1, max_turns + 1):
        ctx = advisor.Ctx(s)
        boards = advisor.next_boards(s, ctx)
        r, acc = rng.random(), 0.0
        vals = boards[-1][1]
        for w, v in boards:
            acc += w
            if r <= acc: vals = v; break
        rng.shuffle(vals := list(vals))
        s['glasses'] = [dict(alc=v, mult=1.0, drink_id=0, loc=(x, 0, 0), selected_by=None, opened=False, placed_by=None)
                        for v, x in zip(vals, (-26, 0, 26))]
        a = advisor.advise(s, depth=1)
        if not a: return False, turn
        line = a['best']
        r, acc = rng.random(), 0.0
        out = line.outs[-1]
        for o in line.outs:
            acc += o[0]
            if r <= acc: out = o; break
        _, pc, pm, fc, won, lost = out
        if won: return True, turn
        if lost: return False, turn
        s['player'].update(cur=pc, max=pm); s['fam'].update(cur=fc)
        for c in line.cards:
            for i, h in enumerate(s['hand']):
                if advisor.card_id(h) == c: del s['hand'][i]; break
        if 9 in line.cards: s['hand'] = []
        s['coins'] = s.get('coins', 0) - advisor.Ctx(s).trick_cost * len(line.cards)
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
