"""Dev tool: rough view of a Blueprint function's bytecode - lists the objects/properties it references,
in order, plus small int constants. usage: python tools/bpscript.py <BlueprintClassName> [function substring]"""
import os, struct, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from ue import UE

u = UE(); p = u.p
objs = {o for i, o in u.objects()}


def script(fn):
    d, n = p.u64(fn + 0x60), p.i32(fn + 0x68)
    return p.read(d, n) if d and 0 < n < 1 << 20 else b''


def ffield_name(a):
    # FField: Class at 0x08 (FFieldClass name at +0), Name at 0x20
    c = p.u64(a + 8)
    if not c: return None
    cn = u.fname(c + 8)   # FFieldClass name is at +8
    if cn and cn.endswith('Property'):
        return f'{u.fname(a + 0x20)}:{cn}'
    return None


def show(fn):
    b = script(fn)
    print(f'--- {u.full(fn)} ({len(b)} bytes)')
    i, last = 0, None
    while i + 8 <= len(b):
        q = struct.unpack_from('<Q', b, i)[0]
        txt = None
        if q in objs:
            txt = f'{u.fname(q + 0x18)} <{u.fname(u.cls(q) + 0x18)}>'
        elif 0x10000 < q < 0x7fffffffffff:
            txt = ffield_name(q)
        if txt:
            if txt != last: print(f'  {i:5d}  {txt}')
            last = txt; i += 8; continue
        if b[i] == 0x1D and i + 5 <= len(b):   # EX_IntConst
            v = struct.unpack_from('<i', b, i + 1)[0]
            if -1000 < v < 100000: print(f'  {i:5d}  int {v}')
            i += 5; continue
        if b[i] == 0x1E and i + 5 <= len(b):   # EX_FloatConst
            v = struct.unpack_from('<f', b, i + 1)[0]
            if 1e-4 < abs(v) < 1e5: print(f'  {i:5d}  float {v:g}')
            i += 5; continue
        i += 1


if __name__ == '__main__':
    cls = sys.argv[1]; want = sys.argv[2] if len(sys.argv) > 2 else ''
    for i, o in u.objects():
        if u.fname(u.cls(o) + 0x18) == 'Function' and u.fname(u.outer(o) + 0x18) == cls and want in (u.fname(o + 0x18) or ''):
            show(o)
