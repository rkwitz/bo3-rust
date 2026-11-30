"""Build the bo3-rust mod into <BO3_DIR>\\mods\\<MOD_NAME>\\ and link it with the Mod Tools.

Usage:
    python tools/build.py                 # convert + stage + copy + gdtdb + link
    python tools/build.py --no-link       # everything up to the copy into mods\\ (no Mod Tools run)
    python tools/build.py --only-weapon rust_sar

Needs: .env or Steam autodetect for BO3 (with Mod Tools) and Rust, Blender (BLENDER_EXE or default install),
Python with Pillow, and the Rust extraction for each weapon (python tools/extract_rust.py --weapon <w>).

What it does, per weapon in mod/weapons/*.json:
  1. Rust textures (reference/rust/<w>/textures) -> BO3 .tif images (colour, normal, gloss, spec, occlusion).
  2. Rust viewmodel FBX -> <xmodel>.xmodel_bin via Blender + tools/blender_rust_viewmodel.py, lined up with
     the AP9 (Kuda) so the stock AP9 viewmodel anims hold it. Alignment is measured from your Mod Tools files.
  3. A GDT made by cloning the stock entries named in the JSON from your Mod Tools install
     (weapon, attachment, xmodel, material, images) and applying our overrides.
Then it copies mod/zone_source (and scripts/gamedata when they exist) plus the generated files into
<BO3_DIR>\\mods\\<MOD_NAME>\\, runs gdtdb /update and linker_modtools.exe with the TA_* environment the
Mod Tools Launcher uses (set for these processes only), and writes logs to build/logs/.
It writes only inside build/, reference/ and <BO3_DIR>\\mods\\<MOD_NAME>\\ (plus the Mod Tools' own caches:
gdtdb\\gdt.db and share\\assetconvert, which the launcher also updates). It never starts the game.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import time
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import doctor  # noqa: E402
import xbin  # noqa: E402
import attachments  # noqa: E402  (Rust weapon attachments)

ATT_CFG = attachments.load()

REPO = doctor.REPO
MOD_SRC = REPO / "mod"
BUILD = REPO / "build"
LOGS = BUILD / "logs"
GUN_CACHE = BUILD / "cache" / "guns"  # GUNCACHE28

BLOCK_RE = re.compile(r'^\t"([^"]+)" ([(\[]) "([^"]+)" [)\]]\s*$')
FIELD_RE = re.compile(r'^\t\t"([^"]+)" "(.*)"\s*$')


# ------------------------------------------------------------------ GDT text
def parse_gdt(path: Path) -> dict[str, dict]:
    """{entry name: {"kind": "(" or "[", "type": gdf or parent, "fields": {k: v}}} (insertion ordered)."""
    entries, cur = {}, None
    for line in path.read_text(encoding="latin-1").splitlines():
        m = BLOCK_RE.match(line)
        if m:
            cur = {"kind": m.group(2), "type": m.group(3), "fields": {}}
            entries[m.group(1)] = cur
            continue
        f = FIELD_RE.match(line)
        if f and cur is not None:
            cur["fields"][f.group(1)] = f.group(2)
    return entries


def gdt_text(entries: list[tuple[str, str, dict]]) -> str:
    out = ["{"]
    for name, gdf, fields in entries:
        out += [f'\t"{name}" ( "{gdf}" )', "\t{"]
        out += [f'\t\t"{k}" "{v}"' for k, v in sorted(fields.items(), key=lambda kv: kv[0].lower())]
        out.append("\t}")
    out.append("}")
    return "\r\n".join(out) + "\r\n"


def gdt_path(p: str) -> str:
    """GDT strings escape backslashes, so a Windows path is written with doubled ones (as the stock GDTs do)."""
    return p.replace("\\", "\\\\")


def clone(entries: dict, name: str, overrides: dict, what: str) -> dict:
    if name not in entries:
        raise SystemExit(f"{what}: stock entry '{name}' not found")
    e = entries[name]
    if e["kind"] != "(":
        raise SystemExit(f"{what}: '{name}' is a derived entry; pick its base entry")
    fields = dict(e["fields"])
    unknown = [k for k in overrides if not k.startswith("_") and k not in fields]
    if unknown:
        print(f"   note: {what} adds fields the stock entry doesn't have: {', '.join(unknown)}")
    fields.update({k: v for k, v in overrides.items() if not k.startswith("_")})
    return fields


# ------------------------------------------------------------------ helpers
def run(cmd: list[str], log: Path, env=None, cwd=None, timeout=3600) -> int:
    LOGS.mkdir(parents=True, exist_ok=True)
    print("   $ " + " ".join(f'"{c}"' if " " in str(c) else str(c) for c in cmd))
    with open(log, "w", encoding="utf-8", errors="replace") as fh:
        p = subprocess.run([str(c) for c in cmd], stdout=fh, stderr=subprocess.STDOUT, env=env, cwd=cwd, timeout=timeout)
    print(f"   exit {p.returncode}, log {log.relative_to(REPO)}")
    return p.returncode


def find_blender(env: dict) -> Path:
    b = env.get("BLENDER_EXE") or shutil.which("blender")
    if not b and sys.platform == "win32":
        hits = sorted(Path(r"C:\Program Files\Blender Foundation").glob("Blender*/blender.exe"))
        b = str(hits[-1]) if hits else None
    if not b or not Path(b).exists():
        raise SystemExit("Blender not found; set BLENDER_EXE in .env")
    return Path(b)


def material_stats(model: dict, mat_name: str):
    idx = next((m["index"] for m in model["materials"] if m["name"] == mat_name), None)
    if idx is None:
        raise SystemExit(f"material {mat_name} not in reference model")
    pts = [model["verts"][c["vert"]]["offset"] for f in model["faces"] if f["material"] == idx for c in f["corners"]]
    ctr = [sum(p[i] for p in pts) / len(pts) for i in range(3)]
    mn = [min(p[i] for p in pts) for i in range(3)]
    mx = [max(p[i] for p in pts) for i in range(3)]
    return ctr, mn, mx


def bone_pose(model: dict, name: str) -> dict:
    b = next((b for b in model["bones"] if b["name"].lower() == name.lower()), None)
    if b is None:
        raise SystemExit(f"bone {name} not found")
    return {k: list(b[k]) for k in ("offset", "x", "y", "z")}


# ------------------------------------------------------------------ steps
def rust_material_occ(bc: Path, ref: Path):
    """RUSTAO: (occlusion map file or None, _OcclusionStrength) of the Rust material whose _MainTex is this colour
    map (files are named "<name> @<path id>.png"); None when materials.json has no such material."""
    mp = ref / "materials.json"
    if " @" not in bc.name or not mp.exists():
        return None
    pid = bc.name.split(" @")[1][:-4]
    for m in json.loads(mp.read_text(encoding="utf-8")).values():
        props = m.get("m_SavedProperties") or {}
        tex = {t["Key"]: str(t["Value"]["m_Texture"]["m_PathID"]) for t in props.get("m_TexEnvs", [])}
        if tex.get("_MainTex") != pid:
            continue
        fl = {c["Key"]: c["Value"] for c in props.get("m_Floats", [])}
        occ = tex.get("_OcclusionMap", "0")
        hits = sorted(bc.parent.glob(f"* @{occ}.png")) if occ != "0" else []
        return (hits[0] if hits else None, float(fl.get("_OcclusionStrength", 1.0)))
    return None


def convert_textures(w: dict, ref: Path, out: Path) -> dict[str, dict[str, str]]:
    """Returns {material key: {map letter: tif path}}."""
    from PIL import Image
    tex_dir = ref / "textures"
    out.mkdir(parents=True, exist_ok=True)
    result = {}
    # Rust authors its albedo darker and its smoothness lower than BO3 weapons (Rust's renderer/exposure brightens
    # them); AP9 colour maps average ~110, the SAR's ~70, AP9 gloss ~250 vs Rust smoothness ~70-110. These two knobs
    # (mod/weapons/<w>.json "texture_tuning") bring them toward BO3's ranges.
    tune = w.get("texture_tuning", {})
    # TEXRULE: one Unity Standard -> BO3 rule for every gun (no per-gun gain / gloss gamma)
    import numpy as np

    def _lin(a):  # sRGB 0..255 -> linear 0..1
        a = a / 255.0
        return np.where(a <= 0.04045, a / 12.92, ((a + 0.055) / 1.055) ** 2.4)

    def _srgb(a):  # linear 0..1 -> sRGB 0..255 uint8
        a = np.clip(a, 0.0, 1.0)
        return np.clip(np.round(255.0 * np.where(a <= 0.0031308, a * 12.92, 1.055 * a ** (1 / 2.4) - 0.055)), 0, 255).astype(np.uint8)

    def _gloss(sv):  # Unity smoothness -> BO3 gloss (glossRange 0..17: power 2^(17 g))
        import math as _m
        a_ = max(1e-4, (1.0 - sv) ** 2)
        return min(1.0, max(0.0, _m.log2(max(1.0, 2.0 / (a_ * a_) - 2.0)) / 17.0))
    lut_c = list(range(256))
    lut_g = [round(255 * _gloss(i / 255)) for i in range(256)]
    for key, prefix in w["textures"].items():
        if key.startswith("_"):
            continue
        # Rust's usual suffixes, then the long Unity names some newer items use (Salvaged Cleaver: _Albedo, _Normal,
        # _AO, _Metallic = metallic R + smoothness A, the same layout as _mg)
        long_names = {"bc": ["Albedo", "albedo"], "nrm": ["Normal", "normal"], "ao": ["AO", "Occlusion"],
                      "mg": ["Metallic", "metallic"]}

        def find(suffix):
            # "texture_from": other Rust weapons whose textures this one shares (e.g. the shotgun shell)
            for d in [tex_dir] + [ref.parent / x / "textures" for x in w.get("texture_from", [])]:
                for sfx in [suffix] + long_names.get(suffix, []):
                    hits = sorted(d.glob(f"{prefix}_{sfx} @*.png")) or sorted(d.glob(f"{prefix}_{sfx}.png"))
                    if sfx == suffix and not hits:
                        hits = sorted(d.glob(f"{prefix}_{sfx}*.png"))
                    if hits:
                        return hits[0]
            return None
        bc, nrm, sg, ao = find("bc"), find("nrm"), find("sg"), find("ao")
        mg = None if sg else find("mg")
        if not bc:
            raise SystemExit(f"no {prefix}_bc texture in {tex_dir}; run tools/extract_rust.py first")
        ao_s = 1.0
        rm = rust_material_occ(bc, ref)
        if rm:  # Rust's own occlusion map and strength for this material (names don't always share the prefix)
            ao, ao_s = (rm[0] or ao), rm[1]
        ao_lut = [round(255 - ao_s * (255 - v)) for v in range(256)]
        maps = {}
        base = f"{w['name']}_{key}"
        def save(img, letter):
            p = out / f"{base}_{letter}.tif"
            img.save(p, compression="tiff_lzw")
            maps[letter] = p
        col = Image.open(bc).convert("RGB").point(lut_c * 3)
        # TEXRULE: Unity's diffuse energy rule (linear): metallic maps albedo x (1 - m) x 0.96; specular maps
        # albedo x (1 - max(spec))
        _alb = _lin(np.asarray(col, dtype=np.float64))
        if sg:
            _sp = _lin(np.asarray(Image.open(sg).convert("RGB").resize(col.size), dtype=np.float64))
            _alb = _alb * (1.0 - _sp.max(axis=2, keepdims=True))
        elif mg:
            _m = np.asarray(Image.open(mg).convert("RGBA").getchannel("R").resize(col.size), dtype=np.float64)[..., None] / 255.0
            _alb = _alb * (1.0 - _m) * 0.96
        col = Image.fromarray(_srgb(_alb), "RGB")
        if ao and tune.get("bake_ao"):
            # Rust darkens bores and seams with the occlusion map; bake it into the colour so holes read as holes
            from PIL import ImageChops
            occ = Image.open(ao).convert("L").point(ao_lut).resize(col.size).convert("RGB")
            col = ImageChops.multiply(col, occ)
        save(col, "c")
        if nrm:
            save(Image.open(nrm).convert("RGB"), "n")
        if sg:
            im = Image.open(sg).convert("RGBA")
            save(im.convert("RGB"), "s")
            save(im.getchannel("A").point(lut_g), "g")
        elif mg:
            # Unity metallic workflow: spec colour = lerp(dielectric 0.04 linear ~ sRGB 56, albedo, metallic)
            im = Image.open(mg).convert("RGBA")
            raw = Image.open(bc).convert("RGB")
            # TEXRULE: F0 = lerp(0.04, albedo, metallic) in linear space
            _m = np.asarray(im.getchannel("R").resize(raw.size), dtype=np.float64)[..., None] / 255.0
            _f0 = 0.04 * (1.0 - _m) + _lin(np.asarray(raw, dtype=np.float64)) * _m
            save(Image.fromarray(_srgb(_f0), "RGB"), "s")
            save(im.getchannel("A").point(lut_g), "g")
        if ao:
            save(Image.open(ao).convert("RGB").getchannel("R").point(ao_lut), "o")
        result[key] = {k: str(v) for k, v in maps.items()}
        print(f"   {base}: {', '.join(sorted(maps))}")
    return result


def with_melee_knife(w: dict) -> dict:
    """MELEEKNIFE28: a Rust gun (rust_anims, no "melee" block) gets the Rust Combat Knife melee from
    mod/melee_knife.json: the knife's textures, its mesh material, its slash clips as the melee anims and the BO3
    melee anim slots. Returns a new dict; the knife rig itself is added in build_rust_viewmodel (w["_melee_knife"])."""
    mk_path = MOD_SRC / "melee_knife.json"
    if not mk_path.exists() or not w.get("rust_anims") or w.get("melee"):
        return w
    mk = json.loads(mk_path.read_text())
    if not mk.get("enabled", True):
        return w
    w = json.loads(json.dumps(w))
    w["_melee_knife"] = mk
    w["textures"] = dict(w["textures"], **{mk["texture_key"]: mk["texture_prefix"]})
    w["texture_from"] = list(w.get("texture_from", [])) + [mk["rust_weapon"]]
    w["viewmodel"]["materials"] = dict(w["viewmodel"].get("materials", {}), **mk["mesh_materials"])
    ra = w["rust_anims"]
    ra["gdt_anims"] = dict(ra.get("gdt_anims", {}), **mk["gdt_anims"])
    return w


# THIRDP36: third person, separate from first person. mod/third_person.json: hand_offset (one offset for every gun's
# world model, from Rust's hand prop bone to BO3's tag_weapon_right) and anim_types (BO3 playerAnimType per
# weapon_map.json class, so each gun gets its class's third-person hold instead of the AP9 template's).
TP_CFG = json.loads((MOD_SRC / "third_person.json").read_text(encoding="utf-8")) if (MOD_SRC / "third_person.json").exists() else {}


def world_in_hand(w: dict, ref: Path) -> bool:
    """Rust holds this world model by its origin in the right hand (handBone r_prop). Launchers and the Minigun sit
    on the left hand (l_prop), which BO3 has no slot for, so they keep the old muzzle placement."""
    if not TP_CFG or (w.get("worldmodel") or {}).get("keep_muzzle_align"):
        return False
    try:
        return json.loads((ref / "weapon_data.json").read_text(encoding="utf-8"))["base_projectile"].get("handBone") == "r_prop"
    except (OSError, KeyError, ValueError):
        return False


def third_person_anim(name: str) -> str | None:
    cls = ((json.loads((MOD_SRC / "weapon_map.json").read_text(encoding="utf-8")).get("rust_guns") or {}).get(name) or {}).get("class")
    return (TP_CFG.get("anim_types") or {}).get(name) or (TP_CFG.get("anim_types") or {}).get(cls or "")


def build_weapon(w: dict, bo3: Path, mod_name: str, stage: Path, blender: Path) -> str:
    name = w["name"]
    ref = REPO / "reference" / "rust" / w["rust_weapon"]
    if not (ref / "weapon_data.json").exists():
        raise SystemExit(f"{ref} missing. Run: python tools/extract_rust.py --weapon {w['rust_weapon']}")
    vm = w["viewmodel"]
    print(f"[{name}] textures")
    tex = convert_textures(w, ref, stage / "images" / name)

    print(f"[{name}] measuring the AP9 for alignment")
    al = vm["align_to"]
    ap9 = xbin.read_xmodel(bo3 / al["model"])
    trig, _, _ = material_stats(ap9, al["trigger_material"])
    _, bmn, bmx = material_stats(ap9, al["barrel_material"])
    align = {"trigger": [trig[0], 0.0, trig[2]], "bore_z": (bmn[2] + bmx[2]) / 2}
    fixed = {tag: bone_pose(xbin.read_xmodel(bo3 / src), tag) for tag, src in vm["anim_bones_from"].items() if not tag.startswith("_")}
    print(f"   trigger x {align['trigger'][0]:.2f} z {align['trigger'][2]:.2f}, bore z {align['bore_z']:.2f}; fixed bones {', '.join(fixed)}")

    print(f"[{name}] viewmodel -> xmodel_bin (Blender)")
    xdir = stage / "model_export" / name
    xdir.mkdir(parents=True, exist_ok=True)
    ra = w.get("rust_anims")
    # with Rust arms/anims the static gun model is only used to line up the world model
    xout = xdir / (f"{vm['xmodel']}_static.xmodel_bin" if ra else f"{vm['xmodel']}.xmodel_bin")  # linker reads *_bin directly
    cfg = {"fbx": str(ref / vm["fbx"]), "out": str(xout), "report": str(xdir / f"{vm['xmodel']}.json"),
           "units_per_blender_unit": vm.get("units_per_blender_unit", 3937.0), "align": align,
           "bone_groups": vm["bone_groups"], "fixed_bones": fixed,
           "trigger_group": vm.get("trigger_group", "trigger"), "barrel_mesh": vm.get("barrel_mesh", "barrel"),
           "materials": {k: f"mtl_{name}_{v}" for k, v in vm["materials"].items()},
           "slot_names": mesh_slots(ref, "view"),
           # v_CharmAnchor: the empty skin-charm hook on prefab-exported rigs (Prototype 17, M4); no material
           "skip_meshes": list(vm.get("skip_meshes", [])) + ["v_CharmAnchor"]}
    blender_convert(blender, cfg, f"{name}_viewmodel")
    view_report = json.loads((xdir / f"{vm['xmodel']}.json").read_text())

    rust_report = None
    if ra:
        # RAISESOUND2: DoEffect events -> the effect prefab's sound (effect_sounds.json); hand-written mappings win
        _efs = ref / "effect_sounds.json"
        if _efs.exists():
            _em = {}
            for _ev, _v in json.loads(_efs.read_text(encoding="utf-8")).items():
                _sd = sorted((_v.get("sounds") or {}).items(), key=lambda kv: ("3p" in kv[0].lower(), kv[0]))
                _st = next((st[0] for _n, st in _sd if st), None)
                if _st:
                    _em[_ev] = _st
            ra["event_sounds"] = {**_em, **(ra.get("event_sounds") or {})}
            if _em:
                print(f"   effect sounds (DoEffect -> effect prefab): " + ", ".join(f"{k} -> {v}" for k, v in sorted(_em.items())))
        rust_report = build_rust_viewmodel(w, ra, ref, bo3, xdir, blender, stage)

    wm = w.get("worldmodel")
    wout = None
    if wm:
        print(f"[{name}] world model -> xmodel_bin (Blender)")
        wref = xbin.read_xmodel(bo3 / wm["align_to"]["model"])
        _, wbmn, wbmx = material_stats(wref, wm["align_to"]["barrel_material"])
        # melee (Rust OBJ, origin = the grip): put the origin on the stock gun's grip, where the hand holds it
        wgrip = material_stats(wref, wm["align_to"].get("grip_material", "mtl_wpn_t7_smg_ap9_grip"))[0] \
            if wm.get("grip_at_origin") else None
        scale = float(wm.get("scale", 0.9))
        wout = xdir / f"{wm['xmodel']}.xmodel_bin"
        wobjs = [str(o) for pat in wm.get("objs", []) for o in sorted(ref.glob(f"meshes/**/{pat} @*.obj"))]
        if wm.get("objs") and len(wobjs) != len(wm["objs"]):
            raise SystemExit(f"{name}: world OBJs {wm['objs']} matched {wobjs}")
        wcfg = {"fbx": str(ref / wm["fbx"]) if wm.get("fbx") else "", "objs": wobjs, "obj_rotate": wm.get("obj_rotate"),
                "auto_orient": not wobjs,
                "out": str(wout), "report": str(xdir / f"{wm['xmodel']}.json"),
                # OBJ meshes are in metres (39.37 in), the Rust FBXs in Blender units of 1/100 of that
                "units_per_blender_unit": (39.3701 if wobjs else vm.get("units_per_blender_unit", 3937.0)) * scale,
                "align": ({"grip": list(wgrip), "bore_z": wgrip[2]} if wm.get("grip_at_origin") else
                          {"hand": list(TP_CFG.get("hand_offset", [0.0, 0.0, 0.0]))} if world_in_hand(w, ref) else
                          {"muzzle_x": view_report["bones"]["tag_flash"][0] * scale, "bore_z": (wbmn[2] + wbmx[2]) / 2}),
                "mesh_include": wm.get("mesh_include", ".*"), "bone_groups": {}, "fixed_bones": {},
                "barrel_mesh": wm.get("barrel_mesh", "barrel"), "forward": wm.get("forward"),
                "materials": {k: f"mtl_{name}_{v}" for k, v in wm["materials"].items()},
                "slot_names": {**mesh_slots(ref, "world"), **wm.get("slot_names", {})}}
        blender_convert(blender, wcfg, f"{name}_worldmodel")

    snd_fields = {}
    if w.get("sounds"):
        print(f"[{name}] sounds")
        snd_fields = build_sounds(w, ref, bo3, stage, mod_name, rust_report)

    print(f"[{name}] GDT")
    base = w["base"]
    wgdt = parse_gdt(bo3 / base["weapon_gdt"])
    mgdt = parse_gdt(bo3 / base["model_gdt"])
    mod_rel = f"mods\\{mod_name}"
    out_entries = []
    # xmodel
    view_file = f"{vm['xmodel']}.xmodel_bin" if ra else xout.name
    view_over = {"filename": gdt_path(f"..\\{mod_rel}\\model_export\\{name}\\{view_file}")}
    if ra:
        view_over["type"] = "animated"  # skinned (Rust arms use up to 4 weights); "rigid" drops them
    xm = clone(mgdt, base["model_entry"], view_over, "xmodel")
    out_entries.append((vm["xmodel"], "xmodel.gdf", xm))
    anim_fields = {}
    if ra:
        out_entries += rust_anim_gdt_entries(w, bo3, mgdt, mod_rel, rust_report, stage)
        # every stock anim field (vm_ap9_*) -> our default anim, then the explicit mapping. Stock *additive* anims
        # (walk/jump/fall/land: tag_view + tag_torso bob only) are kept: they work with any rig, while an absolute
        # anim in an additive slot gets its whole pose added twice (the gun twisted sideways when moving).
        stock = wgdt[base["weapon_entry"]]["fields"]
        agdt = parse_gdt(bo3 / "xanim_export" / "t7_xanim_viewmodel.gdt")
        additive = {n for n, e in agdt.items() if e["fields"].get("type") == "additive"}
        default = f"vm_{name}_{ra.get('default_anim', 'idle')}"
        anim_fields = {k: default for k, v in stock.items() if v.lower().startswith("vm_") and v not in additive}
        anim_fields.update({k: f"vm_{name}_{v}" for k, v in ra["gdt_anims"].items()})
        # Sprint slots filled with the idle clip play it in the stock sprint times (loop 0.575 s), i.e. the Rust
        # idle sped up 3-10x: the Semi-Auto Pistol visibly twitched in the hand while running (Ryan, 2026-11-12).
        # Play it at its own speed instead.
        # (the report keys anims by their full xanim name, vm_<gun>_<anim>; the first version of this looked up
        # "idle" and never matched, so the 12:45 build still had 0.575 s)
        idle_len = ((rust_report or {}).get("anims", {}).get(default) or {}).get("length")
        if idle_len and "sprintLoopAnim" not in ra["gdt_anims"] and anim_fields.get("sprintLoopAnim") == default:
            anim_fields["sprintLoopTime"] = f"{idle_len:.3f}"
        # SPRINTLOWER: Rust's ViewmodelLower as baked sprint anims (rust_viewmodel), at their own lengths
        sl = (rust_report or {}).get("sprint_lower")
        if sl and idle_len:
            for slot, an_ in (("sprintInAnim", "sprint_in"), ("sprintLoopAnim", "sprint_loop"), ("sprintOutAnim", "sprint_out")):
                anim_fields[slot] = f"vm_{name}_{an_}"
            anim_fields.update({"sprintInTime": f"{sl['in_out']:.3f}", "sprintOutTime": f"{sl['in_out']:.3f}",
                                "sprintLoopTime": f"{sl.get('loop_len', idle_len):.3f}"})  # RUNBOB: the bob-periodic loop
        # Quick raise/drop (weapon switches) fell back to the idle clip, so a gun popped into view with no draw
        # (Semi-Auto Pistol, Ryan 2026-11-12). Use the gun's own raise/drop anims there too.
        # ADSRECHAMBER: no ADS cycle clip -> the rechamber anim in ADS too (L96 had none: no bolt cycle when aiming)
        for quick, full in (("quickRaiseAnim", "raiseAnim"), ("quickDropAnim", "dropAnim"), ("adsRechamberAnim", "rechamberAnim")):
            if quick not in ra["gdt_anims"] and full in ra["gdt_anims"]:
                anim_fields[quick] = f"vm_{name}_{ra['gdt_anims'][full]}"
        if f"vm_{name}_drop_instant" in ((rust_report or {}).get("anims") or {}):  # DROPFAST: instant, out of view
            for k_ in ("dropAnim", "quickDropAnim", "emptyDropAnim"):
                anim_fields[k_] = f"vm_{name}_drop_instant"
        kept = sorted(k for k, v in stock.items() if v in additive)
        print(f"   kept stock additive anims for: {', '.join(kept)}")
    if wout:
        # WORLDLOD28: one LOD. The cloned AP9 entry auto-generated medium/low/lowest LODs by decimating our mesh (the
        # 13 % one of the build-46 MP5 had a degenerate triangle: linker "DROPPED VERTS", exit 1000) and drew the
        # AP9's own lod4 mesh (autogenLod4-7 from lod4File) at the farthest distances instead of the Rust gun.
        wxm = clone(mgdt, wm["model_entry"], {"filename": gdt_path(f"..\\{mod_rel}\\model_export\\{name}\\{wout.name}"),
                                              "mediumLod": "", "lowLod": "", "lowestLod": "", "lod4File": "",
                                              "autogenLod4": "0", "autogenLod5": "0", "autogenLod6": "0", "autogenLod7": "0"},
                    "world xmodel")
        out_entries.append((wm["xmodel"], "xmodel.gdf", wxm))
    # flying projectile model (arrow/nail) from reference/rust/_projectiles: projectile.mesh in the weapon JSON
    pmesh = (w.get("projectile") or {}).get("mesh")
    if pmesh:
        import projectile_models
        rr = REPO / "reference" / "rust"
        objs = sorted((rr / pmesh["from"] / "meshes").glob(f"{pmesh['obj']} @*.obj"))
        if not objs:
            raise SystemExit(f"{name}: no {pmesh['obj']} mesh in reference/rust/{pmesh['from']}/meshes; run extract_rust.py --projectiles")
        pkey = "projectile"
        tex.update(convert_textures({"name": name, "textures": {pkey: pmesh["texture"]},
                                     "texture_tuning": w.get("texture_tuning", {})},
                                    rr / pmesh.get("texture_dir", pmesh["from"]), stage / "images" / name))
        pout = stage / "model_export" / name / f"{w['projectile']['model']}.xmodel_bin"
        pm = projectile_models.obj_to_xmodel(objs[0], pout, f"mtl_{name}_{pkey}", float(pmesh.get("scale", 1.0)))
        proj_tip = max(v["offset"][0] for v in pm["verts"])  # in, origin -> tip (+X), P_TIP
        pf = gdt_path(f"..\\{mod_rel}\\model_export\\{name}\\{pout.name}")
        out_entries.append((w["projectile"]["model"], "xmodel.gdf",
                            clone(mgdt, base["model_entry"], {"filename": pf, "type": "rigid"}, "projectile xmodel")))
        # only the script uses it (SetModel), so the zone must name it or it isn't in the fastfile (invisible arrow)
        ATT_ZONE.append(f"xmodel,{w['projectile']['model']}")
    # images + materials
    map_field = {"c": "colorMap", "n": "normalMap", "g": "cosinePowerMap", "s": "specColorMap", "o": "occMap"}
    for key, maps in tex.items():
        mat_over = {f: "" for f in map_field.values()}
        mat_over["specColorTint"] = "1 1 1 1"  # TEXRULE: the spec maps are physical F0; no AP9 0.76 tint
        for letter, path in maps.items():
            img_name = f"i_{name}_{key}_{letter}"
            rel = Path(path).relative_to(stage)
            # full-size mips: the cloned AP9 entries carry mipBase 1/4 (fine for 4K stock maps, but it cut Rust's
            # 1-2K maps to 256-512 px in game, Ryan's "low res" textures)
            img = clone(mgdt, base["image_entries"][letter], {"baseImage": gdt_path(f"{mod_rel}\\{str(rel).replace('/', chr(92))}"),
                                                              "mipBase": "1"}, "image")
            out_entries.append((img_name, "image.gdf", img))
            mat_over[map_field[letter]] = img_name
        out_entries.append((f"mtl_{name}_{key}", "material.gdf", clone(mgdt, base["material_entry"], mat_over, "material")))
    # attachment + weapon
    au_none = clone(wgdt, base["attachment_entry"], {}, "attachment")
    out_entries.append((f"au_{name}_none", "attachmentunique.gdf", au_none))
    fields = dict(w["fields"])
    fields.update(NO_SWAY_FIELDS)  # every gun: no BO3 look/idle sway on top of Rust's anims
    fields.update(NO_BOB_FIELDS)  # NO_BOB: nor BO3's movement bob (stock additive walk/jump anims, ADS bob)
    # HEADSHOTS28: location multipliers are applied by the script (_bo3_rust_attach.gsc actor_damage, BO3 or Rust
    # table by dvar), so the engine's own locHead/locHelmet stay 1 (they'd stack)
    fields.update({"locHead": "1", "locHelmet": "1"})
    # NODOF28: BO3's ADS depth of field (the AP9's adsDofStart 1.9 / adsDofEnd 4 in) blurs the gun nearer than 4 in
    # while aiming; Rust has none. The M249's back sits 2.2 in from the eye at full ADS (nearest of all the guns but
    # the AK) and Ryan saw it missing in ADS until it popped in: no viewmodel DOF for any gun
    fields.update({"adsDofStart": "0", "adsDofEnd": "0"})
    if (rust_report or {}).get("ads_focal"):  # camera zoom: BO3's ADS camera zooms the gun like Rust's
        fields.update({f"adsZoom{i}_focalLength": f"{rust_report['ads_focal']:.2f}" for i in (1, 2, 3)})
    fields.update(anim_fields)
    if f"vm_{name}_walk" in ((rust_report or {}).get("anims") or {}):  # RUNBOB: Rust's walk bob in BO3's walk slot
        fields["walkAnim"] = f"vm_{name}_walk"
    if wout:
        fields["worldModel"] = wm["xmodel"]
    _pat = third_person_anim(name)
    if _pat:
        fields["playerAnimType"] = _pat  # THIRDP36
    fields.update(snd_fields)
    # RELOADADD: the ammo goes in when the reload completes (Rust), one server frame before the reload state ends
    _stock = wgdt[base["weapon_entry"]]["fields"]
    _ra = []
    for _tf, _af in (("reloadTime", "reloadAddTime"), ("reloadEmptyTime", "reloadEmptyAddTime"),
                     ("reloadQuickTime", "reloadQuickAddTime"), ("reloadQuickEmptyTime", "reloadQuickEmptyAddTime")):
        try:
            _t = float(fields.get(_tf, _stock.get(_tf)) or 0.0)
        except ValueError:
            continue
        if _t > 0.05:
            fields[_af] = f"{_t - 0.05:.3f}".rstrip("0").rstrip(".")
            _ra.append(f"{_tf[6:-4] or 'normal'} {_t:g}->{fields[_af]}")
    fields["reloadStartAddTime"] = "0"
    # LASTSHOT: a dedicated last-shot anim (ruststate_anims) sets lastFireTime to its length, so it ends on the empty idle
    _ls = (ra or {}).get("gdt_anims", {}).get("lastShotAnim") or ""
    _lr = ((rust_report or {}).get("ruststate") or {}).get(f"vm_{name}_{_ls}") if _ls.endswith("_last") else None
    if _lr and _lr.get("length"):
        import math as _m
        _lft = max(float(fields.get("fireTime") or 0.0), _m.ceil(float(_lr["length"]) / 0.05 - 1e-6) * 0.05)
        print(f"   LASTSHOT: lastFireTime {fields.get('lastFireTime')} -> {_lft:.2f} (last-shot anim {float(_lr['length']):.3f} s)")
        fields["lastFireTime"] = f"{_lft:.2f}"
    print(f"   RELOADADD: ammo at the end of the reload ({'per shell, ' if str(fields.get('segmentedReload', _stock.get('segmentedReload'))) == '1' else ''}"
          f"time -> add): {', '.join(_ra)}")
    # NOADS: Rust's held entity says whether the gun can aim at all (Minigun hasADS 0: hip fire only)
    _ent = (((ATT_CFG.get("_weapons_json") or {}).get(w.get("rust_weapon")) or {}).get("entity") or {})
    if any(str(c.get("hasADS")) == "0" for c in (_ent.get("components") or []) if isinstance(c, dict)):
        fields["aimDownSight"] = "0"
        print("   no ADS: Rust hasADS 0 -> aimDownSight 0")
    if f"vm_{name}_drop_instant" in ((rust_report or {}).get("anims") or {}):
        # DROPFAST: the old gun vanishes in one server frame; quickRaise = Rust's deploy at its real speed
        fields.update({"dropTime": "0.05", "quickDropTime": "0.05", "emptyDropTime": "0.05"})
        if fields.get("raiseTime"):
            fields["quickRaiseTime"] = fields["raiseTime"]
    # ADSCYCLE2: Rust leaves ADS for a cycle whose clip carries IronsightsOff (L96, Bolt): no rechamber in ADS
    _rcn = ((ra or {}).get("gdt_anims") or {}).get("rechamberAnim")
    _rcs = next((a_ for a_ in (ra or {}).get("anims", []) if a_.get("name") == _rcn and a_.get("clip")), None)
    if _rcs:
        _rref = REPO / "reference" / "rust" / w.get("rust_weapon", "")
        _hits = sorted((_rref / ra.get("clips_dir", "anims")).glob(f"{_rcs['clip']} @*.json"))
        _evs = json.loads(_hits[0].read_text(encoding="utf-8")).get("m_Events", []) if _hits else []
        _off = [round(float(e_["time"]), 3) for e_ in _evs if "ironsightsoff" in ((e_.get("data") or "") + e_.get("functionName", "")).lower()]
        _on = [round(float(e_["time"]), 3) for e_ in _evs if "ironsightson" in ((e_.get("data") or "") + e_.get("functionName", "")).lower()]
        if _off:
            fields["rechamberWhileAds"] = "0"
            print(f"   ADSCYCLE2: Rust cycle clip {_rcs['clip']} has IronsightsOff at {_off} s, IronsightsOn at {_on} s -> "
                  f"rechamberWhileAds 0 (leaves ADS for the cycle)")
    _ns = native_spin(w, REPO / "reference" / "rust" / w.get("rust_weapon", ""))
    if _ns:
        # SPINUP4: BO3's native minigun spin, spun by aiming (Rust's SpinUpWeapon reads the aim button).
        # AIMSPIN27: Rust's spun-up Minigun stays in its hip pose with no zoom (Ryan's Rust video 2026-11-25 13-54-46:
        # hip 0-4 s and firing 6-9 s, same pose, same view), so ADS = hip pose at the nearest-to-no-zoom focal (SPINUP4);
        # AIMSPIN26's IronSights pose swung the grip bar over the screen. Aiming or firing spins it (BO3 Minigun)
        fields.update({"fireType": "Minigun", "spinMinigunOnADS": "1", "spinUpTime": f"{_ns['spin_up']:g}",
                       "spinDownTime": f"{_ns['spin_down']:g}", "spinRate": f"{_ns['rate']:.1f}", "aimDownSight": "1",
                       "adsZoom1_focalLength": "15", "adsZoom2_focalLength": "15", "adsZoom3_focalLength": "15",
                       "adsDofStart": "0", "adsDofEnd": "0"})
        _stock4 = wgdt[base["weapon_entry"]]["fields"]
        _hv = lambda k: fields.get(k, _stock4.get(k))  # noqa: E731
        if _hv("hipSpreadStandMin") is not None:
            fields["adsSpread"] = _hv("hipSpreadStandMin")
        if _hv("moveSpeedScale") is not None:
            fields["adsMoveSpeedScale"] = _hv("moveSpeedScale")
        _cp = []
        for k in sorted(set(_stock4) | set(fields)):
            if k.startswith("hip") and ("Kick" in k or "Idle" in k) and ("ads" + k[3:]) in _stock4 and _hv(k) is not None:
                fields["ads" + k[3:]] = _hv(k)
                _cp.append(k[3:])
        print(f"   SPINUP4: native minigun: spinUpTime {_ns['spin_up']:g}, spinDownTime {_ns['spin_down']:g}, spinRate "
              f"{_ns['rate']:.1f} deg/frame (Rust {_ns['deg_s']:.0f} deg/s, bone {_ns['bone']}), AIMSPIN27: ADS = hip pose, no zoom, "
              f"ADS spread/move/kick from hip ({len(_cp)} fields)")
    gdf = wgdt[base["weapon_entry"]]["type"]
    proj = w.get("projectile")
    if proj:  # Rust projectile flight (_bo3_rust_projectile.gsc)
        fields.update(projectile_gdt_fields(proj))
        gdf = "projectileweapon.gdf"
        _ex = proj.get("explode") or {}
        if _ex.get("rust_fx") and os.environ.get("BO3_RUST_STOCK_EXPLOSION_FX", "") in ("", "0"):
            # EXPLOSIONFX: Rust's own explosion, generated from its prefab, as an alternative the script plays only
            # with the dvar bo3_rust_rustfx 1 (P_RUST_FX; build 24 drew it as a small black cloud). explode.fx (a
            # stock effect) is the default. BO3_RUST_STOCK_EXPLOSION_FX=1 skips generating it.
            proj["rust_fx_name"], _fz = write_explosion_fx(bo3, stage, mod_name, name, _ex["rust_fx"])
            ATT_ZONE.extend(z for z in _fz if z not in ATT_ZONE)
            ATT_ZONE.append(f"fx,{proj['rust_fx_name']}")
        if (proj.get("explode") or {}).get("fx"):  # explosion fx PlayFX'd by the script: must be in the zone
            ATT_ZONE.append(f"fx,{proj['explode']['fx']}")
        if proj.get("trail"):  # TRAILFX26: Rust's TrailRenderer as a mod-local geometry trail
            proj["trail_fx"] = write_trail_efx(bo3, stage, name, proj["trail"])
        if proj.get("trail_fx"):  # trail fx PlayFXOnTag'd on the flying model (P_TRAIL_FX)
            ATT_ZONE.append(f"fx,{proj['trail_fx']}")
    if gdf == "projectileweapon.gdf" and str(fields.get("boltAction")) == "1":
        # PUMPCYCLE26: BO3 doesn't rechamber a projectileweapon: the Pump (Rust bullets) fired every fireTime (0.25 s:
        # log shots 427447, 427696, 427946, 428245, 428495 ms) with no pump. Rust's attack state is one clip (shot +
        # pump) and the next shot waits repeatDelay, so: no bolt action, fireTime = Rust repeatDelay, and the fire
        # anims are the whole attack clips (the LASTSHOT anims: shot + pump, exit + fade into idle)
        _rd = float(json.loads((ref / "weapon_data.json").read_text())["summary"]["repeatDelay_s"])
        _ga = (w.get("rust_anims") or {}).get("gdt_anims") or {}
        for _fs, _ls in (("fireAnim", "lastShotAnim"), ("adsFireAnim", "adsLastShotAnim")):
            if fields.get(_ls):
                fields[_fs] = fields[_ls]
            if _ga.get(_ls):
                _ga[_fs] = _ga[_ls]
        print(f"   PUMPCYCLE26: projectileweapon with boltAction: boltAction 0, fireTime {fields.get('fireTime')} + "
              f"rechamberTime {fields.get('rechamberTime')} -> Rust repeatDelay {_rd:g} s, fireAnim {fields.get('fireAnim')}, "
              f"adsFireAnim {fields.get('adsFireAnim')}")
        fields.update({"boltAction": "0", "fireTime": f"{_rd:g}"})
    mel = w.get("melee")
    if mel:  # Rust melee (_bo3_rust_melee.gsc): the engine fires a tag_origin projectile the script deletes
        fields.update(projectile_gdt_fields({}))
        fields.update(MELEE_GDT_FIELDS)
        gdf = "projectileweapon.gdf"
    wf = clone(wgdt, base["weapon_entry"], fields, "weapon")
    out_entries.append((w["asset"], gdf, wf))
    dc = (ra or {}).get("draw_copy")
    if dc and w["asset"].endswith("_zm"):  # DRAW_COPY: Rust's whole draw with Rust's fire delay (_bo3_rust_draw.gsc)
        tail = f"vm_{name}_{dc['idle']}"
        dname = w["asset"][:-3] + "_draw_zm"
        dfields = dict(fields, idleAnim=tail, emptyIdleAnim=tail)
        if dc.get("raise"):  # DRAW_RAISE: only the copy's raise is Rust's deploy up to deployDelay (Rust's speed)
            dfields.update({f: f"vm_{name}_{dc['raise']}" for f in ("raiseAnim", "firstRaiseAnim", "emptyRaiseAnim", "quickRaiseAnim")})
        out_entries.append((dname, gdf, clone(wgdt, base["weapon_entry"], dfields, "weapon")))
        ATT_ZONE.append(f"weapon,{dname}")
        print(f"   draw copy {dname}: raise {fields.get('raiseTime')} s, then idle {tail}")
    import attachment_models  # Rust mod meshes on the gun's mount points
    w = dict(w, attachment_models=attachment_models.build(
        ATT_CFG, dict(w, _projection_k=(rust_report or {}).get("projection_k")), stage, mod_name, xdir, mgdt, clone, gdt_path))
    # sight/scope mods aim through their own sight: their ADS anims (vm_<gun>_<anim>_<mod>) replace the gun's on the
    # attachmentunique
    ra_ = w.get("rust_anims") or {}
    ads_names = {a["name"] for a in ra_.get("anims", []) if a.get("type") == "ads_blend" or a.get("ads") or a.get("blend_ads")}
    for mid in (rust_report or {}).get("optics", []):
        _built = ((rust_report or {}).get("anims") or {})
        # PUMPCYCLE26: anims made after the anim list (LASTSHOT *_last, now also the Pump's fire anims) have per-sight
        # copies too: use any that was built
        of = {k: f"vm_{w['name']}_{v}_{mid}" for k, v in ra_.get("gdt_anims", {}).items()
              if v in ads_names or f"vm_{w['name']}_{v}_{mid}" in _built}
        w["attachment_models"].setdefault(mid, {}).update(of)
        print(f"   {mid}: own ADS anims for {', '.join(sorted(of))}")
    w = dict(w, attachment_sounds=attachments.silenced_sounds(
        ATT_CFG, w, stage, mod_name, lambda rows: write_aliases(bo3, stage, mod_name, rows)))
    for ename, egdf, ef in attachments.au_entries(ATT_CFG, w, au_none, wf):  # Rust weapon attachments
        out_entries.append((ename, gdf if egdf == "_weapon_" else egdf, ef))
        if egdf == "_weapon_":
            ATT_ZONE.append(f"weapon,{ename}")
        else:
            ATT_ZONE.append(f"attachmentunique,{ename}")
    gdir = stage / "source_data"
    gdir.mkdir(parents=True, exist_ok=True)
    (gdir / f"{name}.gdt").write_text(gdt_text(out_entries), encoding="latin-1", newline="")
    print(f"   {len(out_entries)} entries -> source_data/{name}.gdt")
    data = json.loads((ref / "weapon_data.json").read_text())
    return {"name": name, "zm": w.get("zm", {}), "recoil": recoil_values(data["recoil"]),
            "recoil_new": recoil_values(data.get("recoil_new_override") or data["recoil"]),
            "recoil_pattern": recoil_pattern(data["recoil"]),
            "projectile": (projectile_values(proj, wf, data) + [proj.get("trail_fx", ""),
                                                                 round(proj_tip, 3) if pmesh else 0.0,
                                                                 proj.get("rust_fx_name", "")]) if proj else None,
            "melee": melee_values(w, data, rust_report) if mel else None,
            # SEMIFIRE27: Rust's repeatDelay for a non-automatic gun (BaseProjectile needs a new press after it)
            "semi": (None if (data.get("summary") or {}).get("automatic", True) or mel
                     else (float((data.get("summary") or {}).get("repeatDelay_s") or 0.0) or None)),
            # MUZZLE26: the first-person muzzle in view space (hip, ADS) for drawn projectiles and shot lines
            "muzzle": view_muzzle(stage / "model_export" / name, name,
                                  json.loads((REPO / "mod" / "rust_projection.json").read_text())),
            # SPINUP2: Rust SpinUpWeapon (Minigun): [spinUpTime, timeBetweenSpinToggle] for _bo3_rust_spinup.gsc
            "spinup": None if native_spin(w, REPO / "reference" / "rust" / w.get("rust_weapon", "")) else  # SPINUP4
            next(([float(c["spinUpTime"]), float(c.get("timeBetweenSpinToggle") or 0.0)]
                  for c in (_ent.get("components") or []) if isinstance(c, dict) and c.get("spinUpTime") is not None), None)}


def rust_controller_anims(ra: dict, ref: Path, clips: dict, w: dict) -> list:
    """CONTROLLER + CHAIN: Rust's Animator (reference/rust/<gun>/animator.json). From the default state, follow the
    transitions to the deploy clip the raise plays (at a branch: the target playing that clip, else the first),
    then the deploy state's exit-time transition into idle. Each state on the way is a stage (clip, speed, exit,
    crossfade); the raise anim becomes a "crossfade" anim of them. Loads clips the json doesn't name (pre_deploy)."""
    ap = ref / "animator.json"
    if not ap.exists():
        return ra["anims"]
    an = json.loads(ap.read_text(encoding="utf-8"))
    sm = an["state_machines"][0]
    st = {s_["name"]: s_ for s_ in sm["states"]}
    base = lambda k: k.split(" @")[0]
    idle_key = next((a["clip"] for a in ra["anims"] if a.get("name") == "idle" and a.get("clip")), "idle")
    raise_name = (ra.get("gdt_anims") or {}).get("raiseAnim") or "raise"
    raise_a = next((a for a in ra["anims"] if a.get("name") == raise_name), None)
    want = base(raise_a["clip"]) if raise_a and raise_a.get("clip") else None

    def sclip(s_):
        return next((b["clip"] for bt in s_.get("blend_trees", []) for b in bt if isinstance(b.get("clip"), str)), None)

    def is_idle(name):
        s_ = st.get(name) or {}
        return any(b.get("clip") == base(idle_key) for bt in s_.get("blend_trees", []) for b in bt)

    def ckey(c):
        k = next((k for k in clips if base(k) == c), None)
        if k is None:
            hits = sorted((ref / ra["clips_dir"]).glob(f"{c} @*.json")) or sorted((ref / ra["clips_dir"]).glob(f"{c}.json"))
            if not hits:
                return None
            k = hits[0].stem
            clips[k] = str(hits[0])
        return k

    def clen(k, spd):
        import unity_anim as U
        mc = U.load_clip(clips[k])["m_MuscleClip"]
        return (float(mc["m_StopTime"]) - float(mc["m_StartTime"])) / spd

    stages, cur, seen = [], st.get(sm.get("default_state")), set()
    while cur and cur["name"] not in seen and len(stages) < 6:
        seen.add(cur["name"])
        trs = cur.get("transitions", [])
        c = sclip(cur)
        out_t = next((t for t in trs if is_idle(t["to"]) and t.get("has_exit_time") and not t.get("conditions")), None)
        if c and out_t:
            stages.append((cur, c, out_t)); break
        nxt = [t for t in trs if t["to"] in st and not is_idle(t["to"]) and t["to"] != cur["name"]]
        pick = next((t for t in nxt if sclip(st[t["to"]]) == want), None) or (nxt[0] if nxt else None)
        if not pick:
            break
        if c:
            stages.append((cur, c, pick))
        cur = st[pick["to"]]
    if not stages or not is_idle(stages[-1][2]["to"]) or (want and stages[-1][1] != want):
        return ra["anims"]
    chain = []
    for s_, c, t in stages:
        k = ckey(c)
        if not k:
            return ra["anims"]
        spd = float(s_.get("speed") or 1.0)
        fade = float(t["duration"]) if t.get("fixed_duration") else float(t["duration"]) * clen(k, spd)
        chain.append({"clip": k, "speed": spd, "exit": float(t["exit_time"]), "fade": fade})
    dkey = chain[-1]["clip"]
    cf = {"speed": chain[-1]["speed"], "exit": chain[-1]["exit"], "fade": chain[-1]["fade"], "to": idle_key}
    if len(chain) > 1:
        cf["pre"] = chain[:-1]
    out = []
    for a in ra["anims"]:
        a = dict(a)
        if (a.get("clip") == dkey or a is raise_a or a.get("name") == raise_name) and not a.get("sequence") \
                and a.get("type") != "pose_raise":
            a["clip"] = dkey
            a["crossfade"] = dict(cf, t1=a.pop("end", None))
            a.pop("start", None)
        out.append(a)
    return out


