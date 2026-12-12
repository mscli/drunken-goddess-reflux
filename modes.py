"""Exact game-mode, level, difficulty, and progression tables and rules.

Covers story Levels 1-4, Hard mode modifiers, Challenge mode (Level 5: 99 Showdowns),
Challenge skip options, XP/level curves, retries, game over, and new-run defaults."""
import math
import knowledge

MAX_GAME_LEVEL = 5
MAX_COINS = 999
MAX_ALCOHOL_MAX = 99
INITIAL_COINS_STORY = 100
INITIAL_COINS_CHALLENGE = 300
CHALLENGE_UNLOCK_ENDING = 10
DEFAULT_SKIP_OPTIONS = (
    {'SkipCount': 5, 'Cost': 400},
    {'SkipCount': 10, 'Cost': 800},
)
DEFAULT_HARD_MODIFIERS = {
    'SpecialDrinkRateMultiplier': 1.0,
    'DrinkRerollCostMultiplier': 1.0,
    'FamRuleChangeCostMultiplier': 1.0,
    'TrickUseCoinCostMultiplier': 1.0,
    'SoulCostMultiplier': 1.0,
    'XPMultiplier': 1.0,
    'FamAlcoholMaxMultiplier': 1.5,
}
NEUTRAL_MODIFIERS = {k: 1.0 for k in DEFAULT_HARD_MODIFIERS}

# DT_PlayerLevelStatus: (level, xp_normal, xp_hard, alcohol_max, trick_count, hand_limit, lp)
PLAYER_LEVELS = (
    (1, 0, 0, 15, 0, 2, 0),
    (2, 30, 33, 16, 0, 3, 0),
    (3, 33, 38, 17, 0, 3, 1),
    (4, 37, 44, 18, 0, 3, 1),
    (5, 41, 50, 19, 0, 3, 1),
    (6, 45, 57, 20, 1, 4, 2),
    (7, 50, 64, 21, 1, 4, 2),
    (8, 54, 71, 22, 1, 4, 2),
    (9, 59, 79, 23, 1, 4, 2),
    (10, 64, 87, 24, 1, 4, 3),
    (11, 69, 96, 25, 1, 5, 3),
    (12, 75, 105, 26, 1, 5, 3),
    (13, 80, 114, 27, 1, 5, 3),
    (14, 86, 124, 28, 1, 5, 3),
    (15, 92, 134, 29, 2, 5, 3),
    (16, 98, 145, 30, 2, 6, 3),
    (17, 105, 156, 31, 2, 6, 3),
    (18, 111, 167, 32, 2, 6, 3),
    (19, 118, 179, 33, 2, 6, 3),
    (20, 125, 191, 34, 2, 7, 3),
)


def _item(asset, weight, scaling, cost):
    return {'SkillItem': asset, 'Weight': weight, 'WeightScaling': scaling, 'ChangeCost': cost}


def _combo(a, b, weight, scaling, cost, rand=False):
    return {'bRandomPair': rand, 'SkillItem': a, 'PartnerSkillItem': b,
            'Weight': weight, 'WeightScaling': scaling, 'ChangeCost': cost}


def _round(fam_max, int_lv=0, table_lv=0, reroll=0):
    return {'InternalLevel': int_lv, 'FamTableLevel': table_lv,
            'FamAlcoholMax': fam_max, 'RerollCostBaseOverride': reroll}


# Level 5 (Challenge: 99 Showdowns) rounds: (InternalLevel, FamTableLevel, FamAlcoholMax, RerollCostBaseOverride)
_L5_ROUNDS_COMPACT = (
    (1, 1, 6, 0), (1, 1, 7, 0), (1, 1, 8, 0), (1, 1, 9, 0), (1, 1, 10, 0), (1, 1, 11, 0), (1, 1, 12, 0), (1, 1, 13, 0),
    (2, 1, 23, 0), (2, 1, 24, 0), (2, 1, 25, 60), (2, 1, 26, 60), (2, 1, 27, 60), (2, 1, 28, 60), (2, 1, 29, 60), (2, 1, 30, 60), (2, 1, 31, 60),
    (3, 1, 42, 60), (3, 1, 43, 60), (3, 1, 44, 60), (3, 1, 45, 60), (3, 1, 46, 60), (3, 1, 47, 60), (3, 1, 48, 60), (3, 1, 49, 60), (3, 1, 50, 60),
    (4, 2, 62, 60), (4, 2, 63, 60), (4, 2, 64, 60), (4, 2, 65, 60), (4, 2, 66, 60), (4, 2, 67, 60), (4, 2, 68, 60), (4, 2, 69, 60), (4, 2, 70, 60),
    (5, 2, 83, 60), (5, 2, 84, 60), (5, 2, 85, 60), (5, 2, 86, 60), (5, 2, 87, 60), (5, 2, 88, 60), (5, 2, 89, 60), (5, 2, 90, 60), (5, 2, 91, 60),
    (6, 2, 105, 60), (6, 2, 106, 60), (6, 2, 107, 60), (6, 2, 108, 60), (6, 2, 109, 60), (6, 2, 110, 60), (6, 2, 111, 60), (6, 2, 112, 60), (6, 2, 113, 60),
    (7, 3, 128, 60), (7, 3, 129, 60), (7, 3, 130, 60), (7, 3, 131, 60), (7, 3, 132, 60), (7, 3, 133, 60), (7, 3, 134, 60), (7, 3, 135, 60), (7, 3, 136, 60),
    (8, 3, 152, 60), (8, 3, 153, 60), (8, 3, 154, 60), (8, 3, 155, 60), (8, 3, 156, 60), (8, 3, 157, 60), (8, 3, 158, 60), (8, 3, 159, 60), (8, 3, 160, 60),
    (9, 3, 177, 60), (9, 3, 178, 60), (9, 3, 179, 60), (9, 3, 180, 60), (9, 3, 181, 60), (9, 3, 182, 60), (9, 3, 183, 60), (9, 3, 184, 60), (9, 3, 185, 60),
    (10, 3, 203, 60), (10, 3, 204, 60), (10, 3, 205, 60), (10, 3, 206, 60), (10, 3, 207, 60), (10, 3, 208, 60), (10, 3, 209, 60), (10, 3, 210, 60), (10, 3, 211, 60),
    (11, 3, 230, 60), (11, 3, 231, 60), (11, 3, 232, 60), (11, 3, 233, 60), (11, 3, 234, 60), (11, 3, 235, 60), (11, 3, 236, 60), (11, 3, 237, 60), (11, 3, 238, 60),
    (12, 3, 258, 60),
)

