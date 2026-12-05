"""One-command setup for bo3-rust: checks, extraction from your own Rust install, build, install.

    setup.bat                       (double-click, or run from a terminal in the repo folder)
    python tools/setup.py           (same thing)

Options:
    --check          only check the prerequisites, change nothing
    --yes            don't ask before downloading AssetStudioModCLI
    --skip-extract   build from what is already in reference/rust/
    --skip-build     extract only
    --full           rebuild every gun (passed to build.py; ignores the per-gun build cache)

Every step is resumable: run it again after a failure or a reboot and it picks up where it stopped. Guns that are
already extracted are skipped. The first run takes several hours, almost all of it the Rust extraction.

What it does, in order:
  1. Python packages from requirements.txt (pip).
  2. AssetStudioModCLI, the pinned release from versions.json, into tools/AssetStudio/ (sha256-checked).
  3. tools/doctor.py: Black Ops III, Mod Tools, Rust, Blender, .NET runtime.
  4. tools/extract_rust.py for every gun the pack builds (mod/weapons/*.json + the melee knife), one at a time,
     then the shared passes (hit sounds, projectiles, materials, animation controllers, sound events, explosions).
     Everything goes into the gitignored reference/rust/ folder; your Rust install is only read.
  5. tools/modtools_chalk_blank.py --apply (hides the stock wall-buy chalk of the guns the pack replaces).
  6. tools/build.py: converts, links and installs the mod into <Black Ops III>/mods/bo3_rust/.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
REPO = TOOLS.parent
REF = REPO / "reference" / "rust"
LOCK = REF / ".setup_lock"
STAMP = REF / "_setup_passes.json"
PY = sys.executable


def say(msg: str = "") -> None:
    print(msg, flush=True)


def step(n: int, title: str) -> None:
    say(f"\n=== {n}. {title} " + "=" * max(0, 60 - len(title)))


def run(args: list[str], what: str) -> None:
    """Run a tool with this Python; stop setup with a clear message if it fails."""
    say(f"> {' '.join(str(a) for a in args)}")
    r = subprocess.run([PY, *map(str, args)], cwd=REPO)
    if r.returncode != 0:
        sys.exit(f"\nSetup stopped: {what} failed (exit {r.returncode}). Fix the message above and run setup again; "
                 f"finished steps are skipped.")


# ------------------------------------------------------------------------------------------------ 1. Python
def check_python() -> None:
    if sys.version_info < (3, 10):
        sys.exit(f"Python 3.10 or newer is needed (this is {sys.version.split()[0]}). https://www.python.org/downloads/")
    if sys.platform != "win32":
        say("warning: Black Ops III and its Mod Tools are Windows only; extraction and build need Windows.")


def install_packages(check_only: bool) -> None:
    missing = []
    for mod, pkg in (("PIL", "Pillow"), ("lz4", "lz4"), ("UnityPy", "UnityPy")):
        try:
            __import__(mod)
        except ImportError:
            missing.append(pkg)
    if not missing:
        say("Python packages: ok")
        return
    if check_only:
        say(f"Python packages missing: {', '.join(missing)} (setup installs them from requirements.txt)")
        return
    run(["-m", "pip", "install", "-r", REPO / "requirements.txt"], "pip install")


# ------------------------------------------------------------------------------------------------ 2. AssetStudio
def ensure_assetstudio(check_only: bool, yes: bool) -> None:
    sys.path.insert(0, str(TOOLS))
    import doctor
    if doctor.any_exe("AssetStudio", ["AssetStudioModCLI.exe"]):
        say("AssetStudioModCLI: ok")
        return
    pin = json.loads((REPO / "versions.json").read_text(encoding="utf-8"))["tools"]["AssetStudio"]
    url, sha = pin["download"], pin["sha256"]
    dest = TOOLS / "AssetStudio"
    if check_only:
        say(f"AssetStudioModCLI: missing (setup downloads {url.rsplit('/', 1)[-1]} into tools/AssetStudio/)")
        return
    if not yes:
        ans = input(f"Download AssetStudioModCLI ({pin['version']}) from\n  {url}\ninto tools/AssetStudio/? [Y/n] ")
        if ans.strip().lower() not in ("", "y", "yes"):
            sys.exit(f"Download it yourself and unzip it into {dest}, then run setup again.")
    dest.mkdir(parents=True, exist_ok=True)
    zpath = dest / url.rsplit("/", 1)[-1]
    say(f"downloading {url}")
    with urllib.request.urlopen(url, timeout=120) as resp, open(zpath, "wb") as fh:
        shutil.copyfileobj(resp, fh)
    got = hashlib.sha256(zpath.read_bytes()).hexdigest()
    if got != sha:
        zpath.unlink()
        sys.exit(f"AssetStudioModCLI download failed its checksum (got {got}, expected {sha}). Try again later.")
    with zipfile.ZipFile(zpath) as z:
        z.extractall(dest)
    zpath.unlink()
    # some releases unzip into a subfolder; doctor.py looks in tools/AssetStudio/ directly
    if not (dest / "AssetStudioModCLI.exe").exists():
        found = next(dest.rglob("AssetStudioModCLI.exe"), None)
        if found:
            for item in found.parent.iterdir():
                shutil.move(str(item), dest / item.name)
    say("AssetStudioModCLI: installed")


def check_dotnet() -> None:
    """AssetStudioModCLI (net10 build) needs the .NET 10 runtime."""
    try:
        out = subprocess.run(["dotnet", "--list-runtimes"], capture_output=True, text=True).stdout
    except OSError:
        out = ""
    if "Microsoft.NETCore.App 10." in out:
        say(".NET 10 runtime: ok")
    else:
        sys.exit(".NET 10 runtime not found; AssetStudioModCLI needs it. Install the '.NET Runtime 10' (x64) from "
                 "https://dotnet.microsoft.com/download/dotnet/10.0 and run setup again.")


# ------------------------------------------------------------------------------------------------ 4. extraction
def pack_guns() -> list[str]:
    """Rust folders (extract_rust.py KNOWN keys) the pack builds: every mod/weapons/*.json plus the melee knife."""
    names = []
    for f in sorted((REPO / "mod" / "weapons").glob("*.json")) + [REPO / "mod" / "melee_knife.json"]:
        if not f.exists():
            continue
        d = json.loads(f.read_text(encoding="utf-8"))
        if d.get("enabled", True) is False or not d.get("rust_weapon"):
            continue
        if d["rust_weapon"] not in names:
            names.append(d["rust_weapon"])
    return names


class ExtractLock:
    """Two extractions at once corrupt each other's output, so setup refuses to start a second one."""

    def __enter__(self):
        REF.mkdir(parents=True, exist_ok=True)
        if LOCK.exists():
            info = LOCK.read_text(encoding="utf-8", errors="replace")
            if time.time() - LOCK.stat().st_mtime < 6 * 3600:
                sys.exit(f"Another setup/extraction looks like it is running ({info.strip()}). Wait for it; if it "
                         f"crashed, delete {LOCK} and run again.")
        LOCK.write_text(f"pid {os.getpid()} started {time.strftime('%Y-%m-%d %H:%M')}", encoding="utf-8")
        return self

    def __exit__(self, *exc):
        LOCK.unlink(missing_ok=True)


def extract(guns: list[str]) -> None:
    todo = [g for g in guns if not (REF / g / "_extract_done.json").exists()]
    say(f"{len(guns)} guns in the pack, {len(guns) - len(todo)} already extracted, {len(todo)} to go "
        f"(about 12 minutes each).")
    for i, g in enumerate(todo, 1):
        say(f"\n[{i}/{len(todo)}] {g}")
        run([TOOLS / "extract_rust.py", "--weapon", g], f"extracting {g}")

    stamp = json.loads(STAMP.read_text()) if STAMP.exists() else {}
    if not (REF / "fx").is_dir() or not any((REF / "fx").glob("**/*.wav")):
        say("\nhit marker and headshot sounds")
        run([TOOLS / "extract_rust.py", "--fx"], "extracting hit sounds")
    if not (REF / "_projectiles").is_dir():
        say("\narrow, nail and rocket models")
        run([TOOLS / "extract_rust.py", "--projectiles"], "extracting projectiles")
    if not (REF / "_fx" / "explosions.json").exists():
        say("\nexplosion effects")
        run([TOOLS / "extract_rust_fx.py"], "extracting explosion effects")
    # per-gun passes over what was just extracted; remembered in _setup_passes.json so a rerun skips them
    for flag, what in (("--materials", "material names"), ("--controllers", "first-person animation clips"),
                       ("--sound-defs", "animation sound events"), ("--effect-sounds", "effect sounds")):
        need = [g for g in guns if g not in stamp.get(flag, [])]
        if not need:
            continue
        say(f"\n{what} ({len(need)} guns)")
        run([TOOLS / "extract_rust.py", flag, *need], what)
        stamp[flag] = sorted(set(stamp.get(flag, [])) | set(need))
        STAMP.write_text(json.dumps(stamp, indent=1))


