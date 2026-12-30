"""Runs in the target project's interpreter. Standard library and lg_codec only.

Usage: python -B lg_worker.py <request.json> <result.json>
Blocks network, databases, file writes and subprocesses before any target code is imported (D-012, NFR-05).
"""
from __future__ import annotations

import ast
import asyncio
import builtins
import datetime as _dt
import dis
import enum
import errno
import importlib
import importlib.machinery
import importlib.util
import inspect
import io
import ipaddress
import itertools
import json
import os
import queue
import random
import re
import select
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import types
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import lg_codec  # noqa: E402
import lg_scope  # noqa: E402
import lg_stubs  # noqa: E402
import lgrand  # noqa: E402

BLOCKS: list[str] = []
CALL_TIMEOUT_S = 5
SHORT_TIMEOUT_S = 0.5
MAX_TIMEOUTS = 10
FUNCTION_BUDGET_S = 10.0  # all inputs of one function together; the rest are skipped and reported as slow
# Sprint 7.7, /legacyguard:characterize (request key "characterize"): off for every other run. call_limit caps every
# call, every `self` probe and every argument build; code is the target's own code object (None when it has none),
# for telling whether a raise entered the function body.
CHAR = {"on": False, "call_limit": float(CALL_TIMEOUT_S), "code": None}


class GuardBlocked(BaseException):
    """BaseException, so a target's `except Exception` cannot hide that it tried."""


class CallTimeout(BaseException):
    pass


def _blocker(kind: str):
    def block(*args, **kwargs):
        BLOCKS.append(kind)
        raise GuardBlocked(f"{kind} is blocked during the behavioral diff")
    return block


def _is_ip_literal(host) -> bool:
    try:
        ipaddress.ip_address(host.decode() if isinstance(host, bytes) else host)
        return True
    except (ValueError, AttributeError, UnicodeDecodeError):
        return False


def _is_loopback_literal(host) -> bool:
    try:
        return ipaddress.ip_address(host.decode() if isinstance(host, bytes) else host).is_loopback
    except (ValueError, AttributeError, TypeError, UnicodeDecodeError):
        return False


def install_blocks() -> None:
    net = _blocker("network")
    socket.socket.connect = net
    socket.socket.connect_ex = net
    socket.socket.sendto = net
    socket.create_connection = net
    real_getaddrinfo = socket.getaddrinfo

    def guarded_getaddrinfo(host, *args, **kwargs):
        # A numeric address needs no lookup, so nothing leaves the machine. Libraries probe with one at import
        # (Ansible checks socket.getaddrinfo('127.0.0.1', ...) to decide on a patch). Names are still refused.
        if host is None or _is_ip_literal(host):
            return real_getaddrinfo(host, *args, **kwargs)
        return net()

    socket.getaddrinfo = guarded_getaddrinfo
    # Name lookups outside getaddrinfo (Sprint 7.5 CI fix). A lookup runs in C, so a slow resolver is not cut by the
    # per-call alarm; none of these patches ever calls the real resolver. Questions about this machine get fixed local
    # answers, the same in every tree: socket.getfqdn() of "", gethostname() or "localhost" (Django's DNS_NAME, read by
    # make_msgid for every e-mail, even with the locmem backend) is "localhost", and gethostbyname of those names is
    # 127.0.0.1 (a settings module doing gethostbyname(gethostname()) still imports). A loopback address reverses to
    # "localhost" without a hosts-file or DNS query; getnameinfo with NI_NUMERICHOST needs no lookup and is answered
    # from the address itself. An IP literal passes a forward lookup unchanged. Everything else (another name, a
    # reverse lookup of any other address) is refused as network; GuardBlocked is a BaseException, so library
    # `except OSError` blocks do not swallow it.
    local_names = {"", "localhost", "localhost.localdomain"}
    try:
        local_names.add(socket.gethostname())  # a local system call, not a lookup
    except OSError:
        pass

    def _local(host) -> bool:
        if isinstance(host, bytes):
            host = host.decode(errors="replace")
        return isinstance(host, str) and (host in local_names or host.lower() in local_names)

    def guarded_getfqdn(name=""):
        # "0.0.0.0" and "::" mean this machine to socket.getfqdn as well; any other name or address needs a lookup
        if _local(name) or _is_loopback_literal(name) or name in ("0.0.0.0", "::"):
            return "localhost"
        return net()

    def guarded_gethostbyname(host):
        if _is_ip_literal(host):
            return host.decode() if isinstance(host, bytes) else host
        return "127.0.0.1" if _local(host) else net()

    def guarded_gethostbyname_ex(host):
        if _is_ip_literal(host):
            ip = host.decode() if isinstance(host, bytes) else host
            return ip, [], [ip]
        return ("localhost", [], ["127.0.0.1"]) if _local(host) else net()

    def guarded_gethostbyaddr(host):
        if _is_loopback_literal(host):
            ip = host.decode() if isinstance(host, bytes) else host
            return "localhost", [], [ip]
        if _local(host):
            return "localhost", [], ["127.0.0.1"]
        return net()

    def guarded_getnameinfo(sockaddr, flags=0):
        host = sockaddr[0] if isinstance(sockaddr, tuple) and sockaddr else None
        port = sockaddr[1] if isinstance(sockaddr, tuple) and len(sockaddr) > 1 else 0
        if not (_is_ip_literal(host) and isinstance(port, int)):
            return net()
        ip = host.decode() if isinstance(host, bytes) else host
        if flags & socket.NI_NUMERICHOST:
            name = ip
        elif _is_loopback_literal(ip):
            name = "localhost"
        else:
            return net()  # a PTR query for another address
        return name, str(port)  # service names are not looked up

    socket.getfqdn = guarded_getfqdn
    socket.gethostbyname = guarded_gethostbyname
    socket.gethostbyname_ex = guarded_gethostbyname_ex
    socket.gethostbyaddr = guarded_gethostbyaddr
    socket.getnameinfo = guarded_getnameinfo
    db = _blocker("database")
    sqlite3.connect = db
    sqlite3.dbapi2.connect = db
    real_open = _REAL_FS["open"]
    file_block = _blocker("file write")

    class GuardedOpen:
        """open() with writes into the repo refused. A callable object, not a function: Python 3.10's pathlib keeps
        io.open as a class attribute (_NormalAccessor.open), and a plain function stored there would be bound as a
        method, receiving the accessor as `file` and the path as `mode`.

        During setup (import, building inputs) a write to a cache-like path goes to the run's shadow folder instead
        (see _redirect); a read of a path written that way reads the shadow copy."""

        def __call__(self, file, mode="r", *args, **kwargs):
            writing = isinstance(mode, str) and any(c in mode for c in "wax+")
            if (writing and str(file) not in (os.devnull,)
                    and not GUARD_WRITES.get("allowed") and not _is_scratch(file)):
                shadow = _redirect(file, mode=mode)
                if shadow is None:
                    file_block()
                fh = real_open(shadow[1], mode, *args, **kwargs)
                SHADOW[shadow[0]] = shadow[1]
                return fh
            if not writing and SHADOW:
                file = _shadow_of(file) or file
            return real_open(file, mode, *args, **kwargs)

    guarded_open = GuardedOpen()
    builtins.open = guarded_open
    io.open = guarded_open
    _install_os_redirects()
    proc = _blocker("subprocess")
    subprocess.Popen.__init__ = proc  # patch the method: libraries subclass Popen at import time
    subprocess.run = proc
    os.system = proc
    if hasattr(sys, "addaudithook"):  # Python 3.8+; older interpreters keep the patches above only
        sys.addaudithook(_audit)


# Second layer (PEP 578). The patches above give clear reasons for the common calls; the audit hook sees the same
# operations however they are reached (os.open, os.remove, shutil.rmtree, _socket, posix_spawn, ...). It is a
# deny-list inside the same process, so it is not a security boundary by itself: the runner adds an OS sandbox
# where one is available.
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC
_PATH_EVENTS = {"os.remove": 0, "os.rmdir": 0, "os.rename": 0, "os.truncate": 0, "os.chmod": 0, "os.chown": 0,
                "os.link": 1, "os.symlink": 1, "os.mkdir": 0, "os.utime": 0, "shutil.rmtree": 0, "shutil.move": 0,
                "shutil.copyfile": 1, "shutil.copytree": 1, "os.removexattr": 0, "os.setxattr": 0}
_ALWAYS = {"subprocess.Popen": "subprocess", "os.system": "subprocess", "os.posix_spawn": "subprocess",
           "os.spawn": "subprocess", "os.exec": "subprocess", "os.fork": "subprocess", "os.forkpty": "subprocess",
           "os.kill": "subprocess", "os.killpg": "subprocess", "pty.spawn": "subprocess",
           "socket.connect": "network", "socket.sendto": "network", "socket.sendmsg": "network", "socket.bind": "network",
           "sqlite3.connect": "database", "ctypes.dlopen": "native code"}
_IN_CALL = {"active": False}  # ctypes is refused only while target code runs: some libraries load it at import


def _audit(event, args):
    if GUARD_WRITES["allowed"] or event[0] not in "ospc":  # cheap exit for the many events we never block
        return
    kind = None
    if event == "open":
        path, mode, flags = (list(args) + [None, None, None])[:3]
        writing = (isinstance(mode, str) and any(c in mode for c in "wax+")) or (isinstance(flags, int) and flags & _WRITE_FLAGS)
        if writing and path not in (os.devnull, None) and not isinstance(path, int) and not _is_scratch(path):
            kind = "file write"
    elif event in _PATH_EVENTS:
        # Every path the operation touches must be scratch: renaming a temp file over a repo file is a repo write.
        # The first argument is a path or a file descriptor; a second one counts only when it is a path (os.mkdir,
        # os.chmod and os.truncate pass a mode or a length there, which made every mkdir refused, even in the temp folder).
        paths = [a for a in args[:1] if isinstance(a, (str, bytes, int, os.PathLike))]
        paths += [a for a in args[1:2] if isinstance(a, (str, bytes, os.PathLike))]
        if not paths or any(isinstance(p, int) or not _is_scratch(p) for p in paths):
            kind = "file write"
    elif event in _ALWAYS:
        kind = _ALWAYS[event]
        if kind == "native code" and not _IN_CALL["active"]:
            kind = None
        if kind == "network" and event == "socket.connect" and len(args) > 1 and _is_local_socket(args[1]):
            kind = None
        if kind == "network" and event == "socket.bind" and len(args) > 1 and _is_loopback_bind(args[1]):
            kind = None  # urllib3 probes IPv6 support at import by binding to ::1; nothing leaves the machine
    elif event == "socket.getaddrinfo" and args and not (args[0] is None or _is_ip_literal(args[0])):
        kind = "network"
    elif event == "socket.gethostbyname" and args and not _is_ip_literal(args[0]):
        kind = "network"  # also raised by gethostbyname_ex
    elif event in ("socket.gethostbyaddr", "socket.getnameinfo"):
        # Only a direct _socket call (or a reference taken before install_blocks) reaches the C function: the patches
        # above answer every allowed case themselves. A loopback reverse lookup is refused here too, since without a
        # hosts-file line it becomes a DNS query the alarm cannot cut; the event carries no flags, so a numeric-only
        # getnameinfo made this way is refused as well.
        kind = "network"
    if kind:
        BLOCKS.append(kind)
        raise GuardBlocked(f"{kind} is blocked during the behavioral diff ({event})")


def _is_loopback_bind(address) -> bool:
    if isinstance(address, (str, bytes)):
        return True  # a Unix socket path
    host = address[0] if isinstance(address, tuple) and address else None
    if isinstance(host, bytes):
        host = host.decode(errors="replace")
    if host in ("localhost",):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except (ValueError, TypeError):
        return False


def _is_local_socket(address) -> bool:
    """A Unix socket path inside the temp folder (multiprocessing helpers, test servers) is not the network."""
    return isinstance(address, (str, bytes)) and _is_scratch(address)


GUARD_WRITES = {"allowed": False}
STUBS = {"on": False}  # databases and HTTP clients answered by lg_stubs instead of blocked (roadmap C1)
SCRATCH = {"temp": "", "protect": [], "dir": "", "owned": False}


def _is_scratch(file) -> bool:
    """True for a path in the system temp folder that is not inside the guarded repo (D-041).

    Settings modules and libraries keep throwaway files there (a generated key, a log, a cache). Refusing those
    made every function of such a project Untested, while the files that matter are the repo's own.
    """
    if not SCRATCH["temp"] or isinstance(file, int):
        return False
    try:
        real = os.path.realpath(os.fspath(file))
    except TypeError:
        return False
    if isinstance(real, bytes):
        real = os.fsdecode(real)
    real += os.sep
    return real.startswith(SCRATCH["temp"]) and not any(real.startswith(p) for p in SCRATCH["protect"])


# ---- writes during setup (Task 6.8a) ----
# Importing a module or building an input may write a cache: a pickled table next to the module, a folder under
# ~/.cache, a lookup file. Refusing those left the whole module untested. While SETUP is on (module import, Django
# setup, building self and the arguments) such a write is not refused but redirected: the file goes to
# <run scratch>/shadow/<its real absolute path>, and later reads of that path in the same run read the shadow copy.
# The real file is never created or changed. Only cache-like paths are redirected (a path part containing "cache",
# or a .pickle/.pkl/.cache file); any other write outside the temp folder is still refused, and during the compared
# call itself nothing is redirected. Each run has its own scratch folder, deleted after the run; a warm server's
# children each get a fresh one on top of the server's (read-only to them), so nothing written in one run is seen by
# another.
_REAL_FS = {"open": builtins.open, "os_open": os.open, "mkdir": os.mkdir, "replace": os.replace, "rename": os.rename,
         "remove": os.remove, "unlink": os.unlink}
SETUP = {"on": False}
SHADOW: dict = {}  # real path -> shadow path, for files and folders written during setup in this process
CACHE_SUFFIXES = (".pickle", ".pkl", ".cache")


class setup_phase:
    """Context manager: target code runs here to import or to build inputs, not as the compared call."""

    def __enter__(self):
        self.prev = SETUP["on"]
        SETUP["on"] = True

    def __exit__(self, *exc):
        SETUP["on"] = self.prev
        return False


def _real_str(file):
    if isinstance(file, int):
        return None
    try:
        real = os.path.realpath(os.fspath(file))
    except (TypeError, ValueError):
        return None
    return os.fsdecode(real) if isinstance(real, bytes) else real


LOG_FOLDERS = ("log", "logs")
_LOG_NAME = re.compile(r"\.log(\.\d+)?$")


def _cache_like(real: str) -> bool:
    """A path that looks like a cache or a log file, judged below the project (or home) folder that holds it, so a
    project that itself lives in a folder named "cache" or "logs" does not make all its files redirectable. Fix F1
    (2026-12-03): a Django `LOGGING` FileHandler opened at setup was refused; log-like paths (a name ending `.log` or
    `.log.<n>`, or a folder part named log/logs) are redirected too."""
    base = ""
    for p in SCRATCH["protect"] + [os.path.join(os.path.realpath(os.path.expanduser("~")), "")]:
        if (real + os.sep).startswith(p) and len(p) > len(base):
            base = p
    rel = real[len(base):].lower()
    parts = rel.split(os.sep)
    return (any("cache" in part for part in parts) or rel.endswith(CACHE_SUFFIXES)
            or any(part in LOG_FOLDERS for part in parts[:-1]) or bool(_LOG_NAME.search(parts[-1])))


def _shadow_of(file):
    """The shadow copy of a path written during setup, or None."""
    real = _real_str(file)
    return SHADOW.get(real) if real else None


def _make_dirs(path: str) -> None:
    if os.path.isdir(path):
        return
    _make_dirs(os.path.dirname(path))
    try:
        _REAL_FS["mkdir"](path)
    except FileExistsError:
        pass


def _redirect(file, mode: str = "", flags: int = 0):
    """(real path, shadow path) for a write during setup to a cache-like path outside the temp folder, or None when
    the write must be refused. Raises what the real call would for a missing folder or an exclusive create of an
    existing file. Append and update modes start from the current content (the shadow copy or the real file)."""
    if not SETUP["on"] or not SCRATCH["dir"] or isinstance(file, int):
        return None
    real = _real_str(file)
    if not real or not _cache_like(real):
        return None
    target = os.path.join(SCRATCH["dir"], "shadow", real.lstrip(os.sep))
    folder, parent = os.path.dirname(target), os.path.dirname(real)
    if not os.path.isdir(folder):
        if not (parent in SHADOW or os.path.isdir(parent)):
            raise FileNotFoundError(errno.ENOENT, "No such file or directory", os.fspath(file))
        _make_dirs(folder)
    current = SHADOW.get(real) or (real if os.path.isfile(real) else None)
    exclusive = "x" in mode or (flags & os.O_CREAT and flags & os.O_EXCL)
    if exclusive and current:
        raise FileExistsError(errno.EEXIST, "File exists", os.fspath(file))
    keeps = ("a" in mode or "+" in mode) and "w" not in mode if mode else not flags & os.O_TRUNC
    if keeps and current and current != target and os.path.isfile(current):
        with _REAL_FS["open"](current, "rb") as src, _REAL_FS["open"](target, "wb") as dst:
            shutil.copyfileobj(src, dst)
    return real, target


def _install_os_redirects() -> None:
    """os.open, os.mkdir (so os.makedirs), os.replace/rename and os.remove/unlink follow the same redirect. Anything
    else that writes is still seen, and refused, by the audit hook."""

    def guarded_os_open(path, flags, mode=0o777, *, dir_fd=None):
        if dir_fd is None and not isinstance(path, int):
            if flags & _WRITE_FLAGS and not GUARD_WRITES["allowed"] and not _is_scratch(path):
                shadow = _redirect(path, flags=flags)
                if shadow is not None:
                    fd = _REAL_FS["os_open"](shadow[1], flags, mode)
                    SHADOW[shadow[0]] = shadow[1]
                    return fd
            elif SHADOW and not flags & _WRITE_FLAGS:
                path = _shadow_of(path) or path
        return _REAL_FS["os_open"](path, flags, mode, dir_fd=dir_fd)

    def guarded_mkdir(path, mode=0o777, *, dir_fd=None):
        if dir_fd is None and SETUP["on"] and not GUARD_WRITES["allowed"] and not _is_scratch(path):
            real = _real_str(path)
            if real and _cache_like(real) and SCRATCH["dir"]:
                if os.path.exists(real):
                    raise FileExistsError(errno.EEXIST, "File exists", os.fspath(path))
                if real in SHADOW:
                    return None  # already made in this run; os.makedirs(exist_ok=True) cannot see it, so do not fail it
                parent = os.path.dirname(real)
                if not (parent in SHADOW or os.path.isdir(parent)):
                    raise FileNotFoundError(errno.ENOENT, "No such file or directory", os.fspath(path))
                target = os.path.join(SCRATCH["dir"], "shadow", real.lstrip(os.sep))
                _make_dirs(target)
                SHADOW[real] = target
                return None
        return _REAL_FS["mkdir"](path, mode, dir_fd=dir_fd)

    def mover(name):
        real_fn = _REAL_FS[name]

        def move(src, dst, *, src_dir_fd=None, dst_dir_fd=None):
            if (src_dir_fd is None and dst_dir_fd is None and SETUP["on"] and not GUARD_WRITES["allowed"]
                    and not _is_scratch(dst)):
                source = src if _is_scratch(src) else _shadow_of(src)
                shadow = _redirect(dst, mode="w") if source else None
                if shadow is not None:
                    if _is_scratch(src) or source.startswith(SCRATCH["dir"] + os.sep):
                        real_fn(source, shadow[1])
                    else:  # a warm server's copy, shared by every check: copy it, never move it
                        with _REAL_FS["open"](source, "rb") as fh, _REAL_FS["open"](shadow[1], "wb") as out:
                            shutil.copyfileobj(fh, out)
                    SHADOW.pop(_real_str(src), None)
                    SHADOW[shadow[0]] = shadow[1]
                    return None
            return real_fn(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)
        return move

    def remover(name):
        real_fn = _REAL_FS[name]

        def remove(path, *, dir_fd=None):
            if dir_fd is None and SHADOW and SETUP["on"] and not GUARD_WRITES["allowed"] and not _is_scratch(path):
                real = _real_str(path)
                shadow = SHADOW.get(real) if real else None
                if shadow is not None:
                    SHADOW.pop(real)
                    if shadow.startswith(SCRATCH["dir"] + os.sep):  # a copy from a warm server's layer stays for the others
                        real_fn(shadow)
                    return None
            return real_fn(path, dir_fd=dir_fd)
        return remove

    os.open = guarded_os_open
    os.mkdir = guarded_mkdir
    os.replace, os.rename = mover("replace"), mover("rename")
    os.remove, os.unlink = remover("remove"), remover("unlink")


