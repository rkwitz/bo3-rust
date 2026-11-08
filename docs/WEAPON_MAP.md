# Weapon map (draft, needs Ryan's review)

Closest Rust counterpart for each BO3 Zombies wall buy. Pick by role first (starter pistol, burst,
SMG, AR, DMR, shotgun), then fire rate and feel.

Internal names come from the Mod Tools' `share/raw/gamedata/weapons/zm/zm_levelcommon_weapons.csv`; the
"Wall buy" column is whether the Mod Tools ship a wall buy prefab for it
(`map_source/_prefabs/zm/zm_core/spawnable_weapon_*.map`). The `_zm` suffix is added by the game
(`ar_marksman` -> `ar_marksman_zm`). Stock maps' own weapon tables live in their fastfiles and aren't in the
Mod Tools, so map-specific wall buys get added when we start on each map.

The M14 is not here: in the Mod Tools it only exists as the multiplayer loot weapon `ar_m14`, with no zombies
version, so there's no M14 wall buy to replace.

| BO3 wall buy | Internal name | Wall buy | Class | Rust replacement | Why |
| --- | --- | --- | --- | --- | --- |
| MR6 (starting pistol) | `pistol_standard` | start weapon | Pistol | Semi-Automatic Pistol | Basic semi-auto sidearm |
| RK5 | `pistol_burst` | yes | Burst pistol | Python Revolver | Strong sidearm upgrade |
| L-CAR 9 | `pistol_fullauto` | yes | Auto pistol | M92 Pistol | Fast-firing pistol |
| Kuda | `smg_standard` | yes | SMG | Custom SMG | Starter SMG |
| VMP | `smg_versatile` | yes | SMG | Thompson | Mid SMG, heavier hits |
| Vesper | `smg_fastfire` | yes | SMG (fast) | MP5A4 | Highest fire rate SMG |
| Pharo | `smg_burst` | box only | Burst SMG | Prototype 17 | Fast handgun-class, closest burst feel |
| KRM-262 | `shotgun_pump` | yes | Pump shotgun | Pump Shotgun | Direct match |
| Olympia | not in Mod Tools zm tables | no | Double barrel | Double Barrel Shotgun | Direct match, only if a map has it |
| M8A7 | `ar_longburst` | yes | Burst/DMR rifle | M39 Rifle | Burst-ish precision rifle |
| Sheiva | `ar_marksman` | yes | Semi DMR | Semi-Automatic Rifle (`rust_sar`) | Semi-auto rifle. M1 target |
| KN-44 | `ar_standard` | yes | AR | Assault Rifle (AK) | Standard AR |
| ICR-1 | `ar_accurate` | box only | AR (accurate) | LR-300 | Accurate AR |
| HVK-30 | `ar_cqb` | yes | AR (fast) | HMLMG | Fast full-auto |
| Bowie Knife | `bowie_knife` | yes | Melee | Combat Knife | Direct match |

## Box-only Rust guns
SKS (for now), Eoka Pistol, Revolver, Waterpipe Shotgun, Spas-12, M4 Shotgun, Bolt Action Rifle, L96, M249,
Crossbow, Compound Bow, Nailgun, Multiple Grenade Launcher, Rocket Launcher, Flamethrower, Minigun.
