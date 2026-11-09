"""Copy Ryan's newest Black Ops III Steam screenshots (F12 in game) into build/logs/screens/.

Retail BO3 writes no console log (logfile, condump and the debug-output channel all give nothing), so the
mod's F8 panel is the log. Press F12 in game with the panel open, and Steam saves a screenshot. This script
finds the screenshots for BO3 (app 311210) under every Steam user, copies the ones newer than --since
(default: the last 2 hours) into build/logs/screens/, and prints their paths, so an agent can read them.

Usage: python tools/grab_screens.py [--since-min 120] [--steam "C:/Program Files (x86)/Steam"]
"""
from __future__ import annotations

import argparse
import shutil
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BO3_APP = "311210"


def steam_dir(arg: str | None) -> Path:
    if arg:
        return Path(arg)
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
            return Path(winreg.QueryValueEx(k, "SteamPath")[0])
    except Exception:
        return Path(r"C:\Program Files (x86)\Steam")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--since-min", type=float, default=120)
    ap.add_argument("--steam")
    a = ap.parse_args()
    steam = steam_dir(a.steam)
    cutoff = time.time() - a.since_min * 60
    out = ROOT / "build" / "logs" / "screens"
    out.mkdir(parents=True, exist_ok=True)
    found = []
    for shots in (steam / "userdata").glob(f"*/760/remote/{BO3_APP}/screenshots"):
        for p in shots.glob("*.jpg"):
            if p.stat().st_mtime >= cutoff:
                found.append(p)
    if not found:
        print(f"no BO3 screenshots newer than {a.since_min:g} min under {steam / 'userdata'}")
        return
    for p in sorted(found, key=lambda p: p.stat().st_mtime):
        dst = out / p.name
        shutil.copy2(p, dst)
        print(time.strftime("%H:%M:%S", time.localtime(p.stat().st_mtime)), dst)


if __name__ == "__main__":
    main()
