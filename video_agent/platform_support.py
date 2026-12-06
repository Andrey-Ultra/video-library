"""OS leases and detached children shared by the HTTP service and workers.

Unix keeps native flock and inherited open-file-description leases. Windows
locks are process-owned: the child reacquires its lease and acknowledges it
before the caller releases the surrounding enqueue guard.
"""

from __future__ import annotations

import argparse
import ctypes
import errno
import os
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

WINDOWS = os.name == "nt"
LEASE_START_TIMEOUT = 30.0

if not WINDOWS:
    from fcntl import LOCK_EX, LOCK_NB, LOCK_SH, LOCK_UN, flock
else:
    LOCK_SH, LOCK_EX, LOCK_NB, LOCK_UN = 1, 2, 4, 8

    def flock(file, operation):
        """Lock byte zero using LockFileEx, including real shared reader leases."""
        import msvcrt
        from ctypes import wintypes

        class Overlapped(ctypes.Structure):
            _fields_ = [
                ("Internal", ctypes.c_size_t),
                ("InternalHigh", ctypes.c_size_t),
                ("Offset", wintypes.DWORD),
                ("OffsetHigh", wintypes.DWORD),
                ("hEvent", wintypes.HANDLE),
            ]

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.LockFileEx.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD,
            wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(Overlapped),
        ]
        kernel.LockFileEx.restype = wintypes.BOOL
        kernel.UnlockFileEx.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD,
            wintypes.DWORD, ctypes.POINTER(Overlapped),
        ]
        kernel.UnlockFileEx.restype = wintypes.BOOL
        fd = file if isinstance(file, int) else file.fileno()
        handle = msvcrt.get_osfhandle(fd)
        overlapped = Overlapped()
        # Conversion (Store initialization -> shared access) is a release/acquire
        # on Windows. The schema is committed before that conversion happens.
        if not kernel.UnlockFileEx(handle, 0, 1, 0, ctypes.byref(overlapped)):
            error = ctypes.get_last_error()
            if error != 158:  # ERROR_NOT_LOCKED
                raise ctypes.WinError(error)
        if operation & LOCK_UN:
            return
        flags = (2 if operation & LOCK_EX else 0) | (1 if operation & LOCK_NB else 0)
        if not kernel.LockFileEx(handle, flags, 0, 1, 0, ctypes.byref(overlapped)):
            error = ctypes.get_last_error()
            if error in (32, 33):  # ERROR_SHARING_VIOLATION / ERROR_LOCK_VIOLATION
                raise BlockingIOError(errno.EAGAIN, "File lease is already held")
            raise ctypes.WinError(error)


def file_identity(stat):
    """Keep wide Windows/ReFS IDs lossless in SQLite's dynamically typed columns."""
    def key(value):
        value = int(value)
        return value if -(1 << 63) <= value < (1 << 63) else f"wide:{value:x}"

    return key(stat.st_dev), key(stat.st_ino)


def detached_options():
    if WINDOWS:
        return {
            "creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
            "close_fds": True,
        }
    return {"start_new_session": True}


def add_lease_arguments(parser: argparse.ArgumentParser):
    parser.add_argument("--lock-fd", type=int)
    parser.add_argument("--lock-file")
    parser.add_argument("--ready-file")


