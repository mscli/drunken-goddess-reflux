"""Showdown solver. Given a live snapshot (state.py), it enumerates every legal line for this turn:
cards to play first (Cool Off, Demon's Blessing, Heaven or Hell, Doping), then how the glasses
are taken (normal pick, Double-Fist, Bell of Confusion, Pukey Kiss, Breakthrough), and scores each line by an
expectimax over Femme's pick and the next turn's random board.

Exact (read from the game): glass values, card ranks and their numbers, active rules, buffs, requirement
offsets, trick tax, Femme's pick (uniform over the glasses left: GA_Fam_SelectGlass) and the card draws.
Heaven or Hell is a choice of face, not a flip: the face is fixed by the moment you press (state.coin_face), so each
face is its own line and the overlay's PRESS NOW hint times the press."""
import itertools, math, re, sys
import knowledge
import runmodel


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

# value of keeping a card for later turns (in "Femme intoxication points"), used only as a tie-break cost
# (also the discard order; self-play found Pukey Kiss - it empties your hand - is the first card to let go)
CARD_KEEP = {1: 0.3, 2: 2.5, 3: 6.0, 4: 4.0, 5: 5.0, 6: 2.0, 7: 1.5, 8: 2.5, 9: 0.0, 10: 0.5}


def keep_value(ctx, h, mx=None):
    """what holding card h is worth (discard order). A card whose lowest requirement you can't reach without
    busting is dead weight: Bell and Blessing need 10, so at a max of 10 they go before a Check.
    (Keeping Pukey Kiss over Heaven or Hell / Double-Fist at a low max was tried: 55% -> 51% wins at max <= 15)"""
    mx = ctx.P['max'] if mx is None else mx
    if ctx.goal == 'cool_off' and h['id'] == 3: return 99
    base = (h.get('rank_req') or [h.get('req') or 0])[0]
    if not h.get('req_relative') and ctx.need(base, mx, False) >= mx: return -1.0
    return CARD_KEEP.get(h['id'], 0.5)


OVERKILL_MARGIN = 10
# Cool Off's max loss is permanent for the whole run (AddAlcoholMax -> PlayerProgress.PersistentAlcoholMaxBonus,
# read from the game's code): every max point lost shrinks every later showdown, so it is charged at this rate
PERM_MAX_COST = 25


def _load_knowledge():
    global OVERKILL_MARGIN
    k = knowledge.load()
    for v in (k.get('main_rule') or {}).values():
        OVERKILL_MARGIN = v.get('OverkillAlcoholMargin', OVERKILL_MARGIN)
    return k


AMARETTO_ID = 160   # drink 160: Femme's pick no longer treats it specially (uniform pick), kept as a set-grouping key

K = _load_knowledge()

_CACHE_K = None
PROGRESS = None   # set while a search runs (and in playout workers): the progress that search was given


def live_progress():
    """the player's progress: the one the running search was given, else the live read (state.LAST_PROGRESS)"""
    return PROGRESS if PROGRESS is not None else getattr(sys.modules.get('state'), 'LAST_PROGRESS', None)

_SPECIAL_CARD = {}
_CARD_ENTRY = {}
_COOLED_DELTA = {}
_TRIP_DEATH = (5, 0.05, 0.5)
_DEFAULT_GOAL_LEVELS = {}
_HARD_MODS = {}
_DRAW_WEIGHT_FACTORS = ((1, 70, 1.0), (2, 20, 1.0), (3, 10, 1.0))
_STR_CID = {i: str(i) for i in range(256)}
_SPECIAL_FALLBACK = {50: 8, 60: 5, 70: 9, 80: 6, 90: 4, 100: 10, 110: 7}


def _sync_cache():
    global _CACHE_K, _SPECIAL_CARD, _CARD_ENTRY, _COOLED_DELTA, _TRIP_DEATH, _DEFAULT_GOAL_LEVELS, _HARD_MODS, _DRAW_WEIGHT_FACTORS
    k = K or {}
    if _CACHE_K is k:
        return k
    _CACHE_K = k
    sc = {}
    for did_s, d in (k.get('drinks') or {}).items():
        ref = d.get('AdditionalSpecialSkill')
        val = None
        if isinstance(ref, str) and 'SkillItemV2_' in ref:
            try: val = int(ref.split('SkillItemV2_')[1][:4])
            except ValueError: val = None
        try: did = int(did_s)
        except (TypeError, ValueError): did = did_s
        sc[did] = val if val is not None else _SPECIAL_FALLBACK.get(did)
    _SPECIAL_CARD = sc

    ce = {}
    cards = k.get('cards') or {}
    for cid_s, d in cards.items():
        req = d.get('RankRequiredAlcohol') or [d.get('RequiredAlcohol') or 0]
        try: cid = int(cid_s)
        except (TypeError, ValueError): cid = cid_s
        ce[cid] = dict(id=cid, icon='', level=1, req=req[0], rank_req=req,
                       req_relative=d.get('RankRequiredAlcoholMode') == 1, sealed=False, facedown=False,
                       can_select=d.get('bCanSelect', True))
    _CARD_ENTRY = ce

    _COOLED_DELTA = {}
    main_vals = (k.get('main_rule') or {}).values()
    mr = next((v for v in main_vals if 'TripDeathChance' in v), {})
    _TRIP_DEATH = (mr.get('TripDeathEndingID', 5), mr.get('TripDeathChanceAfterAchieved', 0.05), mr.get('TripDeathChance', 0.5))
    _HARD_MODS = next((v['HardModifiers'] for v in main_vals if v.get('HardModifiers')), {})

    _DRAW_WEIGHT_FACTORS = tuple(
        (cid, base, min(1, max(0.01, (cards.get(str(cid)) or {}).get('HandCountDrawDecay', 1))))
        for cid, base in ((1, 70), (2, 20), (3, 10))
    )

    gl_map = {}
    kis = k.get('key_items') or {}
    for g in (k.get('game_levels') or {}).values():
        idx = g.get('LevelIndex')
        if idx is None: continue
        ac = g.get('AdvanceCondition') or {}
        if not ac.get('bEnabled'):
            gl_map.setdefault(idx, []).append(None)
        else:
            items = []
            for item in ac.get('RequiredKeyItems') or []:
                ki = kis.get(str(item).split(' ')[0]) or {}
                items.append((ki.get('KeyItemID'), 'SkillItemV2_0009' in str(ki.get('GrantOnFamDefeatedBy'))))
            gl_map.setdefault(idx, []).append(items)
    _DEFAULT_GOAL_LEVELS = gl_map
    return k


_sync_cache()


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
    if type(v) is int: return str(v)
    v = round(v, 1)
    return str(int(v)) if v == int(v) else str(v)


def is_offset(b):
    """a per-glass intoxication change (Demon's Liver -N, Bad Buzz +N); the game names it AddAlcohol/OffsetAlcoholResult"""
    return isinstance(b.get('value'), (int, float)) and b['value'] != 0 and         ('OffsetAlcoholResult' in b['effect'] or b['effect'].endswith('AddAlcohol'))


# ---------- rules context ----------
def hard_mult(s, key):
    if not s.get('hard'): return 1
    _sync_cache()
    return _HARD_MODS.get(key, 1)


def self_destruct_pending(s, mx):
    """The glass-select script checks the current showdown limit before either drink."""
    if mx > 0 or s.get('demo'): return False
    rule = next((r for r in (K or {}).get('main_rule', {}).values() if 'SelfDestructTrick' in r), None)
    return rule is None or bool(rule['SelfDestructTrick'])


