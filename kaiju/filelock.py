"""Shared and exclusive locks on a lock file, the same on Linux, macOS and Windows.

POSIX uses flock. Windows uses LockFileEx on the file's first byte, which has shared and exclusive modes too. The
lock files Kaiju uses hold no data, so Windows' mandatory byte locks block nothing but the other lockers. A lock
dies with its process (or its file handle) on every system.

One difference is hidden here: flock converts a held lock between shared and exclusive, while on Windows a
handle's own shared lock blocks its exclusive one. So on Windows every `lock` first drops what the handle holds.

Pure ASCII by project convention.
"""

import os
import time


class Busy(Exception):
    """A non-blocking lock was held by someone else."""


if os.name == "nt":
    import ctypes
    import msvcrt
    from ctypes import wintypes

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class _OVERLAPPED(ctypes.Structure):
        _fields_ = [("Internal", ctypes.c_void_p), ("InternalHigh", ctypes.c_void_p),
                    ("Offset", wintypes.DWORD), ("OffsetHigh", wintypes.DWORD), ("hEvent", wintypes.HANDLE)]

    _k32.LockFileEx.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                                ctypes.POINTER(_OVERLAPPED)]
    _k32.LockFileEx.restype = wintypes.BOOL
    _k32.UnlockFileEx.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                                  ctypes.POINTER(_OVERLAPPED)]
    _k32.UnlockFileEx.restype = wintypes.BOOL
    _EXCLUSIVE, _NOWAIT = 0x2, 0x1

    def _handle(fh):
        return wintypes.HANDLE(msvcrt.get_osfhandle(fh.fileno()))

    def unlock(fh):
        _k32.UnlockFileEx(_handle(fh), 0, 1, 0, ctypes.byref(_OVERLAPPED()))   # not held: fails, harmlessly

    def lock(fh, blocking=True, shared=False):
        unlock(fh)
        flags = (0 if shared else _EXCLUSIVE) | (0 if blocking else _NOWAIT)
        while not _k32.LockFileEx(_handle(fh), flags, 0, 1, 0, ctypes.byref(_OVERLAPPED())):
            err = ctypes.get_last_error()
            if err not in (33, 997):    # not ERROR_LOCK_VIOLATION / ERROR_IO_PENDING: a real failure, not a holder
                raise OSError(err, "LockFileEx failed: %s" % ctypes.FormatError(err))
            if not blocking:
                raise Busy()
            time.sleep(0.05)            # a blocking call that failed anyway (should not happen): try again

else:
    import fcntl

    def lock(fh, blocking=True, shared=False):
        """Take a lock on an open file; with blocking=False, raise Busy when another process holds it."""
        try:
            fcntl.flock(fh, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | (0 if blocking else fcntl.LOCK_NB))
        except BlockingIOError:
            raise Busy()

    def unlock(fh):
        fcntl.flock(fh, fcntl.LOCK_UN)
