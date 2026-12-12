"""Pukey Goddess glass overlay: shows each glass's real ABV above it.
Read-only: it only reads game memory, never writes.

Hot-reload: modules in RELOADABLE are reloaded live after tests pass, and any change to
WORKER_MODULES recycles the playouts worker pool so workers import the new code.
Restart required only for: overlay.py, mem.py, ue.py."""
import ctypes, ctypes.wintypes as wt, importlib, json, math, os, struct, subprocess, sys, threading, time, traceback, tkinter as tk

LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'overlay.log')
def log(msg):
    try:
        with open(LOG, 'a', encoding='utf-8') as f: f.write(time.strftime('%H:%M:%S ') + msg + '\n')
    except OSError: pass

import mem
from ue import UE
import reflect, state as state_mod, advisor, planner, knowledge, verify, routes, souls, modes, runmodel
State = state_mod.State

# Reloaded in dependency order. Optional modules are picked up automatically once present on disk.
RELOADABLE = (
    'reflect', 'state', 'knowledge', 'modes', 'routes', 'runmodel', 'advisor', 'sim', 'planner', 'game',
    'search', 'playouts', 'mcts', 'endgame', 'souls', 'verify',
)
WORKER_MODULES = frozenset((
    'knowledge', 'modes', 'routes', 'runmodel', 'advisor', 'sim', 'planner', 'game', 'search', 'playouts', 'mcts', 'endgame',
))
CREATE_NO_WINDOW = 0x08000000
SW_SHOWNOACTIVATE = 4
WS_EX_OVERLAY = 0x80000 | 0x20 | 0x80 | 0x08000000   # layered, click-through, toolwindow, no-activate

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


def module_mtimes(directory=None, names=RELOADABLE):
    d = directory or os.path.dirname(os.path.abspath(__file__))
    out = {}
    for m in names:
        try: out[m] = os.path.getmtime(os.path.join(d, m + '.py'))
        except OSError: pass
    return out


def reload_modules(changed, directory=None, names=RELOADABLE, warmup_pool=True):
    """Reload changed modules in dependency order. Shuts down the playouts worker pool before reloading any
    worker-imported module so old workers are never leaked or left running stale code."""
    d = directory or os.path.dirname(os.path.abspath(__file__))
    changed_set = set(changed)
    need_pool_recycle = bool(changed_set & WORKER_MODULES)
    if need_pool_recycle:
        pl = sys.modules.get('playouts')
        if pl is not None and hasattr(pl, 'shutdown'):
            pl.shutdown(wait=False)
    reloaded = []
    for m in names:
        path = os.path.join(d, m + '.py')
        exists = os.path.exists(path)
        if m in sys.modules:
            if exists:
                importlib.reload(sys.modules[m])
                reloaded.append(m)
            else:
                sys.modules.pop(m, None)
        elif exists and m in changed_set:
            importlib.import_module(m)
            reloaded.append(m)
    if need_pool_recycle and warmup_pool:
        pl = sys.modules.get('playouts')
        if pl is not None and hasattr(pl, 'warmup'):
            pl.warmup()
    return reloaded


def _close_proc(obj):
    if obj is None: return
    p = getattr(obj, 'p', None) or getattr(getattr(obj, 'u', None), 'p', None)
    if p is not None and hasattr(p, 'close'):
        try: p.close()
        except Exception: pass


def _proc_alive(obj):
    if obj is None: return False
    p = getattr(obj, 'p', None) or getattr(getattr(obj, 'u', None), 'p', None)
    if p is None: return False
    return p.alive() if hasattr(p, 'alive') else True