def use_scratch(path: str | None = None) -> str:
    """Make path (or a fresh folder in the temp folder) the place where this run's redirected writes go."""
    allowed = GUARD_WRITES["allowed"]
    GUARD_WRITES["allowed"] = True
    try:
        if path:
            _make_dirs(path)
            SCRATCH["owned"] = False
        else:
            path = tempfile.mkdtemp(prefix="lg-scratch-")
            SCRATCH["owned"] = True
    finally:
        GUARD_WRITES["allowed"] = allowed
    SCRATCH["dir"] = os.path.realpath(path)
    return SCRATCH["dir"]


def drop_scratch() -> None:
    """Delete the scratch folder if this process made it (a runner-made one is deleted by the runner)."""
    if SCRATCH.get("owned") and SCRATCH["dir"]:
        GUARD_WRITES["allowed"] = True
        shutil.rmtree(SCRATCH["dir"], ignore_errors=True)
        SCRATCH["owned"] = False


def _alarm(signum, frame):
    raise CallTimeout()


def _with_timeout(fn, seconds: float = CALL_TIMEOUT_S):
    if hasattr(signal, "setitimer"):
        signal.signal(signal.SIGALRM, _alarm)
        signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        return fn()
    finally:
        if hasattr(signal, "setitimer"):
            signal.setitimer(signal.ITIMER_REAL, 0)


def _resolve(module, qualname):
    """(callable or None, needs_instance class or None, reason)."""
    try:
        with setup_phase():
            mod = importlib.import_module(module)
    except Exception:  # noqa: BLE001
        # The package's start-up can fail after this module has loaded: humanize/__init__.py imports every
        # submodule and then a _version file that exists only in an installed copy. A module that is in
        # sys.modules after such a failure ran to the end, so its functions are the real ones.
        mod = sys.modules.get(module)
        if mod is None or getattr(getattr(mod, "__spec__", None), "_initializing", False):
            raise
    parts = qualname.split(".")
    obj = mod
    owner = None
    for part in parts[:-1]:
        obj = getattr(obj, part)
        if not inspect.isclass(obj):
            return None, None, "nested function"
        owner = obj
    name = parts[-1]
    if owner is None:
        return getattr(mod, name), None, ""
    raw = inspect.getattr_static(owner, name)
    if isinstance(raw, staticmethod):
        return raw.__func__, None, ""
    if isinstance(raw, classmethod):
        return getattr(owner, name), None, ""
    if isinstance(raw, property):
        return raw.fget, owner, ""
    return raw, owner, ""


def _span(fn):
    """(file, first line, last line) of the function's own code, nested functions included. None if it has no Python code."""
    try:
        target = inspect.unwrap(getattr(fn, "__func__", fn))
        code = getattr(target, "__func__", target).__code__
    except (AttributeError, ValueError):
        return None
    lines = [code.co_firstlineno]
    stack = [code]
    while stack:
        c = stack.pop()
        lines += [line for _, line in dis.findlinestarts(c) if line]
        stack += [k for k in c.co_consts if inspect.iscode(k)]
    return code.co_filename, min(lines), max(lines)


def _tracer(span, hits: set, gate=None, gate_hits: set | None = None, per_call: list | None = None):
    """Record executed lines inside the function's span only. Every other frame is left untraced, so the cost stays small.

    gate: (real file path, set of line numbers) of an edited function's changed statements, for a caller that is run
    because it calls that function. Frames in that file record only those lines, into gate_hits.
    per_call: a one-item list holding a set that also receives the function's own lines; the caller swaps in a fresh
    set before each input, so it holds that input's lines (Task 6.8e)."""
    filename, first, last = span if span else ("", 0, -1)
    gate_file, gate_lines = gate if gate else ("", frozenset())
    real: dict = {}

    def is_gate_file(name: str) -> bool:
        if not gate_file:
            return False
        if name not in real:
            try:
                real[name] = os.path.realpath(name) == gate_file
            except (TypeError, ValueError):
                real[name] = False
        return real[name]

    if per_call is None:
        def local(frame, event, arg):
            if event == "line":
                hits.add(frame.f_lineno)
            return local

        def local_both(frame, event, arg):
            if event == "line":
                hits.add(frame.f_lineno)
                if frame.f_lineno in gate_lines:
                    gate_hits.add(frame.f_lineno)
            return local_both
    else:
        def local(frame, event, arg):
            if event == "line":
                hits.add(frame.f_lineno)
                per_call[0].add(frame.f_lineno)
            return local

        def local_both(frame, event, arg):
            if event == "line":
                hits.add(frame.f_lineno)
                per_call[0].add(frame.f_lineno)
                if frame.f_lineno in gate_lines:
                    gate_hits.add(frame.f_lineno)
            return local_both

    def local_gate(frame, event, arg):
        if event == "line" and frame.f_lineno in gate_lines:
            gate_hits.add(frame.f_lineno)
        return local_gate

    overlaps: dict = {}

    def touches_gate(code) -> bool:
        # Only code objects whose lines include a gate line are traced line by line: the cost stays with the edit.
        if code not in overlaps:
            try:
                lines = {line for _, line in dis.findlinestarts(code) if line}
            except Exception:  # noqa: BLE001 - when unsure, trace it
                lines = set(gate_lines)
            overlaps[code] = not lines.isdisjoint(gate_lines)
        return overlaps[code]

    def enter(frame, event, arg):
        code = frame.f_code
        own = code.co_filename == filename and first <= code.co_firstlineno <= last
        if is_gate_file(code.co_filename) and touches_gate(code):
            return local_both if own else local_gate
        if own:
            return local
        return None

    return enter


def _source_file(fn) -> str:
    try:
        return os.path.realpath(inspect.getsourcefile(inspect.unwrap(fn)) or "")
    except (TypeError, ValueError):
        return ""


def _finish(value):
    if inspect.iscoroutine(value):
        value = asyncio.run(value)
    if isinstance(value, types.GeneratorType) or inspect.isgenerator(value):
        value = list(itertools.islice(value, 1000))
    return value


# ---- building self for methods (roadmap B3) ----
# A method needs an instance. Recipes, first that works: a constructor call written in the repo with literal arguments
# (tests first), a no-argument constructor, then values made from the __init__ type hints. The recipe is chosen once
# per function and replayed for every input, so each input gets a fresh instance and old and new code get the same one.
_SAMPLE_DEPTH = 2


SELF_VARIANTS = 4


def _samples(variant: int):
    """Plain values per type, a different set for each variant: one instance alone hides bugs that only show for some
    state (abs(x) + abs(y) and abs(x + y) agree for Point(1, 1))."""
    import decimal
    pick = lambda options: options[variant % len(options)]  # noqa: E731
    return {int: pick([1, -3, 0, 7]), float: pick([1.5, -2.5, 0.0, 2.675]), str: pick(["x", "", "Hello World", "a-b/c"]),
            bool: pick([True, False]), bytes: pick([b"x", b""]), complex: 1j,
            bytearray: bytearray(pick([b"x", b""])), memoryview: memoryview(pick([b"x", b""])),
            decimal.Decimal: decimal.Decimal(pick(["10.00", "-2.675", "0", "0.005"])),
            _REAL["date"]: pick([_REAL["date"](2024, 1, 15), _REAL["date"](2000, 2, 29)]),
            _REAL["dt"]: pick([_REAL["dt"](2024, 1, 15, 12, 0), _REAL["dt"](1999, 12, 31, 23, 59, 59)]),
            _dt.timedelta: pick([_dt.timedelta(hours=1), _dt.timedelta(0)]),
            list: [], dict: {}, set: set(), tuple: (), frozenset: frozenset()}


def _sample(tp, depth: int = 0, variant: int = 0):
    """One plain, valid-looking value for a type hint. Raises LookupError when there is no sensible value."""
    import typing
    if tp is inspect.Parameter.empty or tp is typing.Any:
        raise LookupError("no type hint")
    origin = typing.get_origin(tp)
    if origin is typing.Union or (origin is not None and getattr(origin, "__name__", "") == "UnionType"):
        for m in [a for a in typing.get_args(tp) if a is not type(None)]:
            try:
                return _sample(m, depth, variant)
            except LookupError:
                continue
        return None
    base = origin if origin is not None else tp
    for k, v in _samples(variant).items():
        if base is k:
            return v
    if isinstance(base, type) and issubclass(base, enum.Enum):
        members = list(base)
        return members[variant % len(members)]
    if getattr(base, "__name__", "") in ("Sequence", "Iterable", "MutableSequence", "Collection"):
        return []
    if getattr(base, "__name__", "") in ("Mapping", "MutableMapping"):
        return {}
    if isinstance(base, type) and depth < _SAMPLE_DEPTH:
        return _synth(base, depth + 1, variant)
    raise LookupError(f"no value for {tp!r}")


def _init_hints(cls) -> tuple:
    import typing
    try:
        sig = inspect.signature(cls.__init__)
    except (TypeError, ValueError) as exc:
        raise LookupError(f"no signature: {exc}") from exc
    try:
        hints = typing.get_type_hints(cls.__init__)
    except Exception:  # noqa: BLE001 - unresolvable forward references: fall back to the raw annotations
        hints = {}
    params = [p for p in list(sig.parameters.values())[1:] if p.kind not in (p.VAR_POSITIONAL, p.VAR_KEYWORD)]
    return params, hints


def _synth(cls, depth: int = 0, variant: int = 0):
    """An instance of cls from its __init__ type hints. Optional parameters keep their defaults."""
    params, hints = _init_hints(cls)
    pos, kw = [], {}
    for i, p in enumerate(params):
        if p.default is not inspect.Parameter.empty:
            continue
        # Offset by position, so fields of one type differ from each other (Point(1, -3), not Point(1, 1)).
        value = _sample(hints.get(p.name, p.annotation), depth, variant + i)
        if p.kind == p.KEYWORD_ONLY:
            kw[p.name] = value
        else:
            pos.append(value)
    return cls(*pos, **kw)


def _probe(build):
    """One `self` probe: in characterize mode under the call limit (R3-1), else as it always ran."""
    if CHAR["on"]:
        return _with_timeout(build, CHAR["call_limit"])
    return build()


def _synth_args(cls, depth: int = 0, variant: int = 0) -> list:
    """The constructor arguments _synth(cls, depth, variant) passes, in the worker's input format (characterize's
    self recipe). A value that cannot be encoded is tagged "unencodable", so the guard writes no case on it."""
    params, hints = _init_hints(cls)
    out = []
    for i, p in enumerate(params):
        if p.default is not inspect.Parameter.empty:
            continue
        value = _sample(hints.get(p.name, p.annotation), depth, variant + i)
        try:
            enc = lg_codec.encode_input(value)
        except Exception:  # noqa: BLE001
            enc = {"t": "unencodable"}
        out.append({"name": p.name, "kind": "kw" if p.kind == p.KEYWORD_ONLY else "pos", "value": enc})
    return out


def _instance_maker(owner, spec, deadline: float | None = None):
    """(make, recipe, failure). make(i) returns a fresh instance for input i, rotating through the instances that
    could be built, so the inputs see several different states. None and the reason when no recipe worked.

    Characterize mode (Sprint 7.7): every probe runs under the call limit, probing stops once `deadline` has passed,
    make.recipe(i) says how instance i is built ({"kind": "call", "args": [...]}), and nothing is tried after the
    no-argument constructor (no recorded, placeholder or bypass instance: none of them can be written as a test)."""
    tried = []
    good_calls = []
    char = CHAR["on"]
    hung = []  # characterize mode: probes stopped by the call limit

    def late() -> bool:
        return char and deadline is not None and _monotonic() > deadline
    for call in spec.get("self_calls") or []:
        if late():
            break

        def from_call(call=call):
            pos, kw, _ = _build_args(call, None)
            return owner(*pos, **kw)
        try:
            reset_determinism()
            _probe(from_call)
            good_calls.append((from_call, call))
        except GuardBlocked:
            raise
        except BaseException as exc:  # noqa: BLE001
            hung += [1] if isinstance(exc, CallTimeout) else []
            tried.append(f"example call: {type(exc).__name__}")
    if good_calls:
        make = lambda i: good_calls[i % len(good_calls)][0]()  # noqa: E731
        make.recipe = lambda i: {"kind": "call", "args": good_calls[i % len(good_calls)][1]["args"]}
        return make, f"{len(good_calls)} example call(s) in the repo", ""
    variants = []
    for v in range(SELF_VARIANTS):
        if late():
            break
        try:
            reset_determinism()
            _probe(lambda v=v: _synth(owner, 0, v))
            variants.append(v)
        except GuardBlocked:
            raise
        except BaseException as exc:  # noqa: BLE001
            hung += [1] if isinstance(exc, CallTimeout) else []
            if not variants and v == 0:
                tried.append(f"from type hints: {type(exc).__name__}: {str(exc)[:80]}")
    if variants:
        make = lambda i: _synth(owner, 0, variants[i % len(variants)])  # noqa: E731
        if char:
            recipes = {}

            def recipe(i):
                v = variants[i % len(variants)]
                if v not in recipes:
                    try:
                        with setup_phase():
                            recipes[v] = {"kind": "call", "args": _synth_args(owner, 0, v)}
                    except BaseException:  # noqa: BLE001
                        recipes[v] = {"kind": "unwritable"}
                return recipes[v]
            make.recipe = recipe
        return make, "values made from the __init__ type hints", ""
    if not late():
        try:
            reset_determinism()
            _probe(owner)
            make = lambda i: owner()  # noqa: E731
            make.recipe = lambda i: {"kind": "call", "args": []}
            return make, "a no-argument constructor", ""
        except GuardBlocked:
            raise
        except BaseException as exc:  # noqa: BLE001
            hung += [1] if isinstance(exc, CallTimeout) else []
            tried.append(f"{owner.__name__}(): {type(exc).__name__}: {str(exc)[:80]}")
    else:
        tried.append("no time left to build one")
    if char:
        if hung:
            return None, "", "building self timed out"
        return None, "", f"could not build a {owner.__name__} to call the method on ({'; '.join(tried)})"
    # Last resorts (Task 6.8c). Each is a weaker stand-in for a real instance; the maker carries .weak = True when
    # its instance is a placeholder, and the run reports "self_weak" so the comparison labels the result.
    carved = _carved_selves(spec)
    if carved:
        return (lambda i: lg_codec.decode(carved[i % len(carved)])), f"{len(carved)} instance(s) recorded from real calls", ""
    made, why = _last_resort(owner, spec)
    if made is not None:
        return made
    tried += why
    return None, "", f"could not build a {owner.__name__} to call the method on ({'; '.join(tried)})"


# (class, harvested __init__ types) -> (maker tuple or None, [reasons]). The search runs once per class per worker
# process, whatever number of its methods are checked; a "none worked" outcome is kept too.
_LAST_RESORT: dict = {}


def _last_resort(owner, spec):
    """Placeholder constructor arguments, else an instance made without the constructor (see below), cached."""
    key = (owner, json.dumps(spec.get("self_types") or {}, sort_keys=True))
    if key in _LAST_RESORT:
        return _LAST_RESORT[key]
    why = []
    try:
        made, reason = _placeholder_maker(owner, spec)
    except GuardBlocked:
        raise
    except BaseException as exc:  # noqa: BLE001 - a bug in the search must not lose the reason found so far
        made, reason = None, f"placeholder arguments: {type(exc).__name__}: {str(exc)[:80]}"
    if made is None:
        why.append(reason)
        # Policy: when __init__ rejects every placeholder, the instance is still made without it. Methods that do not
        # depend on what __init__ computes are then checked (weak, labelled as on a placeholder); a method that reads
        # an attribute only __init__ would have computed raises on both sides, which counts as an invalid guess, so
        # it stays untested with the reason naming the placeholder.
        made, reason = _bypass_maker(owner)
        if made is None:
            why.append(reason)
    _LAST_RESORT[key] = (made, why)
    return made, why


# ---- last-resort self (Task 6.8c) ----
# A class whose constructor needs arguments, with no type hints and no literal constructor call in the repo. In order:
# an instance recorded from a real call (tests or callers, carried by inputs that have their own `self`); placeholder
# constructor arguments; an instance made without its constructor. The last two are guesses: the inputs run on them are
# weak, and the result says the instance was a placeholder. Every choice depends only on the class, so all three runs
# (old twice, new once) pick the same one unless the edit changed the constructor; the comparison checks that.
# The search is bounded by counts, never by total elapsed time, so a loaded machine does not change which recipe the
# old and new runs pick. The per-attempt limit only guards against a hang: an attempt that runs past it fails, and
# after PLACEHOLDER_TIMEOUTS such attempts the search stops (a slow constructor would make every attempt slow).
PLACEHOLDER_ATTEMPTS = 24    # constructor calls tried at most
PLACEHOLDER_CALL_S = 0.5     # for one of them
PLACEHOLDER_TIMEOUTS = 2


def _ph_callable(*args, **kwargs):
    """A placeholder for a parameter that must be callable: accepts anything, returns None."""
    return None


# Plain values tried for an untyped required parameter, by index; "h" is the value from its annotation, if any.
_PH_SHOW = ["None", "0", "1", "''", "'x'", "[]", "{}", "<object>", "<function>", "True"]


def _ph_value(k, hint=None):
    if k == "h":
        return _sample(hint, 0, 0)
    return [None, 0, 1, "", "x", [], {}, types.SimpleNamespace(), _ph_callable, True][k]


_PH_CALLABLE_NAMES = ("func", "fn", "f", "callback", "cb", "handler", "hook", "factory", "predicate", "getter", "setter",
                      "action", "loader", "wrapped", "callable")
_PH_MAPPING = ("config", "conf", "settings", "options", "opts", "params", "kwargs", "mapping", "meta", "attrs", "headers",
               "environ", "env", "context", "ctx", "dict", "data")
_PH_SEQUENCE = ("list", "items", "seq", "args", "array", "values", "rows")
_PH_TEXT = ("path", "file", "dir", "name", "url", "text", "prefix", "suffix", "label", "title", "root", "folder", "pattern")
_PH_NUMBER = ("count", "size", "num", "index", "idx", "limit", "port", "timeout", "width", "height", "depth", "level",
              "max", "min", "len", "offset", "length", "retries")
_PH_BY_TYPE = {"None": [0], "int": [2, 1], "float": [2, 1], "str": [4, 3], "bool": [9], "bytes": [4], "list": [5], "tuple": [5],
               "set": [5], "dict": [6]}