# RUSTSTATE: every BO3 slot clip baked as Rust's Animator shows it (state speed, exit time, crossfade into the
# pose of the state BO3's next slot stands for). (slot, GDT time field)
RUSTSTATE_HIP = (("fireAnim", "fireTime"), ("lastShotAnim", "lastFireTime"), ("rechamberAnim", "rechamberTime"))
RUSTSTATE_ADS = (("adsFireAnim", "fireTime"), ("adsLastShotAnim", "lastFireTime"), ("adsRechamberAnim", "rechamberTime"))


def ruststate_anims(anims: list, ra: dict, ref: Path, clips: dict, w: dict) -> list:
    """RUSTSTATE: add "rust_state" {speed, exit, fade, to, from, in_fade, gdt_time} to each slot anim (see
    rust_viewmodel.py). to/from: "idle" or a clip key (Rust's Reload Idle clip)."""
    ap = ref / "animator.json"
    if not ap.exists():
        print("   RUSTSTATE: no animator.json, slot clips stay plain")
        return anims
    import unity_anim as U
    sm = json.loads(ap.read_text(encoding="utf-8"))["state_machines"][0]
    states = sm["states"]
    st = {s_["name"]: s_ for s_ in states}
    base = lambda k: k.split(" @")[0]  # noqa: E731
    idle_key = next((a["clip"] for a in anims if a.get("name") == "idle" and a.get("clip")), "idle")

    def sclips(s_):
        return [b["clip"] for bt in s_.get("blend_trees", []) for b in bt if isinstance(b.get("clip"), str)]

    def is_idle(name):
        return base(idle_key) in sclips(st.get(name) or {})

    def state_of(c, ads=False):
        s_ = next((s_ for s_ in states if base(c) in sclips(s_)), None) or st.get(base(c))
        if not s_ and ads:  # an ADS clip no state plays: its hip state (Rocket attack_ADS -> attack)
            import re as _re
            h_ = _re.sub(r"[_-]?ads$", "", base(c), flags=_re.I)
            s_ = next((s_ for s_ in states if h_ in sclips(s_)), None) or st.get(h_)
        return s_

    def ckey(c):
        k = next((k for k in clips if base(k) == c), None)
        if k is None:
            hits = sorted((ref / ra["clips_dir"]).glob(f"{c} @*.json")) or sorted((ref / ra["clips_dir"]).glob(f"{c}.json"))
            if not hits:
                return None
            k = hits[0].stem
            clips[k] = str(hits[0])
        return k

    def slen(s_):  # the state's real length (its clip at its speed)
        k = ckey(sclips(s_)[0]) if sclips(s_) else None
        if not k:
            return 0.0
        mc = U.load_clip(clips[k])["m_MuscleClip"]
        return (float(mc["m_StopTime"]) - float(mc["m_StartTime"])) / float(s_.get("speed") or 1.0)

    def dur(t, src):
        return float(t["duration"]) if t.get("fixed_duration") else float(t["duration"]) * slen(src)

    def out_t(s_, to_loop=None):
        trs = [t for t in s_.get("transitions", []) if t.get("has_exit_time")]
        if to_loop:
            return next((t for t in trs if t["to"] == to_loop), None)
        return next((t for t in trs if is_idle(t["to"]) and not t.get("conditions")), None) or \
            next((t for t in trs if is_idle(t["to"])), None)

    def in_fade(s_, frm):
        t = next((t for t in (st.get(frm) or {}).get("transitions", []) if t["to"] == s_["name"]), None)
        if t:
            return dur(t, st[frm])
        t = next((t for t in sm.get("any_state_transitions", []) if t["to"] == s_["name"]), None)
        return float(t["duration"]) if t and t.get("fixed_duration") else 0.0

    F = w.get("fields", {})
    ga = ra.get("gdt_anims") or {}
    by_name = {a.get("name"): i for i, a in enumerate(anims)}
    out = [dict(a) for a in anims]
    for a in out:  # a split clip's first part ends ON the split frame (Pump fire -> rechamber)
        if a.get("end") is not None and any(b.get("clip") == a.get("clip") and b.get("start") == a.get("end") for b in out):
            a["end_inclusive"] = True
    idle_state = next((s_["name"] for s_ in states if is_idle(s_["name"])), None)
    plan = [(sl, tf, "idle", "idle") for sl, tf in RUSTSTATE_HIP + RUSTSTATE_ADS]  # from idle when Rust has a transition
    loop_state = loop_key = None
    if str(F.get("segmentedReload")) == "1" and ga.get("reloadStartAnim"):
        sa = out[by_name[ga["reloadStartAnim"]]] if ga["reloadStartAnim"] in by_name else None
        ss = state_of(sa["clip"]) if sa and sa.get("clip") else None
        t = next((t for t in (ss or {}).get("transitions", []) if t.get("has_exit_time") and not is_idle(t["to"])), None)
        if t and sclips(st.get(t["to"]) or {}):
            loop_state, loop_key = t["to"], ckey(sclips(st[t["to"]])[0])
        if loop_key:
            plan += [("reloadStartAnim", "reloadStartTime", "loop", None), ("reloadAnim", "reloadTime", "loop", "loop"),
                     ("reloadEmptyAnim", "reloadEmptyTime", "loop", "loop"), ("reloadEndAnim", "reloadEndTime", "idle", "loop")]
        else:
            print("   RUSTSTATE: segmented reload but no Reload Idle state after the start state; reloads stay plain")
    else:
        plan += [("reloadAnim", "reloadTime", "idle", None), ("reloadEmptyAnim", "reloadEmptyTime", "idle", None)]
    done = set()
    for slot, tf, to, frm in plan:
        an = ga.get(slot)
        if not an or an not in by_name or an in done:
            continue
        a = out[by_name[an]]
        if not a.get("clip") or a.get("type") or a.get("sequence") or a.get("crossfade") or a.get("reverse") \
                or a.get("end_inclusive"):  # FIREADS: ads_grip ADS anims fade into the ADS grip (rust_viewmodel)
            continue
        s_ = state_of(a["clip"], bool(a.get("ads")))
        if a.get("start"):  # the second part of a split clip continues the first: no entry fade
            frm = None
        if not s_:
            print(f"   RUSTSTATE {an}: no Animator state plays {base(a['clip'])}; plain clip")
            continue
        t = out_t(s_, loop_state if to == "loop" else None)
        rs = {"speed": float(s_.get("speed") or 1.0), "exit": float(t["exit_time"]) if t else None,
              "fade": dur(t, s_) if t else 0.0, "to": loop_key if to == "loop" else "idle",
              "from": (loop_key if frm == "loop" else "idle") if frm else None,
              "in_fade": in_fade(s_, loop_state if frm == "loop" else idle_state) if frm else 0.0,
              "gdt_time": float(F[tf]) if F.get(tf) else None, "state": s_["name"],
              # RUSTSTATE2: fire slots keep Rust's length (the next shot interrupts them); every other slot = slot time
              "fit": "rust" if slot in ("fireAnim", "lastShotAnim", "adsFireAnim", "adsLastShotAnim") else "slot",
              "to_state": t["to"] if t else None}
        if frm == "idle" and not rs["in_fade"]:
            rs["from"] = None
        a["rust_state"] = rs
        done.add(an)
        print(f"   RUSTSTATE {an}: state {s_['name']} x{rs['speed']:g}, exit {rs['exit']}, fade {rs['fade']:.3f} s -> "
              f"{rs['to_state']} ({rs['to']})" + (f", from {rs['from']} over {rs['in_fade']:.3f} s" if rs["from"] else ""))
    if str(F.get("boltAction")) == "1" and F.get("fireTime") and F.get("rechamberTime"):
        # RUSTSTATE2: fire + rechamber as one Rust timeline from the shot (cycle starts cycle_delay s after it)
        for fs, rsl in (("fireAnim", "rechamberAnim"), ("lastShotAnim", "rechamberAnim"),
                        ("adsFireAnim", "adsRechamberAnim"), ("adsLastShotAnim", "adsRechamberAnim")):
            fa = out[by_name[ga[fs]]] if ga.get(fs) in by_name else None
            rc_ = out[by_name[ga[rsl]]] if ga.get(rsl) in by_name else None
            if not (fa and rc_ and fa.get("rust_state") and rc_.get("rust_state")) or fa.get("rust_timeline") \
                    or rc_.get("start") or fa.get("end") is not None or base(fa["clip"]) == base(rc_["clip"]):
                continue
            a_, c_ = fa["rust_state"], rc_["rust_state"]
            tl = {"attack": {"clip": fa["clip"], "speed": a_["speed"], "exit": a_["exit"], "fade": a_["fade"]},
                  "cycle": {"clip": rc_["clip"], "speed": c_["speed"], "exit": c_["exit"], "fade": c_["fade"],
                            "in_fade": c_.get("in_fade") or 0.0},
                  "delay": float(ra.get("cycle_delay", 0.0)), "fire_time": float(F["fireTime"]),
                  "total": float(F["fireTime"]) + float(F["rechamberTime"])}
            fa["rust_timeline"] = dict(tl, part="fire")
            rc_["rust_timeline"] = dict(tl, part="rechamber")
            print(f"   RUSTSTATE2 {ga[fs]} + {ga[rsl]}: one timeline from the shot, cycle at +{tl['delay']:g} s, cut at "
                  f"{tl['fire_time']:g} s, ends on the rest pose at {tl['total']:g} s")
    if str(F.get("boltAction")) == "1":
        # BO3 plays the rechamber right after a bolt-action shot: a fire anim ends on the rechamber's first pose when
        # the rechamber doesn't blend in from idle itself (L96: Rust enters manualcycle from code, no transition)
        for fs, rsl in (("fireAnim", "rechamberAnim"), ("lastShotAnim", "rechamberAnim"),
                        ("adsFireAnim", "adsRechamberAnim"), ("adsLastShotAnim", "adsRechamberAnim")):
            fa = out[by_name[ga[fs]]] if ga.get(fs) in by_name else None
            rc_ = out[by_name[ga[rsl]]] if ga.get(rsl) in by_name else None
            if fa and rc_ and fa.get("rust_state") and rc_.get("clip") and not (rc_.get("rust_state") or {}).get("from")                     and fa["rust_state"]["to"] == "idle":
                fa["rust_state"].update(to=rc_["clip"], to_t=float(rc_.get("start") or 0.0), to_state="rechamber start")
                print(f"   RUSTSTATE {ga[fs]}: ends on the rechamber's first pose ({base(rc_['clip'])} at {fa['rust_state']['to_t']:g} s)")
    # LASTSHOT: BO3 plays no rechamber after the last round: a last shot sharing a fire anim that doesn't end on idle
    # gets its own anim, Rust's attack state (whole clip) with its exit + fade into idle
    for fs, ls in (("fireAnim", "lastShotAnim"), ("adsFireAnim", "adsLastShotAnim")):
        an = ga.get(ls)
        if not an or an not in by_name or ga.get(fs) != an:
            continue
        fa = out[by_name[an]]
        rs0 = fa.get("rust_state") or {}
        if not fa.get("clip") or fa.get("start"):
            continue
        s_ = state_of(fa["clip"], bool(fa.get("ads")))
        # the pose BO3 goes to after the last round: the empty idle; Rust's attack exits into its state (Crossbow:
        # idle_unloaded) or into idle
        ea = out[by_name[ga["emptyIdleAnim"]]] if ga.get("emptyIdleAnim") in by_name else None
        e_clip = ea.get("clip") if ea and ea.get("clip") and base(ea["clip"]) != base(idle_key) else None
        e_st = state_of(e_clip) if e_clip else None
        t_e = next((t for t in (s_ or {}).get("transitions", []) if t.get("has_exit_time") and e_st
                    and t["to"] == e_st["name"]), None)
        why = ("split clip" if fa.get("end") is not None else "fire+rechamber timeline" if fa.get("rust_timeline")
               else "ends on the rechamber" if rs0 and rs0.get("to") != "idle"
               else f"Rust exits into the empty idle ({e_st['name']})" if t_e else None)
        if not why:
            continue
        t = t_e or (out_t(s_) if s_ else None)
        if not t:
            print(f"   LASTSHOT {an}: no Rust state with an exit into idle; last shot stays the fire anim")
            continue
        nn = f"{an}_last"
        na = {k: v for k, v in fa.items() if k not in ("end", "start", "end_inclusive", "rust_timeline", "rust_state")}
        na["name"] = nn
        na["rust_state"] = {"speed": float(s_.get("speed") or 1.0), "exit": float(t["exit_time"]), "fade": dur(t, s_),
                            "to": ckey(e_clip) if t_e else "idle", "from": rs0.get("from"), "in_fade": rs0.get("in_fade") or 0.0,
                            "gdt_time": None, "state": s_["name"], "fit": "rust", "to_state": t["to"]}
        out.append(na)
        by_name[nn] = len(out) - 1
        ga[ls] = nn
        print(f"   LASTSHOT {ls}: {an} {why} -> {nn} = Rust state {s_['name']} x{na['rust_state']['speed']:g}, exit "
              f"{t['exit_time']:.3f}, fade {na['rust_state']['fade']:.3f} s into {t['to']}")
    if loop_key and loop_state:
        # report whether Rust's single-round clip starts on the Reload Idle pose (the loop is blended in from it)
        print(f"   RUSTSTATE loop pose: Rust state {loop_state} clip {base(loop_key)}")
    return out


