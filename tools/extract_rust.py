"""Extract one Rust weapon (meshes, rigs, textures, sounds, recoil and stats) into reference/rust/<weapon>/.

Usage:
    python tools/extract_rust.py --weapon semi_auto_rifle
    python tools/extract_rust.py --weapon semi_auto_rifle --only data      # just weapon_data.json
    python tools/extract_rust.py --weapon ak47u --folder "ak47u" --prefab ak47u

Reads RUST_DIR from .env (or finds Rust through Steam, like doctor.py) and uses AssetStudioModCLI from
tools/AssetStudio/ or the shared game_modding/tools/AssetStudio/. Everything it writes goes under the
gitignored reference/ folder. It only reads Rust's Bundles folder and never changes the Rust install.

What comes from where (Rust bundles, Unity 6):
  shared/content.bundle        meshes, rigs (Animator), AnimationClips, materials, RecoilProperties,
                               SoundDefinitions, the GameManifest (prefab guid -> path)
  shared/assetscenes.bundle    the prefabs themselves (entity / viewmodel / worldmodel / item / bullet),
                               so BaseProjectile, IronSights, ViewmodelPunch, Projectile live here
  shared/items.preload.bundle  ItemDefinition + ItemModProjectile for ammo
  shared/textures.N.bundle     Texture2D (found by the PathIDs the materials point at)
  shared/audio.bundle          AudioClip (found by the PathIDs the SoundDefinitions point at)
Each step loads one bundle (about 30-40 s each, a few GB of RAM).
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import doctor  # noqa: E402  (reuse .env loading, Steam lookup and app search)

REPO = doctor.REPO

# Rust names its weapon folders and prefabs inconsistently, so known weapons are listed here.
# folder = Assets/Prefabs/Weapons/<folder>/, prefab = <prefab>.entity.prefab etc.
KNOWN = {
    # wall buys (docs/WEAPON_MAP.md)
    "semi_auto_rifle": {"folder": "semi auto rifle", "prefab": "semi_auto_rifle"},
    "semi_auto_pistol": {"folder": "semi auto pistol", "prefab": "pistol_semiauto"},
    "python": {"folder": "python", "prefab": "python"},
    "m92": {"folder": "m92", "prefab": "m92"},
    "custom_smg": {"folder": "smg", "prefab": "smg"},
    "thompson": {"folder": "thompson", "prefab": "thompson"},
    "mp5": {"folder": "mp5", "prefab": "mp5"},
    "prototype17": {"folder": "glockskin", "prefab": "glock"},
    "pump_shotgun": {"folder": "sawnoff_shotgun", "prefab": "shotgun_pump"},
    "double_barrel": {"folder": "doubleshotgun", "prefab": "double_shotgun"},
    "m39": {"folder": "m39 emr", "prefab": "m39"},
    "sks": {"folder": "sks", "prefab": "sks"},
    "assault_rifle": {"folder": "ak47u", "prefab": "ak47u"},
    "lr300": {"folder": "lr300", "prefab": "lr300"},
    "hmlmg": {"folder": "hmlmg", "prefab": "hmlmg"},
    # box only
    "eoka": {"folder": "eoka pistol", "prefab": "pistol_eoka"},
    "revolver": {"folder": "revolver", "prefab": "pistol_revolver"},
    "waterpipe": {"folder": "pipe shotgun", "prefab": "shotgun_waterpipe"},
    "spas12": {"folder": "spas12", "prefab": "spas12"},
    "m4_shotgun": {"folder": "m4 shotgun", "prefab": "m4_shotgun"},
    "bolt_action": {"folder": "bolt rifle", "prefab": "bolt_rifle"},
    "l96": {"folder": "l96", "prefab": "l96"},
    "m249": {"folder": "m249", "prefab": "m249"},
    "crossbow": {"folder": "crossbow", "prefab": "crossbow"},
    "compound_bow": {"folder": "compound bow", "prefab": "compound_bow"},
    "nailgun": {"folder": "nailgun", "prefab": "nailgun"},
    "mgl": {"folder": "grenade launcher", "prefab": "mgl", "viewmodel": "grenadelauncher"},  # lower case; own viewmodel name
    "rocket_launcher": {"folder": "rocketlauncher", "prefab": "rocket_launcher"},
    "flamethrower": {"folder": "flamethrower", "prefab": "flamethrower"},
    "minigun": {"folder": "minigun", "prefab": "minigun"},
    # every other player-held Rust weapon (inventory: python tools/extract_rust.py --inventory)
    "high_caliber_revolver": {"folder": "high caliber revolver", "prefab": "hc_revolver"},
    "m16a2": {"folder": "m16a2", "prefab": "m16a2"},
    "t1_smg": {"folder": "t1 smg", "prefab": "t1_smg"},
    "uzi": {"folder": "uzi", "prefab": "uzi"},
    "blunderbuss": {"folder": "blunderbuss", "prefab": "blunderbuss"},
    "krieg_shotgun": {"folder": "warhammer/krieg shotgun", "prefab": "krieg_shotgun"},
    "paintball_gun": {"folder": "paintball_gun", "prefab": "paintballgun"},
    "speargun": {"folder": "speargun", "prefab": "speargun"},
    "blowpipe": {"folder": "blowpipe", "prefab": "blowpipe"},
    "hunting_bow": {"folder": "bow", "prefab": "bow_hunting"},
    "legacy_bow": {"folder": "legacy bow", "prefab": "legacybow"},
    "mini_crossbow": {"folder": "mini crossbow", "prefab": "mini_crossbow"},
    "homing_launcher": {"folder": "homingmissilelauncher", "prefab": "homing_missile_launcher"},
    "military_flamethrower": {"folder": "military flamethrower", "prefab": "militaryflamethrower"},
    # melee
    "combat_knife": {"folder": "knife", "prefab": "knife.combat"},
    "bone_knife": {"folder": "bone knife", "prefab": "knife_bone"},
    "butcher_knife": {"folder": "halloween/butcher knife", "prefab": "butcherknife"},
    "salvaged_cleaver": {"folder": "cleaver big", "prefab": "salvaged_cleaver"},
    "salvaged_sword": {"folder": "sword", "prefab": "salvaged_sword"},
    "longsword": {"folder": "sword big", "prefab": "longsword"},
    "mace": {"folder": "mace", "prefab": "mace"},
    "bone_club": {"folder": "bone club", "prefab": "bone_club"},
    "machete": {"folder": "machete", "prefab": "machete", "suffix_entity": "weapon"},  # held entity is machete.weapon.prefab
    "baseball_bat": {"folder": "halloween/baseballbat", "prefab": "mace.baseballbat"},
    "krieg_chainsword": {"folder": "warhammer/krieg chainsword", "prefab": "krieg_chainsword"},
    "chainsaw": {"folder": "chainsaw", "prefab": "chainsaw"},
    "wooden_spear": {"folder": "wooden spear", "prefab": "spear_wooden"},
    "stone_spear": {"folder": "stone spear", "prefab": "spear_stone"},
    "cny_spear": {"folder": "cnyspear", "prefab": "cny_spear"},
    "pitchfork": {"folder": "halloween/pitchfork", "prefab": "pitchfork"},
    "sickle": {"folder": "halloween/sickle", "prefab": "sickle"},
    "vampire_stake": {"folder": "halloween/vampirestake", "prefab": "vampirestake"},
    "rock": {"folder": "rock", "prefab": "rock"},
    "stone_hatchet": {"folder": "stone hatchet", "prefab": "stonehatchet"},
    "stone_pickaxe": {"folder": "stone pickaxe", "prefab": "stone_pickaxe"},
    "hatchet": {"folder": "hatchet", "prefab": "hatchet"},
    "pickaxe": {"folder": "pickaxe", "prefab": "pickaxe"},
    "frontier_hatchet": {"folder": "frontier hatchet", "prefab": "frontier_hatchet"},
    "salvaged_axe": {"folder": "salvaged_axe", "prefab": "axe_salvaged"},
    "salvaged_hammer": {"folder": "salvaged_hammer", "prefab": "hammer_salvaged"},
    "salvaged_icepick": {"folder": "salvaged_icepick", "prefab": "icepick_salvaged"},
    "diver_hatchet": {"folder": "diverhatchet", "prefab": "diver_hatchet"},
    "diver_pickaxe": {"folder": "diverpickaxe", "prefab": "diver_pickaxe"},
    "paddle": {"folder": "paddle", "prefab": "paddle"},
    "boomerang": {"folder": "boomerang", "prefab": "boomerang"},
    "torch": {"folder": "torch", "prefab": "torch"},
    "diver_torch": {"folder": "divertorch", "prefab": "diver_torch"},
    "skull_torch": {"folder": "halloween/skull torch", "prefab": "skulltorch"},
    "jackhammer": {"folder": "jackhammer", "prefab": "jackhammer", "root": "tools"},
    "concrete_hatchet": {"folder": "lumberjack_tools", "prefab": "concrete_hatchet", "root": "tools"},
    "concrete_pickaxe": {"folder": "lumberjack_tools", "prefab": "concrete_pickaxe", "root": "tools"},
    "lumberjack_axe": {"folder": "lumberjack_tools", "prefab": "lumberjack_axe", "root": "tools"},
    "lumberjack_pick": {"folder": "lumberjack_tools", "prefab": "lumberjack_pick", "root": "tools"},
    "shovel": {"folder": "shovel", "prefab": "shovel", "root": "tools"},
    # thrown
    "f1_grenade": {"folder": "f1 grenade", "prefab": "grenade.f1"},
    "beancan_grenade": {"folder": "beancan grenade", "prefab": "grenade.beancan"},
    "bee_grenade": {"folder": "bee grenade", "prefab": "grenade.bee"},
    "flashbang": {"folder": "flashbang", "prefab": "grenade.flashbang"},
    "molotov": {"folder": "molotov cocktail", "prefab": "grenade.molotov"},
    "satchel_charge": {"folder": "satchelcharge", "prefab": "explosive.satchel"},
    "c4": {"folder": "c4", "prefab": "explosive.timed", "root": "tools"},
    "smoke_grenade": {"folder": "smoke grenade", "prefab": "smoke_grenade", "root": "tools", "suffix_entity": "weapon"},  # smoke_grenade.weapon.prefab
}

# Projectile models (arrows, nails, darts, spears ...) for tools/extract_rust.py --projectiles:
# name -> container prefix in content.bundle. Written to reference/rust/_projectiles/<name>/.
PROJECTILE_MODELS = {
    "arrows": ["assets/prefabs/weapons/bow/arrow new/model/", "assets/prefabs/weapons/bow/arrow heads/",
               "assets/prefabs/weapons/bow/model/w_wood_arrow.fbx", "assets/prefabs/weapons/bow/model/w_stone_arrow.fbx",
               "assets/prefabs/weapons/bow/model/w_metal_arrow.fbx"],
    "nails": ["assets/prefabs/weapons/nailgun/model/nail_projectile.fbx"],
    "darts": ["assets/prefabs/weapons/blowpipe/blow darts/"],
    "speargun_spears": ["assets/prefabs/weapons/speargun/models/w_speargunammo.fbx",
                        "assets/prefabs/weapons/speargun/models/v_speargunammo.fbx"],
    "crossbow_bolt": ["assets/prefabs/weapons/crossbow/"],
    "mini_crossbow_bolt": ["assets/prefabs/weapons/mini crossbow/model/w_minicrossbow_bolt.fbx",
                           "assets/prefabs/weapons/mini crossbow/model/v_minicrossbow_bolt.fbx"],
    "rockets": ["assets/prefabs/ammo/rocket/"],
}

PATHID_RE = re.compile(r"@(-?\d+)\.json$")
WAV_ID_RE = re.compile(r"@(-?\d+)\.wav$")


class Studio:
    """Thin wrapper around AssetStudioModCLI."""

    def __init__(self, exe: Path, cache: Path, verbose: bool):
        self.exe, self.cache, self.verbose = exe, cache, verbose

    def run(self, bundle: Path, out: Path, *args: str, timeout: int = 1800) -> str:
        out.mkdir(parents=True, exist_ok=True)
        cmd = [str(self.exe), str(bundle), *args, "-o", str(out), "--cache-dir", str(self.cache)]
        if self.verbose:
            print("   $", " ".join(f'"{c}"' if " " in c else c for c in cmd))
        res = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=timeout)
        log = res.stdout + res.stderr
        if res.returncode != 0:
            raise RuntimeError(f"AssetStudioModCLI failed on {bundle.name}:\n{log[-2000:]}")
        for line in log.splitlines():
            if "Found [" in line or "Finished exporting" in line or "Finished dumping" in line:
                print("   " + re.sub(r"\x1b\[[0-9;]*m", "", line).split("[Info]")[-1].strip()[:160])
        return log

    def asset_list(self, bundle: Path, work: Path, text: str) -> list[dict]:
        out = Path(tempfile.mkdtemp(dir=work, prefix="list_"))
        self.run(bundle, out, "-m", "info", "--load-all", "--filter-by-text", text, "--export-asset-list", "xml")
        xml = out / "assets.xml"
        if not xml.exists():
            return []
        rows = []
        for a in ET.parse(xml).getroot().iter("Asset"):
            d = {c.tag: (c.text or "") for c in a}
            d["SourceName"] = Path(d.get("Source", "").replace("\\", "/")).name
            rows.append(d)
        return rows

    def json_dump(self, bundle: Path, work: Path, pathids, type_: str | None = None) -> dict[tuple[str, int], dict]:
        """Dump objects by PathID. Returns {(source file name, pathid): json}. The CLI's PathID filter
        matches substrings, so results are narrowed to exact PathIDs here."""
        ids = sorted({int(p) for p in pathids if int(p) != 0})
        if not ids:
            return {}
        out = Path(tempfile.mkdtemp(dir=work, prefix="dump_"))
        args = ["-m", "jsonDump", "--load-all", "--filter-by-pathid", ",".join(map(str, ids)),
                "-g", "fileName", "-f", "assetName_pathID"]
        if type_:
            args += ["-t", type_]
        self.run(bundle, out, *args)
        found = {}
        wanted = set(ids)
        for f in out.rglob("*.json"):
            m = PATHID_RE.search(f.name)
            if m and int(m.group(1)) in wanted:
                try:
                    found[(f.parent.name, int(m.group(1)))] = json.loads(f.read_text(encoding="utf-8"))
                except json.JSONDecodeError:
                    pass
        return found


def by_id(dumped: dict, pathid: int, source: str | None = None) -> dict | None:
    for (src, pid), d in dumped.items():
        if pid == pathid and (source is None or src == source):
            return d
    return None


def viewmodel_rig(studio: "Studio", scenes: Path, work: Path, src: str, root_go: int, aim_component: int) -> dict | None:
    """Walk the viewmodel prefab's transforms from the IronSights aim point up to the prefab root.
    -> {"camera_offset": [x, y, z], "depth_scale": [...], "aim_point": {"bone": name, "pos": [...], "target": [...]}}"""
    got: dict[int, dict] = {}

    def fetch(ids):
        ids = [i for i in ids if i and i not in got]
        if ids:
            for (s, p), d in studio.json_dump(scenes, work, ids).items():
                if s == src:
                    got[p] = d
    fetch([aim_component])
    aim = got.get(aim_component)
    if not aim:
        return None
    fetch([aim["m_GameObject"]["m_PathID"], aim.get("targetPoint", {}).get("m_PathID")])
    go = got.get(aim["m_GameObject"]["m_PathID"], {})
    tr_id = next((c["component"]["m_PathID"] for c in go.get("m_Component", [])
                  if c["component"]["m_PathID"] != aim_component), None)
    target_id = aim.get("targetPoint", {}).get("m_PathID")
    fetch([tr_id])
    chain, cur = [], tr_id
    for _ in range(16):  # up to the root
        fetch([cur])
        t = got.get(cur)
        if not t or "m_LocalPosition" not in t:
            break
        chain.append(cur)
        father = t.get("m_Father", {}).get("m_PathID", 0)
        if not father:
            break
        cur = father
    fetch([got[c]["m_GameObject"]["m_PathID"] for c in chain])
    def name(tid):
        return got.get(got[tid]["m_GameObject"]["m_PathID"], {}).get("m_Name", "")
    def vec(d, k):
        v = d[k]; return [v["x"], v["y"], v["z"]]
    if len(chain) < 3:
        return None
    root, skel_root = chain[-1], chain[-2]
    # no IronSights targetPoint (Paddle): Rust's usual melee target, the one nearly every melee viewmodel carries
    target = vec(got[target_id], "m_LocalPosition") if target_id in got else [0.175, -0.21, 1.0]
    return {"camera_offset": vec(got[skel_root], "m_LocalPosition"),
            "depth_scale": [got[root]["m_LocalScale"]["z"], got[skel_root]["m_LocalScale"]["z"]],
            # SKELROT28: the skeleton root's own rotation (HMLMG 5 deg yaw), used by rust_viewmodel's Space
            "skel_rotation": {k: got[skel_root]["m_LocalRotation"][k] for k in ("x", "y", "z", "w")},
            "aim_point": {"bone": name(chain[1]), "pos": vec(got[tr_id], "m_LocalPosition"), "target": target,
                          **({} if target_id in got else {"target_default": True})},
            "chain": [name(c) for c in chain]}


# Shared Rust UI/FX sounds: name -> container in audio.bundle. hit_marker is what Rust's
# assets/bundled/prefabs/fx/hit_notify.prefab plays (SoundDefinition "hit-marker"); headshot is the clip on
# fx/headshot_2D.prefab's AudioSource.
FX_SOUNDS = {
    "hit_marker": "assets/content/sound/audioclips/ui/hit-marker-old.wav",
    "headshot": "assets/content/sound/audioclips/ui/headshot-1.wav",
}


def extract_fx(verbose: bool = False) -> int:
    rust = find_rust(doctor.load_env())
    audio = rust / "Bundles" / "shared" / "audio.bundle"
    out = REPO / "reference" / "rust" / "fx"
    work = out / "_work"; (work / "cache").mkdir(parents=True, exist_ok=True)
    studio = Studio(find_studio(), work / "cache", verbose)
    print(f"[fx] {', '.join(FX_SOUNDS)} from audio.bundle")
    studio.run(audio, out, "-m", "export", "-t", "audio", "--filter-by-container", ",".join(FX_SOUNDS.values()),
               "-g", "none", "-f", "assetName", "-r")
    for name, container in FX_SOUNDS.items():
        src = out / Path(container).name
        if src.exists():
            src.replace(out / f"{name}.wav")
            print(f"   {name}.wav")
        else:
            print(f"   missing {container}")
    shutil.rmtree(work, ignore_errors=True)
    return 0


def classify(fields: set) -> str:
    """Weapon kind from an entity prefab's component field names (the dumps have no script names)."""
    if "primaryMagazine" in fields:
        return "gun/bow/launcher"
    if "maxThrowVelocity" in fields:
        return "thrown"
    if "maxDistance" in fields and "attackRadius" in fields:
        return "melee"
    if "flameRange" in fields:
        return "flame"
    return "other"