class Ctx:
    def __init__(self, s, extra_req=0):
        self.s = s
        P, F = s['player'], s['fam']
        self.P, self.F = P, F
        self.self_destruct = self_destruct_pending(s, P['max'])
        self.lives = s['lives'] if 'lives' in s else (live_progress() or {}).get('CurrentLP')
        fe = s.get('fam_effects')
        fb = F.get('buffs')
        if fe:
            eff = {c.replace('class ', '').replace('BCS_FamSkillAbility_', '').replace('GA_FamSkillEffect_', '').removesuffix('_C'): m
                   for c, m in fe}
            self.decree = 'FamDrinkReducesAlcohol' in eff
            self.last_call = 'OverkillOnlyFinish' in eff or (bool(fb) and any('OverkillOnly' in b['effect'] for b in fb))
            self.blessing = 'PlayerMaxDownUnlessStronger' in eff
            self.blessing_mag = eff.get('PlayerMaxDownUnlessStronger') or 10   # in-game text: max -10
            self.abv_mult = eff.get('MultiplyGlassAlcohol', 1) or 1
        else:
            self.decree = False
            self.last_call = bool(fb) and any('OverkillOnly' in b['effect'] for b in fb)
            self.blessing = False
            self.blessing_mag = 10
            self.abv_mult = 1
        tr = s.get('trick_restriction')
        if tr:
            self.req_mult = tr.get('RequiredAlcoholMultiplier', 1.0)
            self.req_add = (tr.get('RequiredAlcoholAddition') or 0) + extra_req
            self.req_vs_fam = tr.get('bRequirePlayerAlcoholAtLeastBartender', False)
            self.lock_first = tr.get('bLockToFirstUsedSkillItemID', False)
            tc = tr.get('TrickUseCoinCost')
            self.trick_cost = math.floor(tc * (s.get('coin_use_mult') or 1)
                                         * hard_mult(s, 'TrickUseCoinCostMultiplier')) if tc else 0
        else:
            self.req_mult = 1.0
            self.req_add = extra_req
            self.req_vs_fam = False
            self.lock_first = False
            self.trick_cost = 0
        # souls that lower card requirements (e.g. -3), from the live progress read (state.LAST_PROGRESS)
        req_soul = s.get('req_soul')
        if req_soul is None:
            pr = live_progress()
            if pr:
                req_soul = (((pr.get('CachedPassiveTotals') or {}).get('RequiredAlcoholOffset') or 0)
                            + ((pr.get('ActiveRoundTotals') or {}).get('RequiredAlcoholOffset') or 0))
            else:
                req_soul = 0
        self.req_soul = req_soul
        self.ranks = s.get('ranks') or {}
        self.gauge = s.get('rule_gauge', 0)
        self.cont = None
        self.goal = s.get('goal')            # ending route goal (routes.py), None = just win
        self.kiss_used = s.get('kiss_done', s.get('kiss_used', False))   # read from the game when available
        gs = s.get('glasses')
        if not gs:
            self._has_unopened = False
        elif len(gs) == 3:
            self._has_unopened = not (gs[0].get('opened') and gs[1].get('opened') and gs[2].get('opened'))
        else:
            self._has_unopened = any(not g.get('opened') for g in gs)   # Check needs a glass that is still closed
        pb = P.get('buffs')
        self.p_off = sum(b['value'] for b in pb if is_offset(b)) if pb else 0
        self.f_off = sum(b['value'] for b in fb if is_offset(b)) if fb else 0
        self.perm_lost = self.perm_cost = 0
        self.run = s['_forecast'] if '_forecast' in s else runmodel.for_state(s, live_progress())
        if self.run:
            self.coins = s.get('coins', 0)
            self.spent = s.get('_spent', 0)
            win = self.run.value('win', self.coins, self.spent, self.kiss_used)
            retry = self.run.value('loss', self.coins, self.spent)
            self.low = min(win, retry)
            self.scale = 600 / max(0.01, abs(win - retry))
        self.livers = ()
        self.hand_ids = ()
        self._leaf_cache = {}
        self._board_cache = {}
        self._f_needed = F['max'] + (OVERKILL_MARGIN if self.last_call else 0)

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
        return self._f_needed

    def level(self, h, cur, mx):
        """card level that plays right now: highest owned rank whose requirement you meet (0 = unusable)"""
        reqs = h.get('rank_req') or [h['req']]
        cid = h['id']
        ranks = self.ranks
        if ranks:
            r = ranks.get(_STR_CID.get(cid, str(cid)))
            if r is None: r = ranks.get(cid)
            cap = r + 1 if r is not None else max(h.get('level', 1), 1)
        else:
            cap = max(h.get('level', 1), 1)
        lvl = 0
        rel = h.get('req_relative', False)
        for r, q in enumerate(reqs[:cap]):
            need = self.need(q, mx, rel)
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
        cid = h['id']
        if cid in PASSIVE_OFFSETS: return False
        if self.lock_first and self.s.get('first_used_trick', -1) not in (-1, 0, cid): return False
        # CanUseTrick (4ded7df) rejects Check only for a nonempty board
        # with no closed glasses. Limit chooses its type before placement.
        if cid == 1 and self.s.get('glasses') and not self._has_unopened: return False
        if self.trick_cost and coins < self.trick_cost: return False
        if self.req_vs_fam and cur < self.F['cur']: return False
        base = (h.get('rank_req') or [h['req']])[0]
        need = self.need(base, mx, h.get('req_relative', False))
        return cur >= need


# ---------- Femme's pick (exact) ----------
def fam_pick(ctx, board, mine):
    """Femme's glass choice: uniform among the glasses nobody has taken. Returns [(prob, glass)].
    Game code: GA_MainGameState_SelectGlassBartender activates GA_Fam_SelectGlass, which puts every glass of
    GlassPlacementHandler.GlassesOnBoard whose SelectedBy is unset into Target Glasses and calls Array_Random on it
    (FMath::RandRange). Nothing else is read: not the ABVs, her or your intoxication, an opened glass (Check), the drink,
    the position or a rule. The ability's 'Select Algorithm' variable points at DA_Fam_SelectGrassAlgorithm
    (BCS_BartenderSelectGlassAlgorithmDataAsset::SelectGlass, 4d9d270: centre-glass / near-limit / Amaretto rules),
    but its graph never calls it. Bell of Confusion makes her pick again among the glasses still unselected.
    The logs agree: 213 picks, log-likelihood -161.8 uniform vs -165.5 for the old centre-rule model."""
    n_mine = len(mine)
    if n_mine == 0:
        avail = board
    elif n_mine == 1:
        m0 = mine[0]
        avail = [g for g in board if g is not m0]
    elif n_mine == 2:
        m0, m1 = mine
        avail = [g for g in board if g is not m0 and g is not m1]
    else:
        avail = [g for g in board if not any(g is m for m in mine)]
    n = len(avail)
    if n == 2: return [(0.5, avail[0]), (0.5, avail[1])]
    if n == 1: return [(1.0, avail[0])]
    p = 1 / n if n else 0
    return [(p, g) for g in avail]


# ---------- outcomes ----------
def resolve(ctx, mine, fams, kiss=False, my_mult=1.0, *, assigned=False):
    """mine: glasses you drink; fams: list of (prob, [glasses Femme drinks]).
    Returns list of (prob, p_cur, p_max, f_cur, won, lost).
    Per-drink effects follow the game's DrinkResultEffects (read from its code): Demon's Liver / Bad Buzz add their
    value (AddAlcohol, no clamp), Double-Fist halving truncates (MultiplyAlco), Demon's Decree turns her gain into a
    loss of at most her current intoxication (InvertAlcohol), Last Call resets a non-Overkill finish to max - 6
    (OverkillOnly). Femme drinks first. Intoxication never goes below 0."""
    if not assigned and ctx.s.get('reverse_select'):
        # TakeSelectedGlass (4dc76b0) takes a non-null selection belonging
        # to the other drinker. Selection order and the uniform pick stay put.
        return [o for p, fg in fams for o in resolve(ctx, fg, [(p, mine)], kiss, my_mult, assigned=True)]
    P, F = ctx.P, ctx.F
    p_cur, p_max = P['cur'], P['max']
    f_cur, f_max = F['cur'], F['max']
    p_off, f_off = ctx.p_off, ctx.f_off
    my = 0
    pc0 = p_cur
    if not p_off:
        if my_mult == 1.0:
            for g in mine:
                v = g['abv']
                my += v
                if not kiss:
                    pc0 += v
                    if pc0 <= 0: pc0 = 0
        else:
            for g in mine:
                v = g['abv']
                if v > 0: v = int(v * my_mult)
                my += v
                if not kiss:
                    pc0 += v
                    if pc0 <= 0: pc0 = 0
    else:
        for g in mine:
            v = g['abv']
            if not g.get('ignore_glass_effects'):
                v = (v + p_off if v + p_off > 0 else 0) if v >= 0 else v + p_off
            if my_mult != 1.0 and v > 0: v = int(v * my_mult)
            my += v
            if not kiss:
                pc0 += v
                if pc0 <= 0: pc0 = 0
    blessing = ctx.blessing
    blessing_mag = ctx.blessing_mag
    out = []
    if not ctx.decree and not ctx.last_call and not f_off:
        for prob, fg in fams:
            if prob <= 0: continue
            pc, pm, fc = pc0, p_max, f_cur
            for g in fg:
                fc += g['abv']
                if fc <= 0: fc = 0
            if kiss:
                fc += my
                if fc <= 0: fc = 0
            if blessing and fg:
                if not (pc - p_cur) > (fc - f_cur):
                    pm -= blessing_mag
                    if pm < 0: pm = 0
            lost = pc >= pm
            out.append((prob, pc, pm, fc, not lost and fc >= f_max, lost))
        return out
    fam_drink = ctx.fam_drink
    f_amount = ctx.f_amount
    for prob, fg in fams:
        if prob <= 0: continue
        pc, pm, fc = pc0, p_max, f_cur
        for g in fg:
            fc = fam_drink(fc, f_amount(g))
        if kiss: fc = fam_drink(fc, my, by_drink=False)
        # Femme's Blessing (BCS_FamSkillAbility_PlayerMaxDownUnlessStronger, read from its code): this turn's
        # intoxication change of each drinker is summed; unless yours is strictly bigger, your max drops by the
        # rule's magnitude, and you bust right away if you're now at or over it
        if blessing and fg:
            if not (pc - p_cur) > (fc - f_cur):
                pm -= blessing_mag
                if pm < 0: pm = 0
        lost = pc >= pm
        out.append((prob, pc, pm, fc, not lost and fc >= f_max, lost))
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
    _sync_cache()
    pr = prog or live_progress()
    eid, after, base = _TRIP_DEATH
    seen = bool(pr) and eid in (pr.get('AchievedEndingIDs') or ())
    return after if seen else base