SPIN_TAGS = ["tag_barrel_spin", "tag_spin", "tag_barrel", "j_barrel", "j_spin"]  # SPINUP4: candidate names


def native_spin(w: dict, ref: Path) -> dict | None:
    """SPINUP4: BO3 native minigun data for a Rust spin-up gun (SpinUpWeapon spinUpTime > 0, hasADS 0), else None."""
    ent = (((ATT_CFG.get("_weapons_json") or {}).get(w.get("rust_weapon")) or {}).get("entity") or {})
    comps = [c for c in (ent.get("components") or []) if isinstance(c, dict)]
    up = next((float(c["spinUpTime"]) for c in comps if c.get("spinUpTime") is not None), 0.0)
    if up <= 0 or not any(str(c.get("hasADS")) == "0" for c in comps):
        return None
    import math as _m
    import unity_anim as U
    bone, deg_s = None, 0.0
    ap = ref / "animator.json"
    ra = w.get("rust_anims") or {}
    if ap.exists() and ra.get("gun_avatar"):
        an = json.loads(ap.read_text(encoding="utf-8"))
        av = sorted(ref.glob(ra["gun_avatar"] + " @*.json"))
        for sm in an["state_machines"]:
            st = next((s for s in sm["states"] if s["name"] == "spin"), None)
            cl = [b["clip"] for bt in (st or {}).get("blend_trees", []) for b in bt if isinstance(b.get("clip"), str)]
            hits = sorted((ref / ra.get("clips_dir", "anims")).glob(f"{cl[0]} @*.json")) if cl else []
            if not (st and hits and av):
                continue
            c = U.load_clip(hits[0])
            mc = c["m_MuscleClip"]
            L = float(mc["m_StopTime"]) - float(mc["m_StartTime"])
            fr, _ = U.sample(c, U.load_avatar(av[0]), fps=240)
            best = (0.0, None)
            for k in fr[0]:
                tot, prev = 0.0, fr[0][k][1]
                for f_ in fr[1:]:
                    q = f_[k][1]
                    tot += 2 * _m.degrees(_m.acos(min(1.0, abs(sum(a * b for a, b in zip(prev, q))))))
                    prev = q
                if tot > best[0]:
                    best = (tot, k)
            if best[1] and L > 0:
                bone, deg_s = best[1].split("/")[-1], best[0] / L * float(st.get("speed") or 1.0)
            break
    # SPINAXIS25: spinRate is per drawn frame: Rust's deg/s at 60 fps (6 barrels: a step under 30 deg doesn't strobe)
    return {"spin_up": up, "spin_down": 0.05, "rate": min(90.0, deg_s / 60.0) if deg_s else 1.0, "deg_s": deg_s,
            "bone": bone}


def raise_sound_layers(ra: dict, ref: Path, rust_report: dict | None, src: str, have: list) -> list:
    """RAISESOUND: ["stem@t", ...] for the raise sound: the baked raise anim's Rust events that resolve to a WAV
    (unity_anim.resolve_sound, k = 1); if none and nothing hand-written, the gun's deploy WAV (1P, else -3p)."""
    import unity_anim as U
    stems = {f.name.split(" @")[0].rsplit(".", 1)[0] for f in (ref / "audio").glob("*.wav")}
    got = {s_.partition("@")[0] for s_ in have}
    out = []
    for t, ev in ((rust_report or {}).get("events") or {}).get(src, []):
        st_ = U.resolve_sound(ev, stems, ra.get("event_sounds"))
        if st_ and st_ not in got:
            out.append(f"{st_}@{t:.3f}")
            got.add(st_)
    if not out and not have:
        dep = [s_ for s_ in stems if "deploy" in s_.lower()]
        dep1 = [s_ for s_ in dep if "3p" not in s_.lower()]
        if dep1 or dep:
            out.append(f"{min(dep1 or dep, key=len)}@0.000")
    return out


def raise_sound_planned(w: dict, ref: Path) -> bool:
    """RAISESOUND: will this gun get a raise alias (so its raise anims may carry the sndnt# notetrack)?"""
    if ((w.get("sounds") or {}).get("simple") or {}).get("raise"):
        return True
    return any("deploy" in f.name.lower() for f in (ref / "audio").glob("*.wav"))


# RELOADSOUND: BO3 reload slots -> (GDT anim field, sound event name, GDT time field)
RELOAD_SLOTS = (("reloadAnim", "reload", "reloadTime"), ("reloadEmptyAnim", "reload_empty", "reloadEmptyTime"),
                ("reloadStartAnim", "reload_start", "reloadStartTime"), ("reloadEndAnim", "reload_end", "reloadEndTime"))
# SLOTSOUND: every sound-bearing slot (the reloads first, so a shared anim keeps its reload alias)
SOUND_SLOTS = RELOAD_SLOTS + (("fireAnim", "fire_anim", "fireTime"), ("lastShotAnim", "last_shot_anim", "lastFireTime"),
                              ("adsFireAnim", "fire_ads_anim", "fireTime"),
                              ("adsLastShotAnim", "last_shot_ads_anim", "lastFireTime"),
                              ("rechamberAnim", "rechamber", "rechamberTime"),
                              ("adsRechamberAnim", "rechamber_ads", "rechamberTime"))


def reload_notes(w: dict, ra: dict) -> dict:
    """RELOADSOUND: {vm anim: "sndnt#<gun>_<slot>_plr"}, first slot wins when two slots share an anim."""
    out = {}
    if not w.get("sounds"):
        return out
    for field, ev, _tf in SOUND_SLOTS:  # SLOTSOUND
        an = (ra.get("gdt_anims") or {}).get(field)
        if an:
            out.setdefault(f"vm_{w['name']}_{an}", f"sndnt#{w['name']}_{ev}_plr")
    return out


