"""Wait for Windows file notifications without polling session data."""
from __future__ import annotations
import ctypes as c
from ctypes import wintypes as w
import os
import struct
from pathlib import Path


class Overlapped(c.Structure):
    _fields_ = [("internal", c.c_size_t), ("internal_high", c.c_size_t),
                ("offset", w.DWORD), ("offset_high", w.DWORD), ("event", w.HANDLE)]


def library():
    dll = c.WinDLL("kernel32", use_last_error=True)
    pointer = c.POINTER(Overlapped)
    handle, dword, boolean = w.HANDLE, w.DWORD, w.BOOL
    signatures = {
        "CreateFileW": (handle, w.LPCWSTR, dword, dword, w.LPVOID, dword, dword, handle),
        "CreateEventW": (handle, w.LPVOID, boolean, boolean, w.LPCWSTR),
        "ReadDirectoryChangesW": (boolean, handle, w.LPVOID, dword, boolean, dword,
                                  c.POINTER(dword), pointer, w.LPVOID),
        "GetOverlappedResult": (boolean, handle, pointer, c.POINTER(dword), boolean),
        "WaitForSingleObject": (dword, handle, dword),
        "WaitForMultipleObjects": (dword, dword, c.POINTER(handle), boolean, dword),
        "CancelIoEx": (boolean, handle, pointer),
        "CloseHandle": (boolean, handle),
        "ResetEvent": (boolean, handle),
    }
    for name, (result, *args) in signatures.items():
        fn = getattr(dll, name)
        fn.argtypes, fn.restype = args, result
    return dll


class Changes:
    """Watch a single file, or return changed relative paths for a directory."""
    def __init__(self, path, *, directory=False, recursive=False):
        if os.name != "nt":
            raise OSError("当前系统未启用文件通知")
        self.k = library()
        self.name = None if directory else path.name.casefold()
        self.recursive = recursive
        self.paths = set()
        self.buf = c.create_string_buffer(32768)
        self.pending = False
        self.handle = self.k.CreateFileW(str(path if directory else path.parent), 1, 7, None, 3, 0x42000000, None)
        if self.handle == w.HANDLE(-1).value:
            raise c.WinError(c.get_last_error())
        self.event = self.k.CreateEventW(None, True, False, None)
        if not self.event:
            self.k.CloseHandle(self.handle)
            raise c.WinError(c.get_last_error())
        try:
            self._arm()
        except Exception:
            self.close()
            raise

    def _arm(self):
        self.k.ResetEvent(self.event)
        self.op = Overlapped(event=self.event)
        # Name, file size, last write. Ignore all unrelated filenames.
        if not self.k.ReadDirectoryChangesW(self.handle, self.buf, len(self.buf), self.recursive,
                                            0x19, None, c.byref(self.op), None):
            raise c.WinError(c.get_last_error())
        self.pending = True

    @staticmethod
    def wait_first(watches, timeout_ms):
        handles = (w.HANDLE * len(watches))(*(x.event for x in watches))
        result = watches[0].k.WaitForMultipleObjects(len(watches), handles, False, timeout_ms)
        if result == 258:
            return None
        if result >= len(watches):
            raise c.WinError(c.get_last_error())
        changed = watches[result]
        return changed if changed.wait(0) else None

    def wait(self, timeout_ms=25000):
        result = self.k.WaitForSingleObject(self.event, timeout_ms)
        if result == 258:
            return None
        if result != 0:
            raise c.WinError(c.get_last_error())
        size = w.DWORD()
        ok = self.k.GetOverlappedResult(self.handle, c.byref(self.op), c.byref(size), True)
        self.pending = False
        if not ok and c.get_last_error() != 1022:
            raise c.WinError(c.get_last_error())
        raw = self.buf.raw[:size.value]
        self._arm()
        self.paths.clear()
        if not raw:
            return True  # buffer overflow: resync scoped files
        offset = 0
        while offset + 12 <= len(raw):
            step, _action, length = struct.unpack_from("<III", raw, offset)
            name = raw[offset+12:offset+12+length].decode("utf-16le", errors="replace")
            if self.name is None or self.name == name.casefold():
                self.paths.add(Path(name))
            if not step:
                break
            offset += step
        return bool(self.paths)

    def close(self):
        if self.pending:
            self.k.CancelIoEx(self.handle, c.byref(self.op))
            self.k.GetOverlappedResult(self.handle, c.byref(self.op), c.byref(w.DWORD()), True)
            self.pending = False
        self.k.CloseHandle(self.event)
        self.k.CloseHandle(self.handle)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
