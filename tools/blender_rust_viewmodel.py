"""Blender (5.x) script: Rust viewmodel FBX -> BO3 .xmodel_bin (or .xmodel_export text if "out" ends in _export).

Run by tools/build.py, or by hand:
    blender -b --factory-startup --python tools/blender_rust_viewmodel.py -- <config.json>

config.json (build.py writes it):
{
  "fbx": "reference/rust/semi_auto_rifle/fbx/FBX_Animator/v_sar/v_sar.fbx",
  "out": ".../rust_sar_view.xmodel_bin",
  "report": ".../rust_sar_view.json",            # where the computed tags/alignment are written
  "units_per_blender_unit": 3937.0,               # FBX imports at 1/100 m; BO3 uses inches (100 * 39.37)
  "align": {"trigger": [2.02, 0.0, 1.23], "bore_z": 4.65},   # where the trigger centre and bore line go
  "bone_groups": {"tag_clip": ["magazine", "joint10", "bullet", "joint12"], "tag_bolt_animate": ["bolt"]},
  "trigger_group": "trigger", "barrel_mesh": "barrel",
  "fixed_bones": {"tag_clip": {"offset": [..], "x": [..], "y": [..], "z": [..]}, ...},  # bind poses the stock anims expect
  "materials": {"main": "mtl_rust_sar_main", "barrel": "mtl_rust_sar_barrel", ...},       # mesh name prefix -> material
  "skip_meshes": []
}
Axes: after Blender's FBX import the Rust gun points down -Y with +Z up, so BO3 (X fwd, Y left, Z up) = (-y, x, z).
CoD triangles wind clockwise and use flipped V, so corners are reversed and v -> 1 - v.
"""
import json
import math
import re
import sys
from pathlib import Path

import bmesh
import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
import xbin  # noqa: E402

IDENT = {"x": (1.0, 0.0, 0.0), "y": (0.0, 1.0, 0.0), "z": (0.0, 0.0, 1.0)}