def inventory(verbose: bool = False) -> int:
    """Every weapon/tool entity prefab in Rust, by kind, and whether it's extracted (build/inventory.json)."""
    rust = find_rust(doctor.load_env())
    scenes = rust / "Bundles" / "shared" / "assetscenes.bundle"
    work = REPO / "build" / "inventory_work"
    (work / "cache").mkdir(parents=True, exist_ok=True)
    studio = Studio(find_studio(), work / "cache", verbose)
    ents, seen = [], set()
    for text in ("assets/prefabs/weapons/", "assets/prefabs/tools/"):
        for r in studio.asset_list(scenes, work, text):
            n = r["Name"].lower()
            if r["Type"] == "GameObject" and n.endswith(".entity.prefab") and n.startswith(text) and n not in seen:
                seen.add(n)
                ents.append(r)
    gos = studio.json_dump(scenes, work, [int(r["PathID"]) for r in ents])
    cids = {}
    for r in ents:
        go = by_id(gos, int(r["PathID"]), r["SourceName"]) or {}
        cids[r["Name"]] = (r["SourceName"], [c["component"]["m_PathID"] for c in go.get("m_Component", [])])
    comps = studio.json_dump(scenes, work, [p for _, ids in cids.values() for p in ids])
    by_prefab = {v["prefab"].lower(): k for k, v in KNOWN.items()}
    out = {}
    for name, (src, ids) in sorted(cids.items()):
        fields = set()
        for pid in ids:
            fields |= set(by_id(comps, pid, src) or {})
        prefab = name.split("/")[-1][: -len(".entity.prefab")]
        key = by_prefab.get(prefab)
        done = bool(key) and (REPO / "reference" / "rust" / key / "weapon_data.json").exists()
        out[name] = {"kind": classify(fields), "known_as": key, "extracted": done,
                     "skin": "/skins/" in name or "skin/" in name}
    (REPO / "build" / "inventory.json").write_text(json.dumps(out, indent=1))
    for kind in ("gun/bow/launcher", "melee", "thrown", "flame", "other"):
        rows = [(n, v) for n, v in out.items() if v["kind"] == kind]
        print(f"== {kind} ({len(rows)})")
        for n, v in rows:
            state = "extracted" if v["extracted"] else "skin" if v["skin"] else "in KNOWN" if v["known_as"] else "-"
            print(f"   {n.replace('assets/prefabs/', '')[: -len('.entity.prefab')]:60} {state}")
    shutil.rmtree(work, ignore_errors=True)
    return 0


