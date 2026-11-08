# mod/

Source for the BO3 mod. `tools/build.py` (coming in M1) copies this into
`<BO3_DIR>\mods\<MOD_NAME>\` and runs the Mod Tools linker.

Planned layout, mirroring a BO3 mod folder:

- `zone_source/` — `.zone` file listing what gets linked
- `scripts/zm/` — GSC/CSC: wall buy swap, box pool, toggles, BO2-feel tweaks
- `gamedata/weapons/zm/` — weapon tables (`*.csv`) for wall buys and box
- `source_data/` — our `.gdt` text for weapon and model entries (points at files in `reference/`, never contains them)
