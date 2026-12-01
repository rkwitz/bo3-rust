"""Make the private friends co-op pack: build/friends/BO3Rust_Friends_<version>.zip

    python tools/package_friends.py

The pack holds:
  BO3RustLauncher.exe  compiled from tools/BO3RustLauncher.cs with the .NET Framework's own csc.exe
  bo3_rust.zip         <BO3_DIR>\\mods\\bo3_rust (folder bo3_rust at the zip root, stored, ~3 GB)
  bo3_rust.version     <git short hash>-<date of mods\\bo3_rust\\zone\\zm_mod.ff>
  README.txt

The launcher compares bo3_rust.version with <BO3>\\mods\\bo3_rust\\bo3_rust_version.txt on the friend's PC,
reinstalls from bo3_rust.zip when they differ, then starts BO3 through Steam with fs_game bo3_rust.

It takes build/.lock (tools/buildlock.py) while it runs, so it refuses to start during a build/install and no
build can start while the mod folder is being zipped. The pack contains game-derived files: it is for private
sharing only and lives under build/ (gitignored). This script never uploads or sends it anywhere.
"""
from __future__ import annotations

import datetime
import os
import subprocess
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import buildlock  # noqa: E402
import doctor  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
MOD = "bo3_rust"
OUT = REPO / "build" / "friends"
CS = REPO / "tools" / "BO3RustLauncher.cs"
CSC = Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe")

README = """BO3 Rust - friends co-op pack ({version})
==========================================

Players (joining):
  1. Unzip this whole folder anywhere (e.g. your Desktop).
  2. Close Black Ops III if it is running.
  3. Run BO3RustLauncher.exe. The first time it installs the mod (~3 GB) into
     your Black Ops III mods folder, then starts the game through Steam.
  4. Wait at the main menu and accept the host's Steam invite.

Host:
  Launch the same way (BO3RustLauncher.exe), then Zombies > Private >
  pick the map > invite your friends through Steam.

Everyone must have the same version ({version}). If the host sends a newer
pack, unzip it and run its launcher; it replaces the old install by itself.

F7 cycles the third-person camera. Private lobbies only.
"""


def compile_launcher(exe: Path) -> None:
    if not CSC.exists():
        raise SystemExit(f"csc.exe not found at {CSC} (.NET Framework 4 is part of Windows 10/11)")
    r = subprocess.run([str(CSC), "/nologo", "/target:exe", f"/out:{exe}",
                        "/r:System.IO.Compression.dll", "/r:System.IO.Compression.FileSystem.dll", str(CS)],
                       capture_output=True, text=True)
    if r.returncode != 0 or not exe.exists():
        raise SystemExit(f"launcher did not compile:\n{r.stdout}{r.stderr}")
    print(f"compiled {exe.name} ({exe.stat().st_size} bytes)")


def version_string(mod_dir: Path) -> str:
    h = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=REPO, capture_output=True, text=True,
                       check=True).stdout.strip()
    ff = mod_dir / "zone" / "zm_mod.ff"
    if not ff.exists():
        raise SystemExit(f"{ff} not found: build the mod first")
    d = datetime.datetime.fromtimestamp(ff.stat().st_mtime).strftime("%Y%m%d-%H%M")
    return f"{h}-{d}"


def zip_mod(mod_dir: Path, dest: Path) -> None:
    files = [p for p in sorted(mod_dir.rglob("*")) if p.is_file() and p.name != f"{MOD}_version.txt"]
    total = sum(p.stat().st_size for p in files)
    print(f"zipping {len(files)} files, {total / 2**30:.2f} GB -> {dest.name}")
    tmp = dest.with_suffix(".zip.part")
    done, last = 0, -1
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED, allowZip64=True) as z:
        for p in files:
            z.write(p, f"{MOD}/{p.relative_to(mod_dir).as_posix()}")
            done += p.stat().st_size
            pct = done * 100 // max(total, 1)
            if pct // 5 != last:
                last = pct // 5
                print(f"  {pct}%", flush=True)
    os.replace(tmp, dest)


def main() -> int:
    bo3 = doctor.find_game(doctor.load_env(), "BO3_DIR", "Call of Duty Black Ops III", "BlackOps3.exe")
    if not bo3:
        raise SystemExit("BO3 not found (set BO3_DIR in .env)")
    mod_dir = bo3 / "mods" / MOD
    if not mod_dir.is_dir():
        raise SystemExit(f"{mod_dir} not found: build the mod first")

    with buildlock.hold("package_friends.py"):
        version = version_string(mod_dir)
        print(f"version {version}")
        OUT.mkdir(parents=True, exist_ok=True)
        stage = OUT / f"stage_{version}"
        stage.mkdir(exist_ok=True)

        compile_launcher(stage / "BO3RustLauncher.exe")
        (stage / f"{MOD}.version").write_text(version + "\n", encoding="utf-8")
        (stage / "README.txt").write_text(README.format(version=version).replace("\n", "\r\n"), encoding="utf-8")
        zip_mod(mod_dir, stage / f"{MOD}.zip")

        pack = OUT / f"BO3Rust_Friends_{version}.zip"
        part = pack.with_suffix(".zip.part")
        print(f"writing {pack.name}")
        with zipfile.ZipFile(part, "w", zipfile.ZIP_STORED, allowZip64=True) as z:
            for name in ("BO3RustLauncher.exe", f"{MOD}.zip", f"{MOD}.version", "README.txt"):
                z.write(stage / name, name)
        os.replace(part, pack)
        (stage / f"{MOD}.zip").unlink()  # the 3 GB copy lives inside the pack; keep the small files

    print(f"\npack: {pack}\nsize: {pack.stat().st_size / 2**30:.2f} GB\nversion: {version}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