def _ph_order(name: str, hint, seen: dict | None) -> list:
    """The placeholder values to try for one required parameter, best guess first: the value its annotation gives,
    the types real calls passed (harvested from tests), then what its name suggests, then the rest of the pool."""
    prefs: list = []
    if hint is not inspect.Parameter.empty:
        try:
            _sample(hint, 0, 0)
            prefs.append("h")
        except Exception:  # noqa: BLE001 - an annotation it cannot build from still names the kind of value
            name = f"{name} {getattr(hint, '__name__', hint)}"
    for tname, _ in sorted((seen or {}).items(), key=lambda kv: (-kv[1], kv[0])):
        prefs += _PH_BY_TYPE.get(tname.split("[", 1)[0], [7])
    low = str(name).lower()
    words = set(low.replace(" ", "_").split("_"))
    if words & set(_PH_CALLABLE_NAMES) or low.endswith(("_func", "_fn", "_callback", "_cb", "_handler", "_hook", "_factory")):
        prefs.append(8)
    if any(w in low for w in _PH_MAPPING):
        prefs += [6, 7]
    if any(w in low for w in _PH_SEQUENCE) or (low.endswith("s") and not low.endswith("ss") and len(low) > 3):
        prefs.append(5)
    if any(w in low for w in _PH_TEXT):
        prefs += [4, 3]
    if any(w in low for w in _PH_NUMBER) or low in ("n", "i", "j", "k", "x", "y"):
        prefs += [2, 1]
    return list(dict.fromkeys(prefs + list(range(len(_PH_SHOW)))))


def _combos(lengths: list):
    """Index tuples in order of their sum (every parameter's first choice, then one step away, ...), lexicographic
    within one sum. Lazy, so a caller can stop after a few."""
    def parts(total, ls):
        if not ls:
            if total == 0:
                yield ()
            return
        for first in range(min(total, ls[0] - 1) + 1):
            for rest in parts(total - first, ls[1:]):
                yield (first,) + rest
    for total in range(sum(n - 1 for n in lengths) + 1):
        yield from parts(total, lengths)


def _placeholder_maker(owner, spec):
    """((make, recipe, ""), "") with placeholder arguments for the required parameters of __init__ that the type
    hints could not fill, or (None, reason). Bounded by PLACEHOLDER_ATTEMPTS calls and PLACEHOLDER_TIMEOUTS hangs."""
    params, hints = _init_hints(owner)
    required = [p for p in params if p.default is inspect.Parameter.empty]
    if not required:
        return None, "placeholder arguments: no required parameters to fill"
    seen = spec.get("self_types") or {}
    orders = [_ph_order(p.name, hints.get(p.name, p.annotation), seen.get(p.name)) for p in required]
    hint_of = {p.name: hints.get(p.name, p.annotation) for p in required}

    def build(combo):
        pos, kw = [], {}
        for p, k in zip(required, combo):
            value = _ph_value(k, hint_of[p.name])
            if p.kind == p.KEYWORD_ONLY:
                kw[p.name] = value
            else:
                pos.append(value)
        return owner(*pos, **kw)

    last = ""
    attempts = timeouts = 0
    for idx in _combos([len(o) for o in orders]):
        if attempts >= PLACEHOLDER_ATTEMPTS or timeouts >= PLACEHOLDER_TIMEOUTS:
            break
        attempts += 1
        combo = tuple(o[i] for o, i in zip(orders, idx))
        try:
            reset_determinism()
            _with_timeout(lambda: build(combo), PLACEHOLDER_CALL_S)
        except GuardBlocked:
            raise
        except CallTimeout:
            timeouts += 1
            last = f"ran past {PLACEHOLDER_CALL_S:g} s"
            continue
        except BaseException as exc:  # noqa: BLE001
            last = f"{type(exc).__name__}: {str(exc)[:60]}"
            continue
        shown = ", ".join(f"{p.name}=" + (repr(_ph_value(k, hint_of[p.name])) if k == "h" else _PH_SHOW[k]) for p, k in zip(required, combo))

        def make(i, combo=combo):
            return build(combo)
        make.weak = True
        return (make, f"placeholder constructor arguments {owner.__name__}({shown})", ""), ""
    stop = f", stopped after {timeouts} ran past {PLACEHOLDER_CALL_S:g} s" if timeouts >= PLACEHOLDER_TIMEOUTS else ""
    return None, f"placeholder arguments: {attempts} tried, none worked{stop} (last: {last})"


def _init_attributes(owner) -> dict:
    """{attribute: value} that the class's own __init__ sets at its top level from a literal, an empty container, or a
    parameter: a parameter with a default gives a copy of the default, a required one its first placeholder."""
    import ast
    import copy
    import textwrap
    init = next((k.__dict__["__init__"] for k in owner.__mro__ if "__init__" in k.__dict__), None)
    try:
        tree = ast.parse(textwrap.dedent(inspect.getsource(init)))
        sig = inspect.signature(init)
    except Exception:  # noqa: BLE001 - no source (a C type, a generated __init__): nothing to copy
        return {}
    fdef = tree.body[0] if tree.body and isinstance(tree.body[0], (ast.FunctionDef, ast.AsyncFunctionDef)) else None
    if fdef is None or not fdef.args.args:
        return {}
    me = fdef.args.args[0].arg
    out: dict = {}
    for stmt in fdef.body:
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
            target, value = stmt.targets[0], stmt.value
        elif isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
            target, value = stmt.target, stmt.value
        else:
            continue
        if not (isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) and target.value.id == me):
            continue
        if isinstance(value, ast.Name) and value.id in sig.parameters:
            p = sig.parameters[value.id]
            if p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD):
                out[target.attr] = () if p.kind == p.VAR_POSITIONAL else {}
            elif p.default is not inspect.Parameter.empty:
                out[target.attr] = copy.deepcopy(p.default)
            else:
                out[target.attr] = _ph_value(_ph_order(p.name, inspect.Parameter.empty, None)[0])
            continue
        if isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id in ("list", "dict", "set", "tuple") \
                and not value.args and not value.keywords:
            out[target.attr] = {"list": list, "dict": dict, "set": set, "tuple": tuple}[value.func.id]()
            continue
        try:
            out[target.attr] = ast.literal_eval(value)
        except Exception:  # noqa: BLE001 - computed: left unset
            continue
    return out


def _bypass_maker(owner):
    """((make, recipe, ""), "") for an instance made without calling __init__: the class's __new__ with no arguments,
    then the attributes _init_attributes finds. Class-level defaults stay visible through the class as usual. A class
    whose __new__ needs arguments, or that cannot be instantiated at all, is skipped with the reason."""
    new = owner.__new__

    def make(i=0):
        obj = object.__new__(owner) if new is object.__new__ else new(owner)
        for k, v in _init_attributes(owner).items():
            try:
                object.__setattr__(obj, k, v)
            except Exception:  # noqa: BLE001 - slots, read-only: left unset
                continue
        return obj
    try:
        reset_determinism()
        attrs = sorted(_init_attributes(owner))
        _with_timeout(make, PLACEHOLDER_CALL_S)
    except GuardBlocked:
        raise
    except BaseException as exc:  # noqa: BLE001
        what = "its __new__ needs arguments" if new is not object.__new__ and isinstance(exc, TypeError) else "it cannot be made without its constructor"
        return None, f"{what} ({type(exc).__name__}: {str(exc)[:60]})"
    make.weak = True
    detail = f"attributes from __init__: {', '.join(attrs)}" if attrs else "no attributes from __init__"
    return (make, f"an instance made without calling its constructor ({detail})", ""), ""


def _carved_selves(spec) -> list:
    """Encoded `self` values that inputs carry (recorded on the baseline from tests or callers), not guesses, each
    once, in input order."""
    out, seen = [], set()
    for item in spec.get("inputs") or []:
        if not item.get("has_self") or item.get("weak") or item.get("source") == "edit":
            continue
        first = (item.get("args") or [{}])[0]
        if first.get("name") != "self":
            continue
        key = json.dumps(first.get("value"), sort_keys=True)
        if key not in seen:
            seen.add(key)
            out.append(first["value"])
    return out[:SELF_VARIANTS]


# ---- M2 (research plan v1 §4.3): generator harnesses ----
# An input item {"source": "harness", "harness": path, "recipe": {"seed": n} | {"log": [...]} | {"example": i},
# "constants": [...]} gets its arguments from the harness file's generate(rng) (or examples()[i]), drawn from a
# lgrand.Rng; the draw log comes back as the outcome's "recipe". The harness file is the same for OLD and NEW; it
# imports project code by module name, so each tree's sys.path decides which code it builds objects from. It runs in
# setup_phase() like any input building; the compared call is the target (or the harness's call(target, record)).
HARNESSES: dict = {}


class HarnessError(Exception):
    """The harness itself failed (import, generate, examples), as opposed to the target."""