def build_rust_viewmodel(w: dict, ra: dict, ref: Path, bo3: Path, xdir: Path, blender: Path, stage: Path) -> dict:
    """Rust arms + gun + Rust clips -> <name>_view / <name>_skeleton xmodel_bin and vm_<name>_*.xanim_bin."""
    import rust_viewmodel
    name = w["name"]
    print(f"[{name}] Rust first person: arms + gun + anims")
    dump = BUILD / f"{name}_skinned.json"
    log = LOGS / f"{name}_skinned_blender.log"
    mk = w.get("_melee_knife")  # MELEEKNIFE28: the knife rig is dump file 2
    mk_ref = REPO / "reference" / "rust" / mk["rust_weapon"] if mk else None
    rc = run([blender, "-b", "--factory-startup", "--python", REPO / "tools" / "blender_dump_skinned.py", "--", dump,
              ref / ra["hands_fbx"], ref / ra["gun_fbx"]] + ([mk_ref / mk["fbx"]] if mk else []), log)
    if rc != 0 or "DUMP_OK" not in log.read_text(errors="replace"):
        raise SystemExit(f"skinned mesh dump failed, see build/logs/{log.name}")

    def one(pattern):
        # "name @123" pins one clip file (Rust skins can share clip names); otherwise the first "name @*" match
        hits = sorted(ref.glob(pattern + ".json")) or sorted(ref.glob(pattern + " @*.json"))
        if not hits:
            raise SystemExit(f"missing {pattern} in {ref}; run tools/extract_rust.py --weapon {w['rust_weapon']}")
        return str(hits[0])
    clips = {}
    for a in ra["anims"]:
        for c in [a.get("clip")] + [s["clip"] for s in a.get("sequence", [])]:
            if c and c not in clips:
                clips[c] = one(f"{ra['clips_dir']}/{c}")
    if ra.get("ads_ref_clip") and ra["ads_ref_clip"] not in clips:  # ADS measured on a clip no anim plays (Compound Bow)
        clips[ra["ads_ref_clip"]] = one(f"{ra['clips_dir']}/{ra['ads_ref_clip']}")
    ads_pose_clip = None  # ADSGRIP: Rust's aiming-idle clip (opt-in test: rust_anims "ads_grip": true)
    if ra.get("ads_grip"):
        import re as _re
        for pat in ["idle_ADS", "idleADS", "idle_ads"]:
            hits = sorted(ref.glob(f"{ra['clips_dir']}/{pat} @*.json")) or sorted(ref.glob(f"{ra['clips_dir']}/{pat}.json"))
            if hits:
                break
        else:
            hits = sorted(h_ for h_ in ref.glob(f"{ra['clips_dir']}/*.json")
                          if _re.search(r"idle", h_.stem.split(" @")[0], _re.I) and _re.search(r"ads|aim", h_.stem.split(" @")[0], _re.I))
        if hits:
            ads_pose_clip = "__ads_pose__"
            clips[ads_pose_clip] = str(hits[0])
            print(f"   ADS grip clip: {hits[0].stem}")
    # camera offset / iron sight points: from the weapon json, or "auto" = what extract_rust.py read from the prefab
    rig = json.loads((ref / "weapon_data.json").read_text()).get("viewmodel_rig") or {}
    cam = ra.get("camera_offset") if isinstance(ra.get("camera_offset"), list) else rig.get("camera_offset")
    aim = ra.get("aim_point") if isinstance(ra.get("aim_point"), dict) else rig.get("aim_point")
    if aim and not aim.get("rot"):
        # the aimPoint node's rotation from the prefab tree: Rust's IronSights aims along its +Z
        import attachment_models
        vm_tree = ((ATT_CFG.get("_weapons_json") or {}).get(w["rust_weapon"]) or {}).get("viewmodel")
        leaf = (rig.get("chain") or [None])[0]
        node = next((p[-1] for p in attachment_models._paths(vm_tree, {leaf}) if len(p) > 1 and p[-2]["name"] == aim["bone"]),
                    None) if vm_tree and leaf else None
        if node:
            aim = dict(aim, rot=list(node.get("rot", [0.0, 0.0, 0.0, 1.0])))
            # AIMTARGET: is the IronSights targetPoint a child of the aimPoint node (M92) or its sibling (most guns)?
            tg_ = aim.get("target") or [0.0, 0.0, 0.0]
            aim["target_in_aim"] = any(max(abs(float(c_.get("pos", [9, 9, 9])[i]) - float(tg_[i])) for i in range(3)) < 1e-4
                                       for c_ in (node.get("children") or []))
        else:
            print(f"   aim point: no {leaf} under {aim['bone']} in the prefab tree; aiming at the extracted target")
    if not cam:
        raise SystemExit(f"no camera_offset for {name}: set it in the weapon json or re-run tools/extract_rust.py")
    # Rust projection bake (mod/rust_projection.json): k from the gun's Rust FOV offset and depth squash
    proj_k = proj_k_hip = ads_focal = None
    skel_z = 1.0  # SKELZ26
    pj_path = REPO / "mod" / "rust_projection.json"
    pj = json.loads(pj_path.read_text()) if pj_path.exists() else {}
    wd = json.loads((ref / "weapon_data.json").read_text())
    fov_off = ((wd.get("viewmodel") or {}).get("ironsights") or {}).get("fieldOfViewOffset")
    _zf = ((wd.get("viewmodel") or {}).get("ironsights") or {}).get("zoomFactor")
    if _zf:  # ZOOMFACTOR: Rust keeps zoomFactor = 75 / (75 + offset); on HMLMG/SKS the stored offset is stale
        _fo = 75.0 / float(_zf) - 75.0
        if fov_off is not None and abs(_fo - float(fov_off)) > 0.05:
            print(f"   zoomFactor {float(_zf):.3f}: ADS offset {float(fov_off):.1f} -> {_fo:.1f}")
        fov_off = _fo
    if pj.get("enabled") and pj.get("bo3_ads_vm_hfov") and fov_off is not None and aim and not ra.get("aim_straight") \
            and not ra.get("no_projection"):
        import math
        squash = 1.0
        _ds = [float(z) for z in (rig.get("depth_scale") or [])]
        _rz = float(pj.get("rust_vm_root_z", 0.7))  # ROOTZ: Rust's runtime root z scale, not the prefab's
        if _ds and abs(_ds[0] - _rz) > 1e-4:
            print(f"   root z scale: prefab {_ds[0]:.3f} -> Rust's {_rz:.3f}")
            _ds[0] = _rz
        # SKELZ26: only the prefab root's z scale (about the camera) goes into k; the skeleton root's z scale
        # (depth_scale[1]) is applied by rust_viewmodel's Space about the skeleton root, where Rust applies it (it was
        # folded into k as if about the camera: guns whose skeleton root sits forward of the camera drew too big)
        skel_z = _ds[1] if len(_ds) > 1 else 1.0
        squash = _ds[0] if _ds else 1.0
        fr = math.radians(float(pj["rust_vm_vfov"]) + float(fov_off))
        fb = 2 * math.atan(math.tan(math.radians(float(pj["bo3_ads_vm_hfov"])) / 2) / float(pj.get("aspect", 16 / 9)))
        proj_k = squash * math.tan(fr / 2) / math.tan(fb / 2)
        print(f"   projection: squash {squash:.3f}, Rust ADS vfov {math.degrees(fr):.1f}, k {proj_k:.3f}")
        if pj.get("bo3_hip_vm_hfov"):
            fbh = 2 * math.atan(math.tan(math.radians(float(pj["bo3_hip_vm_hfov"])) / 2) / float(pj.get("aspect", 16 / 9)))
            rh = float(pj.get("rust_vm_hip_vfov") or pj["rust_vm_vfov"])  # HIPFOV Rust hip viewmodel camera
            proj_k_hip = squash * math.tan(math.radians(rh) / 2) / math.tan(fbh / 2)
            print(f"   projection hip: k {proj_k_hip:.3f} (hip/ADS size ratio {proj_k_hip / proj_k:.2f})")
            if ra.get("camera_zoom", pj.get("camera_zoom")) and pj.get("bo3_ads_focal_c"):
                # camera zoom (Rust's method): BO3's ADS gun camera tan(hfov/2) = bo3_ads_focal_c / adsZoom focal;
                # zoom it by Rust's hip -> ADS gun-camera ratio
                t_ads = math.tan(math.radians(float(pj["bo3_hip_vm_hfov"])) / 2) * math.tan(fr / 2) \
                    / math.tan(math.radians(rh) / 2)
                ads_focal = float(pj["bo3_ads_focal_c"]) / t_ads
                print(f"   camera zoom: bake k_hip {proj_k_hip:.3f}, ADS gun hfov {math.degrees(2 * math.atan(t_ads)):.1f} "
                      f"-> adsZoom focal {ads_focal:.2f}")
    # helper bones (tools/helper_bones.py): the rig's "helper_bones" block, or mod/rust_projection.json's for all
    # guns. "near_clip": "rust" = Rust's viewmodel camera near plane (rust_projection.json rust_vm_near, metres),
    # in the hip-baked rig: near * k_hip / squash (Rust clips the squashed rig at that depth)
    hb = ra.get("helper_bones", pj.get("helper_bones"))
    if hb and proj_k_hip:
        hb = dict(hb)
        if hb.get("near_clip", "rust") == "rust":
            hb["near_clip"] = (float(pj["rust_vm_near"]) * 39.37 * proj_k_hip / squash
                               if pj.get("rust_vm_near") is not None else None)
    else:
        hb = None
    if mk:  # MELEEKNIFE28
        for _a, _c in mk["clips"].items():
            clips[f"__knife_{_c}"] = str((sorted(mk_ref.glob(f"anims/{_c} @*.json")) or [mk_ref / "anims" / f"{_c}.json"])[0])
    cfg = {"dump": str(dump), "hands_avatar": one(ra["hands_avatar"]), "gun_avatar": one(ra["gun_avatar"]), "clips": clips,
           "camera_offset": cam, "aim_point": aim,
           "skel_rotation": rig.get("skel_rotation"),  # SKELROT28: the skeleton root's prefab rotation (Unity quaternion)
           # the Rust clip behind the "idle" anim (Crossbow: idle_loaded)
           "idle_clip": next((a["clip"] for a in ra["anims"] if a.get("name") == "idle" and a.get("clip")), "idle"), "hip_offset": ra.get("hip_offset", [0, 0, 0]),
           "ads_offset": ra.get("ads_offset", [0, 0, 0]),
           "ads_clip": ra.get("ads_ref_clip"),  # Rust clip the ADS pose is measured on (Compound Bow: idledrawn)
           # RAISE_NOTE: the raise anims carry the raise sound as a notetrack (BO3 never played raiseSound)
           "raise_notes": {f"vm_{name}_{a_}": f"sndnt#{name}_raise_plr" for a_ in {ra.get("gdt_anims", {}).get(f_) for f_ in ("raiseAnim", "firstRaiseAnim", "emptyRaiseAnim")} if a_}
           if raise_sound_planned(w, ref) else {},  # RAISESOUND: only when the raise alias will exist
           # RELOADSOUND: each reload anim plays its slot's sound (mixed from its Rust events) as a notetrack
           "reload_notes": reload_notes(w, ra),
           "audio_stems": sorted({f.name.split(" @")[0].rsplit(".", 1)[0] for f in (ref / "audio").glob("*.wav")}),
           "event_sounds": ra.get("event_sounds", {}),
           "aim_straight": ra.get("aim_straight", False),  # ignore Rust's ironsight target direction (Compound Bow)
           "drop_bones": ra.get("drop_bones", []),
           "park_bones": ra.get("park_bones", []),
           "depth_squash": ra.get("depth_squash", 1.0),
           "skel_depth_scale": skel_z if proj_k else 1.0,  # SKELZ26
           "park_clip": next((a["clip"] for a in ra["anims"] if a.get("name") == "reload" and a.get("clip")), None),
           "ap9_skeleton": str(bo3 / "model_export/weapons_t7/ap9_gremlin/wpn_t7_smg_ap9_skeleton.XMODEL_BIN"),
           "ap9_idle": str(bo3 / "xanim_export/t7_viewmodels/ap9/vm_ap9_idle.XANIM_BIN"),
           "name": name, "gun_body_bone": ra.get("gun_body_bone", "joint14"), "barrel_mesh": ra.get("barrel_mesh", "barrel"),
           "materials": {k: f"mtl_{name}_{v}" for k, v in w["viewmodel"]["materials"].items()},
           "skip_meshes": list(w["viewmodel"].get("skip_meshes", [])),  # same meshes the static model skips
           "slot_names": mesh_slots(ref, "view"),
           "hands_material": f"mtl_{name}_hands", "out_dir": str(xdir),
           "anims": [dict(a, name=f"vm_{name}_{a['name']}")
                     for a in ruststate_anims(rust_controller_anims(ra, ref, clips, w), ra, ref, clips, w)]
                    + ([{"name": f"vm_{name}_{_a}", "clip": f"__knife_{_c}", "melee": True}
                        for _a, _c in mk["clips"].items()] if mk else []),  # RUSTSTATE; MELEEKNIFE28
           "ads_pose_clip": ads_pose_clip,  # ADSGRIP
           "rigid_hands": ra.get("rigid_hands", True),  # HANDSEXACT: false = arms at Rust's exact screen positions
           # MELEEKNIFE28: the Combat Knife rig and its slash clips (mod/melee_knife.json)
           "extra_rigs": ([{"avatar": str((sorted(mk_ref.glob(mk["avatar"] + " @*.json")) or [mk_ref / (mk["avatar"] + ".json")])[0]),
                            "material": f"mtl_{name}_{mk['texture_key']}"}] if mk else []),
           "melee_clips": ({f"__knife_{c}": a for a, c in mk["clips"].items()} if mk else {}),
           "melee_knife": mk or {},
           "projection_k": proj_k, "projection_k_hip": proj_k_hip, "helper_bones": hb,
           "camera_zoom": bool(ads_focal) and (not hb or hb.get("mode") == "near")}  # NEAR_MODE
    # PREFABMESH: the viewmodel prefab tree (rigid meshes on rig bones) + where its meshes are
    cfg["prefab_tree"] = ((ATT_CFG.get("_weapons_json") or {}).get(w["rust_weapon"]) or {}).get("viewmodel") or {}
    # DROPFAST: Rust swaps viewmodels instantly: the drop is a 2-frame anim with the gun out of view
    cfg["anims"].append({"name": f"vm_{name}_drop_instant", "type": "hidden_drop"})
    _ap = ref / "animator.json"
    if _ap.exists():
        _sm = json.loads(_ap.read_text(encoding="utf-8"))["state_machines"][0]
        _hs = [s_["name"] for s_ in _sm["states"] if "holster" in s_["name"].lower()]
        _any = [t_["to"] for t_ in _sm.get("any_state_transitions", []) if "holster" in t_["to"].lower()]
        print(f"   DROPFAST: Rust holster states {_hs or 'none'}" + (f" (any-state: {_any})" if _any else
              (" (reached only from idle on a trigger)" if _hs else "")) + " -> instant drop")
    _ns = native_spin(w, ref)  # SPINUP4: spin tags on the Rust barrel bone; ADS pose = hip pose
    if _ns and _ns.get("bone"):
        cfg.update({"spin_bone": _ns["bone"], "spin_tags": SPIN_TAGS, "ads_as_hip": True})  # AIMSPIN27: ADS = hip pose
    cfg["gun_fbx"] = str(ref / ra["gun_fbx"])  # MESHSPACE: raw skinned vertices = Rust's mesh space
    # RUNBOB: BaseViewModel.pivot (Rust's bob rotates about it) and the Bob/Lower values when the prefab tree lacks them
    _pv = ref / "viewmodel_pivot.json"
    cfg["vm_pivot"] = json.loads(_pv.read_text()).get("pivot") if _pv.exists() else None
    _vc = ref / "viewmodel_components.json"
    _vcl = json.loads(_vc.read_text()) if _vc.exists() else []
    cfg["vm_bob"] = next((c.get("fields") for c in _vcl if c.get("class") == "ViewmodelBob"), None)
    cfg["vm_lower"] = next((c.get("fields") for c in _vcl if c.get("class") == "ViewmodelLower"), None)
    cfg["ref_dir"] = str(ref)
    # RIGSCALE: the viewmodel rig root's x/y scale (the z part is the depth squash in "depth_scale")
    _sr = (rig.get("chain") or [None, None])[-2] if len(rig.get("chain") or []) >= 2 else None
    _pt = cfg["prefab_tree"]; _rs = [float(x) for x in (_pt.get("scale") or [1, 1, 1])]
    _node = next((c for c in (_pt.get("children") or []) if c.get("name") == _sr), None)
    _ns = [float(x) for x in ((_node or {}).get("scale") or [1, 1, 1])]
    cfg["rig_lateral_scale"] = [_rs[0] * _ns[0], _rs[1] * _ns[1]]
    if max(abs(c - 1.0) for c in cfg["rig_lateral_scale"]) > 1e-4:
        print(f"   rig scale: x {cfg['rig_lateral_scale'][0]:.3f}, y {cfg['rig_lateral_scale'][1]:.3f} (Rust {_sr})")
    cfg["projectile_texture"] = ((w.get("projectile") or {}).get("mesh") or {}).get("texture")
    import attachment_models  # each sight/scope mod's own aim point -> per-optic ADS anims
    cfg["optic_aims"] = attachment_models.optic_aims(ATT_CFG, w) if aim else {}
    try:  # SPRINTLOWER: Rust hip viewmodel camera over BO3's (the bake's camera part, without Rust's rig squash)
        cfg["sprint_cam_ratio"] = math.tan(math.radians(float(pj["rust_vm_hip_vfov"])) / 2) / math.tan(fbh / 2)
        cfg["sprint_bo3_tan"] = math.tan(fbh / 2)
        # SPRINTEXACT4: Rust's root motion acts in its real camera: the main FOV (rust_fov), the root's x/y scaled by
        # s = RemapClamped(fov, -28.67, 90, 0.9, 1.3) (BaseViewModel, graphics.vm_fov_scale). f s must equal the hip
        # bake's camera (rust_vm_hip_vfov); the root ratio is tan(rust_fov / 2) / tan(BO3 hip half vfov)
        if pj.get("rust_fov"):
            _rf = float(pj["rust_fov"])
            _s = 0.9 + 0.4 * min(1.0, max(0.0, (_rf + 28.66886) / 118.66886)) if pj.get("rust_vm_fov_scale", True) else 1.0
            _fr = 720.0 / math.tan(math.radians(_rf) / 2)
            _fh = 720.0 / math.tan(math.radians(float(pj["rust_vm_hip_vfov"])) / 2)
            cfg["sprint_root_ratio"] = math.tan(math.radians(_rf) / 2) / math.tan(fbh / 2)
            if True:
                print(f"   SPRINTEXACT4: Rust fov {_rf:g}, vm scale s {_s:.3f}, focal {_fr:.0f} px (1440 high): f s {_fr * _s:.0f} "
                      f"vs the hip bake's {_fh:.0f} ({100 * (_fr * _s / _fh - 1):+.1f}%); root ratio {cfg['sprint_root_ratio']:.3f} "
                      f"(was {cfg['sprint_cam_ratio']:.3f})")
    except (NameError, KeyError, TypeError):
        cfg["sprint_cam_ratio"] = None
    report = rust_viewmodel.build(cfg)
    report["projection_k"] = proj_k  # attachment meshes get the same depth scale
    if cfg["camera_zoom"]:
        report["projection_k"] = proj_k_hip
        report["ads_focal"] = ads_focal
    for an, info in report["anims"].items():
        print(f"   {an}: {info['frames']} frames, {info['length']:.2f} s")
    # arms colour map: Rust picks the skin texture per character at runtime; a flat skin tone for now
    from PIL import Image
    img = stage / "images" / name / f"{name}_hands_c.tif"
    img.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (64, 64), tuple(ra.get("skin_color", [196, 150, 122]))).save(img, compression="tiff_lzw")
    report["hands_image"] = str(img)
    # skin, not metal: dark spec (~0.04 reflectance) and low gloss; without these maps the cloned weapon material
    # rendered the arms very shiny
    Image.new("RGB", (64, 64), (56, 56, 56)).save(img.parent / f"{name}_hands_s.tif", compression="tiff_lzw")
    Image.new("L", (64, 64), 60).save(img.parent / f"{name}_hands_g.tif", compression="tiff_lzw")
    return report


def rust_anim_gdt_entries(w: dict, bo3: Path, mgdt: dict, mod_rel: str, report: dict, stage: Path) -> list:
    """GDT entries for the Rust first person: skeleton xmodel, one xanim per anim, arms image + material."""
    name = w["name"]
    out = []

    def path(f):
        return gdt_path(f"..\\{mod_rel}\\model_export\\{name}\\{f}")
    skel_src = "wpn_t7_smg_ap9_skeleton" if "wpn_t7_smg_ap9_skeleton" in mgdt else w["base"]["model_entry"]
    out.append((f"{name}_skeleton", "xmodel.gdf", clone(mgdt, skel_src, {"filename": path(f"{name}_skeleton.xmodel_bin"),
                                                                       "type": "animated"}, "skeleton xmodel")))
    agdt = parse_gdt(bo3 / "xanim_export" / "t7_xanim_viewmodel.gdt")
    for an in report["anims"]:
        _src = "vm_ap9_walk_f" if an.endswith("_walk") and "vm_ap9_walk_f" in agdt else "vm_ap9_idle"  # RUNBOB: additive walk
        if an.endswith("_sprint_loop") and "vm_ap9_sprint_loop" in agdt:  # SPRINTLOOP: loops like stock (looping 1)
            _src = "vm_ap9_sprint_loop"
        out.append((an, "xanim.gdf", clone(agdt, _src, {"filename": path(f"{an}.xanim_bin"),
                                                                 "model": path(f"{name}_skeleton.xmodel_bin")}, "xanim")))
    img_dir = Path(report["hands_image"]).parent
    for letter in ("c", "s", "g"):
        rel = (img_dir / f"{name}_hands_{letter}.tif").relative_to(stage)
        out.append((f"i_{name}_hands_{letter}", "image.gdf", clone(mgdt, w["base"]["image_entries"][letter],
                    {"baseImage": gdt_path(f"{mod_rel}\\{str(rel).replace('/', chr(92))}")}, "image")))
    out.append((f"mtl_{name}_hands", "material.gdf", clone(mgdt, w["base"]["material_entry"],
                {"colorMap": f"i_{name}_hands_c", "normalMap": "", "cosinePowerMap": f"i_{name}_hands_g",
                 "specColorMap": f"i_{name}_hands_s", "occMap": "", "specColorTint": "1 1 1 1"}, "material")))
    return out


def blender_convert(blender: Path, cfg: dict, tag: str) -> None:
    cfg_path = BUILD / f"{tag}.json"
    cfg_path.write_text(json.dumps(cfg, indent=2))
    log = LOGS / f"{tag}_blender.log"
    rc = run([blender, "-b", "--factory-startup", "--python", REPO / "tools" / "blender_rust_viewmodel.py", "--", cfg_path], log)
    out = Path(cfg["out"])
    if rc != 0 or not out.exists() or "XMODEL_OK" not in log.read_text(errors="replace"):
        raise SystemExit(f"Blender conversion failed, see build/logs/{log.name}")
    errs = xbin.check_xmodel(xbin.read_xmodel(out))
    if errs:
        raise SystemExit(f"{out.name} failed checks: " + "; ".join(errs))


