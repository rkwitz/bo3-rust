<img width="2560" height="1440" alt="2026-12-05 17-58-14 mp4_snapshot_00 59 095" src="https://github.com/user-attachments/assets/83c95319-62dd-4553-887a-b762936251ef" />

# bo3-rust: Rust Weapon Pack for Black Ops III Zombies

Rust's guns in Black Ops III Zombies, on any Treyarch zombies map. Every wall buy becomes its closest Rust gun and
the Mystery Box hands out Rust guns, with Rust's own recoil patterns, gunshot and reload sounds, arms and
animations. Everything else about BO3 stays stock unless you turn on an optional extra.

> [!IMPORTANT]
> **This repository contains no game files.** It has no Rust (Facepunch) or Black Ops III (Treyarch/Activision)
> models, textures, sounds, animations, stats or code, and none are in its Git history. It is a set of tools: they
> read **your own** installs of Black Ops III and Rust and build the mod on your PC. You need to own both games.
> What you build is for your own use; please don't upload or redistribute the built mod.

## Contents

- [Requirements](#requirements)
- [Step-by-step setup](#step-by-step-setup)
- [Playing](#playing)
- [Settings](#settings)
- [Playing with friends](#playing-with-friends)
- [Updating](#updating)
- [Troubleshooting](#troubleshooting)
- [How it works](#how-it-works)
- [Contributing](#contributing)

## Features

- **27 Rust guns.** Pistols (Semi-Automatic Pistol, Revolver, Python, M92, Prototype 17), SMGs (Custom SMG,
  Thompson, MP5A4), shotguns (Pump, Double Barrel, Waterpipe, Spas-12, M4), rifles (Semi-Automatic Rifle, SKS, M39,
  Assault Rifle, LR-300, Bolt Action, L96), machine guns (HMLMG, M249, Minigun) and specials (Crossbow, Nailgun,
  Multiple Grenade Launcher, Rocket Launcher). Rust's Combat Knife is the melee.
- **Wall buys on any map.** When a map loads, each BO3 wall buy is swapped for its Rust counterpart
  ([docs/WEAPON_MAP.md](docs/WEAPON_MAP.md)). Nothing is placed by hand, so it works on every stock and DLC map.
- **Mystery Box from Rust,** or a mix of Rust and BO3 guns, or the stock box. Switchable mid-game.
- **Rust gun feel.** Rust's recoil per shot, draw and fire timing, sounds, hit marker and headshot sounds, arrows,
  nails and rockets that fly like Rust's.
- **Optional extras,** on by default and each with an off switch: no Gobblegums, no crosshair (Rust has none),
  hold right mouse to aim.

## Requirements

Windows 10 or 11 (64-bit) and about 60 GB free for the games plus ~20 GB for the extracted and built files.

| What | Where to get it | Notes |
| --- | --- | --- |
| **Call of Duty: Black Ops III** | Steam | Plus any zombies maps you want to play. Launch it once. |
| **Call of Duty: Black Ops III - Mod Tools** | Steam > Library > filter *Tools* | Free. Launch *Mod Tools Launcher* once after installing. |
| **Rust** | Steam | Installed and up to date. Only read, never changed or launched. |
| **Python 3.10+** | [python.org](https://www.python.org/downloads/) | Tick **Add python.exe to PATH** in the installer. |
| **Blender 4.2+** | [blender.org](https://www.blender.org/download/) | Run in the background to convert models. No add-ons needed. |
| **.NET 10 Runtime** (x64) | [dotnet.microsoft.com](https://dotnet.microsoft.com/download/dotnet/10.0) | Needed by AssetStudioModCLI. |
| **Git** | [git-scm.com](https://git-scm.com/downloads) | To clone and update this repo. |

The setup script downloads the one extra tool it needs, [AssetStudioModCLI](https://github.com/aelurum/AssetStudioMod)
(pinned version, checksum verified, see [versions.json](versions.json)), and installs the Python packages in
[requirements.txt](requirements.txt).

## Step-by-step setup

**Step 1. Install the games.** In Steam, install **Black Ops III** and launch it once. Then install **Black Ops III
Mod Tools** (in your Steam Library, change the filter to include *Tools*), and open *Mod Tools Launcher* once so it
finishes setting up. Install **Rust** and let it fully update. You never need to launch Rust.

**Step 2. Install the apps.** Install [Python 3.10+](https://www.python.org/downloads/) (tick **Add python.exe to
PATH** on the first screen of the installer), [Blender 4.2+](https://www.blender.org/download/), the
[.NET 10 Runtime (x64)](https://dotnet.microsoft.com/download/dotnet/10.0) and [Git](https://git-scm.com/downloads).
Keep the default options for all of them.

**Step 3. Download this repo.** Open *Command Prompt* and run:

```bat
cd %USERPROFILE%\Documents
git clone https://github.com/rkwitz/bo3-rust.git
cd bo3-rust
```

(No Git? Click **Code > Download ZIP** on GitHub and unzip it instead.)

**Step 4. Check everything is found.**

```bat
setup.bat --check
```

Every line should say `[ok]`. If a game or Blender shows `[MISS]` even though it's installed, copy `.env.example` to
`.env`, open it in Notepad and fill in `BO3_DIR`, `RUST_DIR` or `BLENDER_EXE`.

**Step 5. Build the mod.**

```bat
setup.bat
```

This one command does the whole job:

1. Installs the Python packages.
2. Downloads AssetStudioModCLI into `tools\AssetStudio\` (asks first).
3. Checks for Black Ops III, the Mod Tools, Rust and Blender.
4. Extracts the guns from your Rust install into `reference\`. This takes about 12 minutes per gun, so a few hours
   the first time. It runs one gun at a time and is safe to stop.
5. Hides BO3's own wall-buy chalk for the guns that get replaced.
6. Builds the mod with the Mod Tools and installs it to `<Black Ops III>\mods\bo3_rust\`.

If anything fails it stops with a message saying what to fix. Fix it and run `setup.bat` again: finished steps and
already-extracted guns are skipped.

**Step 6. Play.** In Steam, right-click **Black Ops III > Properties**, and in **Launch Options** enter
`+set fs_game bo3_rust +devmap zm_factory`. Start the game. [Playing](#playing) lists other maps and settings.

### Setup options

| Option | What it does |
| --- | --- |
| `setup.bat --check` | Only checks the requirements; changes nothing. Good first step. |
| `setup.bat --yes` | Doesn't ask before downloading AssetStudioModCLI. |
| `setup.bat --skip-extract` | Rebuilds from what's already extracted (after editing a weapon or script). |
| `setup.bat --full` | Rebuilds every gun instead of only the changed ones. |

[SETUP.md](SETUP.md) has the manual version: each step run on its own, and every tool's options.

## Playing

In Steam, right-click **Black Ops III > Properties > Launch Options** and enter:

```
+set fs_game bo3_rust +devmap zm_factory
```

`zm_factory` is The Giant (included with the base game). Any Treyarch zombies map you own works:

| Map | Name | Map | Name |
| --- | --- | --- | --- |
| Shadows of Evil | `zm_zod` | Der Eisendrache | `zm_castle` |
| The Giant | `zm_factory` | Zetsubou No Shima | `zm_island` |
| Gorod Krovi | `zm_stalingrad` | Revelations | `zm_genesis` |
| Nacht der Untoten (Chronicles) | `zm_prototype` | Kino der Toten (Chronicles) | `zm_theater` |

Clear the launch options to play normal Black Ops III again. Workshop custom maps can't be used: BO3 won't load a
mod and a custom map at the same time.

## Settings

Add any of these to the launch options (for example `+set bo3_rust_box both`) or type them in the console (`~`).

| Setting | Values (default first) | What it does |
| --- | --- | --- |
| `bo3_rust_walls` | `rust` / `bo3` | Rust guns on the walls, or the stock BO3 guns (applies when the map loads) |
| `bo3_rust_box` | `rust` / `both` / `bo3` | Mystery Box gives Rust guns, a mix, or the stock box (live) |
| `bo3_rust_recoil` | `1` / `0` | Rust recoil on Rust guns |
| `bo3_rust_recoil_scale` | `1.0` / any number | Recoil strength: `1.0` is exact Rust, `0.5` half, `0` none |
| `bo3_rust_headshots` | `bo3` / `rust` | BO3 zombies hit-location damage, or Rust's own (head x1.1) |
| `bo3_rust_hitsounds` | `1` / `0` | Rust hit marker and headshot sounds |
| `bo3_rust_gums` | empty / `1` | Gobblegum machines removed; `1` keeps them |

The full list is in [SETUP.md](SETUP.md#toggles).

## Playing with friends

Co-op works in private lobbies (Zombies > Private match; a `+devmap` game is solo and can't be joined). Every player
needs:

- **the exact same build of the mod.** Everyone builds from the same commit of this repo with the same Rust version,
  otherwise BO3 refuses the join with a mod mismatch;
- the mod loaded at launch (`+set fs_game bo3_rust`, without `+devmap`), then join the host through a Steam invite;
- **the map you're playing.** DLC maps need everyone to own that DLC; Nacht der Untoten, for example, is part of the
  paid Zombies Chronicles DLC. The Giant and Shadows of Evil come with every copy.

## Updating

```bat
git pull
setup.bat
```

After a Rust update, delete `reference\rust\` (or just the guns you want refreshed) and run `setup.bat` again so the
guns are re-extracted from the new version.

## Troubleshooting

| Problem | Fix |
| --- | --- |
| `[MISS] Black Ops III` / `Rust` | Not in the default Steam library: set `BO3_DIR` / `RUST_DIR` in `.env`. |
| Mod Tools reported missing, but installed | Steam sometimes installs them in a separate `Call of Duty Black Ops III 455130` folder. Run `powershell -ExecutionPolicy Bypass -File tools\link_modtools.ps1`. |
| `.NET 10 runtime not found` | Install the .NET 10 Runtime (x64) linked in [Requirements](#requirements). |
| A gun fails to extract | Make sure Rust is fully updated and not downloading, then run `setup.bat` again; the log is in `build\logs\`. |
| Build fails | The error and the log path are printed; build logs are in `build\logs\`. The Mod Tools print thousands of harmless `Duplicate` lines; ignore those. |
| The game starts without the mod | Check the launch options include `+set fs_game bo3_rust` and that `<Black Ops III>\mods\bo3_rust\` exists. |
| Wall buys are still BO3 guns | Make sure `bo3_rust_walls` isn't set to `bo3`. |

To undo the chalk change in your Mod Tools: `python tools\modtools_chalk_blank.py --restore`.
To remove the mod: delete `<Black Ops III>\mods\bo3_rust\` and clear the launch options.

## How it works

| Path | What's there | In Git? |
| --- | --- | --- |
| `setup.bat`, `tools/setup.py` | The one-command setup | Yes |
| `mod/` | Our GSC/CSC scripts, zone files, weapon map and per-gun settings (JSON) | Yes |
| `tools/*.py` | Extraction and build tools ([tools/README.md](tools/README.md)) | Yes |
| `docs/` | Weapon map, roadmap, design notes | Yes |
| `testmap/` | Optional `zm_rust_test` test map with every gun on a wall | Yes |
| `tools/AssetStudio/` | Downloaded by setup | Never |
| `reference/` | Extracted from your Rust install | Never |
| `build/` | Generated mod files and logs | Never |

The extraction (`tools/extract_rust.py`) reads Rust's asset bundles through AssetStudioModCLI and writes the guns'
models, textures, sounds, animations and stats into `reference/`. The build (`tools/build.py`) converts them to BO3
formats with Blender and our own `tools/xbin.py`, clones weapon definitions from your Mod Tools' stock entries, and
links the mod with the official Mod Tools linker.

## Contributing

Before every commit you intend to push, run:

```bat
python tools\check_repo.py
```

It fails if anything from the games, any binary, or anything under `reference/` or `build/` is tracked. Never commit
`.env`, extracted files, the built mod or third-party apps.

## License and credits

Only our own code and docs are in this repository. Black Ops III and its Mod Tools belong to Activision/Treyarch,
Rust belongs to Facepunch Studios. This project is not affiliated with or endorsed by any of them.
AssetStudioModCLI is by [aelurum](https://github.com/aelurum/AssetStudioMod).
