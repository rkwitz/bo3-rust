# Weapon map

Generated from `mod/weapon_map.json` by `python tools/weapon_map.py --docs`. Edit the JSON, not this file.

Closest Rust gun for every BO3 zombies gun, picked by role first (pistol, SMG, AR, DMR, shotgun, LMG, sniper,
launcher), then fire rate and feel. A Rust gun only shows up in game once it's built
(`mod/weapons/<name>.json`); until then that wall keeps its BO3 gun.

## Wall buys and counterparts

| BO3 gun | Internal name | Wall buy | Rust replacement | Built | Why |
| --- | --- | --- | --- | --- | --- |
| MR6 | `pistol_standard` | start weapon | Semi-Automatic Pistol (`rust_sap`) | not yet | Basic semi-auto sidearm |
| RK5 | `pistol_burst` | yes | Python Revolver (`rust_python`) | not yet | Strong sidearm upgrade |
| L-CAR 9 | `pistol_fullauto` | yes | M92 Pistol (`rust_m92`) | not yet | Fast-firing pistol |
| Bloodhound | `pistol_revolver38` | box only | Revolver (`rust_revolver`) | not yet | Revolver for revolver |
| Rift E9 | `pistol_energy` | box only | High Caliber Revolver (`rust_hcrevolver`) | not yet | Hard-hitting special pistol |
| M1911 | `pistol_m1911` (unverified) | start weapon | Semi-Automatic Pistol (`rust_sap`) | not yet | Chronicles start pistol |
| Mauser C96 | `pistol_c96` (unverified) | box only | Prototype 17 (`rust_p17`) | not yet | Fast semi pistol |
| Kuda | `smg_standard` | yes | Custom SMG (`rust_csmg`) | not yet | Starter SMG |
| VMP | `smg_versatile` | yes | Thompson (`rust_thompson`) | not yet | Mid SMG, heavier hits |
| Vesper | `smg_fastfire` | yes | MP5A4 (`rust_mp5`) | not yet | Highest fire rate SMG |
| Pharo | `smg_burst` | box only | Prototype 17 (`rust_p17`) | not yet | Fast handgun-class, closest burst feel |
| Weevil | `smg_capacity` | box only | Custom SMG (`rust_csmg`) | not yet | Big-mag SMG |
| Bootlegger | `smg_sten` | yes | Thompson (`rust_thompson`) | not yet | Old-style, slower SMG |
| M1927 | `smg_thompson` | yes | Thompson (`rust_thompson`) | not yet | Direct match |
| MP40 | `smg_mp40` | yes | MP5A4 (`rust_mp5`) | not yet | German SMG for German SMG |
| PPSh-41 | `smg_ppsh` | box only | MP5A4 (`rust_mp5`) | not yet | Very fast SMG |
| AK-74u | `smg_ak74u` (unverified) | yes | Custom SMG (`rust_csmg`) | not yet | Compact SMG |
| Sheiva | `ar_marksman` | yes | Semi-Automatic Rifle (`rust_sar`) | yes | Semi-auto rifle (M1, built) |
| M8A7 | `ar_longburst` | yes | M39 Rifle (`rust_m39`) | not yet | Burst-ish precision rifle |
| KN-44 | `ar_standard` | yes | Assault Rifle (`rust_ak`) | not yet | Standard AR |
| ICR-1 | `ar_accurate` | yes | LR-300 Assault Rifle (`rust_lr300`) | not yet | Accurate, low-recoil AR |
| HVK-30 | `ar_cqb` | yes | HMLMG (`rust_hmlmg`) | not yet | Fast full-auto |
| Man-O-War | `ar_damage` | box only | Assault Rifle (`rust_ak`) | not yet | Heavy-hitting AR |
| Peacekeeper MK2 | `ar_peacekeeper` | box only | LR-300 Assault Rifle (`rust_lr300`) | not yet | AR/SMG hybrid |
| FFAR | `ar_famas` | box only | LR-300 Assault Rifle (`rust_lr300`) | not yet | Fast-firing AR |
| M1 Garand | `ar_garand` | box only | SKS (`rust_sks`) | not yet | Classic semi-auto rifle |
| M16 | `ar_m16` (unverified) | yes | M39 Rifle (`rust_m39`) | not yet | Burst rifle |
| M14 | `ar_m14` (unverified) | yes | Semi-Automatic Rifle (`rust_sar`) | yes | Semi-auto rifle |
| Galil | `ar_galil` (unverified) | box only | Assault Rifle (`rust_ak`) | not yet | AK-family AR |
| KRM-262 | `shotgun_pump` | yes | Pump Shotgun (`rust_pump`) | not yet | Direct match |
| Argus | `shotgun_precision` | box only | Double Barrel Shotgun (`rust_db`) | not yet | Slow, hard-hitting shotgun |
| 205 Brecci | `shotgun_semiauto` | box only | Spas-12 Shotgun (`rust_spas12`) | not yet | Semi-auto shotgun |
| Haymaker 12 | `shotgun_fullauto` | box only | M4 Shotgun (`rust_m4`) | not yet | Fastest shotgun |
| Banshii | `shotgun_energy` | box only | Waterpipe Shotgun (`rust_waterpipe`) | not yet | Odd single-shot special |
| Olympia | `shotgun_olympia` (unverified) | yes | Double Barrel Shotgun (`rust_db`) | not yet | Double barrel for double barrel |
| Dingo | `lmg_light` | box only | M249 (`rust_m249`) | not yet | Light LMG |
| Dredge | `lmg_cqb` | box only | HMLMG (`rust_hmlmg`) | not yet | Mobile LMG |
| BRM | `lmg_heavy` | box only | M249 (`rust_m249`) | not yet | Heavy LMG |
| 48 Dredge | `lmg_slowfire` | box only | Minigun (`rust_minigun`) | not yet | Big LMG |
| Locus | `sniper_fastbolt` | box only | Bolt Action Rifle (`rust_bolt`) | not yet | Bolt sniper |
| Drakon | `sniper_fastsemi` | box only | SKS (`rust_sks`) | not yet | Semi-auto sniper |
| SVG-100 | `sniper_powerbolt` | box only | L96 Rifle (`rust_l96`) | not yet | Heavy bolt sniper |
| XM-53 | `launcher_standard` | box only | Rocket Launcher (`rust_rocket`) | not yet | Rocket launcher |
| L4 Siege | `launcher_multi` | box only | Multiple Grenade Launcher (`rust_mgl`) | not yet | Multi-shot launcher |
| NX ShadowClaw | `special_crossbow_dw` | box only | Crossbow (`rust_crossbow`) | not yet | Crossbow |

