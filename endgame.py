"""Exact endgame solver: near the end of a showdown the last turns are enumerated in full instead of sampled.

Every candidate line of this turn (advisor._advise) is valued by expectimax over
- its outcomes (Femme's pick, Bell, Double-Fist halving, the Heaven or Hell face you press for),
- the cards drawn after the glasses (the base draw weights, house specials, Breakthrough's bonus Check),
- Femme's rule when her gauge fills (game.Game.rule_offers),
- the next shelf set with its exact odds (planner.board_odds via search.boards_for), the Lock In / Change choice
  with the free and paid Changes, the shuffle when it matters (a Check in hand), and the best line on that set,
recursing DEPTH turns. Every state change is made by game.Game.apply on a copy with a scripted random source, so the
solver can never drift from the simulator's rules; equal states share one node.

Past the horizon a path ends in a leaf: a position plus the line played from it, valued by whole-showdown playouts
(the draws and her rule left to the simulator) as an interval, [0, 1] until playouts narrow it. Playouts are spent
only where the choice between this turn's lines is still open. A later turn whose tree did not fit the time budget
is a leaf too. The result says how much of each line's probability mass was settled exactly (exact_share)."""
import copy, itertools, math, random, re, time
import advisor, game, mcts, search

DEPTH = 2            # turns enumerated in full (this one included); a third is tried when the second was quick
DEPTH_MAX = 3
BUDGET = 2.2         # seconds for the whole solve (search.BUDGET minus the solver's own enumeration)
BUDGET_MAX = 3.6     # playouts may run on to this while the choice is still open (mcts.BUDGET_MAX minus overhead)
BUILD_SHARE = 0.6    # part of the budget for building the tree; the rest goes to playouts on open leaves
LINES_PER_SET = 6    # at later turns at least the solver's top lines of a set are candidates; all of them when the
                     # estimated cost fits the build time
Z = 2.0              # half-width of a leaf's interval in standard errors
PRIOR_N, PRIOR_VAR = 2, 0.25
EPS = 0.005          # two lines closer than this are a tie: the solver's own ranking decides
MIN_MASS = 1e-6      # branches below this probability are dropped
PLAYOUT_BATCH = 4
CLOSE_STAKES = 0.03  # a rival must be able to win by this much before the playouts run past the base budget
APPLY_SECS = 1.5e-5   # est. cost of one simulator step (cost estimates only)
MIN_COVER = 0.5      # share of the next turn's positions that must fit the build time, else mcts takes the turn
MIN_SHARE = 0.5      # some line must end the showdown within the horizon this often, else mcts takes the turn


class Timeout(Exception):
    pass


class HandChoice(Exception):
    """Expand a uniform hand rewrite separately from the draw and rule script."""


class ScriptRng:
    """stands in for game.Game's random source: random() and choices() play a scripted branch (floats and indices);
    without a script it probes: takes the first option and records every call, so the branch structure is known"""

    def __init__(self, script=None, hand=()):
        self.hand = iter(hand)
        self.script = list(script) if script is not None else None
        self.calls = []

    def random(self):
        self.calls.append(('random',))
        return 0.0 if self.script is None else self.script.pop(0)

    def choices(self, population, weights=None, k=1):
        self.calls.append(('choices', tuple(population), tuple(weights) if weights else None))
        i = 0 if self.script is None else self.script.pop(0)
        return [population[i]]

    def choice(self, population):
        if self.script is None or len(population) == 1: return population[0]
        index = next(self.hand, None)
        if index is None: raise HandChoice(len(population))
        return population[index]

    def shuffle(self, x):
        raise RuntimeError('the endgame never draws a set through the simulator')


def applicable(s):
    """the showdown is about to end: Femme within two strong glasses of her limit, or you within one of yours"""
    ctx = advisor.Ctx(s)
    strong = 5 * ctx.abv_mult
    return ctx.fam_needed() - ctx.F['cur'] <= 2 * strong or ctx.P['max'] - ctx.P['cur'] <= strong + 1


