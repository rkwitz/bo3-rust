# bo3-rust

Black Ops III Zombies played with the guns from Rust: Rust guns on the wall buys, a Rust-only Mystery Box,
Rust recoil, sounds, hit markers and movement, with Black Ops II-style zombies rules (perks, rounds, box).

> **This repository contains no game files.** No Treyarch/Activision or Facepunch models, textures, sounds,
> animations, stats tables or code are in it. The tools here read **your own** installs of Black Ops III and Rust
> and build the mod on your PC. What they make is yours alone: please don't upload or share the built mod.
> Play offline / solo or with friends in private lobbies only.

## Features

- **Wall buys become Rust guns.** Every BO3 wall buy is swapped for its closest Rust counterpart
  ([docs/WEAPON_MAP.md](docs/WEAPON_MAP.md)). Switch back to the stock BO3 wall guns with `bo3_rust_walls bo3`.
- **Mystery Box from Rust.** The box gives only Rust guns by default. `bo3_rust_box both` mixes Rust and BO3 guns,
  `bo3_rust_box bo3` gives the stock box. You can change it in the console mid-game.
- **Rust gun feel.** Rust's own recoil patterns applied per shot, Rust gun sounds, hit marker and headshot sounds,
  and Rust's centre-dot crosshair.
- **Rust movement** (in progress). Rust walk/run/crouch speeds, jump and gravity (`bo3_rust_movement bo3` for stock movement).
- **BO2-style zombies.** Perk limit, box and power-up behaviour, pacing (in progress, see the roadmap).

Every toggle is listed in [SETUP.md](SETUP.md#toggles). Progress is in [docs/ROADMAP.md](docs/ROADMAP.md).

## Build it yourself

Full step-by-step guide: **[SETUP.md](SETUP.md)**. Short version, from a fresh clone on Windows:

```bat
pip install pillow lz4
python tools\doctor.py                               :: check games, Mod Tools and apps
python tools\extract_rust.py --weapon semi_auto_rifle :: one gun at a time (~12 min each), or --all
python tools\extract_rust.py --fx                    :: hit marker / headshot sounds
python tools\build.py                                :: builds and links mods\bo3_rust
```

Then set Steam's launch options for Black Ops III to `+set fs_game bo3_rust +devmap zm_factory` and play.

You need: Windows 10/11, **Black Ops III** + **Black Ops III Mod Tools** (free, Steam > Library > Tools),
**Rust** installed, Python 3.10+, Blender 4.2+, and AssetStudioModCLI. [SETUP.md](SETUP.md) has links.

## Status

Working in game: the Rust Semi-Automatic Rifle on the Sheiva wall buy, with the wall swap toggle, script recoil,
the dot crosshair and the debug overlay. Rust sounds, arms/animations and movement are being tested. Until at least
four Rust guns are built, `bo3_rust_box rust` behaves like `both` so the box isn't empty.
The other guns are mapped in `mod/weapon_map.json` and switch on as each one goes through the
conversion pipeline (`python tools\weapon_map.py` shows what's built, extracted and still to do).

## Folder layout

| Path | What goes there | In Git? |
| --- | --- | --- |
| `mod/` | Our GSC/CSC scripts, zone files, weapon map and per-weapon JSON for the BO3 mod | Yes |
| `tools/*.py` | Our build and extraction scripts ([tools/README.md](tools/README.md)) | Yes |
| `tools/<App>/` | Third-party apps (AssetStudio, AssetRipper, Cpp2IL), downloaded by you | Never |
| `reference/` | Files extracted from your games (Rust models, textures, sounds, anims, stats) | Never |
| `build/` | Generated mod files and build logs | Never |
| `docs/` | Roadmap, weapon map, how things work | Yes |

Before pushing, run `python tools\check_repo.py`: it fails if any game file or generated output is tracked.

## License

Our own code and docs only. Black Ops III, its Mod Tools and Rust belong to their owners. This project is not
affiliated with or endorsed by Activision, Treyarch or Facepunch Studios.