# ------------------------------------------------------------------------------------------------ main
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--check", action="store_true", help="only check the prerequisites")
    ap.add_argument("--yes", "-y", action="store_true", help="don't ask before downloading AssetStudioModCLI")
    ap.add_argument("--skip-extract", action="store_true", help="build from what is already in reference/rust/")
    ap.add_argument("--skip-build", action="store_true", help="extract only")
    ap.add_argument("--full", action="store_true", help="rebuild every gun (build.py --full)")
    a = ap.parse_args()
    os.chdir(REPO)

    step(1, "Python and packages")
    check_python()
    install_packages(a.check)

    step(2, "AssetStudioModCLI (reads Rust's asset bundles)")
    ensure_assetstudio(a.check, a.yes)
    check_dotnet()

    step(3, "Games, Mod Tools and Blender (tools/doctor.py)")
    REF.mkdir(parents=True, exist_ok=True)  # gitignored; doctor.py expects it
    r = subprocess.run([PY, TOOLS / "doctor.py"], cwd=REPO)
    if r.returncode != 0:
        sys.exit("\nSetup stopped: fix the [MISS] lines above (README.md > Requirements), then run setup again.")
    if a.check:
        say(f"\nAll prerequisites found. The pack builds {len(pack_guns())} Rust guns. Run setup without --check to build.")
        return 0

    if not a.skip_extract:
        step(4, "Extract the guns from your Rust install")
        with ExtractLock():
            extract(pack_guns())

    if a.skip_build:
        say("\nExtraction done (--skip-build).")
        return 0

    step(5, "Hide the stock wall-buy chalk of replaced guns")
    run([TOOLS / "modtools_chalk_blank.py", "--apply"], "chalk step")

    step(6, "Build and install the mod (tools/build.py)")
    run([TOOLS / "build.py", *(["--full"] if a.full else [])], "build")

    sys.path.insert(0, str(TOOLS))
    import doctor
    mod = doctor.load_env().get("MOD_NAME", "bo3_rust")
    say(f"""
Done. The mod is installed as mods\\{mod} in your Black Ops III folder.

Play: Steam > Black Ops III > Properties > Launch Options:
    +set fs_game {mod} +devmap zm_factory
(zm_factory is The Giant; any Treyarch zombies map name works. README.md lists them and the toggles.)
""")
    return 0


if __name__ == "__main__":
    sys.exit(main())
