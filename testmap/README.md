# Test map: zm_rust_test

A flat test map for bo3-rust: a wall buy for every Rust gun, one mystery box, 500,000 points (topped back up
whenever you drop below half), and stationary zombies at 10, 25, 50 and 100 m for testing damage and hit sounds.

Everything in Git is our own text: `tools/make_testmap.py` writes the Radiant map, and this folder holds the
usermap scripts and zone. The compiled map (`.d3dbsp`, `.ff`) never goes in the repo.

## Layout

- You spawn at the centre facing down the range. The floor has a 128-unit grid (about 3.25 m per square).
- Range (in front of you): one zombie at each of 10 / 25 / 50 / 100 m. They can't move or attack and never die.
  Every hit shows `<distance>: <damage> <hit location> <weapon>` under the crosshair.
- Gallery (behind you): two rows of panels, one wall buy per panel, every Rust gun in `mod/weapon_map.json`
  in that file's order (pistols and SMGs on the left, rifles and the rest on the right).
  Guns that aren't built yet are left off, so new guns show up without recompiling the map. There's no chalk
  drawing: walk along the panels and the prompt shows the gun's name and price.
- Mystery box at the far end of the gallery. It follows `bo3_rust_box` like everywhere else.

## Build

1. `python tools/make_testmap.py` (writes `map_source\zm\zm_rust_test.map` and `usermaps\zm_rust_test\` into the BO3 folder).
2. Mod Tools Launcher: pick `zm_rust_test`, tick **Compile BSP**, **Light** and **Link**, then **Build**.
   Re-run step 1 and 2 only if `mod/weapon_map.json` gets a new Rust gun or the layout changes.
3. Build the mod as usual (`python tools/build.py`).

## Play

Load the bo3_rust mod, then start the custom map `zm_rust_test`. Launch-line options:

| Dvar | Default | Meaning |
| --- | --- | --- |
| `bo3_rust_testmap_points` | `500000` | points you start with and get topped back up to |
| `bo3_rust_testmap_rounds` | `0` | `1` = normal zombie rounds as well |

All the normal bo3-rust dvars (`bo3_rust_box`, `bo3_rust_walls`, ...) work here too. `bo3_rust_walls bo3` has no
effect on this map's gallery, since its wall buys name Rust guns directly.
