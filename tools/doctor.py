"""Check that everything bo3-rust needs is installed and found.

Usage:  python tools/doctor.py
Reads .env (copy .env.example) for paths auto-detection gets wrong. Changes nothing.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TOOLS = REPO / "tools"

ok_count = 0
problems = 0


def report(ok: bool, name: str, detail: str = "", optional: bool = False) -> None:
    global ok_count, problems
    tag = "[ok]  " if ok else ("[opt] " if optional else "[MISS]")
    if ok:
        ok_count += 1
    elif not optional:
        problems += 1
    print(f"  {tag} {name}" + (f"  ({detail})" if detail else ""))


def load_env() -> dict[str, str]:
    env = dict(os.environ)
    f = REPO / ".env"
    if f.exists():
        for line in f.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"')
    return env


def steam_libraries() -> list[Path]:
    roots: list[Path] = []
    if sys.platform == "win32":
        try:
            import winreg

            for hive, key in ((winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam"),
                              (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam")):
                try:
                    with winreg.OpenKey(hive, key) as k:
                        for val in ("SteamPath", "InstallPath"):
                            try:
                                roots.append(Path(winreg.QueryValueEx(k, val)[0]))
                            except OSError:
                                pass
                except OSError:
                    pass
        except ImportError:
            pass
    roots.append(Path(r"C:\Program Files (x86)\Steam"))
    libs: list[Path] = []
    for r in roots:
        vdf = r / "steamapps" / "libraryfolders.vdf"
        if vdf.exists():
            for m in re.finditer(r'"path"\s+"([^"]+)"', vdf.read_text(encoding="utf-8", errors="ignore")):
                libs.append(Path(m.group(1).replace("\\\\", "\\")))
        libs.append(r)
    seen, out = set(), []
    for p in libs:
        key = str(p).lower()
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out


def find_game(env: dict[str, str], var: str, folder: str, marker: str) -> Path | None:
    if env.get(var):
        p = Path(env[var])
        return p if (p / marker).exists() else None
    for lib in steam_libraries():
        p = lib / "steamapps" / "common" / folder
        if (p / marker).exists():
            return p
    return None


def version_of(cmd: list[str]) -> str | None:
    if not shutil.which(cmd[0]):
        return None
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=20).stdout.strip().splitlines()[0]
    except Exception:
        return "found"


SHARED_TOOLS = REPO.parent / "tools"  # game_modding/tools, shared with Ryan's other projects


def any_exe(app: str, names: list[str]) -> Path | None:
    """Look for an app in bo3-rust/tools/<app>/ first, then the shared game_modding/tools/<app>/."""
    for folder in (TOOLS / app, SHARED_TOOLS / app):
        if not folder.is_dir():
            continue
        for n in names:
            hits = list(folder.rglob(n))
            if hits:
                return hits[0]
    return None


def main() -> int:
    env = load_env()
    print("bo3-rust doctor\n")

    print("Command-line tools")
    report(sys.version_info >= (3, 10), "Python 3.10+", sys.version.split()[0])
    try:
        import PIL
        report(True, "Pillow (Python package)", PIL.__version__)
    except ImportError:
        report(False, "Pillow (Python package)", "pip install pillow")
    try:
        import lz4
        report(True, "lz4 (Python package)", getattr(lz4, "__version__", "installed"), optional=True)
    except ImportError:
        report(False, "lz4 (Python package)", "pip install lz4 (optional, faster BO3 *_bin reading)", optional=True)
    v = version_of(["git", "--version"])
    report(v is not None, "Git", v or "install from https://git-scm.com/downloads")
    gh = version_of(["gh", "--version"])
    report(gh is not None, "GitHub CLI (gh)", gh or "only needed to create the GitHub repo from the terminal", optional=True)

    print("\nGames")
    bo3 = find_game(env, "BO3_DIR", "Call of Duty Black Ops III", "BlackOps3.exe")
    report(bo3 is not None, "Black Ops III", str(bo3) if bo3 else "install on Steam, or set BO3_DIR in .env")
    if bo3:
        separate = Path(str(bo3) + " 455130")
        if not (bo3 / "bin" / "linker_modtools.exe").exists() and (separate / "bin" / "linker_modtools.exe").exists():
            print(f"  [info] Mod Tools are installed separately in {separate}; run tools\\link_modtools.ps1")
        report((bo3 / "bin" / "linker_modtools.exe").exists(), "BO3 Mod Tools (linker)", "Steam > Library > Tools > Call of Duty: Black Ops III - Mod Tools")
        report((bo3 / "bin" / "asseteditor_modtools.exe").exists(), "BO3 Mod Tools (APE)")
        report((bo3 / "zone_source").is_dir() and (bo3 / "source_data").is_dir(), "Mod Tools source folders", "launch Mod Tools Launcher once")
    rust = find_game(env, "RUST_DIR", "Rust", "RustClient.exe")
    report(rust is not None, "Rust", str(rust) if rust else "install on Steam, or set RUST_DIR in .env")
    if rust:
        report((rust / "Bundles").is_dir(), "Rust asset bundles", str(rust / "Bundles"))

    print("\nApps in tools/")
    ar = any_exe("AssetRipper", ["AssetRipper*.exe"])
    report(ar is not None, "AssetRipper", str(ar) if ar else "optional, for browsing Rust's bundles; unzip a release into tools/AssetRipper/ (here or in game_modding/tools/)", optional=True)
    ast = any_exe("AssetStudio", ["AssetStudioModCLI.exe"])
    report(ast is not None, "AssetStudioModCLI (used by extract_rust.py)", str(ast) if ast else "unzip the AssetStudioModCLI release into tools/AssetStudio/ (here or in game_modding/tools/)")

    print("\nBlender")
    blender = env.get("BLENDER_EXE") or shutil.which("blender")
    if not blender and sys.platform == "win32":
        base = Path(r"C:\Program Files\Blender Foundation")
        hits = sorted(base.glob("Blender*/blender.exe")) if base.exists() else []
        blender = str(hits[-1]) if hits else None
    report(bool(blender) and Path(blender).exists(), "Blender", blender or "install, or set BLENDER_EXE in .env")

    print("\nWorkspace")
    report((REPO / "reference").is_dir(), "reference/ folder", "gitignored, holds extracted game files")
    print("  [info] .env " + ("present" if (REPO / ".env").exists() else "not present (only needed if a path above is wrong)"))

    print(f"\n{ok_count} ok, {problems} missing")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
