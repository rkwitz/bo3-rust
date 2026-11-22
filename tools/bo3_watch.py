"""Automatic in-game log for the retail Steam BO3: no key presses, nothing for the player to send.

    python tools/bo3_watch.py              # leave running; start BO3 from Steam as usual, play, quit
    python tools/bo3_watch.py --memory     # also read our log lines and engine errors out of the game's memory

Why: the Steam build writes no console log (logfile, condump and the debug-output channel all give nothing).

Default mode (screen): while blackops3.exe has a window, it captures that window every --interval seconds
and saves a copy whenever the mod's F8 panel area (top-left) or the overlay area (top-centre) changes, into
build/logs/watch/<session>/. Each saved picture gets a line in build/logs/watch/<session>/index.txt. It
doesn't touch the game process; it only copies what is on screen, like OBS. Use borderless/windowed
fullscreen: exclusive fullscreen can capture as black.

--memory (opt in): it also opens the game process read-only (PROCESS_VM_READ) and scans its heap for text:
our "bo3-rust:" lines, "****" script-error banners, and engine ERROR/WARNING lines. New strings go to
build/logs/watch/<session>/game_log.txt as they appear. It never writes to the game or injects anything,
but this is how external tools read a game, so only use it offline (mods/devmap), never on online servers.

build/logs/watch/latest.txt names the newest session folder. Stop with Ctrl+C.
"""
from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wt
import hashlib
import re
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "build" / "logs" / "watch"
EXE = "blackops3.exe"

user32 = ctypes.WinDLL("user32", use_last_error=True)
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.OpenProcess.restype = wt.HANDLE
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)  # real pixel coordinates on scaled displays
except Exception:
    user32.SetProcessDPIAware()


def find_pid() -> int | None:
    r = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {EXE}", "/FO", "CSV", "/NH"],
                       capture_output=True, text=True, creationflags=0x08000000)
    for line in r.stdout.splitlines():
        parts = [p.strip('"') for p in line.split('","')]
        if len(parts) > 1 and parts[0].lower() == EXE:
            return int(parts[1])
    return None


def main_window(pid: int):
    found = []
    PROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    def cb(hwnd, _):
        p = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
        if p.value == pid and user32.IsWindowVisible(hwnd):
            r = wt.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(r))
            area = (r.right - r.left) * (r.bottom - r.top)
            if area > 200 * 200:
                found.append((area, hwnd, (r.left, r.top, r.right, r.bottom)))
        return True

    user32.EnumWindows(PROC(cb), 0)
    if not found:
        return None
    _, hwnd, rect = max(found)
    # The capture copies that screen rectangle, so only take it while the game window is in front and not
    # minimised: otherwise it would pick up whatever other app is on top (alt-tab, Discord, the desktop).
    fg = user32.GetForegroundWindow()
    fg_pid = wt.DWORD()
    user32.GetWindowThreadProcessId(fg, ctypes.byref(fg_pid))
    if fg_pid.value != pid or user32.IsIconic(hwnd):
        return None
    return rect


class Screen:
    """Saves a capture whenever the panel (top-left) or overlay (top-centre) region changes."""

    def __init__(self, folder: Path, keep: int):
        from PIL import ImageGrab  # Pillow is already a build requirement
        self.grab = ImageGrab.grab
        self.folder, self.keep, self.last, self.saved = folder, keep, None, []
        self.index = (folder / "index.txt").open("a", encoding="utf-8")

    def tick(self, rect) -> None:
        img = self.grab(bbox=rect, all_screens=True)
        w, h = img.size
        panel = img.crop((0, 0, int(w * 0.45), int(h * 0.40)))
        overlay = img.crop((int(w * 0.25), 0, int(w * 0.75), int(h * 0.20)))
        # signature from the near-white pixels only (the HUD text), so the moving game scene behind it doesn't count
        def text_mask(region, size):
            return region.convert("L").point(lambda v: 255 if v > 215 else 0).resize(size).point(
                lambda v: 255 if v > 40 else 0).tobytes()
        sig = hashlib.md5(text_mask(panel, (160, 96)) + text_mask(overlay, (160, 48))).hexdigest()
        if sig == self.last:
            return
        self.last = sig
        name = time.strftime("%H%M%S") + ".jpg"
        if w > 1600:
            img = img.resize((1600, int(h * 1600 / w)))
        img.save(self.folder / name, quality=85)
        self.index.write(f"{time.strftime('%H:%M:%S')} {name}\n")
        self.index.flush()
        self.saved.append(self.folder / name)
        while len(self.saved) > self.keep:
            try:
                self.saved.pop(0).unlink()
            except OSError:
                pass


