"""Whole-showdown simulator: plays a showdown from any live snapshot to its end (win, loss or draw), with the
game's own rules - Femme's pick, card effects, the next boards, the cards you draw after each glass, the hand
limit, Femme's rule every third turn and the permanent max cost of Cool Off.

The planner (planner.best_move) uses it to judge a move by how often whole showdowns are won after it, instead
of by a two-turn score."""
import random
import advisor, knowledge

GAUGE_MAX = 3          # DA_MainGameRule.FamRuleGaugeMax: Femme adds a rule for one turn every third turn
DISCARD_COINS = 20     # DA_MainGameRule.HandDiscardCoinPerCard
MAX_TURNS = 40
CHANGE_COINS = 30   # each Change after the free ones costs 30 more (GetRerollCost)
PAID_CHANGES = 3
COIN_RESERVE = 300   # coins kept back for rule swaps
BAR_SAMPLES = 4


def _k():
    return advisor.K or knowledge.load()


def card(cid, ranks=None):
    """a hand entry for card cid (requirements from the game data)"""
    e = advisor.card_entry(cid)
    if not e: return None
    return e


def rule_ok(asset, prog, s):
    """Femme can offer this rule now: enabled, required drinks / unlocked specials met, and she is at or above its
    RequiredFamAlcoholPercent (the game's eligibility check, 4dcdde0)"""
    k = _k()
    d = (k.get('fam_rules') or {}).get(asset)
    if not d: return True   # not in the dump: assume offerable
    if not d.get('bIsEnabled', True): return False
    unl = set((prog or {}).get('UnlockedDrinks') or [])
    if any(str(x).split(' ')[0] not in unl for x in d.get('RequiredUnlockedDrinks') or []): return False
    drinks = {f"DA_Drink_{x.get('DrinkID', 0):04d}": x for x in (k.get('drinks') or {}).values()}
    if sum(1 for x in unl if drinks.get(x, {}).get('bIsSpecial')) < (d.get('RequiredUnlockedSpecialDrinkCount') or 0): return False
    pct = d.get('RequiredFamAlcoholPercent') or 0
    fc, fm = s['fam']['cur'], s['fam']['max']
    return not pct or (fm > 0 and fc * 100 >= pct * fm)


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
        self.base_tr = dict(s.get('trick_restriction') or {}); self.base_dd = dict(s.get('drink_draw') or {})
        self.rule_left = 1 if self.s['fam_effects'] else 0   # an active rule ends after this turn
        self.gauge = s.get('rule_gauge', 0) or 0
        self.overflow = 0
        self.perm_lost = 0
        self.cool_off_used = s.get('cool_off_used', 0)
        self.coins0 = s.get('coins', 0)
        self.turns = 0
        self.kiss_win = False
        self.livers = []   # [value, glasses left] from Doping
        self.kiss_used = bool(s.get('kiss_done') or s.get('kiss_used'))

    # ---------- the board ----------
    def new_board(self):
        allowed = (self.s.get('drink_draw') or {}).get('AllowedAlcohols') or []
        boards = self.boards
        if allowed:   # a rule that limits the drinks (Sudden Death, Armageddon)
            boards = [(p, b) for p, b in boards if all(g['alc'] in allowed for g in b)] or boards
            tot = sum(p for p, b in boards); boards = [(p / tot, b) for p, b in boards]
        mult = advisor.Ctx(self.s).abv_mult
        r, acc = self.rng.random(), 0.0
        for p, b in boards:
            acc += p
            if r <= acc: break
        b = [dict(g, alc=g['alc'] * mult) for g in b]
        self.rng.shuffle(b)
        for g, x in zip(b, (-26, 0, 26)): g['loc'] = (x, 0, 0)
        return b

    def board_score(self, b):
        """how good a set is for this turn: the solver's best plain take (cards left out to keep playouts fast; scoring
        with the hand was 4x slower for no measured gain)"""
        s = self.s
        a = advisor._advise(dict(s, glasses=b, hand=[], cool_off_used=self.cool_off_used), self.cool_off_used, depth=1)
        return a['best'].score if a else -1e18

    def choose_board(self):
        """Lock In or Change, like a good player: keep a set only when it beats what the Changes left can expect.
        The first Change of a turn is free (GetRerollCost) and souls add free ones; later ones cost
        CHANGE_COINS more each and are bought while coins stay above COIN_RESERVE. Keeping any set with two strong
        glasses (the old rule) kept 5 / 5 / 5 at a max of 10: from the player's low-max showdowns it won 29%,
        this rule 54% (the player won 5 of those 7)."""
        s = self.s
        free = 1 + int(((self.prog.get('CachedPassiveTotals') or {}).get('FreeChangeCountBonus') or 0)
                       + ((self.prog.get('ActiveRoundTotals') or {}).get('FreeChangeCountBonus') or 0))
        n = free + PAID_CHANGES
        sample = [self.board_score(self.new_board()) for _ in range(BAR_SAMPLES)]
        bars = [-1e18]   # bars[r]: what a set is worth with r Changes left (optimal stopping on the sample)
        for _ in range(n): bars.append(sum(max(x, bars[-1]) for x in sample) / len(sample))
        s['glasses'] = self.new_board()
        for k in range(1, n + 1):
            if self.board_score(s['glasses']) >= bars[n - k + 1]: break
            cost = max(k - free, 0) * CHANGE_COINS
            if cost and s.get('coins', 0) - cost < COIN_RESERVE: break
            s['coins'] = s.get('coins', 0) - cost
            s['glasses'] = self.new_board()

    # ---------- one turn ----------
    def turn(self):
        """plays one turn; returns None to continue or the result ('win' / 'loss' / 'draw')"""
        s = self.s
        if len([g for g in s['glasses'] if not g.get('selected_by')]) < 3:
            self.choose_board()
        base = [b for b in s['player'].get('buffs', []) if b.get('source') != 'doping']
        s['player'] = dict(s['player'], buffs=base + [{'effect': 'OffsetAlcoholResult', 'value': -v, 'source': 'doping'}
                                                       for v, n in self.livers if n > 0])
        line = self.policy(self, s)
        if line is None: return 'loss'
        return self.apply(line)

    def apply(self, line):
        s = self.s
        r, acc = self.rng.random(), 0.0
        out = line.outs[-1]
        for o in line.outs:
            acc += o[0]
            if r <= acc: out = o; break
        _, pc, pm, fc, won, lost = out
        self.turns += 1
        triple = advisor.Ctx(s).abv_mult >= 3   # read before this turn's rule is cleared (gauge x3 under Triple)
        if won and lost: return 'draw'
        if won:
            self.kiss_win = self.kiss_used or 9 in line.cards   # a Kiss this showdown: the Goddess Fragment
            return 'win'
        if lost: return 'draw' if fc >= s['fam']['max'] else 'loss'
        # Cool Off's max loss is permanent for the run; Femme's Blessing lowers max only for this showdown
        ctx0 = advisor.Ctx(s)
        if 3 in line.cards and pm < s['player']['max'] and not ctx0.blessing: self.perm_lost += s['player']['max'] - pm
        if 3 in line.cards: self.cool_off_used += line.cards.count(3)
        if 9 in line.cards: self.kiss_used = True
        new_liver = None
        if 7 in line.cards:   # Doping: a Demon's Liver, -level per glass for ~2 glasses (logs)
            h = next((h for h in s['hand'] if h['id'] == 7), None)
            lvl = advisor.Ctx(s).level(h, s['player']['cur'], s['player']['max']) if h else 1
            new_liver = [max(lvl, 1), 2]
        s['player'] = dict(s['player'], cur=pc, max=pm, glasses_drunk=(s['player'].get('glasses_drunk') or 0) + 1)
        s['fam'] = dict(s['fam'], cur=fc)
        ctx = advisor.Ctx(s)
        s['coins'] = s.get('coins', 0) - ctx.trick_cost * len(line.cards)
        hand = list(s['hand'])
        for c in line.cards:
            for i, h in enumerate(hand):
                if h['id'] == c: del hand[i]; break
        if 9 in line.cards:   # Pukey Kiss clears your hand, then gives Checks by its rank
            rank = int((s.get('ranks') or {}).get('9', 0) or 0)
            hand = [card(1) for _ in range(rank)]
        # after the glasses are drunk: each house special you drank gives its card, plus one random base card per glass
        drank = sum(1 for c in line.gain if not c)
        self.livers = [[v, n - drank] for v, n in self.livers if n - drank > 0]
        if new_liver: self.livers.append(new_liver)   # counts from next turn's glasses
        before = list(hand)   # draw weights count the hand as it was before this draw phase
        for c in line.gain:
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
            hand.sort(key=lambda h: -keep(h))
            s['coins'] += DISCARD_COINS * (len(hand) - limit)
            hand = hand[:limit]
        s['hand'] = hand
        s['glasses'] = []
        s['turn'] = s.get('turn', 0) + 1
        # Femme's rule: the gauge fills one per turn; when full she adds a rule for the next turn only
        if self.rule_left:
            s['fam_effects'] = []; self.rule_left = 0
            s['trick_restriction'], s['drink_draw'] = dict(self.base_tr), dict(self.base_dd)
        # the gauge fills by one per glass Femme drank (x3 under Triple); overflow carries into the next turn
        # (OnBartenderDrinkedForFamRuleGauge / ResetFamRuleGauge, read from the game's code)
        n_fam = 1
        if 5 in line.cards:
            rank = int((s.get('ranks') or {}).get('5', 0) or 0)
            n_fam = 2 if self.rng.random() < (0.5, 0.7, 0.9, 1.0)[min(rank, 3)] else 1
        mult = 3 if triple else 1
        total = self.gauge + self.overflow + n_fam * mult
        self.gauge, self.overflow = min(total, GAUGE_MAX), max(total - GAUGE_MAX, 0)
        if self.gauge >= GAUGE_MAX:
            if self.overflow: self.gauge = min(self.overflow, GAUGE_MAX); self.overflow -= self.gauge
            else: self.gauge = 0
            ab = self.random_rule()
            if ab:
                import sim
                s.update(sim.with_rules(dict(s, fam_effects=[]), ab))
                self.rule_left = 1
        return None

    def draw_base(self, hand):
        cards = _k().get('cards') or {}
        ws = []
        for cid in (1, 2, 3):
            d = cards.get(str(cid)) or {}
            base = d.get('RandomDrawRate') or {1: 70, 2: 20, 3: 10}[cid]
            decay = d.get('HandCountDrawDecay') or 1.0   # Check: 1.0 = no decay (GetAdditionalSkillRandom)
            n = sum(1 for h in hand if h and h['id'] == cid)
            ws.append(base if decay >= 1 else base * max(0.01, decay) ** n)
        return self.rng.choices((1, 2, 3), weights=ws)[0]

    def random_rule(self):
        """Femme's rule offer, as the game's SelectRandomFamSkillItem picks it (read from its code):
        - a rule is eligible if enabled, its required drinks / number of unlocked specials are met, and Femme is
          at or above its RequiredFamAlcoholPercent (Astaquila: drink 120 - unlocked with the Goddess Fragment - and 50%)
        - a pair is offered with chance FamSkillComboBaseChance x her cur/max (pairs come late in a showdown)
        - weights x WeightScaling: 0 = 1, 1 = her cur/max, 2 = a boost once she is at half her max (x2 est.)"""
        k = _k()
        level = self.prog.get('CurrentGameLevel') or self.s.get('game_level')
        gl = next((g for g in (k.get('game_levels') or {}).values() if g.get('LevelIndex') == level), None)
        if not gl: return []
        import planner
        fc, fm = self.s['fam']['cur'], self.s['fam']['max']
        ratio = min(max(fc / fm, 0.0), 1.0) if fm > 0 else 0.0
        ok = lambda a: rule_ok(a, self.prog, self.s)

        def scale(mode):
            return 1.0 if not mode else ratio if mode == 1 else (2.0 if fm > 0 and 2 * fc >= fm else 1.0)
        pool = [((x['SkillItem'],), x['Weight'] * scale(x.get('WeightScaling'))) for x in gl.get('FamSkillItems') or []
                if ok(x['SkillItem'])]
        combos = [((x['SkillItem'], x['PartnerSkillItem']), x['Weight'] * scale(x.get('WeightScaling')))
                  for x in gl.get('FamSkillCombos') or [] if not x.get('bRandomPair') and ok(x['SkillItem']) and ok(x['PartnerSkillItem'])]
        pool = [(a, w) for a, w in pool if w > 0]; combos = [(a, w) for a, w in combos if w > 0]
        cc = min(max(gl.get('FamSkillComboBaseChance') or 0, 0.0), 1.0) * ratio
        src = combos if combos and self.rng.random() < cc else pool
        if not src: return []
        assets = self.rng.choices([a for a, w in src], weights=[w for a, w in src])[0]
        return [x for a in assets for x in planner.rule_abilities(k, a)]

    def play(self):
        for _ in range(MAX_TURNS):
            r = self.turn()
            if r: return r
        return 'loss'


def default_policy(g, s):
    a = advisor.advise(dict(s, cool_off_used=g.cool_off_used), cool_off_used=g.cool_off_used, depth=1)
    return a['best'] if a else None
