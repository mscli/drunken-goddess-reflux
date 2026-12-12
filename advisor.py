"""Showdown solver. Given a live snapshot (state.py), it enumerates every legal line for this turn:
cards to play first (Cool Off, Demon's Blessing, Heaven or Hell, Check, Doping), then how the glasses
are taken (normal pick, Double-Fist, Bell of Confusion, Pukey Kiss, Breakthrough), and scores each line by an
expectimax over Femme's pick and the next turn's random board.

Exact (read from the game): glass values, card ranks and their numbers, active rules, buffs, requirement
offsets, trick tax. Estimated (marked "est."): Heaven or Hell's coin flip at all levels (you can time it; see the coin hint).
Femme's pick is exact: reimplemented from BCS_BartenderSelectGlassAlgorithmDataAsset::SelectGlass."""
import itertools, math, re, sys
import knowledge


# ---------- names ----------
CARD = {1: 'Check', 2: 'Double-Fist', 3: 'Cool Off', 4: "Demon's Blessing", 5: 'Bell of Confusion',
        6: 'Breakthrough', 7: 'Doping', 8: 'Heaven or Hell', 9: 'Pukey Kiss', 10: 'Resetting Shot'}
ICON_CARD = {'Pukeykiss': 9, 'Resetshot': 10, 'Demonliver': 101, 'Baddrunk': 201}
RULE_NAMES = {'MultiplyGlassAlcohol': 'x{m} ABV', 'MultiplyCostCoin': 'x{m} coins', 'FamDrinkReducesAlcohol': "Demon's Decree",
              'OverkillOnlyFinish': 'Last Call', 'PlayerMaxDownUnlessStronger': "Femme's Blessing",
              'HalveFamAlcoholAstequila': 'Astaquila', 'ChangeAllTricksRandom': 'Chaos Trick', 'LockRandomTrickType': 'Limit',
              'ReplaceRandomTrick': 'Hangover', 'RestrictTrickUse': 'Brain Fog', 'SealRandomTricks': 'Sealed cards',
              'BlindShuffleTricks': 'Blind shuffle', 'ModifyDrinkDraw': 'Drink draw changed', 'TrickTax': 'Trick Tax',
              'BanDrinksUsedThisTurn': 'Drink ban', 'BrainFog': 'Brain Fog', 'SuddenDeath': 'Sudden Death',
              'Astakila': 'Astaquila', 'InfernoSeven': 'Inferno Seven', 'BlessDrinksFamDrank': 'Femme blesses drinks', 'Armageddon': 'Armageddon'}
POS = ['LEFT', 'MIDDLE', 'RIGHT']
AMARETTO_ID = 160   # the drink Femme's algorithm grabs on sight (DrinkID checked in her pick code)

# value of keeping a card for later turns (in "Femme intoxication points"), used only as a tie-break cost
# (also the discard order; self-play found Pukey Kiss - it empties your hand - is the first card to let go)
CARD_KEEP = {1: 0.3, 2: 2.5, 3: 6.0, 4: 4.0, 5: 5.0, 6: 2.0, 7: 1.5, 8: 2.5, 9: 0.0, 10: 0.5}


def keep_value(ctx, h, mx=None):
    """what holding card h is worth (discard order). A card whose lowest requirement you can't reach without
    busting is dead weight: Bell and Blessing need 10, so at a max of 10 they go before a Check.
    (Keeping Pukey Kiss over Heaven or Hell / Double-Fist at a low max was tried: 55% -> 51% wins at max <= 15)"""
    mx = ctx.P['max'] if mx is None else mx
    base = (h.get('rank_req') or [h.get('req') or 0])[0]
    if not h.get('req_relative') and ctx.need(base, mx, False) >= mx: return -1.0
    return CARD_KEEP.get(h['id'], 0.5)


# Femme pick defaults; overwritten from DA_Fam_SelectGrassAlgorithm when knowledge.json has it
ALGO = dict(AmarettoPickChance=1.0, CenterGlassLowDegreePickChance=0.5, CenterGlassDegreeThreshold=1,
            PlayerIntoxicationThreshold=3, FamLimitMargin=5, FamLimitPercentThreshold=0.2)
OVERKILL_MARGIN = 10
# Cool Off's max loss is permanent for the whole run (AddAlcoholMax -> PlayerProgress.PersistentAlcoholMaxBonus,
# read from the game's code): every max point lost shrinks every later showdown, so it is charged at this rate
PERM_MAX_COST = 25


def _load_knowledge():
    global OVERKILL_MARGIN
    k = knowledge.load()
    for v in (k.get('fam_pick') or {}).values():
        ALGO.update({a: v[a] for a in ALGO if a in v})
    for v in (k.get('main_rule') or {}).values():
        OVERKILL_MARGIN = v.get('OverkillAlcoholMargin', OVERKILL_MARGIN)
    return k


K = _load_knowledge()


def card_id(h):
    if h['id']: return h['id']
    m = re.match(r'T_CARD_I_\d\d_([A-Za-z]+)_', h.get('icon') or '')
    return ICON_CARD.get(m.group(1), 0) if m else 0


def card_name(cid, level=None):
    n = CARD.get(cid) or ("Demon's Liver" if 101 <= cid <= 104 else 'Bad Buzz' if 201 <= cid <= 204 else f'card {cid}')
    return n if not level or level == 1 else f'{n} L{level}'


def rule_list(effects):
    return list(dict.fromkeys(RULE_NAMES.get(c.split('_')[-1] if c.startswith('BCS_') else c, c).format(m=f'{m:g}') for c, m in effects))


def fmt(v):
    v = round(v, 1)
    return str(int(v)) if v == int(v) else str(v)


def is_offset(b):
    """a per-glass intoxication change (Demon's Liver -N, Bad Buzz +N); the game names it AddAlcohol/OffsetAlcoholResult"""
    return isinstance(b.get('value'), (int, float)) and b['value'] != 0 and         ('OffsetAlcoholResult' in b['effect'] or b['effect'].endswith('AddAlcohol'))


