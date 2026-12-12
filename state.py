"""Reads the live game state from the running game (read-only).

snapshot()  fast, every overlay tick: phase/turn, both drinkers, glasses, hand, active Femme rules, buffs.
progress()  slower, every few seconds: souls, soul bonuses, card ranks, unlocked drinks/cards, keys,
            wins, LEVEL, Femme's next rule, trick restrictions."""
import json, re, struct
from ue import UE
from reflect import Reflect


LAST_PROGRESS = None

# ---------- Heaven or Hell coin (exact, from the game's code and assets) ----------
# GA_SkillEffect_SelectGlass_ChangeDrinkByCoinflip waits for your next input, then reads WB_CoinFlip.IsCurrentFront?:
# front (Water, DA_Drink_0030) when the flipbook Counter is 0-5 or >= 15, else back (Hellspirytus, DA_Drink_0040).
# Nothing random: the face is fixed by the moment you press (RandomBool only if the flipbook asset failed to load).
# WB_PaperFlipbook: Counter = the frame on screen + 1; it steps every 1/FramesPerSecond (a latent Delay, so each step
# lasts a whole number of game frames) and wraps from 18 back to 1. All coin flipbooks have 18 frames (FrameRun 1).
# The card's rank sets the flipbook (RotateSpeedPercent 100/50/25/10 -> EBCS_CoinFlipAnimation Level100/50/25/Other,
# DefaultGame.ini BCS_CoinFlipAssetSettings): PF_COINFLIP_A_1212_0/_1/_2/_3 at 60/40/24/12 fps (Default: 24).
# Each face holds 9 of the 18 frames: 150 ms at rank 1, 225 ms at rank 2, 375 ms at rank 3, 750 ms at rank 4.
COIN_FRAMES = 18
COIN_FPS = {'Default': 24, 'Level100': 60, 'Level50': 40, 'Level25': 24, 'LevelOther': 12}
COIN_RANK_FPS = (60, 40, 24, 12)   # by card rank 1-4
COIN_LEAD = 0.25   # seconds from the PRESS NOW cue to the game reading your key: your reaction plus the overlay's lag


def coin_front(counter):
    """WB_CoinFlip.IsCurrentFront?: InRange(Counter, 0, 5) or Counter >= 15"""
    return 0 <= counter <= 5 or counter >= 15


def coin_face(counter):
    return 'Water' if coin_front(counter) else 'Hellspirytus'


def coin_fps(anim):
    """nominal frame rate of the coin flipbook from WB_CoinFlip.CoinFlipAnimation (an enum name or its index)"""
    if isinstance(anim, int): anim = ('Default', 'Level100', 'Level50', 'Level25', 'LevelOther')[anim] if 0 <= anim <= 4 else None
    name = str(anim or '').split(':')[-1]
    return COIN_FPS.get(name, COIN_FPS['Level100'])


def coin_rate(changes):
    """frames per second measured from [(time, Counter)] at each change; None until 6 changes over 0.15 s"""
    if len(changes) < 6 or changes[-1][0] - changes[0][0] < 0.15: return None
    steps = 0
    for (_, a), (_, b) in zip(changes, changes[1:]):
        steps += (b - a) % COIN_FRAMES or COIN_FRAMES
    return steps / (changes[-1][0] - changes[0][0])


def coin_press_now(counter, since, want, fps, lead=COIN_LEAD, margin=2.5):
    """True when a press `lead` seconds from now lands within `margin` frames of the middle of the wanted face's
    9 frames (frames 14..17,0..4 show Water, 5..13 Hellspirytus; frame = Counter - 1).
    counter: Counter now, since: seconds since it changed, fps: flipbook steps per second"""
    pos = (max(counter, 1) - 1) + (since + lead) * fps
    centre = 0.5 if want == 'Water' else 9.5
    return abs((pos - centre + COIN_FRAMES / 2) % COIN_FRAMES - COIN_FRAMES / 2) <= margin


