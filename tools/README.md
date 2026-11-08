# tools/

Our scripts sit directly in here and are committed. Third-party apps go in their own subfolder
(`tools/AssetRipper/`, `tools/AssetStudio/`, ...) and are gitignored. `doctor.py` also finds apps in the shared `game_modding/tools/<App>/` folder.

- `doctor.py` — checks games, Mod Tools and apps. Run it first.