def _harness_module(path: str):
    if path not in HARNESSES:
        try:
            spec = importlib.util.spec_from_file_location(f"_lg_harness_{len(HARNESSES)}", path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            HARNESSES[path] = mod
        except BaseException as exc:  # noqa: BLE001 - harness code can raise anything at import
            HARNESSES[path] = exc
    got = HARNESSES[path]
    if isinstance(got, BaseException):
        raise HarnessError(f"harness import failed: {type(got).__name__}: {got}")
    return got


def _harness_record(item):
    """The record the harness built for this item, and the draw log."""
    mod = _harness_module(item["harness"])
    recipe = item.get("recipe") or {}
    rng = lgrand.Rng(recipe.get("seed", 0), log=recipe.get("log"), constants=item.get("constants") or (),
                     tail=recipe.get("tail", "fresh"))
    try:
        if "example" in recipe:
            record = list(mod.examples())[int(recipe["example"])]
        else:
            record = mod.generate(rng)
    except BaseException as exc:  # noqa: BLE001
        LAST_CALL["recipe"] = rng.log
        raise HarnessError(f"harness {'examples' if 'example' in recipe else 'generate'} raised "
                           f"{type(exc).__name__}: {str(exc)[:300]}") from None
    LAST_CALL["recipe"] = rng.log
    return mod, record


def _split_record(record):
    """(args, kwargs, receiver or a missing marker) from {"args", "kwargs", "self"} or a plain dict of keywords."""
    missing = object()
    if not isinstance(record, dict):
        raise HarnessError(f"harness generate returned {type(record).__name__}, not a dict")
    if set(record) <= {"args", "kwargs", "self"} and ("args" in record or "kwargs" in record):
        return list(record.get("args") or []), dict(record.get("kwargs") or {}), record.get("self", missing), missing
    kwargs = {k: v for k, v in record.items() if k != "self"}
    return [], kwargs, record.get("self", missing), missing


def _harness_args(item, make_self, index: int):
    mod, record = _harness_record(item)
    args, kwargs, receiver, missing = _split_record(record)
    pos, kw = list(args), dict(kwargs)
    watched = [(f"arg{i}", v) for i, v in enumerate(pos)] + list(kw.items())
    if receiver is not missing:
        pos.insert(0, receiver)
        watched.insert(0, ("self", receiver))
        LAST_CALL["harness_self"] = True  # M4b A3: the harness built the receiver, so it is not the tool's placeholder
    elif make_self is not None:
        instance = make_self(index)
        pos.insert(0, instance)
        watched.insert(0, ("self", instance))
    LAST_CALL["args_canon"] = lg_codec.canon(record)  # shown in a counterexample, compared when validating
    if callable(getattr(mod, "call", None)):
        LAST_CALL["call"] = lambda fn: mod.call(fn, record)
    else:
        LAST_CALL["then_call"] = True  # M4b A4: a callable the target returns is called once (_then)
    return pos, kw, watched


def _then(value):
    """M4b A4 (D4 a): for a harness item without call(), when the target returned a callable (not a class), call it
    once with no arguments and return its outcome {"k": "return", "v"} or {"k": "raise", "type", "message"}; else None.
    A bug that shows only when the returned function or closure runs then shows in the comparison."""
    if not LAST_CALL.get("then_call") or isinstance(value, type) or not callable(value):
        return None
    try:
        got = _finish(value())
    except (GuardBlocked, CallTimeout, KeyboardInterrupt, SystemExit):
        raise
    except BaseException as exc:  # noqa: BLE001
        return {"k": "raise", "type": type(exc).__name__, "message": lg_codec._scrub(str(exc))[:500]}
    return {"k": "return", "v": lg_codec.canon(got)}


def _build_args(item, make_self, index: int = 0):
    """(positional, keyword, watched): watched pairs each argument's name with the object passed, for state after the call."""
    if item.get("harness"):
        return _harness_args(item, make_self, index)
    pos, kw, watched = [], {}, []
    for arg in item["args"]:
        value = lg_codec.decode(arg["value"])
        kind = arg.get("kind", "pos")
        if kind == "pos":
            pos.append(value)
        elif kind == "varargs":
            pos.extend(value)
        elif kind == "varkw":
            kw.update(value)
        else:
            kw[arg["name"]] = value
        watched.append((arg.get("name") or "?", value))
    if make_self is not None and not item.get("has_self"):
        instance = make_self(index)
        pos.insert(0, instance)
        watched.insert(0, ("self", instance))
    return pos, kw, watched


_IMMUTABLE = (str, bytes, int, float, complex, bool, type(None), tuple, frozenset, range, type, types.ModuleType,
              types.FunctionType, types.BuiltinFunctionType, types.MethodType)


def _watchable(value) -> bool:
    if isinstance(value, _IMMUTABLE) or isinstance(value, enum.Enum) or isinstance(value, (lg_stubs.FakeConnection, lg_stubs.FakeCursor)):
        return False
    return isinstance(value, (list, dict, set, bytearray)) or isinstance(getattr(value, "__dict__", None), dict)


# Methods whose job is to set up the instance: their whole result on self is what they do, so it is compared in full.
_BUILDERS = {"__init__", "__post_init__", "__setstate__", "__new__"}


def _self_before(fn, watched) -> object:
    """canon(self) before the call, for comparing only what the call does to it; None when not needed."""
    name = getattr(getattr(fn, "__func__", fn), "__name__", "")
    if name in _BUILDERS:
        return None
    for n, value in watched:
        if n == "self" and _watchable(value):
            try:
                return lg_codec.canon(value)
            except Exception:  # noqa: BLE001
                return None
    return None


_REMOVED = {"t": "removed"}


def _effect(before, after):
    """What a call did to self: the attributes it added, removed (marked) or changed, with their values after the
    call, in the same shape as canon. None when it did nothing.

    The instance is built differently by old and new code (a field the new __init__ adds), or comes from a recording of
    the old code. A method is judged on what it does to self, not on how self was built: that is __init__'s own
    result, compared in full there."""
    if before == after:
        return None
    if not (isinstance(before, dict) and isinstance(after, dict) and before.get("t") == after.get("t") == "obj"
            and (before.get("state") or {}).get("t") == (after.get("state") or {}).get("t") == "dict"):
        return after
    old = {lg_codec._key(k): (k, v) for k, v in before["state"]["v"]}
    new = {lg_codec._key(k): (k, v) for k, v in after["state"]["v"]}
    changed = [list(new[k]) for k in new if k not in old or old[k][1] != new[k][1]]
    changed += [[old[k][0], _REMOVED] for k in old if k not in new]
    if not changed and before.get("cls") == after.get("cls"):
        return None
    changed.sort(key=lambda kv: lg_codec._key(kv[0]))
    # "effect": an attribute missing here was left as it was, not unset (the counterexample text says "unchanged").
    return {**after, "state": {"t": "dict", "v": changed}, "effect": True}


def _state_after(watched, self_before=None) -> dict | None:
    """What the call left behind in its mutable arguments and in self (FR-14, roadmap B1).

    Old and new code that return the same value can still differ in what they do to a list or an object they were
    given. Immutable values cannot change, so they are left out and the result stays small. Other arguments are
    compared in full: both versions build them from the same input. For self, given self_before, only the call's own
    effect is kept (_effect)."""
    state = {}
    for name, value in watched:
        if not _watchable(value):
            continue
        try:
            canon = lg_codec.canon(value)
        except Exception:  # noqa: BLE001 - an object we cannot read is simply not compared
            continue
        if name == "self" and self_before is not None:
            canon = _effect(self_before, canon)
            if canon is None:
                continue
        state[name] = canon
    return state or None


# ---- determinism (roadmap B2) ----
# Old and new code are run with the same random seed, the same clock and the same uuid sequence, reset before every
# input. Values that came from randomness or the time then agree whenever the code agrees, so such functions can be
# checked instead of being dropped as non-deterministic. The clock moves forward 1 ms per reading, so code that waits
# for time to pass still finishes. Consequence: an edit that only adds or removes a clock reading (time.time, and since
# Task 6.8d also monotonic/perf_counter in the project's code) shifts every later reading by 1 ms, so a value computed
# from the clock differs; diff.py keeps that a difference and adds a hedge (Result.clock_note).
FROZEN_START = 1705320000.0  # 2024-01-15 12:00:00 UTC
MONO_START = 1000.0          # where the frozen monotonic, perf_counter, process_time and thread_time readings start
_CLOCK = {"t": FROZEN_START, "mono": MONO_START, "reads": 0, "call_reads": 0}  # reads: frozen readings during this input
# call_reads (Sprint 7.7, characterize only): every clock reading, frozen or real and whoever the caller, taken while
# target code runs (_IN_CALL), except readings from logging and the event loop's own readings (_count_read).
CLOCK_LOOP_READS = 200  # a call that ran out of time after this many frozen readings was probably waiting on the clock
_IDS = random.Random(0)
DET = {"on": False}
_REAL = {"dt": _dt.datetime, "date": _dt.date, "time": time.time, "time_ns": time.time_ns,
         "uuid1": uuid.uuid1, "uuid4": uuid.uuid4,
         "monotonic": time.monotonic, "monotonic_ns": time.monotonic_ns, "perf_counter": time.perf_counter,
         "perf_counter_ns": time.perf_counter_ns, "process_time": time.process_time, "process_time_ns": time.process_time_ns,
         "thread_time": time.thread_time, "thread_time_ns": time.thread_time_ns, "sleep": time.sleep,
         "get_ident": threading.get_ident, "get_native_id": threading.get_native_id,
         "getpid": os.getpid, "getppid": os.getppid,
         "ident": threading.Thread.ident, "native_id": threading.Thread.native_id,
         "event_wait": threading.Event.wait, "condition_wait": threading.Condition.wait, "join": threading.Thread.join,
         "queue_get": queue.Queue.get, "select": select.select}
_monotonic = _REAL["monotonic"]  # the worker's own time limits always use the real clock
_FROZEN_HIGH = {"t": FROZEN_START, "mono": MONO_START}  # characterize: the highest frozen readings of any input so far

# What one run looked like from outside (Task 6.8d): its real process ids, the threads it saw and the span of each real
# clock. When OLD-A and OLD-B disagree, diff.py compares the differing values with these to name the cause
# (thread ids, process ids, time readings); nothing here changes what is compared.
_ENV_CLOCKS = ("time", "monotonic", "perf_counter")  # process_time is left out: its small readings look like any number
_ENV_START = {k: _REAL[k]() for k in _ENV_CLOCKS}
_SEEN_THREADS: set = set()
MAX_SEEN_THREADS = 64


def _note_threads() -> None:
    try:
        for t in threading.enumerate():
            for prop in ("ident", "native_id"):
                value = _REAL[prop].fget(t)
                if value is not None and len(_SEEN_THREADS) < MAX_SEEN_THREADS:
                    _SEEN_THREADS.add(value)
    except Exception:  # noqa: BLE001 - the snapshot is a diagnosis aid only
        pass


def env_snapshot() -> dict:
    _note_threads()
    out = {"pid": _REAL["getpid"](), "ppid": _REAL["getppid"](), "masked": sorted([n, label] for n, label in lg_codec.PIDS.items()),
           "threads": sorted(_SEEN_THREADS),
           "clocks": {k: [_ENV_START[k], _REAL[k]()] for k in _ENV_CLOCKS},
           "paths": [p for p in (SCRATCH.get("dir"), SCRATCH.get("temp")) if p],
           "heap": [id(object()), id(sys), id(_SEEN_THREADS), id(bytes(700))],
           **({"prefix": [sys.prefix, sys.base_prefix]} if CHAR["on"] else {})}
    if CHAR["on"] and DET["on"]:
        # Characterize run A against an unfrozen run (B and C agreed): A's clock readings are frozen ones, so its
        # windows include the frozen spans, or a time value of A's is named "unclassified" (diagnosis only).
        out["clocks"]["frozen_time"] = [FROZEN_START, max(_FROZEN_HIGH["t"], _CLOCK["t"])]
        out["clocks"]["frozen_monotonic"] = [MONO_START, max(_FROZEN_HIGH["mono"], _CLOCK["mono"])]
    return out


def _tick() -> float:
    _CLOCK["reads"] += 1
    _CLOCK["t"] += 0.001
    return _CLOCK["t"]


def _fake_time():
    _count_read()
    return _tick()


def _fake_time_ns():
    _count_read()
    return int(_tick() * 1_000_000_000)


_LOOP_CODES: dict = {}
MAX_READ_FRAMES = 64


def _loop_codes() -> dict:
    """Code objects of asyncio's BaseEventLoop.time and BaseEventLoop._run_once (R4-2)."""
    if not _LOOP_CODES:
        try:
            from asyncio import base_events
            _LOOP_CODES["time"] = base_events.BaseEventLoop.time.__code__
            _LOOP_CODES["run_once"] = base_events.BaseEventLoop._run_once.__code__
        except Exception:  # noqa: BLE001
            _LOOP_CODES["time"] = _LOOP_CODES["run_once"] = None
    return _LOOP_CODES


def _count_read() -> None:
    """Sprint 7.7 (characterize, run A): count one clock reading taken while target code runs, called first thing by
    every Python clock entry point, so sys._getframe(2) is the clock's caller (see _count_from)."""
    if not CHAR["on"] or not _IN_CALL["active"]:
        return
    try:
        frame = sys._getframe(2)
    except ValueError:
        return
    _count_from(frame)


def _count_from(frame) -> None:
    """Count a clock reading whose caller is `frame`. Not counted: a reading with a frame of the logging package on
    the stack (at most MAX_READ_FRAMES frames are walked), and the event loop's own reading (BaseEventLoop.time called
    directly from BaseEventLoop._run_once, matched by code object): _finish runs coroutines through asyncio.run, whose
    loop reads the clock on every pass. Project code calling loop.time() still counts."""
    codes = _loop_codes()
    if codes.get("time") is not None and frame.f_code is codes["time"] and frame.f_back is not None \
            and frame.f_back.f_code is codes["run_once"]:
        return
    walk = frame
    for _ in range(MAX_READ_FRAMES):
        if walk is None:
            break
        name = walk.f_globals.get("__name__") or ""
        if name == "logging" or name.startswith("logging."):
            return
        walk = walk.f_back
    _CLOCK["call_reads"] += 1


# C-level clock readings (review round 1 of 7.7): a `datetime.now` bound before the worker swapped the module's
# classes (`from datetime import datetime` in an installed library), a real `time.time` bound at import outside the
# project, or the time-tuple functions, are calls into C that no Python wrapper sees. While a characterize call runs
# in run A, a sys.setprofile hook counts the `c_call` events of these builtins, except from the worker's own frames.
_C_CLOCK_NAMES = ("time", "time_ns", "monotonic", "monotonic_ns", "perf_counter", "perf_counter_ns", "process_time",
                  "process_time_ns", "thread_time", "thread_time_ns")
_C_TUPLE_NAMES = ("localtime", "gmtime", "ctime", "asctime", "strftime")
_C_CLOCKS: dict = {}
_DT_NOW_NAMES = {"now", "utcnow", "today"}


def _c_clocks() -> dict:
    if not _C_CLOCKS:
        for name in _C_CLOCK_NAMES:
            _C_CLOCKS[id(_REAL[name])] = _REAL[name]
        for name in _C_TUPLE_NAMES:
            real = _REAL_TUPLE.get(name)
            if real is not None:
                _C_CLOCKS[id(real)] = real
    return _C_CLOCKS


def _clock_profile(frame, event, arg) -> None:
    """sys.setprofile hook for the compared call (characterize, run A). The time-tuple functions are counted whatever
    their arguments when reached through a reference bound before the worker's wrappers (the hook cannot see the
    arguments), so a deterministic `time.localtime(t)` through such a reference also counts (a lost case, never a
    flaky one)."""
    if event != "c_call" or frame.f_globals is _GLOBALS:
        return
    try:
        hit = _c_clocks().get(id(arg)) is arg
        if not hit and getattr(arg, "__name__", None) in _DT_NOW_NAMES:
            owner = getattr(arg, "__self__", None)
            hit = isinstance(owner, type) and issubclass(owner, _REAL["date"])
        if hit:
            _count_from(frame)
    except Exception:  # noqa: BLE001 - counting must never break the call
        pass


_GLOBALS = globals()
_REAL_TUPLE = {name: getattr(time, name) for name in _C_TUPLE_NAMES}


def _tuple_wrapper(name: str, arg_at: int):
    """time.localtime/gmtime/ctime/asctime/strftime for characterize mode: the same function, counting a reading only
    when no time argument was given (the argument at position arg_at missing or None)."""
    real = _REAL_TUPLE[name]

    def wrapper(*args):
        if len(args) <= arg_at or args[arg_at] is None:
            _count_read()
        return real(*args)
    wrapper.__name__ = wrapper.__qualname__ = name
    wrapper.__doc__ = real.__doc__
    return wrapper


def install_clock_counting() -> None:
    """Characterize mode only, before the project is imported: so `from time import localtime` in project code binds
    the counting wrapper (time.time and the monotonic family are already Python fakes under determinism)."""
    for name, at in (("localtime", 0), ("gmtime", 0), ("ctime", 0), ("asctime", 0), ("strftime", 1)):
        setattr(time, name, _tuple_wrapper(name, at))


def _draw_state() -> list:
    """Sprint 7.7 (characterize, run A): the seeded random states, compared before and after a call to tell whether it
    drew: random, the uuid sequence, Django's secrets, and numpy's global generator (name, key bytes, position,
    has_gauss, cached gaussian; never == on the tuple, which holds an array)."""
    out = [random.getstate(), _IDS.getstate(), _DJ_RANDOM.getstate()]
    np = sys.modules.get("numpy")
    if np is not None:
        try:
            st = np.random.get_state()
            out.append((st[0], st[1].tobytes(), int(st[2]), int(st[3]), float(st[4])))
        except Exception:  # noqa: BLE001
            pass
    return out


def _fake_uuid4():
    return uuid.UUID(int=_IDS.getrandbits(128), version=4)


def _fake_uuid1(node=None, clock_seq=None):
    return uuid.UUID(int=_IDS.getrandbits(128), version=1)


# Task 6.8d: clocks and thread ids read by the project's own code (process ids: see install_determinism and
# lg_codec.set_pids; they stay real so the OS can be asked about them). Two runs of the same old code read
# different values from them (they are not seeded), so a method that stores time.monotonic() or threading.get_ident()
# on self disagreed with itself and was never checked. They are frozen only for callers in the project (and the
# TIME_HELPERS modules): asyncio, threading, queue and other libraries keep the real values, so their own timers and
# waits behave as before. The worker's own limits use the real clock (_monotonic).
PROJECT = {"root": ""}
_FROM_PROJECT: dict = {}
_OWN_MODULES = {"__main__", "lg_worker", "lg_codec", "lg_stubs", "lg_server", "legacyguard_harvest"}
_THREAD_IDS: dict = {}  # real ident or native id -> a small stable number, in the order the project's code first read it


def _from_project(depth: int = 2) -> bool:
    """True when the function `depth` frames up (the caller of a fake) belongs to the project."""
    root = PROJECT["root"]
    if not root or not DET["on"]:
        return False
    try:
        g = sys._getframe(depth).f_globals
    except ValueError:
        return False
    name = g.get("__name__")
    hit = _FROM_PROJECT.get(name)
    if hit is None:
        path = g.get("__file__")
        hit = bool(path) and name not in _OWN_MODULES and (name in TIME_HELPERS or os.path.realpath(path).startswith(root))
        _FROM_PROJECT[name] = hit
    return hit


def _mono_tick() -> float:
    _CLOCK["reads"] += 1
    _CLOCK["mono"] += 0.001
    return _CLOCK["mono"]


def _frozen_clock(real_name: str, ns: bool):
    real = _REAL[real_name]

    def reading():
        _count_read()
        if not _from_project():
            return real()
        value = _mono_tick()
        return int(value * 1_000_000_000) if ns else value
    reading.__name__ = real_name
    return reading


def _advance(seconds) -> None:
    """Move both frozen clocks on by the time a wait asked for (the same amount in every run, whatever the real wait)."""
    try:
        step = max(0.0, float(seconds))
    except (TypeError, ValueError):
        return
    _CLOCK["t"] += step
    _CLOCK["mono"] += step


def _fake_sleep(seconds):
    """A real sleep. For the project's code the frozen clocks also move on by the time asked for, so a loop that sleeps
    until a deadline read from them ends as it would with the real clock."""
    _REAL["sleep"](seconds)
    if _from_project():
        _advance(seconds)


# The standard blocking waits with a timeout, as called by the project's code: the wait is real, and when it ran out
# (no event, no item, nothing ready) the frozen clocks move on by the timeout, as for time.sleep. A loop such as
# `while time.monotonic() < deadline: event.wait(0.01)` then ends after as many rounds as with the real clock. A wait
# that returned early moves nothing (the real time it took is not repeatable). Calls from library code (queue's own
# Condition.wait, asyncio) stay untouched, so a wait is never counted twice. Not covered: Lock/Semaphore.acquire with a
# timeout and selectors/socket timeouts; a call that runs out of time after many frozen readings says so (clock_loop).
def _event_wait(self, timeout=None):
    got = _REAL["event_wait"](self, timeout)
    if not got and timeout is not None and _from_project():
        _advance(timeout)
    return got


def _condition_wait(self, timeout=None):
    got = _REAL["condition_wait"](self, timeout)
    if not got and timeout is not None and _from_project():
        _advance(timeout)
    return got


def _queue_get(self, block=True, timeout=None):
    try:
        return _REAL["queue_get"](self, block, timeout)
    except queue.Empty:
        if block and timeout is not None and _from_project():
            _advance(timeout)
        raise


def _thread_join(self, timeout=None):
    _REAL["join"](self, timeout)
    if timeout is not None and self.is_alive() and _from_project():
        _advance(timeout)


def _fake_select(rlist, wlist, xlist, timeout=None):
    got = _REAL["select"](rlist, wlist, xlist, timeout)
    if timeout is not None and not any(got) and _from_project():
        _advance(timeout)
    return got


def _stable_thread_id(real, kind: str):
    if real is None:
        return None
    return _THREAD_IDS.setdefault((kind, real), sum(1 for k in _THREAD_IDS if k[0] == kind) + 1)


def _fake_get_ident():
    real = _REAL["get_ident"]()
    return _stable_thread_id(real, "ident") if _from_project() else real


def _fake_get_native_id():
    real = _REAL["get_native_id"]()
    return _stable_thread_id(real, "native") if _from_project() else real


def _thread_ident(self):
    real = _REAL["ident"].fget(self)
    return _stable_thread_id(real, "ident") if _from_project() else real


def _thread_native_id(self):
    real = _REAL["native_id"].fget(self)
    return _stable_thread_id(real, "native") if _from_project() else real


_CLOCKS = {name: _frozen_clock(name, name.endswith("_ns")) for name in
           ("monotonic", "monotonic_ns", "perf_counter", "perf_counter_ns", "process_time", "process_time_ns",
            "thread_time", "thread_time_ns")}


class _SameAsReal(type):
    """isinstance(real_datetime, FrozenDatetime) stays True, so code that checks types behaves as before."""
    def __instancecheck__(cls, obj):
        return isinstance(obj, cls._real)

    def __subclasscheck__(cls, sub):
        return issubclass(sub, cls._real)


class FrozenDatetime(_dt.datetime, metaclass=_SameAsReal):
    _real = _dt.datetime

    @classmethod
    def now(cls, tz=None):
        _count_read()
        return _REAL["dt"].fromtimestamp(_tick(), tz)

    @classmethod
    def utcnow(cls):
        _count_read()
        return _REAL["dt"].fromtimestamp(_tick(), _dt.timezone.utc).replace(tzinfo=None)

    @classmethod
    def today(cls):
        return cls.now()


class FrozenDate(_dt.date, metaclass=_SameAsReal):
    _real = _dt.date

    @classmethod
    def today(cls):
        _count_read()
        return _REAL["date"].fromtimestamp(_tick())


lg_scope.trust(FrozenDatetime, FrozenDate)
_SWAPS = {id(_REAL["dt"]): FrozenDatetime, id(_REAL["date"]): FrozenDate, id(_REAL["time"]): _fake_time,
          id(_REAL["time_ns"]): _fake_time_ns, id(_REAL["uuid4"]): _fake_uuid4, id(_REAL["uuid1"]): _fake_uuid1,
          id(_REAL["sleep"]): _fake_sleep, id(_REAL["get_ident"]): _fake_get_ident,
          id(_REAL["get_native_id"]): _fake_get_native_id,
          id(_REAL["select"]): _fake_select, **{id(_REAL[n]): fake for n, fake in _CLOCKS.items()}}
_SCANNED: set = set()


def install_determinism() -> None:
    DET["on"] = True
    time.time, time.time_ns = _fake_time, _fake_time_ns
    uuid.uuid4, uuid.uuid1 = _fake_uuid4, _fake_uuid1
    for name, fake in _CLOCKS.items():
        setattr(time, name, fake)
    time.sleep = _fake_sleep
    threading.get_ident, threading.get_native_id = _fake_get_ident, _fake_get_native_id
    # Process ids are not faked: the project's code (and any C extension) may hand its pid to the OS. canon writes the
    # real ids as "<pid>"/"<parent pid>" instead, so the three runs agree on them (lg_codec.set_pids).
    lg_codec.set_pids(_REAL["getpid"](), _REAL["getppid"]())
    threading.Thread.ident = property(_thread_ident, doc=_REAL["ident"].__doc__)
    threading.Thread.native_id = property(_thread_native_id, doc=_REAL["native_id"].__doc__)
    threading.Event.wait, threading.Condition.wait, threading.Thread.join = _event_wait, _condition_wait, _thread_join
    queue.Queue.get = _queue_get
    select.select = _fake_select


# Library modules whose own "now" should follow the frozen clock. Other libraries keep their references: swapping a
# class some library compares by identity (pydantic, ORMs) could change its behavior instead of fixing the clock.
TIME_HELPERS = {"django.utils.timezone"}


def freeze_references(root_real: str) -> None:
    """Replace names bound at import time (`from datetime import datetime`, `from uuid import uuid4`) in the
    project's own modules and in a few framework time helpers."""
    if not DET["on"]:
        return
    for name, mod in list(sys.modules.items()):
        if name in _SCANNED or mod is None or name in ("lg_codec", "__main__"):
            continue
        path = getattr(mod, "__file__", None)
        if not path:
            continue
        if name not in TIME_HELPERS and not os.path.realpath(path).startswith(root_real):
            continue
        _SCANNED.add(name)
        try:
            items = list(vars(mod).items())
        except TypeError:
            continue
        for attr, value in items:
            swap = _SWAPS.get(id(value))
            if swap is not None:
                try:
                    setattr(mod, attr, swap)
                except (AttributeError, TypeError):
                    pass


def frozen_datetime_module(on: bool) -> None:
    """datetime.datetime and datetime.date are swapped only while target code runs. Swapped for good, a library
    that subclasses datetime at import (pydantic, ORMs) would get FrozenDatetime and its metaclass as a base."""
    if not DET["on"]:
        return
    _dt.datetime, _dt.date = (FrozenDatetime, FrozenDate) if on else (_REAL["dt"], _REAL["date"])


def reset_determinism() -> None:
    if not DET["on"]:
        return
    _CLOCK["t"], _CLOCK["mono"], _CLOCK["reads"] = FROZEN_START, MONO_START, 0
    _IDS.seed(0)
    _DJ_RANDOM.seed(0)  # Sprint 7.5 (D7): Django's CSRF tokens and session keys
    random.seed(0)
    _THREAD_IDS.clear()
    if hasattr(threading, "_counter"):
        # Default thread names ("Thread-3 (run)") count from 1 again for every input: other inputs and planted bugs
        # that start threads must not shift the numbers.
        threading._counter = itertools.count(1).__next__
    np = sys.modules.get("numpy")
    if np is not None:
        try:
            np.random.seed(0)
        except Exception:  # noqa: BLE001
            pass


_APPS: dict = {}  # Sprint 7.2e: app reference -> (app, None) or (None, the exception), once per worker or warm child


def _app_expr(ref: str):
    """(module, name, args, kwargs, is_call) for 'pkg.mod:name' or 'pkg.mod:factory(literal args)'. The rule is Flask's
    own app discovery (`flask --app`): a simple name, or a call of a simple name whose arguments are Python literals.
    Anything else raises ValueError: no eval, no attribute chains, no starred arguments."""
    import ast
    module, _, attr = ref.partition(":")
    attr = attr.strip() or "app"
    bad = ValueError(f"app {ref!r} must be module:name or module:name(literal arguments)")
    try:
        node = ast.parse(attr, mode="eval").body
    except (SyntaxError, ValueError):
        raise bad from None
    if isinstance(node, ast.Name):
        return module, node.id, [], {}, False
    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
        raise bad
    if any(isinstance(a, ast.Starred) for a in node.args) or any(k.arg is None for k in node.keywords):
        raise bad
    try:
        args = [ast.literal_eval(a) for a in node.args]
        kwargs = {k.arg: ast.literal_eval(k.value) for k in node.keywords}
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        raise bad from None
    return module, node.func.id, args, kwargs, True


def load_app(ref: str):
    """The app object for the config's `app:` (Sprint 7.2e). A factory is called as the Flask CLI calls it: a written
    call with its literal arguments, and a bare name that is a plain function with none. Never a bare function handed
    to a test client. Built under setup_phase(), so the blocks, the OS sandbox and the cache-write redirection apply,
    and once per process: factories that register metrics or extensions often fail when called twice."""
    if ref in _APPS:
        app, exc = _APPS[ref]
        if exc is not None:
            raise exc
        return app
    try:
        module, name, args, kwargs, is_call = _app_expr(ref)
        with setup_phase():
            obj = getattr(importlib.import_module(module), name)
            if is_call:
                if not callable(obj):
                    raise TypeError(f"{name} in {module} is not callable, so {ref!r} cannot be called")
                obj = obj(*args, **kwargs)
            elif inspect.isfunction(obj):
                obj = obj()
    except BaseException as exc:  # noqa: BLE001 - cached too, so a failing factory is not run again per route
        _APPS[ref] = (None, exc)
        raise
    _APPS[ref] = (obj, None)
    return obj


def _http_caller(app_ref: str, seen: dict | None = None, framework: str = ""):
    """(call, close): call(method, path, json=None, params=None, form=None) sends one request to the app in process and
    returns {status, content_type, body}: Flask's test client, Starlette/FastAPI's TestClient (roadmap C3), or Django's
    test client (Sprint 7.5: framework "django", or an `app:` that is a Django WSGI/ASGI handler, which is never called
    itself). seen["status"] gets each response's status code, and seen["routed"] whether a route of the app matched the
    method and path (True, False, or None when that could not be told), so a 404/405 from routing is told apart from
    one a dependency, hook or decorator gave (Sprint 7.2a). close() ends the run (Django: the test environment)."""
    seen = seen if seen is not None else {}
    if framework == "django":
        return _django_caller(seen)
    app = load_app(app_ref)
    if _is_django_handler(app):
        return _django_caller(seen)
    if hasattr(app, "test_client"):  # Flask
        client = app.test_client()

        def routed(method, path):
            # Flask's own adapter for this request (SERVER_NAME and subdomain rules included), matched without pushing
            # the context, so no session is opened and no teardown hook runs. NotFound or MethodNotAllowed: no rule
            # for this method and path. Anything unexpected is "unknown".
            try:
                ctx = app.test_request_context(path, method=method)
                if ctx.url_adapter is None:
                    return None
                ctx.match_request()
                exc = ctx.request.routing_exception
            except Exception:  # noqa: BLE001
                return None
            if exc is None:
                return True
            name = type(exc).__name__
            return False if name in ("NotFound", "MethodNotAllowed") else (True if name == "RequestRedirect" else None)

        def call(method, path, json=None, params=None, form=None):
            seen["routed"] = routed(method, path)
            resp = client.open(path, method=method, json=json, query_string=params, **({"data": form} if form is not None else {}))
            seen["status"] = resp.status_code
            body = resp.get_json(silent=True)
            return {"status": resp.status_code, "content_type": (resp.content_type or "").split(";")[0],
                    "body": body if body is not None else resp.get_data(as_text=True)[:4000]}
        return call, _no_close
    from starlette.testclient import TestClient  # FastAPI and Starlette; no lifespan, so start-up hooks do not run
    async def probe(scope, receive, send):
        # Starlette's Router.app records what routing did in the request scope: "router" before matching, "route" and
        # "endpoint" on a full or partial match (partial: the path matched, the method is not among the route's). The
        # dict is passed down through the middleware. No "router" means the router never ran on this scope (a
        # middleware answered first, or passed a copy): unknown. A Mount leaves the mounted app as the endpoint when its
        # own router matched nothing.
        try:
            await app(scope, receive, send)
        finally:
            if scope.get("type") == "http":
                seen["routed"] = _starlette_routed(scope)
    client = TestClient(probe, raise_server_exceptions=False)

    def call(method, path, json=None, params=None, form=None):
        seen["routed"] = None
        resp = client.request(method, path, json=json, params=params, **({"data": form} if form is not None else {}))
        seen["status"] = resp.status_code
        if seen.get("routed") == "no route":
            seen["routed"] = None if resp.status_code == 405 else True
        try:
            body = resp.json()
        except ValueError:
            body = resp.text[:4000]
        return {"status": resp.status_code, "content_type": resp.headers.get("content-type", "").split(";")[0], "body": body}
    return call, _no_close


def _no_close():
    return None


def _starlette_routed(scope):
    """True, False, None, or "no route" (an endpoint without a route; the caller decides by the status) for one
    request's scope after Starlette's router ran (Sprint 7.2a)."""
    if "router" not in scope:
        return None
    ep = scope.get("endpoint")
    if ep is None or hasattr(ep, "routes") or hasattr(ep, "router"):
        return False
    route = scope.get("route")
    if route is None:
        return "no route"
    methods = getattr(route, "methods", None)
    if methods and scope.get("method") not in methods:
        return False
    return True


_BOOTSTRAP = getattr(threading.Thread, "_bootstrap_inner", None)
_BOOTSTRAP_CODE = getattr(_BOOTSTRAP, "__code__", None)


def _thread_trace(trace):
    """`trace` for threading.settrace, removed again when the thread's run() returns. A thread that ends with a trace
    function still set leaves Python 3.12+ with its tracing instrumentation switched on for the whole process: every
    later line of Python runs about twice as slow, though sys.gettrace() reads None. The outermost frame of a thread
    is run() (whatever class defines it), called from Thread._bootstrap_inner."""

    def hook(frame, event, arg):
        back = frame.f_back
        if event != "call" or back is None or back.f_code is not _BOOTSTRAP_CODE:
            return trace(frame, event, arg)
        inner = trace(frame, event, arg)

        def outer(frame, event, arg):
            nonlocal inner
            if inner is not None:
                inner = inner(frame, event, arg)
            if event == "return":
                sys.settrace(None)
                return None
            return outer
        return outer
    return hook


def _route_tracer(span, gate, cur: list, stale: set):
    """Sprint 7.2a: the trace function for one route's requests, on every thread (Starlette's TestClient runs the app on
    a portal thread, and sync endpoints on a worker thread). cur[0] is the current request's bucket {"own", "gate"}:
    each frame records into the bucket that was current when the frame started, so lines run by a thread a timed-out
    request left behind cannot count for a later request. Frames on a thread in `stale` (alive when a request timed
    out) are not traced at all. Own lines are the handler's span (did the request enter the handler); gate lines are
    the changed statements in the gate file. Other frames are left untraced."""
    filename, first, last = span if span else ("", 0, -1)
    gate_file, gate_lines = gate if gate else ("", frozenset())
    real: dict = {}
    overlaps: dict = {}
    ident = _REAL["get_ident"]

    def is_gate_file(name: str) -> bool:
        if not gate_file:
            return False
        if name not in real:
            try:
                real[name] = os.path.realpath(name) == gate_file
            except (TypeError, ValueError):
                real[name] = False
        return real[name]

    def touches_gate(code) -> bool:
        if code not in overlaps:
            try:
                lines = {line for _, line in dis.findlinestarts(code) if line}
            except Exception:  # noqa: BLE001 - when unsure, trace it
                lines = set(gate_lines)
            overlaps[code] = not lines.isdisjoint(gate_lines)
        return overlaps[code]

    def enter(frame, event, arg):
        code = frame.f_code
        own = code.co_filename == filename and first <= code.co_firstlineno <= last
        in_gate = is_gate_file(code.co_filename) and touches_gate(code)
        if not (own or in_gate):
            return None
        if stale and ident() in stale:
            return None
        bucket = cur[0]
        own_set, gate_set = bucket["own"], bucket["gate"]
        if own and in_gate:
            def local(frame, event, arg):
                if event == "line":
                    own_set.add(frame.f_lineno)
                    if frame.f_lineno in gate_lines:
                        gate_set.add(frame.f_lineno)
                return local
        elif own:
            def local(frame, event, arg):
                if event == "line":
                    own_set.add(frame.f_lineno)
                return local
        else:
            def local(frame, event, arg):
                if event == "line" and frame.f_lineno in gate_lines:
                    gate_set.add(frame.f_lineno)
                return local
        return local

    return enter


def _handler_span(handler: dict):
    """(span, absent): the span of the route's handler, or None when it cannot be resolved (then whether a request
    entered it is not known). A handler defined inside a factory has a `<locals>` qualname and cannot be resolved.
    Sprint 7.5 (D15): absent is True when the handler is not in this tree at all, by the rule run_function uses for
    "missing": the qualname walk fails with AttributeError after the module imported (not one raised during the
    import), or the import fails with a ModuleNotFoundError for the handler's own module (or a parent package of
    it). Any other failure is unknown."""
    if not handler or not handler.get("module") or not handler.get("qualname"):
        return None, False
    module = handler["module"]
    try:
        fn, _, _ = _resolve(module, handler["qualname"])
    except AttributeError:
        # Absent only when the module imported and the qualname walk failed; an AttributeError raised while the
        # module was importing (it is then not in sys.modules, or still initializing) is unknown.
        mod = sys.modules.get(module)
        loaded = mod is not None and not getattr(getattr(mod, "__spec__", None), "_initializing", False)
        return None, loaded
    except ModuleNotFoundError as exc:
        own = exc.name is not None and (module == exc.name or module.startswith(exc.name + "."))
        return None, own
    except BaseException:  # noqa: BLE001
        return None, False
    return (_span(fn) if fn is not None else None), False


# ---- Sprint 7.5: Django routes ----
# Django is imported only inside these functions, after prepare() and django.setup(); the module stays stdlib-only.
DJANGO_SKIP_METHODS = ("head", "options", "trace")
_DJ = {"db_blocked": False, "secrets": None}
_DJ_RANDOM = random.Random(0)


class _DjangoEnvFailed(Exception):
    """The Django test environment could not be set up for a route run (D17): the route is untested, never broken."""


def _unpartial(cb):
    import functools
    while isinstance(cb, functools.partial):
        cb = cb.func
    return cb


def django_declared_methods(cb):
    """The methods of a `require_http_methods(...)` wrapper (require_GET/POST/safe included), read from the
    `request_method_list` free variable while walking `__wrapped__`; None when the view declares none."""
    fn, depth = _unpartial(cb), 0
    while fn is not None and depth < 20:
        code = getattr(fn, "__code__", None)
        if code is not None and "request_method_list" in code.co_freevars:
            try:
                cell = fn.__closure__[code.co_freevars.index("request_method_list")].cell_contents
                return [str(m).upper() for m in cell]
            except Exception:  # noqa: BLE001
                return None
        fn, depth = getattr(fn, "__wrapped__", None), depth + 1
    return None


def _urlconf_label(name):
    """A URLconf's module name: include() takes a dotted string or a module object (then its __name__)."""
    if isinstance(name, str):
        return name
    return getattr(name, "__name__", None) if isinstance(name, types.ModuleType) else None


def django_urlconf_walk() -> list[str]:
    """Load every URLconf of the project (included ones import lazily, on first use) and return their module names:
    the root ROOT_URLCONF and every include() met on the way down."""
    from django.conf import settings
    from django.urls import get_resolver
    names = [_urlconf_label(getattr(settings, "ROOT_URLCONF", None))]

    def walk(patterns, depth):
        for p in patterns:
            if hasattr(p, "url_patterns") and depth < 30:
                names.append(_urlconf_label(getattr(p, "urlconf_name", None)))
                walk(p.url_patterns, depth + 1)
    walk(get_resolver().url_patterns, 0)
    return [n for n in dict.fromkeys(names) if n]


def _regex_display(raw: str) -> str:
    """A RegexPattern as a display path: ^ and $ dropped, (?P<name>...) as <name>, unnamed groups as <arg0>...; the raw
    regex prefixed 're:' when metacharacters are left over."""
    text = raw[1:] if raw.startswith("^") else raw
    if text.endswith("\\Z"):
        text = text[:-2]
    elif text.endswith("$") and not text.endswith("\\$"):
        text = text[:-1]
    out, i, unnamed = "", 0, 0
    while i < len(text):
        c = text[i]
        if c == "\\" and i + 1 < len(text):
            nxt = text[i + 1]
            if nxt.isalnum():
                return "re:" + raw
            out += nxt
            i += 2
            continue
        if c == "(":
            depth, j = 0, i
            while j < len(text):
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == "(":
                    depth += 1
                elif text[j] == ")":
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            if j >= len(text):
                return "re:" + raw
            group = text[i:j + 1]
            if group.startswith("(?P<"):
                out += "<" + group[4:group.index(">")] + ">"
            elif group.startswith("(?"):
                return "re:" + raw
            else:
                out += f"<arg{unnamed}>"
                unnamed += 1
            i = j + 1
            continue
        if c in ".^$*+?{}[]|)":
            return "re:" + raw
        out += c
        i += 1
    return out


def _regex_groups(raw: str) -> dict:
    """{name: group regex} for the named groups of a raw regex (unnamed groups as arg0, arg1...)."""
    out, i, unnamed = {}, 0, 0
    while i < len(raw):
        if raw[i] == "\\":
            i += 2
            continue
        if raw[i] == "(" and not raw.startswith("(?:", i):
            depth, j = 0, i
            while j < len(raw):
                if raw[j] == "\\":
                    j += 2
                    continue
                depth += raw[j] == "("
                depth -= raw[j] == ")"
                if depth == 0:
                    break
                j += 1
            group = raw[i:j + 1]
            if group.startswith("(?P<") and ">" in group:
                name = group[4:group.index(">")]
                out[name] = group[group.index(">") + 1:-1]
            elif not group.startswith("(?"):
                out[f"arg{unnamed}"] = group[1:-1]
                unnamed += 1
            i = j + 1
            continue
        i += 1
    return out


_DJANGO_CONVERTERS = {"IntConverter": "int", "StringConverter": "str", "SlugConverter": "slug", "UUIDConverter": "uuid",
                      "PathConverter": "path"}


def _converter_kind(conv) -> str:
    name = type(conv).__name__
    if type(conv).__module__ == "django.urls.converters" and name in _DJANGO_CONVERTERS:
        return _DJANGO_CONVERTERS[name]
    return name.lower().replace("converter", "")


def _in_tree(path: str, root_real: str) -> bool:
    return bool(path) and bool(root_real) and path.startswith(root_real) and "/site-packages/" not in path \
        and "/dist-packages/" not in path


# Sprint 7.5b: Django REST framework, read by duck typing (no `import rest_framework` here; DRF is only touched when the
# project already loaded it).
DRF_METHODS = ("get", "post", "put", "patch", "delete")   # canonical row order
DRF_ACTIONS = ("list", "create", "retrieve", "update", "partial_update", "destroy")
DRF_POLICY_ATTRS = ("serializer_class", "permission_classes", "authentication_classes", "throttle_classes",
                    "pagination_class", "filter_backends", "parser_classes", "renderer_classes", "metadata_class",
                    "versioning_class", "content_negotiation_class")


def _drf_view(cb):
    """(cls, actions, initkwargs) of a DRF ViewSet callback (ViewSetMixin.as_view sets `cls`, `actions` and
    `initkwargs`, never `view_class`), walking partials and __wrapped__; None when there is none."""
    fn, depth = _unpartial(cb), 0
    while fn is not None and depth < 20:
        try:
            cls, actions = getattr(fn, "cls", None), getattr(fn, "actions", None)
        except Exception:  # noqa: BLE001
            return None
        if isinstance(cls, type) and isinstance(actions, dict) and actions:
            kw = getattr(fn, "initkwargs", None)
            return cls, actions, kw if isinstance(kw, dict) else {}
        fn, depth = _unpartial(getattr(fn, "__wrapped__", None)), depth + 1
    return None


def _api_view_func(view_class):
    """The user's function behind a DRF `@api_view` class (WrappedAPIView): each handler is a closure in
    rest_framework.decorators over `func`. None for any other class."""
    for m in getattr(view_class, "http_method_names", None) or []:
        f = view_class.__dict__.get(m) if isinstance(getattr(view_class, "__dict__", None), types.MappingProxyType) else None
        code = getattr(f, "__code__", None)
        if code is None or getattr(f, "__module__", "") != "rest_framework.decorators" or "func" not in code.co_freevars:
            continue
        try:
            return f.__closure__[code.co_freevars.index("func")].cell_contents
        except Exception:  # noqa: BLE001
            return None
    return None


def _is_apiview(view_class) -> bool:
    try:
        return any(c.__module__ == "rest_framework.views" and c.__name__ == "APIView" for c in view_class.__mro__)
    except Exception:  # noqa: BLE001
        return False


def _drf_action_of(fn) -> str:
    """D5: the mixin action a generic view's handler calls (`ListCreateAPIView.get` -> list), read from its code's
    names; '' unless exactly one of DRF's six is named and the handler is DRF's generics module."""
    if getattr(fn, "__module__", "") != "rest_framework.generics":
        return ""
    names = set(getattr(getattr(fn, "__code__", None), "co_names", ()) or ()) & set(DRF_ACTIONS)
    return next(iter(names)) if len(names) == 1 else ""


def _drf_refs(cls, root_real: str, where) -> list:
    """D7: [[file, qualname, attr]] of the project classes a DRF view names through its policy attributes (read with
    getattr, never called): classes and their in-tree MRO, permission holders (`&`, `|`, `~`) to depth 4, and a
    serializer's declared fields (a field whose type is a project class, a ListSerializer's `.child`) to depth 2."""
    out: list = []
    seen: set = set()

    def add(c, attr):
        f = where(c)
        if _in_tree(f, root_real):
            key = (f, c.__qualname__, attr)
            if key not in seen:
                seen.add(key)
                out.append([f, c.__qualname__, attr])

    def fields(t, attr, depth):
        if depth > 2:
            return
        declared = getattr(t, "_declared_fields", None)
        if not isinstance(declared, dict):
            return
        for value in declared.values():
            kind = type(value)
            child = getattr(value, "child", None) if kind.__name__ == "ListSerializer" else None
            if child is not None:
                kind = type(child)
            if _in_tree(where(kind), root_real):
                for c in kind.__mro__:
                    add(c, attr)
                fields(kind, attr, depth + 1)

    def expand(value, attr, depth):
        if depth > 4 or value is None:
            return
        if isinstance(value, (list, tuple)):
            for v in value:
                expand(v, attr, depth)
            return
        if isinstance(value, type):
            for c in value.__mro__:
                add(c, attr)
            fields(value, attr, 1)
            return
        if hasattr(value, "op1_class"):
            expand(getattr(value, "op1_class", None), attr, depth + 1)
            if hasattr(value, "op2_class"):
                expand(getattr(value, "op2_class", None), attr, depth + 1)
    try:
        for attr in DRF_POLICY_ATTRS:
            expand(getattr(cls, attr, None), attr, 0)
        return out
    except Exception:  # noqa: BLE001
        return []


def django_routes(root_real: str) -> tuple[list, dict]:
    """Sprint 7.5: one row per endpoint and method of the project's URLconf tree, [METHOD, display path, handler
    qualname, handler file, extras], and the index meta. Extras: url_name (namespaced), urlconf_file (the innermost
    URLconf's file), own_pattern, regex (the composed regex, matched against the path without its leading slash),
    converters {name: {kind, regex}}, view_class, view_file, view_mro ([[file, qualname]] of the class's runtime MRO,
    project classes only), method_source (class, declared, default, viewset or api_view).

    Sprint 7.5b: `drf` ({} unless DRF: kind viewset/api_view/apiview, action, detail, basename, refs) and
    `list_include` ({} unless the row sits under an include() of a list in its URLconf file: {route, ordinal}). A DRF
    ViewSet gives one row per (pattern, method) of its `actions`, the handler being the class's action method; an
    `@api_view` function is its own handler; format-suffix copies are skipped and counted."""
    from django.conf import settings
    from django.urls import get_resolver
    from django.urls.resolvers import RegexPattern, RoutePattern

    def where(obj) -> str:
        try:
            return os.path.realpath(inspect.getsourcefile(inspect.unwrap(obj)) or "")
        except Exception:  # noqa: BLE001
            return ""

    def display(pattern) -> str:
        if isinstance(pattern, RoutePattern):
            return str(pattern)
        if isinstance(pattern, RegexPattern):
            return _regex_display(str(pattern))
        return str(pattern)

    def converters(pattern) -> dict:
        out = {}
        if isinstance(pattern, RegexPattern):
            for name, rx in _regex_groups(str(pattern)).items():
                out[name] = {"kind": "", "regex": rx}
            return out
        for name, conv in (getattr(pattern, "converters", None) or {}).items():
            out[name] = {"kind": _converter_kind(conv), "regex": str(getattr(conv, "regex", "") or "")}
        return out

    def mro_of(cls) -> list:
        mro = []
        for c in cls.__mro__:
            f = where(c)
            if _in_tree(f, root_real):
                mro.append([f, c.__qualname__])
        return mro

    rows: list = []
    drf_mod = sys.modules.get("rest_framework")
    meta = {"framework": "django", "root_urlconf": _urlconf_label(getattr(settings, "ROOT_URLCONF", None)) or "",
            "atomic_requests": sorted(a for a, d in (getattr(settings, "DATABASES", None) or {}).items()
                                      if isinstance(d, dict) and d.get("ATOMIC_REQUESTS")),
            "drf_version": str(getattr(drf_mod, "VERSION", "") or "") if drf_mod is not None else "",
            "drf_suffix_rows": 0, "drf_unread": 0}
    root = get_resolver()
    root_file = os.path.realpath(getattr(root.urlconf_module, "__file__", "") or "")
    emitted: dict = {}   # (id(callback), name) -> callback, for D3's format-suffix copies
    list_counts: dict = {}  # URLconf file -> list includes met directly in it

    def emit(p, rx, disp, namespaces, urlconf_file, convs, list_include):
        cb = _unpartial(p.callback)
        key = (id(p.callback), p.name)
        if "(?P<format>" in rx and key in emitted:
            meta["drf_suffix_rows"] += 1   # D3: format_suffix_patterns' copy of a route already indexed
            return
        emitted[key] = p.callback
        view_class = getattr(cb, "view_class", None)
        base = {"url_name": ":".join(namespaces + [p.name]) if p.name else "", "urlconf_file": urlconf_file,
                "own_pattern": str(p.pattern), "regex": rx, "converters": convs, "view_class": "", "view_file": "",
                "view_mro": [], "method_source": "", "drf": {}, "list_include": dict(list_include)}
        path = "/" + disp
        if not isinstance(view_class, type) and getattr(cb, "actions", None) is not None:
            found = _drf_view(cb)
            if found is None:
                meta["drf_unread"] += 1
                return
            cls, actions, initkwargs = found
            extras = {**base, "view_class": cls.__qualname__, "view_file": where(cls), "view_mro": mro_of(cls),
                      "method_source": "viewset"}
            allowed = getattr(cls, "http_method_names", None) or []
            refs = _drf_refs(cls, root_real, where)
            for m in DRF_METHODS:
                action = actions.get(m)
                if not action or m not in allowed:
                    continue
                target = getattr(cls, action, None)
                if target is None:
                    continue
                fn = inspect.unwrap(target)
                drf = {"kind": "viewset", "action": action, "detail": initkwargs.get("detail"),
                       "basename": initkwargs.get("basename") or "", "refs": refs}
                rows.append([m.upper(), path, getattr(fn, "__qualname__", ""), where(fn), {**extras, "drf": drf}])
            return
        if isinstance(view_class, type):
            func = _api_view_func(view_class)
            if func is not None:
                uf = inspect.unwrap(func)
                allowed = getattr(view_class, "http_method_names", None) or []
                drf = {"kind": "api_view", "action": "", "detail": None, "basename": "",
                       "refs": _drf_refs(view_class, root_real, where)}
                extras = {**base, "view_class": getattr(uf, "__qualname__", ""), "view_file": where(uf), "view_mro": [],
                          "method_source": "api_view", "drf": drf}
                for m in DRF_METHODS:
                    if m in allowed and hasattr(view_class, m):
                        rows.append([m.upper(), path, getattr(uf, "__qualname__", ""), where(uf), extras])
                return
            apiview = _is_apiview(view_class)
            refs = _drf_refs(view_class, root_real, where) if apiview else []
            extras = {**base, "view_class": view_class.__qualname__, "view_file": where(view_class),
                      "view_mro": mro_of(view_class), "method_source": "class"}
            for m in getattr(view_class, "http_method_names", []) or []:
                if m in DJANGO_SKIP_METHODS or not hasattr(view_class, m):
                    continue
                fn = inspect.unwrap(getattr(view_class, m))
                drf = {"kind": "apiview", "action": _drf_action_of(fn), "detail": None, "basename": "",
                       "refs": refs} if apiview else {}
                rows.append([m.upper(), path, getattr(fn, "__qualname__", ""), where(fn), {**extras, "drf": drf}])
            return
        fn = inspect.unwrap(cb)
        declared = django_declared_methods(cb)
        if declared is not None:
            methods = [m for m in dict.fromkeys(declared) if m not in ("HEAD", "OPTIONS")]
            source = "declared"
        else:
            methods, source = ["GET"], "default"
        for m in methods:
            rows.append([m, path, getattr(fn, "__qualname__", str(fn)), where(fn), {**base, "method_source": source}])

    def walk(patterns, rx_prefix, disp_prefix, namespaces, urlconf_file, convs, depth, list_include):
        for p in patterns:
            seg_rx = p.pattern.regex.pattern
            seg_rx = seg_rx[1:] if seg_rx.startswith("^") else seg_rx
            merged = {**convs, **converters(p.pattern)}
            if hasattr(p, "url_patterns"):
                if depth > 30:
                    continue
                inner = getattr(p.urlconf_module, "__file__", None)
                if inner:
                    inner_file, inner_li = os.path.realpath(inner), {}   # R2-3 b: a module include starts afresh
                elif list_include:
                    inner_file, inner_li = urlconf_file, list_include  # a list inside a list keeps the outer entry
                else:
                    n = list_counts.get(urlconf_file, 0)
                    list_counts[urlconf_file] = n + 1
                    inner_file, inner_li = urlconf_file, {"route": str(p.pattern), "ordinal": n}
                walk(p.url_patterns, rx_prefix + seg_rx, disp_prefix + display(p.pattern),
                     namespaces + ([p.namespace] if p.namespace else []), inner_file, merged, depth + 1, inner_li)
            else:
                emit(p, rx_prefix + seg_rx, disp_prefix + display(p.pattern), namespaces, urlconf_file, merged,
                     list_include)
    walk(root.url_patterns, "", "", [], root_file, {}, 0, {})
    return rows, meta


def block_django_db() -> None:
    """Sprint 7.5 (D2): refuse every Django database connection, recorded as a `database` block, in every Django
    process (routes, functions, introspection, the drift check). The worker's sqlite3 stand-in is not a database
    Django can talk to: an ORM call there fails inside Django the same way in both trees and would compare equal.
    Patched on BaseDatabaseWrapper and on each configured connection's own class (the dummy backend of
    `DATABASES = {}` overrides ensure_connection and _cursor), and every class attribute of the backend's module that is
    its `complain` function (the dummy backend's ops.quote_name, reached by an ORM query before any connection)."""
    if _DJ["db_blocked"]:
        return
    _DJ["db_blocked"] = True
    from django.db import connections
    from django.db.backends.base.base import BaseDatabaseWrapper

    def guarded(*args, **kwargs):
        BLOCKS.append("database")
        raise GuardBlocked("database is blocked during the behavioral diff (Django connection)")
    BaseDatabaseWrapper.ensure_connection = guarded
    try:
        aliases = list(connections.settings)
    except Exception:  # noqa: BLE001
        aliases = []
    for alias in aliases:
        try:
            cls = type(connections[alias])
            cls.ensure_connection = guarded
            for klass in cls.__mro__:
                if klass is BaseDatabaseWrapper:
                    break
                if "_cursor" in vars(klass):
                    cls._cursor = guarded
                    break
            mod = sys.modules.get(cls.__module__)
            complain = getattr(mod, "complain", None)
            if inspect.isfunction(complain):
                for obj in list(vars(mod).values()):
                    if isinstance(obj, type) and obj.__module__ == mod.__name__:
                        for key, value in list(vars(obj).items()):
                            if value is complain:
                                setattr(obj, key, guarded)
        except Exception:  # noqa: BLE001 - an alias that cannot be patched is left alone
            continue


class _SeededSecrets:
    """Stands in for `secrets` inside django.utils.crypto (D7): `choice` draws from a seeded Random, reseeded before
    every input; every other attribute (compare_digest, token_*) is the real module's."""

    def __init__(self, real):
        self._real = real

    def choice(self, seq):
        return _DJ_RANDOM.choice(seq)

    def __getattr__(self, name):
        return getattr(self._real, name)


def django_determinism() -> None:
    """Sprint 7.5 (D7): CSRF tokens and session keys come from get_random_string, which reads the module global
    `django.utils.crypto.secrets` on every call (middleware/csrf.py imports get_random_string by name, so replacing the
    function would not reach it)."""
    if not DET["on"] or _DJ["secrets"] is not None:
        return
    try:
        crypto = importlib.import_module("django.utils.crypto")
    except Exception:  # noqa: BLE001
        return
    real = getattr(crypto, "secrets", None)
    if real is None:
        return
    _DJ["secrets"] = real
    crypto.secrets = _SeededSecrets(real)


# Sprint 7.5 fix (D11): Django's helpers that test DEBUG themselves, by module.
_DEBUG_HELPERS = {"django.conf.urls.static": "static", "django.contrib.staticfiles.urls": "staticfiles_urlpatterns"}
MAX_URLCONF_FILES = 200
MAX_URLCONF_DEPTH = 30


def _module_file(module: str, root_real: str, path_entries) -> str | None:
    """The project file of a dotted module, found on the path entries without importing it: <entry>/<a>/<b>.py or
    <entry>/<a>/<b>/__init__.py, realpathed before the project check (R4-3 a). None when no candidate is in the project."""
    parts = [p for p in module.split(".") if p]
    if not parts:
        return None
    for entry in path_entries:
        if not isinstance(entry, str):
            continue
        base = entry or os.getcwd()
        for cand in (os.path.join(base, *parts) + ".py", os.path.join(base, *parts, "__init__.py")):
            if os.path.isfile(cand):
                real = os.path.realpath(cand)
                if _in_tree(real, root_real):
                    return real
    return None


def _ast_dotted(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return None
    parts.append(node.id)
    return ".".join(reversed(parts))


def _urlconf_scan(tree) -> tuple[bool, list[str]]:
    """(mentions DEBUG, modules it includes) for one URLconf's ast: a DEBUG name or attribute, or a call to Django's
    static()/staticfiles_urlpatterns() (they test DEBUG themselves, R4-3 b); the string first argument of include()
    calls, and the modules of imported names used as an include() argument."""
    imports: dict = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.asname:
                    imports[a.asname] = a.name
                else:
                    imports[a.name.split(".", 1)[0]] = a.name.split(".", 1)[0]
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for a in node.names:
                if a.name != "*":
                    imports[a.asname or a.name] = f"{node.module}.{a.name}"

    def resolve(dotted):
        head, _, rest = dotted.partition(".")
        return imports[head] + ("." + rest if rest else "") if head in imports else dotted
    mentions, included = False, []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Name) and node.id == "DEBUG") or (isinstance(node, ast.Attribute) and node.attr == "DEBUG"):
            mentions = True
        if not isinstance(node, ast.Call):
            continue
        dotted = _ast_dotted(node.func)
        if dotted is None:
            continue
        full = resolve(dotted)
        module, _, attr = full.rpartition(".")
        if _DEBUG_HELPERS.get(module) == attr:
            mentions = True
        if dotted.rsplit(".", 1)[-1] == "include" and node.args:
            arg = node.args[0]
            if isinstance(arg, (ast.Tuple, ast.List)) and arg.elts:
                arg = arg.elts[0]
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                included.append(arg.value)
            else:
                name = _ast_dotted(arg)
                if name is not None and name.split(".", 1)[0] in imports:
                    included.append(resolve(name))
    return mentions, included


