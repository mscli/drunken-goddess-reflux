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
    6: ('SELF-POLLUTION', BAD, None),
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
                achieved=set(prog.get('AchievedEndingIDs') or []), this_run=set(prog.get('EndingIDsReachedThisRun') or []))


def _l3_door(p):
    return [(p['level'] > 3 or (p['level'] == 3 and p['wins'] >= 3), 'Win 3 showdowns on LEVEL 3')]


def steps(eid, prog, cool_off_used=0):
    """[(done, text)] for one ending, from live progress"""
    p = _p(prog)
    if eid == 1:
        return [(p['lives'] == 0, f"Lose showdowns until no lives are left (now {p['lives']})"),
                (False, 'Then lose one more showdown')]
    if eid == 2:
        return [(p['level'] >= 3, 'Reach LEVEL 3'),
                (False, 'Win a showdown by Overkill (her intoxication 10+ past her max)'),
                (False, "While she is in the back room, go through her room's door in the bar (a One Night)"),
                (False, 'Repeat until the third One Night')]
    if eid == 3:
        return _l3_door(p) + [(p['cursed'] < 3, f"Do NOT hold all three Cursed Souls (you hold {p['cursed']})"),
                              (False, "Talk to Femme at the stool: 'I want to open the door'")]
    if eid == 4:
        return [(p['cursed'] >= 3, f"Hold Cursed Soul I, II and III (restroom mirror after a lost showdown, 10 coins each; have {p['cursed']})")] \
            + _l3_door(p) + [(False, "Talk to Femme at the stool: 'I want to open the door'")]
    if eid == 5:
        return [(p['lives'] > 0, 'Keep at least one life'),
                (False, 'Lose a showdown by Overkill (your intoxication 10+ past your max)'),
                (False, 'Walk back through the restroom door (50% chance the first time, 5% after)')]
    if eid == 6:
        return [(cool_off_used >= 3, f'Use Cool Off three times in one showdown (used {cool_off_used})'),
                (False, 'Not always enough on its own: the exact trigger is still being traced')]
    if eid == 7:
        return [(False, 'Look at all three panels of the triptych: the room painting, the restroom painting, the bar painting')]
    if eid == 8:
        need = 'without the Goddess Fragment (needs RIVEDER LE STELLE seen before)' if not p['fragment'] else "and pick 'Fear the pain of reality'"
        return _l3_door(p) + [(3 in p['achieved'] or p['fragment'], 'Have seen RIVEDER LE STELLE, or hold the Goddess Fragment'),
                              (False, f"Talk to Femme at the stool: 'I want to close Hell.' {need}")]
    if eid in (9, 10):
        out = [(p['kiss_unlocked'], 'Unlock Asmoretto (a Lustful Soul) so Pukey Kiss can be drawn'),
               (p['fragment'] or p['level'] >= 4, 'Win a showdown in which you used Pukey Kiss -> Goddess Fragment'),
               (p['level'] >= 4, "After the 3rd LEVEL 3 win: 'I want to close Hell.' -> 'Swallow the pain of reality'"),
               (p['level'] > 4 or (p['level'] == 4 and p['wins'] >= 3), 'Win 3 showdowns on LEVEL 4')]
        last = "Pick the glass 'Close Hell' and confirm 'I'm sure.'" if eid == 9 else "Pick the glass 'Keep Toasting'"
        return out + [(False, last)]
    if eid == 11:
        return [(10 in p['achieved'], 'Reach PARADISE LOST first (opens 99 Showdowns in Hell)'),
                (False, 'Win all 99 rounds (400 coins skip 5 rounds, 800 coins skip 10)')]
    return []


def goal(eid):
    return ENDINGS.get(eid, (None, None, None))[2]


def picker(prog):
    """spoiler-safe list for the F10 menu: names only for endings already reached"""
    got = set((prog or {}).get('AchievedEndingIDs') or [])
    return [(eid, (ENDINGS[eid][0] if eid in got else f'Ending {eid}') + f' ({ENDINGS[eid][1]})' + (' - seen' if eid in got else ''))
            for eid in sorted(ENDINGS)]


def next_steps(prog):
    """what advances the current level, from the game's AdvanceCondition and key-item data (no route needed)"""
    p = _p(prog or {})
    out = []
    if p['level'] == 3 and not p['fragment']:
        out.append('> Next: win a showdown in which you play Pukey Kiss (any turn) -> Goddess Fragment')
        out.append("! Don't take the 'close' choice at Femme's stool before you hold the Goddess Fragment - it ends the run")
    elif p['level'] == 3 and p['fragment'] and {'KEY_GOLD', 'KEY_SILVER'} <= p['keys']:
        out.append("> Next: talk to Femme at the stool - with the Goddess Fragment the 'close' choice takes you to Level 4")
    elif p['level'] == 4:
        out.append(f"> Next: win showdowns on Level 4 ({p['wins']}/3 - the level ends on its 3rd win)")
    return out


def warnings(prog, target=None, cool_off_used=0):
    """traps that would end the run in an ending you did not pick"""
    p = _p(prog or {})
    out = []
    # not unconditional: a logged showdown used three Cool Offs with no ending; the game's check
    # (IsTrickOveruseSelfDestructPending) involves your showdown max reaching 0 - not fully traced yet
    if target != 6 and cool_off_used >= 2: out.append('! careful with a 3rd Cool Off this showdown: it can end the run')
    if target != 4 and p['cursed'] == 2: out.append('! a 3rd Cursed Soul turns the door choice into a bad end')
    if target != 1 and (prog or {}).get('CurrentLP') == 0: out.append('! no lives left: losing this showdown ends the run')
    return out
