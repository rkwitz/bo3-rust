"""Hip "both cameras" check: Rust's own viewmodel at hip vs our built one, on screen, for every gun.

Rust side (no BO3 data): the raw Rust meshes (build/<gun>_skinned.json, the Blender dump of Rust's FBXs) skinned
with Rust's idle clip frame 0 on Rust's Avatars (linear blend, Avatar rest = bind), in Rust's viewmodel space:
  camera point = prefab root scale * (skeleton root position + skeleton root scale * animator point)
with the prefab root scaled as Rust runs it (x/y by vm_fov_scale's s = RemapClamped(fov, -28.67, 90, 0.9, 1.3),
z by mod/rust_projection.json rust_vm_root_z) and the skeleton root's own local position/scale from the prefab
(weapon_data viewmodel_rig camera_offset / depth_scale, the prefab tree's node scale), drawn by Rust's camera at
graphics.fov (vertical) on a 16:9 screen.

Our side: the built xmodel + vm_<gun>_idle frame 0 (installed mod, or --models DIR) drawn by BO3's hip viewmodel
camera (rust_projection.json bo3_hip_vm_hfov at 16:9; calibrated on Ryan's recordings to within 1%).

Compared per Rust bone (the centroid on screen of the vertices each bone drives most): pixel error at 1440 high,
the mean weighted by vertex count, split into near (closer than the gun's median depth) and far parts, and the
worst part. Also the size ratio (spread of the parts around their centroid, ours / Rust's).

    python tools/hip_truth_check.py [guns...] [--models DIR] [--fov 90]
"""
from __future__ import annotations

import argparse
import glob
import json
import math
import os
import sys
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))
import unity_anim as U  # noqa: E402
import xbin  # noqa: E402
from rust_viewmodel import blender_to_unity, pose_mat, compose, invert, mv3  # noqa: E402

H = 1440.0


def one(pat: str) -> str | None:
    g = sorted(glob.glob(pat + " @*.json")) or sorted(glob.glob(pat + ".json"))
    return g[0] if g else None


def bo3_world(sk, layers):
    """xanim frames (world poses per part) -> world poses of every skeleton bone (BO3 layering)."""
    names = [b["name"] for b in sk["bones"]]
    par = [b["parent"] for b in sk["bones"]]
    bindw = [pose_mat(b) for b in sk["bones"]]
    local = [compose(invert(bindw[p]), bindw[i]) if p >= 0 else bindw[i] for i, p in enumerate(par)]
    for a, fi in layers:
        fr = a["frames"][fi]["parts"]
        items = fr.items() if isinstance(fr, dict) else enumerate(fr)
        pw = {a["parts"][int(k)]["name"]: pose_mat(v) for k, v in items}
        for n, wp in pw.items():
            if n not in names:
                continue
            i = names.index(n); p = par[i]
            pn = names[p] if p >= 0 else None
            pa = pw[pn] if pn in pw else (bindw[p] if p >= 0 else None)
            local[i] = compose(invert(pa), wp) if pa else wp
    world = [None] * len(names)
    for i, p in enumerate(par):
        world[i] = compose(world[p], local[i]) if p >= 0 else local[i]
    return dict(zip(names, world))


def ours(models: Path, g: str, focal: float):
    d = models / g
    vm = xbin.read_xmodel(d / f"{g}_view.xmodel_bin"); sk = xbin.read_xmodel(d / f"{g}_skeleton.xmodel_bin")
    W = bo3_world(sk, [(xbin.read_xanim(d / f"vm_{g}_idle.xanim_bin"), 0)])
    bindw = [pose_mat(b) for b in vm["bones"]]
    names = [b["name"] for b in vm["bones"]]
    acc = {}
    for v in vm["verts"]:
        p = [0.0, 0.0, 0.0]
        for bi, w in v["weights"]:
            n = names[bi]
            m = compose(W[n], invert(bindw[bi])) if n in W else ([[1, 0, 0], [0, 1, 0], [0, 0, 1]], [0, 0, 0])
            q = mv3(m[0], v["offset"])
            p = [p[j] + w * (q[j] + m[1][j]) for j in range(3)]
        if p[0] < 0.5:
            continue
        dom = names[max(v["weights"], key=lambda x: x[1])[0]]
        if not dom.startswith("rs_"):
            continue
        a = acc.setdefault(dom[3:], [])
        a.append((focal * -p[1] / p[0], focal * -p[2] / p[0], p[0], -p[1], -p[2]))  # px, depth, right/down
    return acc


