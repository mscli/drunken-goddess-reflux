"""Pukey Goddess glass overlay: shows each glass's real ABV above it.
Read-only: it only reads game memory, never writes."""
import ctypes, ctypes.wintypes as wt, math, struct, time, tkinter as tk
from ue import UE

ctypes.windll.shcore.SetProcessDpiAwareness(2)
user32 = ctypes.windll.user32
VK_F8, VK_CONTROL = 0x77, 0x11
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
    rd = Reader()
    root = tk.Tk(); root.overrideredirect(True); root.attributes('-topmost', True)
    root.attributes('-transparentcolor', KEY); root.config(bg=KEY)
    cv = tk.Canvas(root, bg=KEY, highlightthickness=0); cv.pack(fill='both', expand=True)
    root.update()
    hwnd = user32.GetParent(root.winfo_id())
    ex = user32.GetWindowLongW(hwnd, -20)
    user32.SetWindowLongW(hwnd, -20, ex | 0x80000 | 0x20 | 0x80)   # layered, click-through, toolwindow
    state = {'geo': None, 'on': True, 'flash': 0.0, 'f8': False}

    def outlined(x, y, txt, col, size, anchor='center'):
        for dx, dy in ((-2, 0), (2, 0), (0, -2), (0, 2), (-2, -2), (2, 2), (-2, 2), (2, -2)):
            cv.create_text(x + dx, y + dy, text=txt, fill='#000000', font=('Segoe UI Black', size), anchor=anchor)
        cv.create_text(x, y, text=txt, fill=col, font=('Segoe UI Black', size), anchor=anchor)

    def keys():
        # F8 = show/hide numbers, Ctrl+F8 = quit overlay (edge-triggered, polled so it works while the game has focus)
        down = bool(user32.GetAsyncKeyState(VK_F8) & 0x8000)
        if down and not state['f8']:
            if user32.GetAsyncKeyState(VK_CONTROL) & 0x8000:
                root.destroy(); return
            state['on'] = not state['on']; state['flash'] = time.time() + 1.5
        state['f8'] = down
        root.after(30, keys)

    def tick():
        try:
            h, rect = game_rect(rd.u.p.pid)
            cv.delete('all')
            if rect and user32.GetForegroundWindow() in (h, hwnd):
                geo = f'{rect[2]}x{rect[3]}+{rect[0]}+{rect[1]}'
                if geo != state['geo']: root.geometry(geo); state['geo'] = geo
                tag = max(10, rect[3] // 60)
                if time.time() < state['flash']:
                    outlined(20, 20, 'overlay ON  (F8)' if state['on'] else 'overlay OFF  (F8)',
                             '#7CFC00' if state['on'] else '#FF4040', tag, anchor='nw')
                if not state['on']:
                    root.after(100, tick); return
                cam, glasses = rd.snapshot()
                size = max(12, rect[3] // 30)
                for g in glasses:
                    w = (g['loc'][0], g['loc'][1], g['loc'][2] + LABEL_Z)
                    s = project(cam, w, (0, 0, rect[2], rect[3])) if cam else None
                    if not s: continue
                    s = (s[0], s[1] - LIFT * rect[3])
                    txt = str(g['alc']) if abs(g['mult'] - 1) < 1e-3 else f"{g['alc']}×{g['mult']:g}"
                    col = '#7CFC00' if g['alc'] <= 1 else ('#FFD700' if g['alc'] <= 5 else '#FF4040')
                    outlined(s[0], s[1], txt, col, size)
        except Exception as e:
            cv.delete('all')
            try: rd.u = UE(); rd.__init__()
            except Exception: pass
        root.after(100, tick)

    state['flash'] = time.time() + 2.0   # brief "overlay ON" tag at startup
    tick(); keys(); root.mainloop()


if __name__ == '__main__':
    main()