def mesh_slots(ref: Path, kind: str) -> dict:
    """{mesh: [Rust material per FBX slot]} from weapon_data.json "materials_by_mesh" (extract_rust.py --materials).
    The FBX names every slot "Default-Material", so without this a multi-material mesh gets one texture."""
    data = json.loads((ref / "weapon_data.json").read_text())
    return (data.get("materials_by_mesh") or {}).get(kind) or {}


def write_2d_materials(stage: Path, mod_name: str, items: list[tuple[str, Path]], gdt_name: str = "rust_ui") -> list[str]:
    """Generic HUD/2D materials (no callers yet; kept for Rust scope overlays). items: [(name, png)] -> images/ui/<name>.tif,
    source_data/<gdt_name>.gdt with mtl_<name> (materialType "2d_blend": a material type names a techsetdef in
    share/raw/techsetdefs_stable/2d, plain "2d" does not exist) + i_<name>. Returns the zone lines."""
    from PIL import Image
    img_dir = stage / "images" / "ui"
    img_dir.mkdir(parents=True, exist_ok=True)
    entries, zone = [], []
    for name, png in items:
        Image.open(png).convert("RGBA").save(img_dir / f"{name}.tif", compression="tiff_lzw")
        image = {"arabicUnsafe": "0", "baseImage": f"mods\\\\{mod_name}\\\\images\\\\ui\\\\{name}.tif",
                 "clampU": "1", "clampV": "1", "colorSRGB": "0", "compressionMethod": "uncompressed",
                 "coreSemantic": "sRGB3chAlpha", "doNotResize": "1", "forceStreaming": "0", "fromAlpha": "0",
                 "germanUnsafe": "0", "glossVarianceScale": "1", "himipStreaming": "0", "imageType": "Texture",
                 "japaneseUnsafe": "0", "legallyApproved": "0", "matureContent": "0", "mipBase": "1", "mipMask": "",
                 "mipMode": "Average", "mipNorm": "0", "noMipMaps": "1", "noPicMip": "1", "premulAlpha": "0",
                 "semantic": "2d", "streamable": "0", "textureAtlasColumnCount": "1", "textureAtlasRowCount": "1",
                 "type": "image", "compositeType": ""}
        for k in ("compositeChannel", "compositeImage", "compositeSample"):
            for i in range(1, 5):
                image[f"{k}{i}"] = ""
        material = {"materialCategory": "2D", "materialType": "2d_blend", "template": "material.template",
                    "colorMap": f"i_{name}", "usage": "<not in editor>", "surfaceType": "<none>", "type": "material"}
        entries += [(f"mtl_{name}", "material.gdf", material), (f"i_{name}", "image.gdf", image)]
        zone.append(f"material,mtl_{name}")
    if entries:
        gdir = stage / "source_data"
        gdir.mkdir(parents=True, exist_ok=True)
        (gdir / f"{gdt_name}.gdt").write_text(gdt_text(entries), encoding="latin-1", newline="")
    return zone


def recoil_values(r: dict) -> list[float]:
    """One Rust RecoilProperties -> [pitch_min, pitch_max, yaw_min, yaw_max, time_to_take, ads_scale, movement_penalty].
    Rust degrees: negative pitch is up, positive yaw is right. A gun with no RecoilProperties (Eoka) kicks 0."""
    if not r:
        return [0.0, 0.0, 0.0, 0.0, 0.1, 1.0, 0.0]
    lo, hi = sorted((r["recoilPitchMin"], r["recoilPitchMax"]))
    ylo, yhi = sorted((r["recoilYawMin"], r["recoilYawMax"]))
    t = (r["timeToTakeMin"] + r["timeToTakeMax"]) / 2
    return [lo, hi, ylo, yhi, t, r["ADSScale"], r["movementPenalty"]]


def eval_curve(c: dict, t: float) -> float:
    """Unity AnimationCurve.Evaluate (Hermite, clamped at both ends)."""
    k = c["m_Curve"]
    if t <= k[0]["time"]:
        return k[0]["value"]
    if t >= k[-1]["time"]:
        return k[-1]["value"]
    for a, b in zip(k, k[1:]):
        if a["time"] <= t <= b["time"]:
            dt = b["time"] - a["time"]
            s = (t - a["time"]) / dt if dt else 0.0
            return ((2 * s**3 - 3 * s**2 + 1) * a["value"] + (s**3 - 2 * s**2 + s) * dt * a["outSlope"]
                    + (-2 * s**3 + 3 * s**2) * b["value"] + (s**3 - s**2) * dt * b["inSlope"])
    return k[-1]["value"]


def recoil_pattern(r: dict) -> list[float]:
    """Rust's fixed spray pattern (AK, LR-300, MP5, Thompson, Custom SMG): useCurves with curvesAsScalar 0.
    yawCurve/pitchCurve give the pattern's position after shot n at t = n / shotsUntilMax, scaled by
    recoilYawMax/recoilPitchMax (checked against the known AK spray: same shape and width/height ratio).
    Returns the per-shot kicks [yaw1, pitch1, yaw2, pitch2, ...] in Rust degrees, or [] for random recoil."""
    if not r or not r.get("useCurves") or r.get("curvesAsScalar"):
        return []
    n = max(int(r.get("shotsUntilMax") or 0), 1)
    pos = [(eval_curve(r["yawCurve"], i / n) * r["recoilYawMax"], eval_curve(r["pitchCurve"], i / n) * r["recoilPitchMax"])
           for i in range(n + 1)]
    out = []
    for (y0, p0), (y1, p1) in zip(pos, pos[1:]):
        out += [round(y1 - y0, 4), round(p1 - p0, 4)]
    return out


IN_PER_M = 39.37


# BO3's procedural gun motion that Rust doesn't have (Ryan: no sway for any weapon). Rust's idle breathing is in its anims.
# BO3's movement bob on the viewmodel: the stock additive walk/jump/fall/land anims (AP9's) and the ADS bob. Ryan
# 2026-11-19: AK sat lower-left with a skin sliver at hip, SKS bobbed in ADS. Rust has none of BO3's.
NO_BOB_FIELDS = {"walkAnim": "", "jumpAnim": "", "jumpLandAnim": "", "fallAnim": "",
                 "adsBobFactor": "0", "adsViewBobMult": "0"}
NO_SWAY_FIELDS = {f: "0" for f in (
    "swayMaxAngle", "swayPitchScale", "swayYawScale", "swayHorizScale", "swayVertScale",
    "adsSwayMaxAngle", "adsSwayPitchScale", "adsSwayYawScale", "adsSwayHorizScale", "adsSwayVertScale",
    "hipIdleAmount", "adsIdleAmount",
    # BO3's own gun offsets/tilts by stance (standRot: 2 deg pitch, -2 deg roll at hip all the time; crouch moves the
    # gun 1 in back): Rust has none, and they move the hip picture off Rust's
    "standRotP", "standRotR", "standRotY", "standMoveF", "standMoveR", "standMoveU",
    "duckedOfsF", "duckedOfsR", "duckedOfsU", "duckedRotP", "duckedRotR", "duckedRotY",
    "duckedMoveF", "duckedMoveR", "duckedMoveU",
    "proneOfsF", "proneOfsR", "proneOfsU", "proneRotP", "proneRotR", "proneRotY",
    "proneMoveF", "proneMoveR", "proneMoveU")}


def projectile_gdt_fields(proj: dict) -> dict:
    """GDT fields that turn a cloned bullet weapon into a projectile weapon whose own projectile does nothing:
    _bo3_rust_projectile.gsc deletes it on spawn and flies the Rust projectile itself."""
    return {"weaponType": "projectile", "projExplosionType": "none", "impactType": "none", "projImpactExplode": "0",
            "projectileSpeed": "1", "projectileSpeedUp": "0", "projectileSpeedRelativeUp": "0",
            # always tag_origin: a real model collides with the script's first trace (arrow lands at the muzzle)
            "projectileLifetime": "1", "projectileActivateDist": "0", "projectileModel": "tag_origin",
            "stickiness": "Don't stick",
            # the script makes Rust's pellets itself (Pump: 14); an engine shotCount would multiply them
            "shotCount": "1"}


# held Rust melee weapons: no reload, no damage of their own (the script deals Rust's), ammo refilled by the script
MELEE_GDT_FIELDS = {"damage": "0", "damage2": "0", "damage3": "0", "damage4": "0", "damage5": "0", "minDamage": "0",
                    "reloadTime": "0.1", "reloadEmptyTime": "0.1", "isScavengable": "0", "noHitMarker": "1",
                    # deffiles/projectileweapon.awi: "unlimitedAmmo" (this weapon does not use ammo), ammoCounterClip
                    # "None" (no ammo counter on the HUD), aimDownSight off (no ADS; Rust's right click is throw)
                    "unlimitedAmmo": "1", "ammoCounterClip": "None", "aimDownSight": "0"}


def melee_values(w: dict, data: dict, report: dict | None) -> list:
    """Rust BaseMelee -> the row _bo3_rust_melee.gsc reads. Order must match the M_* defines there.
    The strike time is the fire clip's Rust anim event (combat knife slash-1: "Strike" at 0.13 s)."""
    mel, s = w["melee"], data["summary"]
    fire = f"vm_{w['name']}_{(w.get('rust_anims') or {}).get('gdt_anims', {}).get('fireAnim', 'fire')}"
    strike = None
    for t, ev in ((report or {}).get("events") or {}).get(fire, []):
        if ev == mel.get("strike_event", "Strike"):
            strike = float(t)
            break
    if strike is None:
        length = (((report or {}).get("anims") or {}).get(fire) or {}).get("length") or float(s["repeatDelay_s"])
        strike = float(length) * float(mel.get("strike_fallback", 0.4))
        print(f"   melee: no {mel.get('strike_event', 'Strike')} event in {fire}; strike at {strike:.2f} s")
    dmg = float(s["damage"]) * float(mel.get("damage_scale", 3.75))
    print(f"   melee: {dmg:.0f} dmg, range {s['range_m']} m, radius {s['attack_radius_m']} m, strike {strike:.2f} s")
    # Rust's strike sound (sounds.simple.strike -> alias <name>_strike_npc), played by the script where a swing hits
    hit_alias = f"{w['name']}_strike_npc" if ((w.get("sounds") or {}).get("simple") or {}).get("strike") else ""
    # M_DAMAGE, M_RANGE (in), M_RADIUS (in), M_STRIKE (s after the swing starts), M_CLIP (ammo the script refills),
    # M_HIT_SOUND
    return [dmg, float(s["range_m"]) * IN_PER_M, float(s["attack_radius_m"]) * IN_PER_M, strike,
            float(w["fields"].get("clipSize", 30)), hit_alias]


def projectile_values(proj: dict, wf: dict, data: dict) -> list:
    """Rust projectile physics -> the row _bo3_rust_projectile.gsc reads (BO3 inches, seconds, degrees).
    Order must match the P_* defines in _bo3_rust_projectile.gsc."""
    bp, ammo, pr = data["base_projectile"], data.get("ammo_projectile"), data.get("bullet_projectile")
    if proj.get("explode") is not None:
        return explosive_values(proj, wf, data)
    if not ammo or not pr:
        raise SystemExit(f"{data['_source']['weapon_folder']}: weapon_data.json has no ammo/bullet projectile data")
    vscale = bp.get("projectileVelocityScale", 1.0) or 1.0
    dscale = bp.get("distanceScale", 1.0) or 1.0
    dmgscale = bp.get("damageScale", 1.0) or 1.0
    dd, dm = pr["damageDistances"], pr["damageMultipliers"]
    bul = bullet_values(proj, ammo, vscale)
    return [
        ammo["projectileVelocity"] * vscale * IN_PER_M,      # P_SPEED
        9.81 * pr["gravityModifier"] * IN_PER_M,             # P_GRAVITY (Unity default gravity)
        pr["drag"],                                          # P_DRAG
        bp.get("aimCone", 0.0),                              # P_CONE
        bp.get("hipAimCone", 0.0),                           # P_HIP_CONE
        float(wf["damage"]),                                 # P_DAMAGE
        dd["x"] * dscale * IN_PER_M,                         # P_NEAR
        dd["y"] * dscale * IN_PER_M,                         # P_FAR
        dm["x"], dm["y"],                                    # P_NEAR_MULT, P_FAR_MULT
        float(wf.get("locHead", 1.0)),                       # P_HEAD
        bp.get("stringHoldDurationMax", 0.0) if "stringBonusVelocity" in bp else 0.0,  # P_DRAW_TIME
        bp.get("stringBonusVelocity", 0.0) / vscale,         # P_DRAW_SPEED
        bp.get("stringBonusDamage", 0.0) / dmgscale,         # P_DRAW_DAMAGE
        bp.get("stringBonusDistance", 0.0) / dscale,         # P_DRAW_DIST
        pr.get("breakProbability", 0.0),                     # P_BREAK
        float(proj.get("stick_time", 10)),                   # P_STICK_TIME
        proj.get("model", "tag_origin"),                     # P_MODEL
        float(proj.get("lifetime", 8)),                      # P_LIFE
        float(proj.get("draw_lead", 0.0)),                   # P_DRAW_LEAD (s of draw anim before the bonus starts)
        0.0, 0.0, 0.0, "", "", 0.0,                          # P_EXPLODE_* / P_FUSE_MIN: arrows don't explode
    ] + bul


NO_BULLET = [1.0, 0.0, 0.0, [1.0], 0.0]  # P_PELLETS .. P_BULLET for arrows, nails, rockets


def unity_curve(curve: dict, t: float) -> float:
    """Unity AnimationCurve.Evaluate (Hermite between keys, weightedMode 0)."""
    keys = (curve or {}).get("m_Curve") or []
    if not keys:
        return 1.0
    if t <= keys[0]["time"]:
        return keys[0]["value"]
    for a, b in zip(keys, keys[1:]):
        if t <= b["time"]:
            dt = b["time"] - a["time"]
            s = (t - a["time"]) / dt if dt else 0.0
            m0, m1 = a["outSlope"] * dt, b["inSlope"] * dt
            return ((2 * s ** 3 - 3 * s ** 2 + 1) * a["value"] + (s ** 3 - 2 * s ** 2 + s) * m0
                    + (-2 * s ** 3 + 3 * s ** 2) * b["value"] + (s ** 3 - s ** 2) * m1)
    return keys[-1]["value"]


def bullet_values(proj: dict, ammo: dict, vscale: float) -> list:
    """P_PELLETS .. P_BULLET: a Rust gun bullet (weapon JSON projectile.bullet) from ItemModProjectile: pellets,
    projectileSpread x spreadScalar(index / numProjectiles) when useCurve, projectileVelocitySpread."""
    if not proj.get("bullet"):
        return list(NO_BULLET)
    n = max(1, int(ammo.get("numProjectiles", 1) or 1))
    scales = [round(unity_curve(ammo.get("spreadScalar"), i / n), 4) if ammo.get("useCurve") else 1.0
              for i in range(n)]
    return [float(n),                                                         # P_PELLETS
            float(ammo.get("projectileSpread", 0.0)),                          # P_PELLET_SPREAD (deg)
            float(ammo.get("projectileVelocitySpread", 0.0)) * vscale * IN_PER_M,  # P_SPEED_SPREAD
            scales,                                                           # P_PELLET_SCALES
            1.0]                                                              # P_BULLET


def explosive_values(proj: dict, wf: dict, data: dict) -> list:
    """Rocket / grenade row: Rust ServerProjectile flight + TimedExplosive blast. Same column order as
    projectile_values; the arrow-only columns are neutral."""
    src = data["_source"]["weapon_folder"] if "_source" in data else "?"
    bp, pr = data["base_projectile"], data.get("bullet_projectile") or {}
    ex = proj["explode"]
    sp = next((c for c in (data.get("projectile_components") or [])
               if isinstance(c, dict) and "gravityModifier" in c and "speed" in c), {})
    speed = proj.get("speed_mps", sp.get("speed"))
    grav = proj.get("gravity_modifier", sp.get("gravityModifier"))
    drag = proj.get("drag", sp.get("drag", 0.0))
    if speed is None or grav is None:
        raise SystemExit(f"{src}: no ServerProjectile speed/gravityModifier in weapon_data.json projectile_components; "
                         "re-extract it (extract_rust.py) or set projectile.speed_mps and gravity_modifier")
    pdmg = pr.get("playerDamage") or pr.get("damageTypes") or []
    damage = ex.get("damage", sum(d.get("amount", 0.0) for d in pdmg))
    radius = ex.get("radius_m", pr.get("explosionRadius"))
    if not radius or not damage:
        raise SystemExit(f"{src}: no explosionRadius/damage in bullet_projectile; set projectile.explode.radius_m/damage")
    fuse_max = float(proj.get("lifetime", pr.get("timerAmountMax", 10.0)))
    fuse_min = float(proj.get("fuse_min", pr.get("timerAmountMin", fuse_max)))
    return [
        float(speed) * IN_PER_M,                              # P_SPEED
        9.81 * float(grav) * IN_PER_M,                        # P_GRAVITY
        float(drag),                                          # P_DRAG
        bp.get("aimCone", 0.0),                               # P_CONE
        bp.get("hipAimCone", 0.0),                            # P_HIP_CONE
        float(damage),                                        # P_DAMAGE (unused: the blast does the damage)
        0.0, 0.0, 1.0, 1.0, 1.0,                              # P_NEAR, P_FAR, P_NEAR_MULT, P_FAR_MULT, P_HEAD
        0.0, 0.0, 0.0, 0.0,                                   # P_DRAW_*
        0.0, 0.0,                                             # P_BREAK, P_STICK_TIME
        proj.get("model", "tag_origin"),                      # P_MODEL
        fuse_max,                                             # P_LIFE (Rust timerAmountMax: explodes in the air)
        0.0,                                                  # P_DRAW_LEAD
        float(radius) * IN_PER_M,                             # P_EXPLODE_RADIUS
        float(ex.get("min_radius_m", pr.get("minExplosionRadius", 0.0))) * IN_PER_M,  # P_EXPLODE_MIN
        float(damage),                                        # P_EXPLODE_DAMAGE
        ex.get("fx", ""),                                     # P_EXPLODE_FX
        ex.get("sound", ""),                                  # P_EXPLODE_SOUND
        fuse_min,                                             # P_FUSE_MIN (Rust timerAmountMin)
    ] + list(NO_BULLET)


def write_trail_efx(bo3: Path, stage: Path, name: str, trail: dict) -> str:
    """TRAILFX26: Rust projectiles draw a TrailRenderer (arrows: time 0.1 s, width 0.0797 m tapering to 0, white, alpha
    0 at the head to 1 by a quarter of its length; nails 0.05 m), read from Rust's assetscenes bundle. BO3 has no trail
    renderer, so this writes a geometry trail effect from the user's own stock fx\\smoke\\fx_smk_white_md_geotrail.efx
    (the effect format is plain text): lifetime = Rust's time, width = Rust's width in inches tapering to 0 over the
    lifetime, white, Rust's alpha ramp, no drift, the plain laser trail material, an element every 10 ms. Written to
    the stage's fx_raw\\bo3_rust\\; the install copies it to <BO3>\\share\\raw\\fx\\bo3_rust\\. Returns the fx name."""
    import re as _re
    src = (bo3 / "share" / "raw" / "fx" / "smoke" / "fx_smk_white_md_geotrail.efx").read_text(encoding="latin-1")
    w_in = float(trail["width_m"]) * 39.37
    ms = int(round(float(trail.get("time_s", 0.1)) * 1000))

    def graph(key, scale, rows):
        body = "\n".join(f"\t\t\t{' '.join(f'{x:g}' for x in r)}" for r in rows)
        return f"\t{key} {scale:g}\n\t{{\n\t\t{{\n{body}\n\t\t}}\n\t\t{{\n{body}\n\t\t}}\n\t}};"

    def put(text, key, new):
        m = _re.search(r"\t" + key + r" [^\n]*\n\t\{\n.*?\n\t\};", text, _re.S)
        if not m:
            raise SystemExit(f"trail efx template: no {key}")
        return text[:m.start()] + new + text[m.end():]
    t = src.replace("lifeSpanMsec 6000 0;", f"lifeSpanMsec {ms} 0;").replace("spawnLooping 100 0;", "spawnLooping 10 0;")
    t = t.replace("editorFlags looping useRandAlpha useRandSize0 useRandVel1 absVel1;", "editorFlags looping;")
    for k in ("velGraph1X", "velGraph1Y", "velGraph1Z"):
        t = put(t, k, graph(k, 0, [(0, 0), (1, 0)]))
    t = put(t, "sizeGraph0", graph("sizeGraph0", w_in, [(0, 1), (1, 0)]))
    t = put(t, "colorGraph", graph("colorGraph", 1, [(0, 1, 1, 1), (1, 1, 1, 1)]))
    t = put(t, "alphaGraph", graph("alphaGraph", 1, [(0, 0), (0.25, 1), (1, 1)]))
    t = t.replace('"gfx_smk_trail_billow_lit_no_grf"', '"gfx_trail_laser_lit"').replace("trailSplitDist 24;", "trailSplitDist 4;")
    out = stage / "fx_raw" / "bo3_rust" / f"fx_{name}_trail.efx"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(t, encoding="latin-1", newline="\r\n")
    print(f"   TRAILFX26: {out.name}: {ms} ms, width {w_in:.2f} in tapering to 0, white, alpha 0 -> 1 by 25%")
    return f"bo3_rust/fx_{name}_trail"


# ------------------------------------------------------------------ EXPLOSIONFX
# Rust's explosion prefabs (rocket_explosion, 40mm_he_explosion) as BO3 effects, generated here from the Rust data
# tools/extract_rust_fx.py writes to reference/rust/_fx (explosions.json + the sheets' textures, never in git).
# Stock templates, all read from the user's Mod Tools at build time:
#   materials/images: texture_assets\gfx.gdt (Effect category), FX_TEMPLATES below
#   effect elements: share\raw\fx\explosions\fx_exp_generic_aerial_lg.efx (its "exp_smk_core_2" billboard element)
# Unit choices (stated once, not tuned per gun):
#   size: Rust startSize is the quad's full width (m) = the BO3 sprite size (in) (build 24 used half: "tiny")
#   gravity: an efx's gravity is a percentage of the game's 800 in/s^2 (stock values run 0..100)
#   velocity graphs: in/s = value x scale (stock keeps values in -0.5..0.5, so scale = 2 x the top speed)
#   emission: Rust _EmissionScale x FX_EMISSIVE_UNIT -> scaleRGB (BO3's stock flames use 256 where Rust's use 4)
#   images are premultiplied (BO3's effect blend is src + dst x (1 - a): alpha 0 with colour is additive, as the
#   stock fxt_debris_embers.tif shows)
FX_TEMPLATES = {"emissive": "gfx_fire_flame_base_1_anim_em", "lit": "gfx_smk_billow_sm_anim_lit",
                "distortion": "gfx_distort_ring_hvy"}