class Offsets:
    """Property offsets looked up by name through Unreal reflection."""
    def __init__(self, u):
        self.u = u
        self._cache = {}

    def cls(self, name):
        if name not in self._cache:
            c = self.u.find(name, 'Class') or self.u.find(name)
            if not c: return (0, {})   # not loaded yet (Blueprint classes load late): look again next time
            self._cache[name] = (c, {n: o for n, o, s, f, cl in self.u.props(c)})
        return self._cache[name]

    def __call__(self, clsname, prop):
        return self.cls(clsname)[1][prop]


def ability_name(cls_name):
    return (cls_name or '?').replace('class ', '').replace('BCS_FamSkillAbility_', '') \
        .replace('GA_FamSkillEffect_', '').removesuffix('_C')


class State:
    CLASSES = ('BCS_MainGameSubsystem', 'BCS_PlayerProgressSubsystem', 'BCS_SoulSubsystem', 'BCS_Drinker',
               'BCS_DrinkerStatusComponent', 'BCS_GlassPlacementHandler', 'BCS_Glass', 'BCS_DrinkDataAsset',
               'BCS_SkillItemDataAsset', 'BCS_FamSkillItemDataAsset', 'BCS_BartenderSelectGlassAlgorithmDataAsset',
               'SceneComponent', 'Actor', 'BCS_SkillEffect', 'BCS_SkillEffect_ActivateDirectorAbility_Fam')

    def __init__(self):
        self.u = UE(); self.p = self.u.p
        self.o = Offsets(self.u)
        for c in self.CLASSES: self.o.cls(c)
        self.r = Reflect(self.u, expand=lambda cn, o: 'Effect' in cn and 'DataAsset' not in cn)
        self.sub = self.prog = self.souls = None
        self.reroll_ga = None
        self._icon_cache = {}
        self._rule_cache = {}

    # ---------- object discovery ----------
    def _isa(self, c, target):
        for _ in range(24):
            if not c: return False
            if c == target: return True
            c = self.p.u64(c + 0x40)
        return False

    def _valid(self, o, clsname):
        return bool(o) and self._isa(self.u.cls(o), self.o.cls(clsname)[0])

    def locate(self):
        ms, pg, sl = (self.o.cls(n)[0] for n in ('BCS_MainGameSubsystem', 'BCS_PlayerProgressSubsystem', 'BCS_SoulSubsystem'))
        self.sub = self.prog = self.souls = None
        for i, o in self.u.objects():
            c = self.u.cls(o)
            if c not in (ms, pg, sl): continue
            if (self.u.fname(o + 0x18) or '').startswith('Default__'): continue
            if c == ms:
                if self.p.u64(o + self.o('BCS_MainGameSubsystem', 'GlassPlacementHandler')): self.sub = o
            elif c == pg: self.prog = o
            else: self.souls = o

    def ensure(self):
        if not (self._valid(self.sub, 'BCS_MainGameSubsystem') and self._valid(self.prog, 'BCS_PlayerProgressSubsystem')):
            self.locate()
        return bool(self.sub and self.prog)

    # ---------- helpers ----------
    def name(self, o):
        return self.u.fname(o + 0x18) if o else None

    def tarray(self, a):
        d, n = self.p.u64(a), self.p.i32(a + 8)
        if not d or n <= 0 or n > 256: return []
        raw = self.p.read(d, 8 * n) or b''
        return [struct.unpack_from('<Q', raw, 8 * i)[0] for i in range(len(raw) // 8)]

    def icon(self, asset, cls):
        return self.name(self.p.u64(asset + self.o(cls, 'Icon'))) or ''   # not cached: addresses get reused after unloads

    def flag(self, a):
        return bool((self.p.read(a, 1) or b'\0')[0] & 1)

    def drinker(self, d):
        if not d: return None
        st = self.p.u64(d + self.o('BCS_Drinker', 'DrinkerStatus'))
        S = lambda k: st + self.o('BCS_DrinkerStatusComponent', k)
        buffs = []
        for e in self.tarray(S('DrinkResultEffects')):
            v = self.r.dump(e, 1)
            buffs.append({'effect': v.get('_class', '?').removeprefix('BP_SkillEffect_').removesuffix('_C'),
                          'value': v.get('Value'), 'source': v.get('OwnerSkillItem')})
        hist = self.r.value_of(st, 'BCS_DrinkerStatusComponent', 'DrinkHistory', depth=0) or {}
        return dict(cur=self.p.i32(S('AlcoholCurrent')), max=self.p.i32(S('AlcoholMax')),
                    level=self.p.i32(S('Level')), busted=self.flag(S('bBusted')),
                    glasses_drunk=sum(len(v.get('Drinks', [])) for v in hist.values() if isinstance(v, dict)),
                    total_consumed=self.p.i32(S('TotalAlcoholConsumed')), buffs=buffs)

    # ---------- snapshot ----------
    def snapshot(self):
        s = self._snapshot()
        self._heartbeat(s)
        return s

    def _heartbeat(self, s):
        # every 5 s: one line in logs/heartbeat.txt saying the overlay is reading the game and what it sees
        import time, os
        if time.time() - getattr(self, '_hb', 0) < 5: return
        self._hb = time.time()
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'logs', 'heartbeat.txt'), 'w') as f:
                f.write(f"{time.strftime('%H:%M:%S')} " + ('no game state' if not s else
                        f"placing={s['placing']} glasses={len(s['glasses'])} turn={s['turn']} offer={s['rule_offer_open']}"))
        except OSError: pass

    def _snapshot(self):
        if not self.ensure(): return None
        p, O = self.p, self.o
        sub, prog = self.sub, self.prog
        M = lambda k: sub + O('BCS_MainGameSubsystem', k)
        G = lambda k: prog + O('BCS_PlayerProgressSubsystem', k)
        player, fam = p.u64(M('Player')), p.u64(M('Bartender'))
        s = dict(
            phase=p.i32(M('CurrentPhase')), turn=p.i32(M('CurrentTurn')),
            rule_gauge=p.i32(M('FamRuleGauge')),
            reverse_select=self.flag(M('bIsReverseGlassSelect')),
            coin_gain_mult=p.f32(M('CoinGainedMultiplier')), coin_use_mult=p.f32(M('CoinUsedMultiplier')),
            player=self.drinker(player), fam=self.drinker(fam),
            coins=p.i32(G('CurrentCoins')), lives=p.i32(G('CurrentLP')), player_level=p.i32(G('CurrentPlayerLevel')),
            xp=p.i32(G('CurrentTotalXP')), game_level=p.i32(G('CurrentGameLevel')), round=p.i32(G('CurrentRound')),
            hand_limit=p.i32(G('BaseHandLimit')),
        )
        # Femme's rules: the rule assets in CurrentFamSkills are what the game shows. (RunningSkillEffects keeps old
        # effects with bIsActive still set after a rule ends, so it can't be trusted.)
        eff, names = [], []
        for f in self.tarray(M('CurrentFamSkills')):
            # keyed by address + asset name: an unloaded rule's address can be reused by a different rule
            key = (f, self.name(f))
            if key not in self._rule_cache:
                d = self.r.dump(f, 6)
                ab = []
                for sd in (d.get('SkillDataMap') or {}).values():
                    for rk in (sd.get('RankDataMap') or {}).values():
                        for e in rk.get('SkillEffects') or []:
                            if isinstance(e, dict) and e.get('FamAbilityClass'):
                                ab.append((ability_name(e['FamAbilityClass'].split(' <')[0]), round(e.get('EventMagnitude') or 0, 3)))
                self._rule_cache[key] = (d.get('ItemName') or d.get('_name'), ab)
            nm, ab = self._rule_cache[key]
            names.append(nm); eff += ab
        s['fam_effects'] = eff
        s['fam_rules'] = names
        # Femme's "change the rule?" screen is up while this game-state ability runs
        s['rule_offer_open'] = self.ability_active('GA_MainGameState_SuggestChangeRules_C')
        if s['rule_offer_open']:   # read the offered rule right now, not from the slower progress() poll
            ref = lambda x: x.split(' <')[0] if isinstance(x, str) else x
            s['offer'] = (ref(self.r.value_of(sub, 'BCS_MainGameSubsystem', 'LastSuggestedFamSkill')),
                          ref(self.r.value_of(sub, 'BCS_MainGameSubsystem', 'LastSuggestedFamSkillPartner')))
        tr = self.r.value_of(sub, 'BCS_MainGameSubsystem', 'TrickUseRestriction') or {}
        s['trick_restriction'] = tr
        s['first_used_trick'] = p.i32(M('FirstUsedTrickSkillItemID'))
        s['drink_draw'] = self.r.value_of(sub, 'BCS_MainGameSubsystem', 'DrinkDrawModifier', depth=1) or {}
        # hand
        hand = []
        for it in self.tarray(G('CurrentSkillItems')):
            I = lambda k: it + O('BCS_SkillItemDataAsset', k)
            icon = self.icon(it, 'BCS_SkillItemDataAsset')
            m = re.search(r'LEVEL(\d)', icon)
            ranks = self.r.value_of(it, 'BCS_SkillItemDataAsset', 'RankRequiredAlcohol') or []
            hand.append(dict(id=p.i32(I('SkillItemID')), icon=icon, level=int(m.group(1)) if m else 1,
                             req=p.i32(I('RequiredAlcohol')), rank_req=ranks,
                             req_relative=(p.read(I('RankRequiredAlcoholMode'), 1) or b'\0')[0] == 1,
                             sealed=self.flag(I('bIsSealed')), facedown=self.flag(I('bIsFaceDown'))))
        s['hand'] = hand
        # glasses
        glasses = []
        gph = p.u64(M('GlassPlacementHandler'))
        for g in self.tarray(gph + O('BCS_GlassPlacementHandler', 'GlassesOnBoard')) if gph else []:
            d = p.u64(g + O('BCS_Glass', 'DrinkData'))
            if not d: continue
            D = lambda k: d + O('BCS_DrinkDataAsset', k)
            sel, plc = p.u64(g + O('BCS_Glass', 'SelectedBy')), p.u64(g + O('BCS_Glass', 'PlacedBy'))
            who = lambda x: None if not x else ('player' if x == player else ('fam' if x == fam else self.name(x)))
            rc = p.u64(g + O('Actor', 'RootComponent'))
            flags = p.read(g + O('BCS_Glass', 'bIsOpenedToPlayer'), 3) or b'\0\0\0'
            glasses.append(dict(
                drink_id=p.i32(D('DrinkID')), icon=self.icon(d, 'BCS_DrinkDataAsset'),
                alc=p.i32(D('Alcohol')), final=p.i32(D('FinalAlcohol')), result=p.i32(D('ResultAlcohol')),
                blessings=p.i32(D('AppliedBlessingCount')), mult=p.f32(g + O('BCS_Glass', 'EffectToDrink')),
                ignore_glass_effects=self.flag(D('bIgnorePerGlassAlcoholEffects')),
                follows_fam=self.flag(D('bAlcoholFollowsBartender')),
                selected_by=who(sel), placed_by=who(plc),
                opened=bool(flags[0] & 1), known_player=bool(flags[1] & 1), known_fam=bool(flags[2] & 1),
                loc=struct.unpack('<ddd', p.read(rc + O('SceneComponent', 'RelativeLocation'), 24)) if rc else None))
        s['glasses'] = glasses
        # glasses are shuffled after Lock In; position advice is only right once all three sit in their final spots
        # (x = -26 / 0 / 26, y ~ -140). Mid-shuffle positions once made the panel say 'take LEFT' over the wrong glass.
        xs = sorted(round(g['loc'][0]) for g in glasses if g.get('loc'))
        s['board_settled'] = not glasses or (len(set(xs)) == len(xs) and all(x in (-26, 0, 26) for x in xs)
                                              and all(g['loc'][1] < -100 for g in glasses if g.get('loc')))
        s['player']['board_settled'] = s['board_settled']   # part of the overlay's redraw key, so advice updates when they land
        # cards whose effect resolved in THIS showdown (MainGameSubsystem+0x2e0, cleared at every showdown start incl.
        # a retry); a win with Pukey Kiss (9) in it grants the Goddess Fragment (KeyItemSpitOnWin, game code)
        d, n = p.u64(sub + 0x2e0), p.i32(sub + 0x2e8)
        s['used_tricks'] = [p.i32(d + 4 * i) for i in range(n)] if d and 0 < n < 64 else []
        s['kiss_done'] = 9 in s['used_tricks']
        # before Lock In the three drinks sit on the shelf (DrinkDeck); Change/Lock In is decided here
        # the shelf screen: board empty, a fresh 3-drink deck, and this turn's PlayDrinkToBoard ability running
        # (the game makes a new instance of it every turn; live_all() finds the running one)
        s['placing'] = not glasses and self.ability_active('GA_MainGameState_PlayDrinkToBoard_C')
        s['deck'] = []
        deck = self.tarray(M('DrinkDeck'))
        # whole deck (drink id, ABV) in order - logged to learn whether upcoming sets can be predicted
        s['deck_all'] = [(p.i32(d + O('BCS_DrinkDataAsset', 'DrinkID')), p.i32(d + O('BCS_DrinkDataAsset', 'Alcohol')))
                         for d in deck[:12]]
        if len(deck) == 3:
            # MakeDuplicatedDrinkDataAsset (4df2b9b) assigns a fresh integer ID
            # per copy. RerollCount advances while the old shelf is still visible.
            offset = O.cls('BCS_DrinkDataAsset')[1].get('ID')
            if offset is not None:
                ids = [p.i32(d + offset) for d in deck]
                if len(set(ids)) == 3:
                    s['deck_instance_ids'] = ids
        if s['placing'] and len(deck) == 3:
            # Keep Change and its draw inputs together. The slower progress read
            # can still describe the previous shelf, even for an identical roll.
            s['shelf_reroll'] = self.reroll()
            if self._valid(self.souls, 'BCS_SoulSubsystem'):
                totals = self.r.value_of(self.souls, 'BCS_SoulSubsystem', 'ActiveRoundTotals', depth=1) or {}
                if 'SpecialDrinkRateMultipliers' in totals:
                    s['drink_draw']['SpecialDrinkRateBoosts'] = list(totals['SpecialDrinkRateMultipliers'].items())
            for d in deck:
                D = lambda k: d + O('BCS_DrinkDataAsset', k)
                s['deck'].append(dict(drink_id=p.i32(D('DrinkID')), alc=p.i32(D('Alcohol')),
                                      ignore_glass_effects=self.flag(D('bIgnorePerGlassAlcoholEffects'))))
        return s

    def live_all(self, cls_name):
        """all live (non-default) instances of a Blueprint class. The game makes new instances each turn while old
        ones linger, so the lists are refreshed every 2 s - in ONE pass over the object array for every watched
        class (a pass costs ~0.1 s, so it must not run per class or per frame)."""
        import time
        classes = self.__dict__.setdefault('_live_cls', {})
        objs = self.__dict__.setdefault('_live_objs', {})
        miss = self.__dict__.setdefault('_live_miss', {})
        if classes.get(cls_name) and time.time() - miss.get(('ok', cls_name), 0) > 1:
            # Blueprint classes are unloaded and loaded again at a new address between showdowns: check once a second
            miss[('ok', cls_name)] = time.time()
            if not self.r.alive(classes[cls_name], cls_name): classes[cls_name] = 0; objs[cls_name] = []
        if not classes.get(cls_name) and time.time() - miss.get(cls_name, 0) > 2:
            # Blueprint classes load only when the game first needs them (e.g. the first showdown after launch),
            # so a miss is retried every 2 s instead of being remembered
            classes[cls_name] = self.u.find(cls_name, 'BlueprintGeneratedClass') or                 self.u.find(cls_name, 'WidgetBlueprintGeneratedClass') or 0
            miss[cls_name] = time.time()
            if classes[cls_name]: self._live_scan = 0
        c = classes.get(cls_name)
        if not c: return []
        mine = objs.get(cls_name, [])
        valid = all(self.r.alive(o) and self.u.cls(o) == c for o in mine)
        if valid and mine and any(self.r.value_of(o, cls_name, 'bIsActive') for o in mine): return mine   # still running
        if valid and time.time() - getattr(self, '_live_scan', 0) < 2: return mine
        want = {v: k for k, v in classes.items() if v}
        found = {k: [] for k in classes}
        for i, x in self.u.objects():
            k = want.get(self.u.cls(x))
            if k and not (self.name(x) or '').startswith('Default__'): found[k].append(x)
        objs.update(found)
        self._live_scan = time.time()
        return objs.get(cls_name, [])

    def live(self, cls_name):
        """the live instance of a Blueprint class: the active one if any, else the newest"""
        objs = self.live_all(cls_name)
        act = [o for o in objs if self.r.value_of(o, cls_name, 'bIsActive')]
        return (act or objs[-1:] or [0])[0]

    def ability_active(self, cls_name):
        return any(self.r.value_of(o, cls_name, 'bIsActive') for o in self.live_all(cls_name))

    def coin(self):
        """Heaven or Hell coin while it spins: {'front', 'frame', 'since', 'fps', 'face'} or None.
        frame is WB_PaperFlipbook.Counter, since the seconds since it last changed, fps the measured frame rate
        (the flipbook's nominal rate until enough frames were seen). See coin_front / coin_press_now."""
        if not self.ability_active('GA_SkillEffect_SelectGlass_ChangeDrinkByCoinflip_C'): return None
        cls = 'WB_CoinFlip_C'
        ws = self.live_all(cls)
        if not ws: return None
        w = ws[-1]
        V = lambda o, cn, k: self.r.value_of(o, cn, k)
        if V(w, cls, 'bUseFallbackResult'):   # the flipbook failed to load: the game rolled RandomBool already
            front = bool(V(w, cls, 'bFallbackFront'))
            return {'front': front, 'frame': None, 'since': 0.0, 'fps': None, 'face': 'Water' if front else 'Hellspirytus'}
        fo = self.p.u64(w + self.o(cls, 'WB_PaperFlipbook_C_0'))
        if not fo: return None
        n = self.p.i32(fo + self.o('WB_PaperFlipbook_C', 'Counter'))
        import time
        now = time.time()
        hist = self.__dict__.get('_coin_hist')
        if not hist or hist[0] != w: hist = self._coin_hist = [w, []]
        if not hist[1] or hist[1][-1][1] != n: hist[1].append((now, n))
        changes = hist[1]
        since = now - changes[-1][0]
        # a coin that has not moved for 0.3 s is not spinning (the widget is being torn down)
        if since > 0.3: return None
        try: anim = V(w, cls, 'CoinFlipAnimation')
        except Exception: anim = None
        fps = coin_rate(changes) or coin_fps(anim)
        return {'front': coin_front(n), 'frame': n, 'since': since, 'fps': fps, 'face': coin_face(n)}

    def reroll(self):
        """live drink-Change state: {'cost': next Change cost, 'count': Changes made this turn} or None"""
        self.reroll_ga = self.live('GA_MainGameState_PlayDrinkToBoard_C')
        if not self.reroll_ga: return None
        V = lambda k: self.r.value_of(self.reroll_ga, 'GA_MainGameState_PlayDrinkToBoard_C', k)
        cost, count = V('RerollCost'), V('RerollCount')
        if not isinstance(cost, int) or not isinstance(count, int): return None
        return {'cost': cost, 'count': count}

    def progress(self):
        """Slower read of everything that changes between showdowns."""
        if not self.ensure(): return None
        V = lambda o, c, k, d=0: self.r.value_of(o, c, k, depth=d)
        prog, sub = self.prog, self.sub
        P = 'BCS_PlayerProgressSubsystem'
        ref = lambda x: x.split(' <')[0] if isinstance(x, str) else x
        out = {k: V(prog, P, k) for k in (
            'CurrentGameLevel', 'CurrentRound', 'ClearedRound', 'CurrentLevelWinCount', 'CurrentCoins', 'CurrentLP',
            'CurrentMaxLP', 'CurrentPlayerLevel', 'CurrentTotalXP', 'CurrentAlcoholMax', 'PersistentAlcoholMaxBonus',
            'BaseHandLimit', 'CurrentSoulCapacity', 'CurrentSoulVariety', 'InitialActiveTrickCount',
            'InitialActiveTrickCountBonus', 'SkillItemRanks', 'CurrentRunAlcoholConsumed', 'bStartNewGame',
            'bStartFromRetry', 'bIsMultipleOfTenRound')}
        # Unreflected progression/mode flags (exact offsets from PlayerProgressSubsystem / MainGameSubsystem / SoulSubsystem)
        out['bFamInRoom'] = self.flag(prog + 0x25c)
        out['OneNightCount'] = self.p.i32(prog + 0x260)
        out['ChallengeHighestInternalLevel'] = self.p.i32(prog + 0x1d8)
        ch_l4_round = self.p.i32(prog + 0x1dc)
        ch_l4_flag = self.flag(prog + 0x1e0)
        out['IsChallengeLevel4Battle'] = (
            (out.get('CurrentGameLevel') or 0) >= 5
            and ch_l4_flag
            and ch_l4_round == (out.get('CurrentLevelWinCount') or 0) + 1
        )
        out['bBarDrinkBonusPending'] = self.flag(sub + 0x668)
        # Growth-screen Retry mode, set by the ending scripts' *OnRetry commands (4e0f850, 4e0f8b0, 4e0fd70, 4e0f8e0)
        # and read by ResetProgressForNewGame (4e10760): continue level, last battle, from search, previous search,
        # the search snapshot, and the Challenge slot
        out['RetryContinueLevel'] = self.p.i32(prog + 0x1b0)
        out['bRetryFromLastBattle'] = self.flag(prog + 0x1b4)
        out['bRetryFromSearch'] = self.flag(prog + 0x1b6)
        out['bRetryFromPreviousSearch'] = self.flag(prog + 0x1b8)
        out['bRetrySnapshot'] = bool(self.p.u64(prog + 0x1c8))
        out['bChallengeSlot'] = self.flag(prog + 0x3f0)
        out['UnlockedDrinks'] = [ref(x) for x in V(prog, P, 'UnlockedDrinks') or []]
        out['UnlockedSkillItems'] = [ref(x) for x in V(prog, P, 'UnlockedSkillItems') or []]
        if self.souls and self._valid(self.souls, 'BCS_SoulSubsystem'):
            S = 'BCS_SoulSubsystem'
            for k in ('AcquiredSoulCounts', 'OwnedKeyItemIDs', 'EverAcquiredKeyItemIDs', 'PendingNextRoundSoulIDs',
                      'CachedPassiveTotals', 'ActiveRoundTotals'):
                out[k] = V(self.souls, S, k, 1)
            out['LevelAdvanceApproved'] = self.flag(self.souls + 0x31a)
        M = 'BCS_MainGameSubsystem'
        out['NextFamRule'] = ref(V(sub, M, 'PendingNextFamSkill'))
        out['LastSuggestedFamRule'] = ref(V(sub, M, 'LastSuggestedFamSkill'))
        out['NextFamRulePartner'] = ref(V(sub, M, 'PendingNextFamSkillPartner'))
        out['LastSuggestedFamRulePartner'] = ref(V(sub, M, 'LastSuggestedFamSkillPartner'))
        out['CoolOffAlcoholOverride'] = V(sub, M, 'CoolOffAlcoholOverride')
        out['Reroll'] = self.reroll()
        self._index = None
        out['Search'] = self.search()
        # WB_GameOver is the growth screen. After an ending (GA_MainGameState_GameOver, @ShowGrowthScreen) it has the
        # Title / Retry choice; after a plain level-up it is bLevelUpOnly. bHideRetryButton: title only.
        gw = next((o for n, o in (self._index or {}).items() if n.startswith('WB_GameOver_C_')), 0)
        G = 'BCS_GrowthScreenWidget'
        out['GrowthScreen'] = bool(gw) and not self.r.value_of(gw, G, 'bLevelUpOnly')
        out['bHideRetryButton'] = bool(gw) and bool(self.r.value_of(gw, G, 'bHideRetryButton'))
        if out['Search'] and out['Search'].get('bar_drink_used') is not None:
            out['BarDrinkUsed'] = out['Search']['bar_drink_used']
        save = V(prog, P, 'SaveData')
        so = self._obj_named(save.split(' <')[0]) if isinstance(save, str) else 0
        self._index = None
        out['AchievedEndingIDs'] = self.r.value_of(so, 'BCS_SaveGame', 'AchievedEndingIDs') if so else None
        out['EndingIDsReachedThisRun'] = self.r.value_of(so, 'BCS_SaveGame', 'EndingIDsReachedThisRun') if so else None
        diff = self.r.value_of(so, 'BCS_SaveGame', 'Difficulty') if so else None
        diff = self.r.enum_label('EBCS_Difficulty', diff)
        out['Difficulty'] = diff
        out['challenge'] = (out.get('CurrentGameLevel') or 0) >= 5
        out['hard'] = (isinstance(diff, str) and 'hard' in diff.lower()) or out['challenge']
        global LAST_PROGRESS
        LAST_PROGRESS = out   # shared with the planner (unlocked drinks, hand limit) without passing it around
        return out

    def _obj_named(self, name):
        # one pass over the object array builds a name index, reused for the rest of this progress() call
        if getattr(self, '_index', None) is None:
            self._index = {}
            for i, o in self.u.objects():
                n = self.name(o)
                if n and n[:3] in ('BP_', 'BCS', 'GA_', 'WB_'): self._index.setdefault(n, o)
        return self._index.get(name, 0)

    def search(self):
        """bar exploration between showdowns: search count and what sits at each spot (souls)"""
        self._obj_named('')
        ss = next((o for n, o in self._index.items() if n.startswith('BCS_SearchModeSubsystem_')), None)
        if not ss: return None
        souls = next((o for n, o in self._index.items() if n.startswith('BCS_SoulSubsystem_')), None)
        V = lambda o, c, k, d=0: self.r.value_of(o, c, k, depth=d)
        spots = []
        for x in V(ss, 'BCS_SearchModeSubsystem', 'InteractObjects') or []:
            nm, cn = x.split(' <')[0], x.split('<')[-1].rstrip('>')
            o = self._obj_named(nm)
            if not o: continue
            soul = V(o, cn, 'Soul DataAsset') if cn == 'BP_InteractObjectReward_C' else None
            ipd = V(o, cn, 'InteractPointData', 1) or {}
            spots.append(dict(id=V(o, cn, 'InteractPointID'), kind=cn, name=nm, soul=(soul or '').split(' <')[0] or None,
                              soul_id=None if ipd.get('SoulID') in (None, 'None') else ipd.get('SoulID'),
                              cost=ipd.get('RequiredCoin'), done=V(o, cn, 'bIsInteracted'),
                              uses_search=ipd.get('bIsSpendSearchCost')))
        cur = (V(ss, 'BCS_SearchModeSubsystem', 'CurrentInteractingObject') or '').split(' <')[0]
        return dict(assign=V(souls, 'BCS_SoulSubsystem', 'SearchAssignments', 1) if souls else None, interacting=cur,
                    won=V(ss, 'BCS_SearchModeSubsystem', 'bIsWon'), left=V(ss, 'BCS_SearchModeSubsystem', 'CurrentCanSearchCount'),
                    max=V(ss, 'BCS_SearchModeSubsystem', 'MaxSearchCount'), bar_drink_used=self.flag(ss + 0x212),
                    spots=spots)


if __name__ == '__main__':
    st = State()
    print(json.dumps({'snapshot': st.snapshot(), 'progress': st.progress()}, indent=1, ensure_ascii=False, default=str))