def rust(g: str, fov: float, root_z: float):
    w = json.loads((REPO / "mod" / "weapons" / f"{g}.json").read_text())
    ra = w["rust_anims"]; ref = REPO / "reference" / "rust" / w["rust_weapon"]
    dump = json.loads((REPO / "build" / f"{g}_skinned.json").read_text())
    if ra.get("gun_fbx"):  # MESHSPACE: the gun's raw skinned vertices in Rust's mesh space, as rust_viewmodel uses them
        import rust_viewmodel
        rust_viewmodel._meshspace(dump, str(ref / ra["gun_fbx"]))
    rig = json.loads((ref / "weapon_data.json").read_text()).get("viewmodel_rig") or {}
    cam = np.array(ra["camera_offset"] if isinstance(ra.get("camera_offset"), list) else rig["camera_offset"], float)
    ds = [float(z) for z in (rig.get("depth_scale") or [1.0, 1.0])]
    # the skeleton root's own scale: the prefab tree node (x/y) and depth_scale[1] (z)
    import attachments  # the Rust prefab trees (reference/rust/_mods/weapons.json)
    wj = attachments.load().get("_weapons_json") or {}
    tree = ((wj.get(w["rust_weapon"]) or {}).get("viewmodel")) or {}
    sr = (rig.get("chain") or [None, None])[-2]
    node = next((c for c in (tree.get("children") or []) if c.get("name") == sr), None)
    ns = [float(x) for x in ((node or {}).get("scale") or [1, 1, ds[1] if len(ds) > 1 else 1.0])]
    s_skel = np.array([ns[0], ns[1], ds[1] if len(ds) > 1 else 1.0])
    # SKELROT28: the skeleton root's own prefab rotation (Unity point = root * (offset + R_skel * S_skel * u))
    q = rig.get("skel_rotation") or {"x": 0.0, "y": 0.0, "z": 0.0, "w": 1.0}
    qx, qy, qz, qw = (float(q[k]) for k in ("x", "y", "z", "w"))
    R_skel = np.array([[1 - 2 * (qy * qy + qz * qz), 2 * (qx * qy - qz * qw), 2 * (qx * qz + qy * qw)],
                       [2 * (qx * qy + qz * qw), 1 - 2 * (qx * qx + qz * qz), 2 * (qy * qz - qx * qw)],
                       [2 * (qx * qz - qy * qw), 2 * (qy * qz + qx * qw), 1 - 2 * (qx * qx + qy * qy)]])
    s = 0.9 + 0.4 * min(1.0, max(0.0, (fov + 28.66886) / 118.66886))  # vm_fov_scale
    s_root = np.array([s, s, root_z])
    f = (H / 2) / math.tan(math.radians(fov) / 2)
    clip = next((a["clip"] for a in ra["anims"] if a.get("name") == "idle" and a.get("clip")), "idle")
    cp = one(str(ref / ra.get("clips_dir", "anims") / clip)) or one(str(ref / clip))
    cl = U.load_clip(cp)
    acc = {}
    for fi, avk in ((0, "hands_avatar"), (1, "gun_avatar")):
        av = U.load_avatar(one(str(ref / ra[avk])))
        frames, _ = U.sample(cl, av)
        # only bones the idle clip drives: the rest are placed by Rust code/physics (HMLMG belt), not the clip
        driven = {n.split("/")[-1] for n in U.clip_names(cl, av).values()}
        Wm = {p.split("/")[-1]: np.array(m) for p, m in U.world_matrices(frames[0]).items() if p}
        Rm = {p.split("/")[-1]: np.array(m) for p, m in U.world_matrices(U.default_pose(av)).items() if p}
        # Unity skins with the FBX bindposes (the dump's armature bind, mapped to animator space as rust_viewmodel's
        # bind_xform does), not the Avatar rest: parts with a stale bind (HMLMG belt) land where Rust draws them
        CL = np.array([[-1.0, 0, 0], [0, 0, 1.0], [0, -1.0, 0]]); K0 = np.array([[1.0, 0, 0], [0, 0, 1.0], [0, -1.0, 0]])
        bones = dump["files"][fi]["armatures"][0]["bones"] if dump["files"][fi].get("armatures") else {}
        def bind(b):
            if b not in bones:
                return Rm[b]
            bm = np.array([[bones[b]["matrix"][i][j] for j in range(3)] for i in range(3)])
            r = CL @ bm @ CL.T
            r = r / np.linalg.norm(r, axis=0, keepdims=True)
            r = r @ K0
            m = np.eye(4); m[:3, :3] = r
            m[:3, 3] = blender_to_unity([bones[b]["matrix"][0][3], bones[b]["matrix"][1][3], bones[b]["matrix"][2][3]])
            return m
        Kb = {b: Wm[b] @ np.linalg.inv(bind(b)) for b in Wm if b in Rm}
        Kr = {b: Wm[b] @ np.linalg.inv(Rm[b]) for b in Wm if b in Rm}
        # Which bind the mesh was authored at, per (mesh, dominant bone), as rust_viewmodel decides it (the dump's
        # FBX bind is stale for some bones): the FBX bind when the part's vertices sit nearer it than the Avatar
        # rest and the two are at least 1 in apart, else the rest (BINDSHIFT26: sub-inch offsets voted per model)
        use_bind, small, votes, groups = set(), [], [], {}
        for me in dump["files"][fi]["meshes"]:
            acc_ = {}
            for v in me["verts"]:
                if v["w"]:
                    acc_.setdefault(max(v["w"], key=lambda x: x[1])[0], []).append(blender_to_unity(v["p"]))
            for b, pts in acc_.items():
                if b not in Rm or b not in bones:
                    continue
                c_ = np.mean(pts, axis=0); fb = bind(b)[:3, 3]; rr = Rm[b][:3, 3]
                db, dr, dl = np.linalg.norm(c_ - fb), np.linalg.norm(c_ - rr), np.linalg.norm(fb - rr)
                if dl < 1e-4:
                    continue
                if dl < 0.0254:
                    small.append((me["name"], b))
                    if min(db, dr) < dl:
                        votes.append(db < dr)
                else:  # BINDSHIFT27: one mesh's parts with the same offset decide together (vertex-weighted)
                    key = (me["name"], tuple(np.round(fb - rr, 3)))
                    g_ = groups.setdefault(key, [0, 0, []])
                    g_[0 if db < dr else 1] += len(pts)
                    g_[2].append((me["name"], b))
        for yes, no, members in groups.values():
            if yes > no:
                use_bind.update(members)
        if votes and sum(votes) * 2 > len(votes):
            use_bind.update(small)
        for me in dump["files"][fi]["meshes"]:
            # a rigid prefab mesh on one bone (HMLMG belt bullets) has its vertices in that bone's local space, not
            # in bind space: all weight on one bone and its centroid nearer the origin than that bone's rest
            bset = {max(v["w"], key=lambda x: x[1])[0] for v in me["verts"] if v["w"]}
            local = None
            if len(bset) == 1:
                b1 = next(iter(bset))
                cc = np.mean([blender_to_unity(v["p"]) for v in me["verts"]], axis=0)
                if b1 in Rm and np.linalg.norm(cc) < np.linalg.norm(cc - Rm[b1][:3, 3]) and np.linalg.norm(Rm[b1][:3, 3]) > 0.02                         and "root" not in b1.lower() and b1 != ra.get("gun_body_bone"):  # the gun's own body is skinned
                    local = b1
            for v in me["verts"]:
                if not v["w"]:
                    continue
                u = np.r_[blender_to_unity(v["p"]), 1.0]
                if local is not None and local in Wm:
                    c = s_root * (cam + R_skel @ (s_skel * (Wm[local] @ u)[:3]))
                    if c[2] >= 0.01:
                        acc.setdefault(local, []).append((f * c[0] / c[2], -f * c[1] / c[2], c[2] * 39.37,
                                                          c[0] * 39.37, -c[1] * 39.37))
                    continue
                p = np.zeros(3); tw = 0.0
                dom_ = max(v["w"], key=lambda x: x[1])[0]
                K = Kb if (me["name"], dom_) in use_bind else Kr
                for b, wt in v["w"]:
                    if b in K:
                        p += wt * (K[b] @ u)[:3]; tw += wt
                if tw <= 0:
                    continue
                c = s_root * (cam + R_skel @ (s_skel * (p / tw)))
                if c[2] < 0.01:
                    continue
                dom = max(v["w"], key=lambda x: x[1])[0]
                if driven and dom not in driven:
                    continue
                acc.setdefault(dom, []).append((f * c[0] / c[2], -f * c[1] / c[2], c[2] * 39.37,
                                                c[0] * 39.37, -c[1] * 39.37))
    return acc