# ---------- rules context ----------
def hard_mult(s, key):
    if not s.get('hard'): return 1
    return next((v['HardModifiers'].get(key, 1) for v in (K or {}).get('main_rule', {}).values()
                 if v.get('HardModifiers')), 1)


class Ctx:
    def __init__(self, s, extra_req=0):
        self.s = s
        self.P, self.F = dict(s['player']), dict(s['fam'])
        eff = {c.replace('class ', '').replace('BCS_FamSkillAbility_', '').replace('GA_FamSkillEffect_', '').removesuffix('_C'): m
               for c, m in s.get('fam_effects', [])}
        self.decree = 'FamDrinkReducesAlcohol' in eff
        self.last_call = 'OverkillOnlyFinish' in eff or any('OverkillOnly' in b['effect'] for b in s['fam'].get('buffs', []))
        self.blessing = 'PlayerMaxDownUnlessStronger' in eff
        self.blessing_mag = eff.get('PlayerMaxDownUnlessStronger') or 10   # in-game text: max -10
        self.abv_mult = eff.get('MultiplyGlassAlcohol', 1) or 1
        tr = s.get('trick_restriction') or {}
        self.req_mult = tr.get('RequiredAlcoholMultiplier', 1.0)
        self.req_add = (tr.get('RequiredAlcoholAddition') or 0) + extra_req
        self.req_vs_fam = tr.get('bRequirePlayerAlcoholAtLeastBartender', False)
        # souls that lower card requirements (e.g. -3), from the live progress read (state.LAST_PROGRESS)
        self.req_soul = s.get('req_soul')
        if self.req_soul is None:
            pr = getattr(sys.modules.get('state'), 'LAST_PROGRESS', None) or {}
            self.req_soul = sum(((pr.get(k) or {}).get('RequiredAlcoholOffset') or 0)
                                for k in ('CachedPassiveTotals', 'ActiveRoundTotals'))
        self.lock_first = tr.get('bLockToFirstUsedSkillItemID', False)
        self.trick_cost = math.floor((tr.get('TrickUseCoinCost') or 0) * (s.get('coin_use_mult') or 1)
                                     * hard_mult(s, 'TrickUseCoinCostMultiplier'))
        self.ranks = s.get('ranks') or {}
        self.gauge = s.get('rule_gauge', 0)
        self.cont = None
        self.goal = s.get('goal')            # ending route goal (routes.py), None = just win
        self.kiss_used = s.get('kiss_done', s.get('kiss_used', False))   # read from the game when available
        self.opened = any(g.get('opened') for g in s.get('glasses', []))   # a revealed glass switches on her smart rules
        self.p_off = sum(b['value'] for b in s['player'].get('buffs', []) if is_offset(b))
        self.f_off = sum(b['value'] for b in s['fam'].get('buffs', []) if is_offset(b))

    def p_gain(self, g):
        v = g['abv']
        # Demon's Liver / Bad Buzz shift each glass, but a positive glass never goes below 0 (seen 4/4 in the logs)
        return v if g.get('ignore_glass_effects') or not self.p_off else (max(0, v + self.p_off) if v >= 0 else v + self.p_off)

    def f_amount(self, g):
        v = g['abv']
        return v if g.get('ignore_glass_effects') or not self.f_off else (max(0, v + self.f_off) if v >= 0 else v + self.f_off)

    def fam_drink(self, fc, amount, by_drink=True):
        """Femme's intoxication after one drink, through her rule effects"""
        if self.decree and by_drink:
            amount = -min(amount, max(fc, 0)) if amount > 0 else min(-amount, 99)
        new = max(0, fc + amount)
        if self.last_call and by_drink and self.F['max'] <= new < self.F['max'] + OVERKILL_MARGIN:
            return max(self.F['max'] - 6, 0)
        return new

    def f_delta(self, g):
        """her change from one glass on her current intoxication (for display/estimates)"""
        return self.fam_drink(self.F['cur'], self.f_amount(g)) - self.F['cur']

    def fam_needed(self):
        return self.F['max'] + (OVERKILL_MARGIN if self.last_call else 0)

    def near_limit(self, fcur):
        room = self.F['max'] - fcur
        return room <= ALGO['FamLimitMargin'] or room <= ALGO['FamLimitPercentThreshold'] * self.F['max']

    def level(self, h, cur, mx):
        """card level that plays right now: highest owned rank whose requirement you meet (0 = unusable)"""
        reqs = h['rank_req'] or [h['req']]
        cid = h['id']
        cap = (self.ranks.get(str(cid), self.ranks.get(cid)) + 1) if self.ranks and (str(cid) in self.ranks or cid in self.ranks)             else max(h.get('level', 1), 1)
        lvl = 0
        for r, q in enumerate(reqs[:cap]):
            need = self.need(q, mx, h['req_relative'])
            if cur >= need: lvl = r + 1
        return lvl

    def need(self, q, mx, relative):
        """intoxication a card needs. Rule changes (Brain Fog +20) apply to every card, also to Pukey Kiss whose
        requirement is relative to your max (seen in game: max 12 - 4 + 20 = 28)"""
        base = max(mx + q, 0) if relative else q
        need = math.floor(base * self.req_mult + 0.5) + self.req_add
        # the soul offset (Blessed Soul -3) skips cards whose requirement is relative to max, i.e. Pukey Kiss
        # (game code 4dd0520: offset applies only when RankRequiredAlcoholMode != 1)
        return max(0, need + self.req_soul) if self.req_soul and not relative else need

    def usable(self, h, cur, mx, coins):
        if h['sealed'] or h['facedown'] or h.get('can_select') is False: return False
        if h['id'] in PASSIVE_OFFSETS: return False
        if self.lock_first and self.s.get('first_used_trick', -1) not in (-1, 0, h['id']): return False
        if h['id'] == 1 and not any(not g.get('opened') for g in self.s.get('glasses', [])): return False
        if self.trick_cost and coins < self.trick_cost: return False
        if self.req_vs_fam and cur < self.F['cur']: return False
        base = (h['rank_req'] or [h['req']])[0]
        need = self.need(base, mx, h['req_relative'])
        return cur >= need


