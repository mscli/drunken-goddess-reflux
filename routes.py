"""Ending routes. SPOILERS: this file describes every ending. The overlay only shows an ending's name and
steps after you have reached it or explicitly picked it (F10), and the picker lists the rest by type only.

Ending ids are the game's own (BCS_ChobiCommand_AchieveEnding.EndingID). Each route turns the live progress
(state.progress()) into a checklist, plus a goal the showdown advisor plays for."""

BAD, TRUE, HAPPY = 'bad end', 'true end', 'happy end'

# id: (name, type, advisor goal)
#   goal: None = win normally, 'overkill' = win by 10+ past her max, 'kiss' = win a round using Pukey Kiss,
#         'lose_overkill' = lose by 10+ past your max, 'lose' = lose with no lives left
ENDINGS = {
    1: ('PERDITION', BAD, 'lose'),
    2: ('LUSSURIA', BAD, 'overkill'),
    3: ('RIVEDER LE STELLE', TRUE + '?', None),
    4: ('COCYTUS', BAD, None),
    5: ('DARLING DIED', BAD, 'lose_overkill'),
    6: ('SELF-POLLUTION', BAD, 'cool_off'),
    7: ("PANDORA'S BOX", BAD, None),
    8: ('BEHOLD, HELL IS WITHIN YOU', BAD, None),
    9: ('GODDESS REGAINED', TRUE, 'kiss'),
    10: ('PARADISE LOST', HAPPY, 'kiss'),
    11: ('A TOAST TO HELL', HAPPY, None),
}
CURSED = ('SOULS_UNIQUE_ICE01', 'SOULS_UNIQUE_ICE02', 'SOULS_UNIQUE_ICE03')


def _p(prog):
    souls = prog.get('AcquiredSoulCounts') or {}
    keys = set(prog.get('OwnedKeyItemIDs') or [])
    return dict(level=prog.get('CurrentGameLevel') or 0, wins=prog.get('CurrentLevelWinCount') or 0,
                lives=prog.get('CurrentLP') or 0, keys=keys, fragment='KEY_GODDESS_FRAGMENT' in keys,
                cursed=sum(1 for c in CURSED if souls.get(c)), kiss_unlocked='DA_Drink_0070' in (prog.get('UnlockedDrinks') or []),
                achieved=set(prog.get('AchievedEndingIDs') or []), this_run=set(prog.get('EndingIDsReachedThisRun') or []),
                one_nights=prog.get('OneNightCount') or 0, fam_in_room=bool(prog.get('bFamInRoom')),
                challenge=(prog.get('CurrentGameLevel') or 0) >= 5 or bool(prog.get('challenge')))


def _l3_door(p):
    return [(p['level'] > 3 or (p['level'] == 3 and (p['wins'] >= 3 or {'KEY_SILVER', 'KEY_GOLD'} <= p['keys'])),
             'Win 3 showdowns on LEVEL 3 (returns Silver & Gold keys)')]


def retreat_available(p):
    # The win script handles the key return and final victory before its retreat branch.
    if p['level'] == 3:
        return p['wins'] != 2 or {'KEY_GOLD', 'KEY_SILVER'} <= p['keys']
    return p['level'] == 4 and p['wins'] < 2


