"""Find the newest Black Ops III console log and print what matters for bo3-rust.

    python tools/read_log.py            # newest log: script errors, bo3-rust lines, sound/asset warnings
    python tools/read_log.py --all      # the whole log
    python tools/read_log.py --list     # every log found, newest first

The retail Steam build ignores logfile, so the main source is build/logs/bo3_console_*.txt, recorded by
tools/bo3_console.py from the game's debug output while you play. It also picks up a console dump made with
F11 (condump, if this build has it) and real logfile output, in case some build does write one.
"""
from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import doctor  # noqa: E402

PATTERNS = [
    ("script error", re.compile(r"script (runtime )?error|\^1|error:|unrecoverable|assert", re.I)),
    ("bo3-rust", re.compile(r"bo3[-_ ]rust|rust_sar|rust_movement", re.I)),
    ("sound", re.compile(r"sound|alias|snd_|\.sab|bank", re.I)),
    ("missing asset", re.compile(r"could not (find|load)|couldn't (find|load)|missing|not found|default (model|xmodel)", re.I)),
]


def find_logs(bo3: Path, mod: str) -> list[Path]:
    roots = [bo3 / "players", bo3 / "mods" / mod, bo3 / "mods" / mod / "logs", bo3, bo3 / "main", bo3 / "logs"]
    found = set()
    for r in roots:
        if r.is_dir():
            for p in r.glob("*.log"):
                found.add(p)
            for p in r.glob("*/*.log"):
                if "assetconvert" not in str(p):
                    found.add(p)
    found.update(p for p in bo3.rglob("bo3_rust_console*.txt"))  # F11 condump, if the build has it
    found.update((Path(__file__).resolve().parent.parent / "build" / "logs").glob("bo3_console_*.txt"))  # tools/bo3_console.py
    return sorted(found, key=lambda p: p.stat().st_mtime, reverse=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--all", action="store_true", help="print the whole newest log")
    ap.add_argument("--list", action="store_true", help="list the logs found")
    a = ap.parse_args()
    env = doctor.load_env()
    bo3 = doctor.find_game(env, "BO3_DIR", "Call of Duty Black Ops III", "BlackOps3.exe")
    if not bo3:
        sys.exit("BO3 not found")
    logs = find_logs(bo3, env.get("MOD_NAME", "bo3_rust"))
    if not logs:
        print("No BO3 log found yet. Launch with +set logfile 2 (the mod's zm_mod.cfg also sets it), play, quit, retry.")
        return 1
    if a.list:
        for p in logs:
            print(f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(p.stat().st_mtime))}  {p.stat().st_size:>9}  {p}")
        return 0
    log = logs[0]
    text = log.read_text(encoding="utf-8", errors="replace").splitlines()
    print(f"{log}  ({len(text)} lines, written {time.strftime('%Y-%m-%d %H:%M', time.localtime(log.stat().st_mtime))})\n")
    if a.all:
        print("\n".join(text))
        return 0
    for label, rx in PATTERNS:
        hits = [(i + 1, ln) for i, ln in enumerate(text) if rx.search(ln)]
        print(f"== {label}: {len(hits)} line(s)")
        for n, ln in hits[:80]:
            print(f"  {n:6d}: {ln[:220]}")
        if len(hits) > 80:
            print(f"  ... {len(hits) - 80} more")
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