def materials_pass(weapons: list[str], verbose: bool = False) -> int:
    """Fill weapon_data.json "materials_by_mesh" ({"view"|"world": {mesh: [material, ...]}}, slot order) for the
    given extracted weapons. FBX exports name every material slot "Default-Material.NNN", so multi-material meshes
    need this to texture each slot. Renderers sit deep in the prefab hierarchy and aren't listed by name, so this
    walks Transform children from each prefab root, level by level, for all weapons at once (two dumps per level)."""
    rust = find_rust(doctor.load_env())
    shared = rust / "Bundles" / "shared"
    scenes, content = shared / "assetscenes.bundle", shared / "content.bundle"
    work = REPO / "build" / "materials_work"
    (work / "cache").mkdir(parents=True, exist_ok=True)
    studio = Studio(find_studio(), work / "cache", verbose)
    want = {}
    for w in weapons:
        prefab = KNOWN.get(w, {}).get("prefab") or w
        for k in ("viewmodel", "worldmodel"):
            want[f"{KNOWN.get(w, {}).get(k) or prefab}.{k}.prefab".lower()] = (w, k)
    rows = studio.asset_list(scenes, work, ",".join(want))
    # (source file, GameObject pathid) -> (weapon, kind)
    frontier = {}
    for r in rows:
        key = r["Name"].lower().split("/")[-1]
        if r["Type"] == "GameObject" and key in want:
            frontier[(r["SourceName"], int(r["PathID"]))] = want[key]
    renderers = {}  # (src, pid) -> (weapon, kind, renderer json)
    filters = {}    # (src, GameObject pid) -> mesh ref
    depth = 0
    while frontier and depth < 24:
        depth += 1
        gos = studio.json_dump(scenes, work, [p for _, p in frontier])
        comp_owner = {}
        for (src, pid), owner in frontier.items():
            go = by_id(gos, pid, src) or {}
            for c in go.get("m_Component", []):
                comp_owner[(src, c["component"]["m_PathID"])] = owner
        comps = studio.json_dump(scenes, work, [p for _, p in comp_owner])
        child_ids = {}
        for (src, pid), owner in comp_owner.items():
            d = by_id(comps, pid, src)
            if d is None:
                continue
            if "m_Materials" in d:
                renderers[(src, pid)] = (*owner, d)
            elif isinstance(d.get("m_Mesh"), dict):
                filters[(src, d["m_GameObject"]["m_PathID"])] = d["m_Mesh"]
            for ch in d.get("m_Children", []):
                child_ids[(src, ch["m_PathID"])] = owner
        if not child_ids:
            break
        trs = studio.json_dump(scenes, work, [p for _, p in child_ids])
        frontier = {}
        for (src, pid), owner in child_ids.items():
            t = by_id(trs, pid, src)
            if t and isinstance(t.get("m_GameObject"), dict):
                frontier[(src, t["m_GameObject"]["m_PathID"])] = owner
        print(f"   level {depth}: {len(renderers)} renderers so far, {len(frontier)} GameObjects next", flush=True)
    # names of the meshes and materials (they live in content.bundle)
    ids = set()
    for (src, pid), (_, _, d) in renderers.items():
        ids |= {m["m_PathID"] for m in d["m_Materials"]}
        mref = d.get("m_Mesh") or filters.get((src, d["m_GameObject"]["m_PathID"])) or {}
        ids.add(mref.get("m_PathID", 0))
    ids.discard(0)
    names = {p: d.get("m_Name", str(p)) for (s, p), d in studio.json_dump(content, work, sorted(ids)).items()}
    result = {}
    for (src, pid), (w, k, d) in renderers.items():
        mref = d.get("m_Mesh") or filters.get((src, d["m_GameObject"]["m_PathID"])) or {}
        mesh = names.get(mref.get("m_PathID"), f"renderer_{pid}")
        result.setdefault(w, {}).setdefault(k.replace("model", ""), {})[mesh] = [
            names.get(m["m_PathID"], str(m["m_PathID"])) for m in d["m_Materials"]]
    for w in weapons:
        wd = REPO / "reference" / "rust" / w / "weapon_data.json"
        if not wd.exists():
            continue
        data = json.loads(wd.read_text(encoding="utf-8"))
        data["materials_by_mesh"] = result.get(w, {})
        wd.write_text(json.dumps(data, indent=2), encoding="utf-8")
        multi = {k: {m: v for m, v in ms.items() if len(v) > 1} for k, ms in result.get(w, {}).items()}
        print(f"{w}: " + "; ".join(f"{k} {len(ms)} meshes" + (f", multi-slot {multi[k]}" if multi[k] else "")
                                   for k, ms in result.get(w, {}).items()) or f"{w}: no renderers found")
    shutil.rmtree(work, ignore_errors=True)
    return 0


def extract_projectiles(verbose: bool = False) -> int:
    """Arrow, nail, dart, spear and rocket models + textures into reference/rust/_projectiles/<name>/."""
    rust = find_rust(doctor.load_env())
    shared = rust / "Bundles" / "shared"
    content = shared / "content.bundle"
    base = REPO / "reference" / "rust" / "_projectiles"
    work = base / "_work"
    (work / "cache").mkdir(parents=True, exist_ok=True)
    studio = Studio(find_studio(), work / "cache", verbose)
    for name, prefixes in PROJECTILE_MODELS.items():
        print(f"[projectiles] {name}: {', '.join(prefixes)}")
        rows = [r for r in studio.asset_list(content, work, ",".join(prefixes))
                if r.get("Container", "").lower().startswith(tuple(prefixes))]
        # the flying models only: no collision meshes or break-apart gibs
        meshes = [r for r in rows if r["Type"] == "Mesh"
                  and not any(k in r["Name"].lower() for k in ("_col", "part0", "gib"))
                  and "_gibs" not in r.get("Container", "").lower()]
        if name == "crossbow_bolt":  # only the bolt, not the crossbow itself
            meshes = [r for r in meshes if "bolt" in r["Name"].lower() or "arrow" in r["Name"].lower()]
        mats = [r for r in rows if r["Type"] == "Material"]
        out = base / name
        if not meshes:
            print("   no meshes found")
            continue
        studio.run(content, out / "meshes", "-m", "export", "-t", "mesh", "--filter-by-pathid",
                   ",".join(r["PathID"] for r in meshes), "-g", "none", "-f", "assetName_pathID", "-r")
        dumped = studio.json_dump(content, work, [r["PathID"] for r in mats])
        tex_ids = {str(t["Value"]["m_Texture"]["m_PathID"]) for m in dumped.values()
                   for t in m.get("m_SavedProperties", {}).get("m_TexEnvs", []) if t["Value"]["m_Texture"]["m_PathID"]}
        for tb in sorted(shared.glob("textures.*.bundle")):
            if tex_ids:
                studio.run(tb, out / "textures", "-m", "export", "-t", "tex2d", "--filter-by-pathid",
                           ",".join(sorted(tex_ids)), "-g", "none", "-f", "assetName_pathID", "-r")
        (out / "materials.json").write_text(json.dumps({m.get("m_Name", str(k)): m for k, m in dumped.items()}, indent=2, default=str))
        print(f"   {len(meshes)} meshes, {len(tex_ids)} textures -> {out}")
    shutil.rmtree(work, ignore_errors=True)
    return 0


def _unity_files(env) -> dict:
    """UnityPy environment -> {serialized file name (lower case): SerializedFile}."""
    out = {}

    def walk(name, f):
        if hasattr(f, "objects") and isinstance(getattr(f, "objects"), dict):
            out[str(name).replace("\\", "/").split("/")[-1].lower()] = f
        for k, v in (getattr(f, "files", None) or {}).items():
            walk(k, v)
    for k, v in env.files.items():
        walk(k, v)
    return out


def _unity_name(o) -> str | None:
    try:
        return o.peek_name()
    except Exception:
        return o.read_typetree().get("m_Name")


def attack_sounds(weapons, sc, cf, cont, resolve) -> dict:
    """Gunshot SoundDefinitions from each weapon's attackFX effect prefab (BaseProjectile.attackFX GameObjectRef ->
    GameManifest guid -> prefab in assetscenes): every SoundDefinition any component under it points at.
    Some guns (Krieg, Rocket Launcher) keep only the mech layer in their own sound folder; the shot is here.
    Returns {weapon: {"prefab": path, "sounds": {SoundDefinition name: [AudioClip pathid, ...]}}}."""
    guids = {}
    for w in weapons:
        wd = REPO / "reference" / "rust" / w / "weapon_data.json"
        if wd.exists():
            g = ((json.loads(wd.read_text(encoding="utf-8")).get("base_projectile") or {}).get("attackFX") or {}).get("guid")
            if g:
                guids[w] = g
    man_id = next((pid for pid, path in cont.items() if path == "assets/manifest.asset"), None)
    man = next((f.objects[man_id] for f in cf.values() if man_id in f.objects), None) if man_id is not None else None
    if not guids or man is None:
        return {}
    g2p = {p["guid"]: p["name"].lower() for p in man.read_typetree().get("prefabProperties", [])}
    paths = {}
    for w, g in guids.items():
        if g in g2p:
            paths.setdefault(g2p[g], []).append(w)
    roots = {}
    for sf in sc.values():
        for o in sf.objects.values():
            if o.type.name == "GameObject" and (_unity_name(o) or "").lower() in paths:
                roots[(_unity_name(o) or "").lower()] = (o, sf)

    def pptrs(x):
        if isinstance(x, dict):
            if "m_PathID" in x and "m_FileID" in x:
                yield x
            else:
                for v in x.values():
                    yield from pptrs(v)
        elif isinstance(x, list):
            for v in x:
                yield from pptrs(v)
    out = {}
    for path, (go_o, sf) in roots.items():
        sounds, stack, seen = {}, [go_o], set()
        while stack:
            go = stack.pop().read_typetree()
            for c in go.get("m_Component", []):
                co, cfile = resolve(c["component"], sf)
                if co is None or co.path_id in seen:
                    continue
                seen.add(co.path_id)
                d = co.read_typetree()
                for ch in d.get("m_Children", []):  # Transform: walk the children's GameObjects
                    t, tfile = resolve(ch, cfile)
                    g, _ = resolve(t.read_typetree()["m_GameObject"], tfile) if t is not None else (None, None)
                    if g is not None:
                        stack.append(g)
                if co.type.name != "MonoBehaviour":
                    continue
                for p in pptrs({k: v for k, v in d.items() if k not in ("m_GameObject", "m_Script")}):
                    so, _ = resolve(p, cfile)
                    if so is None or so.type.name != "MonoBehaviour":
                        continue
                    sd = so.read_typetree()
                    if "weightedAudioClips" not in sd:
                        continue
                    ids = [w_["audioClip"]["m_PathID"] for w_ in sd.get("weightedAudioClips", [])]
                    ids += [w_["audioClip"]["m_PathID"] for dc in sd.get("distanceAudioClips", []) for w_ in dc["audioClips"]]
                    sounds[sd["m_Name"]] = [str(i) for i in ids if i]
        for w in paths[path]:
            out[w] = {"prefab": path, "sounds": sounds}
    return out


