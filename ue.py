import struct, ctypes
from mem import Proc, MBI, k32

NAMEPOOL_BLOCKS = 0x8848990

class UE:
    def __init__(self, p=None):
        self.p = p or Proc()
        self.blocks = self.p.base + NAMEPOOL_BLOCKS
        self.ncache = {}

    def name(self, idx):
        if idx in self.ncache: return self.ncache[idx]
        blk = self.p.u64(self.blocks + 8 * (idx >> 16))
        if not blk: return None
        a = blk + 2 * (idx & 0xFFFF)
        h = self.p.read(a, 2)
        if not h: return None
        hdr = struct.unpack('<H', h)[0]
        ln = hdr >> 6; wide = hdr & 1
        if ln == 0 or ln > 1023: return None
        raw = self.p.read(a + 2, ln * (2 if wide else 1))
        if raw is None: return None
        s = raw.decode('utf-16le' if wide else 'latin-1', 'replace')
        self.ncache[idx] = s
        return s

    def fname(self, a):
        i = self.p.u32(a); n = self.p.u32(a + 4)
        s = self.name(i)
        if s is None: return None
        return s if n == 0 else f'{s}_{n-1}'

    def writable_module_regions(self):
        a = self.p.base
        while a < self.p.base + self.p.size:
            mbi = MBI(); k32.VirtualQueryEx(self.p.h, ctypes.c_void_p(a), ctypes.byref(mbi), ctypes.sizeof(mbi))
            if mbi.State == 0x1000 and mbi.Protect in (0x04, 0x08):
                yield a, mbi.RegionSize
            a += mbi.RegionSize

if __name__ == '__main__':
    u = UE()
    print([u.name(i) for i in range(0, 40, 2)][:10])

OBJOBJECTS = 0x8916980

def _objects(self):
    arr = self.p.base + OBJOBJECTS
    chunks = self.p.u64(arr); num = self.p.i32(arr + 8)
    for c in range((num + 0xFFFF) // 0x10000):
        chunk = self.p.u64(chunks + 8 * c)
        n = min(0x10000, num - c * 0x10000)
        data = self.p.read(chunk, n * 0x18)
        if not data: continue
        for k in range(n):
            o = struct.unpack_from('<Q', data, k * 0x18 + 8)[0]
            if o: yield c * 0x10000 + k, o
UE.objects = _objects

def _cls(self, o): return self.p.u64(o + 0x10)
def _outer(self, o): return self.p.u64(o + 0x20)
def _full(self, o):
    parts = []
    while o and len(parts) < 10:
        parts.append(self.fname(o + 0x18) or '?'); o = self.p.u64(o + 0x20)
    return '.'.join(reversed(parts))
UE.cls = _cls; UE.outer = _outer; UE.full = _full

def _props(self, cls):
    """yield (name, offset, size, ffield_addr) for class and supers"""
    out = []
    c = cls
    while c:
        f = self.p.u64(c + 0x50)
        while f:
            out.append((self.fname(f + 0x20), self.p.i32(f + 0x44), self.p.i32(f + 0x34), f, self.fname(c + 0x18)))
            f = self.p.u64(f + 0x18)
        c = self.p.u64(c + 0x40)
    return out
UE.props = _props

def _find(self, name, clsname=None):
    for i, o in self.objects():
        if self.fname(o + 0x18) == name and (clsname is None or self.fname(self.cls(o) + 0x18) == clsname):
            return o
UE.find = _find