FX_EMISSIVE_UNIT = 64.0
FX_GDT: dict[str, tuple[str, str, dict]] = {}  # every generated fx image/material -> source_data/rust_fx.gdt


def _fx_curve_eval(keys, t):
    """Linear through Unity curve keys [(t, v)] (exported rounded), clamped at the ends."""
    if not keys:
        return 1.0
    if t <= keys[0][0]:
        return keys[0][1]
    for (t0, v0), (t1, v1) in zip(keys, keys[1:]):
        if t <= t1:
            return v0 + (v1 - v0) * ((t - t0) / (t1 - t0) if t1 > t0 else 0.0)
    return keys[-1][1]


def _fx_range(c, default=0.0):
    """Unity MinMaxCurve -> (lo, hi): mode 0 constant (scalar), 3 random between two constants (min..scalar),
    1/2 curves (scalar x the curve's first value)."""
    if not isinstance(c, dict):
        return default, default
    m, s = c.get("mode"), float(c.get("scalar") or 0.0)
    if m == 3:
        lo = float(c.get("min") or 0.0)
        return min(lo, s), max(lo, s)
    if m in (1, 2) and c.get("curve"):
        return s * c["curve"][0][1], s * c["curve"][0][1]
    return s, s


def _fx_curve_scaled(c, t):
    """A MinMaxCurve's value at t (curves: scalar x curve(t); constants: the constant)."""
    if not isinstance(c, dict):
        return None
    if c.get("mode") in (1, 2) and c.get("curve"):
        return float(c["scalar"]) * _fx_curve_eval(c["curve"], t)
    return _fx_range(c)[1]


def _fx_grad(g, t):
    """Unity Gradient {'color': [(t, r, g, b)], 'alpha': [(t, a)]} at t -> (r, g, b, a)."""
    if not g:
        return 1.0, 1.0, 1.0, 1.0
    cols = g.get("color") or [(0, 1, 1, 1)]
    rgb = [_fx_curve_eval([(k[0], k[1 + i]) for k in cols], t) for i in range(3)]
    return (*rgb, _fx_curve_eval([tuple(k) for k in (g.get("alpha") or [(0, 1)])], t))


def _fx_colour_curves(s, mat):
    """Two (min, max) colour-over-life curves [(t, r, g, b, a)]: start colour x colour over lifetime x the material's
    _TintColor alpha (Rust's VertexLit/Additive particle shaders multiply it in). With _ApplyColorToEmission 0 an
    emissive material's rgb stays white (Rust doesn't tint its emission, only fades it)."""
    sc, cl = s.get("startColor") or {}, s.get("colorOverLife")
    fl = mat.get("floats") or {}
    tint_a = float(((mat.get("colors") or {}).get("_TintColor") or {}).get("a", 1.0))
    no_tint = fl.get("_ApplyColorToEmission") == 0.0 and fl.get("_EmissionScale", 0) > 0
    if sc.get("mode") == 2:
        starts = [sc.get("minColor") or [1, 1, 1, 1], sc.get("maxColor") or [1, 1, 1, 1]]
    else:
        starts = [sc.get("maxColor") or [1, 1, 1, 1]] * 2
    grads = [None, None]
    if cl:
        grads = [cl.get("min") if cl.get("mode") == 3 else cl.get("max"), cl.get("max")]
    out = []
    for st, gr in zip(starts, grads):
        ts = sorted({0.0, 1.0} | {round(k[0], 3) for k in ((gr or {}).get("color") or [])}
                    | {round(k[0], 3) for k in ((gr or {}).get("alpha") or [])})
        rows = []
        for t in ts:
            r, g, b, a = _fx_grad(gr, t)
            col = (1.0, 1.0, 1.0) if no_tint else (st[0] * r, st[1] * g, st[2] * b)
            rows.append((t, *[min(max(x, 0.0), 1.0) for x in col], min(max(st[3] * a * tint_a, 0.0), 1.0)))
        out.append(rows)
    return out


def _fx_speed_profile(s, v0):
    """Speed (m/s) over normalised life for a particle launched at v0: Rust's drag (exp(-drag t)) and, when it
    dampens, its limit-velocity curve (speed clamped to it). Uses the mean lifetime."""
    life = sum(_fx_range(s.get("lifetime"), 1.0)) / 2
    lv = s.get("limitVelocity") or {}
    drag = sum(_fx_range(lv.get("drag"))) / 2 if lv else 0.0
    damp = float(lv.get("dampen") or 0.0) if lv else 0.0
    rows = []
    for i in range(9):
        t = i / 8
        v = v0 * math.exp(-drag * t * life)
        if damp > 0.0 and lv.get("magnitude"):
            lim = _fx_curve_scaled(lv["magnitude"], t)
            if lim is not None and lim > 0:
                v = min(v, lim)
        rows.append((t, v))
    return rows


def _fx_material(s, gfx, stage, mod_name, tex_dir, zone):
    """The BO3 effect material for one Rust particle system's renderer material (None: not drawn as a sprite).
    Rust 6-point lit + emission map -> emissive (emission + the dark base colour, masked by the base alpha);
    Additive -> emissive with alpha 0; VertexLit/6-point without emission -> lit blend; Refraction -> distortion."""
    import numpy as np
    from PIL import Image
    m = (s.get("materials") or [{}])[0]
    if not m.get("textures") or m.get("name") == "Default-ParticleSystem":
        return None
    tx = {t["slot"]: t for t in m["textures"]}

    def load(slot):
        t = tx.get(slot)
        if not t:
            return None
        f = next(iter(sorted(tex_dir.glob(f"{t['name']} @{t['pathid']}.png"))), None)
        if f is None:
            raise SystemExit(f"EXPLOSIONFX: {t['name']} (pathid {t['pathid']}) not in {tex_dir}; run tools/extract_rust_fx.py")
        return np.asarray(Image.open(f).convert("RGBA")).astype(np.float32) / 255.0
    sheet = s.get("sheet") or {}
    cols, rows = (int(sheet.get("tilesX") or 1), int(sheet.get("tilesY") or 1)) if sheet.get("enabled") else (1, 1)
    shader = (m.get("shader") or "").lower()
    fl = m.get("floats") or {}
    name = "rust_fx_" + re.sub(r"[^a-z0-9]+", "_", m["name"].lower()).strip("_")
    # no material zone line: the fx pulls it in with its effect usage ("ei/..."); a zone line builds it as a plain
    # material too, which needs techniques (depth prepass, unlit) the effect techsets don't have: shader error
    if name in FX_GDT:
        return name
    base = load("_MainTex")
    if "refraction" in shader:
        # Rust refracts through its ring: the ring mask's gradient as the distortion offset (0.5 = none), mask as alpha
        msk = base[..., :3].max(-1)
        gy, gx = np.gradient(msk)
        n = max(float(np.abs(np.stack([gx, gy])).max()), 1e-6)
        out = np.stack([0.5 - 0.5 * gx / n, 0.5 - 0.5 * gy / n, np.full_like(msk, 0.5), msk], -1)
        kind, extra = "distortion", {}
    elif "additive" in shader:
        out = np.concatenate([base[..., :3] * base[..., 3:], np.zeros_like(base[..., :1])], -1)
        kind, extra = "emissive", {"scaleRGB": f"{FX_EMISSIVE_UNIT:g}"}
    elif fl.get("_EmissionScale", 0) > 0 and "_EmissionMap" in tx:
        em, e = load("_EmissionMap"), float(fl["_EmissionScale"])
        a = base[..., 3:]
        out = np.concatenate([np.clip((em[..., :3] + base[..., :3] / e) * a, 0, 1), a], -1)
        kind, extra = "emissive", {"scaleRGB": f"{e * FX_EMISSIVE_UNIT:g}"}
    else:
        a = base[..., 3:]
        out = np.concatenate([base[..., :3] * a, a], -1)
        kind, extra = "lit", {}
    d = stage / "images" / "fx"
    d.mkdir(parents=True, exist_ok=True)
    out, cols, rows = _fx_pow2_atlas(out, cols, rows)
    Image.fromarray((out * 255 + 0.5).astype(np.uint8), "RGBA").save(d / f"{name}.tif", compression="tiff_lzw")
    tmat = FX_TEMPLATES[kind]
    atlas = {"textureAtlasColumnCount": str(cols), "textureAtlasRowCount": str(rows)}
    img = clone(gfx, gfx[tmat]["fields"]["colorMap"], {"baseImage": gdt_path(f"mods\\{mod_name}\\images\\fx\\{name}.tif"),
                                                       "mipBase": "1", **atlas}, "fx image")
    FX_GDT[f"i_{name}"] = (f"i_{name}", "image.gdf", img)
    FX_GDT[name] = (name, "material.gdf", clone(gfx, tmat, {"colorMap": f"i_{name}", **atlas, **extra}, "fx material"))
    return name


def _fx_pow2(n):
    return 1 << max(int(n) - 1, 0).bit_length()


