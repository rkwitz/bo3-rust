"""Rust weapon attachments for bo3-rust: GDT entries, attachment mapping rows and script data, used by build.py.

mod/attachments.json says which Rust mods exist, the BO3 attachment name each one uses, and its effects.
reference/rust/_mods/ (python tools/extract_rust_mods.py) replaces the wiki effects with Rust's own
ProjectileWeaponMod scalars and, where Rust lists them, the mods each gun accepts.

    python tools/attachments.py              # print what each built gun would get (no files written)

build.py calls:
    load()                                  -> cfg
    au_entries(cfg, w, au_none, weapon)     -> [(entry, gdf, fields)] extra attachmentunique (+ dualoptic weapon)
    mapping_rows(cfg, weapons)              -> attachmentmappingsTable rows for our guns
    write_gsh(cfg, weapons, path)           -> _bo3_rust_attach.gsh for _bo3_rust_attach.gsc
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
CFG = REPO / "mod" / "attachments.json"
MODS = REPO / "reference" / "rust" / "_mods"

SILENCED_FX = {"viewFlashEffect": "fx\\\\weapon\\\\fx_muz_smk_silenced_1p.efx",
               "worldFlashEffect": "fx\\\\weapon\\\\fx_muz_smk_silenced_3p.efx"}
LASER = {"laserType": "steadyaim_viewmodel_laser", "laserTypeWorld": "steadyaim_world_laser"}


def _read(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def load() -> dict:
    cfg = json.loads(CFG.read_text(encoding="utf-8"))
    cfg["_source"] = "wiki"
    mods_json = _read(MODS / "mods.json")
    if mods_json:
        _apply_extracted_effects(cfg, mods_json)
    cfg["_mods_json"] = mods_json or {}
    for mid, spec in cfg.get("models", {}).items():  # visible models (tools/attachment_models.py)
        if mid in cfg["mods"]:
            cfg["mods"][mid]["vm"] = spec
    cfg["_weapons_json"] = _read(MODS / "weapons.json") or {}
    cfg["_items_json"] = _read(MODS / "items.json") or {}
    cfg["_assets"] = _attachment_assets()
    if cfg["_assets"]:
        cfg["_assets"] = cfg["_assets"] | set(CUSTOM_ATTACHMENTS)  # ours, written to rust_attachments.gdt
    return cfg


# ------------------------------------------------------------------ attachment assets the Mod Tools have
_ASSET_CACHE: set | None = None
_GDT_ENTRY = re.compile(r'^\t"([^"]+)" ([(\[]) "([^"]+)" [)\]]')


# Attachment assets we add (source_data/rust_attachments.gdt, written by attachment_models.write_gdt), each derived
# from a stock one: name -> (stock base, field overrides).
#  extclip_zm: zombies wants it and the Mod Tools don't ship it, so every au_<gun>_extclip was dropped silently
#    (gscode wiki pitfall; 2026-11-12 logs: no gun listed extclip).
#  reddot_rust8x: Rust's 8x scope. It was BO3's dualoptic, whose alt weapon (dualoptic_<gun>_zm) kept the new guns'
#    maps from loading ("could not find altWeapon ... on weapon 'none'", 2026-11-12/13). Rust's 8x is a plain
#    high-zoom scope, so it now takes the unused reddot slot with twice the 4x (acog, 29.6) focal length and no alt
#    weapon at all.
CUSTOM_ATTACHMENTS = {
    "extclip_zm": ("extclip", {}),
    "reddot_rust8x": ("reddot", {"adsZoom1_focalLength": "59.2", "adsZoom2_focalLength": "59.2",
                                 "adsZoom3_focalLength": "59.2"}),
}


def _attachment_assets() -> set:
    """Names of the stock attachment assets (attachment.gdf and entries derived from them) in the Mod Tools GDTs.
    A gun linked as weaponfull needs every attachment its attachmentmappingsTable row names, and the linker stops
    at the first one it can't find ("Weapon attachment (extbarrel_ar) not found", 2026-11-12), so rows only use
    names from this set. Empty when BO3 isn't found (then nothing is filtered)."""
    global _ASSET_CACHE
    if _ASSET_CACHE is not None:
        return _ASSET_CACHE
    _ASSET_CACHE = set()
    try:
        import doctor
        bo3 = doctor.find_game(doctor.load_env(), "BO3_DIR", "Call of Duty Black Ops III", "BlackOps3.exe")
    except Exception:  # noqa: BLE001  (standalone use without the repo's doctor.py)
        bo3 = None
    if not bo3:
        return _ASSET_CACHE
    base, parent = {}, {}
    for gdt in bo3.rglob("*.gdt"):
        if "mods" in [x.lower() for x in gdt.relative_to(bo3).parts[:1]]:
            continue  # our own build output
        try:
            text = gdt.read_text(encoding="latin-1", errors="replace")
        except OSError:
            continue
        for line in text.splitlines():
            m = _GDT_ENTRY.match(line)
            if m:
                (base if m.group(2) == "(" else parent)[m.group(1)] = m.group(3).lower()
    def is_att(name, depth=0):
        if name in base:
            g = base[name]
            return "attachment" in g and "unique" not in g and "cosmetic" not in g
        return depth < 8 and name in parent and is_att(parent[name], depth + 1)
    _ASSET_CACHE = {n for n in list(base) + list(parent) if is_att(n)}
    return _ASSET_CACHE


