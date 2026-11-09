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

## M5: Rust movement and gun handling (replaces BO2-style movement)
- Player movement from Rust's player files (values pulled by `tools/extract_rust.py`), applied with dvars / GSC
  behind a toggle: walk, run, crouch and sprint speeds, jump height, gravity, air control, unlimited sprint
- Optional Rust fall damage
- No slide, wall run or thrust jump
- Gun handling from Rust's weapon data: aim cone / spread at hip vs ADS and while moving, aim sway, ADS speed
  (recoil is already Rust's, see `_bo3_rust_recoil.gsc`)
- Maybe: bullet travel time and drop via projectile weapons; test zombie headshot reliability first

## Later
- Rust sounds per gun, Rust-style reload anims retargeted
- Workshop-free install script for private play