# Exact game-level definitions (DA_GameLevel_01..05). Used whenever knowledge.json has not loaded a level yet.
LEVELS = {
    1: {
        'LevelIndex': 1,
        'Rounds': [_round(6), _round(12), _round(18)],
        'ChallengeSkipOptions': list(DEFAULT_SKIP_OPTIONS),
        'RerollCostBase': 10,
        'VictoryCoinMultiplier': 2,
        'SoulDropCount': 3,
        'UniqueSoulDrawRate': 80,
        'SoulSpotCandidates': [8, 7, 3, 9],
        'KeyItemsLostOnLevelStart': [],
        'KeyItemsReturnedOnWin': [],
        'AdvanceCondition': {'bEnabled': True, 'bRequireScriptApproval': False,
                             'RequiredKeyItems': ['DA_KeyItem_Silver'], 'RequiredLevelWinCount': 0},
        'FamSkillItems': [
            _item('DA_FamSkillItem_0001', 2.0, 0, 100),
            _item('DA_FamSkillItem_0003', 0.5, 0, 50),
            _item('DA_FamSkillItem_0004', 2.0, 0, 100),
            _item('DA_FamSkillItem_0005', 1.0, 0, 50),
            _item('DA_FamSkillItem_0007', 1.0, 0, 100),
        ],
        'FamSkillComboBaseChance': 0.0,
        'RandomFamSkillPairCostPercent': 70,
        'FamSkillCombos': [],
    },
    2: {
        'LevelIndex': 2,
        'Rounds': [_round(36), _round(42), _round(48)],
        'ChallengeSkipOptions': list(DEFAULT_SKIP_OPTIONS),
        'RerollCostBase': 20,
        'VictoryCoinMultiplier': 2,
        'SoulDropCount': 3,
        'UniqueSoulDrawRate': 80,
        'SoulSpotCandidates': [8, 7, 3, 9],
        'KeyItemsLostOnLevelStart': [],
        'KeyItemsReturnedOnWin': [],
        'AdvanceCondition': {'bEnabled': True, 'bRequireScriptApproval': False,
                             'RequiredKeyItems': ['DA_KeyItem_Gold'], 'RequiredLevelWinCount': 0},
        'FamSkillItems': [
            _item('DA_FamSkillItem_0001', 1.0, 0, 100),
            _item('DA_FamSkillItem_0003', 0.5, 0, 50),
            _item('DA_FamSkillItem_0008', 1.5, 0, 100),
            _item('DA_FamSkillItem_0019', 1.5, 0, 200),
            _item('DA_FamSkillItem_0009', 1.5, 0, 200),
            _item('DA_FamSkillItem_0005', 1.0, 0, 50),
            _item('DA_FamSkillItem_0007', 1.0, 0, 100),
        ],
        'FamSkillComboBaseChance': 0.4,
        'RandomFamSkillPairCostPercent': 70,
        'FamSkillCombos': [
            _combo('DA_FamSkillItem_0008', 'DA_FamSkillItem_0009', 1.0, 0, 210),
            _combo('DA_FamSkillItem_0001', 'DA_FamSkillItem_0019', 1.0, 0, 210),
            _combo('DA_FamSkillItem_0008', 'DA_FamSkillItem_0007', 1.0, 0, 210),
            _combo('DA_FamSkillItem_0008', 'DA_FamSkillItem_0001', 1.0, 0, 140),
            _combo('DA_FamSkillItem_0003', 'DA_FamSkillItem_0019', 1.0, 0, 175),
            _combo(None, None, 1.0, 0, 0, rand=True),
        ],
    },
    3: {
        'LevelIndex': 3,
        'Rounds': [_round(66), _round(72), _round(78)],
        'ChallengeSkipOptions': list(DEFAULT_SKIP_OPTIONS),
        'RerollCostBase': 30,
        'VictoryCoinMultiplier': 2,
        'SoulDropCount': 3,
        'UniqueSoulDrawRate': 80,
        'SoulSpotCandidates': [8, 7, 3, 9],
        'KeyItemsLostOnLevelStart': ['DA_KeyItem_Silver', 'DA_KeyItem_Gold'],
        'KeyItemsReturnedOnWin': [{'LevelWinCount': 3, 'KeyItems': ['DA_KeyItem_Silver', 'DA_KeyItem_Gold']}],
        'AdvanceCondition': {'bEnabled': True, 'bRequireScriptApproval': True,
                             'RequiredKeyItems': ['DA_KeyItem_GoddessFragment'], 'RequiredLevelWinCount': 3},
        'FamSkillItems': [
            _item('DA_FamSkillItem_0002', 1.0, 0, 100),
            _item('DA_FamSkillItem_0008', 1.0, 0, 100),
            _item('DA_FamSkillItem_0009', 1.0, 0, 200),
            _item('DA_FamSkillItem_0011', 1.5, 0, 200),
            _item('DA_FamSkillItem_0012', 1.5, 0, 200),
            _item('DA_FamSkillItem_0019', 1.5, 0, 200),
            _item('DA_FamSkillItem_0013', 1.5, 0, 200),
            _item('DA_FamSkillItem_0006', 2.0, 0, 200),
            _item('DA_FamSkillItem_0014', 1.0, 2, 300),
            _item('DA_FamSkillItem_0005', 1.0, 0, 50),
            _item('DA_FamSkillItem_0007', 1.0, 0, 100),
        ],
        'FamSkillComboBaseChance': 0.7,
        'RandomFamSkillPairCostPercent': 70,
        'FamSkillCombos': [
            _combo('DA_FamSkillItem_0002', 'DA_FamSkillItem_0012', 1.0, 0, 210),
            _combo('DA_FamSkillItem_0019', 'DA_FamSkillItem_0011', 1.0, 0, 280),
            _combo('DA_FamSkillItem_0014', 'DA_FamSkillItem_0019', 1.0, 2, 350),
            _combo('DA_FamSkillItem_0014', 'DA_FamSkillItem_0012', 1.0, 2, 350),
            _combo('DA_FamSkillItem_0014', 'DA_FamSkillItem_0009', 1.0, 2, 350),
            _combo('DA_FamSkillItem_0013', 'DA_FamSkillItem_0011', 1.0, 0, 280),
            _combo('DA_FamSkillItem_0013', 'DA_FamSkillItem_0006', 1.0, 0, 280),
            _combo('DA_FamSkillItem_0013', 'DA_FamSkillItem_0002', 1.0, 0, 210),
            _combo(None, None, 1.0, 0, 0, rand=True),
        ],
    },
    4: {
        'LevelIndex': 4,
        'Rounds': [_round(108), _round(138), _round(168)],
        'ChallengeSkipOptions': list(DEFAULT_SKIP_OPTIONS),
        'RerollCostBase': 40,
        'VictoryCoinMultiplier': 2,
        'SoulDropCount': 3,
        'UniqueSoulDrawRate': 80,
        'SoulSpotCandidates': [8, 7, 3, 9],
        'KeyItemsLostOnLevelStart': [],
        'KeyItemsReturnedOnWin': [],
        'AdvanceCondition': {'bEnabled': True, 'bRequireScriptApproval': False,
                             'RequiredKeyItems': [], 'RequiredLevelWinCount': 3},
        'FamSkillItems': [
            _item('DA_FamSkillItem_0002', 1.0, 0, 100),
            _item('DA_FamSkillItem_0008', 1.0, 0, 100),
            _item('DA_FamSkillItem_0009', 1.0, 0, 200),
            _item('DA_FamSkillItem_0011', 1.0, 0, 200),
            _item('DA_FamSkillItem_0012', 1.0, 0, 200),
            _item('DA_FamSkillItem_0019', 1.5, 0, 200),
            _item('DA_FamSkillItem_0013', 1.5, 0, 200),
            _item('DA_FamSkillItem_0014', 1.0, 2, 300),
            _item('DA_FamSkillItem_0015', 1.5, 0, 200),
            _item('DA_FamSkillItem_0016', 1.5, 0, 200),
            _item('DA_FamSkillItem_0006', 2.0, 0, 200),
            _item('DA_FamSkillItem_0017', 1.5, 0, 300),
            _item('DA_FamSkillItem_0005', 1.0, 0, 50),
            _item('DA_FamSkillItem_0007', 1.0, 0, 100),
        ],
        'FamSkillComboBaseChance': 1.0,
        'RandomFamSkillPairCostPercent': 70,
        'FamSkillCombos': [
            _combo('DA_FamSkillItem_0017', 'DA_FamSkillItem_0011', 1.0, 0, 350),
            _combo('DA_FamSkillItem_0017', 'DA_FamSkillItem_0006', 1.0, 0, 350),
            _combo('DA_FamSkillItem_0017', 'DA_FamSkillItem_0002', 1.0, 0, 280),
            _combo('DA_FamSkillItem_0015', 'DA_FamSkillItem_0019', 1.0, 0, 280),
            _combo('DA_FamSkillItem_0015', 'DA_FamSkillItem_0009', 1.0, 0, 280),
            _combo('DA_FamSkillItem_0015', 'DA_FamSkillItem_0002', 1.0, 0, 210),
            _combo('DA_FamSkillItem_0002', 'DA_FamSkillItem_0012', 1.0, 0, 210),
            _combo('DA_FamSkillItem_0019', 'DA_FamSkillItem_0011', 1.0, 0, 280),
            _combo('DA_FamSkillItem_0014', 'DA_FamSkillItem_0019', 1.0, 2, 350),
            _combo('DA_FamSkillItem_0014', 'DA_FamSkillItem_0012', 1.0, 2, 350),
            _combo('DA_FamSkillItem_0014', 'DA_FamSkillItem_0009', 1.0, 2, 350),
            _combo('DA_FamSkillItem_0013', 'DA_FamSkillItem_0011', 1.0, 0, 280),
            _combo('DA_FamSkillItem_0013', 'DA_FamSkillItem_0006', 1.0, 0, 280),
            _combo('DA_FamSkillItem_0013', 'DA_FamSkillItem_0002', 1.0, 0, 210),
            _combo(None, None, 1.0, 0, 0, rand=True),
        ],
    },
    5: {
        'LevelIndex': 5,
        'Rounds': [_round(fm, il, tl, rr) for il, tl, fm, rr in _L5_ROUNDS_COMPACT],
        'ChallengeSkipOptions': list(DEFAULT_SKIP_OPTIONS),
        'RerollCostBase': 50,
        'VictoryCoinMultiplier': 2,
        'SoulDropCount': 3,
        'UniqueSoulDrawRate': 80,
        'SoulSpotCandidates': [8, 7, 3, 9],
        'KeyItemsLostOnLevelStart': [],
        'KeyItemsReturnedOnWin': [],
        'AdvanceCondition': {'bEnabled': True, 'bRequireScriptApproval': False,
                             'RequiredKeyItems': [], 'RequiredLevelWinCount': 99},
        # Note: in Challenge mode, Femme rules come from GetFamTableGameLevel() (L1/L2/L3, or L4 on milestone rounds).
        'FamSkillItems': [],
        'FamSkillComboBaseChance': 0.0,
        'RandomFamSkillPairCostPercent': 70,
        'FamSkillCombos': [],
    },
}