def urlconf_reads_debug(root_real: str, root_urlconf: str | None = None, path_entries=None) -> bool:
    """Sprint 7.5 fix (D11): whether the root URLconf, or a project URLconf it includes statically, mentions DEBUG (or
    calls static()), read with ast and never imported. Route runs import the URLconf with DEBUG off, so the warm baseline
    server must not import such a URLconf with the project's DEBUG; nor may it import it twice (register_converter and
    admin.site.register refuse a second run). True also when the root file is not found under the project or a project
    URLconf cannot be read or parsed, and on any error. root_urlconf defaults to settings.ROOT_URLCONF, path_entries to
    sys.path."""
    try:
        if root_urlconf is None:
            from django.conf import settings
            root_urlconf = getattr(settings, "ROOT_URLCONF", None)
        if not isinstance(root_urlconf, str) or not root_urlconf:
            return True
        entries = list(sys.path if path_entries is None else path_entries)
        first = _module_file(root_urlconf, root_real, entries)
        if first is None:
            return True
        seen, queue_ = set(), [(first, 0)]
        while queue_:
            file, depth = queue_.pop(0)
            if file in seen:
                continue
            seen.add(file)
            if len(seen) > MAX_URLCONF_FILES:
                break
            try:
                with open(file, "rb") as fh:
                    tree = ast.parse(fh.read())
            except BaseException:  # noqa: BLE001 - cannot be read or parsed: do not warm
                return True
            mentions, included = _urlconf_scan(tree)
            if mentions:
                return True
            if depth >= MAX_URLCONF_DEPTH:
                continue
            for module in included:
                found = _module_file(module, root_real, entries)
                if found is not None and found not in seen:
                    queue_.append((found, depth + 1))
        return False
    except BaseException:  # noqa: BLE001
        return True


