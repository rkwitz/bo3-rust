# BO2 feel (ROADMAP M4)

The mod plays BO3 zombies with BO2's rules. Only behaviour changes: no BO2 models, sounds or HUD art are used.
Movement is not part of this: it's Rust movement (M5, `_rust_movement.gsc`).

Script: `mod/scripts/zm/_bo3_rust_bo2.gsc`, started from `bo3_rust_wallbuys::init_all_modules()`.

## Toggles

| Dvar | Values | Default |
|---|---|---|
| `bo3_rust_feel` | `bo2` = the rules below, `bo3` = stock BO3 rules | `bo2` |
| `bo3_rust_gums` | `1` = keep Gobblegum machines in bo2 mode | off |
| `bo3_rust_aat` | `1` = keep Alternate Ammo Types and repacking in bo2 mode | off |

Set them on the launch line, for example `+set bo3_rust_feel bo3`. They're read once when the map starts.

## What changes

The numbers come from comparing the stock BO3 scripts that ship with the Mod Tools (`share/raw/scripts/zm`)
with the BO2 scripts (`maps/mp/zombies/_zm*.gsc`). We don't copy either game's scripts, only these values.

| Rule | BO3 stock | BO2 (what the mod uses) | Where |
|---|---|---|---|
| Zombie speed ramp (`zombie_move_speed_multiplier`) | 4 per round | 8 per round | `_zm.gsc` init_levelvars |
| Spawn delay | 2 / 1.5 / 0.89 / 0.67 s for 1-4 players, x0.95 per round, floor 0.1 | 2 s for any player count, x0.95 per round, floor 0.08 | BO3 `get_zombie_spawn_delay`, BO2 `round_think` |
| Juggernog health | 100 + 100 = 200 | 160 | `zombie_perk_juggernaut_health` |
| Perk limit | 4 | 4 (forced, so nothing raises it) | `level.perk_purchase_limit` |
| Gobblegum machines | on | switched off and hidden | BO2 had none |
| Alternate Ammo Types | on, repack for 2500 | off, no repacking | BO2 PaP was a single upgrade |

The speed ramp is the biggest change. A zombie's speed is a random roll from `round x multiplier` to that plus 35:
up to 35 walks, up to 70 runs, above that sprints. Runners can show up from round 1 in both games, but with BO2's 8 sprinters
start on round 5, and with BO3's 4 not until round 10.

## Already the same in both games

Zombie health (150, +100 a round to round 9, then x1.1), zombies per round (24 + 6 per extra player, scaled by round),
points (50 a kill, +50 headshot, +80 knife, 10 a hit), perk prices (Jugg 2500, Speed Cola 3000, Double Tap 2000,
Quick Revive 1500 / 500 solo, Stamin-Up 2000, Deadshot 1500, Mule Kick 4000), power-up drops (every 2000 points,
growing x1.14, max 4 a round), box cost 950 and the teddy bear odds (safe for the first 4 pulls, then rising),
10 s between rounds.

## Not done yet

- HUD: BO3's zombies HUD is Lua, not GSC. Moving the round counter and points toward BO2's layout needs a Lua HUD
  override in the mod. That's planned separately.
- Perk machine locations on The Giant are still random (BO3 behaviour).