# Cooked asset defaults for rules absent from a partial live dump.
FALLBACK_RULE_ABILITIES = {
    'DA_FamSkillItem_0001': [('MultiplyGlassAlcohol', 2), ('MultiplyCostCoin', 2)],
    'DA_FamSkillItem_0002': [('MultiplyGlassAlcohol', 3), ('MultiplyCostCoin', 3)],
    'DA_FamSkillItem_0003': [('Chaser', 0)],
    'DA_FamSkillItem_0004': [('HellSpiritus', 0)],
    'DA_FamSkillItem_0006': [('Astakila', 0)],
    'DA_FamSkillItem_0007': [('ChangeAllTricksRandom', 0)],
    'DA_FamSkillItem_0008': [('SuddenDeath', 0)],
    'DA_FamSkillItem_0009': [('BrainFog', 0)],
    'DA_FamSkillItem_0011': [('Armageddon', 0)],
    'DA_FamSkillItem_0012': [('LockRandomTrickType', 0)],
    'DA_FamSkillItem_0013': [('FamDrinkReducesAlcohol', 0)],
    'DA_FamSkillItem_0014': [('OverkillOnlyFinish', 0)],
    'DA_FamSkillItem_0015': [('Hangover', 0)],
    'DA_FamSkillItem_0017': [('PlayerMaxDownUnlessStronger', 0)],
    'DA_FamSkillItem_0018': [('SealRandomTricks', 0)],
    'DA_FamSkillItem_0019': [('TrickTax', 0)],
}
FALLBACK_RULE_REQUIREMENTS = {
    'DA_FamSkillItem_0005': dict(bIsEnabled=False),
    'DA_FamSkillItem_0006': dict(RequiredUnlockedDrinks=['DA_Drink_0120'], RequiredFamAlcoholPercent=50),
    'DA_FamSkillItem_0007': dict(RequiredUnlockedSpecialDrinkCount=2),
    'DA_FamSkillItem_0010': dict(bIsEnabled=False),
    'DA_FamSkillItem_0016': dict(bIsEnabled=False),
}

