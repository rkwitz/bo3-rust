# tools/

Our scripts sit directly in here and are committed. Third-party apps go in their own subfolder
(`tools/AssetRipper/`, `tools/AssetStudio/`, ...) and are gitignored. `doctor.py` also finds apps in the shared `game_modding/tools/<App>/` folder.

- `setup.py` — the one-command setup behind `setup.bat`: packages, AssetStudioModCLI download, doctor, every
  extraction step for the pack's guns (one at a time, resumable), chalk step, build. `--check` only checks.
- `doctor.py` — checks games, Mod Tools and apps. Run it first.
- `check_repo.py` — fails if any game file, binary or generated output is tracked or staged. Run it before pushing.
- `link_modtools.ps1` — links Mod Tools into the BO3 folder when Steam installed them in a separate `... 455130` folder.
- `extract_rust.py` — pulls one Rust gun out of the bundles with AssetStudioModCLI into `reference/rust/<weapon>/`:
  meshes (OBJ per part/LOD), rigs (FBX), textures (PNG), sounds (WAV) and `weapon_data.json` (recoil, fire rate,
  mag, reload, damage, velocity, aim cone/sway, ADS/punch). `python tools/extract_rust.py --weapon semi_auto_rifle`.
  Also the first-person inputs: the gun's viewmodel AnimationClips and Avatar, Rust's arms (`new_hands`), and the
  viewmodel rig (camera offset and iron sight eye/target points from the prefab, in `weapon_data.json`).
  `--all` runs every gun in its `KNOWN` table (the guns in `docs/WEAPON_MAP.md`); `--fx` pulls the shared hit marker
  and headshot sounds into `reference/rust/fx/`. For guns not in `KNOWN` pass `--folder "<Rust folder>" --prefab
  <prefab name>`; `--only data` for just the stats. About 12 minutes per gun and a few GB of RAM (it reloads Rust's
  multi-GB bundles several times). Reads Rust only; output stays in gitignored `reference/`.
- `xbin.py` — reads BO3 `.xmodel_bin` / `.xanim_bin` (the Mod Tools' compiled models and anims: `*LZ4*` + an LZ4 block
  of the binary export format) and reads/writes `.xmodel_export` / `.xanim_export` text. Pure Python (uses `lz4` if
  installed). `python tools/xbin.py info <file>` lists bones, materials, parts.
- `blender_bo3_reference.py` — Blender script: loads BO3 models (bin or export) posed by an xanim frame, e.g. the
  warrior viewhands + AP9 + our converted gun, saves a .blend and renders a side view for checking alignment.
- `blender_rust_viewmodel.py` — Blender script used by `build.py`: Rust viewmodel FBX -> BO3 `.xmodel_export`
  (axes, ×39.37 inches, CoD winding/UVs, tag bones, lined up with the AP9 grip and bore).
- `build.py` — builds the mod: converts each weapon in `mod/weapons/*.json` (textures -> .tif, viewmodel ->
  xmodel_export, GDT cloned from your Mod Tools' stock entries + our overrides), copies into
  `<BO3_DIR>\mods\<MOD_NAME>\`, runs `gdtdb /update` and `linker_modtools.exe`. `--no-link` stops before the Mod Tools.
- `sounds.py` — stdlib WAV mixer used by `build.py`: layers Rust's gunshot parts into one file per variant and
  places reload parts at the borrowed anim's notetracks; writes 16-bit 48 kHz (the linker rejects other rates).
- `unity_anim.py` — decodes Unity AnimationClips (streamed/dense/constant curves, bindings, Avatar paths and bind
  pose) from AssetStudio JSON dumps into per-frame bone transforms.
- `blender_dump_skinned.py` — Blender script: dumps skinned meshes (up to 4 weights) and armature rest poses to JSON.
- `rust_viewmodel.py` — Rust arms + gun + Rust clips -> BO3 viewmodel xmodel, skeleton xmodel and xanims
  (used by `build.py` for weapons with a `rust_anims` section).
- `read_log.py` — finds the newest BO3 console log (the mod's `zm_mod.cfg` turns on `logfile 2`) and prints script
  errors, bo3-rust lines and sound / missing-asset warnings. `--all` for the whole log, `--list` for every log.
