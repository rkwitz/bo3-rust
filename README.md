# bo3-rust: Rust Weapon Pack for Black Ops III Zombies

Rust's guns in Black Ops III Zombies, on any Treyarch zombies map. Every wall buy becomes its closest Rust gun and
the Mystery Box hands out Rust guns, with Rust's own recoil patterns, gunshot and reload sounds, arms and
animations. Everything else about BO3 stays stock unless you turn on an optional extra.

> **This repository contains no game files.** No Treyarch/Activision or Facepunch models, textures, sounds,
> animations, stats tables or code are in it. The tools here read **your own** installs of Black Ops III and Rust
> and build the pack on your PC. What they make is yours alone: please don't upload or share the built mod.
> Play offline / solo or with friends in private lobbies only.

## The weapon pack

- **Works on any map's wall buys.** Nothing is placed by hand: when a map loads, each BO3 wall buy is swapped for
  its Rust counterpart from [docs/WEAPON_MAP.md](docs/WEAPON_MAP.md), so it works on every stock and DLC zombies map.
  `bo3_rust_walls bo3` gives you the stock wall guns back.
- **Mystery Box from Rust.** `bo3_rust_box rust` (default) gives only Rust guns, `both` mixes Rust and BO3 guns,
  `bo3` is the stock box. You can switch it from the console mid-game.
- **Rust gun feel.** Rust's recoil pattern per shot (`bo3_rust_recoil 0` for BO3 kick), Rust gun sounds, Rust
  hit marker and headshot sounds (`bo3_rust_hitsounds 0` for BO3's).

## Optional extras

Separate from the pack, each behind its own toggle ([SETUP.md](SETUP.md#toggles) has the full list):

| Extra | Toggle |
| --- | --- |
| No Gobblegums: every gum machine is switched off and hidden ([docs/BO2_FEEL.md](docs/BO2_FEEL.md)) | `bo3_rust_gums 1` keeps them |
| Rust centre-dot crosshair instead of BO3's | `bo3_rust_crosshair 0` turns it off |
| Hold right mouse to aim, like Rust | set by the mod's `zm_mod.cfg` |
| Test map `zm_rust_test`: every Rust gun on a wall, the box, stationary target zombies ([testmap/](testmap/README.md)) | built separately |

## Build it yourself

Full step-by-step guide: **[SETUP.md](SETUP.md)**. Short version, from a fresh clone on Windows:

```bat
pip install pillow lz4
python tools\doctor.py                  :: check games, Mod Tools and apps
python tools\extract_rust.py --all      :: pull the Rust guns from your Rust install (resumable, a few hours)
python tools\extract_rust.py --fx       :: hit marker / headshot sounds
python tools\build.py                   :: builds and links mods\bo3_rust
```

Then set Steam's launch options for Black Ops III to `+set fs_game bo3_rust +devmap zm_factory` (or any zombies
map) and play.

You need: Windows 10/11, **Black Ops III** + **Black Ops III Mod Tools** (free, Steam > Library > Tools),
**Rust** installed, Python 3.10+, Blender 4.2+, and AssetStudioModCLI. [SETUP.md](SETUP.md) has links.

## Which maps

- **Treyarch maps (base game and DLC):** yes, load them with the mod as above.
- **Workshop custom maps:** not yet. BO3 can't run a mod and a custom map at the same time, so the pack has to be
  built into the map itself. That's how the test map gets it (`tools/make_testmap.py` bundles the pack into the
  usermap), and it needs the map's source files, which most workshop maps don't ship.

## Status

Built so far (14): Semi-Automatic Pistol, Revolver, Python Revolver, Custom SMG, Thompson, MP5A4,
Semi-Automatic Rifle, Assault Rifle, LR-300, M249, Pump Shotgun, Spas-12, Double Barrel and Waterpipe. The rest of
the guns in `mod/weapon_map.json` switch on as each one goes through the conversion pipeline
(`python tools\weapon_map.py` shows what's built, extracted and still to do). Progress is in
[docs/ROADMAP.md](docs/ROADMAP.md).

## Folder layout

| Path | What goes there | In Git? |
| --- | --- | --- |
| `mod/` | Our GSC/CSC scripts, zone files, weapon map and per-weapon JSON | Yes |
| `testmap/` | Scripts and zone for the `zm_rust_test` test map | Yes |
| `tools/*.py` | Our build and extraction scripts ([tools/README.md](tools/README.md)) | Yes |
| `tools/<App>/` | Third-party apps (AssetStudio, AssetRipper), downloaded by you | Never |
| `reference/` | Files extracted from your games (Rust models, textures, sounds, anims, stats) | Never |
| `build/` | Generated mod files and build logs | Never |
| `docs/` | Roadmap, weapon map, how things work | Yes |

Before pushing, run `python tools\check_repo.py`: it fails if any game file or generated output is tracked.

## License

Our own code and docs only. Black Ops III, its Mod Tools and Rust belong to their owners. This project is not
affiliated with or endorsed by Activision, Treyarch or Facepunch Studios.