def django_warm(root_real: str = "") -> list[str]:
    """Sprint 7.5 (D13), baseline warm server: load the URLconf tree and the middleware modules once, so forked
    children start from them. Never sets up the test environment (D17). Returns the URLconf module names it loaded.

    Sprint 7.5 fix (D11): with root_real given, a URLconf that mentions DEBUG (urlconf_reads_debug) is not loaded: each
    child imports it once, after its route run set DEBUG off, exactly as a cold run does. The middleware still loads."""
    names = []
    try:
        if not (root_real and urlconf_reads_debug(root_real)):
            names = django_urlconf_walk()
    except BaseException:  # noqa: BLE001
        pass
    try:
        from django.test.client import ClientHandler
        ClientHandler().load_middleware()
    except BaseException:  # noqa: BLE001
        pass
    return [n for n in names if n in sys.modules]


def _django_caller(seen: dict):
    """(call, close) for Django's test client (Sprint 7.5). Per route run: the test environment with debug=False
    (D17 b, torn down by close), the URLconf tree and the middleware loaded during set-up, cookies cleared before each
    request (D12), secure requests when SECURE_SSL_REDIRECT is on (D14). seen["routed"] is method-aware: a class view
    without the method, or a declared method list without it, is unmatched. A 500 with an exception is compared by the
    exception's type and message, not the error page (D6). seen["django"] holds the run's counters (never compared)."""
    from urllib.parse import urlencode, urlsplit
    from django.conf import settings
    from django.test import utils as test_utils
    counters = {"env_setups": 0, "env_teardowns": 0, "urlconf_imported": []}
    seen["django"] = counters
    ours = False
    timer: list = []   # Sprint 7.5b (D9): DRF's throttle timer, restored by close()

    def close():
        nonlocal ours
        if timer:
            cls, had, value = timer.pop()
            try:
                if had:
                    cls.timer = value
                else:
                    del cls.timer
            except Exception:  # noqa: BLE001
                pass
        if ours:
            ours = False
            try:
                test_utils.teardown_test_environment()
            finally:
                counters["env_teardowns"] += 1
    with setup_phase():
        try:
            if not hasattr(test_utils._TestState, "saved_data"):
                test_utils.setup_test_environment(debug=False)
                ours = True
                counters["env_setups"] += 1
        except BaseException as exc:  # noqa: BLE001
            close()
            raise _DjangoEnvFailed(f"the Django test environment could not be set up: {type(exc).__name__}: {exc}"[:400]) from None
        try:
            before = set(sys.modules)
            names = django_urlconf_walk()
            counters["urlconf_imported"] = sorted(n for n in names if n not in before and n in sys.modules)
            from django.test import Client
            from django.urls import Resolver404, resolve
            client = Client(raise_request_exception=False)
            client.handler.load_middleware()
            secure = bool(getattr(settings, "SECURE_SSL_REDIRECT", False))
            throttling = sys.modules.get("rest_framework.throttling")
            srt = getattr(throttling, "SimpleRateThrottle", None) if throttling is not None else None
            if isinstance(srt, type):
                # Defensive only: DRF bound `timer = time.time` when its module ran; in our processes that is after
                # install_determinism, but a project importing DRF earlier (sitecustomize) would keep the real clock.
                timer.append((srt, "timer" in srt.__dict__, srt.__dict__.get("timer")))
                srt.timer = staticmethod(lambda: time.time())
        except BaseException:
            close()
            raise

    def routed(method, path):
        try:
            match = resolve(urlsplit(path).path)
        except Resolver404:
            return False
        except Exception:  # noqa: BLE001
            return None
        cb = _unpartial(match.func)
        m = method.lower()
        view_class = getattr(cb, "view_class", None)
        if not isinstance(view_class, type) and getattr(cb, "actions", None) is not None:
            found = _drf_view(cb)   # Sprint 7.5b: a ViewSet serves its actions, HEAD with GET, and OPTIONS (metadata)
            if found is None:
                return None
            actions = found[1]
            return m in actions or (m == "head" and "get" in actions) or m == "options"
        if isinstance(view_class, type):
            if m not in (getattr(view_class, "http_method_names", None) or []):
                return False
            return hasattr(view_class, m) or (m == "head" and hasattr(view_class, "get"))
        declared = django_declared_methods(cb)
        if declared is not None and method.upper() not in declared:
            return False
        return True

    def call(method, path, json=None, params=None, form=None):
        client.cookies.clear()
        m = str(method).upper()
        if params:
            path = path + ("&" if "?" in path else "?") + urlencode(params, doseq=True)
        seen["routed"] = routed(m, path)
        if json is not None:
            resp = client.generic(m, path, data=_json_dumps(json), content_type="application/json", secure=secure)
        elif form is not None and m == "POST":
            resp = client.post(path, data=form, secure=secure)
        elif form is not None:
            resp = client.generic(m, path, data=urlencode(form, doseq=True),
                                  content_type="application/x-www-form-urlencoded", secure=secure)
        else:
            resp = client.generic(m, path, secure=secure)
        seen["status"] = resp.status_code
        ctype = (resp.get("Content-Type") or "").split(";")[0].strip()
        if getattr(resp, "streaming", False):
            raw = b""
            for chunk in resp.streaming_content:
                raw += chunk if isinstance(chunk, bytes) else str(chunk).encode()
                if len(raw) >= 4000:
                    break
            body = raw[:4000].decode("utf-8", "replace")
        else:
            raw = resp.content
            body = None
            if "json" in ctype:
                try:
                    body = _json_loads(raw)
                except ValueError:
                    body = None
            if body is None:
                body = raw.decode(getattr(resp, "charset", None) or "utf-8", "replace")[:4000]
        try:
            resp.close()
        except Exception:  # noqa: BLE001
            pass
        exc = getattr(resp, "exc_info", None)
        if exc and exc[1] is not None:
            body = {"exception": type(exc[1]).__name__, "message": lg_codec._scrub(str(exc[1]))[:500]}
        return {"status": resp.status_code, "content_type": ctype, "body": body}
    return call, close


def _json_dumps(value) -> str:
    return json.dumps(value)


def _json_loads(raw):
    return json.loads(raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw)


def _is_django_handler(app) -> bool:
    if "django" not in sys.modules:
        return False
    try:
        from django.core.handlers.base import BaseHandler
    except Exception:  # noqa: BLE001
        return False
    return isinstance(app, BaseHandler)


def run_route(spec, root_real: str = "") -> dict:
    """Requests to one route of the app, compared like a function's return values. Sprint 7.2a: each request's own
    gate lines ("request_gate") and whether it entered the handler ("entered") are traced on every thread."""
    seen: dict = {}
    framework = spec.get("framework") or ""
    try:
        call, close = _http_caller(spec.get("app") or "", seen, framework)
    except _DjangoEnvFailed as exc:
        # Sprint 7.5 (D17): read as "could not run: ..." by compare_one, untested in either tree, never broken.
        return {"status": "setup_failed", "reason": str(exc)}
    except GuardBlocked as exc:
        return {"status": "import_blocked", "reason": str(exc)}
    except BaseException as exc:  # noqa: BLE001
        return {"status": "import_error", "reason": f"{type(exc).__name__}: {exc}"}
    try:
        if STUBS["on"]:
            lg_stubs.patch_loaded()  # the handlers' own outgoing calls are stubbed; the test client stays in process
        out = _route_requests(spec, root_real, call, seen)
    finally:
        try:
            close()
        except BaseException:  # noqa: BLE001 - a teardown failure must not lose the results
            pass
    if "django" in seen:
        out["django"] = dict(seen["django"])  # per route run, after close(); never compared
    return out


