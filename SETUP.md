# Setup

Everything needed to work on bo3-rust, laid out under `Documents\game_modding\bo3-rust`.
Run `python tools\doctor.py` at any point to see what's still missing.

## Games (Steam)

1. **Call of Duty: Black Ops III**, installed and launched once. Usually
   `C:\Program Files (x86)\Steam\steamapps\common\Call of Duty Black Ops III`.
2. **Call of Duty: Black Ops III - Mod Tools**: in Steam, switch the Library filter to include *Tools*,
   find it and install. It installs into the same BO3 folder (adds `bin\`, `mod_tools\`, `share\`,
   `source_data\`, `model_export\`, `zone_source\`). Then launch **Mod Tools Launcher**
   (`bin\modlauncher.exe`) once so it finishes setup.
   If Steam put the Mod Tools in a separate `Call of Duty Black Ops III 455130` folder, run
   `powershell -ExecutionPolicy Bypass -File tools\link_modtools.ps1` to link them into the BO3 folder.
3. **Rust** (Facepunch), installed and updated. Usually
   `C:\Program Files (x86)\Steam\steamapps\common\Rust`. We only read `Bundles\` from it.

## Apps to install (Windows release downloads, not source)

| App | Used for | Get it | Put it in |
| --- | --- | --- | --- |
| Git | Version control and GitHub | https://git-scm.com/downloads | installed |
| Python 3.10+ | Our build/extract scripts (tick **Add python.exe to PATH**) | https://www.python.org/downloads/ | installed |
| AssetRipper (Windows x64 release) | Pulling Rust's weapon models, textures, sounds and animations out of its Unity bundles | https://github.com/AssetRipper/AssetRipper/releases | `tools\AssetRipper\` or shared `game_modding\tools\AssetRipper\` |
| AssetStudio (GUI, net6+ build) | Second extractor, for browsing bundles and anything AssetRipper misses | https://github.com/aelurum/AssetStudio/releases | `tools\AssetStudio\` or shared `game_modding\tools\AssetStudio\` |
| Blender 4.2 or newer (5.x is fine) | Cleaning up Rust meshes, rigging to the BO3 viewmodel skeleton, retargeting anims | https://www.blender.org/download/ | installed |
| Python packages | `pip install pillow lz4` (Pillow for textures; lz4 optional, speeds up reading BO3 *_bin files) | PyPI | installed |
| Cast add-on for Blender (optional) | Not needed by the build. `tools/blender_bo3_reference.py` loads BO3 viewhands/anims straight from the Mod Tools' *_bin files | https://github.com/dtzxporter/cast/releases | Blender add-on |
| BO3 Enhanced (optional, recommended) | Community security and stability patch for playing modded BO3 | https://github.com/shiversoftdev/BO3Enhanced/releases | per its readme |

No Blender add-ons are required: `tools/xbin.py` reads BO3's compiled models/anims and writes `.xmodel_export`, and the Blender
scripts in `tools/` run with `blender --background`. (Blender-CoD isn't used; it doesn't support Blender 5.)

## Paths

If `doctor.py` can't find a game, copy `.env.example` to `.env` and fill in the folder.

## Playing / testing the mod

Steam > Black Ops III > Properties > Launch Options (clear it to play normal BO3):

```
+set fs_game bo3_rust +set bo3_rust_test 1 +set developer 2 +set logfile 2 +devmap zm_factory
```

`zm_factory` is The Giant. `bo3_rust_test 1` hands you the first Rust gun on spawn; `developer 2` shows script
errors; `logfile 2` writes a console log every session. After playing, run `python tools/read_log.py` to see
script errors and bo3-rust messages. Other toggles: `bo3_rust_walls bo3`, `bo3_rust_recoil 0`,
`bo3_rust_hitsounds 0`, `bo3_rust_crosshair 0`, `bo3_rust_movement bo3`, `bo3_rust_debug 0`.

## Logs and testing keys

The Steam build of BO3 doesn't write a console log (it ignores `logfile`). To get one, leave this running while
you play (start it before launching the game):

    python tools/bo3_console.py

It records the game's console text from Windows' debug output into `build/logs/bo3_console_<date>.txt`. It only
listens; it doesn't touch the game process or files. Read it with `python tools/read_log.py`.

In game: F8 shows/hides the mod's log panel (top left: the mod's last lines and the live movement values),
F9 restarts the map, F10 quits straight away, F11 tries to dump the console to `bo3_rust_console.txt`.