def state_key(g):
    s = g.s
    return (s['player']['cur'], s['player']['max'], s['fam']['cur'],
            tuple(sorted((h['id'], h.get('turns_left', 2), h.get('sealed', False)) for h in s['hand'])),
            tuple(tuple(e) for e in s.get('fam_effects') or []), g.gauge, g.overflow, g.rule_left,
            g.cool_off_used, g.perm_lost, g.kiss_used, s.get('coins', 0),
            tuple(sorted((b['effect'], b['value']) for b in s['player'].get('buffs', []))),
            s['player'].get('glasses_drunk'), s.get('first_used_trick', -1), s.get('coin_use_mult'),
            str(sorted((s.get('trick_restriction') or {}).items())), str(sorted((s.get('drink_draw') or {}).items())))


class State:
    """a position at the start of a turn (no set on the shelf yet): a game.Game snapshot plus the run-long counters"""
    __slots__ = ('s', 'perm_lost', 'cool_off_used', 'key', 'depth', 'leaf')

    def __init__(self, g, depth):
        self.s, self.perm_lost, self.cool_off_used, self.depth, self.leaf = g.s, g.perm_lost, g.cool_off_used, depth, None
        self.key = state_key(g)


class Leaf:
    """a path past the horizon: a position and, when the leaf sits before the draws, the line played from it;
    valued by playouts (the simulator does the draws, her rule and every later turn), as an interval"""
    __slots__ = ('s', 'perm_lost', 'cool_off_used', 'forced', 'key', 'vals', 'wins', 'boards')

    def __init__(self, s, perm_lost, cool_off_used, forced, key):
        self.s, self.perm_lost, self.cool_off_used, self.forced, self.key = s, perm_lost, cool_off_used, forced, key
        self.vals, self.wins, self.boards = [], 0, None

    def interval(self):
        n = len(self.vals)
        if not n: return -1.0, 1.0
        m = sum(self.vals) / n
        var = (sum((v - m) ** 2 for v in self.vals) + PRIOR_N * PRIOR_VAR) / (n - 1 + PRIOR_N)
        h = Z * math.sqrt(var / n)
        return max(-1.0, m - h), min(1.0, m + h)

    def win(self):
        return self.wins / len(self.vals) if self.vals else 0.5


def _mid(v):
    return v[0] + v[1]


_POS = {n: i for i, n in enumerate(advisor.POS)}


def drunk_positions(line):
    """the board positions the player drinks on a line (one glass by its take, two for Double-Fist, none for Breakthrough)"""
    if hasattr(line, 'received'): return line.received
    if line.drank == 0: return ()
    if line.drank == 1: return (line.take,)
    for st in line.steps:
        m = re.search(r'Double-Fist: drink (LEFT|MIDDLE|RIGHT) \+ (LEFT|MIDDLE|RIGHT)', st)
        if m: return (_POS[m.group(1)], _POS[m.group(2)])
    return (line.take,)


def gain_on(line, board, parsed=None):
    """the line's draws on another set with the same ABVs (advisor.Line's rule): a house special gives its card unless
    Heaven or Hell turned that glass, every glass drunk gives a base draw; Pukey Kiss and Breakthrough draw by rank.
    parsed: gain_parse(line), when the same line is read on many sets"""
    pos, turned = parsed or gain_parse(line)
    if pos is None: return line.gain
    mine = [g if g['pos'] not in turned else dict(g, drink_id=0) for g in board if g['pos'] in pos]
    checks = (1,) * line.gain.count(1) if 6 in line.cards else ()
    return advisor._calc_gain(mine, line.cards) + checks


def gain_parse(line):
    """(positions drunk, positions Heaven or Hell turned) of a line; (None, None) when its draws don't depend on the set"""
    if 9 in line.cards or (6 in line.cards and not line.drank): return None, None
    turned = {_POS[m.group(1)] for st in line.steps for m in [re.match(r'Heaven or Hell on (LEFT|MIDDLE|RIGHT)', st)] if m}
    return drunk_positions(line), turned