def _route_requests(spec, root_real: str, call, seen: dict) -> dict:
    span, absent = _handler_span(spec.get("handler") or {})
    gate = _gate_spec(spec, root_real)
    cur = [{"own": set(), "gate": set()}]
    stale: set = set()
    trace = _route_tracer(span, gate, cur, stale) if span or gate else None
    main = _REAL["get_ident"]()
    results, entered, request_gate, statuses, routed = [], [], [], [], []
    hits: set = set()
    previous = getattr(threading, "gettrace", lambda: None)()
    try:
        if trace is not None:
            threading.settrace(_thread_trace(trace))  # threads started from here on; never settrace_all_threads
        for i, item in enumerate(spec["inputs"]):
            cur[0] = {"own": set(), "gate": set()}
            seen["status"] = seen["routed"] = None
            out = _call_once(call, item, None, i, trace)
            results.append(out)
            statuses.append(seen["status"] if out.get("outcome") == "return" else None)
            routed.append(seen.get("routed") if out.get("outcome") == "return" else None)
            if out.get("outcome") == "timeout":
                stale.update(x for x in (_REAL["ident"].fget(t) for t in threading.enumerate()) if x is not None and x != main)
            bucket = cur[0]
            cur[0] = {"own": set(), "gate": set()}  # a leftover thread's new frames go nowhere counted
            # D15: a handler that is not in this tree at all was not entered by any request.
            entered.append(bool(bucket["own"]) if span else (False if absent else None))
            request_gate.append(sorted(bucket["gate"]))
            hits |= bucket["own"]
    finally:
        threading.settrace(previous)
    out = {"status": "ran", "results": results, "lines": sorted(hits) if span else None, "entered": entered,
           "statuses": statuses, "routed": routed, "env": env_snapshot()}
    if gate:
        out["request_gate"] = request_gate
        out["gate_lines"] = sorted({n for g in request_gate for n in g})
    return out


_Random = random.Random  # a test under live replay may replace the module's
SCATTER: dict = {"seed": None, "kept": []}  # request key "scatter": two runs of the old code whose addresses should differ


def scatter_memory(turn: int) -> None:
    """Free half of some new blocks of every small size in random order, so that the objects made next do not lie side by
    side: a set of such objects would mostly come out in the order they were made, whatever its addresses. All runs that
    are compared with each other do this, because it moves gc.get_count(); only the seed differs."""
    try:
        draw, kept = _Random(SCATTER["seed"] * 1000003 + turn), SCATTER["kept"]
        kept.clear()
        for make in (lambda i: object(), lambda i: 10 ** 6 + i, *(lambda i, n=n: bytes(n) for n in range(15, 272, 16))):
            blocks = [make(i) for i in range(64)]
            draw.shuffle(blocks)
            kept.extend(blocks[:32])
            del blocks[:32]
            while blocks:
                blocks.pop()
    except Exception:  # noqa: BLE001 - it runs inside the project's own tests too, which may have replaced what it uses
        pass


def run_function(spec, root_real):
    if spec.get("kind") == "http":
        return run_route(spec, root_real)
    module, qualname = spec["module"], spec["qualname"]
    try:
        fn, owner, reason = _resolve(module, qualname)
    except GuardBlocked as exc:
        return {"status": "import_blocked", "reason": str(exc)}
    except (ImportError, AttributeError) as exc:
        # "missing" means the function or its own module is not there. A module that exists but cannot import
        # one of its dependencies is an import error, and must be reported as that.
        own = isinstance(exc, ModuleNotFoundError) and exc.name is not None and (module == exc.name or module.startswith(exc.name + "."))
        kind = "missing" if isinstance(exc, AttributeError) or own else "import_error"
        return {"status": kind, "reason": f"{type(exc).__name__}: {exc}"}
    except BaseException as exc:  # noqa: BLE001 - target module code can raise anything at import
        return {"status": "import_error", "reason": f"{type(exc).__name__}: {exc}"}
    if fn is None:
        return {"status": "uncallable", "reason": reason}
    binding = None
    if CHAR["on"]:
        binding = _binding(module, qualname)
        if binding is None:
            return {"status": "uncallable", "reason": "attribute lookup on the instance differs from the class function"}
        CHAR["code"] = _target_code(fn)
    source = _source_file(fn)
    if source and root_real and not source.startswith(root_real):
        # A decorator from elsewhere is fine; the module's own file decides.
        modfile = os.path.realpath(getattr(sys.modules.get(module), "__file__", "") or "")
        if not modfile.startswith(root_real):
            return {"status": "wrong_tree", "reason": f"{module} resolved to {modfile}{_path_entry_note(modfile)}"}
    results = []
    span = _span(fn)
    hits: set = set()
    gate, gate_hits = _gate_spec(spec, root_real), set()
    # Task 6.8e: each input's own lines, so a second pass can start from the inputs that got furthest.
    per_call = [set()] if spec.get("input_lines") and span else None
    trace = _tracer(span, hits, gate, gate_hits, per_call) if span or gate else None
    freeze_references(root_real)
    if STUBS["on"]:
        lg_stubs.patch_loaded()
    make_self, recipe, no_self = None, "", ""
    # Characterize mode (R3-1): the function's window starts before `self` is built, so probes and inputs share it.
    fn_deadline = _monotonic() + min(FUNCTION_BUDGET_S, float(spec.get("budget") or FUNCTION_BUDGET_S)) if CHAR["on"] else None
    if owner is not None and not all(i.get("has_self") for i in spec["inputs"]):
        try:
            with setup_phase():
                make_self, recipe, no_self = _instance_maker(owner, spec, fn_deadline)
        except GuardBlocked as exc:
            no_self = f"building a {owner.__name__} was blocked: {exc}"
    # A second pass (Task 6.8e) gets what the first left of the function's time and carries its timeouts over.
    if fn_deadline is None:
        fn_deadline = _monotonic() + min(FUNCTION_BUDGET_S, float(spec.get("budget") or FUNCTION_BUDGET_S))
    timeouts_before = int(spec.get("timeouts_before") or 0)
    input_lines: list = []
    # Per input: the seconds the call itself took and the time limit it ran under (None when it did not run). They sit
    # beside the outcomes, not in them, so outcomes stay what the comparison reads. A slowdown check (Task 6.6) re-runs
    # single inputs with "full_limit" (never the reduced limit) and "indexes" (each input's position in the first run,
    # which picks how its instance is built).
    seconds: list = []
    limits: list = []
    clock_reads: list = []  # Task 6.8d: frozen clock readings per input (None when it did not run)
    self_recipes: list = []  # characterize mode: how each input's `self` was built (None for functions)
    indexes = spec.get("indexes") or []
    for index, item in enumerate(spec["inputs"]):
        seconds.append(None)
        limits.append(None)
        clock_reads.append(None)
        input_lines.append(None)
        if CHAR["on"]:
            position = indexes[index] if index < len(indexes) else index
            has_recipe = make_self is not None and not item.get("has_self") and hasattr(make_self, "recipe")
            self_recipes.append(make_self.recipe(position) if has_recipe else None)
        if owner is not None and make_self is None and not item.get("has_self") and not item.get("harness"):
            results.append({"outcome": "setup_failed", "detail": no_self})
            continue
        # After two inputs time out, the rest get a short limit: one slow function must not use up the whole check.
        # After MAX_TIMEOUTS the rest are skipped, not run: they are almost surely as slow, and are reported as such.
        timeouts = timeouts_before + sum(1 for r in results if r.get("outcome") in ("timeout", "skipped_slow"))
        if timeouts >= MAX_TIMEOUTS or _monotonic() > fn_deadline:
            results.append({"outcome": "skipped_slow"})
            continue
        limit = CALL_TIMEOUT_S if timeouts < 2 or spec.get("full_limit") else SHORT_TIMEOUT_S
        if CHAR["on"]:
            limit = min(limit, CHAR["call_limit"])
        position = indexes[index] if index < len(indexes) else index
        if per_call is not None:
            per_call[0] = set()
        if SCATTER["seed"] is not None:
            scatter_memory(index)
        results.append(_call_once(fn, item, make_self, position, trace, limit, spec.get("scope") or ""))
        seconds[-1], limits[-1], clock_reads[-1] = LAST_CALL["seconds"], limit, LAST_CALL.get("clock_reads")
        if per_call is not None:
            input_lines[-1] = sorted(per_call[0])
    out = {"status": "ran", "results": results, "lines": sorted(hits) if span else None, "seconds": seconds, "limits": limits,
           "clock_reads": clock_reads, "env": env_snapshot()}
    if per_call is not None:
        out["input_lines"] = input_lines
    if gate:
        out["gate_lines"] = sorted(gate_hits)
    if recipe:
        out["self_recipe"] = recipe
    if getattr(make_self, "weak", False):
        out["self_weak"] = True  # Task 6.8c: the instance is a placeholder; inputs run on it count as guesses
    if CHAR["on"]:
        out["self_recipes"] = self_recipes
        out["binding"] = binding
        if no_self:
            out["no_self"] = no_self
    if spec.get("mutants"):
        out["mutation"] = _run_mutants(fn, spec, make_self, owner, results)
    return out


# ---- carving (roadmap 3c, Sprint 5 task E) ----
# The caller's inputs run on the baseline while a trace hook records the arguments of every call into an edited
# function, at the call, before the body can change them (test carving, Elbaum et al. 2009). Each recorded call is
# encoded like a harvested test input, so it replays through _build_args. A call with a value that cannot be encoded
# is skipped and counted; `self` that cannot be encoded is left out, and the replay builds an instance as usual.
CAPTURE_MAX = 40
CAPTURE_INPUTS = 100   # caller inputs run at most, per caller
_GEN_FLAGS = inspect.CO_GENERATOR | inspect.CO_COROUTINE | getattr(inspect, "CO_ASYNC_GENERATOR", 0)


def _encode_frame_call(frame, code, first: str) -> dict:
    """{"args": [...], "has_self": bool} for the call that opened frame. first: "self" (a method: its instance is kept
    when it can be encoded), "drop" (a classmethod's cls) or "" (a plain function). Raises lg_codec.Unencodable."""
    loc = frame.f_locals
    n = code.co_argcount + code.co_kwonlyargcount
    names = code.co_varnames[:n]
    args, has_self = [], False
    for i, name in enumerate(names):
        if i == 0 and first == "drop":
            continue
        kind = "pos" if i < code.co_argcount else "kw"
        if i == 0 and first == "self":
            try:
                args.append({"name": "self", "kind": "pos", "value": lg_codec.encode_input(loc[name])})
                has_self = True
            except Exception:  # noqa: BLE001 - the replay builds an instance instead
                pass
            continue
        args.append({"name": name, "kind": kind, "value": lg_codec.encode_input(loc[name])})
    if code.co_flags & inspect.CO_VARARGS:
        name = code.co_varnames[n]
        args.append({"name": name, "kind": "varargs", "value": lg_codec.encode_input(list(loc[name]))})
    if code.co_flags & inspect.CO_VARKEYWORDS:
        name = code.co_varnames[n + (1 if code.co_flags & inspect.CO_VARARGS else 0)]
        args.append({"name": name, "kind": "varkw", "value": lg_codec.encode_input(dict(loc[name]))})
    return {"args": args, "has_self": has_self}


def _capture_tracer(wanted: dict, state: dict):
    """A global trace function recording calls into the code objects in wanted ({code: (key, first, limit)}) into
    state["calls"][key] (distinct by encoded value) and counting unencodable ones in state["unstored"][key].

    Each recorded call carries "weak": whether the caller input running now (state["weak_now"]) is a guess. A call
    recorded first under a guess and later made again under a non-guess becomes non-weak, even past the limit."""
    resumed: list = []  # generator frames already recorded: a resume is not a new call

    def enter(frame, event, arg):
        hit = wanted.get(frame.f_code)
        if hit is None or event != "call":
            return None
        key, first, limit = hit
        calls = state["calls"][key]
        weak_now = bool(state.get("weak_now"))
        full = len(calls) >= limit
        if full and (weak_now or not state["weak_left"][key]):
            return None
        if frame.f_code.co_flags & _GEN_FLAGS:
            if any(f is frame for f in resumed):
                return None
            resumed.append(frame)
        try:
            item = _encode_frame_call(frame, frame.f_code, first)
        except Exception:  # noqa: BLE001 - Unencodable, or a value whose pickling fails: this call is not replayable
            state["unstored"][key] += 1  # calls, repeats included: a value that cannot be encoded cannot be compared either
            return None
        sig = json.dumps(item, sort_keys=True)
        known = state["seen"][key].get(sig)
        if known is not None:
            if known["weak"] and not weak_now:
                known["weak"] = False
                state["weak_left"][key] -= 1
        elif not full:
            item["weak"] = weak_now
            state["seen"][key][sig] = item
            state["weak_left"][key] += weak_now
            calls.append(item)
        return None
    return enter


def _capture_target(entry):
    """(code object, first-argument rule) of an edited function, or None when it has no Python code to watch."""
    fn, owner, _ = _resolve(entry["module"], entry["qualname"])
    if fn is None:
        return None
    first = "self" if owner is not None else ("drop" if inspect.ismethod(fn) else "")
    target = inspect.unwrap(getattr(fn, "__func__", fn))
    code = getattr(target, "__code__", None)
    return (code, first) if code is not None else None


def run_capture(spec, root_real) -> dict:
    """Run a caller's inputs and record the calls it makes into the edited functions in spec["capture"]
    ([{"module", "qualname", "max"}]). Returns {"status", "captured": {key: [call, ...]}, "unstored": {key: n}}.
    A caller input with "weak" set is a guess: the calls it makes are recorded with "weak": True (see _capture_tracer)."""
    keys = [f"{e['module']}:{e['qualname']}" for e in spec["capture"]]
    state = {"calls": {k: [] for k in keys}, "unstored": {k: 0 for k in keys}, "seen": {k: {} for k in keys},
             "weak_left": {k: 0 for k in keys}, "weak_now": False}
    out = {"status": "ran", "captured": state["calls"], "unstored": state["unstored"]}
    try:
        fn, owner, reason = _resolve(spec["module"], spec["qualname"])
    except BaseException as exc:  # noqa: BLE001 - nothing captured; the main runs report the import problem
        return {**out, "status": "import_error", "reason": f"{type(exc).__name__}: {exc}"}
    if fn is None:
        return {**out, "status": "uncallable", "reason": reason}
    wanted = {}
    for key, entry in zip(keys, spec["capture"]):
        try:
            found = _capture_target(entry)
        except BaseException:  # noqa: BLE001
            found = None
        if found is not None:
            wanted[found[0]] = (key, found[1], int(entry.get("max") or CAPTURE_MAX))
    if not wanted:
        return out
    freeze_references(root_real)
    if STUBS["on"]:
        lg_stubs.patch_loaded()
    make_self = None
    if owner is not None and not all(i.get("has_self") for i in spec["inputs"]):
        try:
            with setup_phase():
                make_self, _, _ = _instance_maker(owner, spec)
        except GuardBlocked:
            make_self = None
    trace = _capture_tracer(wanted, state)
    deadline = _monotonic() + min(FUNCTION_BUDGET_S, float(spec.get("budget") or FUNCTION_BUDGET_S))
    timeouts = 0
    inputs = spec["inputs"][:CAPTURE_INPUTS]
    strong_left = [False] * (len(inputs) + 1)  # strong_left[i]: some input from i on is not a guess
    for i in range(len(inputs) - 1, -1, -1):
        guess = inputs[i].get("weak") or (getattr(make_self, "weak", False) and not inputs[i].get("has_self"))
        strong_left[i] = strong_left[i + 1] or not guess
    for index, item in enumerate(inputs):
        # Full everywhere: stop, unless a non-guess input still to come could make a call recorded under a guess non-weak.
        if all(len(state["calls"][k]) >= lim and not (state["weak_left"][k] and strong_left[index]) for k, _, lim in wanted.values()):
            break
        left = deadline - _monotonic()
        if left <= 0.01 or timeouts >= 2:
            break
        if owner is not None and make_self is None and not item.get("has_self") and not item.get("harness"):
            break
        # A call made on a placeholder instance (Task 6.8c) is recorded as a guess too.
        state["weak_now"] = bool(item.get("weak")) or (getattr(make_self, "weak", False) and not item.get("has_self"))
        # One slow call must not run past the caller's share of the recording time: the limit is what is left of it.
        got = _call_once(fn, item, make_self, index, trace, min(SHORT_TIMEOUT_S if timeouts else CALL_TIMEOUT_S, left))
        timeouts += got.get("outcome") == "timeout"
    return out


def _gate_spec(spec, root_real):
    """(real path, line numbers) for spec["gate"] = {"file": path relative to the root, "ranges": [[first, last], ...]}."""
    g = spec.get("gate") or {}
    if not g.get("file") or not g.get("ranges"):
        return None
    lines = frozenset(n for first, last in g["ranges"] for n in range(int(first), int(last) + 1))
    return os.path.realpath(os.path.join(root_real or ".", g["file"])), lines


LAST_CALL = {"seconds": None, "clock_reads": None}  # how long the last _call_once call ran (the real clock: _monotonic)


def _target_code(fn):
    """The code object of the function itself (unwrapped, `__func__` for methods), or None when it has none: a
    builtin, a functools.partial, a callable instance."""
    target = getattr(fn, "__func__", fn)
    try:
        target = inspect.unwrap(target)
    except Exception:  # noqa: BLE001
        pass
    target = getattr(target, "__func__", target)
    code = getattr(target, "__code__", None) if isinstance(target, (types.FunctionType, types.MethodType)) else None
    return code if isinstance(code, types.CodeType) else None


def _binding(module: str, qualname: str):
    """How characterize calls the function: "function", "method", "static", "class" or "property"; None when the
    class dict holds something whose instance lookup differs from the class function (a cached_property, a
    partialmethod, a callable object)."""
    parts = qualname.split(".")
    obj = sys.modules[module]
    if len(parts) == 1:
        return "function"
    for part in parts[:-1]:
        obj = getattr(obj, part)
    raw = inspect.getattr_static(obj, parts[-1])
    if isinstance(raw, staticmethod):
        return "static"
    if isinstance(raw, classmethod):
        return "class"
    if isinstance(raw, property):
        return "property"
    if isinstance(raw, types.FunctionType):
        return "method"
    return None


_RAISE = dis.opmap["RAISE_VARARGS"]


def deliberate(exc) -> bool:
    """Whether the project's own code raised this with a `raise` statement: a rejection somebody wrote, unlike the
    TypeError any function gives on a value of the wrong kind. Not an assert, which compiles to the same instruction:
    it states what callers never pass, so a guessed value failing one means nothing."""
    if isinstance(exc, AssertionError):
        return False
    tb = exc.__traceback__
    while tb is not None and tb.tb_next is not None:
        tb = tb.tb_next
    if tb is None or tb.tb_lasti < 0:
        return False
    code, root = tb.tb_frame.f_code, PROJECT["root"]
    name = os.path.realpath(code.co_filename)
    return bool(root) and name.startswith(root.rstrip(os.sep) + os.sep) and "site-packages" not in name and code.co_code[tb.tb_lasti] == _RAISE


def _raise_facts(exc) -> dict:
    """Characterize mode: the exception class as module:qualname, whether that name imports back to the same class,
    its errno (OSError only), and whether a traceback frame is the target's own code (None: the target has no code)."""
    cls = type(exc)
    ref = f"{cls.__module__}:{cls.__qualname__}"
    err = getattr(exc, "errno", None) if isinstance(exc, OSError) else None
    out = {"type_ref": ref, "errno": err if isinstance(err, int) else None}
    code = CHAR.get("code")
    if code is None:
        out["entered"] = None
    else:
        tb, entered = exc.__traceback__, False
        while tb is not None:
            if tb.tb_frame.f_code is code:
                entered = True
                break
            tb = tb.tb_next
        out["entered"] = entered
    try:
        with setup_phase():
            out["type_importable"] = "<locals>" not in ref and lg_codec._load_class(ref) is cls
    except BaseException:  # noqa: BLE001
        out["type_importable"] = False
    return out


SCOPE_S = 1.0  # one evaluation of a declared change's scope


def _in_scope(scope: str, fn, pos: list, kw: dict) -> dict:
    """lg_scope.judge on the arguments this call is about to get, defaults filled in. It runs behind the same blocks as
    the call. What it blocked or recorded is forgotten: that is not the function's own doing."""
    if LAST_CALL.get("call"):
        return lg_scope.unjudged("the harness's own call() decides the arguments, so the scope could not be applied")
    try:
        got = inspect.signature(fn).bind(*pos, **kw)
        got.apply_defaults()
    except Exception as exc:  # noqa: BLE001
        return lg_scope.unjudged(f"its arguments could not be matched to the parameters ({type(exc).__name__}: {str(exc)[:120]})")
    blocks, events = len(BLOCKS), len(lg_stubs.EVENTS)
    was, _IN_CALL["active"] = _IN_CALL["active"], True
    setup_was, SETUP["on"] = SETUP["on"], False
    try:
        return _with_timeout(lambda: lg_scope.judge(scope, dict(got.arguments)), SCOPE_S)
    except CallTimeout:
        return lg_scope.unjudged("the scope did not finish within its time limit")
    finally:
        _IN_CALL["active"], SETUP["on"] = was, setup_was
        del BLOCKS[blocks:]
        del lg_stubs.EVENTS[events:]


