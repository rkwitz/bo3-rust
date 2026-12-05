# Notes for coding agents

Read `README.md`, then `SETUP.md`, then `docs/ROADMAP.md` and `docs/WEAPON_MAP.md`.

- Black Ops III Zombies mod built with the official BO3 Mod Tools (APE, Radiant, linker). Scripts are GSC/CSC.
- Never commit game files or anything derived from them: nothing under `reference/`, no Rust or BO3 models,
  textures, sounds, animations, `.ff`, `.xpak`, `.xmodel_bin`, `.xanim_bin`, `.iwi`, exported images or audio.
  Only our text (scripts, zone files, CSV tables, GDT text, docs) and our tools go in Git.
- Third-party apps live in `tools/<App>/` and are gitignored; pin their versions in `versions.json`, don't vendor them.
- The BO3 install path comes from `.env` (`BO3_DIR`), never hard-coded. Same for `RUST_DIR`.
- The mod must build from a fresh clone plus the user's own game installs: `python tools/doctor.py` first,
  then `python tools/build.py`. `setup.bat` / `tools/setup.py` runs the whole chain; keep it in step when a new
  extraction pass or build prerequisite is added.
- Offline / private lobbies only. Never touch online services or anti-cheat.
- Run `python tools/check_repo.py` before any commit you intend to push; it must print `ok`.