class GameLink:
    """Manages attachment to the running game process: starts cleanly if the game is closed,
    reattaches automatically when the game launches or restarts, and survives hot-reloads."""
    def __init__(self, reader_cls=Reader, state_cls=None, find_pid_fn=None, retry_interval=1.0,
                 clock=time.monotonic, logger=log, on_reset=None):
        self.reader_cls = reader_cls
        self.state_cls = state_cls or (lambda: state_mod.State())
        self.find_pid_fn = find_pid_fn or mem.find_pid
        self.retry_interval = retry_interval
        self.clock = clock
        self.logger = logger
        self.on_reset = on_reset
        self.rd = None
        self.st = None
        self.pid = None
        self.retry_at = 0.0
        self._waiting_logged = False

    def attached(self):
        return self.rd is not None and self.st is not None

    def detach(self, reason=None):
        was = self.attached() or self.pid is not None
        _close_proc(self.rd); _close_proc(self.st)
        self.rd = self.st = self.pid = None
        if reason and (was or not self._waiting_logged):
            self.logger(reason)
            self._waiting_logged = True
        if was and self.on_reset:
            self.on_reset()

    def ensure(self):
        """Ensure rd and st are attached to the live game process; returns True when ready."""
        now = self.clock()
        if self.attached():
            if _proc_alive(self.rd) and _proc_alive(self.st):
                return True
            self.detach('game closed - waiting for game')
        if now < self.retry_at:
            return False
        pid = self.find_pid_fn()
        if not pid:
            self.retry_at = now + self.retry_interval
            if not self._waiting_logged:
                self.logger('waiting for game...')
                self._waiting_logged = True
            return False
        rd = st = None
        try:
            rd = self.reader_cls()
            st = self.state_cls()
        except Exception as exc:
            _close_proc(rd); _close_proc(st)
            self.retry_at = now + self.retry_interval
            if not self._waiting_logged:
                self.logger(f'attach retry ({exc})')
                self._waiting_logged = True
            return False
        self.rd, self.st = rd, st
        self.pid = getattr(getattr(getattr(rd, 'u', None), 'p', None), 'pid', pid)
        self.retry_at = 0.0
        self._waiting_logged = False
        self.logger(f'attached to game (pid {self.pid})')
        if self.on_reset:
            self.on_reset()
        return True

    def rebind(self, state_cls=None):
        """Rebuild state handle after hot-reload. Never fails or stays dead if the game is not running."""
        if state_cls is not None:
            self.state_cls = state_cls
        _close_proc(self.st)
        self.st = None
        self.retry_at = 0.0
        if not self.find_pid_fn():
            _close_proc(self.rd)
            self.rd = self.pid = None
            return False
        try:
            if self.rd is None or not _proc_alive(self.rd):
                _close_proc(self.rd)
                self.rd = self.reader_cls()
                self.pid = getattr(getattr(getattr(self.rd, 'u', None), 'p', None), 'pid', self.pid)
            self.st = self.state_cls()
            self._waiting_logged = False
            return True
        except Exception as exc:
            self.detach(f'rebind deferred ({exc}) - will retry')
            return False


def bar_lines(prog, tgt, co, log_search_fn=None):
    if log_search_fn: log_search_fn(prog)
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