def _fx_pow2_atlas(img, cols, rows):
    """BO3 effect atlases must be a power of 2 on both axes (linker: "is a 6 x 7 atlas, which is not a power of 2"):
    Rust's frames, in order, into a power-of-2 grid of power-of-2 cells (each frame resampled to the cell; both
    engines stretch a frame over the quad, so the cell's aspect doesn't matter). The element plays only the first
    cols x rows entries (atlasEntryCount). Returns (image, grid cols, grid rows)."""
    import numpy as np
    from PIL import Image
    n = cols * rows
    h, w = img.shape[:2]
    fw, fh = w // cols, h // rows
    cw, ch = _fx_pow2(fw) // (2 if _fx_pow2(fw) > fw else 1), _fx_pow2(fh) // (2 if _fx_pow2(fh) > fh else 1)
    gc = _fx_pow2(cols)
    gr = _fx_pow2(-(-n // gc))
    if (gc, gr, cw, ch) == (cols, rows, fw, fh):
        return img, cols, rows
    out = np.zeros((gr * ch, gc * cw, 4), np.float32)
    for i in range(n):
        r, c = divmod(i, cols)
        fr = img[r * fh:(r + 1) * fh, c * fw:(c + 1) * fw]
        if (fw, fh) != (cw, ch):
            fr = np.stack([np.asarray(Image.fromarray(fr[..., k]).resize((cw, ch), Image.LANCZOS)) for k in range(4)], -1)
        R, C = divmod(i, gc)
        out[R * ch:(R + 1) * ch, C * cw:(C + 1) * cw] = np.clip(fr, 0, 1)
    return out, gc, gr


def _fx_graph(key, scale, curves):
    """An efx graph block: two curves of rows (t, v...)."""
    body = []
    for c in curves:
        body += ["\t\t{"] + [f"\t\t\t{' '.join(f'{x:.6g}' for x in r)}" for r in c] + ["\t\t}"]
    return f"\t{key} {scale:.6g}\n\t{{\n" + "\n".join(body) + "\n\t};"


def _fx_put(text, key, new):
    m = re.search(r"\t" + key + r" [^\n]*\n\t\{\n.*?\n\t\};", text, re.S)
    if not m:
        raise SystemExit(f"EXPLOSIONFX: efx template has no {key} graph")
    return text[:m.start()] + new + text[m.end():]


def _fx_set(text, key, value):
    new, n = re.subn(r"(?m)^\t" + key + r"\b[^\n]*;$", f"\t{key} {value};".replace(" ;", ";"), text, count=1)
    if not n:
        raise SystemExit(f"EXPLOSIONFX: efx template has no {key}")
    return new


def _fx_element(tmpl, s, mat, idx):
    """One Rust particle system -> one one-shot billboard element, cloned from the stock template element."""
    life = _fx_range(s.get("lifetime"), 1.0)
    size = _fx_range(s.get("size"), 1.0)
    speed = _fx_range(s.get("speed"), 0.0)
    grav = _fx_range(s.get("gravity"), 0.0)
    rot = _fx_range(s.get("startRotation"), 0.0)
    cnt = _fx_range((s.get("bursts") or [[0, {"mode": 0, "scalar": 1}]])[0][1], 1.0)
    shape = s.get("shape") or {}
    sphere = shape.get("type") == 0
    rad = float((shape.get("radius") or {}).get("value") or 0.0) * IN_PER_M
    ang = math.radians(float(shape.get("angle") or 0.0))
    sol = s.get("sizeOverLife")
    sol_t = sorted({0.0, 1.0} | {k[0] for k in ((sol or {}).get("curve") or [])})

    def solv(t):
        return _fx_curve_scaled(sol, t) if sol else 1.0
    half = [x * IN_PER_M for x in size]
    smax = max(half[1] * max(solv(t) for t in sol_t), 0.01)
    size_curves = [[(t, half[0] * solv(t) / smax) for t in sol_t], [(t, half[1] * solv(t) / smax) for t in sol_t]]
    vmax = max(speed[1], 1e-3) * IN_PER_M
    vc = [[(t, v * IN_PER_M / (2 * vmax)) for t, v in _fx_speed_profile(s, v0)] for v0 in speed]
    zero = [[(0, 0), (1, 0)], [(0, 0), (1, 0)]]
    sheet = s.get("sheet") or {}
    behav = "startFixed"
    if sheet.get("enabled"):
        behav = ("startRandom" if (sheet.get("startFrame") or {}).get("mode") == 3 else "startFixed") + " playOverLife loopOnlyNTimes"
    colours = _fx_colour_curves(s, (s.get("materials") or [{}])[0])
    leaf = re.sub(r"[^a-z0-9]+", "_", s["path"].split("/")[-1].lower()).strip("_")
    t = tmpl
    t = _fx_set(t, "name", f'"{idx:02d}_{leaf}"')
    t = _fx_set(t, "editorFlags", "useRandColor useRandAlpha useRandSize0 useRandVel0 modColorByAlpha absVel1")
    t = _fx_set(t, "flags", "spawnRelative " + ("spawnOffsetSphere runRelToOffset" if sphere else "spawnOffsetNone runRelToSpawn") + " drawPastFog")
    t = _fx_set(t, "spawnOneShot", f"{int(round(cnt[0]))} {int(round(cnt[1] - cnt[0]))}")
    t = _fx_set(t, "lifeSpanMsec", f"{int(round(life[0] * 1000))} {int(round((life[1] - life[0]) * 1000))}")
    t = _fx_set(t, "spawnOffsetRadius", f"0 {rad:.4g}" if sphere else "0 0")
    t = _fx_set(t, "spawnFrustumCullRadius", f"{max(smax * 2, 100):.0f}")
    t = _fx_set(t, "initialRot", f"{math.degrees(rot[0]):.4g} {math.degrees(rot[1] - rot[0]):.4g}")
    g_pct = 9.81 * IN_PER_M / 800 * 100
    t = _fx_set(t, "gravity", f"{grav[0] * g_pct:.4g} {(grav[1] - grav[0]) * g_pct:.4g}")
    t = _fx_set(t, "atlasBehavior", behav)
    t = _fx_set(t, "atlasFps", "0")
    if sheet.get("enabled"):
        nfr = int(sheet.get("tilesX") or 1) * int(sheet.get("tilesY") or 1)
        if nfr != _fx_pow2(sheet.get("tilesX") or 1) * _fx_pow2(-(-nfr // _fx_pow2(sheet.get("tilesX") or 1))):
            t = _fx_set(t, "atlasEntryCount", str(nfr))  # Rust's frames only, not the pow-2 grid's empty cells
    if sphere:  # radial: X runs along the spawn offset's direction
        t = _fx_put(t, "velGraph0X", _fx_graph("velGraph0X", 2 * vmax, vc))
        t = _fx_put(t, "velGraph0Y", _fx_graph("velGraph0Y", 0, zero))
        t = _fx_put(t, "velGraph0Z", _fx_graph("velGraph0Z", 0, zero))
    else:  # cone about the effect's up axis (PlayFX's default up is world up), Rust's cone angle as the side spread
        sp = math.sin(ang)
        side = [[(x, v * sp) for x, v in vc[1]], [(x, -v * sp) for x, v in vc[1]]]
        t = _fx_put(t, "velGraph0X", _fx_graph("velGraph0X", 2 * vmax, side))
        t = _fx_put(t, "velGraph0Y", _fx_graph("velGraph0Y", 2 * vmax, side))
        t = _fx_put(t, "velGraph0Z", _fx_graph("velGraph0Z", 2 * vmax, [[(x, v * math.cos(ang)) for x, v in c] for c in vc]))
    for k in ("velGraph1X", "velGraph1Y", "velGraph1Z", "rotGraph"):
        t = _fx_put(t, k, _fx_graph(k, 0, zero))
    t = _fx_put(t, "sizeGraph0", _fx_graph("sizeGraph0", smax, size_curves))
    t = _fx_put(t, "sizeGraph1", _fx_graph("sizeGraph1", smax, size_curves))
    t = _fx_put(t, "scaleGraph", _fx_graph("scaleGraph", 1, [[(0, 1), (1, 1)], [(0, 1), (1, 1)]]))
    t = _fx_put(t, "colorGraph", _fx_graph("colorGraph", 1, [[r[:4] for r in c] for c in colours]))
    t = _fx_put(t, "alphaGraph", _fx_graph("alphaGraph", 1, [[(r[0], r[4]) for r in c] for c in colours]))
    t = re.sub(r"\telemSpawnSound\n\t\{\n.*?\n\t\};", "\telemSpawnSound\n\t{\n\t};", t, flags=re.S)
    t = re.sub(r"\tbillboardSprite\n\t\{\n.*?\n\t\};", f'\tbillboardSprite\n\t{{\n\t\t"{mat}"\n\t}};', t, flags=re.S)
    return t, rad + smax + vmax * life[1]


def write_explosion_fx(bo3: Path, stage: Path, mod_name: str, wname: str, key: str) -> tuple[str, list[str]]:
    """EXPLOSIONFX: Rust's explosion prefab <key> (reference/rust/_fx/explosions.json) -> fx_raw/bo3_rust/
    fx_<wname>_explosion.efx + its images (images/fx) and materials (source_data/rust_fx.gdt). Every drawn sprite
    system becomes a one-shot billboard element with Rust's burst count, lifetime, start size x size over lifetime,
    start speed (radial for Rust's sphere shapes, up a cone for its cone shapes) with its drag/limit-velocity,
    gravity, start rotation, colour/alpha over lifetime and texture sheet. Not converted yet: the mesh debris (Rust
    renders gib meshes), the ground dust Rust's collision raycasters spawn where they hit, and Rust's sheet timing
    curves (BO3 plays a sheet evenly over the life). Returns (fx name, zone lines)."""
    data = REPO / "reference" / "rust" / "_fx" / "explosions.json"
    if not data.exists():
        raise SystemExit(f"EXPLOSIONFX: {data} missing; run python tools/extract_rust_fx.py")
    ex = json.loads(data.read_text())
    if key not in ex:
        raise SystemExit(f"EXPLOSIONFX: no '{key}' in {data} (have {', '.join(ex)})")
    gfx = parse_gdt(bo3 / "texture_assets" / "gfx.gdt")
    src = (bo3 / "share" / "raw" / "fx" / "explosions" / "fx_exp_generic_aerial_lg.efx").read_text(encoding="latin-1")
    first = src.rfind("\n{\n", 0, src.index("\tname "))
    head = src[:first + 1]  # header + the element list's opening brace, as the stock file has it
    i = src.index('name "exp_smk_core_2"')
    tmpl = src[src.rfind("\n{\n", 0, i) + 1: src.index("\n}\n", i) + 2]
    zone, elems, reach, notes = [], [], 100.0, []
    for s in ex[key]["systems"]:
        parts = s["path"].split("/")
        if any(p.startswith("Raycasters") for p in parts):
            if not parts[-1].startswith("Raycasters"):
                notes.append(f"{parts[-1]} (on ground hit)")
            continue
        if s.get("render_mode") == 4:
            notes.append(f"{parts[-1]} (mesh)")
            continue
        if "refraction" in ((s.get("materials") or [{}])[0].get("shader") or "").lower():
            notes.append(f"{parts[-1]} (refraction: drew as a black ring)")
            continue
        mat = _fx_material(s, gfx, stage, mod_name, data.parent / "textures", zone)
        if not mat:
            continue
        el, r = _fx_element(tmpl, s, mat, len(elems))
        elems.append(el)
        reach = max(reach, r)
    b = f"{reach:.0f}"
    head = _fx_set(head, "efBoundingBoxMin", f"-{b} -{b} -{b}")
    head = _fx_set(head, "efBoundingBoxMax", f"{b} {b} {b}")
    out = stage / "fx_raw" / "bo3_rust" / f"fx_{wname}_explosion.efx"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(head + "\n\n" + "\n\n".join(elems), encoding="latin-1", newline="\r\n")
    gdir = stage / "source_data"
    gdir.mkdir(parents=True, exist_ok=True)
    (gdir / "rust_fx.gdt").write_text(gdt_text(list(FX_GDT.values())), encoding="latin-1", newline="")
    print(f"   EXPLOSIONFX: {out.name}: {len(elems)} elements from Rust {ex[key]['prefab'].split('/')[-1]}"
          + (f"; not yet: {', '.join(notes)}" if notes else ""))
    return f"bo3_rust/fx_{wname}_explosion", sorted(set(zone))


def view_muzzle(xdir: Path, name: str, pj: dict) -> list | None:
    """MUZZLE26: where the first-person gun's muzzle is drawn, as a point in the player's view (BO3 inches: forward,
    left, up from the eye) placed so the WORLD camera shows it on the muzzle's pixel: tag_flash of the built hip idle
    (frame 0) and of the full ADS pose (idle + ads_up's last frame, as BO3 layers them), its left/up offsets scaled by
    tan(world hfov / 2) / tan(viewmodel hfov / 2) (BO3 draws the gun with its own viewmodel camera). The server's
    GetTagOrigin("tag_flash") is the third-person gun (24 cm low, 21 cm right at hip), which is why drawn projectiles
    had been moved to the eye (DRAWPATH25)."""
    import math
    sk_p, idle_p, up_p = (xdir / f"{name}_skeleton.xmodel_bin", xdir / f"vm_{name}_idle.xanim_bin",
                          xdir / f"vm_{name}_ads_up.xanim_bin")
    if not (sk_p.exists() and idle_p.exists()):
        return None
    from rust_viewmodel import pose_mat, compose, invert
    sk = xbin.read_xmodel(sk_p)
    names = [b["name"] for b in sk["bones"]]
    if "tag_flash" not in names:
        return None
    par = [b["parent"] for b in sk["bones"]]
    bindw = [pose_mat(b) for b in sk["bones"]]

    def world(layers):  # BO3 layering: a layer's parts override; a part's parent from that layer, else the bind
        local = [compose(invert(bindw[p]), bindw[i]) if p >= 0 else bindw[i] for i, p in enumerate(par)]
        for a, fi in layers:
            pw = {a["parts"][int(k)]["name"]: pose_mat(v) for k, v in a["frames"][fi]["parts"].items()} \
                if isinstance(a["frames"][fi]["parts"], dict) else \
                {a["parts"][k]["name"]: pose_mat(v) for k, v in enumerate(a["frames"][fi]["parts"])}
            for n, wp in pw.items():
                if n in names:
                    i = names.index(n); p = par[i]
                    pn = names[p] if p >= 0 else None
                    pa = pw[pn] if pn in pw else (bindw[p] if p >= 0 else None)
                    local[i] = compose(invert(pa), wp) if pa else wp
        w_ = [None] * len(names)
        for i, p in enumerate(par):
            w_[i] = compose(w_[p], local[i]) if p >= 0 else local[i]
        return w_[names.index("tag_flash")][1]
    idle = xbin.read_xanim(idle_p)
    hip = world([(idle, 0)])
    ads = hip
    if up_p.exists():
        up = xbin.read_xanim(up_p)
        ads = world([(idle, 0), (up, len(up["frames"]) - 1)])
    asp = float(pj.get("aspect", 1.7778))
    wf = float(pj.get("bo3_world_fov", 80.0))  # cg_fov: horizontal FOV of a 4:3 screen (BO3 is Hor+)
    w_half = math.atan(math.tan(math.radians(wf / 2)) * asp / (4.0 / 3.0))
    out = []
    for p_, vm in ((hip, pj.get("bo3_hip_vm_hfov", 75.0)), (ads, pj.get("bo3_ads_vm_hfov", 67.0))):
        k = math.tan(w_half) / math.tan(math.radians(float(vm) / 2))
        out.append((round(p_[0], 3), round(p_[1] * k, 3), round(p_[2] * k, 3)))
    return out


def gsc_value(v) -> str:
    if isinstance(v, tuple):
        return "( " + ", ".join(gsc_float(x) for x in v) + " )"
    if isinstance(v, list):
        return "array( " + ", ".join(gsc_value(x) for x in v) + " )"
    return f'"{v}"' if isinstance(v, str) else gsc_float(v)


def gsc_float(v) -> str:
    s = f"{float(v):g}"
    return s if any(c in s for c in ".e") else s + ".0"


def hit_multipliers(names: list[str]) -> dict:
    """HEADSHOTS28: per Rust gun (head, chest, abdomen) from mod/bo3_hit_multipliers.json through mod/weapon_map.json:
    the multipliers of the BO3 gun it replaces (wall mappings first, then box-only, first known), else the median of
    the known BO3 guns of its class; explosives none. Returns {name: (head, chest, abdomen, how)}."""
    import statistics
    hm = json.loads((MOD_SRC / "bo3_hit_multipliers.json").read_text(encoding="utf-8"))
    known = hm["weapons"]
    wm = json.loads((MOD_SRC / "weapon_map.json").read_text(encoding="utf-8"))
    bo3 = {k: v for k, v in wm["bo3_weapons"].items() if not k.startswith("_")}
    rg = wm.get("rust_guns", {})
    rust_cls = {"rifle": "ar", "smg": "smg", "mg": "lmg", "sniper": "sniper", "shotgun": "shotgun", "pistol": "pistol",
                "launcher": "launcher"}
    special = {"rust_crossbow": "sniper", "rust_nailgun": "smg"}

    def bo3_cls(k):
        return k.split("_")[0]

    def vals(e):
        return (float(e.get("head", 1)), float(e.get("chest", 1)), float(e.get("abdomen", 1)))
    out = {}
    for g in names:
        reps = [k for k, v in bo3.items() if v.get("rust") == g]
        order = [k for k in reps if bo3[k].get("wall") is not False] + [k for k in reps if bo3[k].get("wall") is False]
        hit = next((k for k in order if k in known), None)
        if hit:
            out[g] = (*vals(known[hit]), f"{known[hit]['bo3']} ({hit})")
            continue
        cls = special.get(g) or (bo3_cls(order[0]) if order else rust_cls.get((rg.get(g) or {}).get("class", ""), ""))
        if cls == "launcher":
            out[g] = (1.0, 1.0, 1.0, "explosive: none")
            continue
        same = [vals(e) for k, e in known.items() if bo3_cls(k) == cls]
        if not same:
            if cls == "pistol":
                out[g] = (float(hm.get("_pistol_default", 6.0)), 1.0, 1.0, "pistol default (L-CAR 9)")
            else:
                out[g] = (1.0, 1.0, 1.0, "no known BO3 gun")
            continue
        out[g] = tuple(statistics.median(v[i] for v in same) for i in range(3)) + (f"median of known BO3 {cls} guns",)
    return out


def write_data_gsh(weapons: list[dict], out: Path) -> None:
    """Generated GSC (#insert'd by our scripts): weapon defs, wall buy map and recoil, from mod/weapons/*.json and
    the Rust extraction. Compile-time data, so nothing depends on string tables loading at runtime."""
    L = ["// Generated by tools/build.py. Do not edit; change mod/weapons/*.json instead.", "",
         "function get_rust_weapon_defs()", "{", "\tdefs = [];"]
    for w in weapons:
        z = w["zm"]
        L += ["\td = [];", f'\td["name"] = "{w["name"]}";', f'\td["cost"] = {int(z.get("cost", 500))};',
              f'\td["in_box"] = {"true" if z.get("in_box") else "false"};', f'\td["vo"] = "{z.get("vo", "rifle")}";',
              "\tdefs[defs.size] = d;"]
    L += ["\treturn defs;", "}", "", "function get_rust_wall_map()", "{", "\tmap = [];"]
    for w in weapons:
        for wall in w["zm"].get("walls", []):
            L.append(f'\tmap["{wall}"] = "{w["name"]}";')
    # Recoil: Rust's classic profile (with its spray pattern where Rust has one) and the newer "nopattern" profile
    # (Rust's newRecoilOverride), picked in game by the dvar bo3_rust_recoil_style (_bo3_rust_recoil.gsc).
    for fn, key in (("get_rust_recoil_table", "recoil"), ("get_rust_recoil_table_new", "recoil_new")):
        L += ["\treturn map;" if fn == "get_rust_recoil_table" else "\treturn t;", "}", "", f"function {fn}()", "{", "\tt = [];"]
        for w in weapons:
            L.append(f'\tt["{w["name"]}"] = array( ' + ", ".join(gsc_float(v) for v in w[key]) + " );")
    L += ["\treturn t;", "}", "", "function get_rust_recoil_patterns()", "{", "\tt = [];"]
    for w in weapons:
        if w.get("recoil_pattern"):
            L.append(f'\tt["{w["name"]}"] = array( ' + ", ".join(gsc_float(v) for v in w["recoil_pattern"]) + " );")
    L += ["\treturn t;", "}", "", "function get_rust_projectile_table()", "{", "\tt = [];"]
    for w in weapons:
        if w.get("projectile"):
            L.append(f'\tt["{w["name"]}"] = array( ' + ", ".join(gsc_value(v) for v in w["projectile"]) + " );")
    L += ["\treturn t;", "}", "", "function get_rust_melee_table()", "{", "\tt = [];"]
    for w in weapons:
        if w.get("melee"):
            L.append(f'\tt["{w["name"]}"] = array( ' + ", ".join(gsc_value(v) for v in w["melee"]) + " );")
    L += ["\treturn t;", "}", "", "function get_rust_spinup_table()", "{", "\tt = [];"]  # SPINUP2
    for w in weapons:
        if w.get("spinup"):
            L.append(f'\tt["{w["name"]}"] = array( ' + ", ".join(gsc_float(v) for v in w["spinup"]) + " );")
    L += ["\treturn t;", "}", "", "function get_rust_semi_table()", "{", "\tt = [];"]  # SEMIFIRE27
    for w in weapons:
        if w.get("semi"):
            L.append(f'\tt["{w["name"]}"] = {gsc_float(w["semi"])};')
    L += ["\treturn t;", "}", "", "function get_rust_hitmult_table()", "{", "\tt = [];"]  # HEADSHOTS28
    _hm = hit_multipliers([w["name"] for w in weapons])
    print("\n[headshots] BO3 zombies location multipliers per Rust gun (head / chest / abdomen; Rust head):")
    for w in weapons:
        h, c, a, how = _hm[w["name"]]
        try:
            rh = float((json.loads((MOD_SRC / "weapons" / f"{w['name']}.json").read_text(encoding="utf-8")).get("fields")
                        or {}).get("locHead", 1.1))
        except (OSError, ValueError):
            rh = 1.1
        # "rust" mode keeps the head x1.1 the guns had before HEADSHOTS28 (the cloned AP9 GDT's locHead; the
        # weapon jsons don't set one)
        L.append(f'\tt["{w["name"]}"] = array( {gsc_float(h)}, {gsc_float(c)}, {gsc_float(a)}, {gsc_float(rh)} );')
        print(f"   {w['name']:15s} head x{h:g}  chest x{c:g}  abdomen x{a:g}   (Rust head x{rh:g})  from {how}")
    L += ["\treturn t;", "}", "", "function get_rust_muzzle_table()", "{", "\tt = [];"]  # MUZZLE26
    for w in weapons:
        if w.get("muzzle"):
            L.append(f'\tt["{w["name"]}"] = ' + gsc_value(list(w["muzzle"])) + ";")
    L += ["\treturn t;", "}", ""]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\r\n".join(L), encoding="latin-1", newline="")
    # models _bo3_rust_projectile.gsc SetModels: a script model must be #precache'd (and in the zone) or it draws nothing
    pm = sorted({w["projectile"][17] for w in weapons if w.get("projectile")} - {"tag_origin"})
    pfx = sorted({w["projectile"][i] for w in weapons if w.get("projectile") for i in (23, 31, 33)
                  if len(w["projectile"]) > i} - {""})
    (out.parent / "_bo3_rust_projectile_models.gsh").write_text(
        "\r\n".join(["// Generated by tools/build.py: #precache for every projectile model (mod/weapons/*.json projectile.model)."]
                    + [f'#precache( "model", "{m}" );' for m in pm]
                    + [f'#precache( "fx", "{f}" );' for f in pfx]) + "\r\n", encoding="latin-1", newline="")


def find_wav(ref: Path, stem: str) -> Path:
    hits = sorted((ref / "audio").glob(f"{stem} @*.wav")) or sorted((ref / "audio").glob(f"{stem}*.wav"))
    if not hits:
        raise SystemExit(f"no {stem}*.wav in {ref / 'audio'}")
    return hits[0]


def build_sounds(w: dict, ref: Path, bo3: Path, stage: Path, mod_name: str, rust_report: dict | None = None) -> dict:
    """Mix Rust sounds into one WAV per BO3 sound event, write aliases, return GDT sound field overrides."""
    import sounds
    name, cfg = w["name"], w["sounds"]
    out = stage / "sound_assets" / name
    rows = []  # (alias, wav path, is_player)
    def rel(p: Path) -> str:
        return f"..\\mods\\{mod_name}\\" + str(p.relative_to(stage)).replace("/", "\\")

    # gunshot: each variant = its layers mixed; same alias name on each = random pick
    fire = cfg["fire"]
    for v in fire["variants"]:
        layers = [(find_wav(ref, stem.format(n=v)), float(off), float(gain)) for stem, off, gain in fire["layers"]]
        for who, ch in (("plr", 2), ("npc", 1)):
            p = out / f"fire_{who}_{v}.wav"
            sounds.mix(layers, p, channels=ch)
            rows.append((f"{name}_fire_{who}", p, who == "plr"))

    # RELOADSOUND: every reload slot's sound from its anim's own Rust events (times scaled like BO3 plays the anim),
    # played by the reload xanim's sndnt# notetrack; replaces the hand-written sounds.reloads / AP9 notetracks
    import unity_anim as U
    ra = w.get("rust_anims") or {}
    stems_ = {f.name.split(" @")[0].rsplit(".", 1)[0] for f in (ref / "audio").glob("*.wav")}
    played = set()
    _slot_layers = []  # RAISESOUND2
    for field, event, tf in SOUND_SLOTS:  # SLOTSOUND
        an_ = (ra.get("gdt_anims") or {}).get(field)
        vm_ = f"vm_{name}_{an_}" if an_ else None
        if not vm_ or not rust_report or vm_ not in (rust_report.get("events") or {}) or vm_ in played:
            continue
        alen = (rust_report["anims"].get(vm_) or {}).get("length") or 0.0
        if alen <= 0:
            continue
        k = 1.0  # SLOTSOUND: slot anims are baked in real time (RUSTSTATE) and BO3 cuts at the slot time
        layers = []
        for t, ev in rust_report["events"][vm_]:
            st_ = U.resolve_sound(ev, stems_, ra.get("event_sounds"))
            if st_:
                layers.append((find_wav(ref, st_), t * k, 1.0))
        if not layers:
            print(f"   {event}: no Rust sound events in {vm_}")
            continue
        played.add(vm_)
        _slot_layers.extend(layers)  # RAISESOUND2: the gun's resolved 1P sounds (for levelling a -3p raise)
        # EVENTSOUND26: one alias per Rust event (rust_viewmodel puts sndnt#<gun>_<event>_<i>_plr at its frame), so a
        # fire anim cut by the next shot drops the later sounds, as Rust's events do
        for i, (wav_, t_, g_) in enumerate(layers):
            for who, ch in (("plr", 2), ("npc", 1)):
                p = out / f"{event}_{i}_{who}.wav"
                sounds.mix([(wav_, 0.0, g_)], p, channels=ch)
                rows.append((f"{name}_{event}_{i}_{who}", p, who == "plr"))
        print(f"   {event}: {len(layers)} Rust events over {alen * k:.2f} s -> notetracks sndnt#{name}_{event}_0..{len(layers) - 1}_plr "
              f"at {', '.join(f'{t_:.2f}' for _w, t_, _g in layers)} s")
    for event, rc in ({} if True else cfg.get("reloads", {})).items():  # RELOADSOUND: old path off
        # segmented (shell-by-shell) reloads: reload_start / reload_end entries name their own GDT anim field
        gdt_anim = rc.get("gdt_anim", "reloadAnim")
        rust_anim = f"vm_{name}_{ra.get('gdt_anims', {}).get(gdt_anim, 'reload')}"
        if rust_report and ra.get("reload_sound_from_rust_events") and rust_anim in rust_report.get("events", {}):
            # Rust's own clip events (clip_out, clip_in, ...) at Rust's timing, scaled to the GDT reload time
            info = rust_report["anims"][rust_anim]
            anim_len = info["length"]
            total = float(w["fields"].get(rc["time_field"], anim_len))
            k = total / anim_len
            # rust_anims.event_sounds maps Rust effect names (grab_magazine) to WAV stems (ak74u-grab-magazine)
            es = ra.get("event_sounds", {})
            layers = [(find_wav(ref, es.get(ev, ev)), t * k, 1.0) for t, ev in rust_report["events"][rust_anim]
                      if list((ref / "audio").glob(f"{es.get(ev, ev)} @*.wav"))]
        else:
            an = xbin.read_xanim(bo3 / rc["anim"])
            anim_len = len(an["frames"]) / float(an["framerate"])
            total = float(w["fields"].get(rc["time_field"], anim_len))
            k = total / anim_len
            layers = []
            for nt in an["notetracks"]:
                for part in rc["events"].get(nt["name"], []):
                    stem, _, delay = part.partition("@")
                    layers.append((find_wav(ref, stem), nt["frame"] / an["framerate"] * k + float(delay or 0), 1.0))
        if not layers:
            continue
        for who, ch in (("plr", 2), ("npc", 1)):
            p = out / f"{event}_{who}.wav"
            sounds.mix(layers, p, channels=ch)
            rows.append((f"{name}_{event}_{who}", p, who == "plr"))
        print(f"   {event}: {len(layers)} parts over {total:.2f} s (anim x{k:.2f})")

    # RAISE_EVENTS: Rust's deploy clip events (bolt back / forward, ...) on the raise sound, timed like the raise
    # anim plays: BO3 scales it to raiseTime; a gun with a draw copy plays Rust's deploy at Rust's speed
    simple = {k_: list(v_) for k_, v_ in cfg.get("simple", {}).items()}
    # RAISESOUND: the raise sound from every Rust event of the baked raise anim (all CHAIN stages), resolved like the
    # slot sounds, at the baked times; hand-written simple.raise stays; else the gun's deploy WAV (1P, else -3p)
    extra = raise_sound_layers(ra, ref, rust_report, f"vm_{name}_raise", simple.get("raise", []))
    if extra:
        for ev_ in ("raise", "first_raise"):
            simple[ev_] = simple.get(ev_, []) + extra
        print(f"   raise sound: + {', '.join(extra)}")
    # RAISESOUND2: a -3p fallback in the raise is levelled to the median peak of the gun's resolved 1P sounds
    def _peak(pth):
        d_, _c = sounds.load(pth)
        return max((abs(x) for x in d_), default=0.0)
    _1p = sorted({str(pp) for pp, _o, _g in _slot_layers if "3p" not in Path(pp).name.lower()}) or \
        sorted(str(f) for f in (ref / "audio").glob("*.wav") if "3p" not in f.name.lower())
    _pk = sorted(_peak(Path(f)) for f in _1p)
    _med = _pk[len(_pk) // 2] if _pk else 0.0
    for event, stems in simple.items():
        # "stem@0.16": start that sound 0.16 s into the event
        layers = [(find_wav(ref, s.partition("@")[0]), float(s.partition("@")[2] or 0), 1.0) for s in stems]
        if event in ("raise", "first_raise") and _med > 0:
            for i_, (lp, lo, lg) in enumerate(layers):
                if "3p" in lp.name.lower() and (pk_ := _peak(lp)) > 0:
                    layers[i_] = (lp, lo, _med / pk_)
                    if event == "raise":
                        print(f"   raise sound: {lp.name.split(' @')[0]} is -3p: peak {pk_:.0f} -> {_med:.0f} (gain x{_med / pk_:.2f}, "
                              f"median of {len(_pk)} 1P sounds)")
        for who, ch in (("plr", 2), ("npc", 1)):
            p = out / f"{event}_{who}.wav"
            sounds.mix(layers, p, channels=ch)
            rows.append((f"{name}_{event}_{who}", p, who == "plr"))

    _loops = set()
    if native_spin(w, ref):  # SPINUP4: Rust's motor sounds as BO3's minigun spin sounds
        _st = sorted(f.name.split(" @")[0] for f in (ref / "audio").glob("*.wav"))
        for ev_, key_ in (("spin_start", "motor-start"), ("spin_loop", "motor-loop-unpitched"), ("spin_stop", "motor-stop")):
            stem_ = next((s_ for s_ in _st if key_ in s_), None)
            if not stem_:
                continue
            for who, ch in (("plr", 2), ("npc", 1)):
                p = out / f"{ev_}_{who}.wav"
                sounds.mix([(find_wav(ref, stem_), 0.0, 1.0)], p, channels=ch)
                rows.append((f"{name}_{ev_}_{who}", p, who == "plr"))
                if ev_ == "spin_loop":
                    _loops.add(f"{name}_{ev_}_{who}")
            print(f"   SPINUP4: {ev_} <- {stem_}")
    write_aliases(bo3, stage, mod_name, [(alias, rel(p), plr) for alias, p, plr in rows], loops=_loops)
    a = lambda ev, who: f"{name}_{ev}_{who}"  # noqa: E731
    fields = {"fireSound": a("fire", "npc"), "fireSoundPlayer": a("fire", "plr"),
              "lastShotSound": a("fire", "npc"), "lastShotSoundPlayer": a("fire", "plr")}
    # RELOADSOUND: reloads play by notetrack; blank the GDT reload sounds so the cloned AP9 entry's don't play
    for gdt_field in ("reloadSound", "reloadEmptySound", "reloadStartSound", "reloadEndSound"):
        fields[gdt_field] = ""; fields[gdt_field + "Player"] = ""
    for gdt_field, ev in (("raiseSound", "raise"), ("firstRaiseSound", "first_raise"), ("startSpinSound", "spin_start"),
                          ("spinLoopSound", "spin_loop"), ("stopSpinSound", "spin_stop")):  # SPINUP4: spin sounds
        if any(r[0] == a(ev, "plr") for r in rows):
            fields[gdt_field] = a(ev, "npc"); fields[gdt_field + "Player"] = a(ev, "plr")
    return fields


def write_aliases(bo3: Path, stage: Path, mod_name: str, rows: list, ui: bool = False, loops: set | None = None) -> None:
    """Append rows (alias, FileSpec, is_player) to sound/aliases/<mod>.csv (columns from your Mod Tools' example
    alias file) and (re)write the sound zone config. ui=True: 2D UI-style sounds (hit marker etc.)."""
    header = (bo3 / "share/raw/sound/aliases/user_aliases.csv").read_text(encoding="latin-1").splitlines()[0].rstrip(",").split(",")
    aliases = stage / "sound" / "aliases" / f"{mod_name}.csv"
    aliases.parent.mkdir(parents=True, exist_ok=True)
    # blank lines dropped: older builds wrote "\r\r\n" (write_text translated our "\r\n"), so every append doubled
    # the file with empty lines (1.3 GB alias csv by 2026-11-12)
    lines = [",".join(header)] if not aliases.exists() else [
        ln for ln in aliases.read_text(encoding="latin-1").splitlines() if ln.strip()]
    for alias, spec, plr in rows:
        if ui:
            # Same bus/volume group as the gunshots, full volume: on the default UI bus the short hit-marker tick was
            # buried under (or ducked by) the gun's own shot; only the long headshot sting got through (Ryan,
            # 2026-11-12, twice). The nailgun, being quiet, was the one gun where the tick was audible.
            vals = {"Name": alias, "FileSpec": spec, "Template": "UIN_MOD", "Bus": "bus_fx", "VolumeGroup": "grp_weapon",
                    "VolMin": "100", "VolMax": "100", "LimitCount": "4", "LimitType": "oldest", "PanType": "2d"}
        else:
            vals = {"Name": alias, "FileSpec": spec, "Template": "UIN_MOD", "Bus": "bus_fx",
                    "VolumeGroup": "grp_weapon" if plr else "grp_weapon_3p", "VolMin": "92", "VolMax": "95",
                    "LimitCount": "6", "LimitType": "oldest", "PitchMin": "-30", "PitchMax": "30",
                    "PanType": "2d" if plr else "3d", "DuckGroup": "snp_wpn_1p" if plr else "",
                    "DistMin": "" if plr else "120", "DistMaxDry": "" if plr else "8000", "DistMaxWet": "" if plr else "10000"}
        if loops and alias in loops:  # SPINUP4: looping alias (minigun spin loop)
            vals["Looping"] = "looping"
        lines.append(",".join(vals.get(h, "") for h in header))
    aliases.write_text("\r\n".join(lines) + "\r\n", encoding="latin-1", newline="")  # no "\r\r\n"
    # The sound zone must be named like the fastfile it goes in (zm_mod), and alias files are looked up relative to
    # <BO3_DIR>/share/raw/sound/aliases, so point back up into our mod folder.
    szc = stage / "sound" / "zoneconfig" / "zm_mod.szc"
    szc.parent.mkdir(parents=True, exist_ok=True)
    alias_rel = f"../../../../mods/{mod_name}/sound/aliases/{mod_name}.csv"
    # IsStandalone false: a mod's sound zone loads next to the map's; the usermap template's "standalone" zone is
    # meant to be the level's only one, and the game went completely silent with it set.
    szc.write_text(json.dumps({"Name": "zm_mod", "Parent": "", "IsStandalone": False, "IsShipped": True,
                               "NoStreamBank": False, "OptimizePoint": False, "MapFile": "",
                               "Sources": [{"Type": "ALIAS", "Name": mod_name, "Filename": alias_rel, "Specs": []}],
                               "Ducks": [], "MusicFiles": []}, indent=1))
    print(f"   {len(rows)} aliases -> sound/aliases/{mod_name}.csv")


FX_ALIASES = {"hit_marker": "bo3_rust_hit_marker", "headshot": "bo3_rust_headshot"}


def loudness_boost(path: Path, drive: float) -> None:
    """Soft-clip a 16-bit WAV in place (tanh), raising its loudness without hard clipping: Rust's hit-marker tick
    is ~0.1 s and much quieter than a gunshot."""
    import array, math, wave
    with wave.open(str(path), "rb") as w:
        params = w.getparams(); data = array.array("h", w.readframes(w.getnframes()))
    k = math.tanh(drive)
    out = array.array("h", (int(32000 * math.tanh(drive * x / 32768.0) / k) for x in data))
    with wave.open(str(path), "wb") as w:
        w.setparams(params); w.writeframes(out.tobytes())


def build_fx_sounds(bo3: Path, stage: Path, mod_name: str) -> None:
    """Rust's hit marker / headshot sounds (reference/rust/fx, from extract_rust.py --fx) for _bo3_rust_hitsounds."""
    import sounds
    src = REPO / "reference" / "rust" / "fx"
    rows = []
    for key, alias in FX_ALIASES.items():
        wav = src / f"{key}.wav"
        if not wav.exists():
            print(f"   missing {wav}; run: python tools/extract_rust.py --fx")
            continue
        out = stage / "sound_assets" / "fx" / f"{key}.wav"
        sounds.mix([(wav, 0.0, 1.0)], out, channels=2)
        if key == "hit_marker":
            loudness_boost(out, 4.0)
        rows.append((alias, f"..\\mods\\{mod_name}\\" + str(out.relative_to(stage)).replace("/", "\\"), True))
    if rows:
        write_aliases(bo3, stage, mod_name, rows, ui=True)


USING_ANCHOR = "#using scripts\\zm\\_zm_utility;"
REMAP_ANCHOR = "\tlocation = level.scr_zm_map_start_location;"


def patch_zm_weapons(bo3: Path, stage: Path) -> None:
    """Copy scripts/zm/_zm_weapons.gsc/.csc from your Mod Tools and add two lines to each: a #using of our
    _bo3_rust_wallbuys script and a call to bo3_rust_wallbuys::remap() just before the wall buy structs are
    matched to the game mode (init_spawnable_weapon_upgrade() on the server, init() on the client).
    No Treyarch script is stored in this repo; the patched copies exist only in the build."""
    for ext in ("gsc", "csc"):
        src = bo3 / "share" / "raw" / "scripts" / "zm" / f"_zm_weapons.{ext}"
        text = src.read_text(encoding="latin-1")
        nl = "\r\n" if "\r\n" in text else "\n"
        u_anchor = USING_ANCHOR
        r_anchor = REMAP_ANCHOR
        if text.count(u_anchor) != 1 or text.count(r_anchor) != 1:
            raise SystemExit(f"{src.name}: patch anchors not found exactly once; has the Mod Tools script changed?")
        # The Mod Tools don't ship every stock script (e.g. scripts/zm/_bb.gsc). A #using of a missing file stops the
        # compiler, so drop it when this script never calls into that namespace; the real one still loads in game.
        raw = bo3 / "share" / "raw"
        for m in re.finditer(r"^#using\s+([^;\s]+);[^\r\n]*\r?\n", text, re.M):
            inc = m.group(1)
            if (raw / (inc.replace("\\", "/") + "." + ext)).exists():
                continue
            ns = inc.split("\\")[-1].lstrip("_")
            if re.search(rf"\b{re.escape(ns)}::", text):
                raise SystemExit(f"{src.name}: uses {inc} (not in the Mod Tools) and calls {ns}::; can't patch safely")
            text = text.replace(m.group(0), f"// bo3-rust: removed unused #using {inc}; (no source in the Mod Tools){nl}", 1)
            print(f"   {src.name}: dropped unused #using {inc}")
        text = text.replace(u_anchor, u_anchor + nl + "#using scripts\\zm\\_bo3_rust_wallbuys; // bo3-rust", 1)
        text = text.replace(r_anchor, "\tspawnable_weapon_spawns = bo3_rust_wallbuys::remap( spawnable_weapon_spawns ); // bo3-rust: Rust wall buys" + nl + nl + r_anchor, 1)
        if ext == "csc":
            # Wall guns visible from the start (Ryan: "the guns aren't visible on the wall until you buy them"). Stock
            # BO3 hides the model until the first buy and only shows the map's chalk, which is drawn for the BO3 gun.
            # bo3_rust_wall_models 0 brings the stock behaviour back.
            show = 'GetDvarString( "bo3_rust_wall_models" ) == "0"'
            for old, new in (
                # stock _zm_weapons.csc has "target_model Hide();" twice: anchor on the line after it
                (nl + "\t\ttarget_model Hide();" + nl + "\t\ttarget_model.parent_struct",
                 nl + f"\t\tif ( {show} ) target_model Hide(); // bo3-rust: wall guns visible" + nl + "\t\ttarget_model.parent_struct"),
                ("parent_struct.angles;" + nl + "\t\t\tstruct.models[localClientNum] hide();",
                 "parent_struct.angles;" + nl + f"\t\t\tif ( {show} ) struct.models[localClientNum] hide(); // bo3-rust: wall guns visible"),
            ):
                if text.count(old) != 1:
                    raise SystemExit(f"{src.name}: wall model anchor not found exactly once: {old.strip()}")
                text = text.replace(old, new, 1)
        out = stage / "scripts" / "zm" / f"_zm_weapons.{ext}"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="latin-1", newline="")
        print(f"   {out.relative_to(stage)}")


# Calls the retail game only allows inside /# ... #/ dev blocks. The linker accepts them, but the game refuses to
# load the script ("Dev only calls must be wrapped in a devblock"). List found by scanning the Mod Tools' stock
# scripts for builtins that only ever appear inside dev blocks.
DEV_ONLY_CALLS = ("println", "print", "printtoprightln", "errormsg", "line", "box", "sphere", "circle", "print3d",
                  "debugstar", "sphericalcone", "recordline", "record3dtext", "recordcircle", "recordsphere",
                  "recordstar", "recordenttext")


def check_dev_only_calls(scripts: Path) -> None:
    """Fail the build if any of our scripts calls a dev-only builtin outside a /# #/ block."""
    call = re.compile(r"(?<![\w:.&])(" + "|".join(DEV_ONLY_CALLS) + r")\s*\(", re.I)
    bad = []
    for p in sorted(list(scripts.rglob("*.gsc")) + list(scripts.rglob("*.csc"))):
        text = p.read_text(encoding="latin-1")
        text = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), text, flags=re.S)
        text = re.sub(r"//[^\n]*", "", text)
        dev, line_no = False, 1
        for piece in re.split(r"(/#|#/)", text):
            if piece in ("/#", "#/"):
                dev = piece == "/#"
                continue
            if not dev:
                for m in call.finditer(piece):
                    bad.append(f"{p.relative_to(scripts.parent)}:{line_no + piece.count(chr(10), 0, m.start())}: {m.group(1)}()")
            line_no += piece.count("\n")
    if bad:
        raise SystemExit("dev-only calls outside /# #/ (the retail game refuses these scripts):\n  " + "\n  ".join(bad))



# ------------------------------------------------------------------ attachments (tools/attachments.py)
def write_attachment_tables(bo3: Path, stage: Path, weapons: list[dict], extra_zone: list[str]) -> None:
    """_bo3_rust_attach.gsh, our rows in attachmentmappingsTable.csv, and the zone lines both need."""
    attachments.write_gsh(ATT_CFG, weapons, stage / "scripts" / "zm" / "_bo3_rust_attach.gsh")
    raw = bo3 / "share" / "raw"
    found = sorted(raw.rglob("attachmentmappingsTable.csv"), key=lambda p: len(p.parts))
    if not found:
        raise SystemExit("attachmentmappingsTable.csv not found under share/raw; attachments need it")
    src = found[0]
    rel = src.relative_to(raw)
    text = src.read_text(encoding="latin-1")
    nl = "\r\n" if "\r\n" in text else "\n"
    ours = {w["name"] for w in weapons}
    lines = [ln for ln in text.splitlines() if ln.split(",", 1)[0] not in ours]
    rows = attachments.mapping_rows(ATT_CFG, weapons)
    out = stage / rel
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(nl.join(lines + rows) + nl, encoding="latin-1", newline="")
    print(f"   {rel}: {len(rows)} Rust gun rows ({ATT_CFG['_source']} values)")
    zone_lines = ["stringtable," + str(rel).replace("\\", "/")] + extra_zone
    for z in sorted((stage / "zone_source").glob("*.zone")):
        zt = z.read_text(encoding="latin-1")
        if "weapon," not in zt:
            continue
        add = [ln for ln in zone_lines if ln not in zt]
        if add:
            znl = "\r\n" if "\r\n" in zt else "\n"
            z.write_text(zt.rstrip("\r\n") + znl + "// bo3-rust attachments" + znl + znl.join(add) + znl,
                         encoding="latin-1", newline="")
            print(f"   {z.name}: + {', '.join(add)}")


ATT_ZONE: list[str] = []  # alt weapons (dualoptic_*) the attachments add


def ads_cycle_anims(w: dict) -> dict:
    """ADSCYCLE: an ADS rechamber slot played by a hip anim (or empty while the hip one exists) gets the hip anim's ADS
    twin (same clip, "ads": true: ADS pose, rebased onto the idle) so the cycle stays in ADS."""
    ra = w.get("rust_anims")
    if not ra or not ra.get("gdt_anims"):
        return w
    ga = ra["gdt_anims"]
    specs = {a_["name"]: a_ for a_ in ra.get("anims", [])}
    is_ads = lambda sp: bool(sp and (sp.get("ads") or sp.get("blend_ads") or sp.get("type") == "ads_blend"))
    for ads_slot, hip_slot in (("adsRechamberAnim", "rechamberAnim"),):
        cur = ga.get(ads_slot) or ga.get(hip_slot)
        if not cur or cur not in specs or is_ads(specs[cur]):
            continue
        twin = f"{cur}_ads"
        if twin not in specs:
            ra["anims"].append(dict(specs[cur], name=twin, ads=True))
        ga[ads_slot] = twin
        print(f"   {w.get('name')}: {ads_slot} -> {twin} (ADS twin of {cur})")
    return w


def main() -> int:
    ap = argparse.ArgumentParser(description="Build and link the bo3-rust mod")
    ap.add_argument("--no-link", action="store_true", help="stop after copying into mods\\<MOD_NAME>")
    ap.add_argument("--only-weapon", help="build just this weapon json (name)")
    ap.add_argument("--stage-only", action="store_true",
                    help="convert into build/ only; don't touch <BO3_DIR>/mods (safe while the game is running)")
    ap.add_argument("--mod-name", help="build into mods/<this> instead of MOD_NAME (e.g. a test variant)")
    ap.add_argument("--full", action="store_true", help="GUNCACHE28: rebuild every gun, ignoring build/cache/guns")
    ap.add_argument("--quick", help="QUICK28: comma list of chalk,scripts: redo only those on top of the last full "
                    "build's stage (build/mods/<mod>), then copy and relink; minutes instead of a full rebuild")
    a = ap.parse_args()

    env = doctor.load_env()
    bo3 = doctor.find_game(env, "BO3_DIR", "Call of Duty Black Ops III", "BlackOps3.exe")
    if not bo3 or not (bo3 / "bin" / "linker_modtools.exe").exists():
        raise SystemExit("BO3 with Mod Tools not found. Run python tools/doctor.py")
    mod_name = a.mod_name or env.get("MOD_NAME", "bo3_rust")
    stage = BUILD / "mods" / mod_name
    if a.quick:
        return quick_build(a, bo3, mod_name, stage)
    blender = find_blender(env)
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    print(f"BO3 {bo3}\nmod {mod_name}\nstage {stage}\n")

    recoil_rows = []
    built_jsons = []
    import gun_cache
    _cached, _t0 = 0, time.time()
    for wj in sorted((MOD_SRC / "weapons").glob("*.json")):
        w = with_melee_knife(ads_cycle_anims(json.loads(wj.read_text())))  # ADSCYCLE; MELEEKNIFE28
        if a.only_weapon and w["name"] != a.only_weapon:
            continue
        # GUNCACHE28: an unchanged gun is restored from build/cache/guns instead of rebuilt (tools/gun_cache.py)
        _k = gun_cache.key(w, REPO, bo3, mod_name)
        _row = None if a.full else gun_cache.restore(GUN_CACHE, w["name"], _k, stage)
        if _row is not None:
            print(f"[{w['name']}] cached")
            _cached += 1
        else:
            _snap, _tb = gun_cache.Snapshot(stage), gun_cache.table_state()
            _row = build_weapon(w, bo3, mod_name, stage, blender)
            gun_cache.save(GUN_CACHE, w["name"], _k, stage, _snap, _tb, _row)
        recoil_rows.append(_row)
        built_jsons.append(w)
    if FX_GDT:  # rewritten whole by each explosion build; rewrite it once more for guns restored from the cache
        (stage / "source_data").mkdir(parents=True, exist_ok=True)
        (stage / "source_data" / "rust_fx.gdt").write_text(gdt_text(list(FX_GDT.values())), encoding="latin-1", newline="")
    print(f"\n[cache] {_cached} of {len(recoil_rows)} guns from build/cache/guns ({time.time() - _t0:.0f} s for the guns)")

    print("\n[sounds] Rust hit marker / headshot")
    build_fx_sounds(bo3, stage, mod_name)

    for sub in ("zone_source", "scripts", "gamedata", "sound", "english"):
        if (MOD_SRC / sub).is_dir():
            shutil.copytree(MOD_SRC / sub, stage / sub, dirs_exist_ok=True)
    for cfg in MOD_SRC.glob("*.cfg"):  # e.g. zm_mod.cfg: packed into core_mod and run when the mod loads
        shutil.copy2(cfg, stage / cfg.name)

    print("\n[scripts] generated weapon data")
    write_data_gsh(recoil_rows, stage / "scripts" / "zm" / "_bo3_rust_data.gsh")
    import scope_overlays  # Rust's full-screen 4x/8x scope overlays
    ov_zone = write_2d_materials(stage, mod_name, scope_overlays.items(stage), gdt_name="rust_scope_overlays")
    # adsOverlayShader names the image (i_<name>), so the images are zoned too, ahead of their materials
    ATT_ZONE.extend(["image,i_" + z.split(",mtl_", 1)[1] for z in ov_zone] + ov_zone)
    import weapon_map
    pools = weapon_map.write_gsh([w["name"] for w in recoil_rows], stage / "scripts" / "zm" / "_bo3_rust_pools.gsh")
    print(f"   weapon map: {len(pools['walls'])} BO3 guns -> Rust, box {pools['box']}, start pistol '{pools['start']}'")
    # CHALK28: the wall-buy chalk outlines show the Rust gun that replaces each BO3 gun (tools/chalk_art.py)
    # (before the zone lines are written by write_attachment_tables / weaponfull_zone)
    import chalk_art
    print("\n[chalk] wall-buy outlines")
    ATT_ZONE.extend(chalk_art.write(stage, mod_name, bo3, pools.get("counterparts", pools["walls"]), gdt_text, parse_gdt, gdt_path))
    write_attachment_tables(bo3, stage, built_jsons, ATT_ZONE)
    import attachment_models
    attachment_models.write_gdt(stage, gdt_text)
    attachments.weaponfull_zone(stage, built_jsons, ATT_ZONE)  # attachment guns link with their variants
    for w in recoil_rows:
        print(f"   {w['name']}: cost {w['zm'].get('cost')}, walls {w['zm'].get('walls')}, recoil {w['recoil']}"
              + (f", spray pattern {len(w['recoil_pattern']) // 2} shots" if w.get("recoil_pattern") else ""))

    print("\n[scripts] patching stock _zm_weapons for the wall buy swap")
    patch_zm_weapons(bo3, stage)
    check_dev_only_calls(stage / "scripts")
    print("   no dev-only calls outside /# #/")

    # GSCCALLS: the linker doesn't resolve script calls (build 18 linked clean, then the game stopped on an
    # "Unresolved external get_rust_muzzle_table"): check our calls against our definitions before linking, once every generated header (data, attach, pools) is written
    import check_gsc_calls
    _gs = sorted(list(MOD_SRC.rglob("*.gsc")) + list(MOD_SRC.rglob("*.csc"))
                 + list((REPO / "testmap").rglob("*.gsc")) + list((REPO / "testmap").rglob("*.csc")))
    _gp = check_gsc_calls.check(_gs, [stage, REPO / "mod", REPO / "testmap"])
    for _p in _gp:
        print("   GSC CALL: " + _p)
    if _gp:
        raise SystemExit(f"check_gsc_calls: {len(_gp)} unresolved call(s) in our scripts (see above)")
    print(f"   check_gsc_calls: {len(_gs)} scripts, every call to our functions resolves")
    if a.stage_only:
        print(f"\ndone (--stage-only): {stage}")
        return 0

    dest = bo3 / "mods" / mod_name
    print(f"\n[copy] {stage} -> {dest}")
    dest.mkdir(parents=True, exist_ok=True)
    for sub in ("zone_source", "scripts", "gamedata", "sound", "sound_assets", "english", "source_data", "model_export", "images"):
        if (dest / sub).exists():
            shutil.rmtree(dest / sub)  # only folders this build owns
        if (stage / sub).exists():
            shutil.copytree(stage / sub, dest / sub)
    for cfg in stage.glob("*.cfg"):
        shutil.copy2(cfg, dest / cfg.name)
    # TRAILFX26: our generated effects live under the Mod Tools' raw fx folder, in our own bo3_rust subfolder only
    fxd = bo3 / "share" / "raw" / "fx" / "bo3_rust"
    if fxd.exists():
        shutil.rmtree(fxd)
    if (stage / "fx_raw" / "bo3_rust").exists():
        shutil.copytree(stage / "fx_raw" / "bo3_rust", fxd)
    if a.no_link:
        print("done (--no-link)")
        return 0
    return link_mod(bo3, stage, dest, mod_name)


def quick_build(a, bo3: Path, mod_name: str, stage: Path) -> int:
    """QUICK28: redo only the chalk images and/or the scripts on top of the last full build's stage, copy just those
    folders into mods/<mod> and relink (the guns, sounds and fx stay as the last full build made them)."""
    parts = {p.strip() for p in a.quick.split(",") if p.strip()}
    bad = parts - {"chalk", "scripts"}
    if bad:
        raise SystemExit(f"--quick: unknown part(s) {', '.join(sorted(bad))} (use chalk, scripts)")
    if not (stage / "zone_source" / "zm_mod.zone").exists() or not (stage / "model_export").is_dir():
        raise SystemExit(f"--quick needs a full build's stage in {stage}; run python tools/build.py first")
    built = sorted(d.name for d in (stage / "model_export").iterdir() if d.is_dir())
    copy = []
    if "chalk" in parts:
        import weapon_map
        import chalk_art
        pools = weapon_map.write_gsh(built, BUILD / "quick_pools.gsh")  # the wall map only; the stage's gsh is untouched
        print("\n[chalk] wall-buy outlines")
        if (stage / "images" / "chalk").exists():
            shutil.rmtree(stage / "images" / "chalk")
        zl = chalk_art.write(stage, mod_name, bo3, pools.get("counterparts", pools["walls"]), gdt_text, parse_gdt, gdt_path)
        zf = stage / "zone_source" / "zm_mod.zone"
        raw = zf.read_bytes().decode("latin-1")
        znl = "\r\n" if "\r\n" in raw else "\n"
        have = set(raw.splitlines())
        add = [z for z in zl if z not in have]
        if add:
            zf.write_text(raw.rstrip("\r\n") + znl + znl.join(add) + znl, encoding="latin-1", newline="")
            print(f"   zm_mod.zone: + {', '.join(add)}")
        copy += ["images", "source_data", "zone_source", "model_export"]  # CHALKQUAD28: <gun>_chalk models
    if "scripts" in parts:
        print("\n[scripts] copy + patch stock _zm_weapons")
        shutil.copytree(MOD_SRC / "scripts", stage / "scripts", dirs_exist_ok=True)  # generated .gsh files stay
        patch_zm_weapons(bo3, stage)
        check_dev_only_calls(stage / "scripts")
        import check_gsc_calls
        _gs = sorted(list(MOD_SRC.rglob("*.gsc")) + list(MOD_SRC.rglob("*.csc"))
                     + list((REPO / "testmap").rglob("*.gsc")) + list((REPO / "testmap").rglob("*.csc")))
        _gp = check_gsc_calls.check(_gs, [stage, REPO / "mod", REPO / "testmap"])
        if _gp:
            raise SystemExit("check_gsc_calls: " + "; ".join(_gp))
        copy += ["scripts"]
    dest = bo3 / "mods" / mod_name
    for sub in dict.fromkeys(copy):
        print(f"[copy] {sub}")
        if (dest / sub).exists():
            shutil.rmtree(dest / sub)
        shutil.copytree(stage / sub, dest / sub)
    if a.no_link:
        return 0
    return link_mod(bo3, stage, dest, mod_name)


def link_mod(bo3: Path, stage: Path, dest: Path, mod_name: str) -> int:
    tenv = dict(os.environ)
    root = str(bo3) + "\\"
    tenv.update({"TA_GAME_PATH": root, "TA_TOOLS_PATH": root, "TA_LOCAL_ASSET_CACHE": root + "share\\assetconvert\\"})
    print("\n[gdtdb] /update")
    rc = run([bo3 / "gdtdb" / "gdtdb.exe", "/update"], LOGS / "gdtdb.log", env=tenv, cwd=bo3 / "gdtdb")
    if rc != 0:
        print("   gdtdb returned non-zero; see build/logs/gdtdb.log")
    print("\n[linker]")
    # One zone per linker call (the linker refuses several). -modsource is a flag; the zone name follows it.
    zones = [z.stem for z in sorted((stage / "zone_source").glob("*.zone"))]
    rc = 0
    for z in zones:
        log = LOGS / f"linker_{z}.log"
        r = run([bo3 / "bin" / "linker_modtools.exe", "-language", "english", "-fs_game", mod_name, "-modsource", z],
                log, env=tenv, cwd=bo3 / "bin")
        rc = rc or r
        lines = log.read_text(errors="replace").splitlines()
        errs = [ln for ln in lines if "ERROR" in ln.upper()]
        print("\n".join("   | " + ln for ln in (errs[:25] or lines[-12:])))
    ffs = sorted(dest.rglob("*.ff"))
    print(f"\nlinker exit {rc}; fastfiles in mods\\{mod_name}: {', '.join(f.name for f in ffs) or 'none'}")
    return 0 if rc == 0 and ffs else 1


if __name__ == "__main__":
    import buildlock  # one build tool at a time (build/.lock)

    with buildlock.hold("build.py"):
        sys.exit(main())