def _loss_value(ctx, margin):
    # A retry costs a life. At zero LP the loss ends the run instead.
    over = margin >= OVERKILL_MARGIN
    if ctx.goal == 'lose': v = 300
    elif ctx.lives == 0: return -700
    elif ctx.goal == 'lose_overkill' and over: return 300
    else: v = -400
    return v - 300 * trip_death_chance() if over and ctx.lives != 0 else v


def _cool_progress(ctx, pc, pm, won, cards):
    v = 0 if ctx.run else 25 * ctx.perm_lost
    if not won and not ctx.cont and 3 in ctx.hand_ids and 3 not in cards:
        v += 60 * (pc >= ctx.need(2, pm, False))
    return v


def value(ctx, outs, cards=(), gain=(), livers=None):
    ev = 0.0; pw = pl = 0.0
    g = ctx.goal
    if ctx.self_destruct and ctx.run:
        return (float(ctx.run.route == 6) - ctx.low) * ctx.scale - 400, 0., 0.
    if ctx.self_destruct: return (1000 if g == 'cool_off' else -1000), 0.0, 0.0
    if livers is None: livers = ctx.livers
    f_max = ctx.F['max']
    f_needed = ctx._f_needed
    cont = ctx.cont
    leaf_cache = ctx._leaf_cache
    has9 = 9 in cards if cards else False
    has7 = 7 in cards if cards else False
    for prob, pc, pm, fc, won, lost in outs:
        if ctx.run and (won or lost):
            v = runmodel.outcome(ctx, pc, pm, fc, cards)
        elif won:
            v = 200 + (fc - f_needed)   # overkill margin is a small bonus (coins)
            if g == 'overkill' and fc - f_max < OVERKILL_MARGIN: v = 90      # a plain win doesn't advance the route
            if g == 'kiss' and not (ctx.kiss_used or has9): v = 80             # a win, but no Goddess Fragment
            if g in ('lose', 'lose_overkill'): v = -100
        elif lost and fc >= f_max:
            v = -60   # both bust in the same turn: the game calls it a draw (GA_MainGameState_BustBoth -> CS_Battle_Draw)
        elif lost:
            v = _loss_value(ctx, pc - pm)
        elif cont: v = cont(pc, pm, fc, cards, gain, ctx.perm_lost, livers if not has9 else ())   # a Kiss drops queued Livers
        else:
            lk = (pc, pm, fc, has9, has7)
            v = leaf_cache.get(lk)
            if v is None:
                v = leaf_cache[lk] = leaf(ctx, pc, pm, fc, cards)
            if ctx.run and (ctx.perm_lost or ctx.trick_cost):
                v -= runmodel.leaf_cost(ctx, len(cards))
        if g == 'cool_off' and not lost and (not won or not ctx.run): v += _cool_progress(ctx, pc, pm, won, cards)
        ev += prob * v; pw += prob * won; pl += prob * lost
    return ev, pw, pl


def _resolve_ev(ctx, mine, fams, kiss, my_mult, has9, has7, cards_t, scale=1.0, ev=0.0):
    """combined resolve + depth-1 EV without allocating outcome tuples"""
    if ctx.self_destruct: return ev + scale * value(ctx, ())[0]
    if ctx.s.get('reverse_select'):
        return ev + scale * value(ctx, resolve(ctx, mine, fams, kiss, my_mult), cards_t)[0]
    P, F = ctx.P, ctx.F
    p_cur, p_max = P['cur'], P['max']
    f_cur, f_max = F['cur'], F['max']
    p_off, f_off = ctx.p_off, ctx.f_off
    my = 0
    pc0 = p_cur
    if not p_off:
        if my_mult == 1.0:
            for g in mine:
                v = g['abv']
                my += v
                if not kiss:
                    pc0 += v
                    if pc0 <= 0: pc0 = 0
        else:
            for g in mine:
                v = g['abv']
                if v > 0: v = int(v * my_mult)
                my += v
                if not kiss:
                    pc0 += v
                    if pc0 <= 0: pc0 = 0
    else:
        for g in mine:
            v = g['abv']
            if not g.get('ignore_glass_effects'):
                v = (v + p_off if v + p_off > 0 else 0) if v >= 0 else v + p_off
            if my_mult != 1.0 and v > 0: v = int(v * my_mult)
            my += v
            if not kiss:
                pc0 += v
                if pc0 <= 0: pc0 = 0
    blessing = ctx.blessing
    blessing_mag = ctx.blessing_mag
    simple_fam = not ctx.decree and not ctx.last_call and not f_off
    if not simple_fam:
        fam_drink = ctx.fam_drink
        f_amount = ctx.f_amount
    goal = ctx.goal
    f_needed = ctx._f_needed
    leaf_cache = ctx._leaf_cache
    kiss_ok = ctx.kiss_used or has9
    use_scale = scale != 1.0
    for prob, fg in fams:
        if prob <= 0: continue
        pc, pm, fc = pc0, p_max, f_cur
        if simple_fam:
            for g in fg:
                fc += g['abv']
                if fc <= 0: fc = 0
            if kiss:
                fc += my
                if fc <= 0: fc = 0
        else:
            for g in fg:
                fc = fam_drink(fc, f_amount(g))
            if kiss: fc = fam_drink(fc, my, by_drink=False)
        if blessing and fg:
            if not (pc - p_cur) > (fc - f_cur):
                pm -= blessing_mag
                if pm < 0: pm = 0
        lost = pc >= pm
        if ctx.run and (lost or fc >= f_max):
            v = runmodel.outcome(ctx, pc, pm, fc, cards_t)
        elif not lost and fc >= f_max:
            v = 200 + (fc - f_needed)
            if goal == 'overkill' and fc - f_max < OVERKILL_MARGIN: v = 90
            if goal == 'kiss' and not kiss_ok: v = 80
            if goal in ('lose', 'lose_overkill'): v = -100
        elif lost and fc >= f_max:
            v = -60
        elif lost:
            v = _loss_value(ctx, pc - pm)
        else:
            lk = (pc, pm, fc, has9, has7)
            v = leaf_cache.get(lk)
            if v is None:
                v = leaf_cache[lk] = leaf(ctx, pc, pm, fc, cards_t)
            if ctx.run and (ctx.perm_lost or ctx.trick_cost):
                v -= runmodel.leaf_cost(ctx, len(cards_t))
        if goal == 'cool_off' and not lost and (fc < f_max or not ctx.run): v += _cool_progress(ctx, pc, pm, fc >= f_max, cards_t)
        ev += (prob * scale if use_scale else prob) * v
    return ev


def _calc_gain(mine, cards):
    if not mine or (cards and 9 in cards):
        return ()
    if len(mine) == 1:
        sc = special_card(mine[0].get('drink_id'))
        return (sc, 0) if sc else (0,)
    # DrawCard queues base then special per glass. In the observed hand the
    # first base arrives last. Use board array order, independent of screen X.
    queue = []
    for g in sorted(mine, key=lambda g: g.get('board_index', 0)):
        queue.append(0)
        sc = special_card(g.get('drink_id'))
        if sc: queue.append(sc)
    return tuple(queue[1:]) + (0,)


def _calc_score(ev, cards, ctx):
    tk = TUNE['keep']
    if ctx.cont or not tk:
        keep = 0
    else:
        keep = sum(CARD_KEEP.get(c, 0.5) for c in cards)
        if 9 in cards:
            rest = list(ctx.hand_ids)
            for c in cards:
                if c in rest: rest.remove(c)
            keep += sum(CARD_KEEP.get(c, 0.5) for c in rest)
    return ev - tk * keep - (0 if ctx.run else 0.02 * ctx.trick_cost * len(cards)) - ctx.perm_cost


def glass_abv(value):
    """DrinkCore (4da9fa5): truncate and clamp after the glass multiplier."""
    if value > 99: return 99
    if value < -99: return -99
    return value if type(value) is int or value.is_integer() else int(value)


