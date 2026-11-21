"""Draft mod/weapons/<name>.json for a Rust gun from its extraction, using the SAR (mod/weapons/rust_sar.json) as
the template.

    python tools/new_weapon.py rust_ak                 draft one gun (name from mod/weapon_map.json)
    python tools/new_weapon.py --all                   draft every extracted gun that has no weapon JSON yet
    python tools/new_weapon.py rust_ak --out somewhere write somewhere else (default mod/weapons)
    python tools/new_weapon.py rust_ak --force         overwrite an existing JSON

Everything is read from reference/rust/<rust_ref> (tools/extract_rust.py): the viewmodel prefab chain (which FBX,
which bone the iron sights hang off), mesh and material names, textures (via the material's _MainTex), bones (from
the gun's Avatar), anim clips (pinned to the gun's own viewmodel FBX when Rust ships skins with clashing names),
gunshot/deploy WAVs, clip event -> WAV names for reload sounds, and stats (fire rate, mag, reload, damage).

Each draft gets a "_draft" block listing what it guessed and anything that needs a person or a pipeline change.
Nothing here is game data: it only writes names and numbers into our own JSON.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
from difflib import SequenceMatcher
from pathlib import Path

REPO = Path(os.environ.get("BO3_RUST_REPO") or Path(__file__).resolve().parent.parent)
RUST = REPO / "reference" / "rust"
WEAPONS = REPO / "mod" / "weapons"
TEMPLATE = WEAPONS / "rust_sar.json"
BO3_CSV = REPO / "reference" / "bo3" / "csv" / "zm_levelcommon_weapons.csv"

# Rust damage per shot -> BO3 zombies damage. The SAR (40 per shot) was set to 150 for zombies; keep that ratio so
# the guns stay in Rust's relative order. Tune in game.
DAMAGE_SCALE = 150 / 40
MIN_DAMAGE_FRACTION = 0.8  # Rust bullets fall to ~0.8x at range
VO = {"pistol": "pistol", "smg": "smg", "rifle": "rifle", "shotgun": "shotgun", "mg": "lmg", "sniper": "sniper",
      "launcher": "launcher", "special": "rifle"}
FIRE_TYPE = {True: "Full Auto", False: "Single Shot"}


def stem(f: Path) -> str:
    return f.name.split(" @")[0].rsplit(".", 1)[0]


def norm(s: str) -> str:
    return re.sub(r"(_lod\d+|_high|_mesh\d*|[^a-z0-9])", "", s.lower())


# part-name tokens: a mesh and a material sharing one of these belong together (bullets ride in the magazine)
TOKENS = [("mag", ("mag", "bullet", "clip", "shell")), ("grip", ("grip", "handle")), ("stock", ("stock",)),
          ("barrel", ("barrel",)), ("sight", ("sight",)), ("main", ("main", "body", "receiver", "frame"))]


def tokens(s: str) -> set[str]:
    s = s.lower()
    return {t for t, keys in TOKENS if any(k in s for k in keys)}


# Rust ships skins in the same folders; their materials must not win over the base gun's
SKIN_WORDS = ("ice", "diver", "glass", "jungle", "med", "space", "skin", "tan", "gold", "digital")


def sim(a: str, b: str) -> float:
    pen = 0.1 if any(w in b.lower() for w in SKIN_WORDS) and not any(w in a.lower() for w in SKIN_WORDS) else 0.0
    return _sim(a, b) - pen


def _sim(a: str, b: str) -> float:
    ta, tb = tokens(a), tokens(b)
    if ta and tb and ta & tb:
        return 0.95 + 0.05 * SequenceMatcher(None, norm(a), norm(b)).ratio()
    a, b = norm(a), norm(b)
    if not a or not b:
        return 0.0
    if a in b or b in a:
        return 0.9 + 0.1 * min(len(a), len(b)) / max(len(a), len(b))
    return SequenceMatcher(None, a, b).ratio()


def avatar_bones(ref: Path, vname: str) -> list[str]:
    hits = sorted((ref / "anims").glob(f"{vname}Avatar @*.json"))
    if not hits:
        return []
    found = []

    def walk(o):
        if isinstance(o, dict):
            for k, v in o.items():
                if k == "m_TOS" and isinstance(v, list):
                    for e in v:
                        p = list(e.values())[-1] if isinstance(e, dict) else e[-1]
                        if isinstance(p, str) and p:
                            found.append(p)
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(json.loads(hits[0].read_text(encoding="utf-8")))
    return sorted(set(found))  # full paths, e.g. ROOT_SAR/joint14/magazine/joint10


def textures_by_pathid(ref: Path) -> dict[str, str]:
    out = {}
    for f in (ref / "textures").glob("*.png"):
        m = re.match(r"(.*) @(-?\d+)\.png$", f.name)
        if m:
            out[m.group(2)] = m.group(1)
    return out


def material_textures(ref: Path) -> dict[str, dict[str, str]]:
    """Unity material name -> {unity slot: texture name}"""
    tex = textures_by_pathid(ref)
    mats = json.loads((ref / "materials.json").read_text(encoding="utf-8"))
    out = {}
    for name, m in mats.items():
        envs = {}
        for e in m.get("m_SavedProperties", {}).get("m_TexEnvs", []):
            pid = str(e["Value"]["m_Texture"]["m_PathID"])
            if pid != "0" and pid in tex:
                envs[e["Key"]] = tex[pid]
        out[name] = envs
    return out


def mesh_names(ref: Path, folder: str) -> list[str]:
    dirs = [d for d in (ref / "meshes").rglob(folder) if d.is_dir()]
    names = set()
    for d in dirs:
        for f in d.glob("*.obj"):
            names.add(stem(f))
    return sorted(names)


def base_mesh(n: str) -> str:
    return re.sub(r"_(LOD\d+|HIGH)$", "", n)


def gun_root_bone(paths: list[str]) -> str:
    """The gun/tool's own root bone in a viewmodel Avatar: a top-level bone with children that isn't the arm rig
    (pelvis). Meshes (boneknife_mesh) are top level too, but have no children."""
    tops = [p for p in paths if "/" not in p and p != "pelvis" and any(q.startswith(p + "/") for q in paths)]
    return tops[0] if tops else "joint14"


def pick_clip(ref: Path, clips: list[dict], vname: str, *names: str) -> str | None:
    """First of `names` that exists for this gun's own viewmodel FBX. Returns the clip name, or 'name @pathid' when
    several clips share the name (skins), so the build loads the right file."""
    files = {}
    for f in (ref / "anims").glob("*.json"):
        files.setdefault(f.name.split(" @")[0], []).append(f.name[:-5])
    own = {}
    for c in clips:
        fbx = c["container"].split("/")[-1].lower()
        if fbx.startswith(vname.lower() + "@"):  # v_ak47u@reload.fbx, not v_ak47u_jungle@reload.fbx
            own.setdefault(c["name"], c["pathid"])
    # some rigs prefix every clip with the FBX name (M16A2: v_m16a2_idle, v_m16a2_attack)
    plain = lambda s: re.sub(r"^v_[a-z0-9]+_", "", s.lower())  # noqa: E731
    for n in names:
        for real in files:
            if real.lower() == n.lower() or (real.lower().startswith("v_") and plain(real) == n.lower()):
                if len(files[real]) == 1:
                    return real
                pid = own.get(real)
                if pid:
                    return f"{real} @{pid}"
                return files[real][0]
    return None


def wav_stems(ref: Path) -> list[str]:
    return sorted({stem(f) for f in (ref / "audio").glob("*.wav")})


def clip_events(ref: Path, clip: str | None) -> list[str]:
    if not clip:
        return []
    hits = sorted((ref / "anims").glob(clip + ".json")) or sorted((ref / "anims").glob(clip + " @*.json"))
    if not hits:
        return []
    j = json.loads(hits[0].read_text(encoding="utf-8"))
    return [e.get("data") or e.get("functionName", "") for e in j.get("m_Events", [])]


def bo3_costs() -> dict[str, int]:
    out = {}
    if BO3_CSV.exists():
        with BO3_CSV.open(newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                try:
                    out.setdefault(row["weapon_name"], int(row["cost"]))
                except (KeyError, ValueError):
                    pass
    return out


def draft(name: str, wmap: dict, template: dict) -> tuple[dict, list[str]]:
    info = wmap["rust_guns"][name]
    ref = RUST / info["rust_ref"]
    notes: list[str] = []
    data = json.loads((ref / "weapon_data.json").read_text(encoding="utf-8"))
    s = data.get("summary") or {}
    rig = data.get("viewmodel_rig") or {}
    chain = rig.get("chain") or []
    vname = chain[-2] if len(chain) >= 2 else None
    if not vname:
        raise SystemExit(f"{name}: no viewmodel_rig chain in weapon_data.json (re-run the extraction)")
    vfbx = f"fbx/FBX_Animator/{vname}/{vname}.fbx"
    if not (ref / vfbx).exists():
        notes.append(f"BLOCKER viewmodel FBX {vfbx} not found")
    body_bone = (rig.get("aim_point") or {}).get("bone") or "joint14"
    bone_paths = avatar_bones(ref, vname)
    bones = sorted({p.split("/")[-1] for p in bone_paths})
    if bones and body_bone not in bones:
        # the aim point hangs off a prefab node that isn't an armature bone (Combat Knife: v_boneknife); the gun body
        # is then the rig's own root bone (_Root_Boneknife, axe_bone, machete_root)
        root = gun_root_bone(bone_paths)
        notes.append(f"CHECK aim point node {body_bone} isn't a bone; gun_body_bone = rig root {root}")
        body_bone = root
    if not bones:
        notes.append(f"BLOCKER no {vname}Avatar in anims/ (the Rust anims can't be retargeted)")

    # --- meshes -> materials -> textures
    mt = material_textures(ref)
    vmeshes = [m for m in mesh_names(ref, vname)]
    vbases = sorted({base_mesh(m) for m in vmeshes})
    if not vbases:
        notes.append(f"BLOCKER no viewmodel meshes in meshes/**/{vname}/")
    # _MainTex "<prefix>_bc", or the long Unity name "<prefix>_Albedo" (Salvaged Cleaver); build.py reads both
    usable = {k: dict(v, _MainTex=re.sub(r"_Albedo$", "_bc", v["_MainTex"])) for k, v in mt.items()
              if "_MainTex" in v and re.search(r"(_bc|_Albedo)$", v["_MainTex"])}
    vm_mats, textures = {}, {}
    for b in vbases:
        if not usable:
            break
        best = max(usable, key=lambda k: sim(b, k))
        score = sim(b, best)
        if score < 0.5 and len(usable) > 1:
            # one-material guns: the single Unity material wins; otherwise flag the guess
            notes.append(f"CHECK mesh {b}: guessed material {best} (weak name match {score:.2f})")
        key = re.sub(r"[^a-z0-9]+", "_", best.lower()).strip("_")
        vm_mats[b] = key
        textures[key] = usable[best]["_MainTex"][:-3]
    # per-face materials ("@<Rust material>" entries, batch 3 patch): when a gun has several base materials, a
    # triangle's own FBX material slot picks its texture; the mesh-name entries stay as the fallback
    base_mats = {k: v for k, v in usable.items() if not any(w in k.lower() for w in SKIN_WORDS)}
    slot_map = {}
    if len(base_mats) > 1:
        for k, v in base_mats.items():
            key = re.sub(r"[^a-z0-9]+", "_", k.lower()).strip("_")
            slot_map["@" + k] = key
            textures.setdefault(key, v["_MainTex"][:-3])
        vm_mats.update(slot_map)
        if len(vbases) < len(base_mats):
            notes.append(f"PIPELINE {len(base_mats)} Rust materials on {len(vbases)} mesh(es): per-face '@' material "
                         "entries added (needs the batch 3 patch)")
    barrel = next((b for b in vbases if "barrel" in b.lower()), None)
    if not barrel:
        notes.append("PIPELINE one-piece gun: barrel_mesh 'auto' (front slice of the gun; needs the batch 2 patch)")
        barrel = "auto"
    hidden = [b for b in vbases if re.search(r"sight", b, re.I)]
    if hidden:
        notes.append(f"CHECK sight meshes {hidden}: Rust may hide these until ADS")

    mag_re = r"^(magazine|mag|clip|speedloader)$"
    clip_bones = sorted({p.split("/")[-1] for p in bone_paths
                         if any(re.match(mag_re, part, re.I) for part in p.split("/"))} |
                        {b for b in bones if re.match(r"^(bullet\d*|bullet_\d+|shell)$", b, re.I)})
    bolt_bones = [b for b in bones if re.match(r"^(bolt|slide|charging_handle|pump_handle)$", b, re.I)]
    if "trigger" not in bones:
        notes.append("PIPELINE no 'trigger' bone: alignment needs another anchor")

    # --- world model
    wfbx_dir = sorted((ref / "fbx" / "FBX_Animator").glob("w_*"))
    # the base gun's world model: named like the viewmodel, not a skin, rigged if there's a choice
    wcands = [d for d in wfbx_dir if "@" not in d.name and "mag" not in d.name.lower()]
    wpick = max(wcands, key=lambda d: sim(vname[2:], d.name[2:]) + (0.05 if d.name.endswith("_rigged") else 0.0),
                default=None)
    world = None
    if wpick:
        wmeshes = sorted({base_mesh(m) for m in mesh_names(ref, wpick.name)})
        wmats = {}
        for b in wmeshes:
            if usable:
                best = max(usable, key=lambda k: sim(b, k))
                key = re.sub(r"[^a-z0-9]+", "_", best.lower()).strip("_")
                wmats[b] = key
                textures.setdefault(key, usable[best]["_MainTex"][:-3])
        wmats.update(slot_map)
        wbarrel = next((b for b in wmeshes if "barrel" in b.lower()), "auto")
        world = dict(template["worldmodel"])
        world.update({"fbx": f"fbx/FBX_Animator/{wpick.name}/{wpick.name}.fbx", "xmodel": f"{name}_world",
                      "barrel_mesh": wbarrel, "materials": wmats})
        world.pop("_comment", None)
    else:
        notes.append("CHECK no world model FBX; the gun will use the AP9 world model")

    # --- anims
    clips = json.loads((ref / "clips.json").read_text(encoding="utf-8")) if (ref / "clips.json").exists() else []
    pc = lambda *n: pick_clip(ref, clips, vname, *n)  # noqa: E731
    c_idle = pc("idle")
    c_fire = pc("attack-1", "fire-1", "attack", "fire")
    c_fire_ads = pc("attack-1_ADS", "fire_ADS", "attack_ADS", "fire-1_ADS", "aim_attack", "fireADS", "attackADS")  # FIREADS
    c_reload = pc("reload", "reload_ammo_true")
    c_deploy = pc("deploy")
    c_dry = pc("dryfire")
    c_admire = pc("admire")
    missing = [n for n, c in (("idle", c_idle), ("fire", c_fire), ("reload", c_reload), ("deploy", c_deploy)) if not c]
    if missing:
        notes.append(f"BLOCKER Rust anim clips missing: {', '.join(missing)} (shared/override controller not extracted)")
    if any(c and " @" in c for c in (c_idle, c_fire, c_fire_ads, c_reload, c_deploy, c_dry, c_admire)):
        notes.append("PIPELINE clips pinned as 'name @pathid' (Rust skins reuse the names): build.py's one() must "
                     "accept an exact file stem")
    if pc("reload_begin", "reload_single"):
        notes.append("LATER Rust reloads this gun shell by shell; the draft uses the full 'reload' clip")
    ra = json.loads(json.dumps(template["rust_anims"]))
    anims = [{"name": "idle", "clip": c_idle}, {"name": "fire", "clip": c_fire},
             {"name": "fire_ads", "clip": c_fire_ads or c_fire, "ads": True}, {"name": "reload", "clip": c_reload},
             {"name": "raise", "clip": c_deploy}, {"name": "drop", "clip": c_deploy, "reverse": True, "step": 2},
             {"name": "ads_up", "type": "ads_blend", "frames": 10},
             {"name": "ads_down", "type": "ads_blend", "frames": 10, "reverse": True}]
    if c_dry:
        anims.append({"name": "dryfire", "clip": c_dry})
    if c_admire:
        anims.append({"name": "inspect", "clip": c_admire})
    ra.update({"gun_fbx": vfbx, "gun_avatar": f"anims/{vname}Avatar", "gun_body_bone": body_bone,
               "barrel_mesh": barrel, "anims": [a for a in anims if a.get("clip") or a.get("type")]})
    ra["_comment"] = "Drafted by tools/new_weapon.py; offsets copied from the SAR, tune in game."

    # --- sounds
    wavs = wav_stems(ref)
    body = sorted(w for w in wavs if re.search(r"-gunshot-body-0\d\d?$", w))
    sounds = None
    if body:
        prefix = body[0][: body[0].index("-gunshot-body-")]
        variants = [w.rsplit("-", 1)[1] for w in body]
        layers = [[f"{prefix}-gunshot-body-{{n}}", 0, 1.0]]
        if all(f"{prefix}-gunshot-mech-{v}" in wavs for v in variants):
            layers.append([f"{prefix}-gunshot-mech-{{n}}", 0, 0.8])
        if all(f"{prefix}-gunshot-tail-outdoor-{v}" in wavs for v in variants):
            layers.append([f"{prefix}-gunshot-tail-outdoor-{{n}}", 0, 0.6])
        sounds = {"fire": {"variants": variants, "layers": layers}}
        skinny = lambda w: (any(k in w.lower() for k in SKIN_WORDS), len(w))  # noqa: E731  base gun first
        deploy = sorted((w for w in wavs if w.endswith("-deploy") or w.endswith("-deploy-01")), key=skinny)
        if deploy:
            sounds["simple"] = {"raise": [deploy[0]], "first_raise": [deploy[0]]}
        # Rust clip events name effects (grab_magazine), not WAVs (ak74u-grab-magazine): map them
        ev_map = {}
        for ev in sorted(set(clip_events(ref, c_reload))):
            if ev in wavs:
                continue
            cand = [w for w in wavs if norm(ev) and norm(ev) in norm(w) and "3p" not in w]
            if cand:
                ev_map[ev] = min(cand, key=skinny)
            else:
                notes.append(f"CHECK reload event '{ev}' has no matching WAV (silent)")
        sounds["reloads"] = template["sounds"]["reloads"]
        if ev_map:
            ra["event_sounds"] = ev_map
            notes.append("PIPELINE rust_anims.event_sounds maps clip events to WAVs; build_sounds must apply it")
    else:
        notes.append("BLOCKER no '*-gunshot-body-0N' WAVs (gunshot audio not extracted, or uses a shared bank)")

    # --- stats
    f = json.loads(json.dumps(template["fields"]))
    f.pop("_comment", None)
    rpm = s.get("repeatDelay_s") or 0.175
    dmg = float(s.get("damage_per_shot") or 40)
    bp = data.get("bullet_projectile") or {}
    ap = data.get("ammo_projectile") or {}
    pellets = int(ap.get("numProjectiles") or 1)
    if pellets > 1:  # shotguns: Rust's damage is per pellet
        dmg = float(sum(t.get("amount", 0) for t in bp.get("damageTypes", [])) or dmg) * \
            float((data.get("base_projectile") or {}).get("damageScale") or 1.0)
    lo_frac = float((bp.get("damageMultipliers") or {}).get("y") or MIN_DAMAGE_FRACTION)
    near_m, far_m = [float((bp.get("damageDistances") or {}).get(a) or d) for a, d in (("x", 20.0), ("y", 100.0))]
    hi = round(dmg * DAMAGE_SCALE)
    lo = max(1, round(hi * lo_frac))
    inch = 39.37
    reload_t = float(s.get("reloadTime_s") or 3.0)
    deploy_t = float(s.get("deployDelay_s") or 1.0)
    f.update({"displayName": f"BO3_RUST_{name.upper()}", "gunModel": f"{name}_view", "ammoName": name,
              "clipName": name, "weaponClass": {"pistol": "pistol", "smg": "smg", "shotgun": "spread",
                                                 "mg": "mg"}.get(info["class"], "rifle"),
              "fireType": FIRE_TYPE[bool(s.get("automatic")) and int(s.get("magazine_size") or 2) > 1], "fireTime": f"{rpm:g}", "lastFireTime": f"{rpm:g}",
              "clipSize": str(int(s.get("magazine_size") or 10)), "reloadTime": f"{reload_t:g}",
              "reloadEmptyTime": f"{reload_t:g}", "raiseTime": f"{deploy_t:g}", "firstRaiseTime": f"{deploy_t:g}",
              "emptyRaiseTime": f"{deploy_t:g}", "reloadAddTime": f"{reload_t * 0.32:.2f}",
              "reloadEmptyAddTime": f"{reload_t * 0.32:.2f}", "reloadQuickTime": f"{reload_t * 0.5:.2f}",
              "reloadQuickEmptyTime": f"{reload_t * 0.5:.2f}", "reloadQuickAddTime": f"{reload_t * 0.16:.2f}",
              "damage": str(hi), "damage2": str(round(hi - (hi - lo) * 0.33)), "damage3": str(round(hi - (hi - lo) * 0.66)),
              "damage4": str(lo), "damage5": str(lo), "minDamage": str(lo),
              "maxDamageRange": str(round(near_m * inch)),
              "damageRange2": str(round((near_m + (far_m - near_m) * 0.25) * inch)),
              "damageRange3": str(round((near_m + (far_m - near_m) * 0.5) * inch)),
              "damageRange4": str(round((near_m + (far_m - near_m) * 0.75) * inch)),
              "damageRange5": str(round(far_m * inch)), "minDamageRange": str(round(far_m * inch))})
    if pellets > 1:
        f["shotCount"] = str(pellets)
        notes.append(f"CHECK shotgun: {pellets} pellets x {hi} dmg; Rust's {ap.get('projectileSpread')} deg pellet "
                     "spread isn't mapped to a BO3 field yet (uses the cloned SMG spread)")

    # --- zombies registration
    costs = bo3_costs()
    walls = [k for k, v in wmap["bo3_weapons"].items() if v["rust"] == name and v.get("wall") is True]
    cost = next((costs[k] for k in walls if k in costs), 1000 if info["class"] != "pistol" else 500)
    zm = {"cost": cost, "walls": walls, "in_box": info.get("in_box", True), "vo": VO.get(info["class"], "rifle")}

    out = json.loads(json.dumps(template))
    out.update({"_comment": f"Rust {info['display']} as a BO3 zombies weapon. Drafted by tools/new_weapon.py from "
                f"reference/rust/{info['rust_ref']} (Rust: {s.get('rounds_per_minute')} rpm, "
                f"{'auto' if s.get('automatic') else 'semi'}, {s.get('magazine_size')} rounds, {reload_t:g} s reload, "
                f"{dmg:g} dmg/{'pellet' if pellets > 1 else 'shot'}). Stats and offsets are first guesses to tune in game.",
                "name": name, "asset": f"{name}_zm", "rust_weapon": info["rust_ref"], "fields": f, "zm": zm,
                "textures": textures, "rust_anims": ra})
    vm = out["viewmodel"]
    vm.update({"fbx": vfbx, "xmodel": f"{name}_view", "bone_groups": {"tag_clip": clip_bones, "tag_bolt_animate": bolt_bones},
               "trigger_group": "trigger", "barrel_mesh": barrel, "materials": vm_mats})
    if world:
        out["worldmodel"] = world
    else:
        out.pop("worldmodel", None)
    if sounds:
        out["sounds"] = sounds
    else:
        out.pop("sounds", None)
    out["_draft"] = notes or ["no issues found"]
    return out, notes


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("names", nargs="*")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--out", type=Path, default=WEAPONS)
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    wmap = json.loads((REPO / "mod" / "weapon_map.json").read_text(encoding="utf-8"))
    template = json.loads(TEMPLATE.read_text(encoding="utf-8"))
    names = a.names
    if a.all:
        names = [n for n, i in wmap["rust_guns"].items() if (RUST / i["rust_ref"] / "weapon_data.json").exists()]
    a.out.mkdir(parents=True, exist_ok=True)
    for n in names:
        if n not in wmap["rust_guns"]:
            print(f"{n}: not in mod/weapon_map.json")
            continue
        dest = a.out / f"{n}.json"
        if dest.exists() and not a.force and dest.resolve() != TEMPLATE.resolve():
            print(f"{n}: {dest} exists (use --force)")
            continue
        if dest.resolve() == TEMPLATE.resolve():
            continue
        try:
            w, notes = draft(n, wmap, template)
        except SystemExit as e:
            print(f"{n}: {e}")
            continue
        dest.write_text(json.dumps(w, indent=2) + "\n", encoding="utf-8")
        kinds = sorted({x.split()[0] for x in notes}) or ["ok"]
        print(f"{n}: wrote {dest.name}  [{', '.join(kinds)}]")
        for x in notes:
            print(f"   - {x}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