def compute_advice(snap, prog, target=None, cool_off_used=0, kiss_used=False, on_update=None,
                   log_fn=log, log_search_fn=None, offer_line=None):
    """Run the overlay's advice path on one snapshot with two-stage progressive updates:
    - Stage 1 ('fast'): immediate depth-2 solver / heuristic lines (typically < 0.05 s)
    - Stage 2 ('final'): playout-refined MCTS/endgame move, rule-offer verdict, or paired-playout discard search
    Returns (adv, lines, offer_line)."""
    prog = prog or {}
    growth = bool(prog.get('GrowthScreen'))   # the Title / Retry screen after an ending: no move to search
    picking = bool(snap.get('glasses') and not any(g.get('selected_by') for g in snap['glasses'])) and not growth
    work_snap = dict(snap, ranks=prog.get('SkillItemRanks') or {}, goal=routes.goal(target, prog), route=target,
                     kiss_used=kiss_used, hard=modes.is_hard(prog, snap), challenge=modes.is_challenge(prog, snap))
    old_prog, advisor.PROGRESS = advisor.PROGRESS, prog
    try:
        def build_lines(adv, cur_offer, discard_search=False, refining=False, shelf_quick=False):
            lines = advisor.summary(work_snap, adv)
            if refining and lines:
                lines.append('  (refining with playouts...)')
            if adv: lines[1:1] = routes.warnings(prog, target, adv)
            if work_snap.get('deck') and len(work_snap['deck']) == 3:   # shelf before Lock In: Change or Lock In
                if shelf_quick:   # stage 1: the verdict needs paired playouts (about 0.7 s)
                    vals = ' / '.join(str(d['alc']) for d in work_snap['deck'])
                    lines = lines[:1] + [f'  shelf {vals}: weighing Change against Lock In...']
                else:
                    lines = lines[:1] + planner.shelf_advice(work_snap, prog)
            elif not work_snap.get('glasses') or growth:   # between showdowns, or the Retry screen
                lines = routes.warnings(prog, target) + bar_lines(prog, target, cool_off_used, log_search_fn)
            elif target:
                lines.append(f"  route: {dict(routes.picker(prog)).get(target)} (F10)")
            if adv and work_snap.get('glasses'):
                stake = runmodel.summary(prog, target, work_snap)
                if stake: lines.append(stake)
            if cur_offer: lines.append(cur_offer)
            try:
                da = planner.discard_advice(work_snap, prog, use_search=discard_search)
                if da: lines.append(da)
            except Exception:
                log_fn('discard advice error:\n' + traceback.format_exc())
            return lines

        offer_up = bool(work_snap.get('rule_offer_open') and not work_snap.get('glasses'))
        if not offer_up:
            offer_line = None

        # Stage 1: fast advice before any multi-second playout search
        fast_adv = None
        if picking and work_snap.get('board_settled') is not False:
            g = advisor.default_goal(work_snap)
            s_fast = dict(work_snap, goal=g) if g != work_snap.get('goal') else work_snap
            fast_adv = advisor._advise(s_fast, cool_off_used=cool_off_used, depth=2)
        need_move_search = bool(fast_adv and advisor.PLAYOUTS)
        hand_limit = (prog.get('BaseHandLimit') or work_snap.get('hand_limit') or 0) + \
            ((prog.get('CachedPassiveTotals') or {}).get('HandLimitBonus') or 0) + \
            ((prog.get('ActiveRoundTotals') or {}).get('HandLimitBonus') or 0)
        need_discard_search = (not picking and bool(hand_limit) and len(work_snap.get('hand') or []) > hand_limit
                               and bool(work_snap.get('player') and work_snap.get('fam') and knowledge.load().get('cards')))
        need_offer_search = bool(prog and offer_up)
        need_shelf_search = bool(work_snap.get('deck') and len(work_snap['deck']) == 3)

        if on_update and (need_move_search or need_discard_search or need_offer_search or need_shelf_search):
            stage1_offer = offer_line
            if need_offer_search and not stage1_offer:
                off, part = planner.current_offer(work_snap, prog)
                if off:
                    k = knowledge.load()
                    nm = planner.rule_name(k, off) + (f" + {planner.rule_name(k, part)}" if part else '')
                    stage1_offer = f"  Femme offers {nm} (evaluating swap...)"
            stage1 = build_lines(fast_adv, stage1_offer, discard_search=False, refining=need_move_search,
                                 shelf_quick=need_shelf_search)
            on_update(fast_adv, stage1, 'fast')

        # Stage 2: playout-refined advice
        adv = fast_adv
        if need_move_search:
            adv = advisor.advise(work_snap, cool_off_used=cool_off_used, a=fast_adv)
        if need_offer_search:
            try:
                ro = planner.rule_offer_advice(work_snap, prog)
                offer_line = (('> ' if ro['worth'] else '  ') + ro['text']) if ro else None
            except Exception:
                log_fn('planner error:\n' + traceback.format_exc())
        lines = build_lines(adv, offer_line, discard_search=need_discard_search, refining=False)
        if on_update:
            on_update(adv, lines, 'final')
        return adv, lines, offer_line
    finally:
        advisor.PROGRESS = old_prog