# ---------- Femme's pick (exact) ----------
def fam_pick(ctx, board, mine):
    """Femme's glass choice, reimplemented from the game's SelectGlass.
    board: glasses in the game's array order (dicts with alc, pos, drink_id, placed_by); mine: the ones you took.
    Returns [(prob, glass)]. Uses each glass's base Alcohol (a Demon's Blessing multiplier is not seen by her)."""
    avail = [g for g in board if not any(g is m for m in mine)]
    if not avail: return []

    def rand_among(gs):
        return [(1 / len(gs), g) for g in gs] if gs else []

    out, left = [], 1.0
    for g in avail:   # her favourite drink: taken on sight
        if g.get('drink_id') == AMARETTO_ID:
            out.append((left * ALGO['AmarettoPickChance'], g)); left *= 1 - ALGO['AmarettoPickChance']
    if left <= 0: return out

    def scale(lst):
        return [(left * p, g) for p, g in lst]
    if not ctx.opened:   # nobody revealed a glass: pure coin flip between what's left
        return out + scale(rand_among(avail))
    centre = next((g for g in board if g['pos'] == 1), None)
    c_alc = centre['alc'] if centre else 0
    c_ok = centre is not None and not any(centre is m for m in mine)
    fcur, fmax, pcur = ctx.F['cur'], ctx.F['max'], ctx.P['cur']
    placed = next((g['alc'] for g in board if g.get('placed_by') == 'fam'), -1)
    T = ALGO['CenterGlassDegreeThreshold']

    def tail():   # the part after her "weak centre glass" checks
        if placed >= 0 and c_alc < placed and fcur + c_alc <= fmax:
            return [(1.0, centre)] if c_ok else rand_among(avail)
        if fcur + c_alc <= fmax: return rand_among(avail)
        side = [g for g in board[1:3] if not any(g is m for m in mine)] if len(board) == 3 else []
        return rand_among(side or avail)
    res = []
    if c_alc <= T:
        q = ALGO['CenterGlassLowDegreePickChance'] if c_ok else 0.0
        res.append((q, centre))
        near = fmax - fcur < ALGO['FamLimitMargin'] or (fmax > 0 and fcur / fmax > 1 - ALGO['FamLimitPercentThreshold'])
        rest = [(1.0, centre)] if c_ok and (pcur <= ALGO['PlayerIntoxicationThreshold'] or near) else tail()
        res += [((1 - q) * p, g) for p, g in rest]
    else:
        res = tail()
    # her 'certain' centre/near-limit picks came true 11 of 15 times in the logs: keep 20% of a random pick
    res = [(0.8 * p, g) for p, g in res if g is not None] + [(0.2 * p, g) for p, g in rand_among(avail)]
    # drop empty branches (e.g. no centre glass left after Breakthrough smashed it)
    res = [(p, g) for p, g in out + scale(res) if g is not None and p > 0]
    return res or rand_among(avail)


# ---------- outcomes ----------
def resolve(ctx, mine, fams, kiss=False, my_mult=1.0):
    """mine: glasses you drink; fams: list of (prob, [glasses Femme drinks]).
    Returns list of (prob, p_cur, p_max, f_cur, won, lost).
    Per-drink effects follow the game's DrinkResultEffects (read from its code): Demon's Liver / Bad Buzz add their
    value (AddAlcohol, no clamp), Double-Fist halving truncates (MultiplyAlco), Demon's Decree turns her gain into a
    loss of at most her current intoxication (InvertAlcohol), Last Call resets a non-Overkill finish to max - 6
    (OverkillOnly). Femme drinks first. Intoxication never goes below 0."""
    P, F = ctx.P, ctx.F
    mine_amounts = []
    for g in mine:
        v = ctx.p_gain(g)
        if my_mult != 1.0 and v > 0: v = int(v * my_mult)
        mine_amounts.append(v)
    my = sum(mine_amounts)
    out = []
    for prob, fg in fams:
        if prob <= 0: continue
        pc, pm, fc = P['cur'], P['max'], F['cur']
        f0 = fc
        for g in fg:
            fc = ctx.fam_drink(fc, ctx.f_amount(g))
        if kiss: fc = ctx.fam_drink(fc, my, by_drink=False)
        else:
            for amount in mine_amounts: pc = max(0, pc + amount)
        # Femme's Blessing (BCS_FamSkillAbility_PlayerMaxDownUnlessStronger, read from its code): this turn's
        # intoxication change of each drinker is summed; unless yours is strictly bigger, your max drops by the
        # rule's magnitude, and you bust right away if you're now at or over it
        if ctx.blessing and fg:
            if not (pc - P['cur']) > (fc - f0):
                pm = max(0, pm - ctx.blessing_mag)
        lost = pc >= pm
        won = not lost and fc >= F['max']
        out.append((prob, pc, pm, fc, won, lost))
    return out


# weights of the turn policy's position score; tuned by self-play over whole simulated showdowns (tools/tune.py)
# lam_hi 1 -> 2 and edge 6 -> 12 (self-play at a max of 8-40, 2800 showdowns): wins 74.1% -> 76.1%, at max <= 15 55% -> 60%
TUNE = dict(lam_k=0.5, lam_lo=0.5, lam_hi=2.0, edge=12.0, last=40.0, keep=0.0, kiss=0.0, kiss_gap=0.0)
# while the Goddess Fragment is still needed (goal 'kiss', no Kiss yet this showdown); self-play tuned
TUNE_KISS = dict(TUNE, edge=0.0, kiss=1.0)   # self-play: 43% -> 65% wins