# ------------------------------------------------------------------ Rust data
def _components(node):
    if not node:
        return
    yield from node.get("components", [])
    for c in node.get("children", []):
        yield from _components(c)


def _modifier(c: dict, key: str):
    m = c.get(key)
    if isinstance(m, dict) and m.get("enabled"):
        return float(m.get("scalar", 1.0)), float(m.get("offset", 0.0))
    return None


def _apply_extracted_effects(cfg: dict, mods_json: dict) -> None:
    """Rust's ProjectileWeaponMod scalars from the entity prefab of each mod (<mod>.entity.prefab)."""
    def fname(n):
        return n.lower().rsplit("/", 1)[-1].replace(" ", "").replace("_", "")
    for mid, m in cfg["mods"].items():
        names = sorted((n for n in mods_json if fname(n).startswith(m["match"]) and n.lower().endswith(".entity.prefab")),
                       key=len)
        comp = next((c for n in names for c in _components(mods_json[n])
                     if any(k in c for k in ("projectileDamage", "recoil", "sightAimCone", "isLight", "isSilencer"))), None)
        if not comp:
            continue
        eff = dict(m["effects"])
        dmg = _modifier(comp, "projectileDamage")
        rec = _modifier(comp, "recoil")
        eff["damage"] = dmg[0] if dmg else 1.0
        eff["recoil"] = rec[0] if rec else 1.0
        eff["ads_only"] = bool(comp.get("needsOnForEffects")) and m["slot"] == "scope"  # scopes count when aimed
        for key in ("repeatDelay", "sightAimCone", "hipAimCone", "aimsway", "projectileVelocity", "magazineCapacity"):
            v = _modifier(comp, key)
            if v:
                eff[key] = list(v)
        eff["_from"] = names[0]
        m["effects"] = eff
        cfg["_source"] = "rust"


def _mod_bits(cfg: dict) -> dict:
    """mod id -> Rust occupySlots bits, from the extracted weapon.mod.* ItemDefinitions."""
    out = {}
    rust_to_id = {m["rust"]: mid for mid, m in cfg["mods"].items()}
    for short, node in cfg["_items_json"].items():
        bits = next((c["occupySlots"] for c in _components(node) if "occupySlots" in c), None)
        if short in rust_to_id and bits:
            out[rust_to_id[short]] = int(bits)
    return out


def _container(cfg: dict, rust_weapon: str):
    """The gun's ItemModContainer (capacity, availableSlots), if extracted."""
    w = cfg["_weapons_json"].get(rust_weapon) or {}
    return next((c for c in _components(w.get("item")) if "availableSlots" in c), None)


def _extracted_allowed(cfg: dict, rust_weapon: str):
    """Mods whose occupySlots bits all fit the gun's availableSlots (Rust's own rule), or None if not extracted."""
    if not cfg["_items_json"]:
        return None
    c = _container(cfg, rust_weapon)
    if c is None:
        return None  # no ItemModContainer found for this gun: fall back to the wiki table
    avail = 0
    for b in c.get("availableSlots") or []:
        avail |= int(b)
    bits = _mod_bits(cfg)
    return [mid for mid in cfg["mods"] if mid in bits and bits[mid] & ~avail == 0]