def plain_board_score(ctx, glasses):
    """fast best plain-take score for a candidate board (hand=[] and depth=1)"""
    if ctx.self_destruct: return _calc_score(value(ctx, ())[0], (), ctx)
    if ctx.s.get('reverse_select'):
        advice = _advise(dict(ctx.s, glasses=glasses, hand=[]), depth=1)
        return advice['best'].score if advice else -1e18
    n = len(glasses)
    if n < 2: return -1e18
    if n == 3 and glasses[0].get('loc') and glasses[1].get('loc') and glasses[2].get('loc') \
            and not glasses[0].get('selected_by') and not glasses[1].get('selected_by') and not glasses[2].get('selected_by') \
            and glasses[0]['loc'][0] <= glasses[1]['loc'][0] <= glasses[2]['loc'][0]:
        g0, g1, g2 = glasses
        a0 = glass_abv(g0['alc'] * (g0['mult'] or 1))
        a1 = glass_abv(g1['alc'] * (g1['mult'] or 1))
        a2 = glass_abv(g2['alc'] * (g2['mult'] or 1))
        if not ctx.p_off and not ctx.f_off:
            if a0 <= a1:
                if a1 <= a2: bk = (a0, a1, a2)
                elif a0 <= a2: bk = (a0, a2, a1)
                else: bk = (a2, a0, a1)
            else:
                if a0 <= a2: bk = (a1, a0, a2)
                elif a1 <= a2: bk = (a1, a2, a0)
                else: bk = (a2, a1, a0)
        else:
            bk = tuple(sorted(((a0, bool(g0.get('ignore_glass_effects'))),
                               (a1, bool(g1.get('ignore_glass_effects'))),
                               (a2, bool(g2.get('ignore_glass_effects'))))))
        bc = ctx._board_cache
        cached = bc.get(bk)
        if cached is not None:
            return cached
        if not ctx.decree and not ctx.last_call and not ctx.f_off and not ctx.p_off and not ctx.blessing:
            P, F = ctx.P, ctx.F
            p_cur, p_max, f_cur, f_max = P['cur'], P['max'], F['cur'], F['max']
            f_needed = ctx._f_needed
            goal = ctx.goal
            leaf_cache = ctx._leaf_cache
            best = -1e300
            for my, fa, fb in ((a0, a1, a2), (a1, a0, a2), (a2, a0, a1)):
                pc = p_cur + my
                if pc <= 0: pc = 0
                lost = pc >= p_max
                ev = 0.0
                for f_abv in (fa, fb):
                    fc = f_cur + f_abv
                    if fc <= 0: fc = 0
                    if ctx.run and (lost or fc >= f_max):
                        v = runmodel.outcome(ctx, pc, p_max, fc, ())
                    elif not lost and fc >= f_max:
                        v = 200 + (fc - f_needed)
                        if goal == 'overkill' and fc - f_max < OVERKILL_MARGIN: v = 90
                        if goal == 'kiss' and not ctx.kiss_used: v = 80
                        if goal in ('lose', 'lose_overkill'): v = -100
                    elif lost and fc >= f_max:
                        v = -60
                    elif lost:
                        v = _loss_value(ctx, pc - p_max)
                    else:
                        lk = (pc, p_max, fc, False, False)
                        v = leaf_cache.get(lk)
                        if v is None:
                            v = leaf_cache[lk] = leaf(ctx, pc, p_max, fc, ())
                        if ctx.run and ctx.perm_lost: v -= runmodel.leaf_cost(ctx, 0)
                    if goal == 'cool_off' and not lost and (fc < f_max or not ctx.run): v += _cool_progress(ctx, pc, p_max, fc >= f_max, ())
                    ev += 0.5 * v
                if ev > best: best = ev
            res = best - ctx.perm_cost
            bc[bk] = res
            return res
        G = (dict(g0, pos=0, abv=a0), dict(g1, pos=1, abv=a1), dict(g2, pos=2, abv=a2))
        best = -1e300
        for g, fm in ((G[0], ((0.5, (G[1],)), (0.5, (G[2],)))),
                      (G[1], ((0.5, (G[0],)), (0.5, (G[2],)))),
                      (G[2], ((0.5, (G[0],)), (0.5, (G[1],))))):
            sc = _resolve_ev(ctx, (g,), fm, False, 1.0, False, False, ())
            if sc > best: best = sc
        res = best - ctx.perm_cost
        bc[bk] = res
        return res
    else:
        gl = [g for g in glasses if g.get('loc') and not g.get('selected_by')]
        if len(gl) < 2: return -1e18
        gl.sort(key=lambda g: g['loc'][0])
    G = [dict(g, pos=(0 if g['loc'][0] < -5 else 2 if g['loc'][0] > 5 else 1),
              abv=glass_abv(g['alc'] * (g['mult'] or 1))) for g in gl]
    best = -1e300
    for g in G:
        mg = (g,)
        fm = [(p, (x,)) for p, x in fam_pick(ctx, G, mg)]
        sc = _resolve_ev(ctx, mg, fm, False, 1.0, False, False, ())
        if sc > best: best = sc
    return best - ctx.perm_cost


# ---------- enumeration ----------
_CARD_EFFECT = [None, {}]   # [the knowledge dict it was read from, {(cid, level, cls): effect}]


def card_effect(cid, level, cls):
    """the card's own effect parameters at a play level (1 = rank 0) from its SkillDataMap, or {} when not dumped"""
    if _CARD_EFFECT[0] is not K: _CARD_EFFECT[:] = [K, {}]
    memo = _CARD_EFFECT[1]
    key = (cid, level, cls)
    if key in memo: return memo[key]
    d = ((K or {}).get('cards') or {}).get(str(cid)) or {}
    out = {}
    for sd in (d.get('SkillDataMap') or {}).values():
        ranks = sd.get('RankDataMap') or {}
        out = next((e for e in (ranks.get(str(level - 1)) or {}).get('SkillEffects') or []
                    if isinstance(e, dict) and cls in str(e.get('_class'))), {})
        if out: break
    memo[key] = out
    return out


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
    _sync_cache()
    if drink_id in _SPECIAL_CARD:
        return _SPECIAL_CARD[drink_id]
    return _SPECIAL_FALLBACK.get(drink_id)


class _LazyGain:
    __slots__ = ('name', 'idx', 'base_attr')
    def __init__(self, name, idx, base_attr):
        self.name, self.idx, self.base_attr = name, idx, base_attr
    def __get__(self, obj, objtype=None):
        if obj is None: return self
        base = getattr(obj, self.base_attr)
        idx = self.idx
        val = sum(o[0] * (o[idx] - base) for o in obj.outs)
        obj.__dict__[self.name] = val
        return val


class _LazyCardGain:
    def __get__(self, obj, objtype=None):
        if obj is None: return self
        val = _calc_gain(obj._mine, obj.cards)
        obj.__dict__['gain'] = val
        return val


class Line:
    f_gain = _LazyGain('f_gain', 3, '_f0')
    p_gain = _LazyGain('p_gain', 1, '_p0')
    gain = _LazyCardGain()

    def __init__(self, steps, outs, take, cards, ctx, est=False, mine=(), level=1):
        self.steps, self.take, self.cards, self.est = steps, take, cards, est
        self.self_destruct = ctx.self_destruct
        self.perm_lost = ctx.perm_lost
        # Doping (AddDrawCardByAlcoh, read from its Blueprint) queues one Demon's Liver of its level for every glass
        # in the turn's drink history: two with Double-Fist, none after Breakthrough
        livers = ctx.livers
        self.livers = tuple(lv for lv in livers for _ in mine) if livers else ()
        self.drank = len(mine)
        self.bonus_chance = 0
        # drinking a house special puts its card in your hand at the next draw (seen in every logged turn)
        # plus one random base card per glass (0 here; Check/Double-Fist/Cool Off by the game's draw weights)
        cards_t = tuple(cards) if cards else ()
        if cards and (9 in cards or 6 in cards):
            n, self.bonus_chance = bonus_checks(cards[-1], level)
            gain = _calc_gain(mine, cards) + (1,) * n
            self.gain = gain
            self.ev, self.p_win, self.p_bust = value(ctx, outs, cards_t, gain, self.livers)
        elif ctx.cont:
            gain = _calc_gain(mine, cards)
            self.gain = gain
            self.ev, self.p_win, self.p_bust = value(ctx, outs, cards_t, gain, self.livers)
        else:
            self._mine = mine
            self.ev, self.p_win, self.p_bust = value(ctx, outs, cards_t, ())
        self.outs = outs
        # Bell's successful two-glass outcome precedes the single-glass failures.
        self.fam_counts = (2 if (cards and 5 in cards) else 1,) + (1,) * (len(outs) - 1)
        self.score = _calc_score(self.ev, cards, ctx)
        self._f0 = ctx.F['cur']
        self._p0 = ctx.P['cur']


def _build_outs(rec):
    _, ctx, _, _, mine, kind, arg, _ = rec
    if kind == 0:   # plain / Bell
        return resolve(ctx, mine, arg)
    if kind == 1:   # Pukey Kiss
        return resolve(ctx, mine, arg, kiss=True)
    if kind == 2:   # Double-Fist
        fm, omh, half, cut = arg
        outs = [(o[0] * omh,) + o[1:] for o in resolve(ctx, mine, fm)]
        if half:
            outs += [(o[0] * half,) + o[1:] for o in resolve(ctx, mine, fm, my_mult=cut)]
        return outs
    # Breakthrough (kind == 3)
    outs = []
    for p, f in arg:
        outs += [(p * o[0],) + o[1:] for o in resolve(ctx, (), ((1.0, (f,)),))]
    return outs