def _call_once(fn, item, make_self, index: int, trace=None, seconds: float = CALL_TIMEOUT_S, scope: str = "") -> dict:
    """One input through fn, with a fresh seed, clock and instance. The outcome as the comparison reads it.

    While the call runs (self snapshot, the call, its value, message and state), input numbers that equal a registered
    pid are written as input-anchored tokens (lg_codec.COLLIDE); they are cleared afterwards whatever happens."""
    if CHAR["on"]:
        seconds = min(seconds, CHAR["call_limit"])
    try:
        return _call_once_inner(fn, item, make_self, index, trace, seconds, scope)
    finally:
        lg_codec.clear_collisions()


def _call_once_inner(fn, item, make_self, index: int, trace, seconds: float, scope: str = "") -> dict:
    start = len(BLOCKS)
    LAST_CALL["seconds"] = LAST_CALL["clock_reads"] = None
    for key in ("recipe", "args_canon", "call", "harness_self", "then_call"):
        LAST_CALL.pop(key, None)
    reset_determinism()
    lg_stubs.reset()
    try:
        with setup_phase():
            if CHAR["on"]:
                # R3-1: building the arguments (and self) is bounded too in characterize mode.
                pos, kw, watched = _with_timeout(lambda: _build_args(item, make_self, index), CHAR["call_limit"])
            else:
                pos, kw, watched = _build_args(item, make_self, index)
    except BaseException as exc:  # noqa: BLE001
        if CHAR["on"] and isinstance(exc, CallTimeout):
            return {"outcome": "setup_failed", "detail": "building self timed out"}
        if isinstance(exc, HarnessError):
            return _with_recipe({"outcome": "setup_failed", "detail": str(exc), "harness_error": True})
        return _with_recipe({"outcome": "setup_failed", "detail": f"{type(exc).__name__}: {exc}"})
    try:
        numbers = lg_codec.input_numbers(item)
        if item.get("harness"):
            # M2 harness arguments are built here, not encoded in item["args"]: read the numbers from the values
            # (watched holds every argument and self), so a drawn int equal to a pid is masked the same in every tree.
            numbers |= lg_codec.value_numbers([v for _, v in watched])
        lg_codec.set_collisions(numbers)
    except Exception:  # noqa: BLE001 - fail open: today's masking
        lg_codec.clear_collisions()
    # Before the call: the function may change its arguments. Beside the outcome, never compared.
    judged = _in_scope(scope, fn, pos, kw) if scope else None
    self_before = _self_before(fn, watched)
    # Sprint 7.7 (characterize, run A): did the call draw from a seeded generator or read the clock (_count_read)?
    watch = CHAR["on"] and DET["on"]
    drew = read = False
    try:
        sys.settrace(trace)
        _IN_CALL["active"] = True
        setup_was, SETUP["on"] = SETUP["on"], False  # the compared call: nothing is redirected, every write is refused
        frozen_datetime_module(True)
        try:
            began = _monotonic()
            if watch:
                draws_before, reads_before = _draw_state(), _CLOCK["call_reads"]
                profile_was = sys.getprofile()
                sys.setprofile(_clock_profile)
            try:
                via = LAST_CALL.get("call")
                then: list = [None]

                def _run():
                    got = _finish(via(fn) if via else fn(*pos, **kw))
                    then[0] = _then(got)
                    return got
                value = _with_timeout(_run, seconds)
            finally:
                if watch:
                    sys.setprofile(profile_was)
                LAST_CALL["seconds"] = round(_monotonic() - began, 4)
                if watch:
                    drew = _draw_state() != draws_before
                    read = _CLOCK["call_reads"] != reads_before
                    _FROZEN_HIGH["t"] = max(_FROZEN_HIGH["t"], _CLOCK["t"])
                    _FROZEN_HIGH["mono"] = max(_FROZEN_HIGH["mono"], _CLOCK["mono"])
        finally:
            frozen_datetime_module(False)
            SETUP["on"] = setup_was
            _IN_CALL["active"] = False
            sys.settrace(None)
        outcome = {"outcome": "return", "value": lg_codec.canon(value)}
        if then[0] is not None:
            outcome["then"] = then[0]
    except GuardBlocked as exc:
        outcome = {"outcome": "blocked", "detail": str(exc)}
    except CallTimeout:
        outcome = {"outcome": "timeout"}
        if DET["on"] and _CLOCK["reads"] >= CLOCK_LOOP_READS:
            outcome["clock_loop"] = _CLOCK["reads"]
    except BaseException as exc:  # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            outcome = {"outcome": "exit", "detail": type(exc).__name__}
        else:
            outcome = {"outcome": "raise", "type": type(exc).__name__, "message": lg_codec._scrub(str(exc))[:500]}
            if deliberate(exc):
                outcome["deliberate"] = True
            if CHAR["on"]:
                outcome.update(_raise_facts(exc))
    if watch:
        outcome["draws"], outcome["clock"] = drew, read
    _note_threads()
    # Beside the outcome, not in it (like the seconds): lets diff.py hedge a difference that is only a clock shift.
    LAST_CALL["clock_reads"] = _CLOCK["reads"] if DET["on"] else None
    if outcome["outcome"] in ("return", "raise"):
        state = _state_after(watched, self_before)
        if state:
            outcome["state"] = state
        if lg_stubs.EVENTS:
            outcome["io"] = list(lg_stubs.EVENTS)
    if len(BLOCKS) > start:
        outcome["blocked_kinds"] = sorted(set(BLOCKS[start:]))
    if judged is not None:
        outcome["scope"] = judged
    return _with_recipe(outcome)


def _with_recipe(outcome: dict) -> dict:
    """M2: a harness item's draw log and its canonical arguments beside the outcome. Never
    compared (diff._comparable reads only the outcome, value, raise, state and io)."""
    if "recipe" in LAST_CALL:
        outcome["recipe"] = LAST_CALL["recipe"]
    if "args_canon" in LAST_CALL:
        outcome["args_canon"] = LAST_CALL["args_canon"]
    if LAST_CALL.get("harness_self"):
        outcome["harness_self"] = True
    return outcome


MUTANT_CALL_S = 0.5      # a planted bug often loops forever; such a mutant counts as caught once it times out
MUTANT_BUDGET_S = 10.0   # all mutants of one function together


def _same(a: dict, b: dict) -> bool:
    keys = ("outcome", "value", "type", "message", "state", "io", "then")
    return all(a.get(k) == b.get(k) for k in keys)


def _compile_variant(fn, source: str, name: str):
    """The function compiled again from source in the namespace of the module that defines fn."""
    target = getattr(fn, "__func__", fn)
    namespace = dict(getattr(target, "__globals__", {}))
    exec(compile(source, getattr(target, "__code__", None) and target.__code__.co_filename or "<mutant>", "exec"), namespace)  # noqa: S102
    new = namespace[name]
    if inspect.ismethod(fn):  # a classmethod resolved as owner.name (bound to the class): keep that binding
        return types.MethodType(new, fn.__self__)
    return new


def _run_mutants(fn, spec, make_self, owner, results) -> dict:
    """{"applicable", "total", "killed", "survived": [change, ...]} for the planted bugs in spec["mutants"].

    Only inputs whose real outcome compares (a return or a raise) are used. A mutant is caught as soon as one input
    gives a different outcome, or the mutant runs out of time."""
    plan = spec["mutants"]
    if plan.get("matrix"):
        return _mutant_matrix(fn, spec, make_self, owner, results, plan)
    usable = [(i, item, r) for i, (item, r) in enumerate(zip(spec["inputs"], results)) if r.get("outcome") in ("return", "raise")]
    if not usable:
        return {"applicable": False, "reason": "no input ran to completion"}
    if owner is not None and make_self is None:
        return {"applicable": False, "reason": "no instance"}
    try:
        identity = _compile_variant(fn, plan["identity"], plan["name"])
    except BaseException as exc:  # noqa: BLE001
        return {"applicable": False, "reason": f"the function cannot be recompiled on its own ({type(exc).__name__})"}
    for i, item, real in usable:
        if not _same(_call_once(identity, item, make_self, i), real):
            return {"applicable": False, "reason": "the function behaves differently when recompiled on its own"}
    deadline = _monotonic() + MUTANT_BUDGET_S
    killed, survived, total = 0, [], 0
    for m in plan["mutants"]:
        if _monotonic() > deadline:
            break
        total += 1
        try:
            mutant = _compile_variant(fn, m["source"], plan["name"])
        except BaseException:  # noqa: BLE001 - a mutant that does not compile is not a bug the inputs had to catch
            total -= 1
            continue
        caught = False
        for i, item, real in usable:
            got = _call_once(mutant, item, make_self, i, None, MUTANT_CALL_S)
            if got["outcome"] == "timeout" or not _same(got, real):
                caught = True
                break
            if _monotonic() > deadline:
                break
        if caught:
            killed += 1
        else:
            survived.append(m["change"])
    return {"applicable": total > 0, "total": total, "killed": killed, "survived": survived[:5]}


def _mutant_matrix(fn, spec, make_self, owner, results, plan) -> dict:
    """Sprint 7.7 (characterize): every candidate input against every planted bug. Each input runs at its run-A
    position (spec["indexes"]), so `self` is built as it was there. Returns {"applicable", "matrix", "total",
    "changes": [change per mutant], "kills": [[input k, ...] per mutant], "timeouts": [[input k, ...] per mutant]}.
    Within plan["budget"] seconds; a mutant whose row the budget cut short is left out."""
    indexes = spec.get("indexes") or []
    usable = [(k, item, r) for k, (item, r) in enumerate(zip(spec["inputs"], results)) if r.get("outcome") in ("return", "raise")]
    if not usable:
        return {"applicable": False, "reason": "no input ran to completion"}
    if owner is not None and make_self is None:
        return {"applicable": False, "reason": "no instance"}
    try:
        identity = _compile_variant(fn, plan["identity"], plan["name"])
    except BaseException as exc:  # noqa: BLE001
        return {"applicable": False, "reason": f"the function cannot be recompiled on its own ({type(exc).__name__})"}

    def position(k):
        return indexes[k] if k < len(indexes) else k
    for k, item, real in usable:
        if not _same(_call_once(identity, item, make_self, position(k)), real):
            return {"applicable": False, "reason": "the function behaves differently when recompiled on its own"}
    deadline = _monotonic() + float(plan.get("budget") or MUTANT_BUDGET_S)
    call_s = float(plan.get("call_s") or MUTANT_CALL_S)
    kills, timeouts, changes = [], [], []
    for m in plan["mutants"]:
        if _monotonic() > deadline:
            break
        try:
            mutant = _compile_variant(fn, m["source"], plan["name"])
        except BaseException:  # noqa: BLE001
            continue
        killed, slow, complete = [], [], True
        for k, item, real in usable:
            if _monotonic() > deadline:
                complete = False
                break
            got = _call_once(mutant, item, make_self, position(k), None, call_s)
            if got["outcome"] == "timeout":
                slow.append(k)
            elif not _same(got, real):
                killed.append(k)
        if not complete:
            break
        kills.append(killed)
        timeouts.append(slow)
        changes.append(m["change"])
    return {"applicable": bool(changes), "matrix": True, "total": len(changes), "changes": changes, "kills": kills,
            "timeouts": timeouts}


def setup_django(request) -> str | None:
    django_settings = request.get("django_settings")
    if not django_settings:
        return None
    try:
        os.environ["DJANGO_SETTINGS_MODULE"] = django_settings
        with setup_phase():
            import django
            django.setup()
    except BaseException as exc:  # noqa: BLE001
        return f"{django_settings}: {type(exc).__name__}: {exc}"[:400]
    # Sprint 7.5: every Django process refuses database connections (D2) and seeds Django's own randomness (D7).
    try:
        with setup_phase():
            block_django_db()
            django_determinism()
    except BaseException:  # noqa: BLE001 - the patches fail open; the blocks below them still stand
        pass
    return None


def prepare(request, with_django: bool = True) -> tuple[str, str | None]:
    """Blocks, determinism, import path and working folder for one tree. Returns (root_real, Django setup error)."""
    GUARD_WRITES["allowed"] = True
    # Before the blocks go in: on Python 3.9 finding the temp folder writes a probe file through open().
    SCRATCH["temp"] = os.path.realpath(tempfile.gettempdir()) + os.sep
    use_scratch(request.get("scratch"))
    GUARD_WRITES["allowed"] = False
    install_blocks()
    if request.get("io", "stub") == "stub":
        STUBS["on"] = True
        lg_stubs.install()
        lg_codec.FAKES.update({"db": lg_stubs.FakeConnection, "cursor": lg_stubs.FakeCursor})
    if request.get("deterministic", True):
        install_determinism()
    if HERE in sys.path:
        sys.path.remove(HERE)
    if sys.path and sys.path[0] in ("", HERE):
        sys.path.pop(0)
    root = request["root"]
    add_paths(request)
    root_real = os.path.realpath(root) + os.sep
    PROJECT["root"] = root_real
    SCRATCH["protect"] = [root_real] + [os.path.realpath(p) + os.sep for p in request.get("protect") or []]
    PROJECT["trees"] = [root, *(request.get("protect") or [])]
    use_cwd(request.get("cwd") or root, request.get("cwd_root"))
    return root_real, (setup_django(request) if with_django else None)


def use_cwd(path: str, folder_root: str | None = None) -> None:
    """Make path the working folder (Task 7.4: a throwaway folder per tree per check, or the tree itself) and protect
    it like the tree: writes there during a call are refused, cache-like writes during setup are redirected. The
    entry has the realpath + os.sep form _is_scratch compares against, so cold and warm refuse the same writes.
    folder_root: the whole throwaway folder when path is a configured sub-folder of it (`behavioral_diff.cwd`), so
    `../x.txt` is refused as it was when the cwd was inside the tree."""
    os.chdir(path)
    for p in (path, folder_root):
        if not p:
            continue
        real = os.path.realpath(p) + os.sep
        if real not in SCRATCH["protect"]:
            SCRATCH["protect"].append(real)
    map_folder(folder_root or path)
    # The same trees in every run of a check; the trees come first when the cwd is one of them (cwd_mode off).
    lg_codec.set_folders(PROJECT["trees"], [folder_root or path], SCRATCH["temp"])


# ---- Fix F2 (2026-12-03): imports never come from the throwaway working folder ----
# The working folder (Sprint 7.4) is a clone or copy of the tree. Code that puts the cwd on sys.path at import
# (Celery's DjangoFixup runs `sys.path.insert(0, os.getcwd())`; manage.py-style bootstraps add '' or '.') made every
# project module imported after it load from the folder, so the tree check said "wrong tree" and line tracing, keyed
# on tree paths, saw nothing. _TreeFinder replaces PathFinder in sys.meta_path: a module found inside the folder is
# looked up again with every search entry inside the folder mapped to the same place in the tree. sys.path itself is
# left as the project made it. A subclass, so importlib.metadata's find_distributions keeps working.
FOLDER_MAP = {"folder": "", "tree": ""}


def _in_folder(p) -> bool:
    return bool(FOLDER_MAP["folder"]) and (os.path.realpath(p or os.getcwd()) + os.sep).startswith(FOLDER_MAP["folder"])


def _to_tree(p):
    """The tree path for a search entry inside the folder ('' and '.' are the cwd), else the entry unchanged."""
    if not isinstance(p, str) or not _in_folder(p):
        return p
    real = os.path.realpath(p or os.getcwd()) + os.sep
    return (FOLDER_MAP["tree"] + real[len(FOLDER_MAP["folder"]):]).rstrip(os.sep) or os.sep


class _TreeFinder(importlib.machinery.PathFinder):
    @classmethod
    def find_spec(cls, fullname, path=None, target=None):
        spec = importlib.machinery.PathFinder.find_spec(fullname, path, target)
        if spec is None or not FOLDER_MAP["folder"]:
            return spec
        where = [spec.origin] if spec.origin and spec.has_location else list(spec.submodule_search_locations or [])
        if not any(isinstance(w, str) and _in_folder(w) for w in where):
            return spec
        mapped = [_to_tree(p) for p in (sys.path if path is None else path)]
        again = importlib.machinery.PathFinder.find_spec(fullname, mapped, target)
        return again if again is not None else spec


def _path_entry_note(modfile: str) -> str:
    """Fix F2b: which sys.path entry a module outside the tree came from, for the wrong-tree reason."""
    if _in_folder(modfile):
        return " (inside the throwaway working folder, put on sys.path at import; the tree has no such file)"
    best = ""
    for p in sys.path:
        real = os.path.realpath(p or os.getcwd()) + os.sep if isinstance(p, str) else ""
        if real and modfile.startswith(real) and len(real) > len(best):
            best = real
    return f" through the sys.path entry {best.rstrip(os.sep)}" if best else ""


def map_folder(folder) -> None:
    """Map imports from `folder` (the throwaway working folder, or its root with a configured sub-folder) to the tree
    in PROJECT["root"]. Nothing is mapped when the folder is the tree or inside it (cwd_mode off)."""
    tree = PROJECT.get("root") or ""
    real = os.path.realpath(folder) + os.sep if folder else ""
    if not tree or not real or real.startswith(tree) or tree.startswith(real):
        FOLDER_MAP.update(folder="", tree="")
        return
    FOLDER_MAP.update(folder=real, tree=tree)
    for i, finder in enumerate(sys.meta_path):
        if finder is importlib.machinery.PathFinder:
            sys.meta_path[i] = _TreeFinder
            importlib.invalidate_caches()
            break


def add_paths(request) -> None:
    for extra in reversed(request.get("sys_path") or []):
        if extra not in sys.path:
            sys.path.insert(0, extra)


def execute(request, root_real: str, setup_error: str | None) -> dict:
    """Run every requested function. Output of the target code goes nowhere."""
    out = {}
    CHAR["on"] = bool(request.get("characterize"))
    CHAR["call_limit"] = float(request.get("call_limit") or CALL_TIMEOUT_S)
    if CHAR["on"] and DET["on"]:
        install_clock_counting()
    sys.stdout = open(os.devnull, "w")  # noqa: SIM115 - devnull is allowed by the guard
    if setup_error:
        # Code that does not need the framework can still be run. Code that does will fail to import below,
        # and the runner adds this as the cause.
        out["__setup_error__"] = setup_error
    for spec in request["functions"]:
        key = f"{spec['module']}:{spec['qualname']}"
        try:
            out[key] = run_capture(spec, root_real) if spec.get("capture") else run_function(spec, root_real)
        except BaseException as exc:  # noqa: BLE001
            out[key] = {"status": "worker_error", "reason": "".join(traceback.format_exception_only(type(exc), exc)).strip()}
    return out


def write_result(out: dict, result_path: str) -> None:
    GUARD_WRITES["allowed"] = True
    with open(result_path, "w") as fh:
        json.dump(out, fh, sort_keys=True)


def main(request_path, result_path):
    with open(request_path) as fh:
        request = json.load(fh)
    if "own_malloc" in request:  # set for this interpreter alone: the project and its child processes never see it
        os.environ.pop("PYTHONMALLOC", None)
        if request["own_malloc"] is not None:
            os.environ["PYTHONMALLOC"] = request["own_malloc"]
    SCATTER["seed"] = request.get("scatter")
    try:
        root_real, setup_error = prepare(request)
        write_result(execute(request, root_real, setup_error), result_path)
    finally:
        drop_scratch()


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
    sys.stdout.flush()
    os._exit(0)