def capacity(cfg: dict, rust_weapon: str) -> int:
    c = _container(cfg, rust_weapon)
    return int(c.get("capacity", 4)) if c else 4


def slot_of(cfg: dict, mid: str) -> str:
    bits = _mod_bits(cfg).get(mid) if cfg["_items_json"] else None
    return cfg["_slot_bits"].get(str(bits), cfg["mods"][mid]["slot"]) if bits else cfg["mods"][mid]["slot"]


def allowed(cfg: dict, rust_weapon: str) -> list[str]:
    got = _extracted_allowed(cfg, rust_weapon)
    if got is not None:
        return got
    spec = cfg["weapons"].get(rust_weapon, [])
    if isinstance(spec, str):
        spec = cfg["allowed"][spec]
    return [m for m in spec if m in cfg["mods"]]


# ------------------------------------------------------------------ BO3 side
def variant(cfg: dict, bo3_name: str, weapon_class: str) -> str | None:
    """The stock attachment asset for this BO3 attachment on this weapon class: the class variant if the Mod Tools
    have it, else the '*' default, else the plain name; None if the Mod Tools have none of them."""
    v = cfg["variants"].get(bo3_name, {})
    names = [v.get(weapon_class), v.get("*"), bo3_name]
    have = cfg.get("_assets") or set()
    for n in names:
        if n and (not have or n in have):
            return n
    return None


def gun_allowed(cfg: dict, w: dict) -> list[str]:
    """allowed() for one of our guns, minus mods whose attachment asset the Mod Tools don't have."""
    cls = w.get("fields", {}).get("weaponClass", "rifle")
    skip = set(w.get("attachments_exclude") or [])  # per-gun opt-out in mod/weapons/<gun>.json
    if "*" in skip:  # no attachments at all (melee weapons)
        return []
    return [m for m in allowed(cfg, w["rust_weapon"]) if m not in skip and variant(cfg, cfg["mods"][m]["bo3"], cls)]


def au_entries(cfg: dict, w: dict, au_none: dict, weapon_fields: dict) -> list[tuple[str, str, dict]]:
    """One attachmentunique per allowed mod, cloned from the gun's au_<name>_none; the 8x scope (dualoptic) also
    needs BO3's alternate 'dualoptic_<gun>' weapon, cloned from the gun's own weapon fields."""
    name = w["name"]
    out = []
    for mid in gun_allowed(cfg, w):
        m = cfg["mods"][mid]
        att = m["bo3"]
        f = dict(au_none)
        f.update({"attachmenttype": att, "attachment0_ModelAssociation": att})
        model = (w.get("attachment_models") or {}).get(mid)  # filled once Rust mod models are converted
        if model:
            f.update(model)
        if m.get("silenced"):
            f.update(SILENCED_FX)
            snd = (w.get("attachment_sounds") or {}).get("silenced")
            if snd:
                f.update(snd)
        if m.get("laser"):
            f.update(LASER)
        import scope_overlays
        f.update(scope_overlays.au_fields(mid))  # Rust scope overlay (4x, 8x)
        if att == "dualoptic":
            f["altWeapon"] = f"dualoptic_{name}"  # short name: the linker appends _zm to an au altWeapon (2026-11-12)
            alt = dict(weapon_fields)
            alt.update({"altWeapon": name, "altWeaponAdsOnly": "1", "altWeaponDisableSwitching": "1",
                        "inventoryType": "altmode", "maxAmmo": "0", "sharedAmmo": "1", "startAmmo": "0"})
            out.append((f"dualoptic_{w['asset']}", "_weapon_", alt))  # gdf filled in by build.py (same as the gun)
        out.append((f"au_{name}_{att}", "attachmentunique.gdf", f))
    return out


def mapping_rows(cfg: dict, weapons: list[dict]) -> list[str]:
    """attachmentmappingsTable.csv rows: '<gun>,<asset> <asset> ...' for the stock attachment assets each gun uses."""
    rows = []
    for w in weapons:
        cls = w.get("fields", {}).get("weaponClass", "rifle")
        names = sorted({variant(cfg, cfg["mods"][m]["bo3"], cls) for m in gun_allowed(cfg, w)})
        if names:
            rows.append(f"{w['name']},{' '.join(names)}")
    return rows


