# mod/

Source for the BO3 mod. `tools/build.py` copies this into `<BO3_DIR>\mods\<MOD_NAME>\`, generates the
weapon assets, and runs the Mod Tools linker.

Planned layout, mirroring a BO3 mod folder:

- `zone_source/` — `.zone` file listing what gets linked
- `scripts/zm/` — GSC/CSC: wall buy swap, box pool, toggles, BO2-feel tweaks
- `gamedata/weapons/zm/` — weapon tables (`*.csv`) for wall buys and box
- `weapons/<name>.json` — one Rust weapon each: which stock entries to clone from your Mod Tools install, our stat
  overrides, and how to convert/line up the Rust viewmodel. `build.py` writes the real `.gdt` into the build, not here.
