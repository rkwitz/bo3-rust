"""Blender (5.x) script: load BO3 models (.xmodel_bin or .xmodel_export) posed by an .xanim_bin frame,
as a reference for lining Rust guns up with the BO3 viewmodel hands. Optionally renders a side view.

    blender -b --factory-startup --python tools/blender_bo3_reference.py -- \
        --anim <vm_ap9_idle.XANIM_BIN> --frame 0 \
        --model <c_t7_mp_warrior_viewhands.XMODEL_BIN> \
        --model <wpn_t7_smg_ap9_view.XMODEL_BIN> --model <wpn_t7_smg_ap9_mag_view.XMODEL_BIN> \
        --model <rust_sar_view.xmodel_export> \
        --save reference/bo3/alignment/ap9_vs_sar.blend --render reference/bo3/alignment/side.png

Every model is skinned to the anim frame (bones the anim doesn't have keep their bind pose relative to
their parent) and baked into a static mesh, one object per model, plus empties for tag_* bones. Units
stay in BO3 inches. Without --anim the models are shown in bind pose.
"""
import argparse
import math
import sys
from pathlib import Path

import bpy
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
import xbin  # noqa: E402

COLORS = [(0.8, 0.6, 0.5, 1), (0.3, 0.3, 0.35, 1), (0.25, 0.25, 0.3, 1), (0.9, 0.35, 0.1, 1), (0.2, 0.6, 0.9, 1)]


def pose_matrix(p) -> Matrix:
    m = Matrix.Identity(4)
    for c, key in enumerate(("x", "y", "z")):
        for r in range(3):
            m[r][c] = p[key][r]
    m.translation = Vector(p["offset"])
    return m


def load_model(path: Path) -> dict:
    low = path.name.lower()
    return xbin.read_xmodel_export(path) if low.endswith("_export") else xbin.read_xmodel(path)


def build(model: dict, name: str, anim_pose: dict, color, tags: bool):
    bind = [pose_matrix(b) for b in model["bones"]]
    world = []
    for i, b in enumerate(model["bones"]):
        if b["name"].lower() in anim_pose:
            world.append(anim_pose[b["name"].lower()])
        elif b["parent"] >= 0:
            world.append(world[b["parent"]] @ bind[b["parent"]].inverted() @ bind[i])
        else:
            world.append(bind[i])
    skin = [world[i] @ bind[i].inverted() for i in range(len(bind))]
    pos = []
    for v in model["verts"]:
        p = Vector(v["offset"]); acc = Vector((0, 0, 0))
        for bi, w in v["weights"]:
            acc += (skin[bi] @ p) * w
        pos.append(acc)
    faces = [[c["vert"] for c in reversed(f["corners"])] for f in model["faces"]]  # back to CCW for Blender
    me = bpy.data.meshes.new(name)
    me.from_pydata([tuple(p) for p in pos], [], faces)
    me.update()
    mat = bpy.data.materials.new(name + "_mat"); mat.diffuse_color = color
    me.materials.append(mat)
    ob = bpy.data.objects.new(name, me); bpy.context.collection.objects.link(ob)
    if tags:
        for i, b in enumerate(model["bones"]):
            if b["name"].lower().startswith("tag_"):
                e = bpy.data.objects.new(f"{name}:{b['name']}", None)
                e.empty_display_type = "ARROWS"; e.empty_display_size = 1.0
                e.matrix_world = world[i]; bpy.context.collection.objects.link(e)
    return ob


def render_side(path: Path, objs):
    scn = bpy.context.scene
    pts = [o.matrix_world @ Vector(c) for o in objs for c in o.bound_box]
    mn = Vector([min(p[i] for p in pts) for i in range(3)]); mx = Vector([max(p[i] for p in pts) for i in range(3)])
    ctr = (mn + mx) / 2
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam")); scn.collection.objects.link(cam)
    cam.data.type = "ORTHO"; cam.data.ortho_scale = max(mx.x - mn.x, mx.z - mn.z) * 1.1
    cam.location = (ctr.x, mn.y - 100, ctr.z); cam.rotation_euler = (math.radians(90), 0, 0)
    cam.data.clip_end = 1000
    scn.camera = cam
    sun = bpy.data.objects.new("sun", bpy.data.lights.new("sun", "SUN")); scn.collection.objects.link(sun)
    sun.rotation_euler = (math.radians(60), 0, math.radians(-30))
    scn.render.engine = "BLENDER_WORKBENCH"
    scn.display.shading.color_type = "MATERIAL"
    scn.render.resolution_x, scn.render.resolution_y = 1600, 900
    scn.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)


def render_fp(path: Path, fov_deg: float):
    """First-person view: camera at the BO3 viewmodel origin (tag_camera) looking down +X, Z up."""
    scn = bpy.context.scene
    cam = bpy.data.objects.new("fpcam", bpy.data.cameras.new("fpcam")); scn.collection.objects.link(cam)
    cam.location = (0, 0, 0); cam.rotation_euler = (math.radians(90), 0, math.radians(-90))
    cam.data.sensor_fit = "HORIZONTAL"; cam.data.angle = math.radians(fov_deg); cam.data.clip_start = 0.5; cam.data.clip_end = 2000
    scn.camera = cam
    sun = bpy.data.objects.new("sun", bpy.data.lights.new("sun", "SUN")); scn.collection.objects.link(sun)
    sun.rotation_euler = (math.radians(50), 0, math.radians(-120))
    scn.render.engine = "BLENDER_WORKBENCH"; scn.display.shading.color_type = "MATERIAL"
    scn.render.resolution_x, scn.render.resolution_y = 1600, 900
    scn.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--anim"); ap.add_argument("--frame", type=int, default=0)
    ap.add_argument("--model", action="append", default=[])
    ap.add_argument("--save"); ap.add_argument("--render"); ap.add_argument("--no-tags", action="store_true")
    ap.add_argument("--fp", help="also render a first-person view to this png"); ap.add_argument("--fov", type=float, default=80.0)
    a = ap.parse_args(sys.argv[sys.argv.index("--") + 1:])
    bpy.ops.wm.read_factory_settings(use_empty=True)
    anim_pose = {}
    if a.anim:
        an = xbin.read_xanim(a.anim)
        fr = an["frames"][min(a.frame, len(an["frames"]) - 1)]["parts"]
        anim_pose = {p["name"].lower(): pose_matrix(fr[p["index"]]) for p in an["parts"]}
    objs = []
    for i, mp in enumerate(a.model):
        p = Path(mp)
        objs.append(build(load_model(p), p.stem.split(".")[0], anim_pose, COLORS[i % len(COLORS)], not a.no_tags))
        print("LOADED", p.name, len(objs[-1].data.vertices), "verts")
    if a.save:
        Path(a.save).parent.mkdir(parents=True, exist_ok=True)
        bpy.ops.wm.save_as_mainfile(filepath=str(Path(a.save).resolve()))
    if a.render:
        Path(a.render).parent.mkdir(parents=True, exist_ok=True)
        render_side(Path(a.render).resolve(), objs)
    if a.fp:
        Path(a.fp).parent.mkdir(parents=True, exist_ok=True)
        render_fp(Path(a.fp).resolve(), a.fov)


main()