KEY_ASSET_TO_ID = {
    'DA_KeyItem_Silver': 'KEY_SILVER',
    'DA_KeyItem_Gold': 'KEY_GOLD',
    'DA_KeyItem_GoddessFragment': 'KEY_GODDESS_FRAGMENT',
}

# Challenge round numbers (1-based) where InternalLevel increases for the first time (>= 2): L4 rule table applies
CHALLENGE_L4_MILESTONE_ROUNDS = frozenset(
    i + 1 for i, (il, _, _, _) in enumerate(_L5_ROUNDS_COMPACT)
    if il >= 2 and (i == 0 or il > _L5_ROUNDS_COMPACT[i - 1][0])
)


def is_challenge(prog=None, s=None):
    """True when in Challenge mode (Level 5: 99 Showdowns)."""
    prog = prog or {}
    s = s or {}
    if prog.get('challenge') or s.get('challenge'):
        return True
    lvl = prog.get('CurrentGameLevel') or s.get('game_level') or 0
    return lvl >= MAX_GAME_LEVEL


def is_hard(prog=None, s=None):
    """True when HardModifiers are active: Difficulty == Hard OR Challenge mode (Level 5)."""
    prog = prog or {}
    s = s or {}
    if s.get('hard') or prog.get('hard') or is_challenge(prog, s):
        return True
    diff = prog.get('Difficulty')
    if isinstance(diff, str) and 'hard' in diff.lower():
        return True
    return diff == 1


def hard_modifiers(prog=None, s=None, k=None):
    """Active difficulty modifier set (HardModifiers when Hard or Challenge mode, else all 1.0)."""
    if not is_hard(prog, s):
        return dict(NEUTRAL_MODIFIERS)
    k = k if k is not None else knowledge.load()
    for v in ((k or {}).get('main_rule') or {}).values():
        hm = v.get('HardModifiers')
        if isinstance(hm, dict):
            return {key: hm.get(key, val) for key, val in DEFAULT_HARD_MODIFIERS.items()}
    return dict(DEFAULT_HARD_MODIFIERS)