def compare(g, models, focal, fov, root_z):
    R, O = rust(g, fov, root_z), ours(models, g, focal)
    f_rust = (H / 2) / math.tan(math.radians(fov) / 2)
    parts = []
    for b in sorted(set(R) & set(O)):
        r = np.array(R[b]); o = np.array(O[b])
        if len(r) < 8 or len(o) < 8:
            continue
        # same part on both sides: our model adds prefab meshes (sights, rigid parts) and drops slivers, so a bone
        # whose vertex count differs by more than 15% isn't the same set of vertices
        if abs(len(o) - len(r)) > 0.15 * len(r):
            continue
        # CHECK2: the screen point of the part's mean 3D position (stable for parts reaching toward the camera,
        # whose per-vertex projections blow up), each through its own camera; parts nearer than Rust's near plane
        # (0.05 m) aren't drawn by Rust and are skipped
        if np.median(r[:, 2]) < 0.05 * 39.37 * 1.0:
            continue
        def proj(a_, f_):
            m_ = a_.mean(0)
            return np.array([f_ * m_[3] / m_[2], f_ * m_[4] / m_[2]])
        parts.append((b, len(r), proj(r, f_rust), proj(o, focal), np.median(r[:, 2])))
    if not parts:
        return None
    n = np.array([p[1] for p in parts], float)
    rc = np.array([p[2] for p in parts]); oc = np.array([p[3] for p in parts]); dep = np.array([p[4] for p in parts])
    err = np.linalg.norm(oc - rc, axis=1)
    on = np.all(np.abs(rc) < [1400, 760], axis=1) | np.all(np.abs(oc) < [1400, 760], axis=1)  # on (or near) screen
    if on.sum() >= 2:
        n, rc, oc, dep, err, parts = n[on], rc[on], oc[on], dep[on], err[on], [p for p, k in zip(parts, on) if k]
    med = np.median(dep)
    near, far = dep <= med, dep > med
    cr, co = (rc * n[:, None]).sum(0) / n.sum(), (oc * n[:, None]).sum(0) / n.sum()
    size = (np.linalg.norm(oc - co, axis=1) * n).sum() / max(1e-6, (np.linalg.norm(rc - cr, axis=1) * n).sum())
    worst = int(np.argmax(err))
    return {"gun": g, "mean": float((err * n).sum() / n.sum()),
            "near": float((err[near] * n[near]).sum() / max(1, n[near].sum())),
            "far": float((err[far] * n[far]).sum() / max(1, n[far].sum())) if far.any() else 0.0,
            "shift": (co - cr).tolist(), "size": float(size),
            "worst": (parts[worst][0], float(err[worst]), float(dep[worst])), "parts": len(parts)}


