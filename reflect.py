"""Generic reader for Unreal reflected values: turns any UObject / struct into plain Python data
(ints, floats, strings, lists, dicts) by walking its FProperty chain. Read-only.

FProperty layout on this build: type-specific data starts at 0x70.
  Struct/Object/Class: 0x70 = UStruct / UClass (Class: MetaClass at 0x78)
  Array: 0x78 = inner property      Enum: 0x70 = underlying prop, 0x78 = UEnum
  Map: 0x70 key, 0x78 value, 0x80 value offset, 0x8C element stride
  Set: 0x70 element, 0x80 element stride
  Bool: 0x71 byte offset, 0x72 byte mask"""
import struct

SKIP_OWNERS = {'Object', 'Actor', 'ActorComponent', 'SceneComponent', 'PrimitiveComponent', 'Pawn', 'Character',
               'Info', 'DataAsset', 'PrimaryDataAsset'}


class Reflect:
    def __init__(self, u, max_depth=6, expand=None):
        self.u, self.p = u, u.p
        self.max_depth = max_depth
        # objects whose class name matches expand(name) are dumped inline; others become a reference string
        self.expand = expand or (lambda cls_name: False)
        self.enum_cache = {}
        self.prop_cache = {}

    # ---------- basics ----------
    def ptype(self, f):
        return self.u.fname(self.p.u64(f + 8) + 8) or '?'

    def oname(self, o):
        return self.u.fname(o + 0x18) if o else None

    def cname(self, o):
        return self.oname(self.u.cls(o)) if o else None

    def fstring(self, a):
        d, n = self.p.u64(a), self.p.i32(a + 8)
        if not d or n <= 0 or n > 8192: return ''
        r = self.p.read(d, n * 2)
        return r.decode('utf-16le', 'replace').rstrip('\0') if r else ''

    def text(self, a):
        """FText display string (heuristic path through the shared text data)."""
        td = self.p.u64(a)
        if not td: return ''
        for p1, p2 in ((0x18, 0x28), (0x20, 0x38)):
            q = self.p.u64(td + p1)
            q = self.p.u64(q + p2) if q else 0
            if q:
                s = self.fstring(q + 8)
                if s: return s
        return ''

    def enum_label(self, enum_name, value):
        """display name of an enum value. On this build UEnum names are a packed FName list at +0x40 (low bit
        tagged) in value order; value() keeps returning plain ints so existing data stays comparable."""
        e = self.u.find(enum_name)
        if not e or not isinstance(value, int): return value
        base = self.p.u64(e + 0x40) & ~7
        nm = self.u.fname(base + 8 * value) if base else None
        return nm.split('::')[-1] if nm and nm.startswith(enum_name + '::') else value

    def enum_names(self, e):
        if e not in self.enum_cache:
            d, n = self.p.u64(e + 0x40), self.p.i32(e + 0x48)
            names = {}
            if d and 0 < n < 1024:
                raw = self.p.read(d, n * 16) or b''
                for i in range(len(raw) // 16):
                    nm = self.u.fname(d + i * 16)
                    val = struct.unpack_from('<q', raw, i * 16 + 8)[0]
                    names[val] = (nm or '?').split('::')[-1]
            self.enum_cache[e] = names
        return self.enum_cache[e]

    def obj_by_index(self, idx):
        chunks = self.p.u64(self.u.objarr)
        chunk = self.p.u64(chunks + 8 * (idx >> 16))
        return self.p.u64(chunk + (idx & 0xFFFF) * 0x18 + 8) if chunk else 0

    # ---------- values ----------
    def value(self, f, a, depth):
        t = self.ptype(f); p = self.p
        if t == 'IntProperty': return p.i32(a)
        if t == 'UInt32Property': return p.u32(a)
        if t == 'Int64Property': return struct.unpack('<q', p.read(a, 8) or b'\0' * 8)[0]
        if t == 'Int16Property': return struct.unpack('<h', p.read(a, 2) or b'\0\0')[0]
        if t == 'FloatProperty': return round(p.f32(a), 6)
        if t == 'DoubleProperty': return round(p.f64(a), 6)
        if t == 'BoolProperty':
            off, mask = (p.read(f + 0x71, 2) or b'\0\1')
            return bool((p.read(a + off, 1) or b'\0')[0] & mask)
        if t == 'ByteProperty':
            v = (p.read(a, 1) or b'\0')[0]
            e = p.u64(f + 0x70)
            return self.enum_names(e).get(v, v) if e else v
        if t == 'EnumProperty':
            size = p.i32(self.p.u64(f + 0x70) + 0x34) or 1
            v = int.from_bytes(p.read(a, size) or b'\0', 'little', signed=True)
            e = p.u64(f + 0x78)
            return self.enum_names(e).get(v, v) if e else v
        if t == 'NameProperty': return self.u.fname(a)
        if t == 'StrProperty': return self.fstring(a)
        if t == 'TextProperty': return self.text(a)
        if t in ('ObjectProperty', 'ClassProperty'):
            return self.obj(p.u64(a), depth)
        if t in ('SoftObjectProperty', 'SoftClassProperty'):
            asset = self.u.fname(a + 0x10)
            return None if not asset or asset == 'None' else asset   # soft reference: asset name only
        if t == 'WeakObjectProperty':
            idx = p.i32(a)
            return self.obj(self.obj_by_index(idx), depth) if idx > 0 else None
        if t == 'ArrayProperty':
            inner = p.u64(f + 0x78)
            d, n = p.u64(a), p.i32(a + 8)
            es = p.i32(inner + 0x34)
            if not d or n <= 0 or n > 4096: return []
            return [self.value(inner, d + i * es, depth) for i in range(n)]
        if t == 'StructProperty':
            st = p.u64(f + 0x70)
            nm = self.oname(st)
            if nm in ('Vector', 'Vector2D', 'Rotator'):
                fmt = '<dd' if nm == 'Vector2D' else '<ddd'
                return list(struct.unpack(fmt, p.read(a, struct.calcsize(fmt)) or b'\0' * struct.calcsize(fmt)))
            if nm == 'GameplayTag': return self.u.fname(a)
            if nm == 'DataTableRowHandle':
                return {'table': self.oname(p.u64(a)), 'row': self.u.fname(a + 8)}
            return self.struct(st, a, depth)
        if t == 'MapProperty':
            kp, vp = p.u64(f + 0x70), p.u64(f + 0x78)
            voff, stride = p.i32(f + 0x80), p.i32(f + 0x8C)
            out = {}
            for e in self.sparse(a, stride):
                k = self.value(kp, e, depth)
                out[str(k)] = self.value(vp, e + voff, depth)
            return out
        if t == 'SetProperty':
            ep, stride = p.u64(f + 0x70), p.i32(f + 0x80)
            return [self.value(ep, e, depth) for e in self.sparse(a, stride)]
        if 'Delegate' in t: return None
        return f'<{t}>'

    def sparse(self, a, stride):
        """element addresses of a TSparseArray (TSet/TMap storage)"""
        p = self.p
        d, n = p.u64(a), p.i32(a + 8)
        if not d or n <= 0 or n > 4096 or stride <= 0: return []
        sec = p.u64(a + 0x20)
        words = (n + 31) // 32
        bits = p.read(sec if sec else a + 0x10, 4 * words) or b''
        out = []
        for i in range(n):
            if i // 8 < len(bits) and bits[i // 8] >> (i % 8) & 1:
                out.append(d + i * stride)
        return out

    def struct(self, st, a, depth):
        out = {}
        if depth < 0: return '<...>'
        for name, off, size, f, owner in self.u.props(st):
            if owner in SKIP_OWNERS: continue
            t = self.ptype(f)
            if 'Delegate' in t: continue
            dim = self.p.i32(f + 0x30)
            if dim > 1:
                out[name] = [self.value(f, a + off + k * size, depth - 1) for k in range(min(dim, 64))]
            else:
                out[name] = self.value(f, a + off, depth - 1)
        return out

    def obj(self, o, depth):
        if not o: return None
        cn = self.cname(o)
        if cn == 'Class': return f'class {self.oname(o)}'
        if depth > 0 and self.expand(cn, o):
            d = {'_name': self.oname(o), '_class': cn}
            d.update(self.struct(self.u.cls(o), o, depth))
            return d
        return f'{self.oname(o)} <{cn}>'

    def alive(self, o, name=None):
        """o is still a live object (its slot in the object array points back at it) and, if given, still has that
        name. Blueprint classes are unloaded and loaded again at a new address between showdowns, so a cached
        class pointer must be checked before use."""
        if not o: return False
        idx = self.u.p.i32(o + 0xC)
        if idx < 0 or idx >= self.u.p.i32(self.u.objarr + 8): return False
        chunk = self.u.p.u64(self.u.p.u64(self.u.objarr) + 8 * (idx >> 16))
        if not chunk or self.u.p.u64(chunk + (idx & 0xFFFF) * 0x18 + 8) != o: return False
        return name is None or self.u.fname(o + 0x18) == name

    def value_of(self, o, clsname, prop, depth=0):
        """one reflected property of a live object, by class and property name"""
        import time
        hit = self.prop_cache.get(clsname)
        if isinstance(hit, tuple) and time.time() - hit[2] > 1:
            # Blueprint classes are unloaded and reloaded at a new address between showdowns; their property
            # records go with them, so the cached class is re-checked once a second
            if self.alive(hit[0], clsname): self.prop_cache[clsname] = hit = (hit[0], hit[1], time.time())
            else: hit = None
        if hit is None or (isinstance(hit, float) and time.time() - hit > 2):
            c = self.u.find(clsname, 'Class') or self.u.find(clsname, 'BlueprintGeneratedClass')                 or self.u.find(clsname, 'WidgetBlueprintGeneratedClass')
            # a Blueprint class loads only when the game first needs it: remember a miss for 2 s, never for good
            self.prop_cache[clsname] = (c, {n: (off, f) for n, off, size, f, owner in self.u.props(c)}, time.time()) \
                if c else time.time()
        if not isinstance(self.prop_cache[clsname], tuple): return None
        off, f = self.prop_cache[clsname][1].get(prop, (None, None))
        return None if f is None else self.value(f, o + off, depth)

    def dump(self, o, depth=None):
        d = {'_name': self.oname(o), '_class': self.cname(o)}
        d.update(self.struct(self.u.cls(o), o, self.max_depth if depth is None else depth))
        return d