def uv_sliver(cs, verts, max_area=0.5):
    """True for a triangle with (near) zero UV area and a small surface (BO3 square inches)."""
    p = [verts[c["v"]]["pos"] for c in cs]
    a = [p[1][i] - p[0][i] for i in range(3)]
    b = [p[2][i] - p[0][i] for i in range(3)]
    x = (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
    area = 0.5 * (x[0] ** 2 + x[1] ** 2 + x[2] ** 2) ** 0.5
    longest = max(sum((p[(i + 1) % 3][j] - p[i][j]) ** 2 for j in range(3)) for i in range(3))
    if area < 1e-4 or (longest > 0 and 2 * area / longest < 1e-3):  # degenerate or needle: "DROPPED VERTS"
        return True
    uv = [c["uv"] for c in cs]
    au = abs((uv[1][0] - uv[0][0]) * (uv[2][1] - uv[0][1]) - (uv[2][0] - uv[0][0]) * (uv[1][1] - uv[0][1]))
    return au <= 1e-10 and area < max_area


def to_bo3(v, k):
    return (-v[1] * k, v[0] * k, v[2] * k)


def main():
    cfg = json.loads(Path(sys.argv[sys.argv.index("--") + 1]).read_text())
    k = float(cfg.get("units_per_blender_unit", 3937.0))
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if cfg.get("objs"):
        # world models Rust only ships as plain meshes (L96, M39, Nailgun: no world FBX). AssetStudio OBJs are in
        # metres; "obj_rotate" (3x3, rows = BO3 X/Y/Z in OBJ axes) turns them muzzle +X, up +Z.
        from mathutils import Matrix
        R = cfg.get("obj_rotate", [[1, 0, 0], [0, 1, 0], [0, 0, 1]])
        # to_bo3() reads Blender (x, y, z) as BO3 (y, -x, z): put BO3 Y in Blender X and -BO3 X in Blender Y
        q = [R[1], [-c for c in R[0]], R[2]]
        mw = Matrix([q[0] + [0.0], q[1] + [0.0], q[2] + [0.0], [0.0, 0.0, 0.0, 1.0]])
        for f in cfg["objs"]:
            before = set(bpy.data.objects)
            bpy.ops.wm.obj_import(filepath=f, forward_axis="Y", up_axis="Z", use_split_groups=True)
            for o in set(bpy.data.objects) - before:
                o.matrix_world = mw
        bpy.context.view_layer.update()
    else:
        bpy.ops.import_scene.fbx(filepath=cfg["fbx"])
    skip = set(cfg.get("skip_meshes", []))
    include = re.compile(cfg.get("mesh_include", ".*"))
    groups_to_bone = {g: b for b, gs in cfg["bone_groups"].items() for g in gs}

    # Gather triangles in BO3 space (before alignment)
    parts = []
    for o in sorted((o for o in bpy.data.objects if o.type == "MESH"), key=lambda o: o.name):
        base = re.sub(r"_(LOD\d+|HIGH)$", "", o.name.split(".")[0])
        if base in skip or o.name in skip or not include.search(o.name):
            continue
        me = o.data.copy()
        bm = bmesh.new(); bm.from_mesh(me)
        bmesh.ops.triangulate(bm, faces=bm.faces[:])
        bm.to_mesh(me); bm.free()
        mw = o.matrix_world
        nmat = mw.to_3x3().inverted().transposed()
        gname = {g.index: g.name for g in o.vertex_groups}
        verts = []
        for v in me.vertices:
            best = max(v.groups, key=lambda g: g.weight, default=None)
            grp = gname.get(best.group) if best else None
            verts.append({"pos": to_bo3(mw @ v.co, k), "group": grp})
        uvl = me.uv_layers.active.data if me.uv_layers.active else None
        cn = me.corner_normals
        tris, tri_m = [], []
        for poly in me.polygons:
            cs = []
            for li in poly.loop_indices:
                n = (nmat @ cn[li].vector).normalized()
                uv = uvl[li].uv if uvl else (0.0, 0.0)
                cs.append({"v": me.loops[li].vertex_index, "n": to_bo3(n, 1.0), "uv": (uv[0], 1.0 - uv[1])})
            if len(cs) == 3 and uv_sliver(cs, verts):
                continue
            # whole-tile UV shift per triangle (see rust_viewmodel.py: Waterpipe UVs up to 259 smeared in game)
            su = math.floor(min(c["uv"][0] for c in cs)); sv = math.floor(min(c["uv"][1] for c in cs))
            for c in cs:
                c["uv"] = (c["uv"][0] - su, c["uv"][1] - sv)
            tris.append(list(reversed(cs)))
            tri_m.append(poly.material_index)
        slots = [m.name.split(".")[0] if m else "" for m in o.data.materials]
        # FBX exports every slot as "Default-Material"; the extractor's materials_by_mesh has Rust's real names
        real = cfg.get("slot_names", {}).get(o.name.split(".")[0]) or cfg.get("slot_names", {}).get(base)
        if real:
            slots = [real[i] if i < len(real) else s for i, s in enumerate(slots)] or list(real)
        print(f"[slots] {o.name}: {slots} faces per slot {[tri_m.count(i) for i in range(len(slots))]}")
        parts.append({"name": o.name, "base": base, "verts": verts, "tris": tris, "tri_m": tri_m, "slots": slots})

    # Auto-orient: Rust's FBX files don't all use the same forward axis (the SAR world model's barrel lies along
    # Blender X, its viewmodel's along -Y). BO3 wants the barrel along +X, so rotate about Z until the longest
    # axis is X and the barrel mesh is at the +X end.
    if cfg.get("auto_orient", True):
        allp = [v["pos"] for p in parts for v in p["verts"]]
        bar = [v["pos"] for p in parts if p["base"] == cfg.get("barrel_mesh", "barrel") for v in p["verts"]]
        ext = [max(q[i] for q in allp) - min(q[i] for q in allp) for i in range(3)]
        c_all = [sum(q[i] for q in allp) / len(allp) for i in range(3)]
        c_bar = [sum(q[i] for q in bar) / len(bar) for i in range(3)] if bar else c_all
        if not bar:
            # one-piece gun: no barrel mesh, so take the front as the end away from the trigger (it sits behind the
            # middle of every Rust gun), mirrored about the bounding box centre
            trig = [v["pos"] for p in parts for v in p["verts"] if v["group"] == cfg.get("trigger_group", "trigger")]
            box_c = [(max(q[i] for q in allp) + min(q[i] for q in allp)) / 2 for i in range(3)]
            if trig:
                t_c = [sum(q[i] for q in trig) / len(trig) for i in range(3)]
                c_bar, c_all = [2 * box_c[i] - t_c[i] for i in range(3)], box_c
            print("AUTO_ORIENT no barrel mesh, " + ("using the trigger" if trig else "no trigger either: unchanged"))
        fwd = cfg.get("forward")
        if fwd:
            # explicit override: where the muzzle points after import
            ext = [1.0, 0.0, 0.0] if fwd in ("+x", "-x") else [0.0, 1.0, 0.0]
            c_bar = [{"+x": 1, "-x": -1}.get(fwd, 0), {"+y": 1, "-y": -1}.get(fwd, 0), 0]
            c_all = [0, 0, 0]
        if ext[1] > ext[0]:
            rot = (lambda q: (q[1], -q[0], q[2])) if c_bar[1] > c_all[1] else (lambda q: (-q[1], q[0], q[2]))
        elif c_bar[0] < c_all[0]:
            rot = lambda q: (-q[0], -q[1], q[2])  # noqa: E731
        else:
            rot = None
        if rot:
            for p in parts:
                for v in p["verts"]:
                    v["pos"] = rot(v["pos"])
                for tri in p["tris"]:
                    for c in tri:
                        c["n"] = rot(c["n"])
            print("AUTO_ORIENT rotated about Z")

    # Alignment: trigger centre to cfg trigger x, bore line to y=0 / cfg bore_z
    al = cfg["align"]
    barrel = [v["pos"] for p in parts if p["base"] == cfg.get("barrel_mesh", "barrel") for v in p["verts"]]
    if not barrel:
        # one-piece gun: the front slice of the whole gun stands in for the barrel (bore height and muzzle)
        allp = [v["pos"] for p in parts for v in p["verts"]]
        if not allp:
            raise SystemExit("no meshes to align")
        x_hi, x_lo = max(q[0] for q in allp), min(q[0] for q in allp)
        frac = float(cfg.get("barrel_front_fraction", 0.12))
        barrel = [q for q in allp if q[0] >= x_hi - (x_hi - x_lo) * frac]
        print(f"BARREL_FALLBACK front {frac:.0%} of the gun ({len(barrel)} verts)")
    bmin = [min(p[i] for p in barrel) for i in range(3)]
    bmax = [max(p[i] for p in barrel) for i in range(3)]
    bore_y, bore_z = (bmin[1] + bmax[1]) / 2, (bmin[2] + bmax[2]) / 2
    tc = None
    if "hand" in al:
        # THIRDP36 world guns: Rust parents the world model to the hand's prop bone (r_prop) at the model's origin;
        # BO3 parents it to tag_weapon_right at tag_weapon (the origin). So the origin stays the hand, plus one
        # global offset (mod/third_person.json hand_offset, the same for every gun). The tags follow the real bore.
        t = tuple(al["hand"])
        al["bore_z"] = bore_z + t[2]
    elif "grip" in al:  # melee world models: the Rust OBJ's origin is where the hand holds it -> the stock grip
        t = tuple(al["grip"])
    elif "muzzle_x" in al:  # world models: no trigger bone, so place the muzzle
        t = (al["muzzle_x"] - bmax[0], -bore_y, al["bore_z"] - bore_z)
    else:
        trig = [v["pos"] for p in parts for v in p["verts"] if v["group"] == cfg.get("trigger_group", "trigger")]
        if trig:
            tc = [sum(p[i] for p in trig) / len(trig) for i in range(3)]
        else:
            # no trigger bone (Bolt Action: bolt/bullet/rifle_ROOT only): put the trigger 45% of the way from the
            # back of the gun. Only the static fallback viewmodel uses this; Rust first person aligns by the rig.
            allp = [v["pos"] for p in parts for v in p["verts"]]
            x_lo, x_hi = min(q[0] for q in allp), max(q[0] for q in allp)
            tc = [x_lo + 0.45 * (x_hi - x_lo), 0.0, 0.0]
            print("TRIGGER_FALLBACK no trigger verts, using 45% of the gun's length")
        t = (al["trigger"][0] - tc[0], -bore_y, al["bore_z"] - bore_z)
    mv = lambda p: (p[0] + t[0], p[1] + t[1], p[2] + t[2])  # noqa: E731

    # Bones: root tag_weapon at origin, anim-driven tags at the stock bind poses, our own tags where the SAR has them
    bones = [{"name": "tag_weapon", "parent": -1, "offset": (0.0, 0.0, 0.0), **IDENT}]
    for name, pose in cfg.get("fixed_bones", {}).items():
        bones.append({"name": name, "parent": 0, "offset": tuple(pose["offset"]),
                      "x": tuple(pose["x"]), "y": tuple(pose["y"]), "z": tuple(pose["z"])})
    muzzle = (bmax[0] + t[0], 0.0, al["bore_z"])
    bolt = [mv(v["pos"]) for p in parts for v in p["verts"] if v["group"] == "bolt"]
    brass = tuple(sum(p[i] for p in bolt) / len(bolt) for i in range(3)) if bolt else (muzzle[0] * 0.4, 0.0, al["bore_z"])
    have = {b["name"] for b in bones}
    for name, pos in (("tag_flash", muzzle), ("tag_brass", brass), ("tag_barrel", (bmin[0] + t[0], 0.0, al["bore_z"]))):
        if name not in have:
            bones.append({"name": name, "parent": 0, "offset": pos, **IDENT})
    bidx = {b["name"]: i for i, b in enumerate(bones)}

    # Materials
    mat_names, mat_index = [], {}
    def mat_for(base):
        name = cfg["materials"].get(base) or next((v for kk, v in cfg["materials"].items() if base.startswith(kk)), None)
        name = name or "mtl_rust_default"
        if name not in mat_index:
            mat_index[name] = len(mat_names); mat_names.append(name)
        return mat_index[name]

    model = {"bones": bones, "verts": [], "faces": [], "objects": [], "materials": []}
    for oi, p in enumerate(parts):
        base_v = len(model["verts"])
        for v in p["verts"]:
            b = groups_to_bone.get(v["group"], "tag_weapon")
            model["verts"].append({"offset": mv(v["pos"]), "weights": [(bidx.get(b, 0), 1.0)]})
        mi = mat_for(p["base"])
        # per-face materials: FBX slot (Rust material) name -> "@<name>" entry in the JSON's materials map
        slot_mi = {si: mat_for("@" + sn) for si, sn in enumerate(p.get("slots", [])) if "@" + sn in cfg["materials"]}
        for ti, tri in enumerate(p["tris"]):
            model["faces"].append({"object": oi, "material": slot_mi.get(p["tri_m"][ti], mi), "corners": [
                {"vert": base_v + c["v"], "normal": c["n"], "color": (255, 255, 255, 255), "uv": [c["uv"]]} for c in tri]})
        model["objects"].append({"name": p["name"]})
    model["materials"] = [{"name": n, "type": "Lambert", "image": f"{n}_c.tif"} for n in mat_names]
    for i, b in enumerate(model["bones"]):
        b["index"] = i
    for i, v in enumerate(model["verts"]):
        v["index"] = i

    errs = xbin.check_xmodel(model)
    if errs:
        raise SystemExit("model check failed: " + "; ".join(errs))
    out = Path(cfg["out"]); out.parent.mkdir(parents=True, exist_ok=True)
    if out.suffix.lower() == ".xmodel_bin":
        xbin.write_xmodel_bin(model, out, comment=f"bo3-rust: {Path(cfg['fbx']).name} -> {out.name}")
    else:
        xbin.write_xmodel_export(model, out, comment=f"bo3-rust: {Path(cfg['fbx']).name} -> {out.name}")
    allp = [v["offset"] for v in model["verts"]]
    report = {"translate": t, "trigger_centre_before": tc, "bore_before": [bore_y, bore_z],
              "bbox_min": [min(p[i] for p in allp) for i in range(3)], "bbox_max": [max(p[i] for p in allp) for i in range(3)],
              "bones": {b["name"]: b["offset"] for b in bones}, "materials": mat_names,
              "objects": [p["name"] for p in parts], "verts": len(allp), "faces": len(model["faces"])}
    if cfg.get("report"):
        Path(cfg["report"]).write_text(json.dumps(report, indent=2))
    print("XMODEL_OK", out, json.dumps({k: report[k] for k in ("verts", "faces", "bbox_min", "bbox_max")}))


main()