def _build_line(rec):
    if rec[1].self_destruct: return rec[2]
    sc, ctx, take, cards, mine, kind, _, level = rec
    outs = _build_outs(rec)
    m = Line.__new__(Line)
    m.steps, m.outs, m.take, m.cards, m.est, m.score = (), outs, take, cards, False, sc
    m.self_destruct = ctx.self_destruct
    m.perm_lost = ctx.perm_lost
    m.livers = tuple(lv for lv in ctx.livers for _ in mine) if ctx.livers else ()   # one per glass, as Line
    m.drank = len(mine)
    m.bonus_chance = 0
    if kind in (1, 3):
        n, m.bonus_chance = bonus_checks(9 if kind == 1 else 6, level)
        m.gain = (1,) * n
    else:
        m._mine = mine
    m.fam_counts = (2 if (cards and 5 in cards) else 1,) + (1,) * (len(outs) - 1)
    m._f0, m._p0 = ctx.F['cur'], ctx.P['cur']
    return m


def _reverse_finishers(ctx, board, have, steps, cards, est):
    """Keep the draw, Doping count and gauge attached to each possible recipient."""
    lines = []

    def add(text, take, selected, picks, cid=None):
        used = cards + [cid] if cid else cards
        level = max(have[cid]) if cid else 1
        branches = []
        for prob, received, mult in picks:
            if not prob: continue
            outs = resolve(ctx, received, [(1., selected)], cid == 9, mult, assigned=True)
            branch = Line(steps + [text], outs, take, used, ctx, est, mine=received, level=level)
            branch.received = tuple(g['pos'] for g in received)
            branches.append((prob, branch))
        line = Line.__new__(Line)
        line.__dict__.update(branches[0][1].__dict__)
        line.branches = [b for _, b in branches]
        line.outs = [(p,) + b.outs[0][1:] for p, b in branches]
        line.fam_counts = (len(selected),) * len(branches)
        for key in ('ev', 'score', 'p_win', 'p_bust'):
            setattr(line, key, sum(p * getattr(b, key) for p, b in branches))
        lines.append(line)

    for i, g in enumerate(board):
        rem = board[:i] + board[i + 1:]
        picks = [(p, [f], 1.) for p, f in fam_pick(ctx, board, [g])]
        pos = g['pos']
        text = f"give Femme {POS[pos]} ({fmt(g['abv'])})"
        add(text, pos, [g], picks)
        if 9 in have: add('Pukey Kiss, ' + text, pos, [g], picks, 9)
        if len(rem) != 2: continue
        if 5 in have:
            fail = bell_fail(max(have[5]))
            add('Bell of Confusion, ' + text, pos, [g],
                [(1 - fail, rem, 1.)] + [(p * fail, f, m) for p, f, m in picks], 5)
        if 2 in have:
            half, cut = double_fist_halving(max(have[2]))
            add(f"Double-Fist: give Femme {POS[rem[0]['pos']]} + {POS[rem[1]['pos']]}", None, rem,
                [(1 - half, [g], 1.), (half, [g], cut)], 2)
        if 6 in have:
            add(f'Breakthrough: smash {POS[pos]}', None, [], picks, 6)
    return lines


def finishers(ctx, G, have, pre_steps, pre_cards, est=False, best_box=None):
    """all ways to end the turn from board G; have = {card_id: [levels]} still playable"""
    if ctx.self_destruct:
        steps = list(pre_steps) or ['Wait for glass selection']
        steps[-1] += ' (max 0 ends the run before drinking)'
        out = (1.0, ctx.P['cur'], ctx.P['max'], ctx.F['cur'], False, False)
        line = Line(steps, [out], None, pre_cards, ctx, est)
        if best_box is None: return [line]
        old = best_box[0]
        if old is None or line.score > old[0] or (line.score == old[0] and len(pre_cards) < len(old[3])):
            best_box[0] = (line.score, ctx, line, pre_cards)
        return
    if ctx.s.get('reverse_select'):
        return _reverse_finishers(ctx, G, have, pre_steps, pre_cards, est)
    nG = len(G)
    has9 = 9 in have
    lvl9 = max(have[9]) if has9 else 0
    has5 = 5 in have
    if has5:
        fail5 = bell_fail(max(have[5]))
        omf5 = 1 - fail5
    simple = nG == 3   # Femme's pick is uniform: a coin flip between the two glasses left

    if best_box is not None:
        tk = TUNE['keep']
        tc = 0 if ctx.run else ctx.trick_cost
        perm_pen = ctx.perm_cost
        pre_t = tuple(pre_cards) if pre_cards else ()
        tc_pre = 0.02 * tc * len(pre_cards)
        tc_plus1 = 0.02 * tc * (len(pre_cards) + 1)
        cur_best = best_box[0]
        best_sc = cur_best[0] if cur_best is not None else -1e300
        has9_pre = 9 in pre_t if pre_t else False
        has7_pre = 7 in pre_t if pre_t else False
        eq01 = eq12 = False
        if simple:
            no_off = not ctx.p_off and not ctx.f_off
            g0, g1, g2 = G
            eq01 = g0['abv'] == g1['abv'] and (no_off or g0.get('ignore_glass_effects') == g1.get('ignore_glass_effects'))
            eq12 = g1['abv'] == g2['abv'] and (no_off or g1.get('ignore_glass_effects') == g2.get('ignore_glass_effects'))

        for i, g in enumerate(G):
            if (i == 1 and eq01) or (i == 2 and eq12): continue
            if simple:
                rem = (g1, g2) if i == 0 else ((g0, g2) if i == 1 else (g0, g1))
                fm = ((0.5, (rem[0],)), (0.5, (rem[1],)))
            else:
                rem = G[:i] + G[i + 1:]
                fm = [(p, (x,)) for p, x in fam_pick(ctx, G, (g,))]
            mg = (g,)
            ev = _resolve_ev(ctx, mg, fm, False, 1.0, has9_pre, has7_pre, pre_t)
            sc = ((ev - tc_pre) - perm_pen) if not tk else _calc_score(ev, pre_cards, ctx)
            if cur_best is None or sc > best_sc or (sc == best_sc and ctx.goal == 'cool_off' and len(pre_cards) < len(cur_best[3])):
                best_sc = sc; cur_best = (sc, ctx, g['pos'], pre_cards, mg, 0, fm, 1)
            if has9:
                ev9 = _resolve_ev(ctx, mg, fm, True, 1.0, True, has7_pre, pre_t + (9,))
                sc9 = ((ev9 - tc_plus1) - perm_pen) if not tk else _calc_score(ev9, pre_cards + [9], ctx)
                if sc9 > best_sc or (sc9 == best_sc and ctx.goal == 'cool_off' and len(pre_cards) + 1 < len(cur_best[3])):
                    best_sc = sc9; cur_best = (sc9, ctx, g['pos'], pre_cards + [9], mg, 1, fm, lvl9)
            if has5 and len(rem) >= 2:
                fams = [(omf5, rem)] + [(fail5 * p, x) for p, x in fm]
                ev5 = _resolve_ev(ctx, mg, fams, False, 1.0, has9_pre, has7_pre, pre_t + (5,))
                sc5 = ((ev5 - tc_plus1) - perm_pen) if not tk else _calc_score(ev5, pre_cards + [5], ctx)
                if sc5 > best_sc or (sc5 == best_sc and ctx.goal == 'cool_off' and len(pre_cards) + 1 < len(cur_best[3])):
                    best_sc = sc5; cur_best = (sc5, ctx, g['pos'], pre_cards + [5], mg, 0, fams, 1)
        if 2 in have and nG >= 3:
            half, cut = double_fist_halving(max(have[2]))
            omh = 1 - half
            c2_t = pre_t + (2,)
            pairs = ((0, 1), (0, 2), (1, 2)) if nG == 3 else itertools.combinations(range(nG), 2)
            for a, b in pairs:
                if (a == 0 and b == 2 and eq12) or (a == 1 and b == 2 and eq01): continue
                mine = (G[a], G[b])
                if simple:
                    fm = ((1.0, (G[3 - a - b],)),)
                else:
                    fm = [(p, (x,)) for p, x in fam_pick(ctx, G, mine)]
                ev2 = _resolve_ev(ctx, mine, fm, False, 1.0, has9_pre, has7_pre, c2_t, omh)
                if half:
                    ev2 = _resolve_ev(ctx, mine, fm, False, cut, has9_pre, has7_pre, c2_t, half, ev2)
                sc2 = ((ev2 - tc_plus1) - perm_pen) if not tk else _calc_score(ev2, pre_cards + [2], ctx)
                if sc2 > best_sc or (sc2 == best_sc and ctx.goal == 'cool_off' and len(pre_cards) + 1 < len(cur_best[3])):
                    best_sc = sc2; cur_best = (sc2, ctx, None, pre_cards + [2], mine, 2, (fm, omh, half, cut), 1)
        if 6 in have and nG >= 3:
            lvl6 = max(have[6])
            c6_t = pre_t + (6,)
            for i, g in enumerate(G):
                if (i == 1 and eq01) or (i == 2 and eq12): continue
                rem = (g1, g2) if (simple and i == 0) else ((g0, g2) if (simple and i == 1) else ((g0, g1) if simple else G[:i] + G[i + 1:]))
                fp = ((0.5, rem[0]), (0.5, rem[1])) if simple else fam_pick(ctx, rem, ())
                ev6 = 0.0
                for p, f in fp:
                    ev6 = _resolve_ev(ctx, (), ((1.0, (f,)),), False, 1.0, has9_pre, has7_pre, c6_t, p, ev6)
                sc6 = ((ev6 - tc_plus1) - perm_pen) if not tk else _calc_score(ev6, pre_cards + [6], ctx)
                if sc6 > best_sc or (sc6 == best_sc and ctx.goal == 'cool_off' and len(pre_cards) + 1 < len(cur_best[3])):
                    best_sc = sc6; cur_best = (sc6, ctx, None, pre_cards + [6], (), 3, fp, lvl6)
        best_box[0] = cur_best
        return None

    lines = []
    append = lines.append
    for i, g in enumerate(G):
        rem = G[:i] + G[i + 1:]
        mg = [g]
        if simple:
            fm = ((0.5, (rem[0],)), (0.5, (rem[1],)))
        else:
            fm = [(p, [x]) for p, x in fam_pick(ctx, G, mg)]
        append(Line(pre_steps + [f"take {POS[g['pos']]} ({fmt(g['abv'])})"],
                    resolve(ctx, mg, fm), g['pos'], pre_cards, ctx, est, mine=mg))
        if has9:
            append(Line(pre_steps + [f"Pukey Kiss, take {POS[g['pos']]} ({fmt(g['abv'])}) - it goes to Femme"],
                        resolve(ctx, mg, fm, kiss=True), g['pos'], pre_cards + [9], ctx, est, mine=mg, level=lvl9))
        if has5 and len(rem) >= 2:
            fams = [(omf5, rem)] + [(fail5 * p, x) for p, x in fm]
            append(Line(pre_steps + [f"Bell of Confusion, take {POS[g['pos']]} ({fmt(g['abv'])})"
                                     + (f" ({fail5:.0%} fail)" if fail5 else '')],
                        resolve(ctx, mg, fams), g['pos'], pre_cards + [5], ctx, est, mine=mg))
    if 2 in have and nG >= 3:
        half, cut = double_fist_halving(max(have[2]))
        omh = 1 - half
        for a, b in itertools.combinations(range(nG), 2):
            mine = [G[a], G[b]]
            if simple:
                fm = ((1.0, (G[3 - a - b],)),)
            else:
                fm = [(p, [x]) for p, x in fam_pick(ctx, G, mine)]
            outs = [(o[0] * omh,) + o[1:] for o in resolve(ctx, mine, fm)]
            if half:
                outs += [(o[0] * half,) + o[1:] for o in resolve(ctx, mine, fm, my_mult=cut)]
            append(Line(pre_steps + [f"Double-Fist: drink {POS[G[a]['pos']]} + {POS[G[b]['pos']]} "
                                     f"({fmt(G[a]['abv'] + G[b]['abv'])}), Femme gets the other"],
                        outs, None, pre_cards + [2], ctx, est, mine=mine))
    if 6 in have and nG >= 3:
        lvl6 = max(have[6])
        for i, g in enumerate(G):
            rem = G[:i] + G[i + 1:]
            # No player glass or base draw. Higher levels can still grant bonus Checks.
            outs = []
            fp = ((0.5, rem[0]), (0.5, rem[1])) if simple else fam_pick(ctx, rem, [])
            for p, f in fp:
                outs += [(p * o[0],) + o[1:] for o in resolve(ctx, [], [(1.0, [f])])]
            append(Line(pre_steps + [f"Breakthrough: smash {POS[g['pos']]} ({fmt(g['abv'])})"],
                        outs, None, pre_cards + [6], ctx, est, level=lvl6))
    return lines


