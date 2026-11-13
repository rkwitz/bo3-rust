"""Blender (5.x) script: dump skinned meshes + armature rest pose from FBX files to JSON (Blender world space).

    blender -b --factory-startup --python tools/blender_dump_skinned.py -- out.json a.fbx [b.fbx ...]

For each mesh: triangulated corners (vertex index, split normal, uv), per-vertex world position and up to 4
bone weights (by bone name), material names per triangle. For each armature: bone rest heads and full rest
matrices in world space. tools/rust_viewmodel.py fits this to the Unity-space Avatar pose and builds the
BO3 viewmodel from it.
"""
import json
import sys

import bmesh
import bpy


def main():
    args = sys.argv[sys.argv.index("--") + 1:]
    out, fbxs = args[0], args[1:]
    bpy.ops.wm.read_factory_settings(use_empty=True)
    result = {"files": []}
    for f in fbxs:
        before = set(bpy.data.objects)
        bpy.ops.import_scene.fbx(filepath=f)
        objs = [o for o in bpy.data.objects if o not in before]
        entry = {"fbx": f, "meshes": [], "armatures": []}
        for o in objs:
            if o.type == "ARMATURE":
                bones = {}
                for b in o.data.bones:
                    m = o.matrix_world @ b.matrix_local
                    bones[b.name] = {"parent": b.parent.name if b.parent else None,
                                     "matrix": [list(r) for r in m]}
                entry["armatures"].append({"name": o.name, "bones": bones})
            elif o.type == "MESH":
                me = o.data.copy()
                bm = bmesh.new(); bm.from_mesh(me)
                bmesh.ops.triangulate(bm, faces=bm.faces[:])
                bm.to_mesh(me); bm.free()
                # Skinned vertex data is in the FBX root's space (Unity bind poses are relative to the renderer at
                # the animator root), but Blender may parent the mesh under armature/bone objects, so use the topmost
                # ancestor's matrix rather than the mesh object's own.
                root = o
                while root.parent is not None:
                    root = root.parent
                mw = root.matrix_world; nmat = mw.to_3x3().inverted().transposed()
                gname = {g.index: g.name for g in o.vertex_groups}
                # rigid part (no vertex groups: the Mini Crossbow's loaded arrows): its vertices are in its own
                # space, so place it with its own world matrix and weight it fully to the bone it hangs from
                rigid = None
                if not o.vertex_groups:
                    mw = o.matrix_world; nmat = mw.to_3x3().inverted().transposed()
                    p_ = o
                    while p_ is not None and rigid is None:
                        if p_.parent is not None and p_.parent_type == "BONE" and p_.parent_bone:
                            rigid = p_.parent_bone
                        p_ = p_.parent
                    print("RIGID_PART", o.name, "on bone", rigid)
                verts = []
                for v in me.vertices:
                    ws = sorted(((gname[g.group], g.weight) for g in v.groups if g.group in gname and g.weight > 1e-4),
                                key=lambda x: -x[1])[:4]
                    tot = sum(w for _, w in ws) or 1.0
                    if rigid is not None:
                        ws, tot = [(rigid, 1.0)], 1.0
                    verts.append({"p": list(mw @ v.co), "w": [[n, w / tot] for n, w in ws]})
                uvl = me.uv_layers.active.data if me.uv_layers.active else None
                cn = me.corner_normals
                tris = []
                for poly in me.polygons:
                    cs = []
                    for li in poly.loop_indices:
                        n = (nmat @ cn[li].vector).normalized()
                        uv = uvl[li].uv if uvl else (0.0, 0.0)
                        cs.append([me.loops[li].vertex_index, list(n), [uv[0], uv[1]]])
                    tris.append({"m": poly.material_index, "c": cs})
                mats = [m.name if m else "" for m in o.data.materials]
                entry["meshes"].append({"name": o.name, "verts": verts, "tris": tris, "materials": mats})
        result["files"].append(entry)
    with open(out, "w") as fh:
        json.dump(result, fh)
    print("DUMP_OK", out, [(len(e["meshes"]), len(e["armatures"])) for e in result["files"]])


main()