def level_data(level, k=None):
    """Game level data for LevelIndex 1..5, preferring live knowledge.json over built-in defaults."""
    if not level:
        return {}
    lvl = min(max(int(level), 1), MAX_GAME_LEVEL)
    if k is None:
        k = knowledge.load()
    for g in ((k or {}).get('game_levels') or {}).values():
        if g.get('LevelIndex') == lvl:
            return g
    return LEVELS.get(lvl, {})


def _round_entry(gl, wins):
    rounds = gl.get('Rounds') or []
    if not rounds:
        return {}
    idx = min(max(int(wins), 0), len(rounds) - 1)
    return rounds[idx]


def is_challenge_level4_battle(prog, k=None, wins=None):
    """True when the current/upcoming Challenge round uses Level 4's rule table (first battle of InternalLevel >= 2)."""
    if not is_challenge(prog):
        return False
    if prog.get('IsChallengeLevel4Battle') is not None:
        return bool(prog['IsChallengeLevel4Battle'])
    w = (prog.get('CurrentLevelWinCount') or 0) if wins is None else wins
    gl = level_data(MAX_GAME_LEVEL, k)
    rd = _round_entry(gl, w)
    int_lv = rd.get('InternalLevel') or 0
    highest = prog.get('ChallengeHighestInternalLevel')
    if highest is not None:
        return int_lv >= 2 and int_lv > highest
    # Without live highest-seen tracker, milestone rounds (9, 18, 27, ..., 99) trigger L4 on first reach
    return (w + 1) in CHALLENGE_L4_MILESTONE_ROUNDS


def fam_table_level(prog, k=None, wins=None):
    """Exact GetFamTableGameLevel: CurrentGameLevel in story mode; in Challenge mode, 4 on milestone L4 battles
    else Rounds[wins].FamTableLevel (1/2/3)."""
    prog = prog or {}
    if prog.get('FamTableLevel') and wins is None:
        return int(prog['FamTableLevel'])
    lvl = prog.get('CurrentGameLevel') or 1
    if not is_challenge(prog):
        return min(max(int(lvl), 1), MAX_GAME_LEVEL)
    if is_challenge_level4_battle(prog, k, wins=wins):
        return 4
    w = (prog.get('CurrentLevelWinCount') or 0) if wins is None else wins
    rd = _round_entry(level_data(MAX_GAME_LEVEL, k), w)
    tl = rd.get('FamTableLevel') or 0
    return tl if tl > 0 else MAX_GAME_LEVEL


def fam_rule_level_data(prog, k=None, wins=None):
    """Level data asset whose Femme rule pool and rule change costs apply right now."""
    return level_data(fam_table_level(prog, k, wins=wins), k)


def fam_alcohol_max(prog, k=None, wins=None):
    """Exact GetCurrentFamAlcoholMax: max(1, round(Rounds[wins].FamAlcoholMax * FamAlcoholMaxMultiplier))."""
    prog = prog or {}
    lvl = prog.get('CurrentGameLevel') or 1
    w = (prog.get('CurrentLevelWinCount') or 0) if wins is None else wins
    gl = level_data(lvl, k)
    base = _round_entry(gl, w).get('FamAlcoholMax')
    if not base:
        return 12
    mult = hard_modifiers(prog, k=k).get('FamAlcoholMaxMultiplier', 1.0)
    if not mult or mult <= 0:
        mult = 1.0
    return max(1, int(math.floor(base * mult + 0.5)))


def reroll_cost_base(prog, k=None, wins=None):
    """Exact GetRerollCostBase: round RerollCostBaseOverride if > 0 else level RerollCostBase."""
    prog = prog or {}
    lvl = prog.get('CurrentGameLevel') or 1
    w = (prog.get('CurrentLevelWinCount') or 0) if wins is None else wins
    gl = level_data(lvl, k)
    ovr = _round_entry(gl, w).get('RerollCostBaseOverride') or 0
    if ovr > 0:
        return ovr
    return gl.get('RerollCostBase') or 30


def player_alcohol_max(prog, include_pending=True):
    """Player showdown alcohol max from live progress (base + persistent + passive + active + optional pending)."""
    prog = prog or {}
    base = prog.get('CurrentAlcoholMax')
    if not base:
        lv = prog.get('CurrentPlayerLevel') or 1
        base = 14 + max(1, int(lv))
    tot = int(base) + int(prog.get('PersistentAlcoholMaxBonus') or 0)
    tot += int((prog.get('CachedPassiveTotals') or {}).get('AlcoholMaxBonus') or 0)
    tot += int((prog.get('ActiveRoundTotals') or {}).get('AlcoholMaxBonus') or 0)
    if include_pending:
        tot += int(prog.get('PendingNextRoundAlcoholMaxBonus') or 0)
    return min(MAX_ALCOHOL_MAX, max(1, tot))


def initial_hand_count(prog):
    """Starting hand size at showdown Begin: clamp(InitialActiveTrickCount + InitialActiveTrickCountBonus, 0, 5)."""
    prog = prog or {}
    base = prog.get('InitialActiveTrickCount')
    if base is None:
        lv = prog.get('CurrentPlayerLevel') or 1
        row = next((r for r in PLAYER_LEVELS if r[0] == lv), PLAYER_LEVELS[0])
        base = row[4]
    bonus = prog.get('InitialActiveTrickCountBonus') or 0
    return min(5, max(0, int(base) + int(bonus)))


