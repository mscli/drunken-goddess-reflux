"""Pukey Goddess glass overlay: shows each glass's real ABV above it.
Read-only: it only reads game memory, never writes."""
import ctypes, ctypes.wintypes as wt, math, os, struct, time, traceback, tkinter as tk

LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'overlay.log')
def log(msg):
    try:
        with open(LOG, 'a', encoding='utf-8') as f: f.write(time.strftime('%H:%M:%S ') + msg + '\n')
    except OSError: pass
from ue import UE
import importlib, sys
import reflect, state as state_mod, advisor, planner, knowledge, verify, routes, souls, modes, runmodel, json, threading
State = state_mod.State
RELOADABLE = ('reflect', 'state', 'knowledge', 'modes', 'runmodel', 'advisor', 'planner', 'souls', 'routes', 'verify')

ctypes.windll.shcore.SetProcessDpiAwareness(2)
user32 = ctypes.windll.user32
VK_F8, VK_F9, VK_F10, VK_CONTROL = 0x77, 0x78, 0x79, 0x11
KEY = '#010101'           # transparent colour
LABEL_Z = -10.0           # projects onto the glass body
LIFT = 0.19               # then lift by this fraction of screen height: lands just above the "?"


class Reader:
    def __init__(self):
        self.u = UE(); p = self.u.p; u = self.u
        self.c_ms = u.find('BCS_MainGameSubsystem', 'Class')
        self.c_pcm = u.find('PlayerCameraManager', 'Class')
        ms = self._offs(self.c_ms); self.o_gph = ms['GlassPlacementHandler']
        gph = self._offs(u.find('BCS_GlassPlacementHandler', 'Class')); self.o_glasses = gph['GlassesOnBoard']
        gl = self._offs(u.find('BCS_Glass', 'Class'))
        self.o_drink, self.o_mult, self.o_root = gl['DrinkData'], gl['EffectToDrink'], gl['RootComponent']
        dd = self._offs(u.find('BCS_DrinkDataAsset', 'Class'))
        self.o_alc, self.o_bless = dd['Alcohol'], dd['AppliedBlessingCount']
        self.o_relloc = self._offs(u.find('SceneComponent', 'Class'))['RelativeLocation']
        self.o_cache = self._offs(self.c_pcm)['CameraCachePrivate'] + self._offs(u.find('CameraCacheEntry'))['POV']
        mv = self._offs(u.find('MinimalViewInfo'))
        self.mv = mv
        self.sub = self.pcm = None

    def _offs(self, cls):
        return {n: o for n, o, s, f, c in self.u.props(cls)}

    def _isa(self, c, t):
        p = self.u.p
        for _ in range(20):
            if not c: return False
            if c == t: return True
            c = p.u64(c + 0x40)
        return False

    def _valid(self, o, cls):
        return o and self._isa(self.u.cls(o), cls)

    def relocate(self):
        self.sub = self.pcm = None
        for i, o in self.u.objects():
            c = self.u.cls(o)
            if not c: continue
            n = self.u.fname(o + 0x18) or ''
            if n.startswith('Default__'): continue
            if c == self.c_ms:
                gph = self.u.p.u64(o + self.o_gph)
                if gph: self.sub = o
            elif self.pcm is None and self._isa(c, self.c_pcm):
                self.pcm = o

    def snapshot(self):
        p = self.u.p
        if not (self._valid(self.sub, self.c_ms) and self._valid(self.pcm, self.c_pcm)):
            self.relocate()
            if not (self.sub and self.pcm): return None, []
        pov = self.pcm + self.o_cache
        cam = dict(loc=struct.unpack('<ddd', p.read(pov + self.mv['Location'], 24)),
                   rot=struct.unpack('<ddd', p.read(pov + self.mv['Rotation'], 24)),
                   fov=p.f32(pov + self.mv['FOV']), ar=p.f32(pov + self.mv['AspectRatio']),
                   constrain=(p.read(pov + self.mv['bConstrainAspectRatio'], 1) or b'\0')[0] & 1)
        gph = p.u64(self.sub + self.o_gph)
        if not gph: return cam, []
        arr = p.u64(gph + self.o_glasses); n = p.i32(gph + self.o_glasses + 8)
        out = []
        for k in range(max(0, min(n, 16))):
            g = p.u64(arr + 8 * k)
            d = p.u64(g + self.o_drink); rc = p.u64(g + self.o_root)
            if not (d and rc): continue
            raw = p.read(rc + self.o_relloc, 24)
            if not raw: continue
            loc = struct.unpack('<ddd', raw)
            out.append(dict(loc=loc, alc=p.i32(d + self.o_alc), mult=p.f32(g + self.o_mult)))
        return cam, out


