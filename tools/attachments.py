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
    cfg["_weapons_json"] = _read(MODS / "weapons.json") or {}
    cfg["_items_json"] = _read(MODS / "items.json") or {}
    return cfg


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
    """Rust's ProjectileWeaponMod scalars from the entity prefab of each mod."""
    for mid, m in cfg["mods"].items():
        names = [n for n in mods_json if m["match"] in n.lower().replace(" ", "").replace("_", "")
                 and n.lower().endswith(".entity.prefab")]
        comp = next((c for n in names for c in _components(mods_json[n])
                     if any(k in c for k in ("projectileDamage", "recoil", "sightAimCone"))), None)
        if not comp:
            continue
        eff = dict(m["effects"])
        dmg = _modifier(comp, "projectileDamage")
        rec = _modifier(comp, "recoil")
        if dmg:
            eff["damage"] = dmg[0]
        if rec:
            eff["recoil"] = rec[0]
        for key in ("repeatDelay", "sightAimCone", "hipAimCone", "aimsway", "projectileVelocity", "magazineCapacity"):
            v = _modifier(comp, key)
            if v:
                eff[key] = list(v)
        eff["_from"] = names[0]
        m["effects"] = eff
        cfg["_source"] = "rust"


def _extracted_allowed(cfg: dict, rust_weapon: str):
    """Mod ids a gun's ItemModContainer allows, if the extraction has a PPtr list of mod ItemDefinitions."""
    w = cfg["_weapons_json"].get(rust_weapon)
    if not w or not w.get("item"):
        return None
    pid_to_short = {}
    for short, node in cfg["_items_json"].items():
        for c in _components(node):
            if "shortname" in c and "_pathid" in c:
                pid_to_short[c["_pathid"]] = c["shortname"]
    rust_to_id = {m["rust"]: mid for mid, m in cfg["mods"].items()}
    for c in _components(w["item"]):
        for k, v in c.items():
            if isinstance(v, list) and v and isinstance(v[0], dict) and "m_PathID" in v[0]:
                shorts = [pid_to_short.get(x["m_PathID"]) for x in v]
                ids = [rust_to_id[s] for s in shorts if s in rust_to_id]
                if ids:
                    return ids
    return None


def allowed(cfg: dict, rust_weapon: str) -> list[str]:
    got = _extracted_allowed(cfg, rust_weapon)
    if got is not None:
        return got
    spec = cfg["weapons"].get(rust_weapon, [])
    if isinstance(spec, str):
        spec = cfg["allowed"][spec]
    return [m for m in spec if m in cfg["mods"]]


# ------------------------------------------------------------------ BO3 side
def variant(cfg: dict, bo3_name: str, weapon_class: str) -> str:
    v = cfg["variants"].get(bo3_name, {})
    return v.get(weapon_class, v.get("*", bo3_name))


def au_entries(cfg: dict, w: dict, au_none: dict, weapon_fields: dict) -> list[tuple[str, str, dict]]:
    """One attachmentunique per allowed mod, cloned from the gun's au_<name>_none; the 8x scope (dualoptic) also
    needs BO3's alternate 'dualoptic_<gun>' weapon, cloned from the gun's own weapon fields."""
    name = w["name"]
    out = []
    for mid in allowed(cfg, w["rust_weapon"]):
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
        if att == "dualoptic":
            f["altWeapon"] = f"dualoptic_{name}"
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
        names = sorted({variant(cfg, cfg["mods"][m]["bo3"], cls) for m in allowed(cfg, w["rust_weapon"])})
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
        for mid in allowed(cfg, w["rust_weapon"]):
            m = cfg["mods"][mid]
            by_slot.setdefault(m["slot"], []).append(m["bo3"])
        if not by_slot:
            continue
        L.append(f'\tt["{w["name"]}"] = [];')
        for slot in cfg["slots"]:
            if slot in by_slot:
                L.append(f'\tt["{w["name"]}"]["{slot}"] = array( ' + ", ".join(_q(a) for a in by_slot[slot]) + " );")
    L += ["\treturn t;", "}", "", "// BO3 attachment name -> array( damage scale, recoil scale )", "function get_rust_attach_effects()", "{", "\tt = [];"]
    for m in cfg["mods"].values():
        e = m["effects"]
        L.append(f'\tt["{m["bo3"]}"] = array( {_f(e.get("damage", 1))}, {_f(e.get("recoil", 1))} );')
    L += ["\treturn t;", "}", "", "function get_rust_attach_names()", "{", "\tt = [];"]
    for m in cfg["mods"].values():
        L.append(f'\tt["{m["bo3"]}"] = {_q(m["name"])};')
    L += ["\treturn t;", "}", ""]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\r\n".join(L), encoding="latin-1", newline="")


def main() -> int:
    cfg = load()
    print(f"effects from: {cfg['_source']}")
    for wj in sorted((REPO / "mod" / "weapons").glob("*.json")):
        w = json.loads(wj.read_text())
        a = allowed(cfg, w["rust_weapon"])
        src = "rust" if _extracted_allowed(cfg, w["rust_weapon"]) is not None else "wiki"
        print(f"{w['name']:18} ({w['rust_weapon']}, {src}): " + (", ".join(cfg["mods"][m]["name"] for m in a) or "none"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