def leaf(ctx, pc, pm, fc, cards=()):
    """heuristic value of a non-terminal state, in Femme-points (higher is better for you)"""
    T = TUNE_KISS if ctx.goal == 'kiss' and not ctx.kiss_used else TUNE
    f_room = ctx.fam_needed() - fc
    p_room = pm - pc
    strong = 5 * ctx.abv_mult
    # your headroom is a resource: worth more when she still needs a lot compared to what you can take
    lam = min(T['lam_hi'], max(T['lam_lo'], T['lam_k'] * f_room / max(1, p_room)))
    danger = -lam * min(p_room, max(f_room, 5))
    if p_room <= strong: danger += (strong + 1 - p_room) * T['edge']
    if p_room <= 1: danger += T['last']
    v = -f_room - danger
    # Goddess Fragment goal: with Pukey Kiss in hand and not played yet this showdown, being in its range
    # (current >= its requirement) lets you play it next turn; tuned by self-play
    if ctx.goal == 'kiss' and not ctx.kiss_used and 9 not in cards and 9 in getattr(ctx, 'hand_ids', ()) and (T['kiss'] or T['kiss_gap']):
        gap = ctx.need(-4, pm, True) - pc
        v += T['kiss'] if gap <= 0 else -T['kiss_gap'] * gap
    return v


def trip_death_chance(prog=None):
    pr = prog or getattr(sys.modules.get('state'), 'LAST_PROGRESS', None) or {}
    mr = next((v for v in ((K or {}).get('main_rule') or {}).values() if 'TripDeathChance' in v), {})
    seen = mr.get('TripDeathEndingID', 5) in (pr.get('AchievedEndingIDs') or [])
    return mr.get('TripDeathChanceAfterAchieved', 0.05) if seen else mr.get('TripDeathChance', 0.5)


def value(ctx, outs, cards=(), gain=(), livers=None):
    ev = 0.0; pw = pl = 0.0
    g = ctx.goal
    if livers is None: livers = getattr(ctx, 'livers', ())
    for prob, pc, pm, fc, won, lost in outs:
        if won:
            v = 200 + (fc - ctx.fam_needed())   # overkill margin is a small bonus (coins)
            if g == 'overkill' and fc - ctx.F['max'] < OVERKILL_MARGIN: v = 90      # a plain win doesn't advance the route
            if g == 'kiss' and not (ctx.kiss_used or 9 in cards): v = 80             # a win, but no Goddess Fragment
            if g in ('lose', 'lose_overkill'): v = -100
        elif lost and fc >= ctx.F['max']:
            v = -60   # both bust in the same turn: the game calls it a draw (GA_MainGameState_BustBoth -> CS_Battle_Draw)
        elif lost:
            v = -400
            # busting 10+ past your max can end the run on the way out (TripDeath: 50%, 5% once seen; game data)
            if pc - pm >= OVERKILL_MARGIN: v -= 300 * trip_death_chance()
            if g == 'lose' or (g == 'lose_overkill' and pc - pm >= OVERKILL_MARGIN): v = 300
        elif ctx.cont: v = ctx.cont(pc, pm, fc, cards, gain, livers)
        else: v = leaf(ctx, pc, pm, fc, cards)
        ev += prob * v; pw += prob * won; pl += prob * lost
    return ev, pw, pl


# ---------- enumeration ----------
def card_effect(cid, level, cls):
    """the card's own effect parameters at a play level (1 = rank 0) from its SkillDataMap, or {} when not dumped"""
    d = ((K or {}).get('cards') or {}).get(str(cid)) or {}
    for sd in (d.get('SkillDataMap') or {}).values():
        ranks = sd.get('RankDataMap') or {}
        for e in (ranks.get(str(level - 1)) or {}).get('SkillEffects') or []:
            if isinstance(e, dict) and cls in str(e.get('_class')): return e
    return {}


def bell_fail(level):
    """chance Bell of Confusion fails to make Femme drink both glasses (SelectGlassTwice_Fam.RandomPercent 50/70/90/100)"""
    pct = card_effect(5, level, 'SelectGlassTwice_Fam').get('RandomPercent')
    return 1 - pct / 100 if pct is not None else {1: .5, 2: .3, 3: .1}.get(level, 0.0)


def double_fist_halving(level):
    """(chance, multiplier) of Double-Fist's ReduceAlcoholResultRandom (none / 10% / 25% / 50%, x0.5): one roll for
    the turn, applied to each positive glass and truncated (BP_DrinkResultEffect_MultiplyAlco)"""
    e = card_effect(2, level, 'ReduceAlcoholResultRandom')
    if e: return e.get('RandomPercent', 0) / 100, e.get('AlcoholMultiplier', 0.5)
    if card_effect(2, level, 'SelectGlassTwice'): return 0.0, 0.5
    return {1: 0, 2: .1, 3: .25, 4: .5}.get(level, 0), 0.5


def blessing_mult(level):
    """Demon's Blessing's glass multiplier (SelectGlass_MultiplyAlcohol.Multiply x2 .. x5)"""
    return card_effect(4, level, 'MultiplyAlcohol').get('Multiply') or 1 + level


def bonus_checks(cid, level):
    """(Checks for sure, chance of one more) that Breakthrough (AddDrawCard) or Pukey Kiss (ClearCards replacements)
    puts in your hand at the draw"""
    if cid == 9:
        e = card_effect(9, level, 'ClearCards')
        return (len(e['ReplacementSkillItems']) if e else level - 1), 0
    if not card_effect(6, level, 'RemoveGlass'):
        return max(0, level - 2), (0.5 if level == 2 else 0)
    e = card_effect(6, level, 'AddDrawCard')
    n, pct = len(e.get('Additional Skill Item Data Assets') or []), e.get('RandomPercent', 0)
    if not n or pct <= 0: return 0, 0
    return (n, 0) if pct >= 100 else (0, pct / 100)   # the partial-chance rank lists a single Check


def special_card(drink_id):
    """the card a house special gives at the next draw (DrinkDataAsset.AdditionalSpecialSkill)"""
    d = ((K or {}).get('drinks') or {}).get(str(drink_id)) or {}
    ref = d.get('AdditionalSpecialSkill')
    if isinstance(ref, str) and 'SkillItemV2_' in ref:
        try: return int(ref.split('SkillItemV2_')[1][:4])
        except ValueError: return None
    return {50: 8, 60: 5, 70: 9, 80: 6, 90: 4, 100: 10, 110: 7}.get(drink_id)