def _q(s: str) -> str:
    return '"' + s.replace('"', "'") + '"'


def _f(v: float) -> str:
    s = f"{float(v):g}"
    return s if any(c in s for c in ".e") else s + ".0"


def write_gsh(cfg: dict, weapons: list[dict], out: Path) -> None:
    L = ["// Generated by tools/attachments.py from mod/attachments.json"
         + (" and reference/rust/_mods (Rust's own values)." if cfg["_source"] == "rust" else " (wiki values; run tools/extract_rust_mods.py for Rust's)."),
         "", "function get_rust_attach_slots()", "{", "\tt = [];"]
    for w in weapons:
        by_slot: dict[str, list[str]] = {}
        for mid in gun_allowed(cfg, w):
            m = cfg["mods"][mid]
            by_slot.setdefault(slot_of(cfg, mid), []).append(m["bo3"])
        if not by_slot:
            continue
        L.append(f'\tt["{w["name"]}"] = [];')
        for slot in cfg["slots"]:
            if slot in by_slot:
                L.append(f'\tt["{w["name"]}"]["{slot}"] = array( ' + ", ".join(_q(a) for a in by_slot[slot]) + " );")
    L += ["\treturn t;", "}", "", "// Rust ItemModContainer.capacity: most mods a gun holds at once", "function get_rust_attach_capacity()", "{", "\tt = [];"]
    for w in weapons:
        L.append(f'\tt["{w["name"]}"] = {capacity(cfg, w["rust_weapon"])};')
    L += ["\treturn t;", "}", "", "// BO3 attachment name -> array( damage scale, recoil scale, recoil only while aiming (1/0) )",
          "function get_rust_attach_effects()", "{", "\tt = [];"]
    for m in cfg["mods"].values():
        e = m["effects"]
        L.append(f'\tt["{m["bo3"]}"] = array( {_f(e.get("damage", 1))}, {_f(e.get("recoil", 1))}, {1 if e.get("ads_only") else 0} );')
    L += ["\treturn t;", "}", "", "function get_rust_attach_names()", "{", "\tt = [];"]
    for m in cfg["mods"].values():
        L.append(f'\tt["{m["bo3"]}"] = {_q(m["name"])};')
    L += ["\treturn t;", "}", ""]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\r\n".join(L), encoding="latin-1", newline="")


# ------------------------------------------------------------------ silenced gunshots
# Rust gun (extract_rust KNOWN key) -> its silenced attack SoundDefinition (reference/rust/_mods/sounds.json).
# Guns without their own use Rust's generic "silenced_shot".
SILENCED_DEFS = {
    "assault_rifle": "ak74u-attack-silenced", "bolt_action": "bolt-rifle-attack-silenced",
    "lr300": "lr300-attack-silenced", "m16a2": "m16-gunshot-body-silenced", "m249": "m249-attack-silenced",
    "m39": "m39-attack-silenced", "m92": "m92-attack-silenced", "mp5": "mp5-attack-silenced",
    "semi_auto_rifle": "sar-attack-silenced", "pump_shotgun": "sawnoff-shotgun-attack-silenced",
    "semi_auto_pistol": "semi_pistol-attack-silenced", "custom_smg": "smg-attack-silenced",
    "spas12": "spas12-attack-silenced", "thompson": "thompson-attack-silenced", "uzi": "uzi-gunshot-silenced",
}