def acquire_child_lease(args):
    """Return a caller-owned descriptor; closing it releases the worker lease."""
    if args.lock_fd is not None:
        if WINDOWS:
            raise ValueError("Inherited POSIX lease descriptors are not supported on Windows")
        os.set_inheritable(args.lock_fd, False)
        return args.lock_fd
    if not args.lock_file or not args.ready_file:
        raise ValueError("A worker lease descriptor or lease/ready file pair is required")
    fd = os.open(args.lock_file, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        deadline = time.monotonic() + LEASE_START_TIMEOUT
        while True:
            try:
                flock(fd, LOCK_EX | LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise TimeoutError("Could not acquire the detached worker lease") from None
                time.sleep(0.02)
        os.set_inheritable(fd, False)
        ready = Path(args.ready_file)
        pending = ready.with_name(ready.name + ".writing")
        try:
            with pending.open("x", encoding="ascii") as stream:
                stream.write(str(os.getpid()))
            # Publish only after closing the file: Windows cannot unlink a
            # ready file while the child still has its writer handle open.
            os.replace(pending, ready)
        finally:
            pending.unlink(missing_ok=True)
        return fd
    except BaseException:
        os.close(fd)
        raise


def spawn_with_lease(command, lease, **kwargs):
    """Start a detached owner without an unlocked launch/recovery race.

    Call while holding queue_guard (or the downloader's equivalent launch guard).
    The parent lease remains open on Unix, and is closed during Windows handoff.
    Existing callers may safely close it again in their finally block.
    """
    # Worker/downloader logs are read as UTF-8 by both interfaces. In particular,
    # Windows must not inherit a legacy code page for Russian source filenames.
    environment = dict(os.environ if kwargs.get("env") is None else kwargs["env"])
    environment["PYTHONUTF8"] = "1"
    environment["PYTHONUNBUFFERED"] = "1"
    kwargs["env"] = environment
    if not WINDOWS:
        return subprocess.Popen(
            [*command, "--lock-fd", str(lease.fileno())],
            pass_fds=(lease.fileno(),),
            **detached_options(),
            **kwargs,
        )
    ready = Path(tempfile.gettempdir()) / f"video-library-lease-{uuid.uuid4().hex}.ready"
    child = None
    try:
        child = subprocess.Popen(
            [*command, "--lock-file", str(Path(lease.name).resolve()), "--ready-file", str(ready)],
            **detached_options(),
            **kwargs,
        )
        lease.close()
        deadline = time.monotonic() + LEASE_START_TIMEOUT
        while True:
            try:
                if ready.read_text(encoding="ascii") == str(child.pid):
                    return child
            except FileNotFoundError:
                pass
            if child.poll() is not None:
                raise OSError("Detached worker exited before acquiring its lease")
            if time.monotonic() >= deadline:
                raise TimeoutError("Detached worker did not acknowledge its lease")
            time.sleep(0.02)
    except BaseException:
        if child is not None and child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=3)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=3)
        raise
    finally:
        try:
            ready.unlink(missing_ok=True)
        except OSError:
            # Antivirus/indexing can briefly hold a Windows temp file. A stale
            # handshake file must not turn a successfully started job into an error.
            pass


class ParentProcess:
    """Watch a specific parent process; Windows parent PIDs are not reparented."""

    def __init__(self, pid):
        self.pid = pid
        self.handle = None
        self.kernel = None
        if WINDOWS and pid:
            from ctypes import wintypes

            self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            self.kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            self.kernel.OpenProcess.restype = wintypes.HANDLE
            self.kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            self.kernel.WaitForSingleObject.restype = wintypes.DWORD
            self.kernel.CloseHandle.argtypes = [wintypes.HANDLE]
            self.kernel.CloseHandle.restype = wintypes.BOOL
            self.handle = self.kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE

    def alive(self):
        if not self.pid:
            return True
        if WINDOWS:
            return bool(self.handle) and self.kernel.WaitForSingleObject(self.handle, 0) == 258
        return os.getppid() == self.pid

    def close(self):
        if self.handle:
            self.kernel.CloseHandle(self.handle)
            self.handle = None


def assert_files_closed(files):
    """Read-only open-handle check for destructive index/model operations."""
    files = [str(Path(p).resolve()) for p in files if Path(p).is_file()]
    if not files:
        return
    if WINDOWS:
        _windows_assert_files_closed(files)
        return
    lsof = shutil.which("lsof")
    if not lsof and Path("/usr/sbin/lsof").is_file():
        lsof = "/usr/sbin/lsof"
    if lsof:
        result = subprocess.run([lsof, "-t", "--", *files], capture_output=True, text=True, timeout=15)
        if result.returncode == 0 or result.stdout.strip():
            raise RuntimeError("Files are open in another process. Close active requests and retry.")
        if result.returncode != 1:
            raise RuntimeError("Could not verify open files; nothing was changed.")
        return
    proc = Path("/proc")
    if not proc.is_dir():
        raise RuntimeError("Cannot verify open files: lsof is unavailable.")
    wanted = {(p.stat().st_dev, p.stat().st_ino) for p in map(Path, files)}
    _proc_assert_files_closed(proc, wanted)


