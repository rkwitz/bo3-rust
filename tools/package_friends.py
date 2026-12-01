"""Make the private friends co-op pack: build/friends/ZombiesParty_<version>.zip

    python tools/package_friends.py          # slim payload: only what the game loads at runtime (zone/)
    python tools/package_friends.py --full   # whole mods/bo3_rust folder, build inputs included

The pack is friend-facing and deliberately neutral (the mod is a surprise), so nothing in it names the mod:
  ZombiesParty.exe   compiled from tools/BO3RustLauncher.cs with the .NET Framework's own csc.exe; the build
                     fails if the exe contains the mod's name (ASCII or UTF-16, any case)
  payload.zip        <BO3_DIR>\\mods\\bo3_rust copied under the root folder zm_party (stored)
  party.version      <git short hash>-<date of mods\\bo3_rust\\zone\\zm_mod.ff>
  README.txt

Friends (and the host, so everyone matches) run ZombiesParty.exe: it installs/updates <BO3>\\mods\\zm_party
when party.version differs from zm_party\\party_version.txt, then starts BO3 with fs_game zm_party. The
developer's own mods\\bo3_rust is never touched by the launcher.

Why the slim payload is only zone/: the linker compiles scripts, string tables, sound aliases and weapon files
into zone/*.ff, zone/*.xpak and zone/snd/*; the other folders in mods/bo3_rust (scripts, english, gamedata,
sound, images, model_export, sound_assets, source_data, zone_source, zm_mod.cfg) are the linker's inputs.

It takes build/.lock (tools/buildlock.py) while it runs, so it refuses to start during a build/install and no
build can start while the mod folder is being zipped. The pack contains game-derived files: it is for private
sharing only and lives under build/ (gitignored). This script never uploads or sends it anywhere.
"""
from __future__ import annotations

import argparse
import datetime
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import buildlock  # noqa: E402
import doctor  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
MOD = "bo3_rust"          # the developer's mod folder (source of the payload)
PARTY = "zm_party"        # the neutral folder friends install to
EXE = "ZombiesParty.exe"
OUT = REPO / "build" / "friends"
CS = REPO / "tools" / "BO3RustLauncher.cs"
CSC = Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe")
RUNTIME_DIRS = ("zone",)  # what the game loads; everything else in the mod folder is linker input
SECRET = "rust"

README = """BO3 zombies with a surprise ({version})
=========================================

Joining:
  1. Unzip this whole folder anywhere (e.g. your Desktop).
  2. Close Black Ops III if it is running.
  3. Run ZombiesParty.exe. The first time it installs the party files
     ({size}) into your Black Ops III mods folder, then starts the game
     through Steam.
  4. Wait at the main menu and accept the host's Steam invite.

Hosting:
  Run the same ZombiesParty.exe, then Zombies > Private > pick the map >
  invite your friends through Steam.

Everyone needs the same version ({version}). If you get a newer pack, unzip it
and run its ZombiesParty.exe; it replaces the old install by itself.

F7 cycles the third-person camera. Private lobbies only.
"""


def compile_launcher(exe: Path) -> None:
    if not CSC.exists():
        raise SystemExit(f"csc.exe not found at {CSC} (.NET Framework 4 is part of Windows 10/11)")
    # /nowin32manifest: the default manifest contains "trustInfo". /platform:x64: a 64-bit process gets no UAC
    # file virtualization, so writing into the Steam folder is never silently redirected without a manifest.
    r = subprocess.run([str(CSC), "/nologo", "/target:exe", "/platform:x64", "/nowin32manifest", f"/out:{exe}",
                        "/r:System.IO.Compression.dll", "/r:System.IO.Compression.FileSystem.dll", str(CS)],
                       capture_output=True, text=True)
    if r.returncode != 0 or not exe.exists():
        raise SystemExit(f"launcher did not compile:\n{r.stdout}{r.stderr}")
    data = exe.read_bytes().lower()
    hits = data.count(SECRET.encode("ascii")) + data.count(SECRET.encode("utf-16-le"))
    if hits:
        raise SystemExit(f"{exe.name} contains the mod's name {hits} time(s); make the launcher text neutral")
    print(f"compiled {exe.name} ({exe.stat().st_size} bytes), name scan: 0 hits")


def version_string(mod_dir: Path) -> str:
    h = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=REPO, capture_output=True, text=True,
                       check=True).stdout.strip()
    ff = mod_dir / "zone" / "zm_mod.ff"
    if not ff.exists():
        raise SystemExit(f"{ff} not found: build the mod first")
    d = datetime.datetime.fromtimestamp(ff.stat().st_mtime).strftime("%Y%m%d-%H%M")
    return f"{h}-{d}"


def payload_files(mod_dir: Path, full: bool) -> list[Path]:
    if full:
        files = [p for p in mod_dir.rglob("*") if p.is_file()]
    else:
        files = [p for d in RUNTIME_DIRS for p in (mod_dir / d).rglob("*") if p.is_file()]
        skipped = sorted(p.name for p in mod_dir.iterdir() if p.name not in RUNTIME_DIRS)
        print(f"slim payload: {', '.join(RUNTIME_DIRS)} (skipping build inputs: {', '.join(skipped)})")
    return sorted(p for p in files if p.name not in ("bo3_rust_version.txt", "party_version.txt"))


def zip_payload(mod_dir: Path, files: list[Path], dest: Path) -> list[str]:
    total = sum(p.stat().st_size for p in files)
    print(f"zipping {len(files)} files, {total / 2**30:.2f} GB -> {dest.name}")
    tmp = dest.with_suffix(".zip.part")
    done, last, names = 0, -1, []
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED, allowZip64=True) as z:
        for p in files:
            name = f"{PARTY}/{p.relative_to(mod_dir).as_posix()}"
            z.write(p, name)
            names.append(name)
            done += p.stat().st_size
            pct = done * 100 // max(total, 1)
            if pct // 5 != last:
                last = pct // 5
                print(f"  {pct}%", flush=True)
    os.replace(tmp, dest)
    return names


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--full", action="store_true", help="copy the whole mod folder, build inputs included")
    args = ap.parse_args()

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
        if stage.exists():
            shutil.rmtree(stage)
        stage.mkdir()

        compile_launcher(stage / EXE)
        files = payload_files(mod_dir, args.full)
        size = sum(p.stat().st_size for p in files)
        size_txt = f"about {size / 2**30:.1f} GB" if size >= 2**30 else f"about {size // 2**20} MB"
        (stage / "party.version").write_text(version + "\n", encoding="utf-8")
        (stage / "README.txt").write_text(README.format(version=version, size=size_txt).replace("\n", "\r\n"),
                                          encoding="utf-8")
        names = zip_payload(mod_dir, files, stage / "payload.zip")

        pack = OUT / f"ZombiesParty_{version}.zip"
        part = pack.with_suffix(".zip.part")
        print(f"writing {pack.name}")
        with zipfile.ZipFile(part, "w", zipfile.ZIP_STORED, allowZip64=True) as z:
            for name in (EXE, "payload.zip", "party.version", "README.txt"):
                z.write(stage / name, name)
        os.replace(part, pack)
        (stage / "payload.zip").unlink()  # the big copy lives inside the pack; keep the small files

    named = [n for n in names if SECRET in n.lower()]
    print(f"\npayload paths containing the mod's name: {len(named)}")
    for n in named[:50]:
        print(f"  {n}")
    if len(named) > 50:
        print(f"  ... and {len(named) - 50} more")
    print(f"\npack: {pack}\nsize: {pack.stat().st_size / 2**20:.0f} MB\nversion: {version}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