def main():
    try: ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception: pass
    # one overlay at a time: a second copy would draw a second, older panel on top
    k32 = ctypes.windll.kernel32
    k32.CreateMutexW.restype = wt.HANDLE
    main.mutex = k32.CreateMutexW(None, False, 'DrunkenGoddessRefluxOverlay')
    if k32.GetLastError() == 183:   # ERROR_ALREADY_EXISTS
        log('another overlay is already running - exiting'); return
    try:   # opt-in ($DGR_PAKS_IMPORT): Levels 1, 2 and 5 and the rule numbers from the package extraction
        if knowledge.ensure_paks_import():
            log('knowledge: added levels / rule data from the package extraction'); advisor.K = advisor._load_knowledge()
    except Exception:
        log('package import error:' + chr(10) + traceback.format_exc())
    import playouts
    playouts.warmup()   # start worker pool immediately off the UI thread before Tk or game attach
    logdir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'logs'); os.makedirs(logdir, exist_ok=True)
    root = tk.Tk()
    root.withdraw()   # keep hidden until click-through + no-activate flags are applied so it never steals focus
    root.overrideredirect(True); root.attributes('-topmost', True)
    root.attributes('-transparentcolor', KEY); root.config(bg=KEY)
    cv = tk.Canvas(root, bg=KEY, highlightthickness=0); cv.pack(fill='both', expand=True)
    root.update_idletasks()
    hwnd = user32.GetParent(root.winfo_id()) or root.winfo_id()
    ex = user32.GetWindowLongW(hwnd, -20)
    user32.SetWindowLongW(hwnd, -20, ex | WS_EX_OVERLAY)
    user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
    state = {'geo': None, 'on': True, 'flash': 0.0, 'f8': False, 'f9': False, 'f10': False, 'cool_off': 0, 'kiss_used': False,
             'adv': None, 'lines': [], 'panel': True, 'target': None, 'flash_text': '', 'job_id': 0, 'coin_up': False}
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

    def reset_session():
        state['job_id'] += 1
        state['adv'] = None; state['lines'] = []; state['adv_key'] = None
        state['offer_line'] = None; state['offer_open'] = None; state['n'] = None
        state['coin_up'] = False; state['coin_log'] = None; state['coin_want'] = None
        state['co_round'] = None; state['co_prev'] = None; state['cool_off'] = 0; state['kiss_used'] = False
        bg['reset'] = True

    link = GameLink(reader_cls=Reader, state_cls=lambda: state_mod.State(), on_reset=reset_session)
    link.ensure()

    def background():
        # slow reads in their own thread: progress (souls, ranks, rule offers, Change cost) and knowledge.json
        bst, last_k = None, 0
        while True:
            try:
                if bg.pop('reset', False) or (bst is not None and not _proc_alive(bst)):
                    _close_proc(bst); bst = None
                if not mem.find_pid():
                    _close_proc(bst); bst = None; bg['progress'] = None
                    time.sleep(2); continue
                bst = bst or state_mod.State()
                bg['progress'] = bst.progress()
                if time.time() - last_k > 60:
                    last_k = time.time(); k, _ = knowledge.build(bst.u)
                    try:
                        if knowledge.ensure_paks_import(k): log('knowledge: added levels / rule data from the package extraction')
                    except Exception:
                        log('package import error:' + chr(10) + traceback.format_exc())
                    advisor.K = advisor._load_knowledge()
            except RuntimeError:
                _close_proc(bst); bst = None
            except Exception:
                log('background error:\n' + traceback.format_exc()); _close_proc(bst); bst = None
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
                log('Ctrl+F8 -> quit'); link.detach(); playouts.shutdown(wait=False); root.destroy(); return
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

    def draw_advice(rect, glasses, size):
        W, H = rect[2], rect[3]
        snap = link.st.snapshot()
        if not snap: return
        record(snap)
        try: checker.feed(snap)
        except Exception: log('verify error:' + chr(10) + traceback.format_exc())
        key = json.dumps([snap.get('rule_offer_open'), snap.get('deck'), snap['turn'], snap['player'], snap['fam'], snap['hand'], snap['coins'], snap['fam_effects'],
                          snap.get('offer'), state['target'],
                          (bg.get('progress') or {}).get('bFamInRoom'),
                          (bg.get('progress') or {}).get('GrowthScreen'),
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
            state['job_id'] += 1
            job = state['job_id']
            state['adv_key'], state['busy'], state['busy_since'] = key, True, time.time()
            state['lines'] = state.get('lines', [])[:1] + ['  thinking...']
            co, kiss_used, tgt = state['cool_off'], state['kiss_used'], state['target']
            prog = bg.get('progress') or {}
            cur_offer = state.get('offer_line')

            def on_update(adv, lines, stage):
                if state['job_id'] != job: return
                state['adv'], state['lines'] = adv, lines
                if adv and advisor.coin_want(adv['best']): state['coin_want'] = advisor.coin_want(adv['best'])

            def work(snap=snap, prog=prog, tgt=tgt, co=co, kiss_used=kiss_used, cur_offer=cur_offer, job=job):
                # the search runs off the UI thread; Stage 1 publishes fast solver lines right away
                try:
                    adv, lines, new_offer = compute_advice(
                        snap, prog, target=tgt, cool_off_used=co, kiss_used=kiss_used,
                        on_update=on_update, log_fn=log, log_search_fn=log_search, offer_line=cur_offer)
                    if state['job_id'] == job:
                        state['offer_line'] = new_offer
                        head = ' | '.join(l.strip() for l in lines[1:3])
                        if head != state.get('last_head'):
                            state['last_head'] = head; log(f'panel: {head}')
                except Exception:
                    log('advisor error:\n' + traceback.format_exc())
                finally:
                    if state['job_id'] == job:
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
        if not link.attached():
            state['coin_up'] = False
            return None
        try:
            coin = link.st.coin()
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
            if state['on'] and state.get('coin_up') and link.attached():
                cl = coin_line()
                if cl:
                    cv.itemconfigure('coinline', text=cl, fill='#00E5FF' if cl.startswith('>') else '#F0E6F0')
        except Exception:
            log('coin tick error:' + chr(10) + traceback.format_exc())
        root.after(15 if state.get('coin_up') else 100, coin_tick)

    state['mtimes'], state['mt_check'] = module_mtimes(), 0.0
    state['reload_testing'], state['reload_ready'] = False, None

    def hot_reload():
        # pick up fixes without restarting the overlay (overlay.py, mem.py, ue.py still need a restart)
        if state.get('reload_ready') and not state.get('busy') and not state.get('coin_up'):
            changed = state.pop('reload_ready')
            try:
                reloaded = reload_modules(changed, warmup_pool=True)
                nv = verify.Verifier(); nv.stats = checker.stats; checker.__class__ = nv.__class__
                link.rebind(lambda: state_mod.State())
                bg['reset'] = True; state['adv_key'] = None
                log('reloaded: ' + ', '.join(reloaded))
            except Exception:
                log('reload error:' + chr(10) + traceback.format_exc())
            return
        if time.time() - state['mt_check'] < 3 or state.get('reload_testing'): return
        state['mt_check'] = time.time()
        now = module_mtimes()
        if now == state['mtimes']: return
        changed = [m for m in set(now) | set(state['mtimes']) if now.get(m) != state['mtimes'].get(m)]
        state['mtimes'] = now
        state['reload_testing'] = True
        d = os.path.dirname(os.path.abspath(__file__))

        def run_tests(changed=changed, d=d):
            try:
                ok = subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests'], cwd=d,
                                    capture_output=True, timeout=120, creationflags=CREATE_NO_WINDOW).returncode == 0
            except Exception:
                ok = False
            if ok:
                state['reload_ready'] = changed
            else:
                log('new code failed its tests - keeping the running version')
            state['reload_testing'] = False
        threading.Thread(target=run_tests, daemon=True).start()

    def tick():
        hot_reload()
        try:
            if not link.ensure():
                cv.delete('all')
                root.after(100, tick); return
            h, rect = game_rect(link.pid)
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
                cam, glasses = link.rd.snapshot()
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
            link.detach('snapshot error - will reattach')
        root.after(100, tick)

    log('overlay started')
    root.report_callback_exception = lambda *a: log('callback error:\n' + ''.join(traceback.format_exception(*a)))
    import atexit
    atexit.register(lambda: (link.detach(), playouts.shutdown(wait=False), log('overlay exited')))
    state['flash'] = time.time() + 2.0   # brief "overlay ON" tag at startup
    tick(); keys(); coin_tick(); root.mainloop()


if __name__ == '__main__':
    main()