def project(cam, w, rect):
    l, t, W, H = rect
    pitch, yaw, roll = (math.radians(a) for a in cam['rot'])
    cp, sp, cy, sy, cr, sr = math.cos(pitch), math.sin(pitch), math.cos(yaw), math.sin(yaw), math.cos(roll), math.sin(roll)
    fwd = (cp * cy, cp * sy, sp)
    right = (sr * sp * cy - cr * sy, sr * sp * sy + cr * cy, -sr * cp)
    up = (-(cr * sp * cy + sr * sy), cy * sr - cr * sp * sy, cr * cp)
    d = [w[i] - cam['loc'][i] for i in range(3)]
    z = sum(a * b for a, b in zip(d, fwd))
    if z <= 1: return None
    # viewport (letterboxed if the camera constrains aspect)
    vw, vh, vx, vy = W, H, 0, 0
    if cam['constrain'] and cam['ar'] > 0:
        if W / H > cam['ar']: vw = H * cam['ar']; vx = (W - vw) / 2
        else: vh = W / cam['ar']; vy = (H - vh) / 2
    f = (vw / 2) / math.tan(math.radians(cam['fov']) / 2)
    x = vx + vw / 2 + sum(a * b for a, b in zip(d, right)) / z * f
    y = vy + vh / 2 - sum(a * b for a, b in zip(d, up)) / z * f
    return l + x, t + y


def game_rect(pid):
    found = []
    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(h, _):
        wp = wt.DWORD(); user32.GetWindowThreadProcessId(h, ctypes.byref(wp))
        if wp.value == pid and user32.IsWindowVisible(h):
            r = wt.RECT(); user32.GetClientRect(h, ctypes.byref(r))
            if r.right > 200: found.append((h, r.right, r.bottom))
        return True
    user32.EnumWindows(cb, 0)
    if not found: return None, None
    h, W, H = max(found, key=lambda f: f[1] * f[2])
    pt = wt.POINT(0, 0); user32.ClientToScreen(h, ctypes.byref(pt))
    return h, (pt.x, pt.y, W, H)