_MTIMES = {}
_MISSING = object()
PLANNER_MODULES = ('modes', 'routes', 'runmodel', 'sim', 'game', 'search', 'playouts', 'mcts', 'endgame')


def _fresh(names):
    """the overlay only hot-reloads the modules it knew at start; reload planner modules when their file changes
    (including playouts.py and endgame.py) and recycle the playouts worker pool so workers import the new code"""
    import importlib, os
    d = os.path.dirname(os.path.abspath(__file__))
    changed = []
    for m in names:
        path = os.path.join(d, m + '.py')
        try: t = os.path.getmtime(path)
        except OSError: t = None
        prev = _MTIMES.get(m, _MISSING)
        if prev is not _MISSING and prev != t:
            changed.append((m, t))
        _MTIMES[m] = t
    if not changed:
        return False
    pl = sys.modules.get('playouts')
    if pl is not None and hasattr(pl, 'shutdown'):
        try: pl.shutdown(wait=False)
        except Exception: pass
    for m, t in changed:
        if t is None:
            sys.modules.pop(m, None)
        elif m in sys.modules:
            importlib.reload(sys.modules[m])
    pl = sys.modules.get('playouts')
    if pl is not None and hasattr(pl, 'warmup'):
        try: pl.warmup()
        except Exception: pass
    return True


def default_goal(s):
    """what the showdown is for when no ending route is picked. Level 3 needs the Goddess Fragment to advance
    (DA_GameLevel_03.AdvanceCondition), and the game grants it when Femme is defeated BY Pukey Kiss
    (DA_KeyItem_GoddessFragment.GrantOnFamDefeatedBy = Pukey Kiss): any win in a showdown where a Pukey Kiss
    took effect (KeyItemSpitOnWin checks the showdown's used-card list; a retry clears it)."""
    pr = live_progress()
    owned_raw = pr.get('OwnedKeyItemIDs') if pr else None
    goal = s.get('goal')
    if goal == 'kiss' and owned_raw and 'KEY_GODDESS_FRAGMENT' in owned_raw:
        return None   # the route's Pukey Kiss win is done once you hold the Goddess Fragment
    if goal == 'lose_overkill' and s.get('lives', (pr or {}).get('CurrentLP')) == 0: return None
    if goal == 'overkill' and s.get('game_level') and s['game_level'] not in (3, 4): return None
    if goal: return goal
    _sync_cache()
    lvl = (pr.get('CurrentGameLevel') if pr else None) or s.get('game_level')
    entries = _DEFAULT_GOAL_LEVELS.get(lvl)
    if not entries: return None
    owned = set(owned_raw) if owned_raw else ()
    for items in entries:
        if items is None: return None
        for ki_id, is_kiss in items:
            if ki_id in owned: continue
            if is_kiss: return 'kiss'
    return None


GOAL_TEXT = {'kiss': 'Goal: win a showdown in which you play Pukey Kiss (any turn) - Goddess Fragment, Level 3 needs it',
             'cool_off': 'Goal: use Cool Off to reach max 0 before drinking',
             'lose': 'Goal: lose until LP is 0, then lose again',
             'lose_overkill': 'Goal: lose by 10+ over your max with LP remaining',
             'overkill': 'Goal: win by 10+ over her max'}


PLAYOUTS = True   # judge the top moves by whole simulated showdowns (search.py)


def advise(s, cool_off_used=0, extra_req=0, depth=2, fast=False, a=None):
    """the turn's best line. depth 2 (the live advice) re-ranks the top lines by playing whole showdowns forward"""
    g = default_goal(s)
    if g != s.get('goal'): s = dict(s, goal=g)
    if s.get('board_settled') is False: return None   # glasses still being shuffled: positions not final yet
    if depth >= 2 and PLAYOUTS and not extra_req:
        try:
            _fresh(PLANNER_MODULES)
            import search
            prog = live_progress() or {}
            a, res = search.best_move(s, prog, cool_off_used=cool_off_used, a=a)
            if a: return a
        except Exception:
            import traceback; traceback.print_exc()
    return a or _advise(s, cool_off_used, extra_req, depth, fast=fast)