def _level_rows(k=None):
    tbl = ((k or {}).get('tables') or {}).get('DT_PlayerLevelStatus') or {}
    if not tbl:
        return PLAYER_LEVELS
    rows = []
    for lv_s, d in sorted(tbl.items(), key=lambda kv: int(kv[0])):
        rows.append((int(lv_s), d.get('XPToThisLevel', 0), d.get('XPToThisLevelHard', 0),
                     d.get('AlcoholMax', 14 + int(lv_s)), d.get('TrickCount', 0),
                     d.get('HandLimit', 2), d.get('LP', 0)))
    return tuple(rows)


def player_level_for_xp(total_xp, hard=False, k=None):
    """Exact player level from cumulative XP (Normal vs XPToThisLevelHard column)."""
    rows = _level_rows(k)
    cum = 0
    lv = 1
    col = 2 if hard else 1
    for row in rows:
        if row[0] > 1:
            cum += row[col]
        if total_xp >= cum:
            lv = row[0]
        else:
            break
    return lv


def xp_to_next_level(total_xp, hard=False, k=None):
    """(current_level, xp_needed_for_next_level or None if max level, next_row_dict or None)."""
    rows = _level_rows(k)
    cum = 0
    col = 2 if hard else 1
    cur_lv = 1
    for row in rows:
        if row[0] > 1:
            cum += row[col]
        if total_xp >= cum:
            cur_lv = row[0]
        else:
            return cur_lv, cum - total_xp, {
                'level': row[0], 'alcohol_max': row[3], 'trick_count': row[4],
                'hand_limit': row[5], 'lp': row[6],
            }
    return cur_lv, None, None


def level_row(level, k=None):
    """DT_PlayerLevelStatus row for a player level, clamped to the table."""
    rows = _level_rows(k)
    lv = min(max(int(level or 1), rows[0][0]), rows[-1][0])
    row = next((r for r in rows if r[0] == lv), rows[0])
    return {'level': row[0], 'alcohol_max': row[3], 'trick_count': row[4], 'hand_limit': row[5], 'lp': row[6]}


def effective_xp(total_xp, prog=None, k=None):
    """GetEffectiveTotalXP (4e07f70): floor(TotalXP * XPMultiplier); the multiplier is 1.0 in Normal and Hard."""
    mult = hard_modifiers(prog, k=k).get('XPMultiplier', 1.0) if is_hard(prog) else 1.0
    if not isinstance(mult, (int, float)) or mult != mult or mult <= 0: mult = 1.0
    return max(0, math.floor(max(0, int(total_xp or 0)) * mult))


def apply_level(prog, level, k=None, refill=False):
    """The level row's stats (4e05ec0): max, starting cards clamp(TrickCount, 0, 5), hand limit and max LP.
    A level-up after a showdown (4e055e0) adds only the lives the table adds: LP = clamp(LP + max(new max LP - old
    max LP, 0), 0, new max LP). A new run (refill) sets LP to the row's LP."""
    row = level_row(level, k)
    out = dict(prog)
    old_max = out.get('CurrentMaxLP')
    if old_max is None: old_max = level_row(out.get('CurrentPlayerLevel') or 1, k)['lp']
    lp = row['lp'] if refill else max(0, min((out.get('CurrentLP') or 0) + max(row['lp'] - old_max, 0), row['lp']))
    out.update(CurrentPlayerLevel=row['level'], CurrentAlcoholMax=max(0, min(row['alcohol_max'], MAX_ALCOHOL_MAX)),
               InitialActiveTrickCount=min(5, max(0, row['trick_count'])), BaseHandLimit=max(0, row['hand_limit']),
               CurrentMaxLP=row['lp'], CurrentLP=lp)
    return out


def gain_xp(prog, xp, k=None):
    """AddBattleXP at the growth screen after every showdown, won or lost (4e055e0): TotalXP += the showdown's
    positive intoxication gains, then each level reached applies its row (apply_level)."""
    prog = dict(prog or {})
    if not xp or xp <= 0: return prog
    hard = is_hard(prog)
    total = int(prog.get('CurrentTotalXP') or 0) + int(xp)
    prog['CurrentTotalXP'] = total
    old = prog.get('CurrentPlayerLevel') or player_level_for_xp(total - int(xp), hard, k)
    new = player_level_for_xp(effective_xp(total, prog, k), hard, k)
    return apply_level(prog, new, k) if new > old else prog


# ---------- Growth / game-over screen (WB_GameOver): what Retry does ----------
# Each ending script sets the Retry mode before @ShowGrowthScreen; the Retry button then calls
# ResetProgressForNewGame (4e10760), which branches on the flags those commands set (PlayerProgress +0x1b0..+0x1c8):
#   CS_Battle_GameOver (ending 1): no flag -> a new story run (Challenge: SetupChallengeGameOver -> fresh Challenge)
#   RetryFromSearchOnRetry (endings 2, 3, 4, 5, 7, 8): the search as it was when the ending fired (4e0fd70)
#   RetryFromLastBattleOnRetry (ending 6): the last showdown from its start (4e0f8b0)
#   RetryFromPreviousSearchOnRetry (ending 9): the search after the LEVEL 4 round 2 win (4e0f8e0)
#   ShowGrowthScreenLeftOnly (endings 10, 11): no Retry button, only the title
# ContinueGame and ContinueToGameLevelOnRetry exist as script commands, but no script or Blueprint uses them.
RETRY_BY_ENDING = {1: 'new_run', 2: 'search', 3: 'search', 4: 'search', 5: 'search', 6: 'last_battle',
                   7: 'search', 8: 'search', 9: 'previous_search', 10: 'title', 11: 'title'}
