"""Dev tool: dump live Unreal objects/properties of the running game.
usage: python tools/explore.py <instance-of-class-name> [depth]
       python tools/explore.py --classes <regex>"""
import os, re, struct, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from ue import UE

u = UE(); p = u.p


def ptype(f):
    return u.fname(p.u64(f + 8) + 8) or '?'


def fmt(f, a, depth, ind):
    t = ptype(f); size = p.i32(f + 0x34)
    if t == 'BoolProperty':
        off, mask = p.read(f + 0x79, 1)[0], p.read(f + 0x7A, 1)[0]
        return str(bool(p.read(a - p.i32(f + 0x44) + p.i32(f + 0x44) + off, 1)[0] & mask)) if False else \
            str(bool((p.read(a + off, 1) or b'\0')[0] & mask))
    if t == 'IntProperty': return str(p.i32(a))
    if t == 'UInt32Property': return str(p.u32(a))
    if t == 'Int64Property': return str(struct.unpack('<q', p.read(a, 8))[0])
    if t == 'FloatProperty': return f'{p.f32(a):g}'
    if t == 'DoubleProperty': return f'{p.f64(a):g}'
    if t in ('ByteProperty',): return str(p.read(a, 1)[0])
    if t == 'EnumProperty':
        e = p.u64(f + 0x80)
        return f'{p.read(a, 1)[0]} ({u.fname(e + 0x18) if e else "?"})'
    if t == 'NameProperty': return u.fname(a) or '?'
    if t in ('ObjectProperty', 'WeakObjectProperty', 'ClassProperty', 'SoftObjectProperty'):
        if t == 'WeakObjectProperty': return '(weak)'
        o = p.u64(a)
        if not o: return 'null'
        s = f'{u.fname(o + 0x18)} <{u.fname(u.cls(o) + 0x18)}> @{o:x}'
        if depth > 0 and t == 'ObjectProperty':
            s += '\n' + dump(o, depth - 1, ind + '    ')
        return s
    if t == 'ArrayProperty':
        data, n = p.u64(a), p.i32(a + 8)
        inner = p.u64(f + 0x78)
        es = p.i32(inner + 0x34)
        out = f'[{n}]'
        for i in range(min(n, 12)):
            out += '\n' + ind + f'    [{i}] ' + fmt(inner, data + i * es, depth, ind + '    ')
        return out
    if t == 'StructProperty':
        st = p.u64(f + 0x78)
        nm = u.fname(st + 0x18)
        if depth <= 0 or nm in ('Vector', 'Rotator', 'Transform', 'LinearColor'):
            if nm == 'Vector': return 'Vector(%.1f, %.1f, %.1f)' % struct.unpack('<ddd', p.read(a, 24))
            return f'<{nm}>'
        return f'<{nm}>\n' + dump_struct(st, a, depth - 1, ind + '    ')
    if t == 'MapProperty':
        return f'<map n={p.i32(a + 8)}>'
    if t == 'TextProperty': return '<text>'
    if t == 'StrProperty':
        d, n = p.u64(a), p.i32(a + 8)
        return repr(p.read(d, n * 2).decode('utf-16le', 'replace').rstrip('\0')) if d and 0 < n < 512 else "''"
    return f'<{t} size {size}>'


SKIP_OWNERS = {'Object', 'Actor', 'ActorComponent', 'SceneComponent', 'PrimitiveComponent', 'Pawn', 'Character', 'Info'}


def dump_struct(st, a, depth, ind):
    lines = []
    for n, o, s, f, cl in u.props(st):
        if cl in SKIP_OWNERS: continue
        t = ptype(f)
        if 'Delegate' in t: continue
        lines.append(f'{ind}{n} = {fmt(f, a + o, depth, ind)}')
    return '\n'.join(lines)


def dump(o, depth=0, ind=''):
    return dump_struct(u.cls(o), o, depth, ind)


def instances(clsname):
    c = u.find(clsname, 'Class')
    if not c:
        c = u.find(clsname)
    out = []
    for i, o in u.objects():
        k = u.cls(o)
        for _ in range(20):
            if not k: break
            if k == c:
                if not (u.fname(o + 0x18) or '').startswith('Default__'): out.append(o)
                break
            k = p.u64(k + 0x40)
    return out


if __name__ == '__main__':
    if sys.argv[1] == '--classes':
        pat = re.compile(sys.argv[2], re.I)
        for i, o in u.objects():
            if u.fname(u.cls(o) + 0x18) == 'Class' and pat.search(u.fname(o + 0x18) or ''):
                print(u.full(o))
        sys.exit()
    depth = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    for o in instances(sys.argv[1]):
        print(f'=== {u.full(o)} <{u.fname(u.cls(o) + 0x18)}> @{o:x}')
        print(dump(o, depth, '  '))