## Mystery box

Set with the `bo3_rust_box` dvar (`+set bo3_rust_box both` on the launch line, or in the console at any time:
the box picks up a change within a second).

| `bo3_rust_box` | Box gives |
| --- | --- |
| `rust` (default) | Only Rust guns. The map's wonder weapons and equipment (Ray Gun, Monkey Bombs, ...) stay unless `bo3_rust_box_specials 0` |
| `both` | Rust guns and the map's normal BO3 box |
| `bo3` | The map's normal BO3 box |

Rust guns in the box (when built): Revolver, Python Revolver, M92 Pistol, Prototype 17, High Caliber Revolver, Eoka Pistol, Custom SMG, Thompson, MP5A4, Pump Shotgun, Double Barrel Shotgun, Waterpipe Shotgun, Spas-12 Shotgun, M4 Shotgun, Semi-Automatic Rifle, SKS, M39 Rifle, Assault Rifle, LR-300 Assault Rifle, HMLMG, M249, Bolt Action Rifle, L96 Rifle, Crossbow, Compound Bow, Nailgun, Multiple Grenade Launcher, Rocket Launcher, Flame Thrower, Minigun.

The Semi-Automatic Pistol is the starting pistol, so it isn't in the box.

## Walls

`bo3_rust_walls rust` (default) or `bo3`, set before the map loads (wall chalk is placed at map start, so it
can't switch mid-game). The MR6 starting pistol is swapped too.

## Not replaced

Wonder weapons, equipment and melee stay BO3. The Bowie knife wall is a melee buy with its own script, so a
Rust Combat Knife there is a separate job.
