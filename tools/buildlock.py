"""Shared lock for the tools that write into the BO3 install (build.py, make_testmap.py, compile_map.py).

They read each other's output (make_testmap bundles mods/<MOD_NAME>, the usermap link reads the mod's sound
aliases), so only one may run at a time. Usage:

    with buildlock.hold("build.py"):
        ...

The lock is build/.lock (pid, command, start time). A lock older than an hour whose process is gone is stale and
is taken over with a warning; otherwise the second tool stops and says who holds the lock.
"""
from __future__ import annotations

import contextlib
import json
import os
import sys
import time
from pathlib import Path

LOCK = Path(__file__).resolve().parent.parent / "build" / ".lock"
STALE_S = 3600


def _alive(pid: int) -> bool:
    if sys.platform == "win32":
        import ctypes
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(h)
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


@contextlib.contextmanager
def hold(tool: str):
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    if LOCK.exists():
        try:
            info = json.loads(LOCK.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            info = {}
        age = time.time() - float(info.get("time", 0))
        pid = int(info.get("pid", 0))
        if age < STALE_S or (pid and _alive(pid)):
            started = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(info.get("time", 0))))
            raise SystemExit(f"{tool}: another build tool is running (build/.lock): pid {pid}, "
                             f"'{info.get('command', '?')}', started {started}. Wait for it to finish; "
                             f"if it crashed, delete build/.lock.")
        print(f"warning: stale build/.lock from pid {pid} ({info.get('command', '?')}), taking it over")
    LOCK.write_text(json.dumps({"pid": os.getpid(), "command": " ".join([tool] + sys.argv[1:]),
                                "time": time.time()}), encoding="utf-8")
    try:
        yield
    finally:
        try:
            if json.loads(LOCK.read_text(encoding="utf-8")).get("pid") == os.getpid():
                LOCK.unlink()
        except (OSError, json.JSONDecodeError):
            pass