def controllers_pass(weapons: list[str], verbose: bool = False) -> int:
    """Find each weapon's first-person clips through its viewmodel Animator: <prefab>.viewmodel.prefab (assetscenes)
    -> Animator -> AnimatorController (also in assetscenes) -> AnimationClips (content.bundle), and the Animator's
    Avatar. Rust shares clips and rigs between guns (Prototype 17 plays the Semi-Auto Pistol's idle/fire/deploy on
    the pistol's skeleton, the M4 uses the SPAS-12's reload and Avatar), so looking clips up by file name misses them.
    Writes reference/rust/<w>/controller.json, dumps every controller clip and the Avatar into anims/ (the format
    tools/rust_viewmodel.py reads), FBX-exports the Avatar's model into fbx/ when it isn't there, and adds the
    clips to clips.json. Needs UnityPy (pip install UnityPy): AssetStudioModCLI can't follow the cross-bundle refs."""
    try:
        import UnityPy
    except ImportError:
        sys.exit("--controllers needs UnityPy: pip install UnityPy")
    rust = find_rust(doctor.load_env())
    shared = rust / "Bundles" / "shared"
    content = shared / "content.bundle"
    work = REPO / "build" / "controllers_work"
    (work / "cache").mkdir(parents=True, exist_ok=True)
    studio = Studio(find_studio(), work / "cache", verbose)
    want = {f"{(KNOWN.get(w, {}).get('viewmodel') or KNOWN.get(w, {}).get('prefab') or w).lower()}.viewmodel.prefab": w
            for w in weapons}
    # fallback: a viewmodel prefab named otherwise in the weapon's folder (MGL -> grenadelauncher.viewmodel)
    folders = {w: f"assets/prefabs/{(KNOWN.get(w, {}).get('root') or 'weapons').lower()}/"
                  f"{(KNOWN.get(w, {}).get('folder') or w.replace('_', ' ')).lower()}/" for w in weapons}
    print("[controllers] loading assetscenes.bundle + content.bundle with UnityPy (a few minutes, a few GB of RAM)")
    sc = _unity_files(UnityPy.load(str(shared / "assetscenes.bundle")))
    cf = _unity_files(UnityPy.load(str(content)))
    cont, anim_by_avatar = {}, {}
    for f in cf.values():
        for o in f.objects.values():
            if o.type.name == "AssetBundle":
                for k, v in o.read_typetree()["m_Container"]:
                    cont[v["asset"]["m_PathID"]] = k
    found = {}

    def resolve(p, f):
        """PPtr (as stored in file f) -> (object reader, the file it lives in) across assetscenes/content.
        A PPtr's m_FileID indexes the externals of the file holding the referring object."""
        if not isinstance(p, dict) or not p.get("m_PathID"):
            return None, None
        if p.get("m_FileID", 0) == 0:
            return f.objects.get(p["m_PathID"]), f
        if p["m_FileID"] - 1 >= len(f.externals):
            return None, None
        ext = f.externals[p["m_FileID"] - 1].path.replace("\\", "/").split("/")[-1].lower()
        tf = cf.get(ext) or sc.get(ext)
        return (tf.objects.get(p["m_PathID"]) if tf else None), tf
    for sname, sf in sc.items():
        def get(p, f=sf):
            return resolve(p, f)

        def tt(p):
            o, _ = get(p)
            return o.read_typetree() if o is not None else None
        for o in sf.objects.values():
            if o.type.name != "Animator":
                continue
            a = o.read_typetree()
            if not a["m_Avatar"]["m_PathID"]:
                continue  # CameraAnimation (the vmcamera controller) has no Avatar
            go = tt(a["m_GameObject"])
            path, tr = [go["m_Name"]], None
            for c in go["m_Component"]:
                d = tt(c["component"])
                if d is not None and "m_Father" in d:
                    tr = d
                    break
            while tr and tr["m_Father"]["m_PathID"]:
                tr = tt(tr["m_Father"])
                path.insert(0, tt(tr["m_GameObject"])["m_Name"])
            root_path = path[0].lower().replace("\\", "/")
            w = want.get(root_path.split("/")[-1]) or (
                root_path.endswith(".viewmodel.prefab") and "/skins/" not in root_path
                and next((x for x, fp in folders.items() if root_path.startswith(fp)), None))
            if not w or (w in found and found[w]["prefab"].lower().split("/")[-1] in want):
                continue

            ctrl_o, ctrl_f = get(a["m_Controller"])

            def clip(p, f):
                co, _ = get(p, f)
                if co is None:
                    return None
                return {"name": _unity_name(co), "pathid": str(p["m_PathID"]), "container": cont.get(p["m_PathID"])}
            ctrl = ctrl_o.read_typetree() if ctrl_o is not None else {}
            clips, base = [], None
            if ctrl_o is not None and ctrl_o.type.name == "AnimatorOverrideController":
                base_o, base_f = get(ctrl["m_Controller"], ctrl_f)
                base = base_o.read_typetree() if base_o is not None else {}
                # override pairs are PPtrs in the override's file; the base's clip list in the base's file
                over = {}
                for c in ctrl.get("m_Clips", []):
                    oo, _ = get(c["m_OriginalClip"], ctrl_f)
                    if oo is not None and c["m_OverrideClip"]["m_PathID"]:
                        over[oo.path_id] = c["m_OverrideClip"]
                for c in base.get("m_AnimationClips", []):
                    bo, _ = get(c, base_f)
                    oc = over.get(bo.path_id) if bo is not None else None
                    clips.append(clip(oc, ctrl_f) if oc else clip(c, base_f))
            else:
                clips = [clip(c, ctrl_f) for c in ctrl.get("m_AnimationClips", [])]
            uniq = {}
            for c in clips:
                if c:
                    uniq.setdefault(c["pathid"], c)
            av_o, _ = get(a["m_Avatar"])
            av_id = a["m_Avatar"]["m_PathID"]
            found[w] = {"animator": "/".join(path[1:]), "prefab": path[0], "animator_pathid": str(o.path_id),
                        "animator_file": sname, "controller": ctrl.get("m_Name"),
                        "controller_type": ctrl_o.type.name if ctrl_o is not None else None,
                        "base_controller": (base or {}).get("m_Name"),
                        "avatar": {"name": _unity_name(av_o) if av_o is not None else None, "pathid": str(av_id),
                                   "container": cont.get(av_id)},
                        "clips": list(uniq.values())}
    if any(w in found for w in weapons):
        for f in cf.values():  # content Animators carrying each Avatar: what the FBX export needs
            for o in f.objects.values():
                if o.type.name == "Animator":
                    anim_by_avatar.setdefault(o.read_typetree()["m_Avatar"]["m_PathID"], []).append(str(o.path_id))
    attack_fx = attack_sounds(weapons, sc, cf, cont, resolve)
    for w in weapons:
        out = REPO / "reference" / "rust" / w
        info = found.get(w)
        if w in attack_fx:
            fx = attack_fx[w]
            have_wav = {m.group(1) for f in (out / "audio").glob("*.wav") if (m := WAV_ID_RE.search(f.name))}                 if (out / "audio").exists() else set()
            ids = sorted({i for v in fx["sounds"].values() for i in v} - have_wav)
            if ids:
                studio.run(shared / "audio.bundle", out / "audio", "-m", "export", "-t", "audio", "--filter-by-pathid",
                           ",".join(ids), "-g", "none", "-f", "assetName_pathID", "-r")
                for f in (out / "audio").glob("*.wav"):  # substring PathID matches: drop extras
                    m = WAV_ID_RE.search(f.name)
                    if m and m.group(1) not in have_wav and m.group(1) not in ids:
                        f.unlink()
            sj = out / "sounds.json"
            snd = json.loads(sj.read_text()) if sj.exists() else {}
            snd.update({k: [int(i) for i in v] for k, v in fx["sounds"].items()})
            sj.write_text(json.dumps(snd, indent=2))
            print(f"{w}: attackFX {fx['prefab']}: " + (", ".join(sorted(fx["sounds"])) or "no SoundDefinitions")
                  + f" ({len(ids)} new WAV clips)")
        if not info:
            print(f"{w}: no viewmodel Animator with an Avatar found")
            continue
        info["avatar"]["animators"] = anim_by_avatar.get(int(info["avatar"]["pathid"]), [])
        out.mkdir(parents=True, exist_ok=True)
        if w in attack_fx:
            info["attack_fx"] = attack_fx[w]
        (out / "controller.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
        have = {m.group(1) for f in (out / "anims").glob("*.json") if (m := PATHID_RE.search(f.name))} \
            if (out / "anims").exists() else set()
        need = [c["pathid"] for c in info["clips"] if c["pathid"] not in have]
        if info["avatar"]["pathid"] not in have:
            need.append(info["avatar"]["pathid"])
        if need:
            studio.run(content, out / "anims", "-m", "jsonDump", "--load-all", "--filter-by-pathid", ",".join(need),
                       "-g", "none", "-f", "assetName_pathID", "-r")
            for f in (out / "anims").glob("*.json"):  # the CLI's PathID filter matches substrings: drop extras
                m = PATHID_RE.search(f.name)
                if m and m.group(1) not in have and m.group(1) not in need:
                    f.unlink()
        rig = Path((info["avatar"]["container"] or "").replace("\\", "/")).stem
        fbx_have = rig and any(p.stem.lower() == rig.lower() for p in (out / "fbx").rglob("*.fbx")) \
            if (out / "fbx").exists() else False
        if info["avatar"]["animators"] and not fbx_have:
            studio.run(content, out / "fbx", "-m", "animator", "--filter-by-pathid",
                       ",".join(info["avatar"]["animators"]), "--fbx-animation", "skip", "-r")
        cj = out / "clips.json"
        rows = json.loads(cj.read_text()) if cj.exists() else []
        known_ids = {r["pathid"] for r in rows}
        rows += [{"name": c["name"], "container": c["container"], "pathid": c["pathid"], "from": "controller"}
                 for c in info["clips"] if c["pathid"] not in known_ids]
        cj.write_text(json.dumps(rows, indent=2))
        print(f"{w}: {info['animator']} controller {info['controller']}"
              + (f" (override of {info['base_controller']})" if info["base_controller"] else "")
              + f", Avatar {info['avatar']['name']} ({info['avatar']['container']}), {len(info['clips'])} clips, "
              f"{len(need)} newly dumped: " + ", ".join(sorted({c['name'] for c in info['clips']})))
    # Guns whose viewmodel Animator borrows another gun's Avatar (Prototype 17 -> v_semi_pistol, M4 -> v_spas12): the
    # Avatar's own model is the other gun's mesh, so FBX-export the prefab's Animator instead (its own meshes on the
    # borrowed skeleton). Its refs cross into content.bundle, so the CLI needs both bundles in one folder: copied into
    # build/ for the export and deleted after (the Rust install is only read).
    borrowed = {w: i for w, i in found.items() if w in weapons
                and Path((i["avatar"]["container"] or "").replace("\\", "/")).stem.lower() != i["animator"].split("/")[-1].lower()
                and not (REPO / "reference" / "rust" / w / "fbx" / "FBX_Animator" / i["animator"].split("/")[-1]).exists()}
    if borrowed:
        both = work / "bundles"
        both.mkdir(parents=True, exist_ok=True)
        for b in ("assetscenes.bundle", "content.bundle"):
            shutil.copyfile(shared / b, both / b)
        tmp = work / "prefab_fbx"
        studio.run(both, tmp, "-m", "animator", "--filter-by-pathid",
                   ",".join(i["animator_pathid"] for i in borrowed.values()), "--fbx-animation", "skip", "-r")
        for w, i in borrowed.items():
            name = i["animator"].split("/")[-1]
            src = tmp / "FBX_Animator" / name
            if src.exists():
                dst = REPO / "reference" / "rust" / w / "fbx" / "FBX_Animator" / name
                shutil.rmtree(dst, ignore_errors=True)
                shutil.copytree(src, dst)
                print(f"{w}: prefab Animator {name} (own meshes on the {info_name(i)} skeleton) -> {dst.relative_to(REPO)}")
            else:
                print(f"{w}: prefab Animator {name} not exported")
    shutil.rmtree(work, ignore_errors=True)
    return 0


def sound_defs_pass(weapons: list[str], verbose: bool = False) -> int:
    """reference/rust/<w>/sound_defs.json: {SoundDefinition pathid: [WAV stems]} for every SoundDefinition a
    PlaySoundFirstPerson event in the gun's clips (anims/*.json, objectReferenceParameter) plays, plus
    sound_defs_names.json {pathid: SoundDefinition name}. AudioClips not extracted yet are exported to audio/."""
    rust = find_rust(doctor.load_env())
    shared = rust / "Bundles" / "shared"
    work = REPO / "build" / "sounddefs_work"
    (work / "cache").mkdir(parents=True, exist_ok=True)
    studio = Studio(find_studio(), work / "cache", verbose)
    refs = {}
    for w in weapons:
        ids = set()
        for f in (REPO / "reference" / "rust" / w / "anims").glob("*@*.json"):
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            for e in d.get("m_Events") or []:
                p = e.get("objectReferenceParameter") or {}
                if e.get("functionName") == "PlaySoundFirstPerson" and p.get("m_PathID"):
                    ids.add(int(p["m_PathID"]))
        if ids:
            refs[w] = ids
    if not refs:
        print("no PlaySoundFirstPerson events in the given weapons' clips")
        return 0
    defs = studio.json_dump(shared / "content.bundle", work, sorted({i for s in refs.values() for i in s}))
    by_pid = {pid: d for (_, pid), d in defs.items()}
    for w, ids in refs.items():
        out = REPO / "reference" / "rust" / w
        clips, names = {}, {}
        for sid in sorted(ids):
            d = by_pid.get(sid)
            if not d or "weightedAudioClips" not in d:
                continue
            cl = [x["audioClip"]["m_PathID"] for x in d.get("weightedAudioClips", [])]
            cl += [x["audioClip"]["m_PathID"] for dc in d.get("distanceAudioClips", []) for x in dc["audioClips"]]
            clips[str(sid)] = [str(c) for c in cl if c]
            names[str(sid)] = d.get("m_Name")
        have = {m.group(1): f.name.rsplit(" @", 1)[0] for f in (out / "audio").glob("*.wav")
                if (m := WAV_ID_RE.search(f.name))} if (out / "audio").exists() else {}
        need = sorted({c for v in clips.values() for c in v} - set(have))
        if need:
            studio.run(shared / "audio.bundle", out / "audio", "-m", "export", "-t", "audio", "--filter-by-pathid",
                       ",".join(need), "-g", "none", "-f", "assetName_pathID", "-r")
            for f in (out / "audio").glob("*.wav"):  # substring PathID matches: keep only what was asked for
                m = WAV_ID_RE.search(f.name)
                if m and m.group(1) not in have and m.group(1) not in need:
                    f.unlink()
            have = {m.group(1): f.name.rsplit(" @", 1)[0] for f in (out / "audio").glob("*.wav")
                    if (m := WAV_ID_RE.search(f.name))}
        result = {sid: [have[c] for c in cl if c in have] for sid, cl in clips.items()}
        (out / "sound_defs.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        (out / "sound_defs_names.json").write_text(json.dumps(names, indent=2), encoding="utf-8")
        missing = sum(1 for cl in clips.values() for c in cl if c not in have)
        print(f"{w}: {len(result)} SoundDefinitions from {len(ids)} PlaySoundFirstPerson refs, {len(need)} WAVs exported"
              + (f", {missing} clips still missing" if missing else "") + ": " + ", ".join(sorted(n for n in names.values() if n)))
    shutil.rmtree(work, ignore_errors=True)
    return 0


def effect_sounds_pass(weapons: list[str], verbose: bool = False) -> int:
    """RAISESOUND2: reference/rust/<w>/effect_sounds.json {event: {"prefab", "sounds": {SoundDefinition: [WAV stems]}}}
    for every AnimationEvents.DoEffect event in the gun's clips: Rust spawns <localFolder>/<effectFolder>/<event>.prefab
    (the viewmodel's AnimationEvents component), whose components point at SoundDefinitions -> AudioClips. AudioClips
    not extracted yet are exported to audio/. Read-only on Rust's files; needs UnityPy."""
    import UnityPy
    rust = find_rust(doctor.load_env())
    shared = rust / "Bundles" / "shared"
    want = {}
    for w in weapons:
        ref = REPO / "reference" / "rust" / w
        vc = ref / "viewmodel_components.json"
        if not vc.exists():
            continue
        ae = next((c["fields"] for c in json.loads(vc.read_text(encoding="utf-8")) if c.get("class") == "AnimationEvents"), None)
        if not ae or not ae.get("localFolder"):
            continue
        evs = set()
        for f in (ref / "anims").glob("*@*.json"):
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            evs |= {(e.get("data") or "").strip() for e in d.get("m_Events") or [] if e.get("functionName") == "DoEffect"}
        evs.discard("")
        for ev in evs:
            want.setdefault(f"{ae['localFolder']}/{ae.get('effectFolder') or 'effects'}/{ev}.prefab".lower(), []).append((w, ev))
    if not want:
        print("no DoEffect events in the given weapons' clips")
        return 0
    print(f"[effect-sounds] {len(want)} effect prefabs; loading assetscenes.bundle + content.bundle with UnityPy")
    sc = _unity_files(UnityPy.load(str(shared / "assetscenes.bundle")))
    cf = _unity_files(UnityPy.load(str(shared / "content.bundle")))

    def resolve(pp, f):
        if not isinstance(pp, dict) or not pp.get("m_PathID"):
            return None, None
        if pp.get("m_FileID", 0) == 0:
            return f.objects.get(pp["m_PathID"]), f
        if pp["m_FileID"] - 1 >= len(f.externals):
            return None, None
        ext = f.externals[pp["m_FileID"] - 1].path.replace("\\", "/").split("/")[-1].lower()
        tf = cf.get(ext) or sc.get(ext)
        return (tf.objects.get(pp["m_PathID"]) if tf else None), tf

    def pptrs(x):
        if isinstance(x, dict):
            if "m_PathID" in x and "m_FileID" in x:
                yield x
            else:
                for v in x.values():
                    yield from pptrs(v)
        elif isinstance(x, list):
            for v in x:
                yield from pptrs(v)
    roots = {}
    for sf in sc.values():
        for o in sf.objects.values():
            if o.type.name == "GameObject" and (_unity_name(o) or "").lower() in want:
                roots[(_unity_name(o) or "").lower()] = (o, sf)
    found = {}
    for path, (go_o, sf) in roots.items():
        sounds, stack, seen = {}, [go_o], set()
        while stack:
            go = stack.pop().read_typetree()
            for c in go.get("m_Component", []):
                co, cfile = resolve(c["component"], sf)
                if co is None or co.path_id in seen:
                    continue
                seen.add(co.path_id)
                d = co.read_typetree()
                for ch in d.get("m_Children", []):
                    t, tfile = resolve(ch, cfile)
                    g, _ = resolve(t.read_typetree()["m_GameObject"], tfile) if t is not None else (None, None)
                    if g is not None:
                        stack.append(g)
                if co.type.name != "MonoBehaviour":
                    continue
                for pp in pptrs({k: v for k, v in d.items() if k not in ("m_GameObject", "m_Script")}):
                    so, _ = resolve(pp, cfile)
                    if so is None or so.type.name != "MonoBehaviour":
                        continue
                    sd = so.read_typetree()
                    if "weightedAudioClips" not in sd:
                        continue
                    ids = [x["audioClip"]["m_PathID"] for x in sd.get("weightedAudioClips", [])]
                    ids += [x["audioClip"]["m_PathID"] for dc in sd.get("distanceAudioClips", []) for x in dc["audioClips"]]
                    sounds[sd["m_Name"]] = [str(i) for i in ids if i]
        found[path] = sounds
    work = REPO / "build" / "effectsounds_work"
    (work / "cache").mkdir(parents=True, exist_ok=True)
    studio = Studio(find_studio(), work / "cache", verbose)
    for w in weapons:
        out = REPO / "reference" / "rust" / w
        mine = {ev: path for path, lst in want.items() for w_, ev in lst if w_ == w}
        if not mine:
            continue
        (out / "audio").mkdir(parents=True, exist_ok=True)
        have = {m.group(1): f.name.rsplit(" @", 1)[0] for f in (out / "audio").glob("*.wav") if (m := WAV_ID_RE.search(f.name))}
        need = sorted({c for ev, path in mine.items() for cl in (found.get(path) or {}).values() for c in cl} - set(have))
        if need:
            studio.run(shared / "audio.bundle", out / "audio", "-m", "export", "-t", "audio", "--filter-by-pathid",
                       ",".join(need), "-g", "none", "-f", "assetName_pathID", "-r")
            for f in (out / "audio").glob("*.wav"):  # substring PathID matches: keep only what was asked for
                m = WAV_ID_RE.search(f.name)
                if m and m.group(1) not in have and m.group(1) not in need:
                    f.unlink()
            have = {m.group(1): f.name.rsplit(" @", 1)[0] for f in (out / "audio").glob("*.wav") if (m := WAV_ID_RE.search(f.name))}
        res = {ev: {"prefab": path, "found": path in found,
                    "sounds": {sd: [have[c] for c in cl if c in have] for sd, cl in (found.get(path) or {}).items()}}
               for ev, path in sorted(mine.items())}
        (out / "effect_sounds.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
        print(f"{w}: " + "; ".join(f"{ev} -> " + (", ".join(f"{sd} ({len(st)} wav)" for sd, st in v["sounds"].items())
                                                    or ("no sound" if v["found"] else "prefab not found"))
                                    for ev, v in res.items()) + (f"  [{len(need)} WAVs exported]" if need else ""))
    shutil.rmtree(work, ignore_errors=True)
    return 0


def info_name(i: dict) -> str:
    return Path((i["avatar"]["container"] or "").replace("\\", "/")).stem


def extract_all(verbose: bool = False, force: bool = False) -> int:
    """Extract every gun in KNOWN, one subprocess each at below-normal priority (so the game stays smooth),
    skipping guns with a completion marker. Logs to build/logs/extract_<gun>.txt; summary in build/logs/extract_all.json."""
    logs = REPO / "build" / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    flags = 0x00004000 if sys.platform == "win32" else 0  # BELOW_NORMAL_PRIORITY_CLASS, inherited by AssetStudio
    summary_path = logs / "extract_all.json"
    summary = json.loads(summary_path.read_text()) if summary_path.exists() else {}
    for wname in KNOWN:
        done = REPO / "reference" / "rust" / wname / "_extract_done.json"
        if done.exists() and not force:
            summary[wname] = {"status": "ok", **json.loads(done.read_text())}
            print(f"{wname}: already done, skipping", flush=True)
            continue
        print(f"{wname}: extracting ...", flush=True)
        log = logs / f"extract_{wname}.txt"
        with open(log, "w", encoding="utf-8", errors="replace") as fh:
            r = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--weapon", wname] + (["-v"] if verbose else []),
                               stdout=fh, stderr=subprocess.STDOUT, creationflags=flags)
        if r.returncode == 0 and done.exists():
            summary[wname] = {"status": "ok", **json.loads(done.read_text())}
        else:
            summary[wname] = {"status": "failed", "exit": r.returncode,
                              "tail": log.read_text(errors="replace").splitlines()[-6:]}
        print(f"{wname}: {summary[wname]['status']}", flush=True)
        summary_path.write_text(json.dumps(summary, indent=2))
    bad = [k for k, v in summary.items() if v["status"] != "ok"]
    print(f"{len(summary) - len(bad)} ok, {len(bad)} failed: {', '.join(bad) or '-'}", flush=True)
    return 1 if bad else 0


def find_rust(env: dict) -> Path:
    rust = doctor.find_game(env, "RUST_DIR", "Rust", "RustClient.exe")
    if not rust:
        sys.exit("Rust not found. Install it on Steam or set RUST_DIR in .env.")
    return rust


def find_studio() -> Path:
    exe = doctor.any_exe("AssetStudio", ["AssetStudioModCLI.exe"])
    if not exe:
        sys.exit("AssetStudioModCLI.exe not found. Unzip the AssetStudioModCLI release into tools/AssetStudio/ "
                 "(here or in game_modding/tools/).")
    return exe


def rust_build_id(rust: Path) -> str:
    acf = rust.parent.parent / "appmanifest_252490.acf"
    if acf.exists():
        m = re.search(r'"buildid"\s+"(\d+)"', acf.read_text(encoding="utf-8", errors="ignore"))
        if m:
            return m.group(1)
    return ""


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--weapon", help="output folder name, e.g. semi_auto_rifle")
    ap.add_argument("--fx", action="store_true", help="extract the shared UI/FX sounds (hit marker, headshot) to reference/rust/fx")
    ap.add_argument("--all", action="store_true", help="extract every gun in KNOWN (the guns in docs/WEAPON_MAP.md); resumable")
    ap.add_argument("--force", action="store_true", help="with --all: redo guns that are already complete")
    ap.add_argument("--folder", help='Rust folder under Assets/Prefabs/Weapons/, e.g. "semi auto rifle"')
    ap.add_argument("--prefab", help="Rust prefab base name, e.g. semi_auto_rifle")
    ap.add_argument("--root", help='Rust folder under Assets/Prefabs/ (default "weapons"; "tools" for C4, jackhammer, ...)')
    ap.add_argument("--inventory", action="store_true",
                    help="list every weapon/tool entity prefab in Rust by kind, and which are extracted (build/inventory.json)")
    ap.add_argument("--materials", nargs="*", metavar="WEAPON",
                    help="fill materials_by_mesh in weapon_data.json for these extracted weapons (all if none given)")
    ap.add_argument("--controllers", nargs="*", metavar="WEAPON",
                    help="find first-person clips + Avatar through each extracted weapon's viewmodel Animator controller "
                         "(shared clips/rigs, e.g. Prototype 17 -> Semi-Auto Pistol); all extracted weapons if none given")
    ap.add_argument("--sound-defs", nargs="*", metavar="WEAPON",
                    help="write sound_defs.json (SoundDefinition -> WAV stems) for PlaySoundFirstPerson clip events; "
                         "all extracted weapons if none given")
    ap.add_argument("--effect-sounds", nargs="*", metavar="WEAPON",  # RAISESOUND2
                    help="write effect_sounds.json (DoEffect event -> effect prefab -> SoundDefinitions -> WAVs); "
                         "exports missing WAVs to audio/ (default: every extracted weapon)")
    ap.add_argument("--projectiles", action="store_true",
                    help="extract arrow/nail/dart/rocket models and textures to reference/rust/_projectiles/")
    ap.add_argument("--only", choices=["all", "data", "models", "textures", "audio"], default="all")
    ap.add_argument("--keep-work", action="store_true", help="keep the raw JSON dumps in <out>/_work")
    ap.add_argument("-v", "--verbose", action="store_true", help="print the CLI command lines")
    a = ap.parse_args()
    if a.fx:
        return extract_fx(a.verbose)
    if a.all:
        return extract_all(a.verbose, a.force)
    if a.inventory:
        return inventory(a.verbose)
    if a.projectiles:
        return extract_projectiles(a.verbose)
    if a.effect_sounds is not None:  # RAISESOUND2
        return effect_sounds_pass(a.effect_sounds or sorted(d.name for d in (REPO / "reference" / "rust").iterdir()
                                                            if (d / "weapon_data.json").exists()), a.verbose)
    if a.sound_defs is not None:
        return sound_defs_pass(a.sound_defs or sorted(d.name for d in (REPO / "reference" / "rust").iterdir()
                                                      if (d / "weapon_data.json").exists()), a.verbose)
    if a.controllers is not None:
        return controllers_pass(a.controllers or sorted(d.name for d in (REPO / "reference" / "rust").iterdir()
                                                        if (d / "weapon_data.json").exists()), a.verbose)
    if a.materials is not None:
        names = a.materials or sorted(d.name for d in (REPO / "reference" / "rust").iterdir()
                                      if (d / "weapon_data.json").exists())
        return materials_pass(names, a.verbose)
    if not a.weapon:
        ap.error("--weapon, --fx or --all is required")

    known = KNOWN.get(a.weapon, {})
    root = (a.root or known.get("root") or "weapons").lower()  # Assets/Prefabs/<root>/ (tools for jackhammer, C4, ...)
    folder = (a.folder or known.get("folder") or a.weapon.replace("_", " ")).lower()
    prefab = a.prefab or known.get("prefab") or a.weapon
    env = doctor.load_env()
    rust = find_rust(env)
    shared = rust / "Bundles" / "shared"
    content, scenes, preload, audio = (shared / n for n in
                                       ("content.bundle", "assetscenes.bundle", "items.preload.bundle", "audio.bundle"))
    for b in (content, scenes, preload):
        if not b.exists():
            sys.exit(f"Missing {b}. Has Rust's bundle layout changed?")

    out = REPO / "reference" / "rust" / a.weapon
    work = out / "_work"
    cache = work / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    studio = Studio(find_studio(), cache, a.verbose)
    want = lambda part: a.only in ("all", part)  # noqa: E731

    print(f"Rust {rust}  (build {rust_build_id(rust) or '?'})")
    print(f"Weapon '{prefab}' in Assets/Prefabs/{root}/{folder}/ -> {out}\n")

    # 1. What content.bundle has for this weapon
    print("[1] Listing content.bundle assets")
    content_rows = studio.asset_list(content, work, f"{root}/{folder}/")
    content_rows = [r for r in content_rows if f"{root}/{folder}/" in r.get("Container", "").lower()]
    meshes = [r for r in content_rows if r["Type"] == "Mesh"]
    animators = [r for r in content_rows if r["Type"] == "Animator"]
    clips = [r for r in content_rows if r["Type"] == "AnimationClip"]
    materials = [r for r in content_rows if r["Type"] == "Material"]
    if not content_rows:
        sys.exit(f"Nothing found under {root}/{folder}/. Pass --folder with the right Rust folder name.")

    # 2. Prefabs from assetscenes.bundle
    print("[2] Reading prefabs from assetscenes.bundle")
    kinds = ("entity", "viewmodel", "worldmodel", "item")
    # a few prefabs are named apart from the rest (MGL: mgl.entity but grenadelauncher.viewmodel)
    names = {k: (known.get(k) or prefab).lower() for k in kinds}
    # and a few use another suffix (machete: the held entity is machete.weapon.prefab, per the item's ItemModEntity)
    suffix = {k: known.get(f"suffix_{k}", k) for k in kinds}
    scene_rows = studio.asset_list(scenes, work, ",".join(f"{names[k]}.{suffix[k]}.prefab" for k in kinds))
    roots = {}
    for r in scene_rows:
        for k in kinds:
            if r["Type"] == "GameObject" and r["Name"].lower().endswith(f"/{names[k]}.{suffix[k]}.prefab"):
                roots[k] = (r["SourceName"], int(r["PathID"]))
    gos = studio.json_dump(scenes, work, [p for _, p in roots.values()])
    comp_ids = {}
    for k, (src, pid) in roots.items():
        go = by_id(gos, pid, src) or {}
        comp_ids[k] = (src, [c["component"]["m_PathID"] for c in go.get("m_Component", [])])
    comps = studio.json_dump(scenes, work, [p for _, ids in comp_ids.values() for p in ids])
    components = {}
    for k, (src, ids) in comp_ids.items():
        for pid in ids:
            d = by_id(comps, pid, src)
            if d is None:
                continue
            components.setdefault(k, []).append(d)

    # The dump has no script names, so components are picked by fields only they have.
    def pick(kind: str, field: str):
        for d in components.get(kind, []):
            if field in d:
                return d
        return None

    def pick_all(kind: str, *fields: str):
        for d in components.get(kind, []):
            if all(f in d for f in fields):
                return d
        return None

    # The held item's AttackEntity subclass decides the kind of weapon
    bp = pick("entity", "primaryMagazine")                    # BaseProjectile: guns, bows, launchers
    melee = pick_all("entity", "maxDistance", "attackRadius")  # BaseMelee: knives, spears, axes, tools
    thrown = pick("entity", "maxThrowVelocity")               # ThrownWeapon: grenades, C4, satchel
    flame = pick("entity", "flameRange")                      # FlameThrower
    attack = bp or melee or thrown or flame or pick("entity", "repeatDelay")
    if not attack:
        sys.exit("No weapon component (BaseProjectile, BaseMelee, ThrownWeapon, FlameThrower) on the entity prefab")
    kind = "gun" if bp else "melee" if melee else "thrown" if thrown else "flame" if flame else "other"
    ironsights = pick("viewmodel", "zoomFactor")
    punch = pick("viewmodel", "punchMagnitude")
    sway = pick("viewmodel", "rotationSwayAmount")
    itemdef = pick("item", "shortname")

    # 3. Recoil, sounds and manifest from content.bundle
    print("[3] Recoil, sound definitions and manifest from content.bundle")
    recoil_id = ((bp or {}).get("recoil") or {}).get("m_PathID", 0)
    sound_ids = {r["PathID"] for r in content_rows if r["Type"] == "MonoBehaviour" and "/sound/" in r["Container"]}
    sound_ids |= {s["m_PathID"] for s in attack.get("reloadSounds", [])}
    for key in ("thirdPersonDeploySound", "thirdPersonAimSound", "thirdPersonAimEndSound", "fireModeSound",
                "thirdPersonMeleeSound", "swingEffect", "flameStart3P", "flameLoop3P", "flameStop3P"):
        if isinstance(attack.get(key), dict) and attack[key].get("m_PathID"):
            sound_ids.add(attack[key]["m_PathID"])
    shot_re = re.compile(r"gunshot|fire|attack|shoot|release|launch|swing|throw|strike|whoosh", re.I)
    own_sounds = [r for r in content_rows if r["Type"] == "MonoBehaviour" and "/sound/" in r["Container"]]
    if not any(shot_re.search(r["Name"]) and not any(x in r["Name"].lower() for x in ("select", "dryfire"))
               for r in own_sounds):
        # gunshot SoundDefinitions outside this gun's folder (M92, Rocket Launcher, bows, ...): look them up by name
        prefixes = {prefab.lower(), prefab.lower().replace("_", "-"), folder.lower().replace(" ", "-"),
                    prefab.lower().split("_")[0]}
        prefixes |= {r["Name"].lower().split("-")[0] for r in own_sounds if "-" in r["Name"]}
        prefixes -= {"", "ironsights", "mp5", "weapon", "pistol", "shotgun", "rifle"}
        found = [r for r in studio.asset_list(content, work, ",".join(sorted(p + "-" for p in prefixes)))
                 if r["Type"] == "MonoBehaviour" and shot_re.search(r["Name"])
                 and any(r["Name"].lower().startswith(p + "-") for p in prefixes)
                 and not any(x in r["Name"].lower() for x in ("select", "3p", "dryfire"))]
        print(f"   gunshot sounds from outside the gun folder ({', '.join(sorted(prefixes))}): "
              + (", ".join(sorted({r['Name'] for r in found})) or "none found"))
        sound_ids |= {r["PathID"] for r in found}
    man_rows = [r for r in studio.asset_list(content, work, "assets/manifest.asset")
                if r["Type"] == "MonoBehaviour" and r["Name"] == "manifest"]
    mats_wanted = [r["PathID"] for r in materials] if want("textures") else []
    dumped = studio.json_dump(content, work, [recoil_id, *sound_ids, *mats_wanted, *(r["PathID"] for r in man_rows)])
    recoil = by_id(dumped, recoil_id)
    recoil_new = None
    if recoil and recoil.get("newRecoilOverride", {}).get("m_PathID"):
        recoil_new = by_id(studio.json_dump(content, work, [recoil["newRecoilOverride"]["m_PathID"]]),
                           recoil["newRecoilOverride"]["m_PathID"])
    manifest = by_id(dumped, int(man_rows[0]["PathID"])) if man_rows else None
    guid_to_path = {p["guid"]: p["name"] for p in (manifest or {}).get("prefabProperties", [])}

    # 4. Ammo and bullet
    print("[4] Ammo (items.preload.bundle) and bullet prefab (assetscenes.bundle)")
    ammo_def_id = (((bp or {}).get("primaryMagazine") or {}).get("ammoType") or {}).get("m_PathID", 0)
    # follow the ammo ItemDefinition to its GameObject and components (AssetStudio's container names for shared
    # item objects can be wrong, e.g. pistol ammo is listed under a fish prefab)
    ammo_def = ammo_mod = None
    if ammo_def_id:
        d = by_id(studio.json_dump(preload, work, [ammo_def_id]), ammo_def_id)
        if d:
            ammo_def = d
            go_id = d.get("m_GameObject", {}).get("m_PathID", 0)
            go = by_id(studio.json_dump(preload, work, [go_id]), go_id) or {}
            cids = [c["component"]["m_PathID"] for c in go.get("m_Component", [])]
            comps_a = studio.json_dump(preload, work, cids)
            ammo_mod = next((v for (s, p), v in comps_a.items() if p in cids and "projectileVelocity" in v), None)
    if not ammo_mod and melee:
        # throwable melee (spears, knives, rocks ...): the item prefab carries its own ItemModProjectile
        ammo_mod = pick("item", "projectileVelocity")
    bullet_guid = (ammo_mod or {}).get("projectileObject", {}).get("guid", "")
    if thrown:
        bullet_guid = (thrown.get("prefabToThrow") or {}).get("guid", "") or bullet_guid
    bullet_path = guid_to_path.get(bullet_guid)
    projectile = None
    proj_comps = []  # every component of the projectile prefab with flight or damage data (bullets, rockets, grenades)
    if bullet_path:
        b_rows = [r for r in studio.asset_list(scenes, work, Path(bullet_path).name)
                  if r["Type"] == "GameObject" and r["Name"].lower() == bullet_path.lower()]
        if b_rows:
            src, pid = b_rows[0]["SourceName"], int(b_rows[0]["PathID"])
            go = by_id(studio.json_dump(scenes, work, [pid]), pid, src) or {}
            cids = [c["component"]["m_PathID"] for c in go.get("m_Component", [])]
            bc = studio.json_dump(scenes, work, cids)
            projectile = next((d for (s, p), d in bc.items() if s == src and p in cids and "damageTypes" in d), None)
            flight = ("gravityModifier", "drag", "speed", "explosionRadius", "damageTypes", "timerAmountMin",
                      "initialDistance", "thickness", "swimScale", "minExplosionRadius")
            proj_comps = [d for (s, p), d in bc.items() if s == src and p in cids and any(k in d for k in flight)]

    # bows shoot arrows, launchers rockets/grenades: refine the kind from the ammo
    ammo_name = (ammo_def or {}).get("shortname") or ""
    if bp and (ammo_name.startswith("arrow.") or "arrowRoot" in bp):
        kind = "bow"
    elif bp and (ammo_name.startswith(("ammo.rocket", "ammo.grenadelauncher")) or "rocket" in (bullet_path or "")):
        kind = "launcher"
    print(f"   kind: {kind}, ammo {ammo_name or '-'}, projectile {bullet_path or '-'}")

    # 4b. First-person rig: where Rust's viewmodel prefab puts the skeleton relative to the camera, and the
    # IronSights eye/target points (local to a gun bone). Walks the prefab's transforms in assetscenes.bundle.
    rig = None
    vm_src = roots.get("viewmodel", (None, None))[0]
    if ironsights and vm_src and isinstance(ironsights.get("aimPoint"), dict):
        print("[4b] First-person rig (camera offset, iron sight points) from the viewmodel prefab")
        rig = viewmodel_rig(studio, scenes, work, vm_src, roots["viewmodel"][1], ironsights["aimPoint"]["m_PathID"])

    # materials_by_mesh comes from a separate batched pass (--materials); keep what an earlier run found
    old_wd = out / "weapon_data.json"
    materials_by_mesh = (json.loads(old_wd.read_text(encoding="utf-8")).get("materials_by_mesh") if old_wd.exists() else None) or {}

    # 5. weapon_data.json
    print("[5] Writing weapon_data.json")
    damage = sum(t["amount"] for t in (projectile or {}).get("damageTypes", []))
    vel = (ammo_mod or {}).get("projectileVelocity", 0)
    bp_ = bp or {}

    def first(key):
        return next((d[key] for d in proj_comps if key in d), None)
    explosive = next((d for d in proj_comps if "explosionRadius" in d), None)
    # flight data for bullet/arrow drop later: speed, gravity, drag (Rust units: m, m/s)
    proj_summary = {
        "ammo": ammo_name or None,
        "prefab": bullet_path,
        "velocity_mps": (vel * bp_.get("projectileVelocityScale", 1)) if vel else first("speed"),
        "velocity_spread": (ammo_mod or {}).get("projectileVelocitySpread"),
        "projectiles_per_shot": (ammo_mod or {}).get("numProjectiles"),
        "gravity_modifier": first("gravityModifier"),
        "drag": first("drag"),
        "initial_distance_m": first("initialDistance"),
        "thickness_m": first("thickness"),
        "explosion_radius_m": (explosive or {}).get("explosionRadius"),
        "explosion_damage": sum(t["amount"] for t in (explosive or {}).get("damageTypes", [])) or None,
        "fuse_s": [(explosive or {}).get("timerAmountMin"), (explosive or {}).get("timerAmountMax")] if explosive else None,
    } if (bullet_path or vel) else None
    if melee:
        mdmg = sum(t["amount"] for t in melee.get("damageTypes", []))
        summary = {"kind": kind, "damage": mdmg, "damage_types": melee.get("damageTypes"),
                   "repeatDelay_s": melee.get("repeatDelay"), "attacks_per_minute": round(60 / melee["repeatDelay"]) if melee.get("repeatDelay") else None,
                   "range_m": melee.get("maxDistance"), "attack_radius_m": melee.get("attackRadius"),
                   "automatic": bool(melee.get("isAutomatic")), "deployDelay_s": melee.get("deployDelay"),
                   "throwable": bool(melee.get("canThrowAsProjectile")), "damage_per_shot": mdmg or None}
    elif thrown:
        summary = {"kind": kind, "max_throw_velocity_mps": thrown.get("maxThrowVelocity"),
                   "tumble_velocity": thrown.get("tumbleVelocity"), "repeatDelay_s": thrown.get("repeatDelay"),
                   "deployDelay_s": thrown.get("deployDelay"), "thrown_prefab": bullet_path,
                   "damage_per_shot": (proj_summary or {}).get("explosion_damage")}
    elif flame:
        summary = {"kind": kind, "damage_per_s": flame.get("damagePerSec"), "range_m": flame.get("flameRange"),
                   "radius_m": flame.get("flameRadius"), "max_ammo": flame.get("maxAmmo"),
                   "fuel_per_s": flame.get("fuelPerSec"), "reload_s": flame.get("reloadDuration"),
                   "deployDelay_s": flame.get("deployDelay"), "damage_per_shot": flame.get("damagePerSec")}
    else:
        summary = None
    data = {
        "_source": {"rust_build_id": rust_build_id(rust), "weapon_folder": folder, "prefab": prefab,
                    "note": "Extracted by tools/extract_rust.py. Rust units: metres, seconds, degrees."},
        "item": {k: itemdef.get(k) for k in ("shortname", "itemid", "displayName")} if itemdef else None,
        "kind": kind,
        "summary": summary or {
            "kind": kind,
            "repeatDelay_s": bp_.get("repeatDelay"),
            "rounds_per_minute": round(60 / bp_["repeatDelay"]) if bp_.get("repeatDelay") else None,
            "automatic": bool(bp_.get("automatic")),
            "magazine_size": ((bp_.get("primaryMagazine") or {}).get("definition") or {}).get("builtInSize"),
            "reloadTime_s": bp_.get("reloadTime"),
            "deployDelay_s": bp_.get("deployDelay"),
            "aimCone_deg": bp_.get("aimCone"),
            "hipAimCone_deg": bp_.get("hipAimCone"),
            "aimSway": bp_.get("aimSway"),
            "aimSwaySpeed": bp_.get("aimSwaySpeed"),
            "ammo": (ammo_def or {}).get("shortname"),
            "bullet_damage_base": damage,
            "damageScale": bp_.get("damageScale"),
            "damage_per_shot": round(damage * bp_.get("damageScale", 1), 3) if damage else None,
            "projectile_velocity_mps": vel * bp_.get("projectileVelocityScale", 1) if vel else None,
            "bullet_prefab": bullet_path,
        },
        "projectile": proj_summary,
        "projectile_components": proj_comps,
        "attack_entity": None if bp else attack,
        "materials_by_mesh": materials_by_mesh,
        "recoil": recoil,
        "recoil_new_override": recoil_new,
        "base_projectile": bp,
        "ammo_projectile": ammo_mod,
        "bullet_projectile": projectile,
        "viewmodel": {"ironsights": ironsights, "punch": punch, "sway": sway},
        "viewmodel_rig": rig,
    }
    if want("data"):
        out.mkdir(parents=True, exist_ok=True)
        (out / "weapon_data.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
        print(f"   {out / 'weapon_data.json'}")

    # 6. Meshes (OBJ) and rigs (FBX)
    if want("models"):
        print("[6] Meshes (OBJ, one per part/LOD) and rigs (FBX via Animator)")
        studio.run(content, out / "meshes", "-m", "export", "-t", "mesh", "--filter-by-container", f"{folder}/model",
                   "-g", "containerFull", "-f", "assetName_pathID", "-r")
        if animators:
            # 'skip': binding clips needs an AnimatorController the CLI can't see here; 'all' would bind
            # every one of the bundle's ~5000 clips. AnimationClips are listed in clips.json instead.
            studio.run(content, out / "fbx", "-m", "animator", "--filter-by-pathid",
                       ",".join(r["PathID"] for r in animators), "--fbx-animation", "skip", "-r")
        (out / "clips.json").write_text(json.dumps(
            [{"name": r["Name"], "container": r["Container"], "pathid": r["PathID"]} for r in clips], indent=2))

        # 6b. First-person animation inputs for tools/rust_viewmodel.py: the gun's viewmodel clips + Avatar
        # (model/v_*.fbx), and Rust's arms (assets/content/weapons/new_hands.fbx: Avatar, mesh, FBX).
        print("[6b] Viewmodel clips + Avatar, and Rust's first-person arms")
        # any v_*.fbx: some guns keep every first-person clip in one v_<gun>_anims.fbx (SKS, M39, L96, bows, ...)
        is_v = lambda r: Path(r["Container"].replace("\\", "/")).name.lower().startswith("v_")  # noqa: E731
        vclips = [r for r in clips if is_v(r)]
        vavatar = [r for r in content_rows if r["Type"] == "Avatar" and is_v(r) and "@" not in r["Container"]]
        rig_name = (rig or {}).get("chain", [""])[-2:-1]
        rig_name = rig_name[0] if rig_name else ""
        if rig_name and not any(r["Name"].lower() == rig_name.lower() + "avatar" for r in content_rows if r["Type"] == "Avatar"):
            # the viewmodel rig lives outside this gun's folder (Prototype 17 -> v_glock, M4 -> v_m4_shotgun_rig)
            # or in a file not named v_*: look it up by name across content.bundle
            g_rows = studio.asset_list(content, work, rig_name)
            g_av = [r for r in g_rows if r["Type"] == "Avatar" and r["Name"].lower() == rig_name.lower() + "avatar"]
            have = {r["PathID"] for r in clips} | {r["PathID"] for r in animators}
            g_anim = [r for r in g_rows if r["Type"] == "Animator" and r["PathID"] not in have
                      and Path(r["Container"].replace("\\", "/")).stem.lower() == rig_name.lower()]
            g_clips = [r for r in g_rows if r["Type"] == "AnimationClip" and r["PathID"] not in have
                       and Path(r["Container"].replace("\\", "/")).name.lower().startswith(rig_name.lower())]
            print(f"   rig {rig_name} outside the gun's v_* files: {len(g_av)} Avatar, {len(g_anim)} Animator, "
                  f"{len(g_clips)} more clips ({', '.join(sorted({r['Container'] for r in g_av + g_anim})) or '-'})")
            vavatar += g_av
            vclips += g_clips
            clips = clips + g_clips
            (out / "clips.json").write_text(json.dumps(
                [{"name": r["Name"], "container": r["Container"], "pathid": r["PathID"]} for r in clips], indent=2))
            if g_anim:
                studio.run(content, out / "fbx", "-m", "animator", "--filter-by-pathid",
                           ",".join(r["PathID"] for r in g_anim), "--fbx-animation", "skip", "-r")
        hands = [r for r in studio.asset_list(content, work, "assets/content/weapons/new_hands.fbx")
                 if r.get("Container", "").lower().endswith("new_hands.fbx")]
        hand_ids = [r["PathID"] for r in hands if r["Type"] in ("Avatar", "Mesh", "SkinnedMeshRenderer")]
        hand_anim = [r["PathID"] for r in hands if r["Type"] == "Animator"]
        studio.run(content, out / "anims", "-m", "jsonDump", "--load-all", "--filter-by-pathid",
                   ",".join([r["PathID"] for r in vclips + vavatar] + hand_ids), "-g", "none", "-f", "assetName_pathID", "-r")
        if hand_anim:
            studio.run(content, out / "fbx_hands", "-m", "animator", "--filter-by-pathid", ",".join(hand_anim),
                       "--fbx-animation", "skip", "-r")
        print(f"   {len(vclips)} clips: {', '.join(sorted(r['Name'] for r in vclips))}")

    # 7. Textures
    if want("textures"):
        print("[7] Textures (PNG) from textures.N.bundle")
        tex_ids = set()
        for r in materials:
            m = by_id(dumped, int(r["PathID"]))
            for t in (m or {}).get("m_SavedProperties", {}).get("m_TexEnvs", []):
                pid = t["Value"]["m_Texture"]["m_PathID"]
                if pid:
                    tex_ids.add(str(pid))
        for tb in sorted(shared.glob("textures.*.bundle")):
            if tex_ids:
                studio.run(tb, out / "textures", "-m", "export", "-t", "tex2d", "--filter-by-pathid", ",".join(sorted(tex_ids)),
                           "-g", "none", "-f", "assetName_pathID", "-r")
        if materials:
            (out / "materials.json").write_text(json.dumps(
                {r["Name"]: by_id(dumped, int(r["PathID"])) for r in materials}, indent=2))

    # 8. Audio
    if want("audio") and audio.exists():
        print("[8] Audio (WAV) from audio.bundle")
        clip_ids = set()
        sounds = {}
        for sid in sound_ids:
            d = by_id(dumped, int(sid))
            if not d:
                continue
            ids = [w["audioClip"]["m_PathID"] for w in d.get("weightedAudioClips", [])]
            ids += [w["audioClip"]["m_PathID"] for dc in d.get("distanceAudioClips", []) for w in dc["audioClips"]]
            sounds[d["m_Name"]] = ids
            clip_ids.update(str(i) for i in ids if i)
        if clip_ids:
            studio.run(audio, out / "audio", "-m", "export", "-t", "audio", "--filter-by-pathid", ",".join(sorted(clip_ids)),
                       "-g", "none", "-f", "assetName_pathID", "-r")
        (out / "sounds.json").write_text(json.dumps(sounds, indent=2))

    if not a.keep_work:
        shutil.rmtree(work, ignore_errors=True)
    s = data["summary"]
    if a.only == "all":
        # completion marker + inventory, used by --all to skip finished guns and to report what's missing
        def count(sub, pat):
            return len(list((out / sub).rglob(pat))) if (out / sub).exists() else 0
        n_clips = len([f for f in (out / "anims").glob("*@*.json") if "Avatar" not in f.name
                       and not f.name.startswith(("hand_mesh", "SkinnedMeshRenderer", "Default-Material"))]) if (out / "anims").exists() else 0
        (out / "_extract_done.json").write_text(json.dumps({
            "rust_build_id": rust_build_id(rust), "kind": kind, "summary": s, "projectile": proj_summary,
            "recoil": (recoil_new or recoil or {}).get("m_Name"),
            "counts": {"meshes": count("meshes", "*.obj"), "rig_fbx": count("fbx", "*.fbx"), "hands_fbx": count("fbx_hands", "*.fbx"),
                       "textures": count("textures", "*.png"), "audio": count("audio", "*.wav"), "clips": n_clips},
            "viewmodel_rig": bool(rig),
            "warnings": [w for w, bad in (("no viewmodel rig", bool(bp) and not rig), ("no damage/ammo", not s.get("damage_per_shot")),
                                          ("no recoil", bool(bp) and not (recoil_new or recoil)), ("no viewmodel clips", n_clips == 0),
                                          ("no audio", count("audio", "*.wav") == 0), ("no textures", count("textures", "*.png") == 0))
                         if bad]}, indent=2))
    print(f"\nDone ({kind}): " + ", ".join(f"{k} {v}" for k, v in s.items()
                                           if k != "damage_types" and v not in (None, False)))
    for label, r in (("Recoil", recoil), ("Recoil override (newRecoilOverride)", recoil_new)):
        if r:
            print(f"{label} '{r['m_Name']}': pitch {r['recoilPitchMin']}..{r['recoilPitchMax']}, "
                  f"yaw {r['recoilYawMin']}..{r['recoilYawMax']}, ADS x{r['ADSScale']}, shotsUntilMax {r['shotsUntilMax']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
