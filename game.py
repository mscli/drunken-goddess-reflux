"""Whole-showdown simulator: plays a showdown from any live snapshot to its end (win, loss or draw), with the
game's own rules - Femme's pick, card effects, the next boards, the cards you draw after each glass, the hand
limit, Femme's rule every third turn and the permanent max cost of Cool Off.

The planner (planner.best_move) uses it to judge a move by how often whole showdowns are won after it, instead
of by a two-turn score."""
import bisect, math, random
import planner, sim
import advisor, knowledge, modes

GAUGE_MAX = 3          # DA_MainGameRule.FamRuleGaugeMax: Femme adds a rule for one turn every third turn
DISCARD_COINS = 20     # DA_MainGameRule.HandDiscardCoinPerCard
MAX_TURNS = 40
DRAW_RESTARTS = 2   # a draw restarts the showdown (played on in playouts); after this many the draw is scored as is
CHANGE_COINS = 30   # each Change after the free ones costs 30 more (GetRerollCost)
# Paid Changes per turn and the coins kept back for rule swaps. Tuned against the run forecast (coins priced by
# runmodel): 6000 paired showdowns from randomized story progress, PAID_CHANGES 2-4 x COIN_RESERVE 0-300, no
# variant differed from 3 / 300 by more than 0.0015 run probability (all |z| < 1.3), so these stay.
PAID_CHANGES = 3
COIN_RESERVE = 300
BAR_SAMPLES = 0      # exact stopping bars over self.boards need 0 pilot new_board() draws (playouts._Game uses this)


_K_REF = None
_SPECIAL_DRINKS = frozenset()
_GAME_LEVELS = {}
_RULE_ABILITIES = {}
_RULE_SOURCES = {}
_BOARDS_CUM_CACHE = {}
_BOARD_GROUPS_CACHE = {}
_BOARD_ODDS_CACHE = {}
_PAIR_CACHE = {}
_MAIN_RULE = {}


def _k():
    return advisor.K or knowledge.load()


def _k_cache(k=None):
    global _K_REF, _SPECIAL_DRINKS, _GAME_LEVELS, _RULE_ABILITIES
    if k is None: k = _k()
    if k is not _K_REF:
        _K_REF = k
        _SPECIAL_DRINKS = frozenset(
            f"DA_Drink_{x.get('DrinkID', 0):04d}"
            for x in (k.get('drinks') or {}).values() if x.get('bIsSpecial')
        ) or frozenset(f'DA_Drink_{i:04d}' for i in range(50, 121, 10))
        _GAME_LEVELS = {g.get('LevelIndex'): g for g in (k.get('game_levels') or {}).values() if 'LevelIndex' in g}
        _RULE_ABILITIES = {}
        _MAIN_RULE.clear()
        for v in (k.get('main_rule') or {}).values():
            if isinstance(v, dict): _MAIN_RULE.update(v)
        _BOARD_ODDS_CACHE.clear()
        _PAIR_CACHE.clear()
    return k


def _abv_mult(s):
    fe = s.get('fam_effects')
    if not fe: return 1
    m = 1
    for c, v in fe:
        name = c.replace('class ', '').replace('BCS_FamSkillAbility_', '').replace('GA_FamSkillEffect_', '').removesuffix('_C')
        if name == 'MultiplyGlassAlcohol': m = v or 1
    return m


def _boards_cum(boards):
    entry = _BOARDS_CUM_CACHE.get(id(boards))
    if entry is not None and entry[0] is boards:
        return entry[1]
    acc = 0.0
    cum = []
    for p, _ in boards:
        acc += p
        cum.append(acc)
    if len(_BOARDS_CUM_CACHE) > 64: _BOARDS_CUM_CACHE.clear()
    _BOARDS_CUM_CACHE[id(boards)] = (boards, cum)
    return cum


def _board_groups(boards):
    """group boards by score-equivalent glass multisets so choose_board can compute exact stopping bars cheaply"""
    entry = _BOARD_GROUPS_CACHE.get(id(boards))
    if entry is not None and entry[0] is boards:
        return entry[1]
    grouped = {}
    reps = {}
    for p, b in boards:
        key = tuple(sorted(
            (g['alc'], bool(g.get('ignore_glass_effects')),
             g.get('drink_id') == 120, g.get('drink_id') == advisor.AMARETTO_ID)
            for g in b
        ))
        grouped[key] = grouped.get(key, 0.0) + p
        if key not in reps:
            reps[key] = b
    tot = sum(grouped.values()) or 1.0
    res = [(p / tot, reps[k], any(x[2] for x in k)) for k, p in grouped.items()]
    if len(_BOARD_GROUPS_CACHE) > 64: _BOARD_GROUPS_CACHE.clear()
    _BOARD_GROUPS_CACHE[id(boards)] = (boards, res)
    return res


