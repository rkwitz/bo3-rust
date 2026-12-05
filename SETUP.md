# Setup: rebuilding the Rust Weapon Pack from this repo

This repo has no game files, so you build the pack yourself from your own copies of Black Ops III and Rust.
Most of the time goes on downloads and the Rust extraction (about 12 minutes per gun).

> **Most people only need [`setup.bat`](README.md#step-by-step-setup)**, which runs steps 2 to 5 below by itself.
> This page is the manual version: what each step does, and how to run one on its own.

Run `python tools\doctor.py` at any point to see what's still missing.

## 1. Install the games (Steam)

1. **Call of Duty: Black Ops III.** Install it and launch it once. Usually
   `C:\Program Files (x86)\Steam\steamapps\common\Call of Duty Black Ops III`.
   You only need the base game and the zombies maps you want to play (The Giant is in the base game).
2. **Call of Duty: Black Ops III - Mod Tools** (free). In Steam, set the Library filter to include *Tools*, find it
   and install. It adds `bin\`, `share\`, `source_data\`, `model_export\` and `zone_source\` to the BO3 folder.
   Launch **Mod Tools Launcher** (`bin\modlauncher.exe`) once so it finishes setting up.
   If Steam put the Mod Tools in a separate `Call of Duty Black Ops III 455130` folder, link them into the BO3 folder:
   `powershell -ExecutionPolicy Bypass -File tools\link_modtools.ps1`
3. **Rust** (Facepunch). Installed and up to date. Usually `C:\Program Files (x86)\Steam\steamapps\common\Rust`.
   The tools only read its `Bundles\` folder and never change the install. You don't need to own anything beyond
   the base game, and you never have to launch it.

## 2. Install the apps

Download the Windows release builds (not the source code). Pinned versions are in [versions.json](versions.json).

| App | Needed? | Used for | Get it | Put it in |
| --- | --- | --- | --- | --- |
| Git | yes | Cloning this repo | https://git-scm.com/downloads | installed |
| Python 3.10+ | yes | All our tools (tick **Add python.exe to PATH**) | https://www.python.org/downloads/ | installed |
| Python packages | yes | Pillow (textures), lz4 (BO3 `*_bin` files), UnityPy (sound events, explosions) | `pip install -r requirements.txt` | Python |
| .NET 10 Runtime (x64) | yes | AssetStudioModCLI runs on it | https://dotnet.microsoft.com/download/dotnet/10.0 | installed |
| AssetStudioModCLI `net10_win64` | yes | `extract_rust.py` pulls Rust's models, textures, sounds, anims and stats with it (`setup.bat` downloads it) | https://github.com/aelurum/AssetStudioMod/releases | `tools\AssetStudio\` (or a shared `..\tools\AssetStudio\`) |
| Blender 4.2 or newer (5.x fine) | yes | `build.py` runs it in the background to convert Rust models | https://www.blender.org/download/ | installed (or set `BLENDER_EXE`) |
| AssetRipper | optional | Browsing Rust's bundles by hand | https://github.com/AssetRipper/AssetRipper/releases | `tools\AssetRipper\` |
| BO3 Enhanced | optional, recommended | Community security and stability patch for modded BO3 | https://github.com/shiversoftdev/BO3Enhanced/releases | per its readme |

No Blender add-ons are needed: `tools/xbin.py` reads and writes BO3's model/anim formats itself.

## 3. Get the repo and check everything

```bat
cd %USERPROFILE%\Documents
git clone https://github.com/rkwitz/bo3-rust.git
cd bo3-rust
pip install -r requirements.txt
python tools\doctor.py
```

Every required line should say `[ok]`. If a game or Blender isn't found, copy `.env.example` to `.env` and fill in
`BO3_DIR`, `RUST_DIR` or `BLENDER_EXE`. `MOD_NAME` (default `bo3_rust`) is the folder created under `<BO3>\mods\`.

## 4. Extract from Rust

`tools/extract_rust.py` reads your Rust install and writes into `reference/rust/` (gitignored). Each gun takes about
12 minutes and a few GB of RAM. **Run only one extraction at a time**: two at once can corrupt the output.

```bat
python tools\extract_rust.py --weapon semi_auto_rifle   :: one gun
python tools\extract_rust.py --fx                       :: shared hit marker / headshot sounds
python tools\extract_rust.py --all                      :: every gun in the weapon map (resumable, hours)
python tools\weapon_map.py                              :: what's built, extracted and still to do
```

Only guns that have a `mod\weapons\<name>.json` get built, so you only need to extract those (`--all` extracts
every gun Rust has, which takes far longer). `weapon_map.py` tells you which ones. After the guns, the build also
needs these shared passes (this is exactly what `setup.bat` runs):

```bat
python tools\extract_rust.py --fx               :: hit marker / headshot sounds
python tools\extract_rust.py --projectiles      :: arrow, nail and rocket models
python tools\extract_rust_fx.py                 :: rocket and grenade explosion effects
python tools\extract_rust.py --materials        :: material names per mesh
python tools\extract_rust.py --controllers      :: first-person clips through each viewmodel's Animator
python tools\extract_rust.py --sound-defs       :: sounds the animations trigger
python tools\extract_rust.py --effect-sounds    :: sounds behind animation effect events
```
 Other options: `--only data` (just the stats), `--force` (redo with `--all`),
`--folder "<Rust folder>" --prefab <name>` for a gun that isn't in the map yet.

After a Rust update, re-run the extraction for the guns you use, then rebuild.

## 5. Build the mod

Once per machine, before the first build, hide the stock BO3 wall-buy chalk outlines of the guns the mod replaces
(the mod draws its own Rust outline on each wall):

```bat
python tools\modtools_chalk_blank.py --apply
```

This edits your Mod Tools' `texture_assets\t7_zombies.gdt` (only the `i_t7_zm_chalk_buy_*_c` image entries of
replaced guns now point at a transparent image it writes next to them) and keeps the original as
`t7_zombies.gdt.bo3_rust_orig`; `--restore` puts it back, `--status` shows what is applied. The game's own copy of
those images can't be overridden otherwise, because the Mod Tools define the same names. If gdtdb also scans a
second Black Ops III folder (`build\logs\gdtdb.log` lists every asset twice), add `--also "<that folder>"`.
Without it the build still works; the old BO3 outline just shows next to the Rust one (the build log says so).

```bat
python tools\build.py
```

It converts each weapon in `mod\weapons\*.json` (textures, viewmodel, arms and anims, sounds, a GDT cloned from
your own Mod Tools' stock entries), generates the weapon pools from `mod\weapon_map.json`, copies everything into
`<BO3>\mods\bo3_rust\`, and runs the Mod Tools' `gdtdb` and linker. It never starts the game. Logs go to
`build\logs\`. A clean link ends with no errors (the Mod Tools print thousands of harmless `Duplicate` asset-db
lines; ignore them).

Options: `--no-link` (stop before the Mod Tools), `--only-weapon rust_sar`, `--mod-name <name>` (build a separate
test copy), `--stage-only` (convert into build/ only, safe while the game runs).

## 6. Play

Steam > Black Ops III > Properties > Launch Options:

```
+set fs_game bo3_rust +devmap zm_factory
```

`zm_factory` is The Giant. The pack works on every Treyarch zombies map you have installed; swap in its name:

| Map | Name | Map | Name |
| --- | --- | --- | --- |
| Shadows of Evil | `zm_zod` | Der Eisendrache | `zm_castle` |
| The Giant | `zm_factory` | Zetsubou No Shima | `zm_island` |
| Gorod Krovi | `zm_stalingrad` | Revelations | `zm_genesis` |

(Zombies Chronicles maps have their own names, such as `zm_prototype`, `zm_asylum`, `zm_moon`, `zm_tomb`.)

Add toggles from the table below to the same line, for example `+set bo3_rust_box both`.
Clear the launch options to play normal BO3 again.

Workshop custom maps can't be played with the mod: BO3 won't load a mod and a usermap together. The pack would have
to be built into the map, the way `tools/make_testmap.py` does for the test map, which needs the map's source.

For testing, this line gives you a Rust gun on spawn and shows script errors:

```
+set fs_game bo3_rust +set bo3_rust_test 1 +set developer 2 +devmap zm_factory
```

## Toggles

Set them on the launch line (`+set <dvar> <value>`) or in the console (`~`) while playing.

**Weapon pack**

| Dvar | Values (default first) | What it does | When it applies |
| --- | --- | --- | --- |
| `bo3_rust_walls` | `rust` / `bo3` | Wall buys are Rust guns, or the stock BO3 guns (`bo3` also keeps the stock starting pistol) | at map load: put it on the launch line, or set it in the console and restart the map (F9) |
| `bo3_rust_box` | `rust` / `both` / `bo3` | Mystery Box gives only Rust guns, Rust + BO3 guns, or the stock box | live (re-read every second) |
| `bo3_rust_box_specials` | `0` / `1` | default `0`: a Rust box gives only Rust weapons; `1` keeps the map's wonder weapons and equipment (Ray Gun, Monkey Bombs) in it | live |
| `bo3_rust_recoil` | `1` / `0` | Rust recoil on Rust guns (`0` = off) | live |
| `bo3_rust_recoil_style` | `classic` / `new` | `classic`: Rust's classic recoil, with the fixed spray pattern on the AK, LR-300, MP5, Thompson and Custom SMG; `new`: Rust's newer random "no pattern" recoil | live (every shot) |
| `bo3_rust_recoil_scale` | `1.0` / any number | Multiplies every Rust gun's recoil kick (pitch and yaw, hip and aiming); `1.0` = exact Rust, `0.5` = half, `0` = none | live (every shot) |
| `bo3_rust_headshots` | `bo3` / `rust` | `bo3`: Rust guns take BO3 zombies' hit-location damage of the BO3 gun they replace (e.g. AK = KN-44 head x4, Bolt = Locus head x9, chest/abdomen x7; table in the build log, data in `mod/bo3_hit_multipliers.json`); `rust`: Rust's own head x1.1 only | live (every hit) |
| `bo3_rust_wall_models` | `1` / `0` | Wall guns show on the wall before you buy them; `0` = stock BO3 (only the chalk until bought) | at map load |
| `bo3_rust_drop` | `1` / `0` | Bows, crossbow and nailgun fly like Rust (velocity, gravity, drag); `0` = no drop, travel time only | live (every shot) |
| `bo3_rust_hitsounds` | `1` / `0` | Rust hit marker and headshot sounds | live |

**Optional extras**

| Dvar | Values (default first) | What it does | When it applies |
| --- | --- | --- | --- |
| `bo3_rust_gums` | empty / `1` | Gobblegum machines are switched off and hidden; `1` keeps them (stock BO3) | at map load |

The mod's `zm_mod.cfg` also binds right mouse to hold-to-aim, like Rust.

**Testing**

| Dvar | Values (default first) | What it does | When it applies |
| --- | --- | --- | --- |
| `bo3_rust_test` | `0` / `1` | Gives the first Rust gun on spawn | on spawn |
| `bo3_rust_debug` | `0` / `1` | All the mod's on-screen debug text: status overlay, log panel and lines, attachment notes, hit readouts, tracer lines (off by default) | live |
| `bo3_rust_panel` | `1` / `0` | Mod log panel, top left (F8 toggles it); only shows with `bo3_rust_debug 1` | live |
| `bo3_rust_testmap_points` | number | Test map `zm_rust_test` only: starting points (default in `testmap/README.md`) | at map load |
| `bo3_rust_testmap_rounds` | `1` / empty | Test map only: `1` keeps normal rounds; default is no rounds, just the stationary test zombies | at map load |

## Logs and testing keys

The Steam build of BO3 ignores `logfile`, so it writes no console log. To get one, start this before launching
the game and leave it running:

```bat
python tools\bo3_console.py
```

It records the game's console text from Windows' debug output into `build\logs\bo3_console_<date>.txt` and only
listens (it doesn't touch the game). Read the useful parts with `python tools\read_log.py`.

In game: **F8** shows/hides the mod's log panel, **F9** restarts the map, **F10** quits straight away,
**F11** tries to dump the console to `bo3_rust_console.txt`.

## Troubleshooting

- **`doctor.py` can't find BO3 or Rust:** set `BO3_DIR` / `RUST_DIR` in `.env`.
- **Linker can't find Mod Tools files:** Mod Tools are in the separate `... 455130` folder; run `tools\link_modtools.ps1`.
- **Wall buys are still BO3 guns:** check `bo3_rust_walls` isn't `bo3`, and that the map has the wall buy you expect
  (see `docs/WEAPON_MAP.md`). The overlay's status line shows what the mod found.
- **Box gives BO3 guns in `rust` mode:** expected until at least four Rust box guns are built.
- **No Rust sounds:** run `python tools\extract_rust.py --fx` and re-extract the gun, then rebuild.
- **The mod doesn't load:** launch options must include `+set fs_game bo3_rust` and the mod folder must exist under
  `<BO3>\mods\bo3_rust\`. Rebuild and check `build\logs\` for linker errors.

## Before you push (contributors)

```bat
python tools\check_repo.py
```

It fails if anything under `reference/` or `build/`, any binary, or any game/media file is tracked or staged.
Never commit `.env`, extracted files, the built mod, or third-party apps.
