"""Compile a BO3 usermap from the command line: the same three steps the Mod Tools Launcher runs.

    python tools/compile_map.py zm_rust_test                 # bsp + light + link
    python tools/compile_map.py zm_rust_test bsp link        # just these steps
    python tools/compile_map.py zm_rust_test --light high    # light quality: low (default) / medium / high

Steps (run from <BO3_DIR>\\bin with the TA_* environment the Mod Tools use):
    bsp    bin\\cod2map64.exe -platform pc -loadFrom map_source\\<mode>\\<map>.map share\\raw\\maps\\<mode>\\<map>.d3dbsp
    light  bin\\radiant_modtools.exe -ledSilent +<quality> map_source\\<mode>\\<map>.map
           (no "-platform pc" here: Radiant is a Qt app and takes it as a Qt platform plugin, then fails)
    link   bin\\linker_modtools.exe -language english -modsource <map>
<mode> is the map name's prefix (zm / mp). Logs go to build/logs/map_<map>_<step>.log. It never starts the game.
The linker's exit code counts warnings (1000 per model with mesh warnings), so success is judged by the
fastfile being written: usermaps\\<map>\\zone\\<map>.ff.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import doctor  # noqa: E402

LOGS = Path(__file__).resolve().parent.parent / "build" / "logs"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("map")
    ap.add_argument("steps", nargs="*", help="bsp / light / link (default: all three)")
    ap.add_argument("--light", default="low", choices=["low", "medium", "high"])
    a = ap.parse_args()
    steps = a.steps or ["bsp", "light", "link"]
    bad = [s for s in steps if s not in ("bsp", "light", "link")]
    if bad:
        raise SystemExit(f"unknown step(s) {bad}; use bsp, light, link")

    bo3 = doctor.find_game(doctor.load_env(), "BO3_DIR", "Call of Duty Black Ops III", "BlackOps3.exe")
    if not bo3 or not (bo3 / "bin" / "cod2map64.exe").exists():
        raise SystemExit("BO3 with Mod Tools not found. Run python tools/doctor.py")
    root = str(bo3) + "\\"
    env = dict(os.environ)
    env.update({"TA_GAME_PATH": root, "TA_TOOLS_PATH": root, "TA_LOCAL_ASSET_CACHE": root + "share\\assetconvert\\"})
    m, mode = a.map, a.map.split("_")[0]
    src = bo3 / "map_source" / mode / f"{m}.map"
    bsp = bo3 / "share" / "raw" / "maps" / mode / f"{m}.d3dbsp"
    if not src.exists():
        raise SystemExit(f"{src} not found")
    bsp.parent.mkdir(parents=True, exist_ok=True)
    cmds = {
        "bsp": [bo3 / "bin" / "cod2map64.exe", "-platform", "pc", "-loadFrom", src, bsp],
        "light": [bo3 / "bin" / "radiant_modtools.exe", "-ledSilent", f"+{a.light}", src],
        "link": [bo3 / "bin" / "linker_modtools.exe", "-language", "english", "-modsource", m],
    }
    LOGS.mkdir(parents=True, exist_ok=True)
    for step in steps:
        cmd = [str(c) for c in cmds[step]]
        log = LOGS / f"map_{m}_{step}.log"
        print("$", subprocess.list2cmdline(cmd), flush=True)
        t = time.time()
        with log.open("w", encoding="utf-8", errors="replace") as f:
            r = subprocess.run(cmd, cwd=bo3 / "bin", env=env, stdout=f, stderr=subprocess.STDOUT,
                               creationflags=0x4000 if sys.platform == "win32" else 0)
        print(f"   {step}: exit {r.returncode} in {time.time() - t:.0f}s, log {log}", flush=True)
        if step == "bsp" and (r.returncode != 0 or not bsp.exists()):
            raise SystemExit("bsp failed; see the log")
        if step == "light" and r.returncode != 0:
            raise SystemExit("light failed; see the log")
    ff = bo3 / "usermaps" / m / "zone" / f"{m}.ff"
    if "link" in steps:
        ok = ff.exists() and ff.stat().st_mtime > time.time() - 3600
        print(f"{'ok' if ok else 'NOT linked'}: {ff}")
        return 0 if ok else 1
    return 0


if __name__ == "__main__":
    import buildlock  # one build tool at a time (build/.lock)

    with buildlock.hold("compile_map.py"):
        sys.exit(main())
