# Roadmap

## M0: Workspace (now)
- [x] Repo layout, .gitignore that keeps every game file out, setup notes
- [x] `tools/doctor.py` checks games, Mod Tools and apps
- [ ] GitHub repo created and first push

## M1: One Rust gun in BO3, end to end
- Extract one Rust gun (Semi-Automatic Rifle) with AssetRipper into `reference/rust/`
- Clean up in Blender, attach to a BO3 viewmodel rig, export `xmodel_export` + basic anims
- Weapon GDT entry (`rust_sar`), link with the Mod Tools, buy it off the Sheiva (`ar_marksman`) wall buy
  (the M14 isn't a zombies wall buy in the Mod Tools)
- Script that build into `tools/build.py` so it's repeatable from a fresh clone

## M2: Wall buys
- Replace every BO3 wall buy with its Rust counterpart from `docs/WEAPON_MAP.md`
- Chalk outlines / hint strings show the Rust gun
- Toggle (mod option / dvar) to switch wall buys between Rust and BO3 guns

## M3: Mystery Box
- Box pool = Rust guns only (default)
- Option for a mixed pool (Rust + BO3)
- Pack-a-Punch versions of Rust guns (camo, name, damage tiers)

## M4: BO2 feel
- Perk limit of 4, BO2-style perk costs and jingles' timing (no BO2 assets, behaviour only)
- No Gobblegums by default; BO2-style power-up drop rate
- Round pacing, zombie health curve and box behaviour tuned to BO2 values
- HUD tweaks (round counter, points) toward BO2 layout

## M5: Rust gun handling (Rust movement shelved)
- Rust movement is shelved by Ryan's choice (2026-11-09): BO3 maps and mantles are built for BO3 movement, so the
  mod keeps stock BO3 movement. The code stays in `_rust_movement.gsc` behind the `bo3_rust_movement` dvar
  (default `bo3`; `+set bo3_rust_movement rust` turns on the Rust sprint ramp, crouch-jump, gravity and the rest).
- Gun handling from Rust's weapon data: aim cone / spread at hip vs ADS and while moving, aim sway, ADS speed
  (recoil is already Rust's, see `_bo3_rust_recoil.gsc`)
- Maybe: bullet travel time and drop via projectile weapons; test zombie headshot reliability first

## Later
- Rust sounds per gun, Rust-style reload anims retargeted
- Workshop-free install script for private play