def main_rule(key, default):
    """a DA_MainGameRule value (MaxCoins, OverkillCoinPerAlcohol, ...) from knowledge.json"""
    _k_cache()
    return _MAIN_RULE.get(key, default)


def card(cid, ranks=None):
    """a hand entry for card cid (requirements from the game data)"""
    e = advisor.card_entry(cid)
    if not e: return None
    return e


def rule_scale(mode, cur, maximum):
    """4ded330 and the inlined combo copy at 4df3787."""
    if mode == 1: return min(1, max(0, cur / maximum)) if maximum > 0 else 0
    return 2 if mode == 2 and maximum > 0 and 2 * cur >= maximum else 1


def compatible_pair(k, a, b):
    # 4ded4e0 rejects equal assets and intersections of the tags built
    # by 4dcdfc0. Fixed pairs bypass this check.
    groups = ({'Armageddon', 'Astakila', 'SuddenDeath', 'Chaser', 'HellSpiritus'},
              {'BrainFog', 'TrickTax'}, {'ChangeAllTricksRandom', 'Hangover', 'ReplaceRandomTrick'},
              {'LockRandomTrickType', 'SealRandomTricks'}, {'MultiplyGlassAlcohol', 'MultiplyCostCoin'})
    if a == b: return False
    left, right = ({x for x, _ in planner.rule_abilities(k, asset)} for asset in (a, b))
    return not any(left & group and right & group for group in groups)


def offer_sources(k, gl, prog, s, force_pair=False):
    """Weighted pair and single tables shared by simulation, endgame and swaps."""
    fc, fm = s['fam']['cur'], s['fam']['max']
    def weight(row):
        return row['Weight'] * rule_scale(row.get('WeightScaling'), fc, fm)
    _k_cache(k)
    unl = set(prog.get('UnlockedDrinks') or [])
    count = len(unl & _SPECIAL_DRINKS)
    eligible = {}
    def ok(a):
        if a not in eligible: eligible[a] = rule_ok(a, prog, s, unl, count, k)
        return eligible[a]
    pool = [(x['SkillItem'], weight(x)) for x in gl.get('FamSkillItems') or []
            if x['Weight'] > 0 and ok(x['SkillItem'])]
    combos = [(x, weight(x)) for x in gl.get('FamSkillCombos') or [] if weight(x) > 0 and
              (len(pool) >= 2 if x.get('bRandomPair') else ok(x['SkillItem']) and ok(x['PartnerSkillItem']))]
    chance = min(1, max(0, gl.get('FamSkillComboBaseChance') or 0)) * rule_scale(1, fc, fm)
    if force_pair: chance = 1
    def abilities(a):
        if a not in _RULE_ABILITIES:
            _RULE_ABILITIES[a] = planner.rule_abilities(k, a)
        return _RULE_ABILITIES[a]

    # 4df3b80: each attempt draws two independent singles. Given success,
    # an ordered pair's probability is proportional to the product of weights.
    singles = [(abilities(a), w) for a, w in pool if w > 0]
    fixed = [(abilities(x['SkillItem']) + abilities(x['PartnerSkillItem']), w)
             for x, w in combos if not x.get('bRandomPair')]
    random_weight = sum(w for x, w in combos if x.get('bRandomPair'))
    if not random_weight: return fixed, singles, chance
    key = tuple(pool)
    if key not in _PAIR_CACHE:
        pairs = [(abilities(a) + abilities(b), wa * wb) for a, wa in pool for b, wb in pool
                 if wa * wb > 0 and compatible_pair(k, a, b)]
        total = sum(w for a, w in pairs)
        fail = (1 - total / sum(w for a, w in pool)**2)**32 if total else 1
        if len(_PAIR_CACHE) >= 128: _PAIR_CACHE.clear()
        _PAIR_CACHE[key] = ([(a, w / total) for a, w in pairs], fail)
    pairs, fail = _PAIR_CACHE[key]
    fixed_weight = sum(w for a, w in fixed)
    if force_pair and fixed:
        fixed = [(a, w * (1 + random_weight * fail / fixed_weight)) for a, w in fixed]
    else:
        chance *= 1 - random_weight * fail / (fixed_weight + random_weight)
    return fixed + [(a, w * random_weight * (1 - fail)) for a, w in pairs], singles, chance