def _advise(s, cool_off_used=0, extra_req=0, depth=2, fast=False):
    if fast and (s.get('reverse_select') or any(h.get('id') == 10 for h in s['hand'])):
        fast = False
    ctx = Ctx(s, extra_req)
    raw_glasses = s['glasses']
    if len(raw_glasses) == 3 and raw_glasses[0].get('loc') and raw_glasses[1].get('loc') and raw_glasses[2].get('loc') \
            and not raw_glasses[0].get('selected_by') and not raw_glasses[1].get('selected_by') and not raw_glasses[2].get('selected_by') \
            and raw_glasses[0]['loc'][0] <= raw_glasses[1]['loc'][0] <= raw_glasses[2]['loc'][0]:
        gl = raw_glasses
    else:
        gl = [g for g in raw_glasses if g.get('loc') and not g.get('selected_by')]
        if len(gl) < 2: return None
        gl.sort(key=lambda g: g['loc'][0])
    G = [dict(g, pos=(0 if g['loc'][0] < -5 else 2 if g['loc'][0] > 5 else 1),
              abv=glass_abv(g['alc'] * (g['mult'] or 1))) for g in gl]
    if gl is not raw_glasses:
        for g, source in zip(G, gl):
            g['board_index'] = raw_glasses.index(source)
    raw_hand = s['hand']
    fast1 = fast and depth == 1
    if fast1 and not raw_hand:
        box = [None]
        finishers(ctx, G, {}, (), [], best_box=box)
        return dict(best=_build_line(box[0]))
    coins = s.get('coins', 0)
    hand = []
    for h in raw_hand:
        cid = h['id'] or card_id(h)
        hand.append(h if h['id'] == cid else dict(h, id=cid))
    ctx.hand_ids = [h['id'] for h in hand]
    hand_ids = ctx.hand_ids
    tc = ctx.trick_cost
    req_vs_fam = ctx.req_vs_fam
    f_cur = ctx.F['cur']
    lock_first = ctx.lock_first
    first_used = s.get('first_used_trick', -1) if lock_first else -1
    has_unopened = ctx._has_unopened
    static_ok = [
        not (h['sealed'] or h['facedown'] or h.get('can_select') is False
             or h['id'] in PASSIVE_OFFSETS
             or (lock_first and first_used not in (-1, 0, h['id']))
             or (h['id'] == 1 and not has_unopened))
        for h in hand
    ]

    lvl_cache = {}

    def get_lvls(c, pcur, pmax):
        lvls = lvl_cache.get((pcur, pmax))
        if lvls is None:
            level = c.level
            need = c.need
            lvls = []
            for ok_s, h in zip(static_ok, hand):
                if not ok_s:
                    lvls.append(0)
                else:
                    base = (h.get('rank_req') or [h['req']])[0]
                    lvls.append(level(h, pcur, pmax) if pcur >= need(base, pmax, h.get('req_relative', False)) else 0)
            lvl_cache[(pcur, pmax)] = lvls
        return lvls

    pcur0, pmax0 = ctx.P['cur'], ctx.P['max']
    if (tc and coins < tc) or (req_vs_fam and pcur0 < f_cur):
        have = {}
    else:
        have = {}
        for idx, lvl in enumerate(get_lvls(ctx, pcur0, pmax0)):
            if not lvl: continue
            cid = hand_ids[idx]
            lst = have.get(cid)
            if lst is None: have[cid] = [lvl]
            else: lst.append(lvl)
    if ctx.self_destruct: have = {}
    if depth > 1:
        ctx.cont = _continuation(s, ctx, hand, coins, cool_off_used)

    # one or two "setup" cards before the finisher
    def setups(G, hv):
        nG = len(G)
        if 4 in hv:
            k = blessing_mult(max(hv[4]))
            for i in range(nG):
                G2 = list(G)
                gi = G[i]
                G2[i] = dict(gi, abv=glass_abv(gi['abv'] * k))
                txt = '' if fast1 else f"Demon's Blessing on {POS[gi['pos']]} (x{k} -> {fmt(G2[i]['abv'])})"
                yield txt, G2, 4
        if 8 in hv:
            am = ctx.abv_mult
            w_val = -3 * am
            h_val = 9 * am
            # the face is yours to choose: it is the one showing when you press (state.coin_face)
            for i in range(nG):
                gi = G[i]
                pos_name = None if fast1 else POS[gi['pos']]
                G2w = list(G)
                G2w[i] = dict(gi, abv=w_val, alc=w_val, drink_id=30, ignore_glass_effects=True)
                yield ('' if fast1 else f"Heaven or Hell on {pos_name} -> Water (press on Water)"), G2w, 8
                G2h = list(G)
                G2h[i] = dict(gi, abv=h_val, alc=h_val, drink_id=40, ignore_glass_effects=False)
                yield ('' if fast1 else f"Heaven or Hell on {pos_name} -> Hellspirytus (press on Hellspirytus)"), G2h, 8
        if 3 in hv:
            yield ('' if fast1 else 'Cool Off'), G, 3
        if 7 in hv:   # a Liver for each glass you drink this turn, whatever you drank before
            txt = '' if fast1 else (f"Doping (a Demon's Liver -{max(hv[7])} per glass you drink now: "
                                    f"your glasses -{max(hv[7])} for 2 turns)")
            yield txt, G, 7
        # Check is no setup: it only reveals a glass (the overlay shows every value) and Femme's pick ignores it

    after_cache = {}

    def after(c, cid, hv):
        if cid == 3:
            lvl = max(hv[3])
            ck = (id(c), 3, lvl)
            res = after_cache.get(ck)
            if res is None:
                res = after_cache[ck] = _cooled(c, (lvl,))
            return res
        if cid == 7:
            lvl = max(hv[7])
            ck = (id(c), 7, lvl)
            res = after_cache.get(ck)
            if res is None:
                res = Ctx.__new__(Ctx); res.__dict__.update(c.__dict__); res.livers = c.livers + (lvl,)
                after_cache[ck] = res
            return res
        return c

    np_cache = {}

    def now_playable(c, used):
        if c.self_destruct: return {}
        # cards are checked against your intoxication at the moment you play them (Cool Off lowers it)
        pcur, pmax = c.P['cur'], c.P['max']
        u_key = used if (lock_first or len(used) == 1 or used[0] <= used[1]) else (used[1], used[0])
        key = (pcur, pmax, u_key)
        res = np_cache.get(key)
        if res is not None: return res
        rem_coins = coins - tc * len(used)
        if (tc and rem_coins < tc) or (req_vs_fam and pcur < f_cur):
            res = np_cache[key] = {}
            return res
        lvls = lvl_cache.get((pcur, pmax))
        if lvls is None: lvls = get_lvls(c, pcur, pmax)
        skip0 = skip1 = -1
        u0 = used[0]
        for idx, cid in enumerate(hand_ids):
            if cid == u0:
                skip0 = idx; break
        if len(used) > 1:
            u1 = used[1]
            for idx, cid in enumerate(hand_ids):
                if idx != skip0 and cid == u1:
                    skip1 = idx; break
        hv = {}
        for idx, lvl in enumerate(lvls):
            if idx == skip0 or idx == skip1 or not lvl: continue
            cid = hand_ids[idx]
            if lock_first and cid != u0: continue
            lst = hv.get(cid)
            if lst is None: hv[cid] = [lvl]
            else: lst.append(lvl)
        np_cache[key] = hv
        return hv

    if fast1:
        best_box = [None]
        finishers(ctx, G, have, (), [], best_box=best_box)
        seen2 = set()
        for _, G2, cid in setups(G, have):
            c1 = after(ctx, cid, have)
            hv1 = now_playable(c1, (cid,))
            finishers(c1, G2, hv1, (), [cid], best_box=best_box)
            for _, G3, cid2 in setups(G2, hv1):
                c2 = after(c1, cid2, hv1)
                hv2 = now_playable(c2, (cid, cid2))
                c_pair = (cid, cid2) if (not lock_first and cid <= cid2) else (cid2, cid) if not lock_first else (cid, cid2)
                if len(G3) == 3:
                    ga, gb, gc = G3
                    g3_sig = (ga['abv'], ga['alc'], ga.get('drink_id'), ga.get('ignore_glass_effects', False),
                              gb['abv'], gb['alc'], gb.get('drink_id'), gb.get('ignore_glass_effects', False),
                              gc['abv'], gc['alc'], gc.get('drink_id'), gc.get('ignore_glass_effects', False))
                else:
                    g3_sig = tuple((g['abv'], g['alc'], g.get('drink_id'), g.get('ignore_glass_effects', False)) for g in G3)
                hv_sig = (max(hv2[9]) if 9 in hv2 else 0, max(hv2[5]) if 5 in hv2 else 0,
                          max(hv2[2]) if 2 in hv2 else 0, max(hv2[6]) if 6 in hv2 else 0)
                k2 = (c2.P['cur'], c2.P['max'], c2.perm_lost, c2.livers, g3_sig, hv_sig, c_pair)
                if k2 in seen2: continue
                seen2.add(k2)
                finishers(c2, G3, hv2, (), [cid, cid2], best_box=best_box)
        return dict(best=_build_line(best_box[0]))

    lines = finishers(ctx, G, have, [], [])
    if 10 in have:
        # The hand is unknown until activation. Offer a reset followed by a
        # plain take, then re-plan from the newly observed hand.
        resets = finishers(ctx, G, {}, ['Resetting Shot (recheck the new hand)'], [10])
        level = max(have[10])
        chance = card_effect(10, level, 'AddDrawCard').get('RandomPercent', (0, 25, 50, 100)[level - 1]) / 100
        for line in resets:
            for branch in getattr(line, 'branches', [line]):
                branch.reset_check = chance
        lines.extend(resets)
    for txt, G2, cid in setups(G, have):
        c1 = after(ctx, cid, have)
        hv1 = now_playable(c1, (cid,))
        lines += finishers(c1, G2, hv1, [txt], [cid])
        for txt2, G3, cid2 in setups(G2, hv1):
            c2 = after(c1, cid2, hv1)
            hv2 = now_playable(c2, (cid, cid2))
            lines += finishers(c2, G3, hv2, [txt, txt2], [cid, cid2])
    if ctx.goal == 'cool_off': lines.sort(key=lambda l: len(l.cards))
    lines.sort(key=lambda l: -l.score)
    best = lines[0]
    return dict(best=best, alts=lines[1:4], all=lines, notes=move_notes(ctx, best), ctx=ctx, glasses=G, n_lines=len(lines))


