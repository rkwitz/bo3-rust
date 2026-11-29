"""Rust first-person arms + gun + animations -> BO3 viewmodel xmodel, skeleton xmodel and xanims (all *_bin).

Called by tools/build.py for weapons whose mod/weapons/<w>.json has a "rust_anims" section. Inputs:
  - skinned_dump.json from tools/blender_dump_skinned.py (Rust's new_hands.fbx + v_<gun>.fbx, Blender space)
  - the hands and gun Avatars and the gun's AnimationClips (AssetStudio jsonDump), see tools/unity_anim.py
  - from your Mod Tools: the AP9 (Kuda) skeleton model and idle anim, for BO3's camera/torso/hand bones

Spaces: Blender (FBX import) -> Unity animator space u = 100 * (-bx, bz, -by), fitted exactly against the Avatar
rest pose. Unity -> BO3 viewmodel anim space: camera-relative (Rust puts the viewmodel skeleton at
"camera_offset" from the camera), then X = u.z (forward), Y = -u.x (left), Z = u.y (up), metres -> inches.

How it fits BO3:
  - One model (rust_<w>_view): root tag_weapon, then the Rust arm and gun bones (prefixed "rs_"), tag_flash and
    tag_brass under the gun body bone. BO3 still draws the character's viewhands, so every anim parks the BO3 arm
    bones (J_*) far below the view; only Rust's arms are seen.
  - One skeleton model (rust_<w>_skeleton) = AP9 skeleton's viewhands/camera bones + our model's bones under
    tag_weapon. xanim GDT entries name it as their "model" so the linker knows the hierarchy.
  - Anims key tag_torso / TAG_WEAPON_* / tag_weapon at the AP9 idle pose and every Rust bone at its absolute
    pose from the Rust clip. ADS anims (2 parts, like stock) move tag_torso by the rigid change of the gun root
    between Rust's idle and idle_ADS clips.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path

import unity_anim as U
import xbin

INCH = 39.37
M = [[0, 0, 1], [-1, 0, 0], [0, 1, 0]]  # Unity (x right, y up, z fwd) -> BO3 (x fwd, y left, z up)


# ---------------------------------------------------------------- small linear algebra (3x3 / 4x4 lists)
def mm3(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)] for i in range(3)]


def tr3(a):
    return [[a[j][i] for j in range(3)] for i in range(3)]


def mv3(a, v):
    return [sum(a[i][k] * v[k] for k in range(3)) for i in range(3)]


def orthonormal(r):
    """Columns of r -> nearest orthonormal frame (Gram-Schmidt on X, Y)."""
    x = [r[i][0] for i in range(3)]; y = [r[i][1] for i in range(3)]
    def norm(v):
        n = math.sqrt(sum(c * c for c in v)) or 1.0
        return [c / n for c in v]
    def cross(a, b):
        return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]
    x = norm(x); d = sum(x[i] * y[i] for i in range(3)); y = norm([y[i] - d * x[i] for i in range(3)])
    z = cross(x, y)
    return [[x[i], y[i], z[i]] for i in range(3)]


def pose_from(r, t):
    return {"offset": tuple(t), "x": tuple(r[i][0] for i in range(3)), "y": tuple(r[i][1] for i in range(3)),
            "z": tuple(r[i][2] for i in range(3))}


def pose_mat(p):
    r = [[p["x"][i], p["y"][i], p["z"][i]] for i in range(3)]
    return r, list(p["offset"])


def compose(a, b):
    """(ra, ta) * (rb, tb)"""
    ra, ta = a; rb, tb = b
    return mm3(ra, rb), [ta[i] + mv3(ra, tb)[i] for i in range(3)]


def invert(a):
    r, t = a; ri = tr3(r)
    return ri, [-c for c in mv3(ri, t)]


def quat_from(r):
    tr = r[0][0] + r[1][1] + r[2][2]
    if tr > 0:
        s = math.sqrt(tr + 1.0) * 2; return ((r[2][1] - r[1][2]) / s, (r[0][2] - r[2][0]) / s, (r[1][0] - r[0][1]) / s, 0.25 * s)
    if r[0][0] > r[1][1] and r[0][0] > r[2][2]:
        s = math.sqrt(1.0 + r[0][0] - r[1][1] - r[2][2]) * 2
        return (0.25 * s, (r[0][1] + r[1][0]) / s, (r[0][2] + r[2][0]) / s, (r[2][1] - r[1][2]) / s)
    if r[1][1] > r[2][2]:
        s = math.sqrt(1.0 + r[1][1] - r[0][0] - r[2][2]) * 2
        return ((r[0][1] + r[1][0]) / s, 0.25 * s, (r[1][2] + r[2][1]) / s, (r[0][2] - r[2][0]) / s)
    s = math.sqrt(1.0 + r[2][2] - r[0][0] - r[1][1]) * 2
    return ((r[0][2] + r[2][0]) / s, (r[1][2] + r[2][1]) / s, 0.25 * s, (r[1][0] - r[0][1]) / s)


def mat_from_quat(q):
    x, y, z, w = q
    return [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]


def slerp(a, b, t):
    d = sum(a[i] * b[i] for i in range(4))
    if d < 0:
        b = tuple(-c for c in b); d = -d
    if d > 0.9995:
        q = [a[i] + t * (b[i] - a[i]) for i in range(4)]
    else:
        th = math.acos(d); s = math.sin(th)
        q = [(math.sin((1 - t) * th) * a[i] + math.sin(t * th) * b[i]) / s for i in range(4)]
    n = math.sqrt(sum(c * c for c in q))
    return tuple(c / n for c in q)


def blend(a, b, t):
    ra, ta = a; rb, tb = b
    return mat_from_quat(slerp(quat_from(ra), quat_from(rb), t)), [ta[i] + t * (tb[i] - ta[i]) for i in range(3)]


def _left_gun(at_exit, at_target) -> bool:
    """A part that left the gun (a fired arrow, an ejected case, a shell Rust parks out of sight) isn't pulled into the
    next pose over the exit fade: it would fly across the view. Both offsets are in the gun body's frame.
    SHELLSTASH28: only when one end is well outside the other (6 in further from the gun body): the M4's shells 2/4
    end the reload in the magazine tube, 7 in from their stash in the receiver but no further from the gun, and were
    left there for BO3 to pull across, through the bottom of the gun. The Waterpipe's shell (parked 15 in away at
    idle) still snaps."""
    if math.dist(at_exit, at_target) <= 6.0:
        return False
    de, dt = math.sqrt(sum(c * c for c in at_exit)), math.sqrt(sum(c * c for c in at_target))
    return abs(de - dt) > 6.0


# ---------------------------------------------------------------- space conversion
class Space:
    def __init__(self, camera_offset, depth=1.0, skel_z=1.0, skel_rot=None):
        self.c = camera_offset
        # SKELROT28: the skeleton root's own prefab rotation (weapon_data viewmodel_rig skel_rotation, a Unity
        # quaternion): Unity point = root * (offset + R_skel * u). HMLMG 5.2 deg yaw / 2.8 deg pitch, M39/L96 2.1 deg,
        # Bolt 1.6 deg, Thompson 0.8 deg; every other gun identity. Ignored before: the HMLMG sat ~130 px up-left at
        # 1440p against Ryan's Rust video
        self.R = None
        if skel_rot:
            x, y, z, w = (float(skel_rot[k]) for k in ("x", "y", "z", "w"))
            self.R = [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                      [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                      [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]
        self.depth = float(depth)  # rust_anims.depth_squash: forward (view-depth) scale about the camera
        # SKELZ26: the skeleton root's own z scale (weapon_data viewmodel_rig depth_scale[1]) works about the skeleton
        # root, which sits at camera_offset, not about the camera: Unity point = root * (offset + skeleton_scale * u)
        self.skel_z = float(skel_z)

    def point(self, u):
        if self.R:
            u = mv3(self.R, u)
        p = [u[0] + self.c[0], u[1] + self.c[1], (u[2] * self.skel_z + self.c[2]) * self.depth]
        return [p[2] * INCH, -p[0] * INCH, p[1] * INCH]

    def dir(self, u):
        if self.R:
            u = mv3(self.R, u)
        return [u[2], -u[0], u[1]]

    def matrix(self, wu):
        """Unity 4x4 (animator space) -> BO3 (r, t)."""
        r = orthonormal([[wu[i][j] for j in range(3)] for i in range(3)])
        if self.R:
            r = mm3(self.R, r)
        rb = mm3(mm3(M, r), tr3(M))
        return orthonormal(rb), self.point([wu[i][3] for i in range(3)])


def blender_to_unity(b):
    return [-100.0 * b[0], 100.0 * b[2], -100.0 * b[1]]


def blender_dir_to_unity(n):
    return [-n[0], n[2], -n[1]]


def sliver(tri, verts, max_area=0.5, min_area=1e-4) -> bool:
    """True for a triangle the linker would warn about: degenerate (no surface; "Degenerate triangle") or zero UV
    area on a small surface ("Texture stretching"). Areas in BO3 square inches."""
    p = [[x * 100 * INCH for x in verts[c[0]]["p"]] for c in tri["c"]]
    u = [p[1][i] - p[0][i] for i in range(3)]; v = [p[2][i] - p[0][i] for i in range(3)]
    x = [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]]
    area = 0.5 * math.sqrt(sum(t * t for t in x))
    w = [p[(i + 1) % 3][j] - p[i][j] for i in range(3) for j in range(3)]
    longest = max(sum(w[i * 3 + j] ** 2 for j in range(3)) for i in range(3))
    if area < min_area or (longest > 0 and 2 * area / longest < 1e-3):  # no surface, or a needle (height/length)
        return True
    uv = [c[2] for c in tri["c"]]
    au = abs((uv[1][0] - uv[0][0]) * (uv[2][1] - uv[0][1]) - (uv[2][0] - uv[0][0]) * (uv[1][1] - uv[0][1]))
    return au <= 1e-10 and area < max_area


def _fbx_skinned_raw(path):
    """MESHSPACE: {geometry name: raw vertex list} for each skinned geometry of a binary FBX."""
    import struct, zlib
    data = Path(path).read_bytes()
    wide = struct.unpack("<I", data[23:27])[0] >= 7500
    def node(off):
        if wide:
            end, np_, _ = struct.unpack("<QQQ", data[off:off + 24]); off += 24
        else:
            end, np_, _ = struct.unpack("<III", data[off:off + 12]); off += 12
        nl = data[off]; off += 1
        if end == 0:
            return None, off
        name = data[off:off + nl].decode(errors="replace"); off += nl
        props = []
        for _ in range(np_):
            t = chr(data[off]); off += 1
            if t in "YCIFDL":
                fmt = {"Y": "<h", "C": "<?", "I": "<i", "F": "<f", "D": "<d", "L": "<q"}[t]; n = struct.calcsize(fmt)
                props.append(struct.unpack(fmt, data[off:off + n])[0]); off += n
            elif t in "fdlib":
                n, enc, cl = struct.unpack("<III", data[off:off + 12]); off += 12
                raw = data[off:off + cl]; off += cl
                raw = zlib.decompress(raw) if enc else raw
                props.append(list(struct.unpack("<%d%s" % (n, {"f": "f", "d": "d", "l": "q", "i": "i", "b": "?"}[t]), raw)))
            elif t in "SR":
                n = struct.unpack("<I", data[off:off + 4])[0]; off += 4
                props.append(data[off:off + n]); off += n
        kids = []
        while off < end:
            k, off = node(off)
            if k is None:
                break
            kids.append(k)
        return (name, props, kids), end
    off, top = 27, []
    while off < len(data) - 160:
        n, off2 = node(off)
        if n is None:
            break
        top.append(n); off = off2
    objs = next((n for n in top if n[0] == "Objects"), None)
    conns = next((n for n in top if n[0] == "Connections"), None)
    if not objs or not conns:
        return {}
    byid = {o[1][0]: o for o in objs[2] if o[1] and isinstance(o[1][0], int)}
    kids = {}
    for c in conns[2]:
        if c[1] and c[1][0] in (b"OO", b"OP"):
            kids.setdefault(c[1][2], []).append(c[1][1])
    out = {}
    for gid, o in byid.items():
        if o[0] != "Geometry":
            continue
        if not any(byid.get(k, ("",))[0] == "Deformer" and byid[k][1][2] == b"Skin" for k in kids.get(gid, [])):
            continue  # rigid meshes keep the dump (their vertices are in their own object space)
        V = next((k[1][0] for k in o[2] if k[0] == "Vertices"), None)
        if V:
            out[o[1][1].split(b"\x00")[0].decode(errors="replace")] = [V[i:i + 3] for i in range(0, len(V), 3)]
    return out


def _meshspace(dump, fbx):
    """MESHSPACE: put each skinned gun mesh at its raw FBX vertices (Unity = (-x, y, z)); report what moved."""
    try:
        raw = _fbx_skinned_raw(fbx)
    except Exception as e:  # unreadable FBX: keep the dump
        print(f"   mesh space: FBX not read ({e})"); return
    moved = []
    for me in (dump["files"][1]["meshes"] if len(dump["files"]) > 1 else []):
        r = raw.get(me["name"])
        if not r or len(r) != len(me["verts"]):
            continue
        U = [blender_to_unity(v["p"]) for v in me["verts"]]
        T = [[-p[0], p[1], p[2]] for p in r]
        worst = max(math.dist(u, t) for u, t in zip(U, T))
        if worst < 1e-4:
            continue
        a = []  # per-axis scale dump -> raw, for the normals (Blender transformed them by the inverse transpose)
        for ax in range(3):
            n = len(T); mu = sum(u[ax] for u in U) / n; mt = sum(t[ax] for t in T) / n
            vu = sum((u[ax] - mu) ** 2 for u in U) or 1e-12
            a.append(sum((u[ax] - mu) * (t[ax] - mt) for u, t in zip(U, T)) / vu)
        for v, t in zip(me["verts"], T):
            v["p"] = [-t[0] / 100.0, -t[2] / 100.0, t[1] / 100.0]  # inverse of blender_to_unity
        if all(x > 0 for x in a):
            for tri in me.get("tris", []):
                for c in tri["c"]:
                    nu = blender_dir_to_unity(c[1]); nu = [nu[i] / a[i] for i in range(3)]
                    ln = math.sqrt(sum(x * x for x in nu)) or 1.0; nu = [x / ln for x in nu]
                    c[1] = [-nu[0], -nu[2], nu[1]]
        moved.append(f"{me['name']} (max {100 * worst / 2.54:.1f} in, axis scale {', '.join(f'{x:.3f}' for x in a)})")
    print("   mesh space (Rust bind poses): " + ("; ".join(moved) if moved else "dump already matches"))


# ---------------------------------------------------------------- build
SKIP_MESHES = {"v_CharmAnchor"}  # gun-rig meshes never drawn (no material in Rust either)


def build(cfg: dict) -> dict:
    """cfg keys: dump, hands_avatar, gun_avatar, clips {name: json}, camera_offset, ap9_skeleton, ap9_idle,
    name, gun_body_bone, materials {mesh prefix: material}, hands_material, out_dir. Returns a report dict."""
    out = Path(cfg["out_dir"]); out.mkdir(parents=True, exist_ok=True)
    # Rust squashes each viewmodel in view depth (prefab root and skeleton root z scales: 0.56 on the SAR/AK,
    # 0.35 on the Bolt, 0.8 on the SKS), which magnifies it on screen. Our offsets were tuned on the SAR, so a gun
    # whose squash differs can set depth_squash = its squash / the SAR's (Bolt: 0.35 / 0.56).
    sp = Space(cfg["camera_offset"], cfg.get("depth_squash", 1.0), skel_rot=cfg.get("skel_rotation"))
    dump = json.loads(Path(cfg["dump"]).read_text())
    if cfg.get("gun_fbx"):  # MESHSPACE
        _meshspace(dump, cfg["gun_fbx"])
    hav, gav = U.load_avatar(cfg["hands_avatar"]), U.load_avatar(cfg["gun_avatar"])
    name = cfg["name"]

    # bind (rest) poses in Unity animator space: hands from the hands Avatar, gun from the gun Avatar
    def leaf_world(av):
        w = U.world_matrices(U.default_pose(av))
        return {p.split("/")[-1]: m for p, m in w.items() if p}
    hands_rest, gun_rest = leaf_world(hav), leaf_world(gav)
    arm_bones = dump["files"][0]["armatures"][0]["bones"]
    gun_bones = dump["files"][1]["armatures"][0]["bones"]
    # MELEEKNIFE28: extra rigs after the gun (dump files 2+, cfg extra_rigs): the Rust Combat Knife the melee anim
    # swings. Only their own bones (not in the arms or the gun Avatar) are added; they ride the melee clips and are
    # parked out of view in every other anim.
    ex_cfg = cfg.get("extra_rigs") or []
    ex_avs = [U.load_avatar(e["avatar"]) for e in ex_cfg]
    ex_rests = [{k: v for k, v in leaf_world(a).items() if k not in hands_rest and k not in gun_rest} for a in ex_avs]
    ex_bones = [dump["files"][2 + i]["armatures"][0]["bones"] for i in range(len(ex_cfg))]

    # The FBX's bind pose isn't always the Avatar's rest pose (Semi-Auto Pistol, Revolver, Double Barrel, Spas-12:
    # the whole gun sits 14-53 cm off). Bones bind at the Avatar rest and the mesh comes from the FBX, so move each
    # vertex by its bones' weighted (Avatar rest - FBX bind) offset, or the gun floats out of the hands.
    def bind_delta(src, rest):
        out = {}
        for n, b in src.items():
            if n in rest:
                f = blender_to_unity([b["matrix"][0][3], b["matrix"][1][3], b["matrix"][2][3]])
                out[n] = [rest[n][i][3] - f[i] for i in range(3)]
        return out
    bind_deltas = [bind_delta(arm_bones, hands_rest), bind_delta(gun_bones, gun_rest)]
    bind_deltas += [bind_delta(b, r) for b, r in zip(ex_bones, ex_rests)]  # MELEEKNIFE28

    # Full rigid move per bone (Avatar rest * FBX bind^-1), used for the shifted parts below. Where the FBX bind is
    # also rotated against the rest (Compound Bow: whole bow 81 deg, Crossbow grip/string/trigger 39 deg) a
    # translation alone leaves the part turned the wrong way ("model all over the place"). Blender bone matrices
    # map to Unity node frames by the axis swap below plus the constant FBX bone-axis correction K0 (checked on
    # every built gun: rotations match the rest to <2 deg except those parts).
    CL = [[-1.0, 0.0, 0.0], [0.0, 0.0, 1.0], [0.0, -1.0, 0.0]]
    K0 = [[1.0, 0.0, 0.0], [0.0, 0.0, 1.0], [0.0, -1.0, 0.0]]
    def unit_cols(r):
        n = [math.sqrt(sum(r[i][j] ** 2 for i in range(3))) or 1.0 for j in range(3)]
        return [[r[i][j] / n[j] for j in range(3)] for i in range(3)]
    def bind_xform(src, rest):
        out = {}
        for n, b in src.items():
            if n in rest:
                bm = [[b["matrix"][i][j] for j in range(3)] for i in range(3)]
                rb = mm3(unit_cols(mm3(mm3(CL, bm), tr3(CL))), K0)
                rr = unit_cols([[rest[n][i][j] for j in range(3)] for i in range(3)])
                r = mm3(rr, tr3(rb))
                f = blender_to_unity([b["matrix"][0][3], b["matrix"][1][3], b["matrix"][2][3]])
                rf = mv3(r, f)
                out[n] = (r, [rest[n][i][3] - rf[i] for i in range(3)])
        return out
    bind_xforms = [bind_xform(arm_bones, hands_rest), bind_xform(gun_bones, gun_rest)]
    bind_xforms += [bind_xform(b, r) for b, r in zip(ex_bones, ex_rests)]  # MELEEKNIFE28
    # ...but only where the mesh actually sits at the FBX bind. Some FBXs have stale binds for a few bones while the
    # mesh is already at the Avatar rest (Double Barrel: _ROOT_shotgun and trigger are 52 cm off, yet the main body
    # weighted to them sits at the rest; only the stock, grip and shell meshes really sit 52 cm off). Moving those
    # parts tore the gun apart (stray "wires", stock far below). Per mesh and dominant bone: shift the part only when
    # its vertices are nearer the FBX bind than the Avatar rest.
    def shifted_parts(fi, src_bones, rest, deltas):
        acc = {}
        for me in dump["files"][fi]["meshes"]:
            for v in me["verts"]:
                if not v["w"]:
                    continue
                bn = max(v["w"], key=lambda x: x[1])[0]
                a = acc.setdefault((me["name"], bn), [0.0, 0.0, 0.0, 0])
                u = blender_to_unity(v["p"])
                for i in range(3):
                    a[i] += u[i]
                a[3] += 1
        out, small, small_votes, groups = set(), [], [], {}
        for (mname, bn), a in acc.items():
            d = deltas.get(bn)
            if not d or not any(abs(c) > 1e-4 for c in d):
                continue
            b = src_bones[bn]
            f = blender_to_unity([b["matrix"][0][3], b["matrix"][1][3], b["matrix"][2][3]])
            c = [a[i] / a[3] for i in range(3)]
            r_ = [rest[bn][i][3] for i in range(3)]
            db, dr, dl = math.dist(c, f), math.dist(c, r_), math.dist(f, r_)
            if dl < 0.0254:
                # BINDSHIFT26: a sub-inch offset: a part many inches across can't tell bind from rest by its centroid
                # (Custom SMG joint2, 0.37 in: body, barrel and magazine moved down but grip and stock not, and the
                # Bolt (charging handle, own bone, no offset) stood 0.37 in proud of the receiver, over the barrel
                # collar). Decide once per model, from the parts whose centroid sits within the offset of one end
                # (Python: speedloader 0.04 in from its bind -> shift them all); with none, keep the FBX's arrangement
                small.append((mname, bn))
                if min(db, dr) < dl:
                    small_votes.append(db < dr)
                continue
            # BINDSHIFT27: parts of one mesh whose bones share the same offset are one rigid piece of a whole-rig
            # offset: they shift together, by the vertex-weighted majority (SKS: every bone 3.15 in off; the bayonet's
            # centroid sat nearer its rest and it alone stayed, 3.15 in forward of the gun)
            key = (mname, tuple(round(c_, 3) for c_ in d))
            g_ = groups.setdefault(key, [0, 0, []])
            g_[0 if db < dr else 1] += a[3]
            g_[2].append((mname, bn))
        for (mname, _d), (yes, no, members) in groups.items():
            if yes > no:
                out.update(members)
        if small_votes and sum(small_votes) * 2 > len(small_votes):
            out.update(small)
        return out
    shift_ok = [shifted_parts(0, arm_bones, hands_rest, bind_deltas[0]),
                shifted_parts(1, gun_bones, gun_rest, bind_deltas[1])]
    shift_ok += [shifted_parts(2 + i, ex_bones[i], ex_rests[i], bind_deltas[2 + i]) for i in range(len(ex_cfg))]
    print("   bind shift applied to: " + (", ".join(f"{m}/{b}" for m, b in sorted(shift_ok[1])) or "none"))

    # model bones: tag_weapon root, then Rust bones (parents first), prefixed rs_
    bones = [{"name": "tag_weapon", "parent": -1, "offset": (0.0, 0.0, 0.0), "x": (1.0, 0.0, 0.0), "y": (0.0, 1.0, 0.0), "z": (0.0, 0.0, 1.0)}]
    index = {"tag_weapon": 0}
    bind = {}
    def add_tree(src, rest):
        order, seen = [], set()
        def visit(n):
            if n in seen:
                return
            p = src[n]["parent"]
            if p and p in src:
                visit(p)
            seen.add(n); order.append(n)
        for n in src:
            visit(n)
        for n in order:
            # some gun FBXs (LR-300) carry the whole arm rig too: keep the hands' copy of a shared bone
            if n not in rest or "rs_" + n in index:
                continue
            r, t = sp.matrix(rest[n])
            p = src[n]["parent"]
            parent = index.get("rs_" + p, 0) if p else 0
            index["rs_" + n] = len(bones); bind["rs_" + n] = (r, t)
            bones.append({"name": "rs_" + n, "parent": parent, **pose_from(r, t)})
    add_tree(arm_bones, hands_rest)
    add_tree(gun_bones, gun_rest)
    for _eb, _er in zip(ex_bones, ex_rests):  # MELEEKNIFE28
        add_tree(_eb, _er)
    body = "rs_" + cfg.get("gun_body_bone", "joint14")

    # gun mesh pieces and arms mesh -> verts/faces
    model = {"bones": bones, "verts": [], "faces": [], "objects": [], "materials": []}
    mats, mat_idx = [], {}
    def mat(n):
        if n not in mat_idx:
            mat_idx[n] = len(mats); mats.append(n)
        return mat_idx[n]
    barrel_pts, gun_pts = [], []
    # MESHXFORM: gun meshes whose vertices are in their own object space (HMLMG belt rounds): Rust's prefab node of the
    # same name under the rig root places them (Unity: pos + rot * (scale * v)); used only when it brings the mesh
    # nearer its dominant bones' FBX bind than the dump's root-space vertices are
    mesh_xf = {}
    _pt = cfg.get("prefab_tree") or {}
    _body_leaf = cfg.get("gun_body_bone", "joint14")
    def _has(n, nm):
        return n.get("name") == nm or any(_has(c, nm) for c in (n.get("children") or []))
    _skel = next((c for c in (_pt.get("children") or []) if _has(c, _body_leaf)), None)
    _nodes = {c.get("name"): c for c in ((_skel or {}).get("children") or [])}
    for me in (dump["files"][1]["meshes"] if len(dump["files"]) > 1 else []):
        nd = _nodes.get(me["name"])
        if not nd or not me["verts"]:
            continue
        pos = [float(c) for c in nd.get("pos", [0, 0, 0])]; scl = [float(c) for c in nd.get("scale", [1, 1, 1])]
        rq = [float(c) for c in nd.get("rot", [0, 0, 0, 1])]
        if max(abs(c) for c in pos) < 1e-5 and max(abs(c - 1.0) for c in scl) < 1e-5 and abs(abs(rq[3]) - 1.0) < 1e-6:
            continue
        R_ = mat_from_quat(rq)
        def _xf(u, R_=R_, pos=pos, scl=scl):
            ru = mv3(R_, [u[i] * scl[i] for i in range(3)])
            return [pos[i] + ru[i] for i in range(3)]
        d0 = d1 = 0.0
        for vv in me["verts"]:
            if not vv["w"] or max(vv["w"], key=lambda x: x[1])[0] not in gun_bones:
                continue
            b_ = gun_bones[max(vv["w"], key=lambda x: x[1])[0]]
            f_ = blender_to_unity([b_["matrix"][0][3], b_["matrix"][1][3], b_["matrix"][2][3]])
            u_ = blender_to_unity(vv["p"])
            d0 += math.dist(u_, f_); d1 += math.dist(_xf(u_), f_)
        if d1 < 0.25 * d0:  # clearly at its bones only then (HMLMG rounds: 6 in -> 0.1 in); P17 v_MagBullet stays
            mesh_xf[me["name"]] = (_xf, R_)
        else:
            print(f"   mesh transform from the prefab: {me['name']} not used ({d0 / max(1, len(me['verts'])):.3f} -> "
                  f"{d1 / max(1, len(me['verts'])):.3f} m from its bones)")
    if mesh_xf:
        print("   mesh transform from the prefab: " + ", ".join(sorted(mesh_xf)))
    for fi, entry in enumerate(dump["files"]):
        for me in entry["meshes"]:
            base = me["name"].split(".")[0]
            for suf in ("_LOD0", "_HIGH"):
                base = base.replace(suf, "")
            if fi != 0 and base in SKIP_MESHES | set(cfg.get("skip_meshes") or []):
                continue  # v_CharmAnchor: the empty skin-charm hook on prefab-exported rigs (Prototype 17, M4)
            if fi == 0:
                mi = mat(cfg["hands_material"])
            elif fi >= 2:  # MELEEKNIFE28
                mi = mat(ex_cfg[fi - 2]["material"])
            else:
                mi = mat(next((v for k, v in cfg["materials"].items() if base.startswith(k)), "mtl_rust_default"))
            v0 = len(model["verts"])
            _mx = mesh_xf.get(me["name"]) if fi == 1 else None  # MESHXFORM
            for v in me["verts"]:
                u = blender_to_unity(v["p"])
                if _mx:
                    u = _mx[0](u)
                _fx = fi if fi < len(bind_xforms) else 1
                xl = bind_xforms[_fx]
                u0, moved = u, [0.0, 0.0, 0.0]
                # a vertex of a stale part that is partly weighted to a bone whose bind is fine (Double Barrel grip:
                # _ROOT_shotgun + bolt_handle) still sits in the stale space: move that share with the part's bone,
                # or it stays behind (the "little bolt" floating 52 cm above the grip)
                sh = [(bw, bn) for bn, bw in v["w"] if (me["name"], bn) in shift_ok[_fx] and bn in xl]
                lead = xl[max(sh)[1]] if sh else None
                for bn, bw in v["w"]:
                    x = xl.get(bn) if (me["name"], bn) in shift_ok[_fx] else lead
                    if x:
                        ru = mv3(x[0], u0)
                        moved = [moved[i] + bw * (ru[i] + x[1][i] - u0[i]) for i in range(3)]
                u = [u0[i] + moved[i] for i in range(3)]
                p = sp.point(u)
                ws = [(index.get("rs_" + n, 0), w) for n, w in v["w"]] or [(0, 1.0)]
                merged = {}
                for bi, w in ws:
                    merged[bi] = merged.get(bi, 0.0) + w
                # the linker warns on tiny weights: drop anything under 2% and renormalise
                kept = {bi: w for bi, w in merged.items() if w >= 0.02} or {max(merged, key=merged.get): 1.0}
                tot = sum(kept.values())
                model["verts"].append({"offset": tuple(p), "weights": [(bi, w / tot) for bi, w in kept.items()]})
                if fi == 1:
                    gun_pts.append(p)
                if fi == 1 and base.startswith(cfg.get("barrel_mesh", "barrel")):
                    barrel_pts.append(p)
            oi = len(model["objects"]); model["objects"].append({"name": me["name"]})
            # per-face materials: FBX slot (Rust material) name -> "@<name>" entry in the JSON's materials map
            slot_mi = {}
            if fi != 0:
                fslots = me.get("materials", [])
                # FBX exports every slot as "Default-Material"; materials_by_mesh (extractor) has Rust's real names
                real = (cfg.get("slot_names") or {}).get(me["name"].split(".")[0])
                if real:
                    fslots = [real[i] if i < len(real) else s for i, s in enumerate(fslots)] or list(real)
                for si, sname in enumerate(fslots):
                    hit = cfg["materials"].get("@" + sname.split(".")[0])
                    if hit:
                        slot_mi[si] = mat(hit)
                # a mesh only mapped per slot ("@<Rust material>") has no mesh-level material: faces outside the
                # mapped slots fall back to the first slot's material, not the unbuilt mtl_rust_default (Mini Crossbow)
                if slot_mi and mats[mi] == "mtl_rust_default":
                    mi = slot_mi[min(slot_mi)]
            drop = set(cfg.get("drop_bones") or []) if fi != 0 else set()
            for tri in me["tris"]:
                if sliver(tri, me["verts"]):
                    continue  # zero-UV-area slivers make the linker warn "Texture stretching"
                if drop and all(me["verts"][vi]["w"] and max(me["verts"][vi]["w"], key=lambda x: x[1])[0] in drop
                                for vi, _, _ in tri["c"]):
                    continue  # rust_anims.drop_bones: parts Rust keeps out of view (Bolt Action's spare case)
                cs = []
                # whole-tile UV shift per triangle: some Rust meshes sit far outside 0-1 (Waterpipe u up to 259,
                # v down to -7), which BO3 stores at too low a precision: the texture smeared in game. Tiling is
                # unchanged by an integer shift.
                su = math.floor(min(c[2][0] for c in tri["c"])); sv = math.floor(min(1.0 - c[2][1] for c in tri["c"]))
                for vi, n, uv in reversed(tri["c"]):  # CoD winds clockwise
                    nu_ = blender_dir_to_unity(n)
                    if _mx:  # MESHXFORM: the part's own rotation
                        nu_ = mv3(_mx[1], nu_)
                    cs.append({"vert": v0 + vi, "normal": tuple(sp.dir(nu_)), "color": (255, 255, 255, 255),
                               "uv": [(uv[0] - su, 1.0 - uv[1] - sv)]})
                model["faces"].append({"object": oi, "material": slot_mi.get(tri.get("m"), mi), "corners": cs})
    # PREFABMESH: rigid MeshRenderers in Rust's viewmodel prefab that hang off a rig bone (Crossbow: the loaded arrow;
    # Nailgun: the 16 magazine nails). Rust draws them; the FBX doesn't carry them. Skipped: LOD1+, alternate-ammo
    # variants (any component list named *Models, e.g. Crossbow arrowModels = arrowheads by ammo type), SKIP_MESHES.
    pm_tree = cfg.get("prefab_tree") or {}
    pm_rest = {**hands_rest, **gun_rest}
    pm_alt = set()
    def _pm_alts(n):
        for c in n.get("components", []):
            if isinstance(c, dict):
                for k_, v_ in c.items():
                    if k_.endswith("Models") and isinstance(v_, list):
                        pm_alt.update(x.get("m_PathID") for x in v_ if isinstance(x, dict))
        for ch in n.get("children", []):
            _pm_alts(ch)
    _pm_alts(pm_tree)
    def _pm_q(q):
        x, y, z, w_ = q
        return [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w_), 2 * (x * z + y * w_)],
                [2 * (x * y + z * w_), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w_)],
                [2 * (x * z - y * w_), 2 * (y * z + x * w_), 1 - 2 * (x * x + y * y)]]
    def _pm_trs(n):
        r_ = _pm_q(n.get("rot", [0, 0, 0, 1])); sc = n.get("scale", [1, 1, 1])
        return [[r_[i][j] * sc[j] for j in range(3)] for i in range(3)], list(n.get("pos", [0, 0, 0]))
    def _pm_comp(a, b):
        return mm3(a[0], b[0]), [a[1][i] + mv3(a[0], b[1])[i] for i in range(3)]
    pm_found = []
    def _pm_walk(n, bone, x):
        nm = n.get("name", "")
        if nm in pm_rest and "rs_" + nm in index:
            bone, x = nm, ([[1.0, 0, 0], [0, 1.0, 0], [0, 0, 1.0]], [0.0, 0.0, 0.0])
        elif bone:
            x = _pm_comp(x, _pm_trs(n))
        if n.get("_pathid") in pm_alt:
            return
        comps = [c for c in n.get("components", []) if isinstance(c, dict)]
        mf = next((c for c in comps if "m_Mesh" in c and "m_Bones" not in c), None)
        if bone and mf and mf["m_Mesh"].get("m_PathID") and not any(f"_LOD{i}" in nm for i in range(1, 6)) \
                and nm not in SKIP_MESHES and not any("m_Bones" in c for c in comps):
            pm_found.append((nm, bone, x, str(mf["m_Mesh"]["m_PathID"])))
        for ch in n.get("children", []):
            _pm_walk(ch, bone, x)
    if pm_tree:
        _pm_walk(pm_tree, None, None)
    rr_ = Path(cfg["ref_dir"]).parent if cfg.get("ref_dir") else None  # reference/rust
    for nm, bone, x, pid in pm_found:
        objs = []
        for d_ in ([Path(cfg["ref_dir"]) / "meshes"] if cfg.get("ref_dir") else []) + \
                  ([rr_ / "_projectiles", rr_ / "_mods" / "meshes"] if rr_ else []):
            objs = sorted(d_.glob(f"**/* @{pid}.obj"))
            if objs:
                break
        if not objs:
            print(f"   prefab mesh {nm} on {bone}: mesh @{pid} not extracted, skipped")
            continue
        mname = objs[0].name.split(" @")[0]
        rmats = (cfg.get("slot_names") or {}).get(mname) or []
        mtl = next((cfg["materials"].get("@" + r_) for r_ in rmats if cfg["materials"].get("@" + r_)), None)
        if not mtl and cfg.get("projectile_texture") in rmats:
            mtl = f"mtl_{name}_projectile"
        if not mtl:
            print(f"   prefab mesh {nm} on {bone}: no built material for {rmats}, skipped")
            continue
        mi = mat(mtl)
        rw = pm_rest[bone]
        rb_ = [[rw[i][j] for j in range(3)] for i in range(3)]; tb_ = [rw[i][3] for i in range(3)]
        a_ = _pm_comp((rb_, tb_), x)
        V_, VT_, VN_, F_ = [], [], [], []
        for line in objs[0].read_text(encoding="utf-8", errors="replace").splitlines():
            t_ = line.split()
            if not t_:
                continue
            if t_[0] == "v":
                V_.append([float(c) for c in t_[1:4]])
            elif t_[0] == "vt":
                VT_.append([float(c) for c in t_[1:3]])
            elif t_[0] == "vn":
                VN_.append([float(c) for c in t_[1:4]])
            elif t_[0] == "f":
                ix = [tuple(int(q) - 1 if q else -1 for q in (c.split("/") + ["", ""])[:3]) for c in t_[1:]]
                F_ += [[ix[0], ix[k], ix[k + 1]] for k in range(1, len(ix) - 1)]
        v0 = len(model["verts"]); bi_ = index["rs_" + bone]
        pts = []
        for q in V_:
            u = [a_[1][i] + mv3(a_[0], [-q[0], q[1], q[2]])[i] for i in range(3)]
            pp = sp.point(u); pts.append(pp)
            model["verts"].append({"offset": tuple(pp), "weights": [(bi_, 1.0)]})
        nrm = []
        for q in VN_:
            nn = sp.dir(mv3(a_[0], [-q[0], q[1], q[2]])); ln = math.sqrt(sum(c * c for c in nn)) or 1.0
            nrm.append(tuple(c / ln for c in nn))
        oi = len(model["objects"]); model["objects"].append({"name": nm})
        for tri in F_:
            P3 = [pts[c[0]] for c in tri]
            e1 = [P3[1][i] - P3[0][i] for i in range(3)]; e2 = [P3[2][i] - P3[0][i] for i in range(3)]
            g = [e1[1] * e2[2] - e1[2] * e2[1], e1[2] * e2[0] - e1[0] * e2[2], e1[0] * e2[1] - e1[1] * e2[0]]
            # PREFABSLIVER: same sliver rule as the FBX meshes (linker "Error:Triangle:Texture" on the crossbow arrow)
            area_ = 0.5 * math.sqrt(sum(x_ * x_ for x_ in g))
            longest_ = max(sum((P3[(k_ + 1) % 3][i] - P3[k_][i]) ** 2 for i in range(3)) for k_ in range(3))
            uv_ = [VT_[c[1]] if 0 <= c[1] < len(VT_) else (0.0, 0.0) for c in tri]
            au_ = abs((uv_[1][0] - uv_[0][0]) * (uv_[2][1] - uv_[0][1]) - (uv_[2][0] - uv_[0][0]) * (uv_[1][1] - uv_[0][1]))
            if area_ < 1e-4 or (longest_ > 0 and 2 * area_ / longest_ < 1e-3) or (au_ <= 1e-10 and area_ < 0.5):
                continue
            ns = [nrm[c[2]] if 0 <= c[2] < len(nrm) else (0.0, 0.0, 1.0) for c in tri]
            avg = [sum(n_[i] for n_ in ns) for i in range(3)]
            order = tri if sum(g[i] * avg[i] for i in range(3)) < 0 else list(reversed(tri))  # CoD: clockwise
            model["faces"].append({"object": oi, "material": mi, "corners": [
                {"vert": v0 + c[0], "normal": nrm[c[2]] if 0 <= c[2] < len(nrm) else (0.0, 0.0, 1.0),
                 "color": (255, 255, 255, 255),
                 "uv": [(VT_[c[1]][0], 1.0 - VT_[c[1]][1]) if 0 <= c[1] < len(VT_) else (0.0, 0.0)]} for c in order]})
        print(f"   prefab mesh {nm} ({mname}, {len(V_)} verts) on rs_{bone}, material {mtl}")
    # only materials a kept face uses: a mesh dropped whole by drop_bones (v_CharmAnchor, the empty skin-charm hook on
    # the Prototype 17 / M4 prefab rigs) would otherwise leave its fallback material in the model, and the linker
    # stops on it ("Material mtl_rust_default was not found in gdtDB")
    used = sorted({f["material"] for f in model["faces"]})
    remap = {old: new for new, old in enumerate(used)}
    for f in model["faces"]:
        f["material"] = remap[f["material"]]
    mats = [mats[i] for i in used]
    model["materials"] = [{"name": n, "type": "Lambert", "image": f"{n}_c.tif"} for n in mats]

    # tag_flash at the muzzle (front of the barrel, on the bore line), tag_brass at the bolt; both under the gun body
    barrel_pts = barrel_pts or gun_pts  # one-piece gun (barrel_mesh "auto"): front slice of the whole gun
    fx = max(p[0] for p in barrel_pts)
    front = [p for p in barrel_pts if p[0] > fx - 0.6]
    muzzle = [fx, sum(p[1] for p in front) / len(front), sum(p[2] for p in front) / len(front)]
    brass = list(bind.get("rs_bolt", bind[body])[1])
    for tag, pos in (("tag_flash", muzzle), ("tag_brass", brass)):
        r = bind[body][0]
        index[tag] = len(bones); bind[tag] = (r, pos)
        bones.append({"name": tag, "parent": index[body], **pose_from(r, pos)})
    # SPINUP4: BO3's minigun spins a barrel tag in code: a chain of the candidate tag names under the Rust barrel bone,
    # on the barrel's axis (+X along the gun), with the barrel's vertices on the last tag, so whichever name the engine
    # spins turns the barrel
    _spin_chain = []
    _sb = ("rs_" + cfg["spin_bone"]) if cfg.get("spin_bone") else None
    if _sb and _sb in index:
        _bi = index[_sb]
        _pts = [v["offset"] for v in model["verts"] if any(b_ == _bi and w_ > 0.5 for b_, w_ in v["weights"])]
        if _pts:
            _c = [sum(p[i] for p in _pts) / len(_pts) for i in range(3)]
            # SPINREST26: BO3 replaces the spin tag's local rotation with its code spin (a roll about local X), so
            # any rotation a tag has against its parent is thrown away in game: SPINUP4 (tags in the gun frame under
            # the Rust barrel bone) showed the barrels turned 90 deg about up, SPINAXIS25 (Z along the barrel) turned
            # them 90 deg about left. Now a plain helper bone (not a spin tag name) carries the gun-body frame (+X along
            # the barrel) at the barrel centre, and every spin tag sits on it with an identity local rotation and zero
            # offset: at rest the barrels are where they were before SPINUP4, and a roll spins them about the barrel.
            _r = bind[body][0]
            # SPINAXIS27: Rust's spin clip turns the barrel bone about its own Unity X through the bone's origin
            # (= the gun frame's +X here); the vertex centroid sat 0.82 in off that line (the cluster mesh isn't
            # symmetric), so the barrels wobbled as they spun. The helper sits on the true axis, nearest the centroid
            _ox = [_r[i][0] for i in range(3)]
            _o = bind[_sb][1]
            _s = sum((_c[i] - _o[i]) * _ox[i] for i in range(3))
            _off = math.sqrt(sum((_c[i] - _o[i] - _s * _ox[i]) ** 2 for i in range(3)))
            _c = [_o[i] + _s * _ox[i] for i in range(3)]
            print(f"   SPINAXIS27: spin axis through the Rust barrel bone origin; helper moved {_off:.3f} in onto it")
            _ax = _sb + "_spinaxis"
            index[_ax] = len(bones); bind[_ax] = (_r, _c)
            bones.append({"name": _ax, "parent": _bi, **pose_from(_r, _c)})
            _spin_chain.append(_ax)
            _par = index[_ax]
            for tag in cfg.get("spin_tags") or []:
                if tag in index:
                    continue
                index[tag] = len(bones); bind[tag] = (_r, _c)
                bones.append({"name": tag, "parent": _par, **pose_from(_r, _c)})
                _spin_chain.append(tag)
                _par = index[tag]
            for v in model["verts"]:
                v["weights"] = [((_par if b_ == _bi else b_), w_) for b_, w_ in v["weights"]]
            print(f"   SPINREST26: spin tags {' > '.join(_spin_chain)} under {_sb} at {[round(x, 2) for x in _c]}; "
                  f"{len(_pts)} barrel vertices on {_spin_chain[-1]}")
    for i, b in enumerate(bones):
        b["index"] = i
    for i, v in enumerate(model["verts"]):
        v["index"] = i
    names_g = U.tos(gav)
    leaf_path = {p.split("/")[-1]: p for p in names_g.values() if p}

    names_h = U.tos(hav)
    hand_path = {p.split("/")[-1]: p for p in names_h.values() if p}
    ex_path = []  # MELEEKNIFE28: per extra rig {leaf: "§X<i>/<path>"}
    ex_rest_local = []
    for i, a in enumerate(ex_avs):
        nm = U.tos(a)
        ex_path.append({p.split("/")[-1]: f"§X{i}/" + p for p in nm.values() if p and p.split("/")[-1] in ex_rests[i]})
        dp = U.default_pose(a)
        ex_rest_local.append({f"§X{i}/" + k: v for k, v in dp.items() if k})

    def _hblend(pa_, pb_, w_, skip=()):
        """HBLEND28: a crossfade between two poses (leaf -> (r, t)) the way Unity's Animator blends, per bone in its
        parent's frame, composed down the hierarchy. A world-space blend let a part's straight-line path leave the
        part it rides while the gun turned: the M4's shells, moving from the magazine tube to the receiver over the
        reload's exit fade, cut through the bottom of the gun. Parts in `skip` keep pa_ (in world space)."""
        if w_ <= 0:
            return pa_
        def par(k):
            pth = leaf_path.get(k) or hand_path.get(k)
            if not pth or "/" not in pth:
                return None
            p_ = pth.split("/")[-2]
            return p_ if p_ in pa_ and p_ in pb_ else None
        def depth(k):
            pth = leaf_path.get(k) or hand_path.get(k) or k
            return pth.count("/")
        out_ = {}
        for k in sorted(pa_, key=depth):
            v = pa_[k]
            if k not in pb_ or k in skip:
                out_[k] = v
                continue
            if w_ >= 1:
                out_[k] = pb_[k]
                continue
            p_ = par(k)
            if p_ is None or p_ not in out_:
                out_[k] = blend(v, pb_[k], w_)
                continue
            la = compose(invert(pa_[p_]), v); lb = compose(invert(pb_[p_]), pb_[k])
            out_[k] = compose(out_[p_], blend(la, lb, w_))
        return out_

    def rust_world(frame):
        # frame = (gun-avatar sample, hands-avatar sample). Most clips animate the arms through paths the gun Avatar
        # also has, but some (LR-300: its Avatar nests the rig under "Armature/") only reach the arms through the
        # hands Avatar's paths, so arm bones are taken from the hands sample whenever it has them.
        fg, fh = frame
        w = U.world_matrices(fg)
        out = {leaf: sp.matrix(w[p]) for leaf, p in leaf_path.items() if p in w}
        if fh is not None:
            wh = U.world_matrices(fh)
            for leaf, p in hand_path.items():
                if p in wh:
                    out[leaf] = sp.matrix(wh[p])
        for i, mp in enumerate(ex_path):  # MELEEKNIFE28
            src = fh if fh is not None and any(k in fh for k in mp.values()) else ex_rest_local[i]
            we = U.world_matrices({k: v for k, v in src.items() if k.startswith(f"§X{i}/")})
            for leaf, p in mp.items():
                if p in we:
                    out[leaf] = sp.matrix(we[p])
        return out


    clips, report = {}, {"anims": {}, "events": {}}
    melee_raw = {}  # MELEEKNIFE28

    def _lerp_trs(a, b, w):
        """(t, q, s) local transforms: a -> b by w (q slerped the short way)"""
        qa, qb = a[1], b[1]
        if sum(qa[j] * qb[j] for j in range(4)) < 0:
            qb = tuple(-c for c in qb)
        q = [qa[j] * (1 - w) + qb[j] * w for j in range(4)]
        nq = math.sqrt(sum(c * c for c in q)) or 1.0
        return (tuple(a[0][j] * (1 - w) + b[0][j] * w for j in range(3)), tuple(c / nq for c in q),
                tuple(a[2][j] * (1 - w) + b[2][j] * w for j in range(3)))
    sprint_src = None  # SPRINTLOWER
    animated = {}  # clip -> gun bone paths it animates
    sdefs = {}  # reference/rust/<gun>/sound_defs.json next to anims/: names the PlaySoundFirstPerson events
    for cname, path in cfg["clips"].items():
        sd = Path(path).parent.parent / "sound_defs.json"
        if sd.exists() and sd not in sdefs:
            sdefs[sd] = json.loads(sd.read_text(encoding="utf-8"))
        clip = U.load_clip(path)
        frames, fps = U.sample(clip, gav)
        frames_h, _ = U.sample(clip, hav)
        frames = [(f, frames_h[i] if i < len(frames_h) else None) for i, f in enumerate(frames)]
        clips[cname] = (frames, fps, U.events(clip, sdefs.get(Path(path).parent.parent / "sound_defs.json")))
        gnames = U.clip_names(clip, gav)  # BINDROOT
        animated[cname] = {gnames[h] for h, _, _ in U.bindings_layout(clip) if h in gnames}
        if cname in (cfg.get("melee_clips") or {}):
            melee_raw[cname] = (clip, frames)

    # MELEEKNIFE28: each melee clip (Rust Combat Knife slash) on this gun: cut to the melee time, the extra rigs
    # (the knife) sampled into the hands frames, the gun's own bones held at the idle's first pose (the knife clip
    # doesn't move them) and marked "§DROP" with how far the gun is lowered out of view this frame (eased down over
    # fade_s, held, eased back), and the arms and knife blended from / back into the idle over fade_s.
    mk = cfg.get("melee_knife") or {}
    idle_c = clips.get(cfg.get("idle_clip", "idle")) or clips.get("idle")
    for cname, (clip, frames) in melee_raw.items():
        fps = clips[cname][1]
        n = max(2, min(len(frames), int(round(float(mk.get("length_s", 0.8)) * fps)) + 1))
        frames = frames[:n]
        ex_s = [U.sample(clip, a)[0] for a in ex_avs]
        i0g, i0h = idle_c[0][0] if idle_c else (None, None)
        fade = max(1, int(round(float(mk.get("fade_s", 0.1)) * fps)))
        fade_out = max(1, int(round(float(mk.get("fade_out_s", mk.get("fade_s", 0.1))) * fps)))  # back up from low
        drop = float(mk.get("drop_in", 30.0))
        gun_only = {p for p in (i0g or {}) if p and p.split("/")[-1] not in hand_path}
        def _ease(x):
            x = max(0.0, min(1.0, x))
            return x * x * (3 - 2 * x)
        # the knife viewmodel's rig stands ~1.4 m lower than a gun's (each Rust viewmodel prefab places its own rig
        # under the camera): move the clip's arms and knife so its neck sits where the gun idle's neck does
        def _neck(fh_):
            if not fh_:
                return None
            wn = U.world_matrices({k_: v_ for k_, v_ in fh_.items() if not k_.startswith("§")})
            nk = next((p_ for p_ in wn if p_.endswith("/neck")), None)
            return [wn[nk][i][3] for i in range(3)] if nk else None
        _n0, _n1 = _neck(i0h), _neck(frames[0][1])
        shift = [_n0[i] - _n1[i] for i in range(3)] if _n0 and _n1 else [0.0, 0.0, 0.0]
        def _shift_roots(d_):
            for pth, v in list(d_.items()):
                if pth and ((not pth.startswith("§") and "/" not in pth)
                            or (pth.startswith("§X") and pth.count("/") == 1)):
                    d_[pth] = (tuple(v[0][j] + shift[j] for j in range(3)), v[1], v[2])
        print(f"   MELEEKNIFE28: {cname}: knife rig moved {[round(c, 3) for c in shift]} m to the gun's neck")
        out_f = []
        for k, (fg, fh) in enumerate(frames):
            fg, fh = dict(fg), dict(fh or {})
            for i, es in enumerate(ex_s):
                for pth, v in es[min(k, len(es) - 1)].items():
                    if pth:
                        fh[f"§X{i}/" + pth] = v
            _shift_roots(fh)
            _shift_roots(fg)
            wgt = min(_ease(k / fade), _ease((n - 1 - k) / fade_out))  # 0 = idle, 1 = the slash
            if i0g:
                for pth in gun_only:
                    fg[pth] = i0g[pth]
                if wgt < 1.0:
                    for d_, i_ in ((fg, i0g), (fh, i0h or {})):
                        for pth, v in list(d_.items()):
                            if pth in i_ and not pth.startswith("§"):
                                d_[pth] = _lerp_trs(i_[pth], v, wgt)
            fh["§DROP"] = ((drop * wgt, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0), (1.0, 1.0, 1.0))  # a valid (t, q, s): t.x = inches
            out_f.append((fg, fh))
        clips[cname] = (out_f, fps, [e for e in clips[cname][2] if e[0] <= (n - 1) / fps])
        print(f"   MELEEKNIFE28: {cname}: {n} frames ({(n - 1) / fps:.2f} s), knife rig bones "
              f"{sum(len(m) for m in ex_path)}, {len(gun_only)} gun bones held and lowered {drop:.0f} in")

    # rust_anims.park_bones: bones only the reload moves that sit outside the gun at the Avatar rest in every other
    # clip (Bolt Action's loose bullet floated beside the ADS view). Unity hides them some other way; here they take
    # the reload's last-frame pose (loaded, inside the gun) in every clip that doesn't animate them. Opt-in per gun.
    park, want = cfg.get("park_clip"), set(cfg.get("park_bones") or [])
    if park in clips and want:
        last = clips[park][0][-1][0]
        parked = sorted(b for b in animated[park] if b.split("/")[-1] in want and b in last)
        for cname, (frames, fps, evs) in clips.items():
            for b in parked:
                if b not in animated[cname]:
                    for f in frames:
                        f[0][b] = last[b]
        print("   parked at the reload's end pose outside the reload: "
              + (", ".join(b.split("/")[-1] for b in parked) or "none found of " + ", ".join(sorted(want))))


    def aim_target(rw, aim_cfg=None):
        """Rust's IronSights aim point and its target, in our space, for one posed frame (None: no aim point).
        aim_cfg: another IronSights point (a sight/scope mod's), default the gun's own."""
        aim_cfg = aim_cfg or cfg.get("aim_point")
        if not aim_cfg:
            return None
        if aim_cfg["bone"] in rw:
            r, t = rw[aim_cfg["bone"]]
        else:
            # the aim point hangs off the rig's root object (Compound Bow: v_compoundbow), which the Avatar
            # doesn't list as a bone: the root sits at the Avatar origin
            print(f"   aim point bone {aim_cfg['bone']} not in the Avatar; using the rig root")
            r, t = sp.matrix([[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0], [0.0, 0.0, 0.0, 1.0]])
        def to_world(v):
            lb = [c * INCH for c in mv3(M, v)]
            return [t[i] + mv3(r, lb)[i] for i in range(3)]
        tgt_local = aim_cfg["target"]
        if aim_cfg.get("rot") and "target_in_aim" in aim_cfg:
            # AIMTARGET: Rust aims along aimPoint -> targetPoint; a targetPoint under the aimPoint node is in its frame
            if aim_cfg["target_in_aim"]:
                ra_ = mat_from_quat(aim_cfg["rot"])
                tgt_local = [aim_cfg["pos"][i] + mv3(ra_, aim_cfg["target"])[i] for i in range(3)]
        elif aim_cfg.get("rot"):
            # Rust's IronSights aims along the aimPoint node's own +Z; the extracted "target" is local to its own
            # parent, which isn't always the aim bone (M92: 47 deg off)
            ra_ = mat_from_quat(aim_cfg["rot"])
            tgt_local = [aim_cfg["pos"][i] + 0.5 * ra_[i][2] for i in range(3)]
        return to_world(aim_cfg["pos"]), to_world(tgt_local)

    # ---------------------------------------------------------------- Rust projection bake
    # Rust draws the viewmodel with its own camera (a base FOV, narrowed in ADS by each gun's
    # ironsights.fieldOfViewOffset) and squashes the rig in view depth (prefab + skeleton root z scales). A camera
    # zoom gives the same picture as a depth scale about the eye, so with "projection_k" the whole rig (mesh, bind
    # and every anim frame's bone positions) is scaled in view depth by k about Rust's eye point (the IronSights aim
    # point at the reference pose): through BO3's ADS camera it projects like Rust's ADS camera, and the hip pose
    # (shifted by (1-k) of the eye depth, see hip_delta) like Rust's hip pose at the same zoom. build.py derives k
    # from mod/rust_projection.json + the gun's weapon_data. Parts that rotate a lot away from the reference pose
    # (reload hands) keep the squash of the reference orientation: Rust squashes them along the view instead.
    proj_k = float(cfg.get("projection_k") or 0.0)
    proj_c = proj_tgt = None
    proj_xref = 0.0
    # helper bones (tools/helper_bones.py): bake Rust's HIP zoom; ADS adds the rest of Rust's ADS zoom with bones
    hb = cfg.get("helper_bones") or {}
    proj_k_ads = proj_k
    if hb and proj_k and cfg.get("projection_k_hip"):
        proj_k = float(cfg["projection_k_hip"])
    else:
        hb = {}
    hb_info = None
    if cfg.get("camera_zoom") and proj_k and cfg.get("projection_k_hip") and (not hb or hb.get("mode") == "near"):
        # camera zoom: bake Rust's HIP view; BO3's ADS camera (adsZoom focal, set by build.py) zooms like Rust's
        proj_k = float(cfg["projection_k_hip"])
    proj_d = [1.0, 0.0, 0.0]  # squash axis: the gun's aim axis at the reference pose (set below)
    # RIGSCALE: Rust scales the rig root (v_<gun>) in x/y too; BO3 Y = -Unity x, Z = Unity y, about the root
    _ls = [float(c) for c in (cfg.get("rig_lateral_scale") or [1.0, 1.0])]
    # SKELZ27: the skeleton root's z scale (depth_scale[1]) with its x/y (RIGSCALE), about the skeleton root (at
    # camera_offset, forward too): part of the bake P / _sq, so RIGIDGUN applies it to each part's offset at the
    # reference orientation and parts stay attached when they turn (SKELZ26 did it in Space, along the view, per frame:
    # offsets stretched with the gun's orientation and parts drifted off on draw/reload)
    _sz = float(cfg.get("skel_depth_scale", 1.0))
    _lo = [float(cfg["camera_offset"][2]) * INCH, -float(cfg["camera_offset"][0]) * INCH, float(cfg["camera_offset"][1]) * INCH]
    # SKELROT28: the skeleton's z scale works along the skeleton root's own (rotated) forward axis: Unity
    # root * (offset + R_skel * S_skel * u); Space has already applied R_skel, so scale along R_skel's forward
    _f = [1.0, 0.0, 0.0]
    if sp.R:
        _fu = [sp.R[i][2] for i in range(3)]  # Unity forward (z) of the skeleton root
        _f = [_fu[2], -_fu[0], _fu[1]]
    def _skz(d):
        s_ = sum(d[i] * _f[i] for i in range(3))
        return [d[i] + (_sz - 1.0) * s_ * _f[i] for i in range(3)]
    def _L(t):
        d = _skz([t[i] - _lo[i] for i in range(3)])
        return [_lo[0] + d[0], _lo[1] + _ls[0] * d[1], _lo[2] + _ls[1] * d[2]]
    def _Llin(v):
        d = _skz(list(v))
        return [d[0], _ls[0] * d[1], _ls[1] * d[2]]
    def P(t):
        t = _L(t)
        # depth scale by k about the eye along the aim axis: keeps that axis's direction, so the ADS rotation
        # measured after the bake is Rust's own and lands the squash exactly along the view axis
        v = [t[i] - proj_c[i] for i in range(3)]
        s = sum(v[i] * proj_d[i] for i in range(3))
        return [t[i] + (proj_k - 1.0) * s * proj_d[i] for i in range(3)]
    if proj_k:
        rw_ref = rust_world(clips[cfg.get("ads_clip") or cfg.get("idle_clip", "idle")][0][0])
        at = aim_target(rw_ref)
        if at is None:
            raise SystemExit(f"{name}: projection_k needs the ironsight aim point")
        proj_c, proj_tgt = at
        proj_c = _L(proj_c)  # RIGSCALE: P's fixed point is the scaled eye (P(raw eye) == proj_c); proj_tgt stays raw
        if _ls != [1.0, 1.0]:
            print(f"   rig scale x {_ls[0]:.3f} y {_ls[1]:.3f} about the rig root: eye {[round(c, 2) for c in at[0]]} -> "
                  f"{[round(c, 2) for c in proj_c]}")
        _tl = _L(proj_tgt)
        dd = [_tl[i] - proj_c[i] for i in range(3)]
        dn = math.sqrt(sum(x * x for x in dd)) or 1.0
        dd = [x / dn for x in dd]
        # VIEWSQUASH26: Rust squashes the rig along its CAMERA's depth (prefab/skeleton root z scale), not along the
        # gun's aim axis; the reference pose is the hip pose, where the aim axis can be far off the view (Minigun 15.1
        # deg, HMLMG 7.4, Crossbow 5.9): squashing along it slid those guns sideways and up at hip against Rust's video.
        # The ADS turn is measured after the bake, so the sights still line up. PROJ_AIM_AXIS=1 restores the old axis.
        if os.environ.get("PROJ_AIM_AXIS") == "1" and dd[0] >= math.cos(math.radians(30.0)):
            proj_d = dd
        print(f"   projection axis {math.degrees(math.acos(max(-1.0, min(1.0, proj_d[0])))):.1f} deg off the view axis")
        rest = [pose_mat(b) for b in bones]
        ref = [rest[0]]
        for i, b in enumerate(bones[1:], 1):
            leaf = b["name"][3:] if b["name"].startswith("rs_") else None
            if leaf and leaf in rw_ref:
                ref.append(rw_ref[leaf])
            else:  # tags and unanimated bones keep their rest offset from the parent
                pi = b["parent"]
                ref.append(compose(ref[pi], compose(invert(rest[pi]), rest[i])))
        deltas = [compose(ref[i], invert(rest[i])) for i in range(len(bones))]
        vrot = []
        # gun vertices (not the arms): their mean view depth at the reference pose, before the bake, is where the hip
        # pose is matched to Rust (see hip_delta)
        hands_mi = next((i for i, m in enumerate(model["materials"]) if m["name"] == cfg.get("hands_material")), -1)
        gun_v = {c["vert"] for f in model["faces"] if f["material"] != hands_mi for c in f["corners"]}
        gun_x = []
        _pre_pos = []  # SPINROUND28: each vertex at the reference pose before the bake
        for vi, v in enumerate(model["verts"]):
            acc = [0.0, 0.0, 0.0]
            for bi, w in v["weights"]:
                q = mv3(deltas[bi][0], v["offset"])
                acc = [acc[j] + w * (q[j] + deltas[bi][1][j]) for j in range(3)]
            _pre_pos.append(acc)
            if vi in gun_v:
                gun_x.append(acc[0])
            if vi not in gun_v:  # HANDSHAPE: arm vertices ride their baked bones with their own shape
                pa_ = [0.0, 0.0, 0.0]
                for bi, w in v["weights"]:
                    tb_ = ref[bi][1]; ptb_ = P(tb_); lo_ = _Llin([acc[j] - tb_[j] for j in range(3)])
                    pa_ = [pa_[j] + w * (ptb_[j] + lo_[j]) for j in range(3)]
                v["offset"] = tuple(pa_)
            else:
                v["offset"] = tuple(P(acc))
            vrot.append(deltas[max(v["weights"], key=lambda x: x[1])[0]][0])
        for f in model["faces"]:
            for c in f["corners"]:
                n = mv3(vrot[c["vert"]], c["normal"])
                n = [n[0], n[1] / _ls[0], n[2] / _ls[1]]  # RIGSCALE: normals take the inverse scale
                if c["vert"] in gun_v:  # HANDSHAPE: arm normals keep their shape too
                    sn = sum(n[i] * proj_d[i] for i in range(3))
                    n = [n[i] + (1.0 / proj_k - 1.0) * sn * proj_d[i] for i in range(3)]
                ln = math.sqrt(sum(x * x for x in n)) or 1.0
                c["normal"] = tuple(x / ln for x in n)
        for i, b in enumerate(bones[1:], 1):
            r, t = ref[i][0], P(ref[i][1])
            b.update(pose_from(r, t)); bind[b["name"]] = (r, t)
        if _spin_chain:
            # SPINAXIS27b: the bake squashed the barrel mesh in depth but not the bones' rotations, so the cluster's
            # own axis is tilted from the helper's X (Minigun 2.9 deg: it wobbled as it spun). Spin about the baked
            # cluster's axis: the principal axis of its vertices (its 6-fold symmetry axis), Z = the old up made
            # perpendicular, for the helper and every spin tag (positions unchanged)
            _li = index[_spin_chain[-1]]
            _pts2 = [v["offset"] for v in model["verts"] if max(v["weights"], key=lambda x: x[1])[0] == _li]
            if len(_pts2) > 10:
                _m = [sum(p[k] for p in _pts2) / len(_pts2) for k in range(3)]
                _C = [[sum((p[a] - _m[a]) * (p[c] - _m[c]) for p in _pts2) for c in range(3)] for a in range(3)]
                _r0 = bind[_spin_chain[0]][0]
                _v = [_r0[k][0] for k in range(3)]
                _x0 = list(_v)
                for _ in range(200):
                    _w = [sum(_C[a][c] * _v[c] for c in range(3)) for a in range(3)]
                    _nn = math.sqrt(sum(x * x for x in _w)) or 1.0
                    _v = [x / _nn for x in _w]
                if sum(_v[k] * _x0[k] for k in range(3)) < 0:
                    _v = [-x for x in _v]
                _up = [_r0[k][2] for k in range(3)]
                _dz = sum(_up[k] * _v[k] for k in range(3))
                _z = [_up[k] - _dz * _v[k] for k in range(3)]
                _zn = math.sqrt(sum(x * x for x in _z)) or 1.0
                _z = [x / _zn for x in _z]
                _y = [_z[1] * _v[2] - _z[2] * _v[1], _z[2] * _v[0] - _z[0] * _v[2], _z[0] * _v[1] - _z[1] * _v[0]]
                _rn = [[_v[k], _y[k], _z[k]] for k in range(3)]
                for tg in _spin_chain:
                    _t = bind[tg][1]
                    bind[tg] = (_rn, _t)
                    bones[index[tg]].update(pose_from(_rn, _t))
                print(f"   SPINAXIS27b: spin axis = the baked barrel cluster's axis, "
                      f"{math.degrees(math.acos(max(-1.0, min(1.0, sum(_v[k] * _x0[k] for k in range(3)))))):.2f} deg from the bone X")
                # SPINROUND28: the bake isn't a rotation-symmetric map about the barrel axis (the perspective part
                # scales each point by its depth and the depth squash runs along the view, not the barrel), so the
                # cluster came out oval (Minigun: 2nd harmonic of its outline 0.17 in on a 2 in radius at the rear):
                # an oval spinning wobbles about any axis. Rebuild every spinning vertex from its pre-bake position in
                # cylinder coordinates about Rust's spin axis: along-axis distance -> where P puts that axis point
                # (measured along the baked spin axis), radius x P's mean sideways scale there, same angle (pre-bake
                # helper Y/Z -> baked Y/Z). Round about the line the engine spins it on, whatever the bake did.
                _hi = index[_spin_chain[0]]
                _o0, _a0 = ref[_hi][1], [ref[_hi][0][k][0] for k in range(3)]
                _e1, _e2 = [ref[_hi][0][k][1] for k in range(3)], [ref[_hi][0][k][2] for k in range(3)]
                _ob = bind[_spin_chain[0]][1]
                _idx = [vi for vi, v in enumerate(model["verts"]) if max(v["weights"], key=lambda x: x[1])[0] == _li]
                _gc = {}

                def _gscale(sv):
                    key = round(sv, 2)
                    if key not in _gc:
                        ap = [_o0[k] + sv * _a0[k] for k in range(3)]
                        pa = P(ap)
                        ls = []
                        for e in (_e1, _e2):
                            pb = P([ap[k] + 0.25 * e[k] for k in range(3)])
                            dv = [(pb[k] - pa[k]) / 0.25 for k in range(3)]
                            da = sum(dv[k] * _v[k] for k in range(3))
                            ls.append(math.sqrt(sum((dv[k] - da * _v[k]) ** 2 for k in range(3))))
                        _gc[key] = (sum((pa[k] - _ob[k]) * _v[k] for k in range(3)), sum(ls) / 2)
                    return _gc[key]
                _mv = 0.0
                for vi in _idx:
                    A = _pre_pos[vi]
                    d0 = [A[k] - _o0[k] for k in range(3)]
                    s0 = sum(d0[k] * _a0[k] for k in range(3))
                    c1 = sum(d0[k] * _e1[k] for k in range(3))
                    c2 = sum(d0[k] * _e2[k] for k in range(3))
                    tb, g = _gscale(s0)
                    nw = tuple(_ob[k] + tb * _v[k] + g * (c1 * _y[k] + c2 * _z[k]) for k in range(3))
                    _mv = max(_mv, math.sqrt(sum((nw[k] - model["verts"][vi]["offset"][k]) ** 2 for k in range(3))))
                    model["verts"][vi]["offset"] = nw
                print(f"   SPINROUND28: {len(_idx)} spinning vertices rebuilt round about the spin axis "
                      f"(moved up to {_mv:.3f} in)")
        _rust_world = rust_world
        # RIGIDGUN: each gun bone (gun avatar only) keeps its offset from its parent squashed as at the reference
        # pose and carried by the parent's current rotation, top-down, so a tilted gun stays one rigid body
        gun_leaves = set(leaf_path) - set(hand_path)
        gun_parent = {}
        for lf in gun_leaves:
            ps_ = leaf_path[lf].split("/")
            if len(ps_) > 1 and ps_[-2] in gun_leaves and ps_[-2] in rw_ref and lf in rw_ref:
                gun_parent[lf] = ps_[-2]
        # RIGIDROOT: a skinned gun node at the Avatar root (under no gun bone; the Waterpipe 'shell') rides the gun body
        # rigidly, so it gets the barrel's squash instead of only the camera squash at its own position
        _sk = set()
        for vi_ in gun_v:
            for bi_, ww_ in model["verts"][vi_]["weights"]:
                if ww_ > 0:
                    _nm = bones[bi_]["name"]
                    _sk.add(_nm[3:] if _nm.startswith("rs_") else _nm)
        _gb = cfg.get("gun_body_bone")
        _rr = set()
        for lf in sorted(gun_leaves):
            ps_ = leaf_path[lf].split("/")
            if lf in gun_parent or lf == _gb or lf not in _sk or lf in hand_path or (len(ps_) > 1 and ps_[-2] in gun_leaves):
                continue
            if _gb in leaf_path and leaf_path[_gb].startswith(leaf_path[lf] + "/"):
                continue
            if _gb in rw_ref and lf in rw_ref:
                gun_parent[lf] = _gb
                _rr.add(lf)
                print(f"   RIGIDROOT: {lf} (skinned gun node at the Avatar root) rides the gun body {_gb} rigidly")
        def _under_rr(x):  # a RIGIDROOT part or one of its children (placed after it)
            return x in _rr or any(leaf_path[x].startswith(leaf_path[r_] + "/") for r_ in _rr)
        gun_order = sorted(gun_parent, key=lambda x: (_under_rr(x), x not in _rr, leaf_path[x].count("/")))  # RIGIDROOT: after the body
        # LOOSEPART28: a loose part (RIGIDROOT: the Waterpipe shell) inside or near another gun part is placed in that
        # part's frame, with that part's reference squash: each part's mesh is baked with the squash of its own
        # reference orientation, so the shell pushed into the opened barrel, placed in the gun body's frame, sat up to
        # 0.25 in low in it (Rust: exactly at its loaded spot). Proximity is mesh to mesh at the reference pose's
        # shapes (bone-local points from the pre-bake vertices), blended over 1 in so nothing jumps.
        _lp_pts, _lp_cen = {}, {}
        _bi_of = {b["name"]: i for i, b in enumerate(bones)}
        for vi_, v_ in enumerate(model["verts"]):
            bi_ = max(v_["weights"], key=lambda x: x[1])[0]
            nm_ = bones[bi_]["name"]
            if not nm_.startswith("rs_"):
                continue
            lf_ = nm_[3:]
            # a loose part's mesh may sit on its child (_HOLD_shell): count it for the loose part
            own = next((r_ for r_ in _rr if lf_ == r_ or (lf_ in leaf_path and leaf_path[lf_].startswith(leaf_path[r_] + "/"))), None)
            key_ = own or lf_
            pl_ = compose(invert(ref[_bi_of["rs_" + key_]]), (ref[0][0], _pre_pos[vi_]))[1] if ("rs_" + key_) in _bi_of else None
            if pl_ is not None:
                _lp_pts.setdefault(key_, []).append(pl_)
        _lp_pts = {k: v[::max(1, len(v) // 400)] for k, v in _lp_pts.items()}
        for r_ in _rr:
            if r_ in _lp_pts:
                _lp_cen[r_] = [sum(p_[i] for p_ in _lp_pts[r_]) / len(_lp_pts[r_]) for i in range(3)]
        _lp_cand = [lf for lf in _lp_pts if lf in gun_leaves and lf not in _rr and not _under_rr(lf)] if _rr else []
        _LP_R, _LP_FADE = 1.0, 1.0  # in: full weight within 1 in of the part's mesh (a shell in a bore), none 2 in away
        if _rr:
            print(f"   LOOSEPART28: loose {sorted(_rr)}; mesh centres {sorted(_lp_cen)}; {len(_lp_cand)} gun parts to sit in")
        print(f"   rigid gun: {len(gun_order)} gun bones follow their parent rigidly")
        # RIGIDHANDS: the arms follow the gun's body bone (most gun mesh weight) the same way, so hands stay on the gun
        import collections as _co
        _wt = _co.Counter()
        for vi_ in gun_v:
            for bi_, ww_ in model["verts"][vi_]["weights"]:
                _nm = bones[bi_]["name"]
                _wt[_nm[3:] if _nm.startswith("rs_") else _nm] += ww_
        _cand = [(wv, nm) for nm, wv in _wt.items() if nm in gun_leaves and nm in rw_ref]
        hand_anchor = max(_cand)[1] if _cand and cfg.get("rigid_hands", True) else None  # HANDSEXACT
        hand_bones = [h for h in hand_path if h not in gun_leaves and h in rw_ref] if hand_anchor else []
        print(f"   rigid hands: {len(hand_bones)} arm bones follow the gun body {hand_anchor}")

        def _sq(v):
            v = _Llin(v)  # RIGSCALE
            s_ = sum(v[i] * proj_d[i] for i in range(3))
            return [v[i] + (proj_k - 1.0) * s_ * proj_d[i] for i in range(3)]

        def rust_world(frame):
            w = _rust_world(frame)
            out = {k: (r, P(t)) for k, (r, t) in w.items()}
            for lf in gun_order:
                pa = gun_parent[lf]
                if lf in w and pa in w:
                    if lf in _lp_cen and _lp_cand:  # LOOSEPART28
                        cw_ = [w[lf][1][i] + mv3(w[lf][0], _lp_cen[lf])[i] for i in range(3)]
                        wts_ = []
                        for c in _lp_cand:
                            if c not in w or c not in rw_ref or c not in out:
                                continue
                            d_ = min(math.dist(cw_, [w[c][1][i] + mv3(w[c][0], q_)[i] for i in range(3)]) for q_ in _lp_pts[c])
                            if d_ < _LP_R + _LP_FADE:
                                wts_.append((min(1.0, (_LP_R + _LP_FADE - d_) / _LP_FADE), c))
                        wts_ = sorted(wts_, reverse=True)[:1]  # the part it is in (the nearest), not a mix
                        tot_ = sum(x for x, _ in wts_)
                        if tot_ > 0:
                            if tot_ < 1.0:
                                wts_.append((1.0 - tot_, pa))
                                tot_ = 1.0
                            acc_ = [0.0, 0.0, 0.0]
                            for wt_, c in wts_:
                                rpr = rw_ref[c][0]
                                loc = compose(invert(w[c]), w[lf])[1]
                                back = mv3(invert((rpr, [0.0, 0.0, 0.0]))[0], _sq(mv3(rpr, loc)))
                                acc_ = [acc_[i] + wt_ / tot_ * (out[c][1][i] + mv3(w[c][0], back)[i]) for i in range(3)]
                            out[lf] = (w[lf][0], acc_)
                            continue
                    rp = w[pa][0]
                    rpr = rw_ref[pa][0]
                    loc = compose(invert(w[pa]), w[lf])[1]              # offset in the parent's frame, this frame
                    off = _sq(mv3(rpr, loc))                            # placed and squashed as at the reference
                    back = mv3(invert((rpr, [0.0, 0.0, 0.0]))[0], off)  # back into the parent's frame
                    out[lf] = (w[lf][0], [out[pa][1][i] + mv3(rp, back)[i] for i in range(3)])
            if hand_anchor and hand_anchor in w:  # RIGIDHANDS
                ra_ = w[hand_anchor][0]; rar = rw_ref[hand_anchor][0]
                inv_ra = invert((ra_, [0.0, 0.0, 0.0]))[0]; inv_rar = invert((rar, [0.0, 0.0, 0.0]))[0]
                for hb_ in hand_bones:
                    if hb_ in w:
                        d_ = [w[hb_][1][i] - w[hand_anchor][1][i] for i in range(3)]
                        off = mv3(inv_rar, _sq(mv3(rar, mv3(inv_ra, d_))))
                        out[hb_] = (w[hb_][0], [out[hand_anchor][1][i] + mv3(ra_, off)[i] for i in range(3)])
            if _rf_collect[0] is not None:  # REFIT: the anim loop refits this anim's frames afterwards
                _rf_collect[0].append((w, out))
            return out

        # REFIT: one rigid move per frame of the rigid gun + arms onto Rust's camera-zoomed image (P of the true
        # positions), fitted on the weighted screen error at the hip camera; identity on each anim's first/last frame
        _rf_collect = [None]
        # HINGE26: the whole gun moves, its root bones too: the set was the gun bones with a gun parent plus the hand
        # anchor, so a root that isn't the anchor stayed put while the rest turned (Waterpipe: anchor barrel_pivot,
        # _ROOT_shotgun left behind, hinge opened up to 0.8 in and the front floated ahead in the 9 deg reload refit)
        _rf_mov = (set(gun_parent) | {lf for lf in gun_leaves if lf in rw_ref}
                   | ({hand_anchor} if hand_anchor else set()) | set(hand_bones))
        _rf_w = {}
        for vi_, v_ in enumerate(model["verts"]):
            for bi_, ww_ in v_["weights"]:
                _nm = bones[bi_]["name"]
                _lf = _nm[3:] if _nm.startswith("rs_") else None
                if _lf and ww_ > 0 and _lf in _rf_mov:
                    _rf_w[_lf] = _rf_w.get(_lf, 0.0) + ww_
        _rf_cd = sum(proj_c[i] * proj_d[i] for i in range(3))
        _rf_ht = [-(1.0 - proj_k) * _rf_cd * proj_d[i] for i in range(3)]  # the hip shift (hip_delta below)
        _rf_f = 960.0 / math.tan(math.radians(37.5))
        _RF_LR, _RF_LT = math.radians(1.5), 0.3  # per-frame limits: rotation (rad), translation (in)

        def _rf_rot(rv):
            th = math.sqrt(sum(x * x for x in rv))
            if th < 1e-12:
                return [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
            x, y, z = (c / th for c in rv); c, s_, C = math.cos(th), math.sin(th), 1 - math.cos(th)
            return [[c + x * x * C, x * y * C - z * s_, x * z * C + y * s_],
                    [y * x * C + z * s_, c + y * y * C, y * z * C - x * s_],
                    [z * x * C - y * s_, z * y * C + x * s_, c + z * z * C]]

        def _rf_scr(p_):
            q_ = [p_[i] + _rf_ht[i] for i in range(3)]
            if q_[0] < 0.5:
                return None
            return (_rf_f * q_[1] / q_[0], _rf_f * q_[2] / q_[0])

        def _rf_setup(w, out):
            ks = [k for k in _rf_w if k in w and k in out]
            if len(ks) < 3:
                return None
            tg = {k: P(w[k][1]) for k in ks}
            wt = {k: _rf_w[k] / max(8.0, tg[k][0] + _rf_ht[0]) ** 2 for k in ks}
            W = sum(wt.values())
            ca = [sum(wt[k] * out[k][1][i] for k in ks) / W for i in range(3)]
            return {"ks": ks, "wt": wt, "W": W, "ca": ca, "tsc": {k: _rf_scr(tg[k]) for k in ks},
                    "rel": {k: [out[k][1][i] - ca[i] for i in range(3)] for k in ks}}

        def _rf_res(S, x_):
            R_ = _rf_rot(x_[:3]); r_ = []
            for k in S["ks"]:
                m_ = mv3(R_, S["rel"][k]); a_ = _rf_scr([S["ca"][i] + m_[i] + x_[3 + i] for i in range(3)])
                t_ = S["tsc"][k]
                if a_ is None or t_ is None:
                    r_ += [0.0, 0.0]
                else:
                    sw = math.sqrt(S["wt"][k]); r_ += [sw * (a_[0] - t_[0]), sw * (a_[1] - t_[1])]
            return r_

        def _rf_mean(S, x_):  # weighted mean screen error (px)
            r_ = _rf_res(S, x_)
            return sum(math.hypot(r_[2 * i], r_[2 * i + 1]) * math.sqrt(S["wt"][k]) for i, k in enumerate(S["ks"])) / S["W"]

        def _rf_solve(S, x0):
            x = [0.0] * 6
            e0 = best = _rf_mean(S, x)
            if x0 is not None:
                ep_ = _rf_mean(S, x0)
                if ep_ < best:
                    x, best = list(x0), ep_
            lam = 1e-3
            for _ in range(8):
                r0 = _rf_res(S, x); J = []
                for d in range(6):
                    h = 1e-4 if d < 3 else 1e-3
                    xp = list(x); xp[d] += h; rp = _rf_res(S, xp)
                    J.append([(rp[i] - r0[i]) / h for i in range(len(r0))])
                A = [[sum(J[a][i] * J[b][i] for i in range(len(r0))) for b in range(6)] for a in range(6)]
                g = [sum(J[a][i] * r0[i] for i in range(len(r0))) for a in range(6)]
                ok = False
                for _t in range(6):
                    M = [[A[a][b] + (lam * (A[a][a] + 1e-9) if a == b else 0.0) for b in range(6)] + [-g[a]] for a in range(6)]
                    sing = False
                    for c in range(6):  # Gauss-Jordan
                        pv = max(range(c, 6), key=lambda r: abs(M[r][c])); M[c], M[pv] = M[pv], M[c]
                        if abs(M[c][c]) < 1e-15:
                            sing = True; break
                        for r in range(6):
                            if r != c:
                                f_ = M[r][c] / M[c][c]
                                M[r] = [M[r][q] - f_ * M[c][q] for q in range(7)]
                    if sing:
                        lam *= 10.0; continue
                    xn = [x[i] + M[i][6] / M[i][i] for i in range(6)]
                    en = _rf_mean(S, xn)
                    if en < best:
                        x, best, lam, ok = xn, en, lam * 0.3, True
                        break
                    lam *= 10.0
                if not ok:
                    break
            return e0, best, x

        def _rf_apply(S, out, x):
            Rf = _rf_rot(x[:3]); ca = S["ca"]
            new = dict(out)
            for k in _rf_mov:
                if k in out:
                    d_ = mv3(Rf, [out[k][1][i] - ca[i] for i in range(3)])
                    new[k] = (mm3(Rf, out[k][0]), [ca[i] + d_[i] + x[3 + i] for i in range(3)])
            return new

        def _rf_step(a, b):  # from a toward b by at most the per-frame limits
            dr = [b[i] - a[i] for i in range(3)]; dt = [b[3 + i] - a[3 + i] for i in range(3)]
            nr = math.sqrt(sum(c * c for c in dr)); nt = math.sqrt(sum(c * c for c in dt))
            kr = min(1.0, _RF_LR / nr) if nr > 1e-12 else 1.0; kt = min(1.0, _RF_LT / nt) if nt > 1e-12 else 1.0
            return [a[i] + kr * dr[i] for i in range(3)] + [a[3 + i] + kt * dt[i] for i in range(3)]

        def _rf_sequence(aname, pairs, rws):
            n = len(pairs)
            Ss = [_rf_setup(w_, o_) for w_, o_ in pairs]
            if n < 3 or any(S_ is None for S_ in Ss):
                return rws
            tgt, e0s, prev = [], [], None
            for S_ in Ss:
                e0, best, x = _rf_solve(S_, prev)
                e0s.append(e0)
                tgt.append(x if best < e0 else [0.0] * 6)
                prev = x if best < e0 else None
            a = [[0.0] * 6]  # first frame: identity
            for i in range(1, n):
                a.append(_rf_step(a[-1], tgt[i]))
            a[-1] = [0.0] * 6
            mr = max(math.sqrt(sum(c * c for c in v[:3])) for v in a); mt = max(math.sqrt(sum(c * c for c in v[3:])) for v in a)
            N = max(1, int(math.ceil(max(mr / _RF_LR, mt / _RF_LT))))
            xs = [[c * min(1.0, (n - 1 - i) / N) for c in a[i]] for i in range(n)]  # ease out to identity at the end
            e1s = [_rf_mean(Ss[i], xs[i]) for i in range(n)]
            w0, w1 = max(e0s), max(e1s)
            if w1 > w0 + 0.5:
                print(f"   REFIT {aname}: off (worst frame {w0:.0f} -> {w1:.0f} px with it)")
                return rws
            out_ = [_rf_apply(Ss[i], rws[i], xs[i]) for i in range(n)]
            st = max(math.degrees(math.sqrt(sum((xs[i + 1][j] - xs[i][j]) ** 2 for j in range(3)))) for i in range(n - 1))
            print(f"   REFIT {aname}: worst frame {w0:.0f} -> {w1:.0f} px (mean screen error), max turn "
                  f"{math.degrees(max(math.sqrt(sum(c * c for c in v[:3])) for v in xs)):.1f} deg, max step {st:.1f} deg/frame, "
                  f"identity at both ends")
            return out_
        proj_xref = sum(gun_x) / len(gun_x) if gun_x else proj_c[0]
        print(f"   Rust projection: depth x{proj_k:.3f} about the eye at {[round(c, 2) for c in proj_c]}, "
              f"gun mean depth {proj_xref:.2f} in")

    if hb:
        import helper_bones
        if hb.get("mode") == "axis":  # per-frame view squash (spinning guns: SPAS deploy)
            # BO3: a skeleton (our bones + the AP9 bones kept) can't exceed 255 bones
            n_ap9 = len(helper_bones.ap9_skeleton_keep(xbin.read_xmodel(cfg["ap9_skeleton"]), hb.get("prune_ap9", True)))
            hb = dict(hb, bone_budget=int(hb.get("max_skeleton_bones", 255)) - n_ap9 + 1)
            hb_info = helper_bones.add_axis(model, bones, bind, proj_c, proj_d, proj_k, proj_k_ads, hb)
        else:
            hb_info = helper_bones.add(model, bones, bind, proj_c, proj_d,
                                       1.0 if hb.get("mode") == "near" else proj_k_ads / proj_k, hb)  # NEAR_MODE
        report["helper_bones"] = {k: hb_info[k] for k in ("r", "dmin", "dmax", "far_amount", "torso", "max_weights", "split")}
        nc_ = "off" if hb.get("near_clip") is None else "%.2f in" % float(hb["near_clip"])
        print(f"   helper bones: baked hip k {proj_k:.3f}, ADS x{hb_info['r']:.3f} by {len(hb_info['far'])} far bones "
              f"(depth {hb_info['dmin']:.1f}..{hb_info['dmax']:.1f} in, up to {hb_info['max_weights']} weights), "
              f"near clip {nc_} ({len(hb_info['near'])} near bones, {hb_info['split']} triangles split), {len(bones)} bones")

    errs = xbin.check_xmodel(model)
    if errs:
        raise SystemExit("viewmodel check failed: " + "; ".join(errs))
    xbin.write_xmodel_bin(model, out / f"{name}_view.xmodel_bin", comment=f"bo3-rust {name} viewmodel (Rust arms + gun)")

    # skeleton: AP9 skeleton without its gun tags (descendants of tag_weapon) + our bones under its tag_weapon
    ap9 = xbin.read_xmodel(cfg["ap9_skeleton"])
    names = [b["name"] for b in ap9["bones"]]
    tw = names.index("tag_weapon")
    def under_weapon(i):
        while i >= 0:
            if i == tw:
                return True
            i = ap9["bones"][i]["parent"]
        return False
    keep = [i for i, b in enumerate(ap9["bones"]) if i == tw or not under_weapon(i)]
    if hb_info and hb_info.get("mode") == "axis" and hb.get("prune_ap9", True):
        keep = helper_bones.ap9_skeleton_keep(ap9)  # 255-bone budget: AP9 tags + arm roots only
    remap = {old: new for new, old in enumerate(keep)}
    sk_bones = []
    for old in keep:
        b = dict(ap9["bones"][old]); b["parent"] = remap.get(b["parent"], -1) if b["parent"] >= 0 else -1
        sk_bones.append(b)
    tw_new = remap[tw]
    tw_pose = pose_mat(ap9["bones"][tw])
    base_n = len(sk_bones)
    for b in bones[1:]:
        r, t = compose(tw_pose, pose_mat(b))
        parent = tw_new if b["parent"] == 0 else base_n + b["parent"] - 1
        sk_bones.append({"name": b["name"], "parent": parent, **pose_from(r, t)})
    for i, b in enumerate(sk_bones):
        b["index"] = i
    root_pose = sk_bones[0]
    skel = {"bones": sk_bones,
            "verts": [{"offset": root_pose["offset"], "weights": [(0, 1.0)]},
                      {"offset": tuple(root_pose["offset"][i] + (0.1 if i == 0 else 0) for i in range(3)), "weights": [(0, 1.0)]},
                      {"offset": tuple(root_pose["offset"][i] + (0.1 if i == 1 else 0) for i in range(3)), "weights": [(0, 1.0)]}],
            "faces": [{"object": 0, "material": 0, "corners": [
                {"vert": k, "normal": (0.0, 0.0, 1.0), "color": (255, 255, 255, 255), "uv": [(0.0, 0.0)]} for k in (0, 2, 1)]}],
            "objects": [{"name": "skeleton"}], "materials": [{"name": cfg["hands_material"], "type": "Lambert", "image": ""}]}
    errs = xbin.check_xmodel(skel)
    if errs:
        raise SystemExit("skeleton check failed: " + "; ".join(errs))
    xbin.write_xmodel_bin(skel, out / f"{name}_skeleton.xmodel_bin", comment=f"bo3-rust {name} anim skeleton")

    # anims
    idle_ap9 = xbin.read_xanim(cfg["ap9_idle"])
    ap9_parts = [p["name"] for p in idle_ap9["parts"]]
    ap9_pose0 = {p["name"]: pose_mat(idle_ap9["frames"][0]["parts"][p["index"]]) for p in idle_ap9["parts"]}
    keep_ap9 = [n for n in ap9_parts if n in [b["name"] for b in sk_bones[:base_n]]
                and n not in set(cfg.get("spin_tags") or [])]  # SPINUP4: our spin tags, not the AP9's
    hide = (0.0, 0.0, -1000.0)
    def mix(fa, fb, w):
        """Blend two sampled frames ((gun, hands) dicts of path -> (t, q, s) local) by w, per bone (CROSSFADE)."""
        if w <= 0.0:
            return fa
        if w >= 1.0:
            return fb
        out_ = []
        for da, db in zip(fa, fb):
            if da is None or db is None:
                out_.append(da if db is None else db); continue
            m = {}
            for k_, (ta, qa, sa) in da.items():
                if k_ not in db:
                    m[k_] = (ta, qa, sa); continue
                tb, qb, sb = db[k_]
                if sum(qa[j] * qb[j] for j in range(4)) < 0:
                    qb = tuple(-c for c in qb)
                q = [qa[j] * (1 - w) + qb[j] * w for j in range(4)]
                nq = math.sqrt(sum(c * c for c in q)) or 1.0
                m[k_] = (tuple(ta[j] * (1 - w) + tb[j] * w for j in range(3)), tuple(c / nq for c in q),
                         tuple(sa[j] * (1 - w) + sb[j] * w for j in range(3)))
            out_.append(m)
        return tuple(out_)

    def frame_parts(rw, torso_delta=None, ads=0.0):
        """Pose per part name for one frame."""
        poses = {}
        for n in keep_ap9:
            p = ap9_pose0[n]
            if torso_delta is not None and n not in ("tag_ads", "tag_cambone", "tag_camera"):
                p = compose(torso_delta, p)
            if n.upper().startswith("J_"):
                p = (p[0], [p[1][i] + hide[i] for i in range(3)])
            poses[n] = p
        for b in bones[1:]:
            leaf = b["name"][3:] if b["name"].startswith("rs_") else None
            if leaf and leaf in rw:
                poses[b["name"]] = compose(torso_delta, rw[leaf]) if torso_delta is not None else rw[leaf]
        # tags follow the gun body
        if body in poses:
            rel = compose(invert(bind[body]), (bind[body][0], bind["tag_flash"][1]))
            poses["tag_flash"] = compose(poses[body], rel)
            rel = compose(invert(bind[body]), (bind[body][0], bind["tag_brass"][1]))
            poses["tag_brass"] = compose(poses[body], rel)
        if _spin_chain and _sb in poses:  # SPINUP4: the barrel held at its bind pose under its parent; tags follow it
            _pp = [b_["name"] for b_ in bones if b_["index"] == bones[index[_sb]]["parent"]][0]
            if _pp in poses:
                poses[_sb] = compose(poses[_pp], compose(invert(bind[_pp]), bind[_sb]))
            for tag in _spin_chain:
                poses[tag] = compose(poses[_sb], compose(invert(bind[_sb]), bind[tag]))
        if hb_info and hb_info.get("mode") == "axis":  # Rust's view squash for this frame's camera
            helper_bones.pose_axis(hb_info, bones, bind, poses, torso_delta if ads > 0 else None, ads,
                                   tags=(("tag_flash", body), ("tag_brass", body)))
        elif hb_info:  # far bones: ADS fraction of the depth offset; near bones: hidden in ADS
            helper_bones.pose_helpers(hb_info, bones, poses, torso_delta, ads, mv3, hide)
        return poses

    def hb_parts(k):
        """far/near bone poses for the 2-part ADS transition anims (parents not in the anim: linker uses the
        skeleton bind), at ADS fraction k"""
        if not hb_info:
            return []
        out_ = []
        sk = {b_["name"]: pose_mat(b_) for b_ in sk_bones}
        if hb_info.get("mode") == "axis":
            return helper_bones.axis_blend_parts(hb_info, bones, sk, ads_d, k, tw_pose[0])[0]
        dw = mv3(tw_pose[0], hb_info["dir"])
        for gi, fi in hb_info["far"].items():
            r_, t_ = sk[bones[fi]["name"]]
            if hb.get("ads_parts") == "local":
                out_.append((bones[fi]["name"], ([[1, 0, 0], [0, 1, 0], [0, 0, 1]], mv3(tr3(r_), [k * hb_info["far_amount"] * c for c in dw]))))
            else:
                out_.append((bones[fi]["name"], (r_, [t_[i] + k * hb_info["far_amount"] * dw[i] for i in range(3)])))
        for gi, ni in hb_info["near"].items():
            r_, t_ = sk[bones[ni]["name"]]
            h_ = hide if k >= hb_info["near_from"] else (0.0, 0.0, 0.0)
            if hb.get("ads_parts") == "local":
                out_.append((bones[ni]["name"], ([[1, 0, 0], [0, 1, 0], [0, 0, 1]], mv3(tr3(r_), list(h_)))))
            else:
                out_.append((bones[ni]["name"], (r_, [t_[i] + h_[i] for i in range(3)])))
        return out_

    part_names = keep_ap9 + [b["name"] for b in bones[1:]]
    def ads_delta_from_aim(optic=None):
        """Rust's IronSights moves the viewmodel so its aim point sits on the camera axis, looking along the
        aim->target line. Same rigid move here, measured at the idle clip's first frame, applied to tag_torso."""
        aim_cfg = cfg.get("aim_point")
        if not aim_cfg:
            return None
        ref_clip = clips[cfg.get("ads_clip") or cfg.get("idle_clip", "idle")][0][0]
        if optic:
            # a sight/scope mod (attachment_models.optic_aims): its own IronSights point, measured on the same
            # reference pose as the gun's and moved by the same bake. Rust aims through the mod, not the irons.
            raw = _rust_world(ref_clip) if proj_k else rust_world(ref_clip)
            keys = {k.lower(): k for k in raw}
            # nearest bone first; skip bones whose posed frame tips the sight line > 30 deg off the view axis (M249
            # topcover/joint23 were 65 deg off: their Avatar pose doesn't match the prefab's frame)
            found = []
            for c in optic:
                if c["bone"].lower() not in keys:
                    continue
                c = dict(c, bone=keys[c["bone"].lower()])
                a_, t_ = aim_target(raw, c)
                d_ = [t_[i] - a_[i] for i in range(3)]
                n_ = math.sqrt(sum(x * x for x in d_)) or 1.0
                found.append((d_[0] / n_ >= math.cos(math.radians(30.0)), c, a_, t_))
            if not found:
                print(f"   optic aim: none of {[c['bone'] for c in optic]} in the Avatar; keeps the iron-sight ADS")
                return None
            ok_, cand, aim, tgt = next((f for f in found if f[0]), found[0])
            if cand["bone"] != found[0][1]["bone"]:
                print(f"   optic aim: measured from {cand['bone']} ({found[0][1]['bone']} tips the sight line off the view)")
            if proj_k:
                aim, tgt = P(aim), P(tgt)
        elif proj_k:  # measured before the bake: the eye is the bake's fixed point, the target moves with it
            aim, tgt = list(proj_c), P(proj_tgt)
        else:
            aim, tgt = aim_target(rust_world(clips[cfg.get("ads_clip") or cfg.get("idle_clip", "idle")][0][0]))
        d = [tgt[i] - aim[i] for i in range(3)]
        n = math.sqrt(sum(c * c for c in d)) or 1.0
        d = [c / n for c in d]
        if cfg.get("aim_straight"):
            # Compound Bow: Rust's ironsight target is 17 deg off; its drawn pose already holds the arrow on the
            # view line, so only the aim point position is used (the rotation tipped the bow left and up)
            d = [1.0, 0.0, 0.0]
        if math.degrees(math.acos(max(-1.0, min(1.0, d[0])))) > 30:
            # the target transform hangs off another parent than the aim point (M92: 47 deg sideways, the pistol
            # swung off screen in ADS); every other gun's line is within 6 deg of straight ahead
            print(f"   aim->target line is {math.degrees(math.acos(d[0])):.0f} deg off the view axis; aiming straight ahead")
            d = [1.0, 0.0, 0.0]
        # minimal rotation taking d onto +X
        ax = [0.0, d[2], -d[1]]  # d x (1,0,0)
        s_ = math.sqrt(sum(c * c for c in ax)); c_ = d[0]
        roll_ok = False
        ac_ = (cfg.get("aim_point") or {}) if not optic else {}
        if ac_.get("rot") and not cfg.get("aim_straight") and d[0] > math.cos(math.radians(30.0)):
            # ADSROLL: Rust lines up the aimPoint's whole frame with the camera: +Z forward (d), +Y up
            ref_rw = rust_world(clips[cfg.get("ads_clip") or cfg.get("idle_clip", "idle")][0][0])
            q_ = mat_from_quat(ac_["rot"])
            up_cfg = dict(ac_, rot=None, target=[ac_["pos"][i] + 0.5 * q_[i][1] for i in range(3)])
            a0_, u0_ = aim_target(ref_rw, up_cfg)
            if proj_k:
                a0_, u0_ = P(a0_), P(u0_)
            u = [u0_[i] - a0_[i] for i in range(3)]
            ud = sum(u[i] * d[i] for i in range(3))
            u = [u[i] - ud * d[i] for i in range(3)]
            un = math.sqrt(sum(c * c for c in u))
            if un > 1e-6:
                u = [c / un for c in u]
                y = [u[1] * d[2] - u[2] * d[1], u[2] * d[0] - u[0] * d[2], u[0] * d[1] - u[1] * d[0]]  # up x fwd = left
                rd = [list(d), y, u]
                roll_ok = True
                print(f"   ADS roll: aimPoint up {math.degrees(math.atan2(-y[2], u[2])):+.1f} deg from upright before the turn")
        if roll_ok:
            pass
        elif s_ < 1e-8:
            rd = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
        else:
            k = [c / s_ for c in ax]; ang = math.atan2(s_, c_)
            q = (k[0] * math.sin(ang / 2), k[1] * math.sin(ang / 2), k[2] * math.sin(ang / 2), math.cos(ang / 2))
            rd = mat_from_quat(q)
        ra = mv3(rd, aim)
        if not optic:
            report["ads"] = {"aim_point": aim, "target": tgt}
        # the aim point is Rust's eye position: put it on the camera, then optionally slide along the view axis
        # (ads_offset, inches, negative = closer). Rust also narrows its viewmodel FOV by 30 deg in ADS, which makes
        # the gun bigger; BO3 can't scale the mesh, so pulling it closer is the stand-in.
        ads_off = [0.0, 0.0, 0.0] if proj_k else [float(c) for c in cfg.get("ads_offset", [0, 0, 0])]
        tr = [-ra[0] + ads_off[0], -ra[1] + ads_off[1], -ra[2] + ads_off[2]]
        # ads_pitch (degrees, + raises the muzzle): tilt about the camera so the rear notch and the front post sit
        # on one line (SKS: aim->target ran 0.5 in high at the rear after the 0.5 in lift, Ryan "back too high")
        pa = 0.0 if proj_k else math.radians(float(cfg.get("ads_pitch", 0.0)))
        if pa:
            c, s = math.cos(pa), math.sin(pa)
            rp = [[c, 0.0, -s], [0.0, 1.0, 0.0], [s, 0.0, c]]
            rd = [[sum(rp[i][k] * rd[k][j] for k in range(3)) for j in range(3)] for i in range(3)]
            tr = mv3(rp, tr)
        return rd, tr

    ads_delta = ads_delta_from_aim()
    if ex_path or melee_raw:  # MELEEKNIFE28: park the knife out of view outside the melee; lower the gun in it
        _rw_mk = rust_world
        _park = (cfg.get("melee_knife") or {}).get("park_in", [-60.0, 0.0, -60.0])
        _ex_leaves = {lf for m in ex_path for lf in m}
        _gun_leaves_mk = set(leaf_path) - set(hand_path)

        def rust_world(frame):
            out = _rw_mk(frame)
            d = (frame[1] or {}).get("§DROP")
            if d is None:
                for lf in _ex_leaves:
                    if lf in out:
                        out[lf] = (out[lf][0], [out[lf][1][i] + _park[i] for i in range(3)])
            elif d[0][0] > 0:
                for lf in _gun_leaves_mk:
                    if lf in out:
                        out[lf] = (out[lf][0], [out[lf][1][0], out[lf][1][1], out[lf][1][2] - d[0][0]])
            return out

    # sight/scope mods: every ADS anim again, aimed through the mod's own sight (build.py sets them on the
    # attachmentunique: adsUpAnim, adsDownAnim, adsFireAnim, ...)
    optic_specs = []
    for mid, cands in (cfg.get("optic_aims") or {}).items():
        od = ads_delta_from_aim(cands) if ads_delta else None
        if od is None:
            continue
        report.setdefault("optics", []).append(mid)
        for spec in cfg["anims"]:
            if spec.get("type") == "ads_blend" or spec.get("ads") or spec.get("blend_ads"):
                optic_specs.append(dict(spec, name=f"{spec['name']}_{mid}", _ads_delta=od))
        dv = [od[1][i] - ads_delta[1][i] for i in range(3)]
        print(f"   {mid}: ADS through its own sight (on {cands[0]['mount']}), gun moved "
              f"{dv[0]:+.2f} {dv[1]:+.2f} {dv[2]:+.2f} in from the iron-sight ADS")
    # hip pose nudge (BO3 inches: +X forward, +Y left, +Z up), for the non-ADS anims only. Rust squashes its
    # viewmodel to 56% depth and renders it with its own FOV, neither of which BO3 bones can reproduce exactly.
    hip = [float(c) for c in cfg.get("hip_offset", [0, 0, 0])]
    hip_delta = ([[1, 0, 0], [0, 1, 0], [0, 0, 1]], hip) if any(hip) else None
    if proj_k:
        # hip = Rust's hip view at the same zoom: the bake scaled depth about the eye point, not the camera, so move
        # the rig back by (1 - k) of the eye's depth. Hand-tuned hip_offset is ignored.
        hip_x = -(1.0 - proj_k) * proj_c[0]
        # projection_k_hip: Rust's hip zoom over BO3's hip viewmodel FOV. The bake can only match one camera (ADS),
        # so at hip the rig is pushed back until the gun's mean depth projects at Rust's hip size (Ryan 2026-11-12:
        # ADS exact, hip by formula). Parts nearer than that (hands) come out a little smaller than Rust's.
        k_hip = float(cfg.get("projection_k_hip") or 0.0)
        if k_hip:
            hip_x += (k_hip - proj_k) * proj_xref
        print(f"   hip: rig moved {hip_x:+.2f} in along the view (k_hip {k_hip:.3f})")
        hip_t = [hip_x, 0.0, 0.0]
        if hb_info and hb_info.get("mode") == "axis":  # the axis helpers draw the hip camera's squash themselves
            hip_t = [0.0, 0.0, 0.0]
        elif hb_info or cfg.get("camera_zoom"):  # the bake scaled about the eye along the aim axis: back by (1 - k) of the eye's depth along it
            cd = sum(proj_c[i] * proj_d[i] for i in range(3))
            hip_t = [-(1.0 - proj_k) * cd * proj_d[i] for i in range(3)]
            print(f"   hip (helper bones): rig moved {[round(c, 2) for c in hip_t]} in")
        hip_delta = ([[1, 0, 0], [0, 1, 0], [0, 0, 1]], hip_t)

    def write_anim(aname, frames_poses, fps, notes=()):
        parts = [{"name": n} for n in part_names]
        fr = []
        for i, poses in enumerate(frames_poses):
            fr.append({"index": i, "parts": {pi: pose_from(*poses[n]) for pi, n in enumerate(part_names)}})
        a = {"parts": parts, "framerate": int(round(fps)), "frames": fr,
             "notetracks": [{"frame": f, "name": n} for f, n in notes]}
        xbin.write_xanim_bin(a, out / f"{aname}.xanim_bin", comment=f"bo3-rust {aname}")
        report["anims"][aname] = {"frames": len(fr), "fps": fps, "length": len(fr) / fps}

    for spec in cfg["anims"] + optic_specs:
        aname, src = spec["name"], spec.get("clip")
        ads_d = spec.get("_ads_delta") or ads_delta  # a sight/scope mod's own ADS move, else the gun's
        if cfg.get("ads_as_hip"):  # SPINUP4: ADS holds the hip pose (aiming only spins the barrel)
            ads_d = hip_delta
        if hb_info and ads_d and hb_info.get("mode") != "axis":  # the depth scale's constant part rides on tag_torso
            ads_d = helper_bones.ads_plus(hb_info, ads_d, mv3)
        ap_ = cfg.get("ads_pose_clip")
        if spec.get("type") == "ads_blend" and ap_ and ap_ in clips and not spec.get("_ads_delta") and not hb_info:
            # ADSGRIP: tag_view + tag_torso exactly as the 2-part anim, plus only the Rust bones and the gun tags, from
            # the idle pose to Rust's aiming-idle grip (gun body rebased onto idle's)
            n = max(2, int(spec.get("frames", 9)))
            rw_i = rust_world(clips[cfg.get("idle_clip", "idle")][0][0]); rw_a = rust_world(clips[ap_][0][0])
            leaf_ = body[3:]
            if leaf_ in rw_i and leaf_ in rw_a:
                sh_ = compose(rw_i[leaf_], invert(rw_a[leaf_]))
                rw_a = {k_: compose(sh_, v_) for k_, v_ in rw_a.items()}
            ident = ([[1, 0, 0], [0, 1, 0], [0, 0, 1]], [0.0, 0.0, 0.0])
            t0 = compose(hip_delta, ap9_pose0["tag_torso"]) if hip_delta else ap9_pose0["tag_torso"]
            t1 = compose(ads_d, ap9_pose0["tag_torso"]) if ads_d else ap9_pose0["tag_torso"]
            d0, d1 = hip_delta or ident, ads_d or ident
            # the Rust bones' parent chain under tag_torso must be in the anim too: the linker turns each part's pose
            # into a local against its parent from the SAME anim, else the skeleton bind (rs_ roots against a bind
            # tag_weapon got the ADS move twice: the gun left the view)
            gp_ = ["TAG_WEAPON_RIGHT", "tag_weapon"] + [b_["name"] for b_ in bones[1:] if b_["name"].startswith("rs_")] + ["tag_flash", "tag_brass"]
            fr_ = []
            for i in range(n):
                k = i / (n - 1)
                if spec.get("reverse"):
                    k = 1 - k
                k = k * k * (3 - 2 * k)  # smoothstep
                rw_k = {k_: blend(rw_i[k_], rw_a[k_], k) if k_ in rw_a else rw_i[k_] for k_ in rw_i}
                ps_ = frame_parts(rw_k, blend(d0, d1, k), k)
                names_ = ["tag_view", "tag_torso"] + [g_ for g_ in gp_ if g_ in ps_]
                fp = {0: pose_from(*ident), 1: pose_from(*ps_["tag_torso"])}
                for j_, g_ in enumerate(names_[2:], 2):
                    fp[j_] = pose_from(*ps_[g_])
                fr_.append({"index": i, "parts": fp})
            a = {"parts": [{"name": nm_} for nm_ in names_], "framerate": 30, "frames": fr_, "notetracks": []}
            xbin.write_xanim_bin(a, out / f"{aname}.xanim_bin", comment=f"bo3-rust {aname}")
            report["anims"][aname] = {"frames": n, "fps": 30, "length": n / 30}
            print(f"   {aname}: ADSGRIP test, {len(names_)} parts (tag_view, tag_torso, Rust bones, gun tags)")
            continue
        if spec.get("type") == "ads_blend":  # 2-part ADS transition like stock
            n = max(2, int(spec.get("frames", 9)))
            a = {"parts": [{"name": "tag_view"}, {"name": "tag_torso"}] + [{"name": n_} for n_, _ in hb_parts(0.0)],
                 "framerate": 30, "frames": [], "notetracks": []}
            t0 = compose(hip_delta, ap9_pose0["tag_torso"]) if hip_delta else ap9_pose0["tag_torso"]
            t1 = compose(ads_d, ap9_pose0["tag_torso"]) if ads_d else ap9_pose0["tag_torso"]
            if hb_info and hb_info.get("mode") == "axis" and ads_d:
                sk_ = {b_["name"]: pose_mat(b_) for b_ in sk_bones}
                ex_ = helper_bones.axis_blend_parts(hb_info, bones, sk_, ads_d, 1.0, tw_pose[0])[1]
                t1 = compose((ads_d[0], [ads_d[1][i] + ex_[i] for i in range(3)]), ap9_pose0["tag_torso"])
            ident = ([[1, 0, 0], [0, 1, 0], [0, 0, 1]], [0.0, 0.0, 0.0])
            for i in range(n):
                k = i / (n - 1)
                if spec.get("reverse"):
                    k = 1 - k
                k = k * k * (3 - 2 * k)  # smoothstep
                tp = pose_from(*blend(t0, t1, k))
                if spec.get("torso_scale"):
                    # EXPERIMENT: does BO3 apply an anim bone scale (and pass it to the children)? Scales tag_torso
                    # on its local axes, blended with the ADS fraction.
                    ts = spec["torso_scale"]
                    tp["scale"] = tuple(1.0 + k * (float(ts[j]) - 1.0) for j in range(3))
                fp = {0: pose_from(*ident), 1: tp}
                for j, (_, hp) in enumerate(hb_parts(k)):
                    fp[2 + j] = pose_from(*hp)
                a["frames"].append({"index": i, "parts": fp})
            xbin.write_xanim_bin(a, out / f"{aname}.xanim_bin", comment=f"bo3-rust {aname}")
            report["anims"][aname] = {"frames": n, "fps": 30, "length": n / 30}
            continue
        if spec.get("type") == "hidden_drop":
            # DROPFAST: the idle pose with the gun and arms moved out of view (camera tags kept): an instant drop
            frames, fps, _ = clips[cfg.get("idle_clip", "idle")]
            p0 = frame_parts(rust_world(frames[0]), hip_delta)
            keep_ = {"tag_view", "tag_torso", "tag_ads", "tag_cambone", "tag_camera", "tag_fill_light", "tag_gasmask"}
            ph = {k: (v if k in keep_ else (v[0], [v[1][i] + hide[i] for i in range(3)])) for k, v in p0.items()}
            write_anim(aname, [ph, ph], 30)
            report["events"][aname] = []
            continue
        if spec.get("type") == "pose_raise":
            # stock-style raise/drop from a held pose (the clip's first frame): arms and gun swing up from below
            # together. For guns whose Rust deploy takes a hand off the gun (LR-300 unfolds its stock).
            frames, fps, _ = clips[src or cfg.get("idle_clip", "idle")]
            rw = rust_world(frames[0])
            n = max(2, int(spec.get("frames", 12)))
            off = spec.get("offset", [-2.0, 0.0, -9.0]); a = math.radians(float(spec.get("pitch", 35.0)))
            ident = ([[1, 0, 0], [0, 1, 0], [0, 0, 1]], [0.0, 0.0, 0.0])
            low = ([[math.cos(a), 0, math.sin(a)], [0, 1, 0], [-math.sin(a), 0, math.cos(a)]], list(off))
            poses = []
            for i in range(n):
                k = i / (n - 1)
                if spec.get("reverse"):
                    k = 1 - k
                k = k * k * (3 - 2 * k)  # smoothstep
                poses.append(frame_parts(rw, compose(blend(low, ident, k), hip_delta or ident)))
            write_anim(aname, poses, 30)
            report["events"][aname] = []
            continue
        if spec.get("sequence"):
            # several Rust clips back to back, each optionally looped/cut to "seconds" (Compound Bow full draw)
            frames, fps, evs = [], None, []
            for s in spec["sequence"]:
                f, sfps, sev = clips[s["clip"]]
                fps = fps or sfps
                if s.get("start"):  # DRAW_TAIL: the clip from "start" seconds on, with its events (Rust's deploy
                    i0 = int(round(float(s["start"]) * sfps))  # after deployDelay: the draw copy's idle)
                    evs += [(len(frames) / fps + t - i0 / sfps, n_) for t, n_ in sev if t >= i0 / sfps - 1e-6]
                    f = f[i0:]
                if s.get("stretch"):
                    # the whole clip slowed to "stretch" seconds (Compound Bow: drawarrow_boost over Rust's 3 s hold)
                    n = max(1, int(round(s["stretch"] * sfps)))
                    frames += [f[min(len(f) - 1, int(i * len(f) / n))] for i in range(n)]
                    continue
                n = int(round(s["seconds"] * sfps)) if s.get("seconds") else len(f)
                frames += [f[i % len(f)] for i in range(n)]
        elif spec.get("crossfade"):
            # CROSSFADE: Rust's Animator: the clip at the state speed until exitTime, then a linear blend over the
            # transition into the target clip playing from 0. 30 fps real time, from cf t0 to cf t1 (seconds).
            cf = spec["crossfade"]
            tf, tfps, _ = clips[cf["to"]]
            tper = (len(tf) - 1) / tfps
            # CHAIN: earlier states (pre_deploy ...) each hand over at its exit time with its crossfade
            stg, s_at = [], 0.0
            for d_ in list(cf.get("pre", [])) + [{"clip": src, "speed": cf["speed"], "exit": cf["exit"], "fade": cf["fade"]}]:
                f_, fps_, ev_ = clips[d_["clip"]]
                sp_ = float(d_["speed"])
                stg.append({"f": f_, "fps": fps_, "ev": ev_, "spd": sp_, "fade": float(d_["fade"]), "s": s_at})
                s_at += float(d_["exit"]) * ((len(f_) - 1) / fps_) / sp_
            spd, fade = stg[-1]["spd"], stg[-1]["fade"]
            tau0 = s_at
            t0 = float(cf.get("t0") or 0.0)
            t1 = float(cf["t1"]) if cf.get("t1") is not None else (tau0 + tper if cf.get("to_loop_end") else tau0 + fade)

            def at(fr_, fps_, t_):
                x = max(0.0, min(t_ * fps_, len(fr_) - 1.0)); i_ = int(x); a_ = x - i_
                return mix(fr_[i_], fr_[min(i_ + 1, len(fr_) - 1)], a_)
            frames = []
            # RAISEEND: a raise (crossfade to its end) closes on the full target one frame before its frame 0, so the
            # anim BO3 plays next (idle from frame 0) continues it without a jump
            closing = not cf.get("to_loop_end") and cf.get("t1") is None
            ph = (t1 - tau0) + 1 / 30.0 if closing else 0.0
            for i_ in range(max(1, int(round((t1 - t0) * 30))) + (1 if closing else 0)):
                tau = t0 + i_ / 30.0
                k_ = max(j_ for j_, g_ in enumerate(stg) if g_["s"] <= tau + 1e-9)
                fr_ = at(stg[k_]["f"], stg[k_]["fps"], (tau - stg[k_]["s"]) * stg[k_]["spd"])
                if k_ and stg[k_ - 1]["fade"] > 0 and tau < stg[k_]["s"] + stg[k_ - 1]["fade"]:
                    p_ = stg[k_ - 1]
                    fr_ = mix(at(p_["f"], p_["fps"], (tau - p_["s"]) * p_["spd"]), fr_, (tau - stg[k_]["s"]) / p_["fade"])
                if tau >= tau0:
                    u_ = tau - tau0
                    fr_ = mix(fr_, at(tf, tfps, (u_ - ph) % tper if tper > 0 else 0.0), min(1.0, u_ / fade) if fade > 0 else 1.0)
                frames.append(fr_)
            fps = 30.0
            evs = []
            for j_, g_ in enumerate(stg):
                g_end = stg[j_ + 1]["s"] + g_["fade"] if j_ + 1 < len(stg) else tau0 + fade
                evs += [(g_["s"] + t / g_["spd"] - t0, n_) for t, n_ in g_["ev"]
                        if t0 - 1e-6 <= g_["s"] + t / g_["spd"] < min(t1, g_end)]
            report.setdefault("crossfade", {})[aname] = {"speed": spd, "exit_s": tau0, "fade": fade, "t0": t0, "t1": t1}
            print(f"   {aname}: Rust deploy x{spd:g}, crossfade {fade:.2f} s into {cf['to']} at {tau0:.3f} s; {t0:.3f}..{t1:.3f} s"
                  + (f" (after {len(stg) - 1} earlier state(s): " + ", ".join(f"x{g_['spd']:g} to {stg[j_ + 1]['s']:.3f} s, fade {g_['fade']:.2f}" for j_, g_ in enumerate(stg[:-1])) + ")" if len(stg) > 1 else ""))
        else:
            frames, fps, evs = clips[src]
        idx = list(range(len(frames)))
        if spec.get("start") is not None or spec.get("end") is not None:
            # part of a clip, in seconds (the Pump's fire-1 split into the shot and a rechamber anim, so BO3's
            # bolt-action rechamber can't fire a shot pressed during the pump)
            t0 = float(spec.get("start") or 0.0)
            t1 = float(spec["end"]) if spec.get("end") is not None else len(frames) / fps
            idx = [i for i in idx if t0 * fps - 1e-6 <= i < t1 * fps - 1e-6
                   or (spec.get("end_inclusive") and t0 * fps - 1e-6 <= i < t1 * fps + 1 - 1e-6)]  # RUSTSTATE
            evs = [(t - t0, n) for t, n in evs if t0 <= t < t1]
        if spec.get("reverse"):
            idx = idx[::-1]
        step = int(spec.get("step", 1))
        idx = idx[::step]
        if spec.get("max_frames"):
            idx = idx[:int(spec["max_frames"])]
        delta = ads_d if spec.get("ads") else hip_delta
        _rfc = None  # REFIT: collect this anim's frames, refit them as one sequence
        if proj_k and "_rf_collect" in dir() and not spec.get("ads") and not spec.get("rust_timeline") and len(idx) > 2                 and spec.get("clip") not in melee_raw:  # MELEEKNIFE28: no REFIT of the knife swing
            _rfc = []
            _rf_collect[0] = _rfc
        rws = [rust_world(frames[i]) for i in idx]
        if _rfc is not None:
            _rf_collect[0] = None
            if len(_rfc) == len(rws) and all(_rfc[i][1] is rws[i] for i in range(len(rws))):
                rws = _rf_sequence(aname, _rfc, rws)
        if spec.get("rebase_to_idle", bool(spec.get("ads"))):
            # Rust's ADS clips (fire_ADS, ...) start from its idle_ADS pose, but BO3's ADS idle is our hip idle clip
            # moved by ads_delta. Shift the whole clip rigidly so its first frame puts the gun where the idle clip
            # has it: otherwise the gun jumps when an ADS shot starts and snaps back when the anim ends (Semi-Auto
            # Pistol: about 0.9 in and 0.6 deg).
            ref_w = rust_world(clips[cfg.get("idle_clip", "idle")][0][0])
            src_w = rust_world(frames[0] if spec.get("start") else frames[idx[0]])  # RUSTSTATE: split parts, one shift
            leaf = body[3:]
            if leaf in ref_w and leaf in src_w:
                shift = compose(ref_w[leaf], invert(src_w[leaf]))
                rws = [{k: compose(shift, v) for k, v in rw.items()} for rw in rws]
        if spec.get("rust_timeline") and rws:
            # RUSTSTATE2: fire + rechamber of a bolt-action gun as one Rust timeline from the shot (build.py), this
            # anim = its part of it: fire [0, fireTime], rechamber [fireTime, fireTime + rechamberTime]
            tl_ = spec["rust_timeline"]
            ik_ = cfg.get("idle_clip", "idle")
            lf_ = body[3:]
            rb_ = spec.get("rebase_to_idle", bool(spec.get("ads")))
            ref0_ = rust_world(clips[ik_][0][0])

            def _tl_seq(k_):
                fr_, fk_ = clips[k_][0], clips[k_][1]
                ws_ = [rust_world(f_) for f_ in fr_]
                if rb_ and lf_ in ws_[0] and lf_ in ref0_:
                    sh_ = compose(ref0_[lf_], invert(ws_[0][lf_]))
                    ws_ = [{b: compose(sh_, v) for b, v in w_.items()} for w_ in ws_]
                return ws_, fk_

            def _tl_at(ws_, fk_, ct):
                j_ = max(0.0, min(ct * fk_, len(ws_) - 1.0))
                i_ = int(j_); a_ = j_ - i_
                if a_ < 1e-6 or i_ + 1 >= len(ws_):
                    return ws_[i_]
                return {b: (blend(v, ws_[i_ + 1][b], a_) if b in ws_[i_ + 1] else v) for b, v in ws_[i_].items()}

            def _tl_mix(pa_, pb_, w_, skip=()):
                return _hblend(pa_, pb_, w_, skip)  # HBLEND28
            A_, fa_ = _tl_seq(tl_["attack"]["clip"])
            C_, fc_ = _tl_seq(tl_["cycle"]["clip"])
            at_, cy_ = tl_["attack"], tl_["cycle"]
            La_, Lc_ = (len(A_) - 1) / fa_, (len(C_) - 1) / fc_
            ea_ = float(at_["exit"]) * La_ if at_.get("exit") and float(at_["exit"]) > 0.01 else La_
            ec_ = float(cy_["exit"]) * Lc_ if cy_.get("exit") and float(cy_["exit"]) > 0.01 else Lc_
            sa_, sc_ = float(at_["speed"] or 1.0), float(cy_["speed"] or 1.0)
            pa_t, fda = ea_ / sa_, float(at_.get("fade") or 0.0)
            pc_t, fdc = ec_ / sc_, float(cy_.get("fade") or 0.0)
            inc = float(cy_.get("in_fade") or 0.0)
            D_, T_, ft_ = float(tl_["delay"]), float(tl_["total"]), float(tl_["fire_time"])
            nat_ = D_ + pc_t + fdc
            kc_ = 1.0
            if nat_ <= T_ + 1e-9:
                how_ = f"cycle ends {T_ - nat_:.3f} s before the next shot: rest pose held"
            elif D_ + pc_t < T_ - 1e-9:
                how_ = f"cycle exit fade {fdc:.3f} -> {T_ - D_ - pc_t:.3f} s (compressed into the time left)"
                fdc = T_ - D_ - pc_t
            else:
                kc_ = (T_ - D_) / (pc_t + fdc)
                how_ = f"cycle time-scaled x{1 / kc_:.3f} (its exit is past the next shot)" + (" FLAG >10%" if 1 / kc_ > 1.10 else "")
            ce_ = _tl_at(C_, fc_, ec_)
            gone_ = set()
            if lf_ in ce_ and lf_ in ref0_:  # parts that left the gun (ejected case) are not pulled back
                ib_s, ib_t = invert(ce_[lf_]), invert(ref0_[lf_])
                gone_ = {b for b, v in ce_.items() if b in ref0_ and b not in hand_path
                         and _left_gun(compose(ib_s, v)[1], compose(ib_t, ref0_[b])[1])}

            def _tl_pose(u):
                pa_ = _tl_at(A_, fa_, min(ea_, u * sa_))
                if fda > 0 and u > pa_t:
                    pa_ = _tl_mix(pa_, ref0_, min(1.0, (u - pa_t) / fda), gone_)
                elif fda <= 0 and u >= pa_t:
                    pa_ = _tl_mix(pa_, ref0_, 1.0, gone_)
                if u < D_:
                    return pa_
                c_ = (u - D_) / kc_
                pc_ = _tl_at(C_, fc_, min(ec_, c_ * sc_))
                if c_ > pc_t:
                    pc_ = _tl_mix(pc_, ref0_, min(1.0, (c_ - pc_t) / fdc) if fdc > 0 else 1.0, gone_)
                return _tl_mix(pa_, pc_, min(1.0, c_ / inc) if inc > 0 else 1.0)
            u0_, u1_ = (0.0, ft_) if tl_["part"] == "fire" else (ft_, T_)
            n_ = max(2, int(round((u1_ - u0_) * 30)) + 1)
            rws = [_tl_pose(u0_ + (u1_ - u0_) * i_ / (n_ - 1)) for i_ in range(n_)]
            if tl_["part"] != "fire":
                rws[-1] = _tl_mix(rws[-1], ref0_, 1.0, gone_)
            ae_ = [(t / sa_, n) for t, n in clips[tl_["attack"]["clip"]][2]]
            ce2_ = [(D_ + t / sc_ * kc_, n) for t, n in clips[tl_["cycle"]["clip"]][2]]
            evs = [(t - u0_, n) for t, n in ae_ + ce2_ if u0_ - 1e-6 <= t < u1_ + (1e-6 if tl_["part"] != "fire" else -1e-6)]
            fps, step = 30.0, 1
            report.setdefault("ruststate", {})[aname] = {
                "state": "timeline " + tl_["part"], "to_state": "rechamber" if tl_["part"] == "fire" else "idle",
                "speed": sc_, "exit": cy_.get("exit"), "fade": fdc, "in_fade": inc, "natural": nat_,
                "length": u1_ - u0_, "gdt_time": u1_ - u0_, "fit": f"timeline: cycle at +{D_:g} s; {how_}",
                "left_gun": sorted(gone_), "cycle_scale": 1 / kc_}
            print(f"   {aname}: timeline {tl_['part']} {u0_:.3f}..{u1_:.3f} s of {T_:.3f} s (attack x{sa_:g}, cycle x{sc_:g} "
                  f"at +{D_:g} s, in {inc:.3f} s, exit {cy_.get('exit')}); {how_}")
        elif spec.get("rust_state") and rws and len(idx) > 1 and not spec.get("reverse") and int(spec.get("step", 1)) == 1:
            # RUSTSTATE: the clip as Rust's Animator shows it: entry crossfade from the previous state's pose, the clip
            # at the state speed until the exit time, then the crossfade into the next state's pose; last frame = that
            # pose (the next BO3 anim's first frame). Fitted to the slot's GDT time (see build.py ruststate_anims).
            rs_ = spec["rust_state"]
            ik_ = cfg.get("idle_clip", "idle")

            def _rs_pose(k_, t_=0.0):
                if not k_ or (k_ != "idle" and k_ not in clips):
                    return None
                if k_ == "idle" and spec.get("ads") and cfg.get("ads_pose_clip") in clips:
                    k_ = cfg["ads_pose_clip"]  # FIREADS: ads_grip gun: the ADS rest is Rust's aiming idle grip
                fr_, fps_k = clips[ik_ if k_ == "idle" else k_][0], clips[ik_ if k_ == "idle" else k_][1]
                p_ = rust_world(fr_[min(len(fr_) - 1, int(round(t_ * fps_k)))])
                lf_ = body[3:]
                if k_ != "idle" and spec.get("rebase_to_idle", bool(spec.get("ads"))) and lf_ in p_:
                    # ADS anims live in the idle's frame (rebased): so does the pose they hand over to
                    ref0 = rust_world(clips[ik_][0][0])
                    if lf_ in ref0:
                        sh_ = compose(ref0[lf_], invert(p_[lf_]))
                        p_ = {b: compose(sh_, v) for b, v in p_.items()}
                return p_
            to_p, from_p = _rs_pose(rs_.get("to"), float(rs_.get("to_t") or 0.0)), _rs_pose(rs_.get("from"))
            spd_ = float(rs_.get("speed") or 1.0)
            ct0_, ct1_ = idx[0] / fps, idx[-1] / fps
            ect_ = min(ct1_, float(rs_["exit"]) * (len(frames) - 1) / fps) if rs_.get("exit") is not None and float(rs_["exit"]) > 0.01 else ct1_  # exit 0: Unity's "at the clip end"
            play_ = max(0.0, (ect_ - ct0_) / spd_)
            fade_ = float(rs_.get("fade") or 0.0) if to_p else 0.0
            inf_ = float(rs_.get("in_fade") or 0.0) if from_p else 0.0
            nat_ = play_ + fade_
            gt_ = float(rs_.get("gdt_time") or 0.0)
            k_, T_, how_ = 1.0, nat_, "Rust length"
            if gt_ > 0 and nat_ > 0 and rs_.get("fit", "slot") == "slot":
                # RUSTSTATE2: BO3 cuts at the slot time, so the clip IS the slot time and ends on the next pose there
                if nat_ <= gt_ + 1e-9:
                    T_ = gt_
                    how_ = f"holds the next pose {gt_ - nat_:.3f} s to the slot time" if gt_ - nat_ > 1e-6 else "= slot time"
                elif play_ < gt_ - min(0.05, fade_) - 1e-9:  # a fade under 0.05 s would be a snap: scale instead
                    how_ = f"exit fade {fade_:.3f} -> {gt_ - play_:.3f} s, on the next pose at the slot time"
                    fade_, T_ = gt_ - play_, gt_
                else:
                    k_, T_ = gt_ / nat_, gt_
                    how_ = f"time-scaled x{nat_ / gt_:.3f} (Rust's exit is past the slot time)" + (" FLAG >10%" if nat_ / gt_ > 1.10 else "")
            elif gt_ > 0:
                how_ = f"fire: Rust length {nat_:.3f} s (the next shot interrupts it, as in Rust); slot {gt_:.3f} s"

            def _rs_at(ct):
                j_ = max(0.0, min((ct - ct0_) * fps, len(rws) - 1.0))
                i_ = int(j_); a_ = j_ - i_
                if a_ < 1e-6 or i_ + 1 >= len(rws):
                    return rws[i_]
                return {b: (blend(v, rws[i_ + 1][b], a_) if b in rws[i_ + 1] else v) for b, v in rws[i_].items()}
            body_ = cfg.get("gun_body_bone")
            src_e = _rs_at(ect_)
            gone_ = set()
            if to_p and body_ in src_e and body_ in to_p:  # parts that left the gun (fired / ejected) stay where they are
                ib_s, ib_t = invert(src_e[body_]), invert(to_p[body_])
                for b, v in src_e.items():
                    if b in to_p and b not in hand_path and _left_gun(compose(ib_s, v)[1], compose(ib_t, to_p[b])[1]):
                        gone_.add(b)
            n_ = max(2, int(round(T_ * 30)) + 1)
            new_ = []
            for i_ in range(n_):
                tau = (T_ * i_ / (n_ - 1)) / k_
                f_ = _rs_at(min(ct1_, ct0_ + min(tau, play_ + fade_) * spd_))
                if from_p and inf_ > 0 and tau < inf_:
                    # HBLEND28: from_p -> this frame, per bone in its parent's frame (parts that left the gun: this frame)
                    _fp = {b: (from_p[b] if b in from_p and b not in gone_ else v) for b, v in f_.items()}
                    f_ = _hblend(_fp, f_, tau / inf_)
                if to_p:
                    wt = 1.0 if i_ == n_ - 1 else (min(1.0, max(0.0, (tau - play_) / fade_)) if fade_ > 0 else float(tau >= play_))
                    if wt > 0:
                        f_ = _hblend(f_, to_p, wt, gone_)  # HBLEND28
                new_.append(f_)
            rws = new_
            evs = [(t / spd_ * k_, n) for t, n in evs if t / spd_ * k_ <= T_ + 1e-6]
            fps, step = 30.0, 1
            report.setdefault("ruststate", {})[aname] = {
                "state": rs_.get("state"), "to_state": rs_.get("to_state"), "speed": spd_, "exit": rs_.get("exit"),
                "fade": fade_, "in_fade": inf_, "natural": nat_, "length": T_, "gdt_time": gt_ or None, "fit": how_,
                "left_gun": sorted(gone_)}
            print(f"   {aname}: Rust state {rs_.get('state')} x{spd_:g} to exit {rs_.get('exit')}, fade {fade_:.3f} s into "
                  f"{rs_.get('to_state')}" + (f", in from {rs_.get('from')} {inf_:.3f} s" if from_p else "")
                  + f"; {T_:.3f} s ({how_})" + (f"; left the gun: {', '.join(sorted(gone_))}" if gone_ else ""))
        if spec.get("blend_ads"):
            # Rust clip on every bone while the gun moves hip -> ADS ("in") or ADS -> hip ("out") over the clip,
            # e.g. the Compound Bow's drawarrow as its ADS-up anim
            ident = ([[1, 0, 0], [0, 1, 0], [0, 0, 1]], [0.0, 0.0, 0.0])
            d0, d1 = hip_delta or ident, ads_d or ident
            poses = []
            for i, rw in enumerate(rws):
                k = i / max(1, len(rws) - 1)
                if spec["blend_ads"] == "out":
                    k = 1 - k
                k = k * k * (3 - 2 * k)  # smoothstep
                poses.append(frame_parts(rw, blend(d0, d1, k), k))
        else:
            poses = [frame_parts(rw, delta, 1.0 if spec.get("ads") else 0.0) for rw in rws]
        if aname == f"vm_{name}_idle" and not spec.get("ads") and poses and body in poses[0] and "tag_torso" in poses[0]:
            # IDLE_ON_TORSO: BO3's ADS anims only drive tag_torso / tag_view, so in ADS the gun plays this hip idle
            # (SKS sights swung 15.5 px). The idle's rigid gun-body motion goes on tag_torso; every other part keeps
            # its world pose (hip picture unchanged) and in ADS, where tag_torso is the ADS anim's, the gun is still.
            b0 = poses[0][body]
            for p_ in poses:
                p_["tag_torso"] = compose(compose(p_[body], invert(b0)), p_["tag_torso"])
            print(f"   {aname}: rigid gun motion on tag_torso (still in ADS)")
        notes = [] if spec.get("reverse") else [(int(round(t * fps / step)), n) for t, n in evs]
        if spec.get("name") in cfg.get("raise_notes", {}):  # RAISE_NOTE: the raise sound as a notetrack sound
            notes = [(0, cfg["raise_notes"][spec["name"]])] + notes
        if spec.get("name") in cfg.get("reload_notes", {}) and not spec.get("reverse"):
            # RELOADSOUND: the reload sound (mixed from these Rust events by build.py) as a notetrack sound
            stems_ = set(cfg.get("audio_stems") or [])
            # EVENTSOUND26: one sound per Rust event, at that event's frame (build.py writes <alias>_<i>), not one
            # mix from frame 0: BO3 restarts a fire anim on the next shot and Rust's events past that point never
            # fire, so the SPAS-12's rack (frame 12) only plays after the last shot, as in Rust
            base_ = cfg["reload_notes"][spec["name"]]
            ev_notes = [(int(round(t * fps / step)), f"{base_[:-4]}_{i}_plr")
                        for i, (t, n) in enumerate([e for e in evs if U.resolve_sound(e[1], stems_, cfg.get("event_sounds"))])]
            if ev_notes:
                notes = ev_notes + notes
            else:
                print(f"   {aname}: reload sound: none (no Rust sound event resolves to a WAV)")
        write_anim(aname, poses, fps / step, notes)
        if aname == f"vm_{name}_idle" and not spec.get("ads") and poses:
            sprint_src = (poses, fps / step)  # SPRINTLOWER source: the hip idle as written
            sprint_rw0 = rws[0] if rws else None  # SPRINTEXACT4b: the idle's first Rust-world frame (aim target)
        report["events"][aname] = [(t / step, n) for t, n in evs] if not spec.get("reverse") else []
    # SPRINTLOWER: Rust's ViewmodelLower (no sprint clip in Rust): pitch the whole viewmodel down about the camera by
    # lowerScale * 25 deg, eased 25 * (1 - e^(-20 t)); BO3 sprint in / loop / out on the idle
    vl = next((c for c in (cfg.get("prefab_tree") or {}).get("components", [])
               if isinstance(c, dict) and "lowerOnSprint" in c), None) or cfg.get("vm_lower")  # RUNBOB: MGL fallback
    if vl and int(vl.get("lowerOnSprint") or 0) and sprint_src:
        th_r = math.radians(25.0 * float(vl.get("lowerScale", 1.0)))
        sp_poses, sp_fps = sprint_src
        # Rust turns the vm under its own (wider) camera; our rig is baked for BO3's narrower one (depth x c, c = Rust
        # hip tan / BO3 hip tan), and a turn doesn't commute with that. Keep the gun rigid and pick the BO3 angle
        # that puts the gun bones where Rust's camera shows them after its turn (least squares on screen height of the gun points still on screen in Rust).
        th = th_r
        c_ = float(cfg.get("sprint_cam_ratio") or 0.0)
        gun_lv_ = set(leaf_path) - set(hand_path)
        gpts = [v[1] for k, v in sp_poses[0].items()
                if ((k.startswith("rs_") and k[3:] in gun_lv_) or k == "tag_flash") and v[1][0] > 1.0]
        if c_ and gpts:
            def _u(px, pz, a, cc):  # screen height (BO3 tan units) after pitching the point down by a; cc: depth scale
                X = px / cc
                return (-X * math.sin(a) + pz * math.cos(a)) / (X * math.cos(a) + pz * math.sin(a)) / cc
            want = [_u(p_[0], p_[2], th_r, c_) for p_ in gpts]
            # match what stays on screen in Rust after its turn (|height| inside BO3's half view = Rust's); if nothing
            # does, match the highest point (it leaves the view last)
            tb = float(cfg.get("sprint_bo3_tan") or 1e9)
            pair = [(p_, w_) for p_, w_ in zip(gpts, want) if abs(w_) <= tb] or [max(zip(gpts, want), key=lambda q: q[1])]
            def _err(a):
                return sum((_u(p_[0], p_[2], a, 1.0) - w_) ** 2 for p_, w_ in pair)
            th = min((math.radians(0.05 * i_) for i_ in range(1201)), key=_err)  # least squares over the gun bones
        def _low(p_, a):
            c_, s_ = math.cos(a), math.sin(a)
            L = ([[c_, 0.0, s_], [0.0, 1.0, 0.0], [-s_, 0.0, c_]], [0.0, 0.0, 0.0])  # BO3 +Y = left: nose down
            return {k: (v if k == "tag_view" else compose(L, v)) for k, v in p_.items()}
        # SPRINTLOOP: like stock sprint anims, tag_torso / tag_view / the camera tags stay put; the rig bones carry the move
        _SPRINT_KEEP = {"tag_view", "tag_torso", "tag_ads", "tag_cambone", "tag_camera", "tag_fill_light", "tag_gasmask"}
        # SPRINTEXACT: Rust's exact lowering (no fit): lowerScale x 25 deg about the camera (the eye), through the bake
        th = th_r
        _pc, _pd = locals().get("proj_c"), locals().get("proj_d")
        # SPRINTEXACT2: Rust's root sits above the rig and its depth squash: un-squash by the camera ratio only
        _pk = float(cfg.get("sprint_cam_ratio") or locals().get("proj_k") or 1.0) * float(cfg.get("depth_squash") or 1.0)
        _pc = list(_pc) if _pc else [0.0, 0.0, 0.0]
        _pd = list(_pd) if _pd else [1.0, 0.0, 0.0]
        _bm = 1.0  # Bob metres -> Rust camera space units (x INCH)
        if cfg.get("sprint_root_ratio"):
            # SPRINTEXACT4: Rust's root motion happens in its real camera (main fov, vm_fov_scale): the camera at the BO3
            # camera origin looking down +x, depth / root ratio; Bob's metres show at old ratio / new ratio
            _bm = float(cfg.get("sprint_cam_ratio") or cfg["sprint_root_ratio"]) / float(cfg["sprint_root_ratio"])
            _pk = float(cfg["sprint_root_ratio"]) * float(cfg.get("depth_squash") or 1.0)
            _pc, _pd = [0.0, 0.0, 0.0], [1.0, 0.0, 0.0]

        def _to_rust(t):  # SPRINTEXACT2: BO3 point -> Rust camera space (camera at the eye, depth / ratio)
            u = [t[i] - _pc[i] for i in range(3)]
            sd = sum(u[i] * _pd[i] for i in range(3))
            return [u[i] + (1.0 / _pk - 1.0) * sd * _pd[i] for i in range(3)]

        def _from_rust(u):
            sd = sum(u[i] * _pd[i] for i in range(3))
            return [_pc[i] + u[i] + (_pk - 1.0) * sd * _pd[i] for i in range(3)]

        # the rigid solve is pinned at the muzzle (tag_flash): Rust's sprint pose shows the front of the gun, so that is
        # the point kept exactly where Rust's camera shows it; without tag_flash, the most forward gun-body point
        _anc = "tag_flash" if "tag_flash" in sp_poses[0] else None
        if not _anc:
            _gl = [k for k in sp_poses[0] if k.startswith("rs_") and k[3:] in (set(leaf_path) - set(hand_path))]
            _anc = max(_gl, key=lambda k: sp_poses[0][k][1][0]) if _gl else body
            print(f"   SPRINTEXACT2: no tag_flash; rigid sprint anchor {_anc} (most forward gun point)")

        # SPRINTEXACT4b: pin the rigid solve at Rust's IronSights targetPoint (the front sight) in the gun-body frame
        _anc_loc = None
        _rw0 = locals().get("sprint_rw0")
        try:
            _ac = cfg.get("aim_point")
            if _ac and _rw0 and _ac["bone"] in _rw0 and body in sp_poses[0]:
                _ey, _tg = aim_target(_rw0)
                _bt = _rw0[_ac["bone"]][1]
                _off = [_tg[i] - _bt[i] for i in range(3)]
                _sqf = locals().get("_sq")
                _off = _sqf(_off) if (_sqf and proj_k) else _off
                _tgo = [_bt[i] + _off[i] for i in range(3)]
                # the written idle = the Rust-world frame moved rigidly (hip delta): solve it on the gun's own bones
                import numpy as _np
                _pr = [(l_, "rs_" + l_) for l_ in list(gun_parent) + [body[3:] if body.startswith("rs_") else body]
                       if l_ in _rw0 and ("rs_" + l_) in sp_poses[0]]
                _A = _np.array([_rw0[a][1] for a, _ in _pr]); _Bm = _np.array([sp_poses[0][b][1] for _, b in _pr])
                if len(_pr) >= 3:
                    _ca, _cb = _A.mean(0), _Bm.mean(0)
                    _U, _S, _Vt = _np.linalg.svd((_A - _ca).T @ (_Bm - _cb))
                    _dd = _np.sign(_np.linalg.det(_Vt.T @ _U.T))
                    _Rk = _Vt.T @ _np.diag([1.0, 1.0, _dd]) @ _U.T
                    _res = float(_np.abs((_A - _ca) @ _Rk.T + _cb - _Bm).max())
                    _tw = list(_Rk @ (_np.array(_tgo) - _ca) + _cb)
                    _anc_loc = compose(invert(sp_poses[0][body]), (sp_poses[0][body][0], _tw))[1]
                    print(f"   SPRINTEXACT4: rigid sprint anchor = Rust IronSights target ({_ac['bone']}), "
                          f"{[round(float(c), 2) for c in _tw]} at the idle (rigid fit on {len(_pr)} gun bones, worst {_res:.4f} in)")
        except Exception as _e:  # noqa: BLE001
            print(f"   SPRINTEXACT4: no IronSights target ({_e}); anchor {_anc}")
            _anc_loc = None
        if _anc_loc is None:
            print(f"   SPRINTEXACT4: rigid sprint anchor {_anc} (no IronSights target)")

        def _root_rigid(p_, rot_, pos_):
            """Rust root transform (rig point p -> pos_ + rot_ p, Rust camera space) solved at the anchor point (the
            muzzle), applied to the whole rig as one rigid BO3 move (SPRINTEXACT2: keeps rigid bones together)."""
            a_ = _anc if _anc in p_ else body
            if a_ not in p_:
                return p_
            at = p_[a_][1]
            ap_ = compose(p_[body], (p_[body][0], _anc_loc))[1] if (_anc_loc is not None and body in p_) else at
            r2 = [pos_[i] + mv3(rot_, _to_rust(ap_))[i] for i in range(3)]
            na = _from_rust(r2)
            # SPRINTEXACT3: orientation = the nearest rotation to the linear part of S M S^-1 at the gun (forward axis
            # body -> muzzle, and up), not Rust's raw rotation (which tilts the depth-stretched BO3 gun too far)

            def _lin(v):  # linear part of S rot S^-1 (S: depth x _pk along _pd)
                sd = sum(v[i] * _pd[i] for i in range(3))
                u = [v[i] + (1.0 / _pk - 1.0) * sd * _pd[i] for i in range(3)]
                u = mv3(rot_, u)
                sd = sum(u[i] * _pd[i] for i in range(3))
                return [u[i] + (_pk - 1.0) * sd * _pd[i] for i in range(3)]

            def _frame(fw, up):  # Gram-Schmidt: columns fw, side, up
                n = math.sqrt(sum(c * c for c in fw)) or 1.0
                x = [c / n for c in fw]
                d = sum(up[i] * x[i] for i in range(3))
                z = [up[i] - d * x[i] for i in range(3)]
                n = math.sqrt(sum(c * c for c in z)) or 1.0
                z = [c / n for c in z]
                y = [z[1] * x[2] - z[2] * x[1], z[2] * x[0] - z[0] * x[2], z[0] * x[1] - z[1] * x[0]]
                return [[x[i], y[i], z[i]] for i in range(3)]
            bt_ = p_[body][1] if body in p_ else [at[0] - 10.0, at[1], at[2]]
            fw0 = [at[i] - bt_[i] for i in range(3)]
            up0 = [0.0, 0.0, 1.0]
            F0, F1 = _frame(fw0, up0), _frame(_lin(fw0), _lin(up0))
            Rr = mm3(F1, tr3(F0))
            ra = mv3(Rr, ap_)
            D = (Rr, [na[i] - ra[i] for i in range(3)])
            return {k: (v if k in _SPRINT_KEEP else compose(D, v)) for k, v in p_.items()}

        def _low(p_, a):  # ViewmodelLower: rot *= Euler(lower) about the root (the camera)
            c_, s_ = math.cos(a), math.sin(a)
            E = [[c_, 0.0, s_], [0.0, 1.0, 0.0], [-s_, 0.0, c_]]  # BO3 +Y = left: nose down
            return _root_rigid(p_, E, [0.0, 0.0, 0.0])
        print(f"   SPRINTEXACT: lower {math.degrees(th_r):.1f} deg (Rust lowerScale x 25) about the eye "
              f"{[round(c, 2) for c in _pc]}, depth factor {_pk:.3f} along the projection axis")
        n_in = max(2, int(round(0.25 * sp_fps)))
        ks = [1.0 - math.exp(-20.0 * i / sp_fps) for i in range(n_in)]
        ks[-1] = 1.0
        vb_ = next((c for c in (cfg.get("prefab_tree") or {}).get("components", [])
                    if isinstance(c, dict) and "bobSpeedRun" in c), None) or cfg.get("vm_bob")
        if not vb_:
            write_anim(f"vm_{name}_sprint_in", [_low(sp_poses[i % len(sp_poses)], th * k) for i, k in enumerate(ks)], sp_fps)
            write_anim(f"vm_{name}_sprint_loop", [_low(p_, th) for p_ in sp_poses], sp_fps)
            write_anim(f"vm_{name}_sprint_out", [_low(sp_poses[i % len(sp_poses)], th * (1.0 - k)) for i, k in enumerate(ks)],
                       sp_fps)
        else:
            # RUNBOB: Rust's ViewmodelBob (client code) on the lowered idle, its filters simulated at 240 Hz
            spd_r, amt_r, lft_r = float(vb_["bobSpeedRun"]), float(vb_["bobAmountRun"]), float(vb_.get("leftOffsetRun") or 0.0)
            spd_w, amt_w = float(vb_.get("bobSpeedWalk") or 9.0), float(vb_.get("bobAmountWalk") or 0.005)
            ROT_A, ROT_B = 3.0, 4.0  # ViewmodelBob .ctor 0x38 / 0x3C (not serialized)
            kf_ = float(locals().get("proj_k") or 1.0) * float(cfg.get("depth_squash") or 1.0)
            pv_ = ("rs_" + cfg["vm_pivot"]) if cfg.get("vm_pivot") and ("rs_" + cfg["vm_pivot"]) in sp_poses[0] else body
            T_RUN = [spd_r, amt_r, lft_r, 1.25, 1.0]
            T_WALK = [spd_w, amt_w, 0.0, 1.0, 1.0]
            T_STILL = [spd_w, amt_w, 0.0, 1.0, 0.0]
            DT = 1.0 / 240.0

            def _bstep(st, tg):
                S, ph, P, A, B = st
                k5 = min(1.0, DT * 5)
                S = [S[i] + (tg[i] - S[i]) * k5 for i in range(5)]
                ph += DT * S[0]
                off = [4 * S[1] * math.sin(ph + 0.5) - S[2], S[1] * math.sin(2 * ph), 1.2 * S[1] * math.sin(2 * ph)]
                k3 = min(1.0, DT * 3)
                P = [P[i] + (off[i] - P[i]) * k3 for i in range(3)]
                k8 = min(1.0, DT * 8)
                A += (math.sin(ph + 0.5) * ROT_A * S[3] - A) * k8
                B += (math.sin(ph + 0.6) * ROT_B * S[3] - B) * k8
                return (S, ph, P, A, B)

            def _bparams(st):  # (offset right/up/forward m, yaw deg, roll deg) as applied
                S, ph, P, A, B = st
                return [S[4] * P[0], S[4] * P[1], S[4] * P[2], A * S[4], B * S[4]]

            def _brun(st, tg, times):  # simulate to each time (s), return params at each
                out_, t_ = [], 0.0
                for tt in times:
                    while t_ < tt - 1e-9:
                        st = _bstep(st, tg); t_ += DT
                    out_.append(_bparams(st))
                return out_, st

            def _bapply(p_, prm):  # Rust's offset + 2 RotateArounds on every part (BO3: x fwd, y left, z up)
                if not prm or max(abs(x) for x in prm) < 1e-12:
                    return p_
                # SPRINTEXACT2: Rust's ViewmodelBob in Rust camera space (offset, then RotateAround the 75% pivot point
                # about up, then about forward through the pivot), solved on the gun body and applied rigidly
                d_ = [prm[2] * INCH * _bm, -prm[0] * INCH * _bm, prm[1] * INCH * _bm]  # Rust m (fwd, right, up), BO3 axes
                q_ = _to_rust(p_[pv_][1]) if pv_ in p_ else [0.0, 0.0, 0.0]
                c1 = [d_[i] + 0.75 * (q_[i] - d_[i]) for i in range(3)]
                a_, b_ = math.radians(-prm[3]), math.radians(-prm[4])  # Unity left-handed -> BO3
                R1 = [[math.cos(a_), -math.sin(a_), 0.0], [math.sin(a_), math.cos(a_), 0.0], [0.0, 0.0, 1.0]]
                R2 = [[1.0, 0.0, 0.0], [0.0, math.cos(b_), -math.sin(b_)], [0.0, math.sin(b_), math.cos(b_)]]
                p1 = [c1[i] + mv3(R1, [d_[i] - c1[i] for i in range(3)])[i] for i in range(3)]
                p2 = [q_[i] + mv3(R2, [p1[i] - q_[i] for i in range(3)])[i] for i in range(3)]
                return _root_rigid(p_, mm3(R2, R1), p2)

            def _bmix(pa, pb, w):
                return [pa[i] + (pb[i] - pa[i]) * w for i in range(5)]
            rest0 = ([spd_w, amt_w, 0.0, 1.0, 0.0], 0.0, [0.0, 0.0, 0.0], 0.0, 0.0)
            _, steady = _brun(rest0, T_RUN, [20.0])  # sprint steady state
            idle_len_ = len(sp_poses) / sp_fps
            nb = min(range(max(1, int(idle_len_ * spd_r / (2 * math.pi)) - 1), int(idle_len_ * spd_r / (2 * math.pi)) + 3),
                     key=lambda n_: (abs(2 * math.pi * n_ / spd_r * 30 - round(2 * math.pi * n_ / spd_r * 30)), abs(2 * math.pi * n_ / spd_r - idle_len_)))
            nb = max(1, nb)
            L_ = 2 * math.pi * nb / spd_r
            NF = max(2, int(round(L_ * 30)))

            def _idle_at(u):  # the hip idle time-scaled to L (seamless: it loops)
                x_ = (u / L_) * len(sp_poses)
                i0 = int(x_) % len(sp_poses); i1 = (i0 + 1) % len(sp_poses); a_ = x_ - int(x_)
                if a_ < 1e-6:
                    return sp_poses[i0]
                return {k: blend(v, sp_poses[i1][k], a_) for k, v in sp_poses[i0].items()}
            loop_prm, _ = _brun(steady, T_RUN, [L_ * j / NF for j in range(NF + 1)])
            loop_prm[-1] = loop_prm[0]
            loop_poses = [_bapply(_low(_idle_at(L_ * j / NF), th), loop_prm[j]) for j in range(NF + 1)]
            write_anim(f"vm_{name}_sprint_loop", loop_poses, 30)
            # sprint_in: rest -> sprint at Rust's rates, phase arranged to land on the loop's phase; residual smoothstepped out
            n_in_ = len(ks)
            T_in = (n_in_ - 1) / sp_fps
            in_times = [T_in * i / (n_in_ - 1) for i in range(n_in_)]
            sim_prm, end_st = _brun(rest0, T_RUN, in_times)
            ph_end = end_st[1]
            # shift the starting phase so the clip ends on the loop's first phase (steady[1])
            rest_ph = (rest0[0], (steady[1] - ph_end) % (2 * math.pi), rest0[2], rest0[3], rest0[4])
            sim_prm, end_st = _brun(rest_ph, T_RUN, in_times)
            res_in = max(abs(sim_prm[-1][i] - loop_prm[0][i]) for i in range(5))
            in_poses = []
            for i, k in enumerate(ks):
                w_ = (i / (n_in_ - 1)) ** 2 * (3 - 2 * (i / (n_in_ - 1)))
                prm = _bmix(sim_prm[i], loop_prm[0], w_) if i < n_in_ - 1 else loop_prm[0]
                base_ = _low(sp_poses[i % len(sp_poses)], th * k) if i < n_in_ - 1 else _low(_idle_at(0.0), th)
                in_poses.append(_bapply(base_, prm))
            write_anim(f"vm_{name}_sprint_in", in_poses, sp_fps)
            # sprint_out: loop f0 -> still at Rust's rates, ending on the idle f0 (no bob, no lower)
            out_prm, _ = _brun(steady, T_STILL, in_times)
            res_out = max(abs(x) for x in out_prm[-1])
            out_poses = []
            for i, k in enumerate(ks):
                w_ = (i / (n_in_ - 1)) ** 2 * (3 - 2 * (i / (n_in_ - 1)))
                prm = _bmix(out_prm[i], [0.0] * 5, w_) if i else loop_prm[0]
                base_ = _low(sp_poses[i % len(sp_poses)], th * (1.0 - k)) if i else _low(_idle_at(0.0), th)
                out_poses.append(_bapply(base_, prm) if i < n_in_ - 1 else sp_poses[0])
            write_anim(f"vm_{name}_sprint_out", out_poses, sp_fps)
            amp = lambda j: max(abs(p_[j]) for p_ in loop_prm)  # noqa: E731
            print(f"   RUNBOB: sprint loop {L_:.3f} s ({nb} bob cycles, {NF} frames), side {amp(0) * INCH:.2f} in, "
                  f"up {amp(1) * INCH:.2f} in, yaw {amp(3):.2f} deg, roll {amp(4):.2f} deg (pivot {pv_}; in/out residual "
                  f"{res_in:.4f} / {res_out:.4f} smoothstepped out)")
            # walkAnim: additive 2-part (tag_view + tag_torso) like the stock vm_ap9_walk_f: its first torso + Rust's walk bob
            try:
                _sw = xbin.read_xanim(Path(cfg["ap9_idle"]).with_name("vm_ap9_walk_f.XANIM_BIN"))
                _swn = [q["name"] for q in _sw["parts"]]
                _t0 = pose_mat(_sw["frames"][0]["parts"][_swn.index("tag_torso")])
            except Exception:
                _t0 = None
            if _t0:
                _, wst = _brun(rest0, T_WALK, [20.0])
                LW = 2 * math.pi * max(1, round(1.2 * spd_w / (2 * math.pi))) / spd_w
                NW = max(2, int(round(LW * 30)))
                wprm, _ = _brun(wst, T_WALK, [LW * j / NW for j in range(NW + 1)])
                wprm[-1] = wprm[0]
                ident = ([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]], [0.0, 0.0, 0.0])
                wa = {"parts": [{"name": "tag_view"}, {"name": "tag_torso"}], "framerate": 30, "frames": [],
                      "notetracks": []}
                for j in range(NW + 1):
                    tp_ = _bapply({"tag_torso": _t0, "rs_pv": _t0}, wprm[j])["tag_torso"]
                    wa["frames"].append({"index": j, "parts": {0: pose_from(*ident), 1: pose_from(*tp_)}})
                xbin.write_xanim_bin(wa, out / f"vm_{name}_walk.xanim_bin", comment=f"bo3-rust vm_{name}_walk")
                report["anims"][f"vm_{name}_walk"] = {"frames": NW + 1, "fps": 30, "length": (NW + 1) / 30}
                print(f"   RUNBOB: walk additive {LW:.3f} s, side {max(abs(p_[0]) for p_ in wprm) * INCH:.2f} in, "
                      f"up {max(abs(p_[1]) for p_ in wprm) * INCH:.2f} in, yaw {max(abs(p_[3]) for p_ in wprm):.2f} deg")
            sprint_loop_len_ = len(loop_poses) / 30.0
        report["sprint_lower"] = {"deg": math.degrees(th), "rust_deg": math.degrees(th_r), "in_out": n_in / sp_fps}
        if locals().get("sprint_loop_len_"):  # RUNBOB
            report["sprint_lower"]["loop_len"] = sprint_loop_len_
        print(f"   sprint: Rust ViewmodelLower {math.degrees(th_r):.1f} deg down -> BO3 {math.degrees(th):.1f} deg "
              f"(least squares on the gun points Rust still shows), in/out {n_in / sp_fps:.2f} s")
    (out / f"{name}_rust_anims.json").write_text(json.dumps(report, indent=2))
    return report