def silenced_sounds(cfg: dict, w: dict, stage: Path, mod_name: str, write_aliases) -> dict:
    """Mix the gun's Rust silenced shot into <gun>_fire_silenced_{plr,npc} aliases (one per Rust clip variant)
    and return the attachmentunique sound fields for silencers, or {} if the sounds aren't extracted."""
    if not any(m.get("silenced") for mid, m in cfg["mods"].items() if mid in gun_allowed(cfg, w)):
        return {}
    defs = _read(MODS / "sounds.json") or {}
    clips = defs.get(SILENCED_DEFS.get(w["rust_weapon"], "silenced_shot")) or defs.get("silenced_shot") or []
    wavs = [p for pid in clips for p in sorted((MODS / "audio").glob(f"* @{pid}.wav"))[:1]]
    if not wavs:
        return {}
    import sounds  # tools/sounds.py (build.py's mixer)
    name = w["name"]
    out = stage / "sound_assets" / name
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for i, wav in enumerate(wavs):
        for who, ch in (("plr", 2), ("npc", 1)):
            p = out / f"fire_silenced_{who}_{i}.wav"
            sounds.mix([(wav, 0.0, 1.0)], p, channels=ch)
            rows.append((f"{name}_fire_silenced_{who}", f"..\\mods\\{mod_name}\\" + str(p.relative_to(stage)).replace("/", "\\"), who == "plr"))
    write_aliases(rows)  # build.py passes lambda rows: write_aliases(bo3, stage, mod_name, rows)
    print(f"   silenced shot: {len(wavs)} Rust clip(s) from {SILENCED_DEFS.get(w['rust_weapon'], 'silenced_shot')}")
    a = lambda who: f"{name}_fire_silenced_{who}"  # noqa: E731
    return {"silenced": {"fireSound": a("npc"), "fireSoundPlayer": a("plr"),
                         "lastShotSound": a("npc"), "lastShotSoundPlayer": a("plr")}}


def weaponfull_zone(stage: Path, weapons: list[dict], extra: list[str]) -> None:
    """Zone lines for guns that take attachments must be `weaponfull,<asset>`, not `weapon,<asset>`: a plain
    `weapon` line links the gun without its attachment variants, so in game weapon.supportedattachments is empty and
    GetWeapon( gun, attachments ) gives the bare gun (ModmeWiki "Setting Up Weapon Attachments"; Ryan's 2026-11-12
    logs: "supports 0" for every Rust gun). Rewrites the staged zones in place."""
    cfg = load()
    if not cfg.get("_assets"):
        print("   weaponfull: SKIPPED, found no attachment assets in the Mod Tools GDTs (linking would fail on a missing one)")
        return
    print(f"   weaponfull: {len(cfg['_assets'])} stock attachment assets found in the Mod Tools GDTs")
    assets = {w["asset"] for w in weapons if gun_allowed(cfg, w)}
    # dualoptic_* alt weapons get NO zone line of their own. Stock does it this way (smg_standard.gdt: the au says
    # altWeapon "dualoptic_smg_standard", the alt says altWeapon "smg_standard", both short): the linker pulls
    # the alt in through the au and adds the _zm suffix. Zoning the alt directly made the linker look up its
    # altWeapon raw ("rust_m4" not in gdtdb, 2026-11-12). Its full name instead broke the game at load: "could not
    # find altWeapon 'dualoptic_rust_m4_zm' for attachment 'au_rust_m4_dualoptic' on weapon 'none'".
    alts = {ln.split(",", 1)[1].strip() for ln in extra if ln.startswith("weapon,dualoptic_")}
    for z in sorted((stage / "zone_source").glob("*.zone")):
        raw = z.read_bytes().decode("latin-1")  # keep the zone's own line endings
        nl = "\r\n" if "\r\n" in raw else "\n"
        lines = raw.split(nl)
        dropped = [ln for ln in lines if ln.strip().split(",", 1)[-1].strip() in alts and ln.strip().startswith(("weapon,", "weaponfull,"))]
        lines = [ln for ln in lines if ln not in dropped]
        n = len(dropped)
        for i, ln in enumerate(lines):
            s = ln.strip()
            if s.startswith("weapon,") and s.split(",", 1)[1].strip() in assets:
                lines[i] = ln.replace("weapon,", "weaponfull,", 1)
                n += 1
        if n:
            z.write_text(nl.join(lines), encoding="latin-1", newline="")
            print(f"   {z.name}: {n - len(dropped)} gun lines -> weaponfull (attachment variants), "
                  f"{len(dropped)} dualoptic alt lines removed (pulled in through their au)")


def main() -> int:
    cfg = load()
    print(f"effects from: {cfg['_source']}")
    for wj in sorted((REPO / "mod" / "weapons").glob("*.json")):
        w = json.loads(wj.read_text())
        a = gun_allowed(cfg, w)
        src = "rust" if _extracted_allowed(cfg, w["rust_weapon"]) is not None else "wiki"
        print(f"{w['name']:18} ({w['rust_weapon']}, {src}): " + (", ".join(cfg["mods"][m]["name"] for m in a) or "none"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