class Line:
    def __init__(self, steps, outs, take, cards, ctx, est=False, mine=(), level=1):
        self.steps, self.take, self.cards, self.est = steps, take, cards, est
        self.perm_lost = getattr(ctx, 'perm_lost', 0)
        # Doping (AddDrawCardByAlcoh, read from its Blueprint) queues one Demon's Liver of its level for every glass
        # in the turn's drink history: two with Double-Fist, none after Breakthrough
        self.livers = tuple(lv for lv in getattr(ctx, 'livers', ()) for _ in mine)
        self.drank = len(mine)
        self.bonus_chance = 0
        # drinking a house special puts its card in your hand at the next draw (seen in every logged turn)
        # plus one random base card per glass (0 here; Check/Double-Fist/Cool Off by the game's draw weights)
        gain = (tuple(c for c in (special_card(g.get('drink_id')) for g in mine) if c) + (0,) * len(mine)) if 9 not in cards else ()
        if 9 in cards or 6 in cards:
            n, self.bonus_chance = bonus_checks(cards[-1], level)
            gain = (1,) * n
        self.ev, self.p_win, self.p_bust = value(ctx, outs, tuple(cards), gain, self.livers)
        self.outs, self.gain = outs, gain
        # Bell's successful two-glass outcome precedes the single-glass failures.
        self.fam_counts = (2 if 5 in cards else 1,) + (1,) * (len(outs) - 1)
        if ctx.cont: keep = 0   # with lookahead, what a card is worth next turn is part of the search
        else:
            keep = sum(CARD_KEEP.get(c, 0.5) for c in cards)
            if 9 in cards:   # Pukey Kiss empties your hand
                rest = list(getattr(ctx, 'hand_ids', []))
                for c in cards:
                    if c in rest: rest.remove(c)
                keep += sum(CARD_KEEP.get(c, 0.5) for c in rest)
        self.score = self.ev - TUNE['keep'] * keep - 0.02 * ctx.trick_cost * len(cards) - PERM_MAX_COST * getattr(ctx, 'perm_lost', 0)
        self.f_gain = sum(o[0] * (o[3] - ctx.F['cur']) for o in outs)
        self.p_gain = sum(o[0] * (o[1] - ctx.P['cur']) for o in outs)


def finishers(ctx, G, have, pre_steps, pre_cards, est=False):
    """all ways to end the turn from board G; have = {card_id: [levels]} still playable"""
    lines = []
    fc = ctx.F['cur']

    def fam_from(mine):
        return [(p, [g]) for p, g in fam_pick(ctx, G, mine)]

    for i, g in enumerate(G):
        rem = G[:i] + G[i + 1:]
        lines.append(Line(pre_steps + [f"take {POS[g['pos']]} ({fmt(g['abv'])})"],
                          resolve(ctx, [g], fam_from([g])), g['pos'], pre_cards, ctx, est, mine=[g]))
        if 9 in have:
            lines.append(Line(pre_steps + [f"Pukey Kiss, take {POS[g['pos']]} ({fmt(g['abv'])}) - it goes to Femme"],
                              resolve(ctx, [g], fam_from([g]), kiss=True), g['pos'], pre_cards + [9], ctx, est, mine=[g], level=max(have[9])))
        if 5 in have and len(rem) >= 2:
            fail = bell_fail(max(have[5]))
            fams = [(1 - fail, rem)] + [(fail * p, x) for p, x in fam_from([g])]
            lines.append(Line(pre_steps + [f"Bell of Confusion, take {POS[g['pos']]} ({fmt(g['abv'])})"
                                           + (f" ({fail:.0%} fail)" if fail else '')],
                              resolve(ctx, [g], fams), g['pos'], pre_cards + [5], ctx, est, mine=[g]))
    if 2 in have and len(G) >= 3:
        half, cut = double_fist_halving(max(have[2]))
        for a, b in itertools.combinations(range(len(G)), 2):
            rest = [g for k, g in enumerate(G) if k not in (a, b)]
            mine = [G[a], G[b]]
            outs = [(o[0] * (1 - half),) + o[1:] for o in resolve(ctx, mine, fam_from(mine))]
            if half:
                outs += [(o[0] * half,) + o[1:] for o in resolve(ctx, mine, fam_from(mine), my_mult=cut)]
            lines.append(Line(pre_steps + [f"Double-Fist: drink {POS[G[a]['pos']]} + {POS[G[b]['pos']]} "
                                           f"({fmt(G[a]['abv'] + G[b]['abv'])}), Femme gets the other"],
                              outs, None, pre_cards + [2], ctx, est, mine=mine))
    if 6 in have and len(G) >= 3:
        for i, g in enumerate(G):
            rem = G[:i] + G[i + 1:]
            # No player glass or base draw. Higher levels can still grant bonus Checks.
            outs = []
            for p, f in fam_pick(ctx, rem, []):
                outs += [(p * o[0],) + o[1:] for o in resolve(ctx, [], [(1.0, [f])])]
            lines.append(Line(pre_steps + [f"Breakthrough: smash {POS[g['pos']]} ({fmt(g['abv'])})"],
                              outs, None, pre_cards + [6], ctx, est, level=max(have[6])))
    return lines


_MTIMES = {}


def _fresh(names):
    """the overlay only hot-reloads the modules it knew at start; re-import the planner's modules when their file
    changed (a fix to search.py once never reached the running overlay)"""
    import os
    d = os.path.dirname(os.path.abspath(__file__))
    for m in names:
        try: t = os.path.getmtime(os.path.join(d, m + '.py'))
        except OSError: continue
        if _MTIMES.get(m) not in (None, t): sys.modules.pop(m, None)
        _MTIMES[m] = t