def steps(eid, prog, cool_off_used=0):
    """[(done, text)] for one ending, from live progress"""
    p = _p(prog)
    if eid == 1:
        return [(p['lives'] == 0, f"Lose showdowns until no lives are left (now {p['lives']})"),
                (False, 'Then lose one more showdown')]
    if eid == 2:
        return [(retreat_available(p), 'Play LEVEL 3 or 4. The key-return win and final LEVEL 4 win skip this route.'),
                (p['fam_in_room'] or p['one_nights'] >= 3,
                 'Win a showdown by Overkill (her intoxication 10+ past her max; any card works)'),
                (p['one_nights'] >= 2,
                 f"While she is in her room, enter her room door in the bar (One Night {p['one_nights']}/3)"),
                (False, 'Enter her room door on the 3rd One Night')]
    if eid == 3:
        return _l3_door(p) + [(p['cursed'] < 3, f"Do NOT hold all three Cursed Souls (you hold {p['cursed']})"),
                              (False, "Talk to Femme at the stool: 'I want to open the door'")]
    if eid == 4:
        return [(p['cursed'] >= 3, f"Hold Cursed Soul I, II and III (restroom mirror after a lost showdown, 10 coins each; have {p['cursed']})")] \
            + _l3_door(p) + [(False, "Talk to Femme at the stool: 'I want to open the door'")]
    if eid == 5:
        chance = '5%' if 5 in p['achieved'] else '50%'
        return [(p['lives'] > 0, 'Start the losing turn with at least one LP'),
                (False, 'Lose a showdown by Overkill (your intoxication 10+ past your max)'),
                (False, f'Continue after the loss. The trip check has a {chance} chance if called.')]
    if eid == 6:
        return [(False, 'Keep Cool Off. Lower your showdown max to 3 or less while staying below it.'),
                (False, 'Play Cool Off when it brings max to 0. The run ends before drinking.')]
    if eid == 7:
        return [(False, 'View triptych panels in order (0 searches): 1. Room painting (morning after One Night 1/2)'),
                (False, '2. Restroom painting (appears after Room painting)'),
                (False, '3. Bar painting (appears after Restroom painting -> ends run if Ending 7 unseen)')]
    if eid == 8:
        need = 'without the Goddess Fragment (needs RIVEDER LE STELLE seen before)' if not p['fragment'] else "and pick 'Fear the pain of reality'"
        return _l3_door(p) + [(3 in p['achieved'] or p['fragment'], 'Have seen RIVEDER LE STELLE, or hold the Goddess Fragment'),
                              (False, f"Talk to Femme at the stool: 'I want to close Hell.' {need}")]
    if eid in (9, 10):
        out = [(p['kiss_unlocked'], 'Unlock Asmoretto (Lustful Soul I) so Pukey Kiss can be drawn'),
               (p['fragment'] or p['level'] >= 4, 'Win a showdown in which Pukey Kiss resolved -> Goddess Fragment'),
               (p['level'] >= 4, "After the 3rd LEVEL 3 win: 'I want to close Hell.' -> 'Swallow the pain of reality'"),
               (p['level'] > 4 or (p['level'] == 4 and p['wins'] >= 3), f"Win 3 showdowns on LEVEL 4 ({p['wins'] if p['level'] == 4 else 0}/3)")]
        last = "Pick the left glass 'Close Hell' (Water) and confirm" if eid == 9 else "Pick the right glass 'Keep Toasting' (Hellspirytus)"
        return out + [(False, last)]
    if eid == 11:
        return [(10 in p['achieved'] or p['challenge'], 'Unlock 99 Showdowns in Hell by reaching PARADISE LOST'),
                (p['challenge'] and p['wins'] >= 99,
                 f"Win all 99 rounds ({p['wins'] if p['challenge'] else 0}/99; Hard x1.5, permadeath at 0 LP; 400c skip 5, 800c skip 10)")]
    return []


def goal(eid, prog=None):
    if prog and eid == 2 and 'CurrentGameLevel' in prog and not retreat_available(_p(prog)): return None
    if prog and eid == 5 and prog.get('CurrentLP') == 0: return None
    if prog and eid in (9, 10) and (_p(prog)['fragment'] or _p(prog)['level'] >= 4): return None
    return ENDINGS.get(eid, (None, None, None))[2]


def picker(prog):
    """spoiler-safe list for the F10 menu: names only for endings already reached"""
    got = set((prog or {}).get('AchievedEndingIDs') or [])
    return [(eid, (ENDINGS[eid][0] if eid in got else f'Ending {eid}') + f' ({ENDINGS[eid][1]})' + (' - seen' if eid in got else ''))
            for eid in sorted(ENDINGS)]


