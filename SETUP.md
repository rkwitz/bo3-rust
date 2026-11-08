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
| Blender-CoD add-on | Exporting `.xmodel_export` / `.xanim_export`, the formats BO3's APE imports | https://github.com/CoDEmanX/blender-cod | Blender add-on |
| Cast add-on for Blender | Importing reference rigs/anims (e.g. BO3 viewmodel arms) to line Rust guns up against | https://github.com/dtzxporter/cast/releases | Blender add-on |
| BO3 Enhanced (optional, recommended) | Community security and stability patch for playing modded BO3 | https://github.com/shiversoftdev/BO3Enhanced/releases | per its readme |

Install both Blender add-ons under `Edit > Preferences > Add-ons > Install from Disk`.

## Paths

If `doctor.py` can't find a game, copy `.env.example` to `.env` and fill in the folder.