def default_goal(s):
    """what the showdown is for when no ending route is picked. Level 3 needs the Goddess Fragment to advance
    (DA_GameLevel_03.AdvanceCondition), and the game grants it when Femme is defeated BY Pukey Kiss
    (DA_KeyItem_GoddessFragment.GrantOnFamDefeatedBy = Pukey Kiss): any win in a showdown where a Pukey Kiss
    took effect (KeyItemSpitOnWin checks the showdown's used-card list; a retry clears it)."""
    pr = getattr(sys.modules.get('state'), 'LAST_PROGRESS', None) or {}
    if s.get('goal') == 'kiss' and 'KEY_GODDESS_FRAGMENT' in (pr.get('OwnedKeyItemIDs') or []):
        return None   # the route's Pukey Kiss win is done once you hold the Goddess Fragment
    if s.get('goal'): return s['goal']
    k = K or {}
    lvl = pr.get('CurrentGameLevel') or s.get('game_level')
    owned = set(pr.get('OwnedKeyItemIDs') or [])
    for g in (k.get('game_levels') or {}).values():
        if g.get('LevelIndex') != lvl: continue
        ac = g.get('AdvanceCondition') or {}
        if not ac.get('bEnabled'): return None
        for item in ac.get('RequiredKeyItems') or []:
            ki = (k.get('key_items') or {}).get(str(item).split(' ')[0]) or {}
            if ki.get('KeyItemID') in owned: continue
            if 'SkillItemV2_0009' in str(ki.get('GrantOnFamDefeatedBy')): return 'kiss'
    return None


GOAL_TEXT = {'kiss': 'Goal: win a showdown in which you play Pukey Kiss (any turn) - Goddess Fragment, Level 3 needs it'}


PLAYOUTS = True   # judge the top moves by whole simulated showdowns (search.py)


def advise(s, cool_off_used=0, extra_req=0, depth=2):
    """the turn's best line. depth 2 (the live advice) re-ranks the top lines by playing whole showdowns forward"""
    g = default_goal(s)
    if g != s.get('goal'): s = dict(s, goal=g)
    if s.get('board_settled') is False: return None   # glasses still being shuffled: positions not final yet
    if depth >= 2 and PLAYOUTS and not extra_req:
        try:
            _fresh(('game', 'search', 'sim', 'mcts'))
            import search, state
            prog = getattr(state, 'LAST_PROGRESS', None) or {}
            a, res = search.best_move(s, prog, cool_off_used=cool_off_used)
            if a: return a
        except Exception:
            import traceback; traceback.print_exc()
    return _advise(s, cool_off_used, extra_req, depth)


def _advise(s, cool_off_used=0, extra_req=0, depth=2):
    ctx = Ctx(s, extra_req)
    gl = [g for g in s['glasses'] if g.get('loc') and not g.get('selected_by')]
    if len(gl) < 2: return None
    gl.sort(key=lambda g: g['loc'][0])
    G = [dict(g, pos=(0 if g['loc'][0] < -5 else 2 if g['loc'][0] > 5 else 1),
              abv=g['alc'] * (g['mult'] or 1)) for g in gl]
    coins = s.get('coins', 0)
    hand = []
    for h in s['hand']:
        cid = card_id(h)
        hand.append(dict(h, id=cid))
    ctx.hand_ids = [h['id'] for h in hand]
    have = playable(ctx, hand, ctx.P['cur'], ctx.P['max'], coins)
    if depth > 1:
        ctx.cont = _continuation(s, ctx, hand, coins, cool_off_used)
    lines = []
    lines += finishers(ctx, G, have, [], [])

    def minus(hv, cid):
        hv = {k: list(v) for k, v in hv.items()}
        hv[cid].pop()
        if not hv[cid]: del hv[cid]
        return hv

    # one or two "setup" cards before the finisher
    def setups(G, hv):
        if 4 in hv:
            k = blessing_mult(max(hv[4]))
            for i in range(len(G)):
                G2 = [dict(g, abv=g['abv'] * k) if j == i else g for j, g in enumerate(G)]
                yield f"Demon's Blessing on {POS[G[i]['pos']]} (x{k} -> {fmt(G2[i]['abv'])})", G2, minus(hv, 4), 4, False
        if 8 in hv:
            for i in range(len(G)):
                for name, v in (('Water', -3), ('Hellspirytus', 9)):
                    G2 = [dict(g, abv=v * ctx.abv_mult, alc=v * ctx.abv_mult, drink_id=30 if v < 0 else 40,
                               ignore_glass_effects=(v < 0)) if j == i else g for j, g in enumerate(G)]
                    yield (f"Heaven or Hell on {POS[G[i]['pos']]} -> {name}" + ' (coin flip)',
                           G2, minus(hv, 8), 8, True)
        if 3 in hv:
            yield 'Cool Off', G, minus(hv, 3), 3, False
        if 7 in hv:   # a Liver for each glass you drink this turn, whatever you drank before
            yield f"Doping (a Demon's Liver -{max(hv[7])} per glass you drink now: your glasses -{max(hv[7])} for 2 turns)", G, minus(hv, 7), 7, False
        if 1 in hv and not ctx.opened:
            yield 'Check any glass (makes Femme use her centre-glass rules)', G, minus(hv, 1), 1, False

    def after(c, cid, hv):
        if cid == 3: return _cooled(c, hv[3])
        if cid not in (1, 7): return c
        c2 = Ctx.__new__(Ctx); c2.__dict__.update(c.__dict__)
        if cid == 1: c2.opened = True
        else: c2.livers = getattr(c, 'livers', ()) + (max(hv[7]),)
        return c2

    def rest(used):
        left = list(hand)
        for c in used:
            for i, h in enumerate(left):
                if h['id'] == c: del left[i]; break
        return left

    def now_playable(c, used):
        # cards are checked against your intoxication at the moment you play them (Cool Off lowers it)
        remaining = rest(used)
        if c.lock_first and used: remaining = [h for h in remaining if h['id'] == used[0]]
        return playable(c, remaining, c.P['cur'], c.P['max'], coins - ctx.trick_cost * len(used))

    for txt, G2, _, cid, flip in setups(G, have):
        c1 = after(ctx, cid, have)
        hv1 = now_playable(c1, [cid])
        lines += finishers(c1, G2, hv1, [txt], [cid], est=flip)
        for txt2, G3, _, cid2, flip2 in setups(G2, hv1):
            if cid2 == cid == 1: continue
            c2 = after(c1, cid2, hv1)
            lines += finishers(c2, G3, now_playable(c2, [cid, cid2]), [txt, txt2], [cid, cid2], est=flip or flip2)
    # Heaven or Hell at every rank is a coin flip: merge the Water/Hellspirytus lines into one 50/50 line
    lines = _merge_coin_flips(lines)
    lines.sort(key=lambda l: -l.score)
    best = lines[0]
    notes = []
    if best.p_bust > 0.001: notes.append(f"! {best.p_bust:.0%} chance you bust")
    if best.p_win > 0.001: notes.append(f"{best.p_win:.0%} chance this finishes her")
    if ctx.trick_cost and best.cards: notes.append(f"costs {fmt(ctx.trick_cost * len(best.cards))} coins (Trick Tax)")
    if ctx.last_call: notes.append(f"Last Call: she must reach {ctx.fam_needed()}")
    return dict(best=best, alts=lines[1:4], all=lines, notes=notes, ctx=ctx, glasses=G, n_lines=len(lines))