RETRY_EFFECT = {
    'new_run': ('a new run from LEVEL 1',
                'coins, total XP and player level (max, hand limit, starting cards, LP refilled to the level), '
                'difficulty, One Night count, endings seen, tips, paintings seen',
                'LEVEL and wins, souls and their bonuses, keys, card ranks, unlocked drinks, permanent max bonus'),
    'challenge': ('a new Challenge from round 1',
                  'endings seen and the story save',
                  'the whole Challenge run: player level 1, 300 coins, no souls, ranks or upgrades'),
    'search': ('the search where the ending fired',
               'everything as it was then (souls, keys, coins, ranks, LP), plus the ending',
               'nothing'),
    'last_battle': ('the last showdown from its start',
                    'XP and player level, One Night count, endings; souls, keys, coins and LP as at its start',
                    'what changed during that showdown'),
    'previous_search': ('the search after the LEVEL 4 round 2 win (searches refilled)',
                        'souls, keys and coins as at the round 3 start, XP, endings',
                        'the round 3 showdown and the final choice'),
}


def last_ending(prog):
    run = (prog or {}).get('EndingIDsReachedThisRun') or []
    return run[-1] if run else None


def retry_mode(prog):
    """What the growth screen's Retry button does now: a RETRY_EFFECT key, or 'title' when there is none."""
    prog = prog or {}
    ending = last_ending(prog)
    if ending in (10, 11) or prog.get('bHideRetryButton'): return 'title'
    if prog.get('bChallengeSlot') or is_challenge(prog): return 'challenge'
    if prog.get('bRetryFromSearch') and prog.get('bRetrySnapshot'):
        return 'previous_search' if prog.get('bRetryFromPreviousSearch') else 'search'
    if prog.get('bRetryFromLastBattle'): return 'last_battle'
    if prog.get('bRetryFromSearch') is not None: return 'new_run'   # flags read, none set: ResetProgressForNewGame's default
    return RETRY_BY_ENDING.get(ending, 'new_run')


def retry_state(prog, mode, k=None):
    """Progress after pressing Retry (None for 'title'). new_run keeps exactly what ResetProgressForNewGame restores
    after its reset (4e10d19..4e11504); the level row is applied with LP refilled (4e05ec0)."""
    prog = dict(prog or {})
    for key in ('Search', 'BarDrinkUsed', 'bRetryFromSearch', 'bRetryFromPreviousSearch', 'bRetryFromLastBattle',
                'bRetrySnapshot', 'GrowthScreen'):
        prog.pop(key, None)
    if mode == 'title': return None
    if mode in ('search', 'last_battle'): return prog
    if mode == 'previous_search':
        return dict(prog, CurrentGameLevel=4, CurrentLevelWinCount=2, bFamInRoom=False)
    k = k if k is not None else knowledge.load()
    rule = next(iter(((k or {}).get('main_rule') or {}).values()), {})
    fresh = dict(CurrentLevelWinCount=0, CurrentRound=1, ClearedRound=0, PersistentAlcoholMaxBonus=0,
                 InitialActiveTrickCountBonus=0, AcquiredSoulCounts={}, OwnedKeyItemIDs=[], EverAcquiredKeyItemIDs=[],
                 PendingNextRoundSoulIDs=[], CachedPassiveTotals={}, ActiveRoundTotals={}, SkillItemRanks={},
                 UnlockedDrinks=list(rule.get('InitialUnlockedDrinks') or ['DA_Drink_0010', 'DA_Drink_0020']),
                 EndingIDsReachedThisRun=[], bFamInRoom=False, LevelAdvanceApproved=False, CurrentRunAlcoholConsumed=0)
    if mode == 'challenge':
        out = dict(prog, **fresh, CurrentGameLevel=MAX_GAME_LEVEL, challenge=True, hard=True, Difficulty='Hard',
                   CurrentCoins=rule.get('ChallengeInitialCoins', INITIAL_COINS_CHALLENGE), CurrentTotalXP=0,
                   OneNightCount=0)
        return apply_level(out, 1, k, refill=True)
    out = dict(prog, **fresh, CurrentGameLevel=1, challenge=False)
    out['hard'] = is_hard(dict(out, CurrentGameLevel=1))
    xp = int(out.get('CurrentTotalXP') or 0)
    level = max(1, min(out.get('CurrentPlayerLevel') or 1, player_level_for_xp(effective_xp(xp, out, k), out['hard'], k)))
    return apply_level(out, level, k, refill=True)


def challenge_skip_options(prog, k=None):
    """Legal, affordable Challenge mode skip options: [(skip_count, cost)]."""
    if not is_challenge(prog):
        return []
    gl = level_data(MAX_GAME_LEVEL, k)
    ac = gl.get('AdvanceCondition') or {}
    if not ac.get('bEnabled'):
        return []
    req_wins = ac.get('RequiredLevelWinCount') or 99
    wins = prog.get('CurrentLevelWinCount') or 0
    coins = prog.get('CurrentCoins') or 0
    out = []
    for opt in gl.get('ChallengeSkipOptions') or DEFAULT_SKIP_OPTIONS:
        n = opt.get('SkipCount') or 0
        c = opt.get('Cost')
        if n > 0 and c is not None and c >= 0 and coins >= c and (wins + 1) + n <= req_wins:
            out.append((n, c))
    return out


def can_advance_challenge(prog, skip_count, k=None):
    """Exact CanAdvanceChallengeRounds(n)."""
    return any(n == skip_count for n, _ in challenge_skip_options(prog, k))