def offer_distribution(combos, pool, chance):
    out = []
    chance = chance if combos else 0
    for table, share in ((combos, chance), (pool, 1 - chance)):
        if share <= 0: continue
        total = sum(w for _, w in table)
        if total: out.extend((a, share * w / total) for a, w in table)
    return out


def rule_ok(asset, prog, s, _unl=None, _n_spec=None, k=None):
    """Eligibility at 4dcdde0."""
    k = _k_cache(k)
    d = (k.get('fam_rules') or {}).get(asset) or modes.FALLBACK_RULE_REQUIREMENTS.get(asset, {})
    if not d.get('bIsEnabled', True): return False
    unl = _unl if _unl is not None else set((prog or {}).get('UnlockedDrinks') or [])
    req_d = d.get('RequiredUnlockedDrinks')
    if req_d and any(str(x).split(' ')[0] not in unl for x in req_d): return False
    req_spec = d.get('RequiredUnlockedSpecialDrinkCount') or 0
    if req_spec:
        n_spec = _n_spec if _n_spec is not None else sum(1 for x in unl if x in _SPECIAL_DRINKS)
        if n_spec < req_spec: return False
    pct = d.get('RequiredFamAlcoholPercent') or 0
    if not pct: return True
    fc, fm = s['fam']['cur'], s['fam']['max']
    return fm > 0 and fc * 100 >= pct * fm


def discard_reward(s, count):
    # The current rule has expired when the draw widget pays for discards.
    return math.floor(main_rule('HandDiscardCoinPerCard', DISCARD_COINS) * count * (s.get('coin_gain_mult') or 1))


def normalize(s):
    """fills hand entries from the game data where an old log lacks fields (rank_req, req_relative, ...)"""
    hand = [{**(card(advisor.card_id(h)) or {}), **h, 'id': advisor.card_id(h)} for h in s['hand']]
    return dict(s, hand=[h for h in hand if 'rank_req' in h])


