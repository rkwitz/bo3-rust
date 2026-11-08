# bo3-rust

Black Ops III Zombies with a Black Ops II feel, played with the guns from Rust.

The plan:

- Every wall buy becomes the closest Rust gun (see [docs/WEAPON_MAP.md](docs/WEAPON_MAP.md)).
- The Mystery Box only hands out Rust guns.
- An option to pull from both pools (Rust and BO3) in the box.
- A toggle to switch wall weapons back and forth between Rust and BO3 guns.
- BO2-style feel: perk limit, box and power-up behaviour, HUD and pacing closer to BO2 (details in
  [docs/ROADMAP.md](docs/ROADMAP.md)).

Progress and plans are in [docs/ROADMAP.md](docs/ROADMAP.md).

> **This repository contains no game files.** No Treyarch/Activision or Facepunch models, textures,
> sounds, animations or code are here. The tools in this repo read **your own** installs of Black Ops III
> and Rust and build the mod on your PC. What they make is yours alone: please don't upload or share it.
> Play offline / solo or with friends in private lobbies only.

## What you need

- **Windows 10 or 11.**
- **Call of Duty: Black Ops III** on Steam, with **Call of Duty: Black Ops III - Mod Tools** (free,
  in your Steam Library under *Tools*).
- **Rust** on Steam, installed and up to date (the extractor reads its asset bundles).
- The free tools listed in [SETUP.md](SETUP.md).

## Status

M1 in progress: the Rust Semi-Automatic Rifle (`rust_sar`) converts and links into a mod (`python tools/build.py`).
Not yet on a wall buy. `python tools/doctor.py` checks that everything this project needs is installed and found.

## Folder layout

| Path | What goes there | In Git? |
| --- | --- | --- |
| `mod/` | Our GSC/CSC scripts, zone files, weapon tables and GDT text for the BO3 mod | Yes |
| `tools/*.py` | Our build and extraction scripts | Yes |
| `tools/<App>/` | Third-party apps (AssetRipper, Cast, etc.), downloaded by you or by `doctor.py` | Never |
| `reference/` | Files extracted from your games (Rust models, textures, sounds, anims; BO3 dumps) | Never |
| `docs/` | How it works, roadmap, weapon map | Yes |

## License

Our own code and docs only. Black Ops III, its Mod Tools and Rust belong to their owners.