def next_steps(prog):
    """What advances the current level/mode, from DA_GameLevel_01..05 AdvanceCondition and key-item data."""
    p = _p(prog or {})
    out = []
    if p['challenge']:
        out.append(f"> Challenge 99: round {min(99, p['wins'] + 1)}/99 (Hard x1.5; 400c skip 5, 800c skip 10)")
    elif p['level'] == 1:
        if 'KEY_SILVER' in p['keys']:
            out.append('> Next: start next showdown to advance to Level 2 (Silver Key held)')
        elif p['wins'] >= 3:
            out.append('> Next: claim Silver Soul at spot 6 (0c, +1 hand limit + Silver Key -> Level 2)')
        else:
            out.append(f"> Next: win showdowns on Level 1 ({p['wins']}/3 -> Silver Soul at spot 6)")
    elif p['level'] == 2:
        if 'KEY_GOLD' in p['keys']:
            out.append('> Next: start next showdown to advance to Level 3 (Gold Key held)')
        elif p['wins'] >= 3:
            out.append('> Next: claim Golden Soul at spot 6 (0c, +1 hand limit + Gold Key -> Level 3)')
        else:
            out.append(f"> Next: win showdowns on Level 2 ({p['wins']}/3 -> Golden Soul at spot 6)")
    elif p['level'] == 3 and not p['fragment']:
        out.append('> Next: win a showdown in which you play Pukey Kiss (any turn) -> Goddess Fragment')
        out.append("! Don't take the 'close' choice at Femme's stool before you hold the Goddess Fragment - it ends the run")
    elif p['level'] == 3 and p['fragment'] and {'KEY_GOLD', 'KEY_SILVER'} <= p['keys']:
        out.append("> Next: talk to Femme at the stool - with the Goddess Fragment the 'close' choice takes you to Level 4")
    elif p['level'] == 3 and p['fragment']:
        out.append(f"> Next: win showdowns on Level 3 ({p['wins']}/3 to return Silver & Gold keys)")
    elif p['level'] == 4:
        out.append(f"> Next: win showdowns on Level 4 ({p['wins']}/3 - final choice on the 3rd win)")
    return out


def warnings(prog, target=None, adv=None):
    """Warn about legal Cool Off plays and the actual recommended move's terminal branches."""
    p = _p(prog or {})
    out = []
    if target != 4 and p['cursed'] == 2: out.append('! a 3rd Cursed Soul turns the door choice into a bad end')
    if target != 1 and p['challenge'] and (prog or {}).get('CurrentLP') == 0 and not adv:
        out.append('! Losing resets the entire 99-showdown run.')
    if not adv: return out
    import advisor
    ctx, best = adv['ctx'], adv['best']
    if target != 6:
        danger = [l for l in adv['all'] if getattr(l, 'self_destruct', False)]
        if danger:
            uses = min(l.cards.count(3) for l in danger)
            what = {0: 'Max is already 0', 1: 'Cool Off takes max to 0', 2: 'Two Cool Offs take max to 0'}[uses]
            out.append(f'! {what}. This ends the run before drinking.')
    lives = ctx.s.get('lives', (prog or {}).get('CurrentLP'))
    loss = trip = win = 0.0
    for prob, pc, pm, fc, won, lost in best.outs:
        if won: win += prob
        if lost and fc < ctx.F['max']:
            loss += prob
            if pc - pm >= advisor.OVERKILL_MARGIN: trip += prob
    if lives == 0 and target != 1 and loss:
        consequence = 'reset the entire 99-showdown run' if p['challenge'] else 'end the run'
        out.append(f'! No LP. This move has a {loss:.0%} chance to {consequence}.')
    if lives and target != 5 and trip:
        chance = advisor.trip_death_chance(prog)
        out.append(f'! {trip:.0%} chance of an overkill loss. Trip risk if checked: {chance:.0%}.')
    if target not in (9, 10) and p['level'] == 4 and p['wins'] == 2 and win:
        out.append(f'! {win:.0%} chance of a final LEVEL 4 win. This starts the ending choice.')
    if target != 11 and p['level'] == 5 and p['wins'] == 98 and win:
        out.append(f'! {win:.0%} chance of the final challenge win.')
    return out