class Game:
    """one simulated showdown; st is a snapshot-shaped dict (state.State.snapshot())"""

    def __init__(self, s, prog=None, rng=None, policy=None, boards=None):
        self.rng = rng or random.Random()
        self.prog = prog or {}
        self.policy = policy or default_policy
        self.boards = boards   # [(prob, board)] of a fresh set; built once per planner call
        P, F = s['player'], s['fam']
        hand = [{**(card(advisor.card_id(h)) or {}), **h, 'id': advisor.card_id(h)} for h in s['hand']]   # old logs lack rank_req
        self.s = dict(s, player=dict(P), fam=dict(F), hand=[h for h in hand if 'rank_req' in h],
                      glasses=list(s.get('glasses') or []), fam_effects=list(s.get('fam_effects') or []))
        import runmodel
        self.s['_forecast'] = runmodel.for_state(s, self.prog)
        self.s.setdefault('lives', self.prog.get('CurrentLP'))
        self.board_limits = sim.drink_modifier(s)
        if not s.get('hand_limit_total'):
            self.s['hand_limit_total'] = (self.prog.get('BaseHandLimit') or s.get('hand_limit') or 0) + sum(
                (self.prog.get(key) or {}).get('HandLimitBonus', 0) for key in ('CachedPassiveTotals', 'ActiveRoundTotals'))
        if 'ranks' not in s and self.prog.get('SkillItemRanks'):
            self.s['ranks'] = self.prog['SkillItemRanks']
        if 'req_soul' not in s and self.prog:
            req_off = sum(((self.prog.get(key) or {}).get('RequiredAlcoholOffset') or 0)
                          for key in ('CachedPassiveTotals', 'ActiveRoundTotals'))
            if req_off:
                self.s['req_soul'] = req_off
        art = self.prog.get('ActiveRoundTotals') or {}
        if art.get('CoinGainedMultiplier') and art['CoinGainedMultiplier'] > 1 and not s.get('coin_gain_mult'):
            self.s['coin_gain_mult'] = art['CoinGainedMultiplier']
        boosts = planner.round_drink_boosts(art)
        if boosts:
            dd = dict(self.s.get('drink_draw') or {})
            if 'SpecialDrinkRateBoosts' not in dd:
                dd['SpecialDrinkRateBoosts'] = boosts
                self.s['drink_draw'] = dd
                self.boards = None
        self.s['hard'] = modes.is_hard(self.prog, s)
        self.rule_left = 1 if self.s['fam_effects'] or s.get('reverse_select') else 0   # an active rule ends after this turn
        self.gauge = s.get('rule_gauge', 0) or 0
        self.overflow = s.get('rule_overflow', 0)
        self.perm_lost = 0
        self.cool_off_used = s.get('cool_off_used', 0)
        self.coins0 = s.get('coins', 0)
        self.turns = 0
        self.kiss_win = False
        # A snapshot has no acquisition turn. Existing passive cards may have one turn less left.
        self.base_buffs = list(P.get('buffs', []))
        for h in self.s['hand']:
            offset = advisor.PASSIVE_OFFSETS.get(h['id'])
            if offset:
                for b in self.base_buffs:
                    if advisor.is_offset(b) and b['value'] == offset:
                        self.base_buffs.remove(b)
                        break
        self.kiss_used = bool(s.get('kiss_done') or s.get('kiss_used'))
        self.draws_left = DRAW_RESTARTS
        self._bctx = None

    # ---------- the board ----------
    def _ensure_boards(self):
        s = self.s
        limits = sim.drink_modifier(s)
        if self.boards is None or limits != self.board_limits:
            k = _k_cache()
            try:
                dd_key = repr(limits) if limits else ()
                unl_key = tuple(self.prog.get('UnlockedDrinks') or ())
                bkey = (modes.is_hard(self.prog, s), dd_key, unl_key)
                cached = _BOARD_ODDS_CACHE.get(bkey)
            except TypeError:
                bkey = None; cached = None
            if cached is None:
                cached = planner.board_odds(s, self.prog, k)
                if bkey is not None:
                    if len(_BOARD_ODDS_CACHE) > 64: _BOARD_ODDS_CACHE.clear()
                    _BOARD_ODDS_CACHE[bkey] = cached
            self.boards = cached
            self.board_limits = limits
        return self.boards

    def new_board(self):
        s = self.s
        boards = self._ensure_boards()
        cum = _boards_cum(boards)
        idx = bisect.bisect_left(cum, self.rng.random())
        b = boards[idx if idx < len(boards) else -1][1]
        mult = _abv_mult(s)
        if mult == 1 and (len(b) == 3 and b[0].get('drink_id') != 120 and b[1].get('drink_id') != 120 and b[2].get('drink_id') != 120):
            b = [b[0].copy(), b[1].copy(), b[2].copy()]
        else:
            fcur = s['fam']['cur']
            b = [dict(g, alc=(min(99, fcur) if g.get('drink_id') == 120 else g['alc']) * mult)
                 for g in b]
        self.rng.shuffle(b)
        if len(b) == 3:
            b[0]['loc'], b[1]['loc'], b[2]['loc'] = (-26, 0, 0), (0, 0, 0), (26, 0, 0)
        else:
            for g, x in zip(b, (-26, 0, 26)): g['loc'] = (x, 0, 0)
        return b

    def policy_state(self):
        f = self.s.get('_forecast')
        if f is None or f.policy is f: return self.s
        return dict(self.s, _forecast=f.policy)

    def board_score(self, b):
        """how good a set is for this turn: the solver's best plain take (cards left out to keep playouts fast; scoring
        with the hand was 4x slower for no measured gain)"""
        s = self.s
        p, f, fe, tr, goal, hard = s['player'], s['fam'], s['fam_effects'], s.get('trick_restriction'), s.get('goal'), s.get('hard')
        bc = self._bctx
        if bc is None or bc[1] is not p or bc[2] is not f or bc[3] is not fe or bc[4] is not tr or bc[5] != goal or bc[6] != self.cool_off_used or bc[7] != hard:
            bc = self._bctx = (advisor.Ctx(self.policy_state()), p, f, fe, tr, goal, self.cool_off_used, hard)
        return advisor.plain_board_score(bc[0], b)

    def level_data(self):
        k = _k_cache()
        level = self.prog.get('CurrentGameLevel') or self.s.get('game_level')
        return _GAME_LEVELS.get(level) or modes.level_data(level, k)

    def change_base(self):
        gl = self.level_data()
        rounds = gl.get('Rounds') or []
        index = self.prog.get('CurrentLevelWinCount') or 0
        override = rounds[index].get('RerollCostBaseOverride') if 0 <= index < len(rounds) else 0
        base = override if override and override > 0 else gl.get('RerollCostBase', CHANGE_COINS)
        return base * (self.s.get('coin_use_mult') or 1) * advisor.hard_mult(self.s, 'DrinkRerollCostMultiplier')

    def free_changes(self):
        """Changes a turn gives for free: the first one (GetRerollCost) plus the souls' bonus"""
        return 1 + int(((self.prog.get('CachedPassiveTotals') or {}).get('FreeChangeCountBonus') or 0)
                       + ((self.prog.get('ActiveRoundTotals') or {}).get('FreeChangeCountBonus') or 0))

    def choose_board(self):
        """Lock In or Change, like a good player: keep a set only when it beats what the Changes left can expect.
        The first Change of a turn is free (GetRerollCost) and souls add free ones; later ones cost
        CHANGE_COINS more each and are bought while coins stay above COIN_RESERVE. Keeping any set with two strong
        glasses (the old rule) kept 5 / 5 / 5 at a max of 10: from the player's low-max showdowns it won 29%,
        this rule 54% (the player won 5 of those 7)."""
        s = self.s
        free = self.free_changes()
        base = self.change_base()
        used = s.pop('changes_used', 0)
        n = max(0, free + PAID_CHANGES - used)
        boards = self._ensure_boards()
        groups = _board_groups(boards)
        mult = _abv_mult(s)
        fcur = s['fam']['cur']
        scored = []
        for p, b, has120 in groups:
            if mult == 1 and not has120:
                sc = self.board_score(b)
            else:
                b2 = [dict(g, alc=(min(99, fcur) if g.get('drink_id') == 120 else g['alc']) * mult) for g in b]
                sc = self.board_score(b2)
            scored.append((sc, p))
        max_sc = max(sc for sc, _ in scored) if scored else -1e18
        bars = [-1e18]   # bars[r]: exact expected best set with r Changes left (optimal stopping)
        for _ in range(n):
            prev = bars[-1]
            bars.append(min(max_sc, sum(p * (sc if sc > prev else prev) for sc, p in scored)))
        s['glasses'] = self.new_board()
        for k in range(1, n + 1):
            if self.board_score(s['glasses']) >= bars[n - k + 1]: break
            cost = math.floor(max(used + k - free, 0) * base)
            if cost and s.get('coins', 0) - cost < COIN_RESERVE: break
            s['coins'] = s.get('coins', 0) - cost
            s['glasses'] = self.new_board()

        s['coins'] = min(main_rule('MaxCoins', 999), s.get('coins', 0) + planner.challenge_bonus(s, s['glasses']))

    # ---------- one turn ----------
    def turn(self):
        """Return None to continue, or win, loss, draw or self_destruct."""
        s = self.s
        if len([g for g in s['glasses'] if not g.get('selected_by')]) < 3:
            self.choose_board()
        line = self.policy(self, s)
        if line is None: return 'loss'
        return self.apply(line)

    def apply(self, line):
        s = self.s
        r, acc = self.rng.random(), 0.0
        out = line.outs[-1]
        for index, o in enumerate(line.outs):
            acc += o[0]
            if r <= acc: out = o; break
        n_fam = line.fam_counts[index]
        line = advisor.outcome_line(line, index)
        _, pc, pm, fc, won, lost = out
        self.turns += 1
        ctx = advisor.Ctx(s)
        s['_xp'] = s.get('_xp', 0) + self.drink_xp(ctx, line.cards, pc)
        self.perm_lost += line.perm_lost
        if self.s['_forecast']: s['_spent'] = self.perm_lost
        self.cool_off_used += line.cards.count(3)
        s['coins'] = s.get('coins', 0) - ctx.trick_cost * len(line.cards)
        gauge_mult = max(1, round(ctx.abv_mult))  # 4dd4a5e, 4df7316
        s['player'] = dict(s['player'], cur=pc, max=pm,
                           glasses_drunk=(s['player'].get('glasses_drunk') or 0) + line.drank)
        s['fam'] = dict(s['fam'], cur=fc)
        if line.self_destruct:
            return 'self_destruct'
        if lost and fc < ctx.F['max'] and s['lives'] != 0 and pc - pm >= advisor.OVERKILL_MARGIN:
            s['trip_death_chance'] = advisor.trip_death_chance(self.prog)
        if won or fc >= ctx.F['max']:
            mult = self.level_data().get('VictoryCoinMultiplier')
            if mult is not None:
                overflow = fc - ctx.F['max']
                bonus = main_rule('OverkillCoinPerAlcohol', 5) * overflow if overflow >= advisor.OVERKILL_MARGIN else 0
                reward = math.floor((mult * (fc + pc) + bonus) * planner.gain_multiplier(s))
                s['coins'] = min(main_rule('MaxCoins', 999), s['coins'] + reward)
        if won and lost: return self.draw_restart(line)
        if won:
            self.kiss_win = self.kiss_used or 9 in line.cards   # a Kiss this showdown: the Goddess Fragment
            return 'win'
        if lost: return self.draw_restart(line) if fc >= s['fam']['max'] else 'loss'
        if 9 in line.cards:
            self.kiss_used = True
            s['kiss_done'] = True
        hand = list(s['hand'])
        for c in line.cards:
            for i, h in enumerate(hand):
                if h['id'] == c: del hand[i]; break
        if 10 in line.cards: hand = self.reset_hand(hand, line)
        if 9 in line.cards: hand = []
        hand = [dict(h, turns_left=h.get('turns_left', 2) - 1) if h['id'] in advisor.PASSIVE_OFFSETS else h
                for h in hand if h.get('turns_left', 2) > 1]
        before = list(hand)   # draw weights count the hand as it was before this draw phase
        # Pukey Kiss queues a replace-hand effect: ApplyReplaceHandOnDraw (4dab890) empties the hand and drops every
        # other queued draw effect (Doping's Demon's Liver, Breakthrough's bonus Check); its Checks come in line.gain
        gain = line.gain
        if 9 not in line.cards:
            if line.livers:
                # The draw widget delivers queued Livers before the last base card.
                gain = gain[:-1] + tuple(100 + lv for lv in line.livers) + gain[-1:]
            if line.bonus_chance and self.rng.random() < line.bonus_chance: hand.append(card(1))
        for c in gain:
            if c: hand.append(card(c))
            else:
                b = self.draw_base(before)
                if b: hand.append(card(b))
        hand = [h for h in hand if h]
        limit = s.get('hand_limit_total') or 0
        if limit and len(hand) > limit:
            def keep(h):
                if h['id'] == 9 and s.get('goal') == 'kiss' and not self.kiss_used: return 99   # the fragment needs a Kiss
                return advisor.keep_value(ctx, h, pm)
            reward = discard_reward(s, len(hand) - limit)
            s['coins'] = min(main_rule('MaxCoins', 999), s['coins'] + reward)
            # Removing cards leaves the others in their original hand order.
            chosen = sorted(range(len(hand)), key=lambda i: -keep(hand[i]))[:limit]
            hand = [hand[i] for i in sorted(chosen)]
        s['hand'] = hand
        s['player']['buffs'] = self.base_buffs + [
            dict(effect='OffsetAlcoholResult', value=advisor.PASSIVE_OFFSETS[h['id']])
            for h in hand if h['id'] in advisor.PASSIVE_OFFSETS]
        s['glasses'] = []
        s['turn'] = s.get('turn', 0) + 1
        # Count each glass after applying the current rule. At most one offer per turn.
        if self.rule_left:
            s.update(sim.expired(s))
            self.rule_left = 0
        total = self.gauge + self.overflow + n_fam * gauge_mult
        self.gauge, self.overflow = min(total, GAUGE_MAX), max(total - GAUGE_MAX, 0)
        if self.gauge >= GAUGE_MAX:
            if self.overflow: self.gauge = min(self.overflow, GAUGE_MAX); self.overflow -= self.gauge
            else: self.gauge = 0
            ab = self.random_rule()
            if ab:
                s.update(sim.with_rules(dict(s, fam_effects=[]), ab, self.rng, self.prog))
                self.rule_left = 1
        s['rule_gauge'], s['rule_overflow'] = self.gauge, self.overflow
        return None

    @property
    def xp(self):
        """XP gained in the simulated part of this showdown: its positive intoxication gains (AddRunAlcoholConsumed).
        Kept in the snapshot, like _spent, so states built from it carry it."""
        return self.s.get('_xp', 0)

    def drink_xp(self, ctx, cards, pc):
        """XP from this turn: the cheer adds the whole drink once (DrinkerStatus::Drink), and only a positive delta
        counts (4da9a90 -> AddRunAlcoholConsumed). Cool Off lowers the intoxication before it; the draw restart's
        and the reset's SetCurrentAlcohol never count."""
        cur = ctx.P['cur']
        if 3 in cards:
            h = next((h for h in self.s['hand'] if h['id'] == 3), None)
            c = ctx
            for _ in range(cards.count(3)):
                c = advisor._cooled(c, ((ctx.level(h, c.P['cur'], c.P['max']) if h else 0) or 1,))
            cur = c.P['cur']
        return max(0, pc - cur)

    def reset_hand(self, hand, line):
        hand = sim.randomize_hand(hand, self.s, self.prog, self.rng)
        if line.reset_check and self.rng.random() < line.reset_check: hand.append(card(1))
        return hand

    def draw_restart(self, line):
        """both bust: the game calls it a draw (BustBoth -> CS_Battle_Draw) and RestartRoundForDraw (4df5f80) starts
        the same showdown again. From its code: both intoxications set to 0, the turn, rule gauge and active rule
        reset, the showdown's used-card list cleared (a Pukey Kiss must be played again), seals and face-down cards
        cleared, while the max (Femme's Blessing too), the round soul bonus and the HAND are kept (Start skips
        ResetCurrentSkillItemsToInitial under the restart flag, 4df88ac) and no bar drink bonus applies. No draw phase
        runs, so the cards played this turn are gone and nothing is drawn. Returns None to play on, or 'draw'."""
        if self.draws_left <= 0: return 'draw'
        self.draws_left -= 1
        s = self.s
        hand = list(s['hand'])
        for c in line.cards:
            for i, h in enumerate(hand):
                if h['id'] == c: del hand[i]; break
        if 10 in line.cards: hand = self.reset_hand(hand, line)
        if 9 in line.cards: hand = [card(1) for c in line.gain if c == 1]   # the Kiss's queued replacement Checks
        s['hand'] = [dict(h, sealed=False, facedown=False) for h in hand if h]
        s.update(sim.expired(s))
        s['player'] = dict(s['player'], cur=0, glasses_drunk=0)
        s['fam'] = dict(s['fam'], cur=0)
        s['glasses'], s['turn'], s['kiss_done'] = [], 0, False
        s.pop('changes_used', None)
        self.rule_left = self.gauge = self.overflow = 0
        s['rule_gauge'], s['rule_overflow'] = 0, 0
        self.kiss_used = False
        return None

    def draw_base(self, hand):
        return self.rng.choices((1, 2, 3), weights=advisor.draw_weights(hand))[0]

    def rule_sources(self):
        k = _k_cache()
        gl = modes.fam_rule_level_data(self.prog, k) if modes.is_challenge(self.prog, self.s) else self.level_data()
        # the tables depend only on her level data, her intoxication and the unlocked drinks: cached (the endgame
        # solver asks for them on every enumerated branch)
        fc, fm = self.s['fam']['cur'], self.s['fam']['max']
        ck = ((gl or {}).get('_name'), (gl or {}).get('LevelIndex'), modes.is_challenge(self.prog, self.s), fc, fm,
              tuple(sorted(self.prog.get('UnlockedDrinks') or ())))
        hit = _RULE_SOURCES.get(ck)
        if hit is None:
            if len(_RULE_SOURCES) > 4096: _RULE_SOURCES.clear()
            hit = _RULE_SOURCES[ck] = offer_sources(k, gl or {}, self.prog, self.s)
        return hit

    def rule_offers(self):
        return [(p, a) for a, p in offer_distribution(*self.rule_sources())] or [(1.0, [])]

    def random_rule(self):
        """one offer: the pair roll (only when pairs exist), then a weighted pick (the random stream is fixed by
        tests/test_determinism.py and scripted by endgame.py)"""
        combos, pool, cc = self.rule_sources()
        src = combos if combos and self.rng.random() < cc else pool
        if not src: return []
        return self.rng.choices([a for a, w in src], weights=[w for a, w in src])[0]

    def play(self):
        # Late challenge rounds can need more than 40 drinks even with no draw.
        limit = max(MAX_TURNS, self.s['fam']['max']) if self.s.get('game_level') == 5 else MAX_TURNS
        for _ in range(int(limit)):
            r = self.turn()
            if r: return r
        return 'loss'


def default_policy(g, s):
    a = advisor.advise(g.policy_state(), cool_off_used=g.cool_off_used, depth=1, fast=True)
    return a['best'] if a else None