def main():
    # one overlay at a time: a second copy would draw a second, older panel on top
    k32 = ctypes.windll.kernel32
    k32.CreateMutexW.restype = wt.HANDLE
    main.mutex = k32.CreateMutexW(None, False, 'DrunkenGoddessRefluxOverlay')
    if k32.GetLastError() == 183:   # ERROR_ALREADY_EXISTS
        log('another overlay is already running - exiting'); return
    rd = Reader()
    import playouts
    playouts.warmup()
    st = State()
    logdir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'logs'); os.makedirs(logdir, exist_ok=True)
    root = tk.Tk(); root.overrideredirect(True); root.attributes('-topmost', True)
    root.attributes('-transparentcolor', KEY); root.config(bg=KEY)
    cv = tk.Canvas(root, bg=KEY, highlightthickness=0); cv.pack(fill='both', expand=True)
    root.update()
    hwnd = user32.GetParent(root.winfo_id())
    ex = user32.GetWindowLongW(hwnd, -20)
    user32.SetWindowLongW(hwnd, -20, ex | 0x80000 | 0x20 | 0x80 | 0x08000000)   # layered, click-through, toolwindow
    state = {'geo': None, 'on': True, 'flash': 0.0, 'f8': False, 'f9': False, 'f10': False, 'cool_off': 0, 'kiss_used': False,
             'adv': None, 'lines': [], 'panel': True, 'target': None, 'flash_text': ''}
    settings_path = os.path.join(logdir, 'settings.json')
    try:
        state.update({k: v for k, v in json.load(open(settings_path, encoding='utf-8')).items() if k in ('panel', 'target', 'on')})
    except (OSError, ValueError):
        pass

    def save_settings():
        try:
            with open(settings_path, 'w', encoding='utf-8') as f:
                json.dump({k: state[k] for k in ('panel', 'target', 'on')}, f)
        except OSError:
            pass
    bg = {}
    checker = verify.Verifier()

    def background():
        # slow reads in their own thread: progress (souls, ranks, rule offers, Change cost) and knowledge.json
        bst, last_k = None, 0
        while True:
            try:
                if bg.pop('reset', False): bst = None
                bst = bst or state_mod.State()
                bg['progress'] = bst.progress()
                if time.time() - last_k > 60:
                    last_k = time.time(); knowledge.build(bst.u); advisor.K = advisor._load_knowledge()
            except Exception:
                log('background error:\n' + traceback.format_exc()); bst = None
            time.sleep(3)
    threading.Thread(target=background, daemon=True).start()

    def outlined(x, y, txt, col, size, anchor='center'):
        for dx, dy in ((-2, 0), (2, 0), (0, -2), (0, 2), (-2, -2), (2, 2), (-2, 2), (2, -2)):
            cv.create_text(x + dx, y + dy, text=txt, fill='#000000', font=('Segoe UI Black', size), anchor=anchor)
        cv.create_text(x, y, text=txt, fill=col, font=('Segoe UI Black', size), anchor=anchor)

    def keys():
        # F8 = show/hide numbers, Ctrl+F8 = quit overlay (edge-triggered, polled so it works while the game has focus)
        down = bool(user32.GetAsyncKeyState(VK_F8) & 0x8000)
        if down and not state['f8']:
            if user32.GetAsyncKeyState(VK_CONTROL) & 0x8000:
                log('Ctrl+F8 -> quit'); root.destroy(); return
            state['on'] = not state['on']; state['flash'], state['flash_text'] = time.time() + 1.5, ''; save_settings()
            log(f"F8 -> {'on' if state['on'] else 'off'}")
        state['f8'] = down
        # F9 = show/hide the advice panel, F10 = pick the ending to play for (cycles; off = just win)
        d9 = bool(user32.GetAsyncKeyState(VK_F9) & 0x8000)
        if d9 and not state['f9']:
            state['panel'] = not state['panel']; save_settings()
            state['flash'], state['flash_text'] = time.time() + 1.5, 'advice ' + ('ON' if state['panel'] else 'OFF') + '  (F9)'
        state['f9'] = d9
        d10 = bool(user32.GetAsyncKeyState(VK_F10) & 0x8000)
        if d10 and not state['f10']:
            ids = [None] + sorted(routes.ENDINGS)
            state['target'] = ids[(ids.index(state['target']) + 1) % len(ids)] if state['target'] in ids else None
            save_settings(); state['adv_key'] = None
            names = dict(routes.picker(bg.get('progress')))
            state['flash'], state['flash_text'] = time.time() + 2.5, 'route: ' + (names.get(state['target']) or 'just win') + '  (F10)'
        state['f10'] = d10
        root.after(30, keys)

    def record(snap):
        # keep a log of state changes so Femme's pick model can be refined later
        key = json.dumps({k: v for k, v in snap.items()}, sort_keys=True, default=str)
        key = key if not snap.get('glasses') else json.dumps([snap['turn'], snap['player'], snap['fam'],
              [(g['alc'], g['selected_by']) for g in snap['glasses']], snap['hand'], snap['fam_effects']], default=str)
        if key != state.get('last_rec'):
            state['last_rec'] = key
            with open(os.path.join(logdir, 'turns.jsonl'), 'a', encoding='utf-8') as f:
                f.write(json.dumps({'t': round(time.time(), 2), **snap}, default=str) + '\n')

    def track_cool_off(snap):
        # Usage is informational. The ending check reads showdown max.
        rk = (snap['game_level'], snap['round'])
        if state.get('co_round') != rk: state['co_round'], state['cool_off'] = rk, 0
        ids = sorted(h['id'] for h in snap['hand'])
        prev = state.get('co_prev')
        if prev and prev[0].count(3) > ids.count(3) and snap['player']['cur'] < prev[1] and snap['player']['max'] < prev[2]:
            state['cool_off'] += 1; log(f"Cool Off used ({state['cool_off']})")
        if prev and prev[0].count(9) > ids.count(9) and snap['glasses']:
            state['kiss_used'] = True; log('Pukey Kiss used this showdown')
        if state.get('co_round') != state.get('kiss_round'): state['kiss_round'], state['kiss_used'] = state['co_round'], False
        state['co_prev'] = (ids, snap['player']['cur'], snap['player']['max'])

    def log_search(prog):
        se = prog.get('Search')
        if not se: return
        key = json.dumps([(x.get('id'), x.get('soul'), x.get('soul_id'), x.get('done')) for x in se.get('spots') or []]
                         + [se.get('assign'), se.get('interacting')], default=str)
        if key != state.get('search_key'):
            state['search_key'] = key
            with open(os.path.join(logdir, 'search.jsonl'), 'a', encoding='utf-8') as f:
                f.write(json.dumps({'t': round(time.time(), 2), **se}, default=str) + chr(10))

    def bar_lines(prog, tgt, co):
        log_search(prog)
        # between showdowns: the soul on offer, the best souls to look for, and the route checklist
        out = []
        estimate = runmodel.summary(prog, tgt)
        if estimate: out.append(estimate)
        out += souls.bar_advice(prog, tgt)
        if tgt:
            out.append(f"Route: {dict(routes.picker(prog)).get(tgt)}")
            for done, text in routes.steps(tgt, prog, co):
                out.append(('  [x] ' if done else '> [ ] ') + text)
        return out

    def draw_advice(rect, glasses, size):
        W, H = rect[2], rect[3]
        snap = st.snapshot()
        if not snap: return
        record(snap)
        try: checker.feed(snap)
        except Exception: log('verify error:' + chr(10) + traceback.format_exc())
        picking = snap['glasses'] and not any(g['selected_by'] for g in snap['glasses'])
        key = json.dumps([snap.get('rule_offer_open'), snap.get('deck'), snap['turn'], snap['player'], snap['fam'], snap['hand'], snap['coins'], snap['fam_effects'],
                          snap.get('offer'), state['target'],
                          (bg.get('progress') or {}).get('bFamInRoom'),
                          json.dumps((bg.get('progress') or {}).get('Search'), default=str),
                          [(g['alc'], g['mult'], g['selected_by'], g.get('loc') and round(g['loc'][0])) for g in snap['glasses']]], default=str)
        track_cool_off(snap)
        if snap.get('rule_offer_open'):
            state['last_offer'] = planner.current_offer(snap, bg.get('progress') or {})
        if snap.get('rule_offer_open') != state.get('offer_open'):
            state['offer_open'] = snap.get('rule_offer_open')
            pr = bg.get('progress') or {}
            offer, partner = state.get('last_offer', (None, None))
            log(f"rule offer screen {'open' if state['offer_open'] else 'closed'}: suggested={offer} "
                f"partner={partner} pending={pr.get('NextFamRule')}")
        if state.get('busy') and time.time() - state.get('busy_since', 0) > 10:
            log('advice worker took over 10 s - starting a fresh one'); state['busy'] = False
        if key != state.get('adv_key') and not state.get('busy'):
            state['adv_key'], state['busy'], state['busy_since'] = key, True, time.time()
            state['lines'] = state.get('lines', [])[:1] + ['  thinking...']
            co = state['cool_off']

            def work(snap=snap, picking=picking, co=co):
                # the search can take a few hundred ms, so it runs off the UI thread
                try:
                    prog = bg.get('progress') or {}
                    tgt = state['target']
                    snap = dict(snap, ranks=prog.get('SkillItemRanks') or {}, goal=routes.goal(tgt, prog), route=tgt,
                                kiss_used=state['kiss_used'],
                                hard=modes.is_hard(prog, snap), challenge=modes.is_challenge(prog, snap))
                    adv = advisor.advise(snap, cool_off_used=co) if picking else None
                    lines = advisor.summary(snap, adv)
                    try:
                        # only on Femme's change-the-rule screen (that screen has no glasses on the table)
                        offer_up = snap.get('rule_offer_open') and not snap['glasses']
                        ro = planner.rule_offer_advice(snap, prog) if prog and offer_up else None
                        if ro: state['offer_line'] = ('> ' if ro['worth'] else '  ') + ro['text']
                        else: state['offer_line'] = None
                    except Exception:
                        log('planner error:\n' + traceback.format_exc())
                    if adv: lines[1:1] = routes.warnings(prog, tgt, adv)
                    if snap.get('deck') and len(snap['deck']) == 3:   # shelf before Lock In: Change or Lock In
                        lines = lines[:1] + planner.shelf_advice(snap, prog)
                    elif not snap['glasses']:   # between turns/showdowns: souls on offer and the route
                        lines = routes.warnings(prog, tgt) + bar_lines(prog, tgt, co)
                    elif tgt:
                        lines.append(f"  route: {dict(routes.picker(prog)).get(tgt)} (F10)")
                    if adv and snap['glasses']:
                        stake = runmodel.summary(prog, tgt, snap)
                        if stake: lines.append(stake)
                    if state.get('offer_line'): lines.append(state['offer_line'])
                    try:
                        da = planner.discard_advice(snap, prog)
                        if da: lines.append(da)
                    except Exception:
                        log('discard advice error:' + chr(10) + traceback.format_exc())
                    state['adv'], state['lines'] = adv, lines
                    if adv and advisor.coin_want(adv['best']): state['coin_want'] = advisor.coin_want(adv['best'])
                    head = ' | '.join(l.strip() for l in lines[1:3])
                    if head != state.get('last_head'):
                        state['last_head'] = head; log(f'panel: {head}')
                except Exception:
                    log('advisor error:\n' + traceback.format_exc())
                finally:
                    state['busy'] = False
            threading.Thread(target=work, daemon=True).start()
        adv, lines = state['adv'], state['lines']
        if not state['panel']: return
        # Heaven or Hell: when to press (coin_tick refreshes this line every 15 ms while the coin spins)
        cl = coin_line()
        if cl: lines = [cl] + lines
        if not snap['glasses'] and not lines: return
        st_ = checker.stats
        if st_['ok'] + st_['bad']:
            lines = lines + [f"  model check: {st_['ok']}/{st_['ok'] + st_['bad']} turns exact" + (' (see logs/verify.jsonl)' if st_['bad'] else '')]
        if adv and adv['best'].take is not None:
            order = sorted(glasses, key=lambda g: g['loc'][0])
            pos = adv['best'].take
            if len(order) == 3 and pos < 3 and 'screen' in order[pos]:
                x, y = order[pos]['screen']
                outlined(x, y - size * 1.15, 'TAKE', '#00E5FF', max(10, size // 2))
        fs = max(10, H // 64)
        x0, y0, wrap = int(W * 0.075), int(H * 0.46), int(W * 0.23)
        per_line = max(20, int(wrap / (fs * 0.5)))
        rows = [max(1, -(-len(l) // per_line)) for l in lines]
        lh = fs * 1.7
        cv.create_rectangle(x0 - 12, y0 - 10, x0 + wrap + 14, y0 + sum(rows) * lh + 6,
                            fill='#120812', outline='#ff3b8d', width=2)
        y = y0
        for i, (l, r) in enumerate(zip(lines, rows)):
            col = '#00E5FF' if l.startswith('>') else ('#FF4040' if l.strip().startswith('!') else '#F0E6F0')
            cv.create_text(x0, y, text=l, fill=col, anchor='nw', font=('Segoe UI Semibold', -fs), width=wrap,
                           tags=('coinline',) if cl and i == 0 else ())
            y += r * lh

    def coin_line():
        """the Heaven or Hell hint: PRESS NOW when a press after your reaction time (state_mod.COIN_LEAD) lands in the
        middle of the wanted face's frames (state_mod.coin_press_now); None while no coin spins"""
        try:
            coin = st.coin()
        except Exception:
            coin = None
        state['coin_up'] = bool(coin)
        if not coin: return None
        want = state.get('coin_want')   # remembered from the advice given before the card was played
        face = coin['face']
        if coin['frame'] is None:   # no flipbook: the game already rolled the face
            return f'  coin: {face} (random, the coin animation failed to load)'
        speed = f" ({state_mod.COIN_FRAMES / coin['fps']:.2f} s a turn)" if coin['fps'] else ''
        press = bool(want) and state_mod.coin_press_now(coin['frame'], coin['since'], want, coin['fps'])
        if state.get('coin_log') != (face, want, press):   # once per change, not every 15 ms poll
            state['coin_log'] = (face, want, press)
            log(f"coin frame {coin['frame']} front={coin['front']} want={want} press={press} fps={coin['fps']:.1f}")
        if not want: return f'  coin shows {face}' + speed
        if press: return f'> PRESS NOW - for {want}' + speed
        return f'  wait - for {want}, coin shows {face}' + speed

    def coin_tick():
        # the rank-1 coin turns in 0.3 s (each face 150 ms), far too fast for the 100 ms panel refresh
        try:
            if state['on'] and state.get('coin_up'):
                cl = coin_line()
                if cl:
                    cv.itemconfigure('coinline', text=cl, fill='#00E5FF' if cl.startswith('>') else '#F0E6F0')
        except Exception:
            log('coin tick error:' + chr(10) + traceback.format_exc())
        root.after(15 if state.get('coin_up') else 100, coin_tick)

    def mtimes():
        d = os.path.dirname(os.path.abspath(__file__))
        out = {}
        for m in RELOADABLE:
            try: out[m] = os.path.getmtime(os.path.join(d, m + '.py'))
            except OSError: pass
        return out
    state['mtimes'], state['mt_check'] = mtimes(), 0.0

    def hot_reload():
        # pick up fixes without restarting the overlay (overlay.py itself still needs a restart)
        if time.time() - state['mt_check'] < 3: return
        state['mt_check'] = time.time()
        now = mtimes()
        if now == state['mtimes'] or state.get('busy'): return
        state['mtimes'] = now
        # only take the new code if its tests pass (run hidden, no console window)
        import subprocess
        d = os.path.dirname(os.path.abspath(__file__))
        try:
            ok = subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests'], cwd=d, capture_output=True,
                                timeout=120, creationflags=0x08000000).returncode == 0
        except Exception:
            ok = False
        if not ok:
            log('new code failed its tests - keeping the running version'); return
        try:
            for m in RELOADABLE: importlib.reload(sys.modules[m])
            new = state_mod.State(); st.__class__ = new.__class__; st.__dict__ = new.__dict__
            nv = verify.Verifier(); nv.stats = checker.stats; checker.__class__ = nv.__class__
            bg['reset'] = True; state['adv_key'] = None
            log('reloaded: ' + ', '.join(RELOADABLE))
        except Exception:
            log('reload error:' + chr(10) + traceback.format_exc())

    def tick():
        hot_reload()
        try:
            h, rect = game_rect(rd.u.p.pid)
            cv.delete('all')
            if rect and user32.GetForegroundWindow() == h:
                geo = f'{rect[2]}x{rect[3]}+{rect[0]}+{rect[1]}'
                if geo != state['geo']: root.geometry(geo); state['geo'] = geo
                tag = max(10, rect[3] // 60)
                if time.time() < state['flash']:
                    outlined(20, 20, state['flash_text'] or ('overlay ON  (F8)' if state['on'] else 'overlay OFF  (F8)'),
                             '#7CFC00' if state['on'] else '#FF4040', tag, anchor='nw')
                if not state['on']:
                    root.after(100, tick); return
                cam, glasses = rd.snapshot()
                if state.get('n') != len(glasses): state['n'] = len(glasses); log(f'glasses on board: {len(glasses)}')
                size = max(12, rect[3] // 30)
                for g in glasses:
                    w = (g['loc'][0], g['loc'][1], g['loc'][2] + LABEL_Z)
                    s = project(cam, w, (0, 0, rect[2], rect[3])) if cam else None
                    if not s: continue
                    s = (s[0], s[1] - LIFT * rect[3])
                    txt = str(g['alc']) if abs(g['mult'] - 1) < 1e-3 else f"{g['alc']}×{g['mult']:g}"
                    col = '#7CFC00' if g['alc'] <= 1 else ('#FFD700' if g['alc'] <= 5 else '#FF4040')
                    outlined(s[0], s[1], txt, col, size)
                    g['screen'] = s
                draw_advice(rect, glasses, size)
        except Exception:
            log('tick error:\n' + traceback.format_exc())
            cv.delete('all')
            try: rd.u = UE(); rd.__init__(); st.__init__()
            except Exception: pass
        root.after(100, tick)

    log('overlay started')
    root.report_callback_exception = lambda *a: log('callback error:\n' + ''.join(traceback.format_exception(*a)))
    import atexit; atexit.register(lambda: log('overlay exited'))
    state['flash'] = time.time() + 2.0   # brief "overlay ON" tag at startup
    tick(); keys(); coin_tick(); root.mainloop()


if __name__ == '__main__':
    main()
