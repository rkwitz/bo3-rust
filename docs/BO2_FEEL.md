# No Gobblegums (ROADMAP M4)

M4 started as "BO2 feel". Ryan decided (2026-11-09) to keep BO3's own rules for rounds, perks, the box,
Pack-a-Punch, Alternate Ammo Types and the HUD, and to remove only Gobblegums.

Script: `mod/scripts/zm/_bo3_rust_bo2.gsc` (the file keeps its old name), started from
`bo3_rust_wallbuys::init_all_modules()`.

## What it does

Every Gobblegum machine on the map is switched off and hidden: no prompt, no model, no light. Fire sale would bring
machines back, so the script puts them away again within a second. With no machine nobody can get a gum.

The map turns Gobblegums on in a script that runs on both the server and the client, and the gum systems set up
networked fields from that. Turning Gobblegums off in the mod's server script alone would make the two sides disagree,
so the machines are switched off instead.

## Toggle

| Dvar | Values | Default |
|---|---|---|
| `bo3_rust_gums` | `1` = keep the Gobblegum machines (stock BO3) | machines removed |

Set it on the launch line, for example `+set bo3_rust_gums 1`. It's read once when the map starts.