def gain_parse(line):
    """(positions drunk, positions Heaven or Hell turned) of a line; (None, None) when its draws don't depend on the set"""
    if 9 in line.cards or 6 in line.cards: return None, None
    turned = {_POS[m.group(1)] for st in line.steps for m in [re.match(r'Heaven or Hell on (LEFT|MIDDLE|RIGHT)', st)] if m}
    return drunk_positions(line), turned


class Solver:
    def __init__(self, s, prog, cool_off_used=0, budget=BUDGET, depth=DEPTH, seed=7, policy_mode=False, changes=True,
                 max_budget=None):
        """policy_mode: at later turns play the solver's own pick instead of the best line (what a playout does);
        changes=False: Lock In every set (both for validation against plain playouts);
        max_budget: playouts may run on to it while the choice between this turn's lines is still open"""
        self.prog, self.seed, self.policy_mode, self.depth, self.changes = prog or {}, seed, policy_mode, depth, changes
        self.t0 = time.time()
        self.deadline = self.t0 + budget
        self.max_deadline = self.t0 + max(budget, max_budget or budget)
        self.build_deadline = self.t0 + budget * BUILD_SHARE
        self.lines_cap = LINES_PER_SET   # lines per set at later turns (None = all), set by solve()
        self.build_secs = 0.0
        hl = (prog or {}).get('BaseHandLimit') or s.get('hand_limit') or 0
        hl += ((prog or {}).get('CachedPassiveTotals') or {}).get('HandLimitBonus') or 0
        self.base = dict(s, hand_limit_total=hl, cool_off_used=cool_off_used)
        self.cool_off_used = cool_off_used
        self.states = {}   # key -> State (equal states share one node)
        self.turns = {}    # state key -> (affordable Changes, [(p_set, [(p_arrangement, [line terms])])]); complete trees only
        self.leaves = {}   # key -> Leaf
        self.templates = {}   # id(snapshot) -> (snapshot, game.Game to clone)
        self.board_cache = {}
        self.log = []         # (mass, estimated seconds, seconds) per expanded position
        self.covered, self.share = 1.0, 0.0
        self.n_advise = self.n_apply = 0
        self.advise_secs = 0.0

    def game(self, s, rng, perm_lost=0, cool_off_used=0, boards=None):
        """a simulator copy of s. One game.Game is built per position and cloned: apply() and play() replace the
        snapshot's entries instead of changing them in place, so a shallow copy of the snapshot is a safe copy."""
        tpl = self.templates.get(id(s))
        if tpl is None or tpl[0] is not s:
            tpl = self.templates[id(s)] = (s, game.Game(s, self.prog, rng=None, boards=[]))
        g = copy.copy(tpl[1])
        g.s = dict(g.s)
        g.rng, g.perm_lost, g.cool_off_used, g.turns = rng, perm_lost, cool_off_used, 0
        if boards is not None: g.boards = boards
        return g

    def check(self):
        if time.time() > self.build_deadline: raise Timeout()

    # ---------- one line's outcomes ----------
    def line_terms(self, s, perm_lost, cool_off_used, line, depth, parent, variants=None):
        """[(prob, term)] for a line played from s; a term is (value, win) when the showdown ended, a State when the
        next turn is enumerated (depth >= 1), else a Leaf. Branches come from game.Game.apply with a scripted rng.
        variants: [(share, board)] - the sets this line stands for (same ABVs, other drinks): a leaf per set, as the
        cards their house specials give differ"""
        terms = []
        for i, o in enumerate(line.outs):
            if o[0] <= MIN_MASS: continue
            forced = mcts._forced(line, o, i)
            probe = ScriptRng()
            g = self.game(s, probe, perm_lost, cool_off_used)
            self.n_apply += 1
            res = g.apply(forced)
            if res:
                terms.append((o[0], (search.playout_value(g, res), float(search.goal_hit(g, res)))))
                continue
            # the sets this line stands for differ only in the cards their house specials give: the same outcome and
            # the same draw structure, so one probe serves them all
            by_gain = {}
            parsed = gain_parse(forced) if variants else None
            for share, board in variants or [(1.0, None)]:
                gain = forced.gain if board is None else gain_on(forced, board, parsed)
                by_gain[gain] = by_gain.get(gain, 0.0) + share
            faces = []
            for gain, share in by_gain.items():
                f = forced
                if gain != forced.gain:
                    f = advisor.Line.__new__(advisor.Line); f.__dict__.update(forced.__dict__); f.gain = gain
                faces.append((share, f))
            # Reset changes the hand before draws, including their decay: that line is a horizon leaf from the pre-draw state
            if depth == 0 or 10 in forced.cards:
                for share, f in faces:
                    key = (parent, tuple(o[1:4]), mcts._state(f), f.fam_counts)
                    leaf = self.leaves.get(key) or self.leaves.setdefault(key, Leaf(s, perm_lost, cool_off_used, f, key))
                    terms.append((o[0] * share, leaf))
                continue
            # the branch structure from the probe: random() calls are the outcome pick, Breakthrough's bonus Check (if
            # the line has one) and her pair roll; choices() calls are the base draws (all with the weights of the hand
            # before the draw phase) and, if her gauge filled, the pick among her offers
            picks = [c for c in probe.calls if c[0] == 'choices']
            draws = [c[2] for c in picks if c[1] == (1, 2, 3)]
            has_bonus = bool(forced.bonus_chance)
            has_rule = len(picks) > len(draws)   # the rule pick is a weighted choice among her offers
            bonus = [(forced.bonus_chance, 0.0), (1 - forced.bonus_chance, 1.0)] if has_bonus else [(1.0, None)]
            draw_opts = [(1.0, [])]
            for w in draws:
                tw = sum(w)
                draw_opts = [(p * wi / tw, idx + [j]) for p, idx in draw_opts for j, wi in enumerate(w) if wi > 0]
            rule_opts = [(1.0, [])]   # (probability, script): the pair roll if pairs exist, then the pick's index
            if has_rule:   # her offer is drawn after the drinks, from her intoxication then
                tmp = self.game(dict(s, fam=dict(s['fam'], cur=o[3])), ScriptRng(), perm_lost, cool_off_used)
                combos, pool, cc = tmp.rule_sources()
                rule_opts = []
                for src, share, roll in ((combos, cc if combos else 0.0, [0.0]), (pool, 1 - cc if combos else 1.0, [1.0] if combos else [])):
                    tw = sum(w for a, w in src)
                    if share <= 0 or tw <= 0: continue
                    rule_opts += [(share * w / tw, roll + [n]) for n, (a, w) in enumerate(src)]
            for share, f in faces:
                for pb, b in bonus:
                    for pd, idx in draw_opts:
                        for pr, r in rule_opts:
                            p = o[0] * share * pb * pd * pr
                            if p <= MIN_MASS: continue
                            script = [0.0] + ([b] if b is not None else []) + idx + r
                            pending = [(p, ())]
                            while pending:
                                mass, hand = pending.pop()
                                g2 = self.game(s, ScriptRng(script, hand), perm_lost, cool_off_used)
                                self.n_apply += 1
                                try:
                                    r2 = g2.apply(f)
                                except HandChoice as choice:
                                    self.check()
                                    count = choice.args[0]
                                    pending.extend((mass / count, hand + (j,)) for j in range(count))
                                    continue
                                if r2:
                                    terms.append((mass, (search.playout_value(g2, r2), float(search.goal_hit(g2, r2)))))
                                else:
                                    st = State(g2, depth)
                                    terms.append((mass, self.states.setdefault(st.key, st)))
            self.check()
        return terms

    # ---------- a whole turn from a state ----------
    def boards(self, s):
        """the set odds of a position (cached: they depend only on the drink limits and, for Astaquila, her level)"""
        import sim
        key = (repr(sim.drink_modifier(s)), s['fam']['cur'])
        b = self.board_cache.get(key)
        if b is None: b = self.board_cache[key] = search.boards_for(s, self.prog)
        return b

    def set_groups(self, st):
        """[(prob, representative board, [(share, member board)])]: sets the model plays alike share one solver call.
        The lines of a set depend on its ABVs, Amaretto and the glass-effect flag; the card a house special gives
        only changes the draws, which every member set gets separately (gain_on)"""
        groups = {}
        mult = advisor.Ctx(st.s).abv_mult   # Double / Triple: the glasses on the board carry the multiplied ABV (game.new_board)
        for p, b in self.boards(st.s):
            gk = lambda x: (x['alc'], x.get('drink_id') == advisor.AMARETTO_ID, bool(x.get('ignore_glass_effects')))
            b = sorted((dict(x, alc=x['alc'] * mult) for x in b), key=gk)   # members of a group line up glass by glass
            key = tuple(gk(x) for x in b)
            if key in groups: groups[key][0] += p; groups[key][2].append((p, b))
            else: groups[key] = [p, b, [(p, b)]]
        return [(p, b, [(q / p, m) for q, m in members]) for p, b, members in groups.values()]

    def expand(self, st):
        """the turn tree of a state: the set odds and each set's lines. Recorded only when complete."""
        if st.key in self.turns: return
        s, co = st.s, st.cool_off_used
        g = self.game(s, ScriptRng(), st.perm_lost, co)
        # Lock In / Change: the free Changes, then paid ones while the coins stay above the reserve (game.choose_board)
        free, base, coins, n_changes = g.free_changes(), g.change_base(), s.get('coins', 0), 0
        for k in range(1, free + game.PAID_CHANGES + 1):
            cost = math.floor(max(k - free, 0) * base)
            if cost and coins - cost < game.COIN_RESERVE: break
            coins -= cost; n_changes += 1
        if not self.changes: n_changes = 0
        # where the glasses stand never matters to the lines: Femme picks uniformly among the untaken glasses
        # (GA_Fam_SelectGlass), so one solver call per set. A member set's drinks still land in a random order, which
        # decides the card a drunk house special gives: its leaves spread over the six shuffles
        sets, children = [], []
        place = lambda bb, perm: [dict(bb[j], loc=(x, 0, 0), pos=i) for i, (j, x) in enumerate(zip(perm, (-26, 0, 26)))]
        ps = g.policy_state()   # the lines are scored as the simulated player scores them (the forecast's policy view)
        for p_set, b, members in self.set_groups(st):
            t1 = time.time()
            a = advisor._advise(dict(ps, glasses=place(b, (0, 1, 2)), cool_off_used=co), co, depth=1)
            self.n_advise += 1; self.advise_secs += time.time() - t1
            cands = ([a['best']] if self.policy_mode else a['all'][:self.lines_cap]) if a else []
            variants = ([(share / 6, place(m, perm)) for share, m in members for perm in itertools.permutations(range(3))]
                        if len(members) > 1 else None)
            lines = [self.line_terms(s, st.perm_lost, co, l, st.depth - 1, st.key, variants) for l in cands]
            sets.append((p_set, [(1.0, lines)]))
            children += [t for terms in lines for p, t in terms if isinstance(t, State)]
            self.check()
        self.turns[st.key] = (n_changes, sets)
        for t in children: self.expand(t)

    def cost_estimate(self, st, cap=None, n_lines=None):
        """seconds the turn tree of st should take: the sets x arrangements x (one solver call + the lines' probes;
        a line's branches are enumerated per member set when its children are enumerated too)"""
        s = st.s
        groups = self.set_groups(st)
        n_sets = len(groups)
        members = sum(len(m) for p, b, m in groups) / max(n_sets, 1)
        lines = min(n_lines or LINES_PER_SET, cap) if cap else (n_lines or LINES_PER_SET)
        n_arr = 1   # arrangements don't matter (uniform pick)
        if not self.n_advise:   # calibrate the solver's cost on one set of this position
            t1 = time.time()
            ps = self.game(s, ScriptRng(), st.perm_lost, st.cool_off_used).policy_state()
            advisor._advise(dict(ps, glasses=self.boards(s)[0][1], cool_off_used=st.cool_off_used), st.cool_off_used, depth=1)
            self.n_advise += 1; self.advise_secs += time.time() - t1
        branches = 1 + (members * 4 if st.depth > 1 else 0)   # probes, plus the enumerated branches per member set
        per_set = self.advise_secs / self.n_advise + lines * 5 * APPLY_SECS * branches
        return n_sets * n_arr * per_set

    def is_leaf(self, t):
        return isinstance(t, Leaf) or t.key not in self.turns

    def leaf_of(self, st):
        """a State whose turn was not enumerated is valued by playouts from the start of its turn"""
        if st.leaf is None:
            key = ('state', st.key)
            st.leaf = self.leaves.get(key) or self.leaves.setdefault(key, Leaf(st.s, st.perm_lost, st.cool_off_used, None, key))
        return st.leaf

    # ---------- values: (lo, hi, win) ----------
    def value(self, t, memo):
        if isinstance(t, tuple): return t[0], t[0], t[1]
        if self.is_leaf(t):
            leaf = t if isinstance(t, Leaf) else self.leaf_of(t)
            lo, hi = leaf.interval()
            return lo, hi, leaf.win()
        if t.key in memo: return memo[t.key]
        n_changes, sets = self.turns[t.key]
        vals = []   # per set: (p, lo, hi, win) with the best line of each arrangement
        for p_set, per_arr in sets:
            lo = hi = w = 0.0
            for q, lines in per_arr:
                best = max((self.terms_value(terms, memo) for terms in lines), key=_mid, default=(0.0, 0.0, 0.0))
                lo += q * best[0]; hi += q * best[1]; w += q * best[2]
            vals.append((p_set, lo, hi, w))
        e = tuple(sum(p * v[i] for p, *v in vals) for i in range(3))
        costs = [0.] * n_changes
        model = t.s.get('_forecast')
        if model and n_changes:
            g = self.game(t.s, ScriptRng(), t.perm_lost, t.cool_off_used)
            free, base, coins = g.free_changes(), g.change_base(), t.s.get('coins', 0)
            for i in range(free, n_changes):
                price = math.floor((i + 1 - free) * base)
                costs[i] = model.value('draw', coins, t.perm_lost) - model.value('draw', coins-price, t.perm_lost)
                coins -= price
        for cost in reversed(costs):
            e = (e[0] - cost, e[1] - cost, e[2])
            e = (sum(p * max(lo, e[0]) for p, lo, hi, w in vals), sum(p * max(hi, e[1]) for p, lo, hi, w in vals),
                 sum(p * (w if lo + hi >= e[0] + e[1] else e[2]) for p, lo, hi, w in vals))
        memo[t.key] = e
        return e

    def terms_value(self, terms, memo):
        lo = hi = w = 0.0
        for p, t in terms:
            a, b, c = self.value(t, memo)
            lo += p * a; hi += p * b; w += p * c
        return lo, hi, w

    def leaf_mass(self, terms, seen, memo):
        """probability of running past the horizon from these terms (and per leaf key, into seen)"""
        tot = 0.0
        for p, t in terms:
            if isinstance(t, tuple): continue
            if self.is_leaf(t):
                leaf = t if isinstance(t, Leaf) else self.leaf_of(t)
                seen[leaf.key] = seen.get(leaf.key, 0.0) + p; tot += p; continue
            key = ('mass', t.key)
            if key not in memo:
                n_changes, sets = self.turns[t.key]
                m, inner = 0.0, {}
                for p_set, per_arr in sets:
                    for q, lines in per_arr:
                        if not lines: continue
                        best = max(lines, key=lambda terms: _mid(self.terms_value(terms, memo)))
                        sub = {}
                        m += p_set * q * self.leaf_mass(best, sub, memo)
                        for k, v in sub.items(): inner[k] = inner.get(k, 0.0) + p_set * q * v
                memo[key] = (m, inner)
            m, inner = memo[key]
            for k, v in inner.items(): seen[k] = seen.get(k, 0.0) + p * v
            tot += p * m
        return tot

    # ---------- the solve ----------
    def solve(self, a):
        """[(line, lo, hi, win, exact_share)] for the solver's lines, best first"""
        root = [(l, self.line_terms(self.base, 0, self.cool_off_used, l, self.depth - 1, 'root')) for l in a['all']]
        # the next turn's trees, the likeliest positions first; what does not fit the build time stays a leaf
        mass = {}
        for l, terms in root:
            for p, t in terms:
                if isinstance(t, State): mass[t.key] = max(mass.get(t.key, 0.0), p)
        order = sorted(mass, key=lambda k: -mass[k])
        covered, left = 0.0, self.build_deadline - time.time()
        # every line of a later set is a candidate when that fits the build time, else the solver's top lines
        n_lines = len(a['all'])
        if sum(self.cost_estimate(self.states[k], None, n_lines) for k in order) <= left: self.lines_cap = None
        max_build = self.t0 + (self.max_deadline - self.t0) * BUILD_SHARE
        total = max(sum(mass.values()), 1e-9)
        for key in order:
            st = self.states[key]
            est = self.cost_estimate(st, self.lines_cap, n_lines)
            if est > left:
                # short of the coverage the solver needs: the build may run on towards the decision's ceiling
                if covered / total >= MIN_COVER or time.time() + est > max_build: break
                self.build_deadline = max_build
                left = max_build - time.time()
            t1 = time.time()
            try:
                self.expand(st)
            except Timeout:
                if covered / total >= MIN_COVER or self.build_deadline >= max_build: break
                self.build_deadline = max_build   # the same: run on towards the ceiling for the coverage
                left = max_build - time.time()
                try:
                    self.expand(st)
                except Timeout:
                    break
            self.log.append((mass[key], est, time.time() - t1))
            left -= est; covered += mass[key]
        self.covered = covered / max(sum(mass.values()), 1e-9) if mass else 1.0
        self.build_secs = time.time() - self.t0
        if self.depth > 1 and self.covered < MIN_COVER: raise Timeout()   # the turn ahead would mostly be missing: playouts do better
        # the leading line must mostly end within the horizon, else playouts do better than a wide interval
        memo = {}
        lead = max(root, key=lambda r: _mid(self.terms_value(r[1], memo)))
        self.share = 1 - self.leaf_mass(lead[1], {}, memo)
        if self.share < MIN_SHARE: raise Timeout()
        # playouts only while the best line is not settled, on the leaf with the most open mass
        last = 0.0
        while time.time() + last < self.max_deadline:   # past the base budget only while rivals remain (checked below)
            t_iter = time.time()
            memo = {}
            vals = [(l, terms) + self.terms_value(terms, memo) for l, terms in root]
            best = max(vals, key=lambda v: v[2] + v[3])
            rivals = [v for v in vals if v is not best and v[3] > best[2] + EPS]
            if not rivals: break
            # past the base budget only while a rival could still beat the best by a margin worth the wait (as mcts)
            if time.time() + last > self.deadline and not any(v[3] > best[2] + CLOSE_STAKES for v in rivals): break
            need = {}
            for v in [best] + rivals: self.leaf_mass(v[1], need, memo)
            if not need: break
            width = lambda k: (lambda lo, hi: hi - lo)(*self.leaves[k].interval())
            k = max(need, key=lambda k: need[k] * width(k))
            if need[k] * width(k) < EPS: break
            for _ in range(PLAYOUT_BATCH):
                if time.time() > self.deadline: break
                self.playout(self.leaves[k])
            last = time.time() - t_iter
        memo, out = {}, []
        for l, terms in root:
            lo, hi, w = self.terms_value(terms, memo)
            out.append((l, lo, hi, w, 1 - self.leaf_mass(terms, {}, memo)))
        out.sort(key=lambda r: -(r[1] + r[2]))
        return out

    def playout(self, leaf):
        if leaf.boards is None: leaf.boards = self.boards(leaf.s)
        g = self.game(leaf.s, random.Random(self.seed * 100003 + len(leaf.vals)), leaf.perm_lost, leaf.cool_off_used, boards=leaf.boards)
        r = (g.apply(leaf.forced) if leaf.forced is not None else None) or g.play()
        leaf.vals.append(search.playout_value(g, r)); leaf.wins += search.goal_hit(g, r)