def advance_condition_met(prog, extra_win=0, k=None):
    """Exact IsAdvanceConditionMet(prog, extra_win)."""
    prog = prog or {}
    lvl = min(max(int(prog.get('CurrentGameLevel') or 1), 1), MAX_GAME_LEVEL)
    gl = level_data(lvl, k)
    ac = gl.get('AdvanceCondition') or {}
    if not ac.get('bEnabled'):
        return False
    if ac.get('bRequireScriptApproval'):
        if not prog.get('LevelAdvanceApproved'):
            return False
    else:
        wins = (prog.get('CurrentLevelWinCount') or 0) + extra_win
        if wins < (ac.get('RequiredLevelWinCount') or 0):
            return False
    owned = set(prog.get('OwnedKeyItemIDs') or [])
    key_items = (k or {}).get('key_items') or {}
    for item in ac.get('RequiredKeyItems') or []:
        if not item:
            continue
        asset = str(item).split(' ')[0]
        kid = (key_items.get(asset) or {}).get('KeyItemID') or KEY_ASSET_TO_ID.get(asset)
        if not kid or kid not in owned:
            return False
    return True


def remaining_showdowns(prog, target=None):
    """Estimated showdowns left to finish the current run or picked ending route."""
    prog = prog or {}
    lvl = prog.get('CurrentGameLevel') or 1
    wins = prog.get('CurrentLevelWinCount') or 0
    keys = set(prog.get('OwnedKeyItemIDs') or [])
    if is_challenge(prog):
        return max(1, 99 - wins)
    if target == 1:
        return max(1, (prog.get('CurrentLP') or 0) + 1)
    if target in (3, 4, 8):
        # End at Level 3 after 3rd L3 win
        rem_cur = max(1, 3 - wins) if lvl < 3 else max(0, 3 - wins)
        if lvl == 3 and rem_cur == 0 and not ({'KEY_SILVER', 'KEY_GOLD'} <= keys):
            rem_cur = 1
        return max(1, rem_cur + max(0, 3 - lvl) * 3)
    if target == 2:
        rem_cur = max(0, 3 - wins) if lvl < 3 else 0
        nights_left = max(1, 3 - (prog.get('OneNightCount') or 0))
        return max(1, rem_cur + max(0, 2 - lvl) * 3 + nights_left)
    # Normal full run through Level 4 (endings 9 / 10 / default)
    if lvl == 4:
        return max(1, 3 - wins)
    if lvl == 3:
        rem3 = max(0, 3 - wins)
        if 'KEY_GODDESS_FRAGMENT' not in keys:
            rem3 = max(1, rem3)
        return rem3 + 3
    if lvl == 2:
        return max(1, 3 - wins) + 6
    return max(1, 3 - wins) + 9


def upcoming_fights(prog, target=None, k=None):
    """Representative upcoming fights [(weight, level, wins, fam_max)] over the rest of the run.

    Used by simulator-based soul valuation so permanent upgrades (e.g. +5 max on Level 1) are valued
    against the harder showdowns still ahead rather than only the easy immediate fight."""
    prog = prog or {}
    lvl = prog.get('CurrentGameLevel') or 1
    wins = prog.get('CurrentLevelWinCount') or 0
    keys = set(prog.get('OwnedKeyItemIDs') or [])

    if is_challenge(prog):
        rem = max(1, 99 - wins)
        # Weight the immediate fight plus mid- and late-horizon challenge fights
        if rem <= 3:
            return [(float(rem), 5, wins, fam_alcohol_max(prog, k, wins=wins))]
        mid_w = min(98, wins + max(1, rem // 3))
        late_w = min(98, wins + max(2, (2 * rem) // 3))
        # Cap effective weight so a 99-round horizon does not make tiny gains infinite; reflect realistic risk horizon
        eff = min(float(rem), 15.0)
        return [
            (eff * 0.4, 5, wins, fam_alcohol_max(prog, k, wins=wins)),
            (eff * 0.35, 5, mid_w, fam_alcohol_max(prog, k, wins=mid_w)),
            (eff * 0.25, 5, late_w, fam_alcohol_max(prog, k, wins=late_w)),
        ]

    # Story mode: collect remaining showdowns across remaining levels up to the route's end level
    end_lvl = 3 if target in (3, 4, 8) else 4
    fights = []
    if lvl <= end_lvl:
        cur_rem = max(0, 3 - wins)
        if lvl == 3 and end_lvl == 4 and 'KEY_GODDESS_FRAGMENT' not in keys:
            cur_rem = max(1, cur_rem)
        if lvl == end_lvl and cur_rem == 0:
            cur_rem = 1
        if cur_rem > 0:
            w_rep = min(wins + cur_rem // 2, 2)
            fights.append((float(cur_rem), lvl, w_rep, fam_alcohol_max({**prog, 'CurrentGameLevel': lvl}, k, wins=w_rep)))
        for nl in range(lvl + 1, end_lvl + 1):
            fights.append((3.0, nl, 1, fam_alcohol_max({**prog, 'CurrentGameLevel': nl}, k, wins=1)))
    if not fights:
        fights.append((1.0, lvl, wins, fam_alcohol_max(prog, k, wins=wins)))
    # Keep at most 2 representative tiers (current/next and final tier) so simulation stays fast
    if len(fights) > 2:
        early_w = sum(x[0] for x in fights[:-1])
        # Use the hardest of the earlier tiers as the representative early fight
        early = fights[-2]
        fights = [(early_w, early[1], early[2], early[3]), fights[-1]]
    return fights
