"""Capture Black Ops III's console output while you play, into build/logs/bo3_console_<date>.txt.

    python tools/bo3_console.py          # leave this running, then start BO3 from Steam as usual
    python tools/bo3_console.py --all    # also keep debug output from every other program (for testing)

Why: the retail Steam build ignores `logfile`, so it never writes a console log. The game still sends its
console text to Windows' debug-output channel (OutputDebugString), the same one DebugView shows. This
listens on that channel. It is passive: it doesn't open, attach to, inject into or change the game process,
and it touches nothing in the BO3 folder. Only one listener can run at a time, so close DebugView first.

The mod's scripts write their own lines with a "bo3-rust:" prefix, so you'll see our status next to the
engine's own messages (script errors, missing assets, sound bank problems).
Stop with Ctrl+C, or just leave it: every line is written to the file immediately.
"""
from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wt
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.CreateEventW.restype = wt.HANDLE
k32.CreateFileMappingW.restype = wt.HANDLE
k32.MapViewOfFile.restype = ctypes.c_void_p
k32.OpenProcess.restype = wt.HANDLE
WAIT_OBJECT_0, PAGE_READWRITE, FILE_MAP_READ = 0, 0x04, 0x0004
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def process_name(pid: int, cache: dict) -> str:
    if pid in cache:
        return cache[pid]
    name = "?"
    h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if h:
        buf = ctypes.create_unicode_buffer(1024)
        size = wt.DWORD(1024)
        if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            name = Path(buf.value).name.lower()
        k32.CloseHandle(h)
    cache[pid] = name
    return name


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--all", action="store_true", help="keep output from every program, not just BlackOps3.exe")
    ap.add_argument("--out", help="log file (default build/logs/bo3_console_<date>.txt)")
    a = ap.parse_args()

    ready = k32.CreateEventW(None, False, False, "DBWIN_BUFFER_READY")
    data = k32.CreateEventW(None, False, False, "DBWIN_DATA_READY")
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS on the last call: another listener may be running
        print("note: another debug listener (DebugView?) may already be running; close it if nothing shows up", flush=True)
    mapping = k32.CreateFileMappingW(wt.HANDLE(-1), None, PAGE_READWRITE, 0, 4096, "DBWIN_BUFFER")
    if not (ready and data and mapping):
        sys.exit(f"couldn't open the debug-output channel (error {ctypes.get_last_error()})")
    view = k32.MapViewOfFile(mapping, FILE_MAP_READ, 0, 0, 4096)

    out = Path(a.out) if a.out else ROOT / "build" / "logs" / time.strftime("bo3_console_%Y%m%d_%H%M%S.txt")
    out.parent.mkdir(parents=True, exist_ok=True)
    names: dict = {}
    seen_game = False
    print(f"listening; writing {out}\nstart Black Ops III now. Ctrl+C to stop.", flush=True)
    with out.open("a", encoding="utf-8") as f:
        f.write(f"# bo3_console.py started {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
        f.flush()
        try:
            while True:
                k32.SetEvent(ready)
                if k32.WaitForSingleObject(data, 500) != WAIT_OBJECT_0:
                    continue
                pid = ctypes.c_uint32.from_address(view).value
                raw = ctypes.string_at(view + 4)
                text = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                name = process_name(pid, names)
                if not a.all and name != "blackops3.exe":
                    continue
                if not seen_game and name == "blackops3.exe":
                    seen_game = True
                    print(f"BlackOps3.exe (pid {pid}) is talking; logging", flush=True)
                stamp = time.strftime("%H:%M:%S")
                line = f"{stamp} {text}" if not a.all else f"{stamp} [{name}:{pid}] {text}"
                f.write(line + "\n")
                f.flush()
                if "bo3-rust" in text.lower() or "error" in text.lower():
                    print(line[:200], flush=True)
        except KeyboardInterrupt:
            pass
    print(f"stopped; log at {out}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
