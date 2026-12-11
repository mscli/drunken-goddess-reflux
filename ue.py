import struct, ctypes
from mem import Proc, MBI, k32

# Known offsets for the December 2026 launch build. They are only hints: if they don't check out
# (game patched), both globals are found again by scanning the module's writable data.
NAMEPOOL_BLOCKS = 0x8848990
OBJOBJECTS = 0x8916980


class UE:
    def __init__(self, p=None, hints=True):
        self.p = p or Proc()
        self.ncache = {}
        b, o = self.p.base + NAMEPOOL_BLOCKS, self.p.base + OBJOBJECTS
        self.blocks = b if hints and self._is_blocks(b) else self._scan_blocks()
        self.objarr = o if hints and self._is_objarr(o) else self._scan_objarr()
        if not self.blocks or not self.objarr:
            raise RuntimeError('Unreal globals not found (name pool %s, object array %s)'
                               % (bool(self.blocks), bool(self.objarr)))

    # ---------- locating the globals ----------
    def _is_blocks(self, a):
        blk = self.p.u64(a)
        d = self.p.read(blk, 20) if blk else None
        return bool(d) and d[2:6] == b'None' and d[8:20] == b'ByteProperty'

    def _is_objarr(self, a):
        d = self.p.read(a, 0x18)
        if not d: return False
        chunks, num, mx, nch, mxch = struct.unpack_from('<Qiiii', d)
        if not (0 < num <= mx and mx == mxch * 0x10000 and nch == (num + 0xFFFF) // 0x10000): return False
        c0 = self.p.u64(chunks)
        items = self.p.read(c0, 0x30) if c0 else None
        if not items: return False
        for k in range(2):   # UObject::InternalIndex at +0xC must equal its slot
            o = struct.unpack_from('<Q', items, k * 0x18 + 8)[0]
            if not o or self.p.i32(o + 0xC) != k: return False
        return True

    def _qwords(self):
        for base, size in self.writable_module_regions():
            data = self.p.read(base, size)
            if data:
                yield base, data

    def _scan_blocks(self):
        # name blocks are 64 KB aligned heap allocations stored back to back
        for base, data in self._qwords():
            for i in range(0, len(data) - 16, 8):
                q, q2 = struct.unpack_from('<QQ', data, i)
                if q and not q & 0xFFFF and q2 and not q2 & 0xFFFF and self._is_blocks(base + i):
                    return base + i
        return None

    def _scan_objarr(self):
        for base, data in self._qwords():
            for i in range(0, len(data) - 0x18, 8):
                num, mx, nch, mxch = struct.unpack_from('<iiii', data, i + 8)
                if 0 < num <= mx and mx == mxch * 0x10000 and nch == (num + 0xFFFF) // 0x10000 \
                        and self._is_objarr(base + i):
                    return base + i
        return None

    # ---------- names ----------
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

    # ---------- objects ----------
    def objects(self):
        chunks = self.p.u64(self.objarr); num = self.p.i32(self.objarr + 8)
        for c in range((num + 0xFFFF) // 0x10000):
            chunk = self.p.u64(chunks + 8 * c)
            n = min(0x10000, num - c * 0x10000)
            data = self.p.read(chunk, n * 0x18)
            if not data: continue
            for k in range(n):
                o = struct.unpack_from('<Q', data, k * 0x18 + 8)[0]
                if o: yield c * 0x10000 + k, o

    def cls(self, o): return self.p.u64(o + 0x10)
    def outer(self, o): return self.p.u64(o + 0x20)

    def full(self, o):
        parts = []
        while o and len(parts) < 10:
            parts.append(self.fname(o + 0x18) or '?'); o = self.p.u64(o + 0x20)
        return '.'.join(reversed(parts))

    def props(self, cls):
        """(name, offset, size, ffield_addr, owner_class_name) for a class/struct and its supers"""
        out = []
        c = cls
        while c:
            f = self.p.u64(c + 0x50)
            while f:
                out.append((self.fname(f + 0x20), self.p.i32(f + 0x44), self.p.i32(f + 0x34), f, self.fname(c + 0x18)))
                f = self.p.u64(f + 0x18)
            c = self.p.u64(c + 0x40)
        return out

    def alive(self, o, name=None):
        """o is still a live object (its slot in the object array points back at it) and, if given, still has that
        name. Blueprint classes are unloaded and loaded again at a new address between showdowns, so a cached
        class pointer must be checked before use."""
        if not o: return False
        idx = self.p.i32(o + 0xC)
        if idx < 0 or idx >= self.p.i32(self.objarr + 8): return False
        chunk = self.p.u64(self.p.u64(self.objarr) + 8 * (idx >> 16))
        if not chunk or self.p.u64(chunk + (idx & 0xFFFF) * 0x18 + 8) != o: return False
        return name is None or self.fname(o + 0x18) == name

    def find(self, name, clsname=None):
        for i, o in self.objects():
            if self.fname(o + 0x18) == name and (clsname is None or self.fname(self.cls(o) + 0x18) == clsname):
                return o


if __name__ == '__main__':
    import time
    t = time.time(); u = UE(hints=False)
    print(f'scan: blocks +{u.blocks - u.p.base:#x}  objects +{u.objarr - u.p.base:#x}  ({time.time() - t:.1f}s)')
    print(u.name(0), u.full(next(u.objects())[1]))