# arrows/nails in flight: a burst of centre crops right after the shot's log line (apply_arrowvis19.py)
SHOT = re.compile(r"arrow \d+: rust_(crossbow|nailgun)")
BURST_SHOTS, BURST_FRAMES, BURST_DT = 8, 24, 0.08


SPRINT_BURSTS = 4  # SPRINTBURST: bursts on the sprint key per session


def sprint_vk() -> int:
    """SPRINTBURST: the virtual-key code of BO3's sprint bind (players/bindings_0.cfg "+breath_sprint"), else Shift."""
    names = {"SHIFT": 0x10, "CTRL": 0x11, "ALT": 0x12, "SPACE": 0x20, "TAB": 0x09, "CAPSLOCK": 0x14,
             "MOUSE4": 0x05, "MOUSE5": 0x06}
    try:
        import doctor
        bo3 = doctor.find_game(doctor.load_env(), "BO3_DIR", "Call of Duty Black Ops III", "BlackOps3.exe")
        for line in (bo3 / "players" / "bindings_0.cfg").read_text(errors="replace").splitlines():
            m = re.match(r'\s*bind\s+(\S+)\s+"\+breath_sprint"', line, re.I)
            if m:
                k = m.group(1).upper()
                if k in names:
                    return names[k]
                if len(k) == 1 and k.isalnum():
                    return ord(k)
    except Exception:
        pass
    return 0x10


def burst(screen, rect, tag: str, full: bool = False) -> None:
    shots = []
    for i in range(BURST_FRAMES):  # grab first, encode after, so the 80 ms spacing holds
        t0 = time.time()
        img = screen.grab(bbox=rect, all_screens=True)
        w, h = img.size
        shots.append(img if full else img.crop((int(w * 0.2), int(h * 0.2), int(w * 0.8), int(h * 0.8))))
        time.sleep(max(0.0, BURST_DT - (time.time() - t0)))
    for i, img in enumerate(shots):
        img.save(screen.folder / f"burst_{tag}_{i:02d}.jpg", quality=90)


class ClickBurst:
    """Starts a burst on the left mouse button press (the shot), once a crossbow/nailgun line has been seen."""

    def __init__(self, screen, pid: int):
        import threading
        self.screen, self.pid, self.armed, self.count, self.stop = screen, pid, False, 0, False
        self.sprint_count, self.sprint_key = 0, sprint_vk()  # SPRINTBURST
        threading.Thread(target=self.run, daemon=True).start()

    def run(self) -> None:
        was = was_s = False
        while not self.stop and (self.count < BURST_SHOTS or self.sprint_count < SPRINT_BURSTS):
            # SPRINTBURST: the sprint key, armed from the start, full-frame burst
            sd = bool(user32.GetAsyncKeyState(self.sprint_key) & 0x8000)
            if sd and not was_s and self.sprint_count < SPRINT_BURSTS:
                hwnd = user32.GetForegroundWindow()
                pid = wt.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                r = main_window(self.pid) if pid.value == self.pid else None
                if r:
                    self.sprint_count += 1
                    try:
                        burst(self.screen, r, time.strftime("%H%M%S") + f"_sprint{self.sprint_count}", full=True)
                    except Exception:
                        pass
            was_s = sd
            down = bool(user32.GetAsyncKeyState(0x01) & 0x8000)  # VK_LBUTTON
            if down and not was and self.armed and self.count < BURST_SHOTS:
                hwnd = user32.GetForegroundWindow()
                pid = wt.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                r = main_window(self.pid) if pid.value == self.pid else None
                if r:
                    self.count += 1
                    try:
                        burst(self.screen, r, time.strftime("%H%M%S") + f"_{self.count}")
                    except Exception:
                        pass
            was = down
            time.sleep(0.015)


