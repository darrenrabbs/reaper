"""How much space deleting something would really give back.

On APFS a copy can be a clone: it shares its data with the original until one of them
changes, so du counts it in full but deleting it frees almost nothing. macOS can say how
many bytes of a file are its own (ATTR_CMNEXT_PRIVATESIZE), which is what deleting it frees.
This asks for that through getattrlist, with ctypes from the standard library.

private_kb() returns None where that isn't available (another file system, an older macOS,
Linux), and callers then keep the du size.
"""

import ctypes
import ctypes.util
import os
import struct
import sys
import time

ATTR_BIT_MAP_COUNT = 5
ATTR_CMN_RETURNED_ATTRS = 0x80000000
ATTR_CMNEXT_PRIVATESIZE = 0x00000008
FSOPT_NOFOLLOW = 0x00000001
FSOPT_ATTR_CMN_EXTENDED = 0x00000020


class _AttrList(ctypes.Structure):
    _fields_ = [("bitmapcount", ctypes.c_ushort), ("reserved", ctypes.c_uint16),
                ("commonattr", ctypes.c_uint32), ("volattr", ctypes.c_uint32),
                ("dirattr", ctypes.c_uint32), ("fileattr", ctypes.c_uint32),
                ("forkattr", ctypes.c_uint32)]      # the extended common attributes go here


_libc = None


def _getattrlist():
    global _libc
    if sys.platform != "darwin":
        return None
    if _libc is None:
        try:
            _libc = ctypes.CDLL(ctypes.util.find_library("c") or "libc.dylib", use_errno=True)
            _libc.getattrlist.argtypes = [ctypes.c_char_p, ctypes.POINTER(_AttrList), ctypes.c_void_p,
                                          ctypes.c_size_t, ctypes.c_uint32]
            _libc.getattrlist.restype = ctypes.c_int
        except (OSError, AttributeError):
            _libc = False
    return _libc.getattrlist if _libc else None


def file_private_bytes(path: str) -> int | None:
    """Bytes of this file that no clone shares, or None if macOS can't say."""
    call = _getattrlist()
    if call is None:
        return None
    request = _AttrList(ATTR_BIT_MAP_COUNT, 0, ATTR_CMN_RETURNED_ATTRS, 0, 0, 0, ATTR_CMNEXT_PRIVATESIZE)
    buf = ctypes.create_string_buffer(64)
    if call(os.fsencode(path), ctypes.byref(request), buf, len(buf), FSOPT_NOFOLLOW | FSOPT_ATTR_CMN_EXTENDED) != 0:
        return None
    # u_int32 length, attribute_set_t (five u_int32: common, vol, dir, file, extended), off_t
    _, _, _, _, _, returned = struct.unpack_from("=IIIIII", buf.raw, 0)
    if not returned & ATTR_CMNEXT_PRIVATESIZE:
        return None
    return struct.unpack_from("=q", buf.raw, 24)[0]


def private_kb(path, budget_sec: float = 20.0, private=None, max_files: int = 300_000) -> int | None:
    """KB that deleting `path` (a file or a folder) would free: the sum of the bytes no clone
    shares. None when macOS can't say, or the folder is too big to finish within the budget."""
    private = private or file_private_bytes
    path = str(path)
    if os.path.islink(path):
        return 0
    if not os.path.isdir(path):
        size = private(path)
        return None if size is None else size // 1024
    total, files = 0, 0
    deadline = time.monotonic() + budget_sec
    for dirpath, dirnames, filenames in os.walk(path, onerror=lambda e: None):
        dirnames[:] = [d for d in dirnames if not os.path.islink(os.path.join(dirpath, d))]
        for name in filenames:
            full = os.path.join(dirpath, name)
            if os.path.islink(full):
                continue
            size = private(full)
            if size is None:
                return None
            total += size
            files += 1
            if files % 500 == 0 and (time.monotonic() > deadline or files > max_files):
                return None
    return total // 1024
