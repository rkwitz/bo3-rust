# tools/

Our scripts sit directly in here and are committed. Third-party apps go in their own subfolder
(`tools/AssetRipper/`, `tools/AssetStudio/`, ...) and are gitignored. `doctor.py` also finds apps in the shared `game_modding/tools/<App>/` folder.

- `doctor.py` — checks games, Mod Tools and apps. Run it first.
- `link_modtools.ps1` — links Mod Tools into the BO3 folder when Steam installed them in a separate `... 455130` folder.
- `extract_rust.py` — pulls one Rust gun out of the bundles with AssetStudioModCLI into `reference/rust/<weapon>/`:
  meshes (OBJ per part/LOD), rigs (FBX), textures (PNG), sounds (WAV) and `weapon_data.json` (recoil, fire rate,
  mag, reload, damage, velocity, aim cone/sway, ADS/punch). `python tools/extract_rust.py --weapon semi_auto_rifle`.
  For guns not in its `KNOWN` table pass `--folder "<Rust folder>" --prefab <prefab name>`; `--only data` for just
  the stats. Takes about 5 minutes and a few GB of RAM. Reads Rust only; output stays in gitignored `reference/`.