def _proc_assert_files_closed(proc, wanted):
    for process in proc.iterdir():
        if not process.name.isdecimal():
            continue
        try:
            for fd in (process / "fd").iterdir():
                try:
                    stat = fd.stat()
                except (FileNotFoundError, PermissionError):
                    continue
                if (stat.st_dev, stat.st_ino) in wanted:
                    raise RuntimeError("Files are open in another process. Close active requests and retry.")
        except (FileNotFoundError, PermissionError):
            # Like an unprivileged lsof, /proc exposes only inspectable processes.
            pass
        try:
            # A mapping outlives its descriptor: safetensors can close the file
            # while the model still reads its mapped weights.
            with (process / "maps").open(encoding="utf-8", errors="replace") as mappings:
                for mapping in mappings:
                    fields = mapping.split(maxsplit=5)
                    if len(fields) < 5:
                        continue
                    try:
                        major, minor = (int(value, 16) for value in fields[3].split(":"))
                        identity = (os.makedev(major, minor), int(fields[4]))
                    except (ValueError, OverflowError):
                        continue
                    if identity in wanted:
                        raise RuntimeError("Files are open in another process. Close active requests and retry.")
        except (FileNotFoundError, PermissionError):
            pass


def _windows_assert_files_closed(files):
    """Restart Manager finds open handles/mappings without rename/delete probes."""
    from ctypes import wintypes

    manager = ctypes.WinDLL("rstrtmgr", use_last_error=True)
    manager.RmStartSession.argtypes = [ctypes.POINTER(wintypes.DWORD), wintypes.DWORD, wintypes.LPWSTR]
    manager.RmStartSession.restype = wintypes.DWORD
    manager.RmRegisterResources.argtypes = [
        wintypes.DWORD, wintypes.UINT, ctypes.POINTER(wintypes.LPCWSTR),
        wintypes.UINT, ctypes.c_void_p, wintypes.UINT, ctypes.c_void_p,
    ]
    manager.RmRegisterResources.restype = wintypes.DWORD
    manager.RmGetList.argtypes = [
        wintypes.DWORD, ctypes.POINTER(wintypes.UINT), ctypes.POINTER(wintypes.UINT),
        ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD),
    ]
    manager.RmGetList.restype = wintypes.DWORD
    manager.RmEndSession.argtypes = [wintypes.DWORD]
    manager.RmEndSession.restype = wintypes.DWORD
    session = wintypes.DWORD()
    key = ctypes.create_unicode_buffer(33)
    if manager.RmStartSession(ctypes.byref(session), 0, key):
        raise RuntimeError("Could not check open files; nothing was changed.")
    try:
        for start in range(0, len(files), 256):
            batch = files[start : start + 256]
            resources = (wintypes.LPCWSTR * len(batch))(*batch)
            if manager.RmRegisterResources(session, len(batch), resources, 0, None, 0, None):
                raise RuntimeError("Could not check open files; nothing was changed.")
        needed, count, reasons = wintypes.UINT(), wintypes.UINT(), wintypes.DWORD()
        result = manager.RmGetList(session, ctypes.byref(needed), ctypes.byref(count), None, ctypes.byref(reasons))
        if result == 234 or needed.value:  # ERROR_MORE_DATA: at least one affected process.
            raise RuntimeError("Files are open in another process. Close active requests and retry.")
        if result:
            raise RuntimeError("Could not verify open files; nothing was changed.")
    finally:
        manager.RmEndSession(session)