def main() -> int:
    pj = json.loads((REPO / "mod" / "rust_projection.json").read_text())
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("guns", nargs="*")
    ap.add_argument("--models", type=Path, default=None, help="model_export dir (default: the installed mod)")
    ap.add_argument("--fov", type=float, default=float(pj.get("rust_fov", 90.0)))
    ap.add_argument("--json", type=Path, default=None)
    a = ap.parse_args()
    if a.models is None:
        import doctor
        env = doctor.load_env()
        bo3 = doctor.find_game(env, "BO3_DIR", "Call of Duty Black Ops III", "BlackOps3.exe")
        a.models = Path(bo3) / "mods" / (env.get("MOD_NAME") or "bo3_rust") / "model_export"
    asp = float(pj.get("aspect", 16 / 9))
    focal = (H / 2) / math.tan(math.atan(math.tan(math.radians(float(pj["bo3_hip_vm_hfov"])) / 2) / asp))
    root_z = float(pj.get("rust_vm_root_z", 0.7))
    guns = a.guns or sorted(Path(p).stem for p in glob.glob(str(REPO / "mod" / "weapons" / "rust_*.json"))
                            if (REPO / "build" / f"{Path(p).stem}_skinned.json").exists())
    rows = []
    print(f"BO3 hip focal {focal:.0f} px, Rust fov {a.fov:g} (vm_fov_scale), root z {root_z:g}; px at 1440 high")
    print(f"{'gun':15s} {'mean':>6s} {'near':>6s} {'far':>6s} {'shift x,y':>13s} {'size':>6s}  worst part")
    for g in guns:
        try:
            r = compare(g, a.models, focal, a.fov, root_z)
        except Exception as e:  # noqa: BLE001
            print(f"{g:15s} skipped: {e}")
            continue
        if not r:
            print(f"{g:15s} no common parts"); continue
        rows.append(r)
        print(f"{g:15s} {r['mean']:6.0f} {r['near']:6.0f} {r['far']:6.0f} {r['shift'][0]:+6.0f},{r['shift'][1]:+6.0f} "
              f"{r['size']:6.3f}  {r['worst'][0]} {r['worst'][1]:.0f} px at {r['worst'][2]:.0f} in")
    if a.json:
        a.json.write_text(json.dumps(rows, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