def move_notes(ctx, best):
    notes = []
    if best.p_bust > 0.001: notes.append(f"! {best.p_bust:.0%} chance you bust")
    if best.p_win > 0.001: notes.append(f"{best.p_win:.0%} chance this finishes her")
    if ctx.trick_cost and best.cards: notes.append(f"costs {fmt(ctx.trick_cost * len(best.cards))} coins (Trick Tax)")
    if ctx.last_call: notes.append(f"Last Call: she must reach {ctx.fam_needed()}")
    return notes


def playable(ctx, hand, cur, mx, coins):
    have = {}
    if (ctx.trick_cost and coins < ctx.trick_cost) or (ctx.req_vs_fam and cur < ctx.F['cur']):
        return have
    usable = ctx.usable
    level = ctx.level
    for h in hand:
        if not usable(h, cur, mx, coins): continue
        lvl = level(h, cur, mx)
        if lvl:
            cid = h['id']
            lst = have.get(cid)
            if lst is None: have[cid] = [lvl]
            else: lst.append(lvl)
    return have


def next_boards(s, ctx):
    """distribution of next turn's boards: [(weight, [abv, abv, abv])] from the deck patterns and unlocked drinks"""
    k = K or {}
    pats = next((v['DrinkDeckPatterns'] for v in (k.get('main_rule') or {}).values() if v.get('DrinkDeckPatterns')), None)         or [{'StrongDrinkCount': 1, 'WeakDrinkCount': 2, 'Weight': 45}, {'StrongDrinkCount': 2, 'WeakDrinkCount': 1, 'Weight': 45},
            {'StrongDrinkCount': 0, 'WeakDrinkCount': 3, 'Weight': 5}, {'StrongDrinkCount': 3, 'WeakDrinkCount': 0, 'Weight': 5}]
    import sim
    prog = live_progress() or {}
    if k.get('drinks') and (prog.get('UnlockedDrinks') or sim.drink_modifier(s)):
        import planner
        # The depth-two leaf only uses ABV. Combine equivalent boards before scoring.
        odds = {}
        for p, board in planner.board_odds(s, prog, k, ctx.abv_mult):
            key = tuple(sorted((g['alc'] for g in board), reverse=True))
            odds[key] = odds.get(key, 0) + p
        return [(p, list(key)) for key, p in odds.items()]
    weak, strong = 1, 5
    if any('Armageddon' in a for a, _ in s.get('fam_effects', [])): weak, strong = -3, 9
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
    if fresh.s is not s:
        hand = [dict(h, sealed=f.get('sealed', False)) for h, f in zip(hand, fresh.s['hand'])]
    boards = next_boards(fresh.s, fresh)
    memo = {}

    def cont(pc, pm, fc, used, gain=(), lost_max=0, livers=()):
        # the order the cards were played in does not matter to the next turn (only which ones are gone)
        key = (pc, pm, fc, used if len(used) < 2 else tuple(sorted(used)), gain, livers, lost_max)
        if key in memo: return memo[key]
        left = list(hand)
        if 9 in used: left = []
        for c in used:
            for i, h in enumerate(left):
                if h['id'] == c: del left[i]; break
        left += [e for e in (card_entry(c) for c in gain if c) if e]
        tot = sum(p * _value_next(pc, pm, fc, used, left + extra, livers, lost_max) for p, extra in base_draws(left, gain.count(0)))
        tot *= 0.97   # a win now beats the same win next turn
        memo[key] = tot
        return tot

    def _value_next(pc, pm, fc, used, left, livers, lost_max):
        c2 = Ctx.__new__(Ctx); c2.__dict__.update(fresh.__dict__)
        c2.P = dict(ctx0.P, cur=pc, max=pm); c2.F = dict(ctx0.F, cur=fc)
        c2.kiss_used = ctx0.kiss_used or 9 in used
        c2.cont, c2.hand_ids = None, [h['id'] for h in left]
        if c2.run:
            c2.perm_lost = lost_max
            c2.coins -= ctx0.trick_cost * len(used)
        c2.p_off -= sum(livers)
        have = playable(c2, left, pc, pm, coins - ctx0.trick_cost * len(used))
        # only the best score of each board is needed: finishers' best_box path scores the lines without building them
        if 3 in have:
            cool = _cooled(c2, have[3])
            remaining = playable(cool, left, cool.P['cur'], cool.P['max'], coins - ctx0.trick_cost * len(used))
        if 4 in have:
            k = blessing_mult(max(have[4]))
            have4 = {a: b for a, b in have.items() if a != 4}
        tot = 0.0
        for w, vals in boards:
            G = [dict(alc=v, abv=glass_abv(v), pos=i, drink_id=0, placed_by=None,
                      ignore_glass_effects=v < 0) for i, v in enumerate(vals)]
            box = [None]
            finishers(c2, G, have, (), [], best_box=box)
            if 3 in have:
                finishers(cool, G, remaining, (), [3], best_box=box)
            if 4 in have:
                for i in range(3):
                    G2 = [dict(g, abv=glass_abv(g['abv'] * k)) if j == i else g for j, g in enumerate(G)]
                    finishers(c2, G2, have4, (), [4], best_box=box)
            tot += w * box[0][0]
        return tot
    return cont


def draw_weights(hand):
    """Check / Double-Fist / Cool Off weights of one random draw (BCS_DrinkDataAsset::GetAdditionalSkillRandom 4dc3790,
    weight 4dd0200): each entry of the drink's AdditionalSkills (every drink: 70/20/10; RandomDrawRate is unused) weighs
    W, times clamp(HandCountDrawDecay, 0.01, 1) ** n when the decay is below 1, where n = copies of that card in the
    hand as it was before this draw phase (the cards of a draw phase join the hand only after all its draws).
    Decays: Check 1.0, Double-Fist 0.7, Cool Off 0.7. Pick: the first entry whose running total exceeds FRand x total."""
    _sync_cache()
    weights = []
    for cid, base, factor in _DRAW_WEIGHT_FACTORS:
        if factor == 1:
            weights.append(base)
        else:
            n = sum(1 for h in hand if h and h['id'] == cid)
            weights.append(base * factor ** n)
    return weights


def base_draws(hand, n):
    """[(prob, [card entries])] for n random base draws (one per glass you drank), all with the same weights
    (draw_weights of the hand before the draw phase). A Check is worth nothing with the overlay, so only Double-Fist /
    Cool Off draws are branched."""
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
    _sync_cache()
    e = _CARD_ENTRY.get(cid)
    return e.copy() if e is not None else None


def _cooled(ctx, levels):
    lvl = max(levels)
    k = _sync_cache()
    delta = _COOLED_DELTA.get(lvl)
    if delta is None:
        cards = (k.get('cards') or {}).get('3', {})
        try:
            effs = cards['SkillDataMap']['1']['RankDataMap'][str(lvl - 1)]['SkillEffects']
            d_cur = next(e['Value'] for e in effs if 'AddAlcoholToPlayer' in e['_class'])
            d_max = next(e['Value'] for e in effs if 'AddAlcoholMax' in e['_class'])
        except (KeyError, StopIteration, TypeError):
            d_cur, d_max = (-10, -1) if lvl >= 4 else (-8, -4 + lvl)
        delta = _COOLED_DELTA[lvl] = (d_cur, d_max)
    d_cur, d_max = delta
    c = Ctx.__new__(Ctx); c.__dict__.update(ctx.__dict__)
    c.P = dict(ctx.P, cur=max(0, ctx.P['cur'] + d_cur), max=max(0, ctx.P['max'] + d_max))
    c.self_destruct = self_destruct_pending(c.s, c.P['max'])
    c.perm_lost = ctx.perm_lost - d_max
    if ctx.run:
        c.perm_cost = 0
        return c
    c.perm_cost = 0 if ctx.goal == 'cool_off' else PERM_MAX_COST * c.perm_lost
    return c


def outcome_line(line, index):
    """Per-pick draw effects can differ under reverse selection."""
    return line.branches[index] if hasattr(line, 'branches') else line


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