class MBI(ctypes.Structure):
    _fields_ = [("BaseAddress", ctypes.c_void_p), ("AllocationBase", ctypes.c_void_p),
                ("AllocationProtect", wt.DWORD), ("PartitionId", wt.WORD), ("RegionSize", ctypes.c_size_t),
                ("State", wt.DWORD), ("Protect", wt.DWORD), ("Type", wt.DWORD)]


READABLE = {0x02, 0x04, 0x08, 0x20, 0x40, 0x80}
KEYS = re.compile(rb"\[ *\d+\]\[ *\w*\] |bo3-rust:|\*\*\*\* |ERROR|WARNING|[Ss]cript error|Could not|Couldn't|Unable to|[Ff]ailed to"
                  rb"|T\d+ \w+\.gsc:\d+ \w")  # last pattern = trace_gsc.py crumbs ("T<ms> file:line function")
CONSOLE = re.compile(r"\[ *\d+\]\[ *\w*\] ")
ERRORS = re.compile(r"\*\*\*\* |ERROR|Error|[Ee]rror:|[Ss]cript error|Call stack|not a field|undefined|T\d+ \w+\.gsc:\d+ \w")
PRINTABLE = set(range(0x20, 0x7F))
COLOR = re.compile(r"\^[0-9]")


class Memory:
    """Read-only heap scan for log text. Full scan every --full seconds; regions that held our lines every tick."""

    def __init__(self, pid: int, log: Path, full: float):
        self.h = k32.OpenProcess(0x0400 | 0x0010, False, pid)  # QUERY_INFORMATION | VM_READ
        if not self.h:
            raise OSError(f"OpenProcess failed ({ctypes.get_last_error()})")
        self.seen: set[str] = set()
        self.hot: dict[int, int] = {}
        self.full, self.next_full = full, 0.0
        self.log = log.open("a", encoding="utf-8")
        self.errors = (log.parent / "errors.txt").open("a", encoding="utf-8")  # just the error lines

    def regions(self):
        addr, mbi = 0, MBI()
        while k32.VirtualQueryEx(self.h, ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi)):
            base, size = mbi.BaseAddress or 0, mbi.RegionSize
            if (mbi.State == 0x1000 and (mbi.Protect & 0xFF) in READABLE
                    and (mbi.Type == 0x20000 or (mbi.Type in (0x40000, 0x1000000) and (mbi.Protect & 0xFF) in (0x04, 0x08, 0x40, 0x80)))
                    and not mbi.Protect & 0x100 and size <= 512 << 20):
                yield base, size
            addr = base + size
            if addr >= 0x7FFFFFFFFFFF:
                break

    def read(self, base: int, size: int) -> bytes:
        buf = ctypes.create_string_buffer(size)
        n = ctypes.c_size_t()
        k32.ReadProcessMemory(self.h, ctypes.c_void_p(base), buf, size, ctypes.byref(n))
        return buf.raw[:n.value]

    def scan(self, base: int, size: int) -> list[tuple[int, str]]:
        out, step = [], 16 << 20
        for off in range(0, size, step):
            data = self.read(base + off, min(step + 1024, size - off))
            for m in KEYS.finditer(data):
                a = m.start()
                while a > 0 and data[a - 1] in PRINTABLE and m.start() - a < 300:
                    a -= 1
                b = m.end()
                while b < len(data) and data[b] in PRINTABLE and b - m.end() < 400:
                    b += 1
                s = COLOR.sub("", data[a:b].decode("ascii", "replace")).strip()
                ours = "bo3-rust:" in s or bool(CONSOLE.search(s))  # keep re-reading the console buffer
                if len(s) >= 8 and (ours or " " in s) and sum(ch.isalpha() for ch in s) * 3 >= len(s):
                    out.append((base + off + a, s))
                    if ours:
                        self.hot[base] = size
        return out

    def tick(self) -> None:
        now = time.time()
        if now >= self.next_full:
            self.next_full = now + self.full
            todo = list(self.regions())
        else:
            todo = list(self.hot.items())
        found = []
        for base, size in todo:
            found += self.scan(base, size)
        stamp = time.strftime("%H:%M:%S")
        self._new = set()
        for _, s in sorted(found):  # address order roughly follows the console buffer's order
            if s not in self.seen:
                self.seen.add(s)
                self._new.add(s)
                self.log.write(f"{stamp} {s}\n")
                if ERRORS.search(s):
                    self.errors.write(f"{stamp} {s}\n")
        self.log.flush()
        self.errors.flush()
        return sorted(self._new)  # strings first logged by this tick

    def close(self) -> None:
        k32.CloseHandle(self.h)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--memory", action="store_true", help="also read log text from game memory (offline only)")
    ap.add_argument("--interval", type=float, default=2.0, help="seconds between screen captures")
    ap.add_argument("--mem-interval", type=float, default=0.5,
                    help="seconds between re-reads of the console buffer (a crash loses at most this much)")
    ap.add_argument("--full", type=float, default=10.0, help="seconds between full memory scans")
    ap.add_argument("--keep", type=int, default=2000, help="screen captures kept per session")
    a = ap.parse_args()
    k32.SetPriorityClass(k32.GetCurrentProcess(), 0x4000)  # BELOW_NORMAL: never compete with the game
    OUT.mkdir(parents=True, exist_ok=True)
    print(f"waiting for {EXE} ... (Ctrl+C to stop)")
    while True:
        pid = find_pid()
        if not pid:
            time.sleep(3)
            continue
        folder = OUT / time.strftime("%Y%m%d_%H%M%S")
        folder.mkdir(parents=True)
        (OUT / "latest.txt").write_text(str(folder), encoding="utf-8")
        print(f"{EXE} pid {pid}: logging to {folder}")
        screen = Screen(folder, a.keep)
        mem = None
        last_mem = last_shot = 0.0
        clicks = ClickBurst(screen, pid)
        while find_pid() == pid:
            rect = main_window(pid) if time.time() - last_shot >= a.interval else None
            if rect:
                last_shot = time.time()
                try:
                    screen.tick(rect)
                except Exception as e:  # e.g. the window is minimised or mid-resize
                    screen.index.write(f"{time.strftime('%H:%M:%S')} capture failed: {e}\n")
            if a.memory and time.time() - last_mem >= a.mem_interval:
                last_mem = time.time()
                try:
                    mem = mem or Memory(pid, folder / "game_log.txt", a.full)
                    new = mem.tick() or []
                    if any(SHOT.search(s) for s in new):
                        clicks.armed = True  # crossbow/nailgun in use: photograph the next shots
                except OSError as e:
                    print(f"memory: {e}")
                    screen.index.write(f"{time.strftime('%H:%M:%S')} memory: {e}\n")
                    screen.index.flush()
            time.sleep(min(a.interval, a.mem_interval) if a.memory else a.interval)
        clicks.stop = True
        if mem:
            mem.close()
        screen.index.write(f"{time.strftime('%H:%M:%S')} game closed\n")
        screen.index.close()
        print(f"{EXE} closed; {folder}")


if __name__ == "__main__":
    main()