def playable(ctx, hand, cur, mx, coins):
    have = {}
    for h in hand:
        if not ctx.usable(h, cur, mx, coins): continue
        lvl = ctx.level(h, cur, mx)
        if lvl: have.setdefault(h['id'], []).append(lvl)
    return have


def next_boards(s, ctx):
    """distribution of next turn's boards: [(weight, [abv, abv, abv])] from the deck patterns and unlocked drinks"""
    k = K or {}
    pats = next((v['DrinkDeckPatterns'] for v in (k.get('main_rule') or {}).values() if v.get('DrinkDeckPatterns')), None)         or [{'StrongDrinkCount': 1, 'WeakDrinkCount': 2, 'Weight': 45}, {'StrongDrinkCount': 2, 'WeakDrinkCount': 1, 'Weight': 45},
            {'StrongDrinkCount': 0, 'WeakDrinkCount': 3, 'Weight': 5}, {'StrongDrinkCount': 3, 'WeakDrinkCount': 0, 'Weight': 5}]
    import sim
    allowed = sim.allowed_alcohols(s)
    weak, strong = 1, 5
    if allowed:   # rules that restrict the drinks (e.g. only strong ones, or only Water/Hellspirytus)
        weak, strong = min(allowed), max(allowed)
    m = ctx.abv_mult
    out = []
    tw = sum(p['Weight'] for p in pats)
    for p in pats:
        vals = [strong * m] * p['StrongDrinkCount'] + [weak * m] * p['WeakDrinkCount']
        if len(vals) == 3: out.append((p['Weight'] / tw, vals))
    return out


def _continuation(s, ctx0, hand, coins, cool_off_used):
    """value of the state after this turn = expected best play on next turn's board (then the static leaf)"""
    import sim
    fresh = Ctx(sim.expired(s))
    boards = next_boards(fresh.s, fresh)
    memo = {}

    def cont(pc, pm, fc, used, gain=(), livers=()):
        key = (pc, pm, fc, used, gain, livers)
        if key in memo: return memo[key]
        left = list(hand)
        if 9 in used: left = []
        for c in used:
            for i, h in enumerate(left):
                if h['id'] == c: del left[i]; break
        left += [e for e in (card_entry(c) for c in gain if c) if e]
        tot = sum(p * _value_next(pc, pm, fc, used, left + extra, livers) for p, extra in base_draws(left, gain.count(0)))
        tot *= 0.97   # a win now beats the same win next turn
        memo[key] = tot
        return tot

    def _value_next(pc, pm, fc, used, left, livers):
        c2 = Ctx.__new__(Ctx); c2.__dict__.update(fresh.__dict__)
        c2.P = dict(ctx0.P, cur=pc, max=pm); c2.F = dict(ctx0.F, cur=fc)
        c2.kiss_used = ctx0.kiss_used or 9 in used
        c2.cont, c2.opened, c2.hand_ids = None, False, [h['id'] for h in left]
        c2.p_off -= sum(livers)
        have = playable(c2, left, pc, pm, coins - ctx0.trick_cost * len(used))
        tot = 0.0
        for w, vals in boards:
            G = [dict(alc=v, abv=v, pos=i, drink_id=0, placed_by=None) for i, v in enumerate(vals)]
            ls = finishers(c2, G, have, [], [])
            if 3 in have:
                cool = _cooled(c2, have[3])
                remaining = playable(cool, left, cool.P['cur'], cool.P['max'], coins - ctx0.trick_cost * len(used))
                ls += finishers(cool, G, remaining, ['Cool Off'], [3])
            if 4 in have:
                k = blessing_mult(max(have[4]))
                for i in range(3):
                    G2 = [dict(g, abv=g['abv'] * k) if j == i else g for j, g in enumerate(G)]
                    ls += finishers(c2, G2, {a: b for a, b in have.items() if a != 4}, ['Blessing'], [4])
            tot += w * max(l.score for l in ls)
        return tot
    return cont


def draw_weights(hand):
    # All drinks share the same AdditionalSkills table, independent of RandomDrawRate.
    cards = (K or {}).get('cards') or {}
    weights = []
    for cid, base in ((1, 70), (2, 20), (3, 10)):
        decay = (cards.get(str(cid)) or {}).get('HandCountDrawDecay', 1)
        n = sum(1 for h in hand if h and h['id'] == cid)
        weights.append(base * min(1, max(0.01, decay)) ** n)
    return weights


def base_draws(hand, n):
    """[(prob, [card entries])] for n random base draws. Weights are the drinks' AdditionalSkills (Check 70,
    Double-Fist 20, Cool Off 10) times HandCountDrawDecay per copy already held (est. how decay applies).
    A Check is worth nothing with the overlay, so only Double-Fist / Cool Off draws are branched."""
    if n <= 0: return [(1.0, [])]
    ws = dict(zip((1, 2, 3), draw_weights(hand)))
    tw = sum(ws.values()) or 1
    one = [(ws[2] / tw, [2]), (ws[3] / tw, [3]), (ws[1] / tw, [])]
    out = [(1.0, [])]
    for _ in range(min(n, 2)):
        out = [(p * q, a + b) for p, a in out for q, b in one]
    merged = {}
    for p, cs in out:
        key = tuple(sorted(cs)); merged[key] = merged.get(key, 0) + p
    return [(p, [card_entry(c) for c in key if card_entry(c)]) for key, p in merged.items()]


