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
    "semi_auto_rifle": {"folder": "semi auto rifle", "prefab": "semi_auto_rifle"},
}

PATHID_RE = re.compile(r"@(-?\d+)\.json$")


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
    ap.add_argument("--weapon", required=True, help="output folder name, e.g. semi_auto_rifle")
    ap.add_argument("--folder", help='Rust folder under Assets/Prefabs/Weapons/, e.g. "semi auto rifle"')
    ap.add_argument("--prefab", help="Rust prefab base name, e.g. semi_auto_rifle")
    ap.add_argument("--only", choices=["all", "data", "models", "textures", "audio"], default="all")
    ap.add_argument("--keep-work", action="store_true", help="keep the raw JSON dumps in <out>/_work")
    ap.add_argument("-v", "--verbose", action="store_true", help="print the CLI command lines")
    a = ap.parse_args()

    known = KNOWN.get(a.weapon, {})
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
    print(f"Weapon '{prefab}' in Assets/Prefabs/Weapons/{folder}/ -> {out}\n")

    # 1. What content.bundle has for this weapon
    print("[1] Listing content.bundle assets")
    content_rows = studio.asset_list(content, work, f"weapons/{folder}/")
    content_rows = [r for r in content_rows if f"weapons/{folder}/" in r.get("Container", "").lower()]
    meshes = [r for r in content_rows if r["Type"] == "Mesh"]
    animators = [r for r in content_rows if r["Type"] == "Animator"]
    clips = [r for r in content_rows if r["Type"] == "AnimationClip"]
    materials = [r for r in content_rows if r["Type"] == "Material"]
    if not content_rows:
        sys.exit(f"Nothing found under weapons/{folder}/. Pass --folder with the right Rust folder name.")

    # 2. Prefabs from assetscenes.bundle
    print("[2] Reading prefabs from assetscenes.bundle")
    kinds = ("entity", "viewmodel", "worldmodel", "item")
    scene_rows = studio.asset_list(scenes, work, ",".join(f"{prefab}.{k}.prefab" for k in kinds))
    roots = {}
    for r in scene_rows:
        for k in kinds:
            if r["Type"] == "GameObject" and r["Name"].lower().endswith(f"/{prefab}.{k}.prefab"):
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

    bp = pick("entity", "repeatDelay")  # BaseProjectile
    if not bp:
        sys.exit("No BaseProjectile found on the entity prefab; is this a gun?")
    ironsights = pick("viewmodel", "zoomFactor")
    punch = pick("viewmodel", "punchMagnitude")
    sway = pick("viewmodel", "rotationSwayAmount")
    itemdef = pick("item", "shortname")

    # 3. Recoil, sounds and manifest from content.bundle
    print("[3] Recoil, sound definitions and manifest from content.bundle")
    recoil_id = bp["recoil"]["m_PathID"]
    sound_ids = {r["PathID"] for r in content_rows if r["Type"] == "MonoBehaviour" and "/sound/" in r["Container"]}
    sound_ids |= {s["m_PathID"] for s in bp.get("reloadSounds", [])}
    for key in ("thirdPersonDeploySound", "thirdPersonAimSound", "thirdPersonAimEndSound", "fireModeSound"):
        if isinstance(bp.get(key), dict):
            sound_ids.add(bp[key]["m_PathID"])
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
    ammo_def_id = bp["primaryMagazine"]["ammoType"]["m_PathID"]
    ammo_rows = studio.asset_list(preload, work, "assets/prefabs/ammo/")
    ammo_container = next((r["Container"] for r in ammo_rows if int(r["PathID"]) == ammo_def_id), None)
    ammo_ids = [r["PathID"] for r in ammo_rows if r["Container"] == ammo_container
                and r["Name"] in ("ItemDefinition", "ItemModProjectile")]
    ammo = studio.json_dump(preload, work, ammo_ids)
    ammo_def = next((d for d in ammo.values() if "shortname" in d), None)
    ammo_mod = next((d for d in ammo.values() if "projectileVelocity" in d), None)
    bullet_path = guid_to_path.get((ammo_mod or {}).get("projectileObject", {}).get("guid", ""))
    projectile = None
    if bullet_path:
        b_rows = [r for r in studio.asset_list(scenes, work, Path(bullet_path).name)
                  if r["Type"] == "GameObject" and r["Name"].lower() == bullet_path.lower()]
        if b_rows:
            src, pid = b_rows[0]["SourceName"], int(b_rows[0]["PathID"])
            go = by_id(studio.json_dump(scenes, work, [pid]), pid, src) or {}
            cids = [c["component"]["m_PathID"] for c in go.get("m_Component", [])]
            bc = studio.json_dump(scenes, work, cids)
            projectile = next((d for (s, p), d in bc.items() if s == src and p in cids and "damageTypes" in d), None)

    # 5. weapon_data.json
    print("[5] Writing weapon_data.json")
    damage = sum(t["amount"] for t in (projectile or {}).get("damageTypes", []))
    vel = (ammo_mod or {}).get("projectileVelocity", 0)
    data = {
        "_source": {"rust_build_id": rust_build_id(rust), "weapon_folder": folder, "prefab": prefab,
                    "note": "Extracted by tools/extract_rust.py. Rust units: metres, seconds, degrees."},
        "item": {k: itemdef.get(k) for k in ("shortname", "itemid", "displayName")} if itemdef else None,
        "summary": {
            "repeatDelay_s": bp.get("repeatDelay"),
            "rounds_per_minute": round(60 / bp["repeatDelay"]) if bp.get("repeatDelay") else None,
            "automatic": bool(bp.get("automatic")),
            "magazine_size": bp["primaryMagazine"]["definition"]["builtInSize"],
            "reloadTime_s": bp.get("reloadTime"),
            "deployDelay_s": bp.get("deployDelay"),
            "aimCone_deg": bp.get("aimCone"),
            "hipAimCone_deg": bp.get("hipAimCone"),
            "aimSway": bp.get("aimSway"),
            "aimSwaySpeed": bp.get("aimSwaySpeed"),
            "ammo": (ammo_def or {}).get("shortname"),
            "bullet_damage_base": damage,
            "damageScale": bp.get("damageScale"),
            "damage_per_shot": round(damage * bp.get("damageScale", 1), 3) if damage else None,
            "projectile_velocity_mps": vel * bp.get("projectileVelocityScale", 1) if vel else None,
            "bullet_prefab": bullet_path,
        },
        "recoil": recoil,
        "recoil_new_override": recoil_new,
        "base_projectile": bp,
        "ammo_projectile": ammo_mod,
        "bullet_projectile": projectile,
        "viewmodel": {"ironsights": ironsights, "punch": punch, "sway": sway},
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
    print(f"\nDone. {s['rounds_per_minute']} rpm, mag {s['magazine_size']}, reload {s['reloadTime_s']} s, "
          f"{s['damage_per_shot']} dmg, {s['projectile_velocity_mps']} m/s")
    for label, r in (("Recoil", recoil), ("Recoil override (newRecoilOverride)", recoil_new)):
        if r:
            print(f"{label} '{r['m_Name']}': pitch {r['recoilPitchMin']}..{r['recoilPitchMax']}, "
                  f"yaw {r['recoilYawMin']}..{r['recoilYawMax']}, ADS x{r['ADSScale']}, shotsUntilMax {r['shotsUntilMax']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
