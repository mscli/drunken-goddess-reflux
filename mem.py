import ctypes, ctypes.wintypes as wt, struct

k32 = ctypes.WinDLL('kernel32', use_last_error=True)
PROCESS_VM_READ = 0x10; PROCESS_QUERY_INFORMATION = 0x400
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
WAIT_TIMEOUT = 0x102

class MBI(ctypes.Structure):
    _fields_ = [('BaseAddress', ctypes.c_void_p), ('AllocationBase', ctypes.c_void_p),
                ('AllocationProtect', wt.DWORD), ('PartitionId', wt.WORD), ('RegionSize', ctypes.c_size_t),
                ('State', wt.DWORD), ('Protect', wt.DWORD), ('Type', wt.DWORD)]

class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [('dwSize', wt.DWORD), ('cntUsage', wt.DWORD), ('th32ProcessID', wt.DWORD),
                ('th32DefaultHeapID', ctypes.c_void_p), ('th32ModuleID', wt.DWORD),
                ('cntThreads', wt.DWORD), ('th32ParentProcessID', wt.DWORD),
                ('pcPriClassBase', wt.LONG), ('dwFlags', wt.DWORD), ('szExeFile', ctypes.c_wchar * 260)]

class MODULEENTRY32(ctypes.Structure):
    _fields_ = [('dwSize', wt.DWORD), ('th32ModuleID', wt.DWORD), ('th32ProcessID', wt.DWORD),
                ('GlblcntUsage', wt.DWORD), ('ProccntUsage', wt.DWORD), ('modBaseAddr', ctypes.c_void_p),
                ('modBaseSize', wt.DWORD), ('hModule', wt.HMODULE), ('szModule', ctypes.c_char * 256),
                ('szExePath', ctypes.c_char * 260)]

EXE = 'PUKEY_GODDESS_SHOT_TRICK-Win64-Shipping.exe'

def find_pid(exe=EXE):
    """Find the game PID via Win32 process snapshot (no subprocess or console window)."""
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)
    if not snap or snap == INVALID_HANDLE_VALUE:
        return None
    try:
        pe = PROCESSENTRY32W(); pe.dwSize = ctypes.sizeof(pe)
        target = exe.lower()
        ok = k32.Process32FirstW(snap, ctypes.byref(pe))
        while ok:
            if pe.szExeFile.lower() == target:
                return int(pe.th32ProcessID)
            ok = k32.Process32NextW(snap, ctypes.byref(pe))
        return None
    finally:
        k32.CloseHandle(snap)

class Proc:
    def __init__(self, pid=None):
        self.h = None
        self.pid = pid or find_pid()
        if not self.pid:
            raise RuntimeError('game not running')
        self.h = k32.OpenProcess(PROCESS_VM_READ | PROCESS_QUERY_INFORMATION, False, self.pid)
        if not self.h:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            self.base, self.size = self._module()
        except Exception:
            self.close()
            raise

    def alive(self):
        return bool(self.h) and k32.WaitForSingleObject(self.h, 0) == WAIT_TIMEOUT

    def close(self):
        h, self.h = getattr(self, 'h', None), None
        if h:
            try: k32.CloseHandle(h)
            except Exception: pass

    def __del__(self):
        self.close()

    def _module(self):
        snap = k32.CreateToolhelp32Snapshot(0x8 | 0x10, self.pid)
        me = MODULEENTRY32(); me.dwSize = ctypes.sizeof(me)
        ok = k32.Module32First(snap, ctypes.byref(me))
        while ok:
            if me.szModule.decode().lower() == EXE.lower():
                k32.CloseHandle(snap)
                return me.modBaseAddr, me.modBaseSize
            ok = k32.Module32Next(snap, ctypes.byref(me))
        k32.CloseHandle(snap)
        raise RuntimeError('module not found')

    def read(self, addr, n):
        buf = ctypes.create_string_buffer(n); got = ctypes.c_size_t()
        if not k32.ReadProcessMemory(self.h, ctypes.c_void_p(addr), buf, n, ctypes.byref(got)) or got.value != n:
            return None
        return buf.raw

    def u64(self, a):
        b = self.read(a, 8); return struct.unpack('<Q', b)[0] if b else 0
    def u32(self, a):
        b = self.read(a, 4); return struct.unpack('<I', b)[0] if b else 0
    def i32(self, a):
        b = self.read(a, 4); return struct.unpack('<i', b)[0] if b else 0
    def f32(self, a):
        b = self.read(a, 4); return struct.unpack('<f', b)[0] if b else 0.0
    def f64(self, a):
        b = self.read(a, 8); return struct.unpack('<d', b)[0] if b else 0.0

    def regions(self, private_only=True):
        a = 0; mbi = MBI()
        while k32.VirtualQueryEx(self.h, ctypes.c_void_p(a), ctypes.byref(mbi), ctypes.sizeof(mbi)):
            base = mbi.BaseAddress or 0
            if mbi.State == 0x1000 and mbi.Protect in (0x04, 0x40) and (not private_only or mbi.Type == 0x20000):
                yield base, mbi.RegionSize
            a = base + mbi.RegionSize
            if a >= 0x7FFFFFFFFFFF: break

    def scan(self, pattern, regions=None, first=False):
        hits = []
        for base, size in (regions or self.regions()):
            off = 0
            while off < size:
                chunk = min(size - off, 0x1000000)
                data = self.read(base + off, chunk)
                if data:
                    i = data.find(pattern)
                    while i != -1:
                        hits.append(base + off + i)
                        if first: return hits
                        i = data.find(pattern, i + 1)
                off += chunk
        return hits