PASSIVE_OFFSETS = {100 + i: -i for i in range(1, 5)}
PASSIVE_OFFSETS.update({200 + i: i for i in range(1, 5)})


def card_entry(cid):
    """a hand entry for a card you will draw (requirements from the game data)"""
    d = ((K or {}).get('cards') or {}).get(str(cid))
    if not d: return None
    req = d.get('RankRequiredAlcohol') or [d.get('RequiredAlcohol') or 0]
    return dict(id=cid, icon='', level=1, req=req[0], rank_req=req, req_relative=d.get('RankRequiredAlcoholMode') == 1,
                sealed=False, facedown=False, can_select=d.get('bCanSelect', True))


def _cooled(ctx, levels):
    lvl = max(levels)
    cards = (K.get('cards') or {}).get('3', {})
    try:
        effs = cards['SkillDataMap']['1']['RankDataMap'][str(lvl - 1)]['SkillEffects']
        d_cur = next(e['Value'] for e in effs if 'AddAlcoholToPlayer' in e['_class'])
        d_max = next(e['Value'] for e in effs if 'AddAlcoholMax' in e['_class'])
    except (KeyError, StopIteration, TypeError):
        d_cur, d_max = (-10, -1) if lvl >= 4 else (-8, -4 + lvl)
    c = Ctx.__new__(Ctx); c.__dict__.update(ctx.__dict__)
    c.P = dict(ctx.P, cur=max(0, ctx.P['cur'] + d_cur), max=max(0, ctx.P['max'] + d_max))
    c.perm_lost = getattr(ctx, 'perm_lost', 0) - d_max   # permanent: counted against the line (PERM_MAX_COST)
    return c


# est.: how often you get the Heaven or Hell face you want by timing the coin (the overlay shows PRESS NOW).
# In the 24 logged Heaven or Hell turns the face that landed was never the wrong one for the player
# (15 clearly the wanted one, 9 either way), so the flip is far from a fair coin for a player who times it
COIN_HIT = 0.9


def _merge_coin_flips(lines):
    """Heaven or Hell at every rank is a coin flip: a line that assumes one outcome is merged with its best
    counterpart for the other outcome into one line, weighted COIN_HIT towards the better face (never shown
    as if you chose the result)"""
    out, groups = [], {}
    for l in lines:
        idx = [i for i, st in enumerate(l.steps) if 'coin flip' in st]
        if not idx:
            out.append(l); continue
        if len(idx) > 1: continue   # two flips in one turn: skip, too speculative
        i = idx[0]
        key = (tuple(l.steps[:i]), l.steps[i].split(' -> ')[0])
        side = 'Water' if '-> Water' in l.steps[i] else 'Hell'
        groups.setdefault(key, {}).setdefault(side, []).append(l)
    for (pre, flip), d in groups.items():
        w, h = d.get('Water', []), d.get('Hell', [])
        if not w or not h: continue
        bw, bh = max(w, key=lambda l: l.score), max(h, key=lambda l: l.score)
        n = len(pre) + 1
        m = Line.__new__(Line)
        m.steps = list(pre) + [flip + ' (coin flip)', 'if Water: ' + ' / '.join(bw.steps[n:]),
                               'if Hellspirytus: ' + ' / '.join(bh.steps[n:])]
        m.take, m.cards, m.est = None, bw.cards, True
        m.faces = (bw, bh)
        m.fam_counts = bw.fam_counts + bh.fam_counts
        m.want = 'Water' if bw.score >= bh.score else 'Hellspirytus'   # the face to aim for if you can time the coin
        pw = COIN_HIT if m.want == 'Water' else 1 - COIN_HIT
        m.outs = [(o[0] * pw,) + tuple(o[1:]) for o in bw.outs] + [(o[0] * (1 - pw),) + tuple(o[1:]) for o in bh.outs]
        m.gain = bw.gain
        for a in ('ev', 'p_win', 'p_bust', 'score', 'f_gain', 'p_gain'):
            setattr(m, a, pw * getattr(bw, a) + (1 - pw) * getattr(bh, a))
        out.append(m)
    return out


def outcome_line(line, index):
    if hasattr(line, 'faces'):
        water, hell = line.faces
        return water if index < len(water.outs) else hell
    return line


def coin_want(line):
    """which coin face the line wants from Heaven or Hell ('Water' / 'Hellspirytus'), or None"""
    if getattr(line, 'want', None): return line.want
    for st in line.steps:
        if st.startswith('Heaven or Hell') and '-> Water' in st: return 'Water'
        if st.startswith('Heaven or Hell') and '-> Hellspirytus' in st: return 'Hellspirytus'
    return None


def summary(s, adv):
    P, F = s['player'], s['fam']
    ctx = adv['ctx'] if adv else Ctx(s)
    lines = [f"You {P['cur']}/{P['max']}   Femme {F['cur']}/{F['max']} (needs {ctx.fam_needed() - F['cur']})"]
    if s.get('board_settled') is False and s.get('glasses'): lines.append('  wait - glasses still being shuffled')
    g = default_goal(s)
    if g in GOAL_TEXT: lines.append(GOAL_TEXT[g] + ('  [Kiss done this showdown]' if s.get('kiss_done') else ''))
    rules = rule_list(s.get('fam_effects', []))
    if rules: lines.append('Rules: ' + ', '.join(rules))
    buffs = [f"{'Liver' if b['value'] < 0 else 'Buzz'} {b['value']:+d}" for b in P.get('buffs', [])
             if is_offset(b)]
    if buffs: lines.append('Your buffs: ' + ', '.join(buffs))
    if adv:
        b = adv['best']
        for k, step in enumerate(b.steps, 1):
            lines.append(f'> {k}. {step}')
        lines.append(f"  Femme {b.f_gain:+.1f}  you {b.p_gain:+.1f}" + ('  (est.)' if b.est else ''))
        lines += ['  ' + n for n in adv['notes']]
    return lines
