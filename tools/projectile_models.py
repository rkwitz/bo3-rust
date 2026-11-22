"""Rust projectile meshes (reference/rust/_projectiles, OBJ from extract_rust.py --projectiles) -> static BO3
xmodels for the arrows/nails _bo3_rust_projectile.gsc flies.

The script points the model along its velocity (VectorToAngles), so the mesh is turned to lie along BO3 +X with its
tip (the narrower end) forward, origin kept where Rust has it. One bone (tag_origin), one material, Rust scale.
"""
from __future__ import annotations

from pathlib import Path

import xbin

INCH = 1.0 / 0.0254


def _read_obj(path: Path):
    V, VT, VN, F = [], [], [], []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        p = line.split()
        if not p:
            continue
        if p[0] == "v":
            V.append([float(x) for x in p[1:4]])
        elif p[0] == "vt":
            VT.append([float(x) for x in p[1:3]])
        elif p[0] == "vn":
            VN.append([float(x) for x in p[1:4]])
        elif p[0] == "f":
            idx = []
            for c in p[1:]:
                a = (c.split("/") + ["", ""])[:3]
                idx.append(tuple(int(x) - 1 if x else -1 for x in a))
            for k in range(1, len(idx) - 1):  # fan-triangulate
                F.append([idx[0], idx[k], idx[k + 1]])
    return V, VT, VN, F


def _sub(a, b): return [a[i] - b[i] for i in range(3)]
def _dot(a, b): return sum(a[i] * b[i] for i in range(3))
def _cross(a, b): return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def obj_to_xmodel(obj: Path, out: Path, material: str, scale: float = 1.0) -> dict:
    """scale: Rust draws some projectiles bigger than their mesh (prefab transform), e.g. the nail 3.389x."""
    V, VT, VN, F = _read_obj(obj)
    if not V or not F:
        raise SystemExit(f"{obj}: no geometry")
    ext = [max(v[i] for v in V) - min(v[i] for v in V) for i in range(3)]
    a = ext.index(max(ext))
    lo, hi = min(v[a] for v in V), max(v[a] for v in V)
    band = 0.1 * (hi - lo)
    o = [i for i in range(3) if i != a]

    def spread(sel):
        pts = [v for v in V if sel(v[a])]
        return max(max(p[i] for p in pts) - min(p[i] for p in pts) for i in o) if pts else 0.0
    s = 1.0 if spread(lambda t: t > hi - band) <= spread(lambda t: t < lo + band) else -1.0  # tip = narrower end
    # proper rotation: BO3 X = s*e_a, Y = e_b, Z = X x Y
    ex = [0.0, 0.0, 0.0]; ex[a] = s
    ey = [0.0, 0.0, 0.0]; ey[o[0]] = 1.0
    ez = _cross(ex, ey)
    to = lambda v: [_dot(v, ex), _dot(v, ey), _dot(v, ez)]
    P = [[c * INCH * scale for c in to(v)] for v in V]
    N = [to(n) for n in VN]
    model = {"bones": [{"name": "tag_origin", "parent": -1, "offset": (0.0, 0.0, 0.0),
                        "x": (1.0, 0.0, 0.0), "y": (0.0, 1.0, 0.0), "z": (0.0, 0.0, 1.0)}],
             "verts": [{"offset": tuple(p), "weights": [(0, 1.0)]} for p in P],
             "faces": [], "objects": [{"name": obj.stem.split(" @")[0]}], "materials": [{"name": material}]}
    for tri in F:
        n_avg = [0.0, 0.0, 0.0]
        for _, _, ni in tri:
            if 0 <= ni < len(N):
                n_avg = [n_avg[i] + N[ni][i] for i in range(3)]
        g = _cross(_sub(P[tri[1][0]], P[tri[0][0]]), _sub(P[tri[2][0]], P[tri[0][0]]))
        if _dot(g, g) < 1e-8:  # degenerate triangle: the linker drops it and exits 2000 ("DROPPED VERTS")
            continue
        if _dot(g, n_avg) > 0:  # CoD winds clockwise: geometric normal must face away from the vertex normals
            tri = [tri[0], tri[2], tri[1]]
        cs = []
        for vi, ti, ni in tri:
            uv = VT[ti] if 0 <= ti < len(VT) else (0.0, 0.0)
            n = N[ni] if 0 <= ni < len(N) else [1.0, 0.0, 0.0]
            cs.append({"vert": vi, "normal": tuple(n), "color": (255, 255, 255, 255), "uv": [(uv[0], 1.0 - uv[1])]})
        model["faces"].append({"object": 0, "material": 0, "corners": cs})
    # keep only verts some triangle uses (unused ones also count as dropped verts in the linker)
    used = sorted({c["vert"] for f in model["faces"] for c in f["corners"]})
    remap = {o: i for i, o in enumerate(used)}
    model["verts"] = [model["verts"][o] for o in used]
    for f in model["faces"]:
        for c in f["corners"]:
            c["vert"] = remap[c["vert"]]
    P = [P[o] for o in used]
    out.parent.mkdir(parents=True, exist_ok=True)
    xbin.write_xmodel_bin(model, out, comment=f"bo3-rust projectile mesh from {obj.name}")
    length = (hi - lo) * INCH
    print(f"   {out.name}: {len(P)} verts, {len(model['faces'])} tris, {length:.1f} in long, tip {'+' if s > 0 else '-'}{'xyz'[a]}")
    return model