def best_move(s, prog, cool_off_used=0, budget=BUDGET, seed=7, depth=DEPTH, a=None, policy_mode=False, changes=True,
              max_budget=None):
    """same shape as mcts.best_move: (advise() result with 'best' set, [(line, win rate, value)]), or None when even
    this turn's outcomes do not fit the budget (the caller then falls back to the playout search)"""
    t0 = time.time()
    s = dict(s, goal=advisor.default_goal(s), _forecast=search.runmodel.for_state(s, prog))
    # the lines come from the one-turn solver: its two-turn scores are only a tie-break here, and with a big hand
    # the two-turn enumeration alone can take seconds
    a = a or advisor._advise(dict(s), cool_off_used=cool_off_used, depth=1)
    if not a: return None
    sv = Solver(s, prog, cool_off_used, budget=budget - (time.time() - t0), depth=depth, seed=seed, policy_mode=policy_mode,
                changes=changes, max_budget=max_budget)
    try:
        res = sv.solve(a)
    except Timeout:
        return None
    # a quick second turn with paths still open: try a third turn in the time left (kept only if it completes)
    left = budget - (time.time() - t0)
    if depth < DEPTH_MAX and sv.covered >= 1.0 and res[0][4] < 0.999 and left > 4 * sv.build_secs:
        sv3 = Solver(s, prog, cool_off_used, budget=left, depth=depth + 1, seed=seed, policy_mode=policy_mode, changes=changes,
                     max_budget=max_budget)
        try:
            res3 = sv3.solve(a)
            if sv3.covered >= MIN_COVER: sv, res, depth = sv3, res3, depth + 1
        except Timeout:
            pass
    # the solver's own ranking breaks ties: a['all'] is sorted by score, so its first line within EPS of the top wins
    top = _mid(res[0][1:3])
    lead = next(r for r in sorted(res, key=lambda r: -r[0].score) if _mid(r[1:3]) >= top - 2 * EPS)
    rows = [(r[0], r[3], _mid(r[1:3]) / 2) for r in res]
    notes = [x for x in advisor.move_notes(a['ctx'], lead[0]) if 'chance this finishes' not in x]
    notes.insert(0, search.rate_note(s, lead[3]) + f" (exact {depth} turns ahead, {lead[4]:.0%} of the paths settled)")
    expanded = sum(1 for st in sv.states.values() if st.key in sv.turns)
    stats = dict(method='endgame', depth=depth, exact_share=lead[4], interval=(lead[1], lead[2]), states=len(sv.states),
                 lines_cap=sv.lines_cap, build_secs=sv.build_secs,
                 expanded=expanded, covered=sv.covered, leaves=len(sv.leaves), advise_secs=sv.advise_secs, playouts=sum(len(f.vals) for f in sv.leaves.values()),
                 advise_calls=sv.n_advise, apply_calls=sv.n_apply, secs=time.time() - t0)
    return dict(a, best=lead[0], playouts=rows, notes=notes, search=stats, exact=res), rows
