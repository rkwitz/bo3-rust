"""Rust weapon mod meshes -> BO3 attachment xmodels, mounted where Rust mounts them on each gun's viewmodel.

build.py calls, per gun (after the Rust viewmodel is built, before the attachmentunique entries):
    attachment_models.build(cfg, w, stage, mod_name, xdir, mgdt, clone, gdt_path) -> {mod id: au fields}
and once at the end:
    attachment_models.write_gdt(stage, gdt_text)      -> source_data/rust_attachments.gdt (models, images, materials)

Inputs (python tools/extract_rust_mods.py):
    reference/rust/_mods/mods.json      the mods' prefab trees: <mod>.vm.attachment.prefab (which meshes, where) and
                                        <mod>.entity.prefab (ProjectileWeaponMod.targetBone = the gun bone it mounts on)
    reference/rust/_mods/weapons.json   each gun's viewmodel tree with its mount transforms (scope.attachment, ...)
    reference/rust/_mods/meshes/<mod>/<mesh> @<pathid>.obj, textures/<mod>/<prefix>_{bc,nrm,sg|mg,ao} @<id>.png

Spaces. AssetStudio writes OBJ in a right-handed copy of Unity's space (x negated, faces reversed). A mesh vertex
goes through the mod prefab's child transforms (the prefab root is only where the mod sat in Rust's asset scene and
is ignored), then the gun's mount transform and any nodes between the mount and the nearest gun bone, giving a
point in that bone's Unity frame. tools/rust_viewmodel.py turns a Unity bone frame R into BO3 as M R M^T, so the
same point in the BO3 bone (rs_<bone>) frame is M p in inches, with M: Unity (x, y, z) -> BO3 (z, -x, y). The
xmodel is that bone-local mesh on one bone (tag_origin); the attachmentunique puts it on tag rs_<bone> with no
offset, so it follows the gun through every Rust animation.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
MODS = REPO / "reference" / "rust" / "_mods"
INCH = 39.37

ENTRIES: dict[str, tuple[str, str, dict]] = {}  # GDT entries for source_data/rust_attachments.gdt, by name
REPORT: list[str] = []


# ---------------------------------------------------------------- small affine maths (Unity space, 3x4 as (R, t))
def _quat(q):
    x, y, z, w = q
    return [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]


def _mm(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)] for i in range(3)]


def _mv(a, v):
    return [sum(a[i][k] * v[k] for k in range(3)) for i in range(3)]


def _tr(a):
    return [[a[j][i] for j in range(3)] for i in range(3)]


def _inv3(a):
    (a0, a1, a2), (b0, b1, b2), (c0, c1, c2) = a
    det = a0 * (b1 * c2 - b2 * c1) - a1 * (b0 * c2 - b2 * c0) + a2 * (b0 * c1 - b1 * c0)
    if abs(det) < 1e-12:
        return [[1.0, 0, 0], [0, 1.0, 0], [0, 0, 1.0]]
    return [[(b1 * c2 - b2 * c1) / det, (a2 * c1 - a1 * c2) / det, (a1 * b2 - a2 * b1) / det],
            [(b2 * c0 - b0 * c2) / det, (a0 * c2 - a2 * c0) / det, (a2 * b0 - a0 * b2) / det],
            [(b0 * c1 - b1 * c0) / det, (a1 * c0 - a0 * c1) / det, (a0 * b1 - a1 * b0) / det]]


def _trs(node, scale=True):
    r = _quat(node.get("rot", [0, 0, 0, 1]))
    s = node.get("scale", [1, 1, 1]) if scale else [1, 1, 1]
    return [[r[i][j] * s[j] for j in range(3)] for i in range(3)], list(node.get("pos", [0, 0, 0]))


def _compose(a, b):
    ra, ta = a
    rb, tb = b
    tv = _mv(ra, tb)
    return _mm(ra, rb), [ta[i] + tv[i] for i in range(3)]


IDENT = ([[1.0, 0, 0], [0, 1.0, 0], [0, 0, 1.0]], [0.0, 0.0, 0.0])


def _u2b(v):
    """Unity vector -> BO3 axes (no unit change)."""
    return [v[2], -v[0], v[1]]


# ---------------------------------------------------------------- prefab trees
def _paths(node, want, path=()):
    """Every root->node path whose last node's name is in want."""
    path = path + (node,)
    if node.get("name") in want:
        yield path
    for c in node.get("children", []):
        yield from _paths(c, want, path)


def _mesh_ref(node):
    for c in node.get("components", []):
        if isinstance(c, dict) and "m_Mesh" in c:
            return str(c["m_Mesh"]["m_PathID"])
    return None


def _materials(node):
    for c in node.get("components", []):
        if isinstance(c, dict) and "m_Materials" in c:
            return [str(m["m_PathID"]) for m in c["m_Materials"]]
    return []


def _target_bone(mods_json, spec):
    """ProjectileWeaponMod.targetBone of the mod's entity prefab (e.g. "scope.attachment", "barrel")."""
    node = mods_json.get(spec["entity"])
    stack = [node] if node else []
    while stack:
        n = stack.pop()
        for c in n.get("components", []):
            if isinstance(c, dict) and c.get("targetBone"):
                return c["targetBone"]
        stack += n.get("children", [])
    return None


def _mount(vm_tree, names, bones):
    """(mount name, bone name, bone-local Unity transform of the mount) for the first mount name the gun has,
    measured from the nearest ancestor that is a bone of our BO3 model (rs_<name>)."""
    for mname in names:
        for path in _paths(vm_tree, {mname}):
            for i in range(len(path) - 2, -1, -1):
                if "rs_" + path[i]["name"].lower() in bones:
                    x = IDENT
                    for n in path[i + 1:]:
                        x = _compose(x, _trs(n))
                    return mname, bones["rs_" + path[i]["name"].lower()], x
    return None


# ---------------------------------------------------------------- OBJ (AssetStudio export)
def _read_obj(path: Path):
    v, vt, vn, faces = [], [], [], []
    sub, groups = 0, {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("v "):
            v.append([float(x) for x in line.split()[1:4]])
        elif line.startswith("vt "):
            vt.append([float(x) for x in line.split()[1:3]])
        elif line.startswith("vn "):
            vn.append([float(x) for x in line.split()[1:4]])
        elif line.startswith("g ") or line.startswith("usemtl "):
            key = line.split(None, 1)[1].strip() if len(line.split()) > 1 else ""
            sub = groups.setdefault(key, len(groups))
        elif line.startswith("f "):
            cs = []
            for tok in line.split()[1:]:
                p = (tok.split("/") + ["", ""])[:3]
                cs.append(tuple(int(x) - 1 if x else None for x in p))
            for k in range(1, len(cs) - 1):  # fan (AssetStudio writes triangles already)
                faces.append((sub, [cs[0], cs[k], cs[k + 1]]))
    return v, vt, vn, faces


# ---------------------------------------------------------------- textures
def _textures(spec, mid, stage: Path, tuning: dict) -> dict[str, Path]:
    """Rust PNGs -> BO3 TIFs (c, n, s, g, o). Rust metal/gloss (_mg) maps become spec colour + gloss."""
    from PIL import Image, ImageChops
    folder, prefix = spec["tex"].split("/", 1)
    d = MODS / "textures" / folder
    def find(suffix):
        hits = sorted(d.glob(f"{prefix}_{suffix} @*.png"))
        return hits[0] if hits else None
    out = stage / "images" / "_rustatt" / mid
    out.mkdir(parents=True, exist_ok=True)
    gain = float(tuning.get("albedo_gain_linear", 1.0))
    ggam = float(tuning.get("gloss_gamma", 1.0))
    lut_c = [min(255, round(255 * min(1.0, ((i / 255) ** 2.2) * gain) ** (1 / 2.2))) for i in range(256)]
    lut_g = [round(255 * (i / 255) ** ggam) for i in range(256)]
    maps = {}
    def save(img, letter):
        p = out / f"rustatt_{mid}_{letter}.tif"
        img.save(p, compression="tiff_lzw")
        maps[letter] = p
    bc = find("bc")
    if not bc:
        return {}
    raw = Image.open(bc).convert("RGB")
    save(raw.point(lut_c * 3), "c")
    nrm, sg, mg, ao = find("nrm"), find("sg"), find("mg"), find("ao")
    if nrm:
        save(Image.open(nrm).convert("RGB"), "n")
    if sg:
        im = Image.open(sg).convert("RGBA")
        save(im.convert("RGB"), "s")
        save(im.getchannel("A").point(lut_g), "g")
    elif mg:
        im = Image.open(mg).convert("RGBA").resize(raw.size)
        metal = im.getchannel("R")
        dielectric = Image.new("RGB", raw.size, (10, 10, 10))  # 0.04 linear ~ sRGB 10
        save(Image.composite(raw, dielectric, metal), "s")
        save(im.getchannel("A").point(lut_g), "g")
    if ao:
        save(Image.open(ao).convert("RGB").getchannel("R"), "o")
    return maps


def _material_entries(mid, spec, stage, mod_name, mgdt, base, clone, gdt_path, tuning, fallback) -> str:
    name = f"mtl_rustatt_{mid}"
    if name in ENTRIES:
        return name
    maps = _textures(spec, mid, stage, tuning)
    if not maps:
        REPORT.append(f"   {mid}: no {spec['tex']}_bc texture found; using the gun's {fallback}")
        return fallback
    map_field = {"c": "colorMap", "n": "normalMap", "g": "cosinePowerMap", "s": "specColorMap", "o": "occMap"}
    over = {f: "" for f in map_field.values()}
    for letter, path in maps.items():
        img = f"i_rustatt_{mid}_{letter}"
        rel = str(Path(path).relative_to(stage)).replace("/", "\\")
        ENTRIES[img] = (img, "image.gdf", clone(mgdt, base["image_entries"][letter],
                                                 {"baseImage": gdt_path(f"mods\\{mod_name}\\{rel}"),
                                                  "mipBase": "1"}, "image"))  # stock AP9 entries carry 1/4 (quarter res)
        over[map_field[letter]] = img
    ENTRIES[name] = (name, "material.gdf", clone(mgdt, base["material_entry"], over, "material"))
    return name


# ---------------------------------------------------------------- one model
def _sliver(p, uv):
    a = [p[1][i] - p[0][i] for i in range(3)]
    b = [p[2][i] - p[0][i] for i in range(3)]
    x = (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
    area = 0.5 * math.sqrt(sum(c * c for c in x))
    longest = max(sum((p[(i + 1) % 3][j] - p[i][j]) ** 2 for j in range(3)) for i in range(3))
    if area < 1e-4 or (longest > 0 and 2 * area / longest < 1e-3):
        return True
    au = abs((uv[1][0] - uv[0][0]) * (uv[2][1] - uv[0][1]) - (uv[2][0] - uv[0][0]) * (uv[1][1] - uv[0][1]))
    return au <= 1e-10 and area < 0.5


def optic_aims(cfg: dict, w: dict) -> dict:
    """{mod id: [{"bone", "pos", "target", "mount"}, ...]} for the gun's sight/scope mods: the mod's own IronSights
    aim point (the "ironsight" child of its vm.attachment prefab) and its "target" child, in the frame of each Rust
    node above the mount, nearest first (rust_viewmodel takes the first one its Avatar animates). Unity metres in the
    parent frame, like weapon_data's viewmodel_rig.aim_point. The mount chain is the one the mod's mesh uses."""
    import attachments
    mods_json = cfg.get("_mods_json") or {}
    vm_tree = ((cfg.get("_weapons_json") or {}).get(w.get("rust_weapon")) or {}).get("viewmodel")
    out = {}
    if not (mods_json and vm_tree):
        return out
    for mid in attachments.gun_allowed(cfg, w):
        m = cfg["mods"][mid]
        spec = m.get("vm")
        if not spec or m.get("slot") != "scope":
            continue
        prefab = mods_json.get(spec["prefab"]) or {}
        sight = next((c for c in prefab.get("children", []) if c.get("name") == "ironsight"), None)
        tnode = next((c for c in (sight or {}).get("children", []) if c.get("name") == "target"), None)
        if not (sight and tnode):
            print(f"   {mid}: no ironsight/target in {spec['prefab']}; keeps the gun's iron-sight ADS")
            continue
        target = _target_bone(mods_json, spec)
        names = list(spec.get("mounts", [])) + ([target] if target else []) + list(spec.get("fallback_mounts", []))
        path = next((p for n in names for p in _paths(vm_tree, {n})), None)
        if not path:
            continue
        x_sight = _trs(sight)
        x_tgt = _compose(x_sight, _trs(tnode))
        cands = []
        for i in range(len(path) - 2, -1, -1):
            x = IDENT
            for n in path[i + 1:]:
                x = _compose(x, _trs(n))
            cands.append({"bone": path[i]["name"], "pos": _compose(x, x_sight)[1], "target": _compose(x, x_tgt)[1],
                          "mount": path[-1]["name"]})
        out[mid] = cands
    return out


def _sight_line(prefab):
    """(ironsight, target) prefab-local transforms of a sight/scope mod, None for other mods."""
    sight = next((c for c in prefab.get("children", []) if c.get("name") == "ironsight"), None)
    tnode = next((c for c in (sight or {}).get("children", []) if c.get("name") == "target"), None)
    return (_trs(sight), _compose(_trs(sight), _trs(tnode))) if sight and tnode else None


def _line_angle(bone_pose, mount_x, sl):
    """Degrees between the mod's sight line, carried by this BO3 bone's bind frame, and the view axis (+X)."""
    rb = [[bone_pose["x"][i], bone_pose["y"][i], bone_pose["z"][i]] for i in range(3)]
    a = _compose(mount_x, sl[0])[1]
    t = _compose(mount_x, sl[1])[1]
    d = _mv(rb, _u2b([t[i] - a[i] for i in range(3)]))
    n = math.sqrt(sum(c * c for c in d)) or 1.0
    return math.degrees(math.acos(max(-1.0, min(1.0, d[0] / n))))


def _mount_by_sight(vm_tree, mname, bones, sl, limit=30.0):
    """Like _mount, but the first BO3-bone ancestor (nearest first) whose bind frame puts the sight line within
    limit deg of the view axis: the same test rust_viewmodel uses for the ADS aim. None if none passes."""
    for path in _paths(vm_tree, {mname}):
        for i in range(len(path) - 2, -1, -1):
            key = "rs_" + path[i]["name"].lower()
            if key in bones:
                x = IDENT
                for n in path[i + 1:]:
                    x = _compose(x, _trs(n))
                if _line_angle(bones[key], x, sl) <= limit:
                    return mname, bones[key], x
        break
    return None


def _mesh_nodes(prefab, spec):
    """[(node, prefab-local transform without the root, material list)] for the mesh children spec names."""
    out = []
    def visit(n, x, top):
        if not top:
            x = _compose(x, _trs(n))
        if not top and n.get("name", "").strip() in spec["meshes"] and _mesh_ref(n):
            out.append((n, x, _materials(n)))
        for c in n.get("children", []):
            visit(c, x, False)
    visit(prefab, IDENT, True)
    return out


def _node_xform(prefab, name):
    """Prefab-local transform (without the root) of the first node called name, or None."""
    hit = []
    def visit(n, x, top):
        if hit:
            return
        if not top:
            x = _compose(x, _trs(n))
            if n.get("name", "").strip() == name:
                hit.append(x)
                return
        for c in n.get("children", []):
            visit(c, x, False)
    visit(prefab, IDENT, True)
    return hit[0] if hit else None


# BO3 fires an attachment's laser (laserType) from tag_laser1 towards the far side of tag_laser2: stock AP9 has them
# 0.37 in apart along the barrel (wpn_t7_smg_ap9_view). Our Rust viewmodels have neither, so the beam left from a
# fallback tag and pointed sideways on the Bolt (Ryan, 2026-11-13). The laser mod's own model carries them instead,
# at Rust's beam origin (the lasersight prefab's effectBone = LaserLight mountBone), pointing along the barrel.
LASER_NODE = {"lasersight": "effectBone"}
# Rust draws a sight's dot/reticle as its own quad on the sight's window: GeoReticle (Unity's built-in 1 x 1 Quad).
# The simple sight's GeoReticle is window-sized (3.0 cm, xhair_highvis). The holosight's is a 4 mm quad for Rust's
# distance-scaled reticle shader, so the quad takes the size of the holosight's reticle stack ("reticle", 1/70 =
# 1.43 cm) at the GeoReticle's place. (mod: (node for the place, node for the size, texture))
RETICLES = {"simplesight": ("GeoReticle", "GeoReticle", "xhair_highvis"),
            "holosight": ("GeoReticle", "reticle", "holosight.reticle.standard")}
RETICLE_COLOR = (255, 31, 30)  # Rust's _TintColor / colorize red
STOCK_RETICLE = ("wpn_t7_attachments.gdt", "mtl_t7_attach_optic_holo_reticle", "i_t7_attach_optic_holo_reticle_c")


def _frame(rb, depth, x_u):
    """Unity mount-bone-local affine x_u -> (BO3 point in inches, unit BO3 forward (Unity +z), unit up (Unity +y))."""
    def pt(u):
        b = [c * INCH for c in _u2b(u)]
        if depth != 1.0:
            wv = _mv(rb, b); wv[0] *= depth; b = _mv(_tr(rb), wv)
        return b
    def dr(u):
        d = _u2b(u)
        if depth != 1.0:
            wv = _mv(rb, d); wv[0] *= depth; d = _mv(_tr(rb), wv)
        ln = math.sqrt(sum(c * c for c in d)) or 1.0
        return [c / ln for c in d]
    return pt(x_u[1]), dr(_mv(x_u[0], [0.0, 0.0, 1.0])), dr(_mv(x_u[0], [0.0, 1.0, 0.0]))


def _laser_bones(mid, prefab, mount_x, rb, depth):
    node = LASER_NODE.get(mid)
    x = _node_xform(prefab, node) if node else None
    if not x:
        return []
    p, f, up = _frame(rb, depth, _compose(mount_x, x))
    if _mv(rb, f)[0] < 0:  # bind pose looks down world +x: a beam pointing back means the mount axis is flipped
        f = [-c for c in f]
    z = [f[1] * up[2] - f[2] * up[1], f[2] * up[0] - f[0] * up[2], f[0] * up[1] - f[1] * up[0]]
    zl = math.sqrt(sum(c * c for c in z)) or 1.0
    z = [c / zl for c in z]
    y = [z[1] * f[2] - z[2] * f[1], z[2] * f[0] - z[0] * f[2], z[0] * f[1] - z[1] * f[0]]
    p2 = [p[i] - 0.37 * f[i] for i in range(3)]
    axes = {"x": tuple(f), "y": tuple(y), "z": tuple(z)}
    REPORT.append(f"   {mid}: tag_laser1/2 at Rust's {node}, beam {tuple(round(c, 2) for c in _mv(rb, f))} in the bind view")
    return [dict(name="tag_laser1", parent=0, offset=tuple(p), **axes), dict(name="tag_laser2", parent=0, offset=tuple(p2), **axes)]


def _reticle_faces(mid, prefab, mount_x, rb, depth, model, mat_index):
    """Rust's reticle quad (Unity built-in Quad: 1 x 1 in the node's xy, facing -z) as extra verts/faces."""
    pos_node, size_node, _tex = RETICLES.get(mid) or (None, None, None)
    x = _node_xform(prefab, pos_node) if pos_node else None
    xs = _node_xform(prefab, size_node) if size_node else None
    if not (x and xs):
        return 0
    k = math.sqrt(sum(xs[0][i][0] ** 2 for i in range(3))) / (math.sqrt(sum(x[0][i][0] ** 2 for i in range(3))) or 1.0)
    x = ([[c * k for c in row] for row in x[0]], x[1])  # size node's scale at the place node
    a = _compose(mount_x, x)
    base = len(model["verts"])
    pts = []
    for cx, cy in ((-0.5, -0.5), (0.5, -0.5), (-0.5, 0.5), (0.5, 0.5)):
        u = _mv(a[0], [cx, cy, 0.0]); u = [u[i] + a[1][i] for i in range(3)]
        p = [c * INCH for c in _u2b(u)]
        if depth != 1.0:
            wv = _mv(rb, p); wv[0] *= depth; p = _mv(_tr(rb), wv)
        pts.append(p)
        model["verts"].append({"offset": tuple(p), "weights": [(0, 1.0)]})
    nu = _u2b(_mv(a[0], [0.0, 0.0, -1.0]))  # towards the eye
    nl = math.sqrt(sum(c * c for c in nu)) or 1.0
    nrm = tuple(c / nl for c in nu)
    uvs = [(0.0, 1.0), (1.0, 1.0), (0.0, 0.0), (1.0, 0.0)]  # Unity (u, v) -> BO3 (u, 1 - v)
    oi = len(model["objects"])
    for tri in ((0, 2, 1), (1, 2, 3)):
        t = list(tri)
        e1 = [pts[t[1]][i] - pts[t[0]][i] for i in range(3)]; e2 = [pts[t[2]][i] - pts[t[0]][i] for i in range(3)]
        g = [e1[1] * e2[2] - e1[2] * e2[1], e1[2] * e2[0] - e1[0] * e2[2], e1[0] * e2[1] - e1[1] * e2[0]]
        if sum(g[i] * nrm[i] for i in range(3)) > 0:  # clockwise for CoD: geometric normal opposite the shading one
            t = [t[0], t[2], t[1]]
        model["faces"].append({"object": oi, "material": mat_index, "corners": [
            {"vert": base + k, "normal": nrm, "color": (255, 255, 255, 255), "uv": [uvs[k]]} for k in t]})
    model["objects"].append({"name": f"{mid}_reticle"})
    return 2


def _reticle_material(mid, stage, mod_name, clone, gdt_path) -> str | None:
    """mtl_rustatt_<mid>_reticle: the stock holo reticle material (reticle_dynamic_post_blur) with Rust's reticle."""
    if mid not in RETICLES:
        return None
    name = f"mtl_rustatt_{mid}_reticle"
    if name in ENTRIES:
        return name
    from PIL import Image
    tex = RETICLES[mid][2]
    src = sorted(MODS.glob(f"textures/**/{tex}.png")) + sorted(MODS.glob(f"textures/**/{tex} @*.png"))
    try:
        import doctor
        from build import parse_gdt
        bo3 = doctor.find_game(doctor.load_env(), "BO3_DIR", "Call of Duty Black Ops III", "BlackOps3.exe")
        where = [bo3 / "model_export" / STOCK_RETICLE[0], bo3 / "source_data" / STOCK_RETICLE[0]]
        where += sorted(q for q in bo3.rglob(STOCK_RETICLE[0]) if "mods" not in [x.lower() for x in q.relative_to(bo3).parts[:1]])
        sgdt = parse_gdt(next(q for q in where if q.exists()))  # it lives in model_export\ (2026-11-13)
    except Exception as e:  # noqa: BLE001
        REPORT.append(f"   {mid}: reticle skipped (stock {STOCK_RETICLE[0]} not readable: {e})")
        return None
    if not src or STOCK_RETICLE[1] not in sgdt or STOCK_RETICLE[2] not in sgdt:
        REPORT.append(f"   {mid}: reticle skipped ({'no ' + tex + ' PNG' if not src else 'stock reticle entries not found'})")
        return None
    def flat(n, d=0):
        e = sgdt[n]
        if e["kind"] == "(" or d > 8 or e["type"] not in sgdt:
            return dict(e["fields"])
        f = flat(e["type"], d + 1); f.update(e["fields"]); return f
    alpha = Image.open(src[0]).convert("RGBA").getchannel("A")
    img = Image.merge("RGBA", [Image.new("L", alpha.size, c) for c in RETICLE_COLOR] + [alpha])
    out = stage / "images" / "_rustatt" / mid / f"rustatt_{mid}_reticle.tif"
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, compression="tiff_lzw")
    rel = str(out.relative_to(stage)).replace("/", "\\")
    iname = f"i_rustatt_{mid}_reticle"
    stock_img = {STOCK_RETICLE[2]: {"kind": "(", "type": "image.gdf", "fields": flat(STOCK_RETICLE[2])}}
    stock_mtl = {STOCK_RETICLE[1]: {"kind": "(", "type": "material.gdf", "fields": flat(STOCK_RETICLE[1])}}
    ENTRIES[iname] = (iname, "image.gdf", clone(stock_img, STOCK_RETICLE[2],
                                                {"baseImage": gdt_path(f"mods\\{mod_name}\\{rel}")}, "reticle image"))
    ENTRIES[name] = (name, "material.gdf", clone(stock_mtl, STOCK_RETICLE[1], {"colorMap00": iname}, "reticle material"))
    REPORT.append(f"   {mid}: reticle {tex} -> {name} (stock {STOCK_RETICLE[1]})")
    return name


def _body_bone(vm):
    """The bone carrying most of the gun's (non-hands) skin weight in the BO3 viewmodel: what the gun body follows."""
    hands = {i for i, m in enumerate(vm["materials"]) if "hands" in m["name"].lower()}
    used = {c["vert"] for f in vm["faces"] if f["material"] not in hands for c in f["corners"]}
    verts = {v.get("index", i): v for i, v in enumerate(vm["verts"])}
    acc = {}
    for vi in used:
        for bi, wt in verts[vi]["weights"]:
            acc[bi] = acc.get(bi, 0.0) + wt
    if not acc:
        return None
    ok = [bi for bi in acc if _aligned(vm["bones"][bi])]
    return vm["bones"][max(ok or acc, key=acc.get)]


def _aligned(b, deg=5.0):
    """True when the bone's bind axes match model space (BO3 draws mods tagged to rotated Rust root bones wrong)."""
    c = math.cos(math.radians(deg))
    return all(b[k][i] >= c for i, k in enumerate(("x", "y", "z")))


def _rebase(model, src, dst):
    """Re-express a rigid model baked in src's bind frame in dst's bind frame (BO3 model space, inches)."""
    rs = [[src["x"][i], src["y"][i], src["z"][i]] for i in range(3)]
    rd = [[dst["x"][i], dst["y"][i], dst["z"][i]] for i in range(3)]
    ts, td = list(src["offset"]), list(dst["offset"])
    def point(q):
        w = _mv(rs, list(q))
        return tuple(_mv(_tr(rd), [w[i] + ts[i] - td[i] for i in range(3)]))
    def vec(d):
        return tuple(_mv(_tr(rd), _mv(rs, list(d))))
    for v in model["verts"]:
        v["offset"] = point(v["offset"])
    for f in model["faces"]:
        for c in f["corners"]:
            if c.get("normal"):
                c["normal"] = vec(c["normal"])
    for b in model["bones"][1:]:
        b["offset"] = point(b["offset"])
        for k in ("x", "y", "z"):
            b[k] = vec(b[k])


def _build_model(mid, spec, prefab, mount_x, bone_pose, depth, material, out: Path, xbin, reticle_mtl=None,
                 body_pose=None):
    """Write the mod's mesh in the BO3 bone frame. Returns (verts, faces, size_cm) or None."""
    nodes = _mesh_nodes(prefab, spec)
    if not nodes:
        REPORT.append(f"   {mid}: none of the meshes {spec['meshes']} found in {spec['prefab']}")
        return None
    rb = [[bone_pose["x"][i], bone_pose["y"][i], bone_pose["z"][i]] for i in range(3)]  # BO3 bone axes (columns)
    model = {"bones": [{"name": "tag_origin", "parent": -1, "offset": (0.0, 0.0, 0.0),
                        "x": (1.0, 0.0, 0.0), "y": (0.0, 1.0, 0.0), "z": (0.0, 0.0, 1.0)}],
             "verts": [], "faces": [], "objects": [], "materials": [{"name": material, "type": "Lambert", "image": f"{material}_c.tif"}]}
    local_pts = []
    drop = set(spec.get("drop_slots", []))
    for oi, (node, xform, mats) in enumerate(nodes):
        pid = _mesh_ref(node)
        objs = sorted((MODS / "meshes").glob(f"**/* @{pid}.obj"))
        if not objs:
            REPORT.append(f"   {mid}: mesh @{pid} ({node['name']}) not extracted; run tools/extract_rust_mods.py --only models")
            return None
        v, vt, vn, faces = _read_obj(objs[0])
        a = _compose(mount_x, xform)
        nmat = _tr(_inv3(a[0]))
        def to_bo3(p):
            u = _mv(a[0], [-p[0], p[1], p[2]])
            u = [u[i] + a[1][i] for i in range(3)]
            b = [c * INCH for c in _u2b(u)]
            if depth != 1.0:  # rust_anims.depth_squash: forward squash about the camera (world X)
                wv = _mv(rb, b); wv[0] *= depth; b = _mv(_tr(rb), wv)
            return b
        def n_bo3(n):
            u = _u2b(_mv(nmat, [-n[0], n[1], n[2]]))
            if depth != 1.0:
                wv = _mv(rb, u); wv[0] /= depth; u = _mv(_tr(rb), wv)
            ln = math.sqrt(sum(c * c for c in u)) or 1.0
            return tuple(c / ln for c in u)
        for p in v:
            local_pts.append(_mv(_trs(node)[0], [-p[0], p[1], p[2]]))
        base = len(model["verts"])
        pos = [to_bo3(p) for p in v]
        model["verts"] += [{"offset": tuple(p), "weights": [(0, 1.0)]} for p in pos]
        nrm = [n_bo3(n) for n in vn]
        kept = 0
        for sub, cs in faces:
            if sub in drop:
                continue
            pts = [pos[c[0]] for c in cs]
            uvs = [(vt[c[1]][0], 1.0 - vt[c[1]][1]) if c[1] is not None and c[1] < len(vt) else (0.0, 0.0) for c in cs]
            if _sliver(pts, uvs):
                continue
            ns = [nrm[c[2]] if c[2] is not None and c[2] < len(nrm) else None for c in cs]
            # CoD wants clockwise triangles: geometric normal opposite the shading normal. Decide per face from
            # the OBJ's own normals, so a mirrored transform or a different exporter winding can't turn it inside out.
            e1 = [pts[1][i] - pts[0][i] for i in range(3)]; e2 = [pts[2][i] - pts[0][i] for i in range(3)]
            g = [e1[1] * e2[2] - e1[2] * e2[1], e1[2] * e2[0] - e1[0] * e2[2], e1[0] * e2[1] - e1[1] * e2[0]]
            avg = [sum(n[i] for n in ns if n) for i in range(3)]
            order = [0, 1, 2]
            if sum(g[i] * avg[i] for i in range(3)) > 0:
                order = [0, 2, 1]
            if not any(ns):
                gl = math.sqrt(sum(c * c for c in g)) or 1.0
                ns = [tuple(-c / gl for c in g)] * 3
            model["faces"].append({"object": oi, "material": 0, "corners": [
                {"vert": base + cs[k][0], "normal": ns[k], "color": (255, 255, 255, 255), "uv": [uvs[k]]} for k in order]})
            kept += 1
        model["objects"].append({"name": f"{mid}_{node['name'].strip()}"})
        REPORT.append(f"   {mid}: {node['name'].strip()} ({objs[0].name}): {len(v)} verts, {kept} tris"
                      + (f", dropped slots {sorted(drop)}" if drop else ""))
    model["bones"] += _laser_bones(mid, prefab, mount_x, rb, depth)
    if reticle_mtl:
        model["materials"].append({"name": reticle_mtl, "type": "Lambert", "image": f"{reticle_mtl}_c.tif"})
        if not _reticle_faces(mid, prefab, mount_x, rb, depth, model, len(model["materials"]) - 1):
            model["materials"].pop()
    for i, b in enumerate(model["bones"]):
        b["index"] = i
    for i, vv in enumerate(model["verts"]):
        vv["index"] = i
    if not model["faces"]:
        return None
    pre = [v["offset"] for v in model["verts"]]  # mount-frame offsets, for the size/along report below
    if body_pose and body_pose["name"] != bone_pose["name"]:
        _rebase(model, bone_pose, body_pose)
    errs = xbin.check_xmodel(model)
    if errs:
        REPORT.append(f"   {mid}: model check failed: {'; '.join(errs)}")
        return None
    out.parent.mkdir(parents=True, exist_ok=True)
    xbin.write_xmodel_bin(model, out, comment=f"bo3-rust: Rust {spec['prefab']} -> {out.name} tag={(body_pose or bone_pose)['name']}")
    ext = [max(p[i] for p in local_pts) - min(p[i] for p in local_pts) for i in range(3)]
    # along the mount's forward axis (Unity +z of the mount = BO3 +x of it): how far the model reaches behind/ahead
    mt = [c * INCH for c in _u2b(mount_x[1])]
    fwd = [c * INCH for c in _u2b(_mv(mount_x[0], [0.0, 0.0, 1.0]))]
    fl = math.sqrt(sum(c * c for c in fwd)) or 1.0
    along = [sum((v["offset"][i] - mt[i]) * fwd[i] / fl for i in range(3)) for v in [{"offset": o} for o in pre]]
    return len(model["verts"]), len(model["faces"]), max(ext) * 100.0, (min(along), max(along))


# ---------------------------------------------------------------- per gun
def build(cfg: dict, w: dict, stage: Path, mod_name: str, xdir: Path, mgdt: dict, clone, gdt_path) -> dict:
    """Builds the gun's attachment viewmodels and returns {mod id: attachmentunique fields} for au_entries."""
    import attachments
    import xbin
    mods_json = cfg.get("_mods_json") or {}
    vm_tree = (cfg["_weapons_json"].get(w["rust_weapon"]) or {}).get("viewmodel")
    ra = w.get("rust_anims")
    name = w["name"]
    view = xdir / f"{w['viewmodel']['xmodel']}.xmodel_bin"
    if not (mods_json and vm_tree and ra and view.exists()):
        why = "no reference/rust/_mods" if not mods_json else "no Rust viewmodel tree" if not vm_tree else \
              "no Rust-rigged viewmodel" if not ra else f"{view.name} not built"
        print(f"   attachment models: skipped ({why})")
        return {}
    vm = xbin.read_xmodel(view)
    bones = {b["name"].lower(): b for b in vm["bones"]}
    body = _body_bone(vm)  # fix8: every mod is tagged to the bone the gun body is skinned to
    print(f"   attachment models: tagged to {body['name'] if body else 'their mount bones'} (gun body bone{'' if not body or _aligned(body) else ', rotated frame'})")
    # the projection bake (rust_viewmodel projection_k) also scales the gun in view depth about the eye; the mod's
    # bone-local mesh needs the same factor or it comes out 1/k deeper than the gun
    depth = float(ra.get("depth_squash", 1.0)) * float(w.get("_projection_k") or 1.0)
    tuning = w.get("texture_tuning", {})
    out_fields = {}
    del REPORT[:]
    for mid in attachments.gun_allowed(cfg, w):
        spec = cfg["mods"][mid].get("vm")
        if not spec:
            continue
        prefab = mods_json.get(spec["prefab"])
        if not prefab:
            REPORT.append(f"   {mid}: {spec['prefab']} not in mods.json")
            continue
        target = _target_bone(mods_json, spec)
        names = list(spec.get("mounts", [])) + ([target] if target else []) + list(spec.get("fallback_mounts", []))
        m = _mount(vm_tree, names, bones)
        if not m:
            REPORT.append(f"   {mid}: {name} has none of the mounts {names}")
            continue
        mname, bone, mount_x = m
        sl = _sight_line(prefab)
        if sl:
            off = _line_angle(bone, mount_x, sl)
            alt = _mount_by_sight(vm_tree, mname, bones, sl) if off > 30.0 else None
            if alt:
                REPORT.append(f"   {mid}: on {alt[1]['name']}, not {bone['name']} (its frame tips the sight {off:.0f} deg)")
                bone, mount_x = alt[1], alt[2]
        fallback = "mtl_{}_{}".format(name, next(k for k in w["textures"] if not k.startswith("_")))
        material = _material_entries(mid, spec, stage, mod_name, mgdt, w["base"], clone, gdt_path, tuning, fallback)
        xname = f"{name}_att_{mid}_view"
        xfile = stage / "model_export" / name / f"{xname}.xmodel_bin"
        reticle = _reticle_material(mid, stage, mod_name, clone, gdt_path)
        got = _build_model(mid, spec, prefab, mount_x, bone, depth, material, xfile, xbin, reticle, body)
        if not got:
            continue
        nv, nf, size, (back, ahead) = got
        lo, hi = spec.get("size_cm", [1, 100])
        warn = "" if lo <= size <= hi else f"  << SIZE CHECK: Rust's {cfg['mods'][mid]['name']} should be {lo}-{hi} cm"
        # (no direction check: some guns' mounts point their axis elsewhere, e.g. the Bolt Action's rifle_ROOT, and the
        # 2026-11-12 previews showed every muzzle mod correctly on the barrel end anyway)
        REPORT.append(f"   {mid}: on {mname} under {bone['name']}, {size:.1f} cm, {back:+.1f} to {ahead:+.1f} in along the "
                      f"mount, {nv} verts {nf} tris -> {xname} on tag {(body or bone)['name']}{warn}")
        rel = f"..\\mods\\{mod_name}\\model_export\\{name}\\{xfile.name}"
        ENTRIES[xname] = (xname, "xmodel.gdf", clone(mgdt, w["base"]["model_entry"],
                                                      {"filename": gdt_path(rel), "type": "rigid"}, "attachment xmodel"))
        out_fields[mid] = {"attachment0_ViewModel_model0": xname, "attachment0_ViewModelADS_model0": xname,
                           "attachment0_ViewModelTag_model0": (body or bone)["name"]}
    print(f"   attachment models: {len(out_fields)} of {len(attachments.allowed(cfg, w['rust_weapon']))}")
    for line in REPORT:
        print(line)
    return out_fields


def stock_attachment_entries() -> dict:
    """{attachment name: (gdf, fields with the parent chain flattened)} from the Mod Tools' weaponattachments.gdt."""
    import re
    import doctor
    bo3 = doctor.find_game(doctor.load_env(), "BO3_DIR", "Call of Duty Black Ops III", "BlackOps3.exe")
    text = (bo3 / "source_data" / "weaponattachments.gdt").read_text(encoding="latin-1")
    raw = {}
    for m in re.finditer(r'^\t"([^"]+)" ([(\[]) "([^"]+)" [)\]]\s*\{(.*?)^\t\}', text, re.M | re.S):
        raw[m.group(1)] = (m.group(2), m.group(3), dict(re.findall(r'^\t\t"([^"]+)" "([^"]*)"', m.group(4), re.M)))

    def flat(n, depth=0):
        kind, ref, fields = raw[n]
        if kind == "(" or depth > 8 or ref not in raw:
            return (ref if kind == "(" else "attachment.gdf"), dict(fields)
        gdf, base = flat(ref, depth + 1)
        return gdf, dict(base, **fields)
    return {n: flat(n) for n in raw}


def write_gdt(stage: Path, gdt_text) -> None:
    d = stage / "source_data"
    d.mkdir(parents=True, exist_ok=True)
    text = gdt_text(list(ENTRIES.values())).rstrip("\r\n")
    assert text.endswith("}")
    import attachments
    # Full entries, not derived ones: gdtdb only resolves a derived entry's parent inside the same .gdt ("Parent
    # Entity 'reddot' does not exist in GDT", 2026-11-13; the linker then stopped on "Weapon attachment
    # (reddot_rust8x) not found"). So the stock entry is copied with its parent chain flattened, then overridden.
    stock = stock_attachment_entries()
    derived = ""
    for name, (base, fields) in attachments.CUSTOM_ATTACHMENTS.items():
        if base not in stock:
            raise SystemExit(f"{name}: stock attachment '{base}' not found in source_data/weaponattachments.gdt")
        gdf, flat = stock[base]
        flat = dict(flat, **fields)
        derived += f'\t"{name}" ( "{gdf}" )\r\n\t{{\r\n'
        derived += "".join(f'\t\t"{k}" "{v}"\r\n' for k, v in sorted(flat.items()))
        derived += "\t}\r\n"
    text = text[:-1] + derived + "}\r\n"
    (d / "rust_attachments.gdt").write_text(text, encoding="latin-1", newline="")
    print(f"   source_data/rust_attachments.gdt: {len(ENTRIES)} entries (attachment models, images, materials)"
          f" + {', '.join(attachments.CUSTOM_ATTACHMENTS)}")

# ---------------------------------------------------------------- preview (check placement without the game)
COLORS = [(230, 60, 60), (60, 160, 230), (240, 190, 40), (90, 200, 90), (200, 90, 220), (250, 130, 40),
          (40, 210, 200), (240, 100, 160), (150, 150, 255), (180, 220, 60), (255, 255, 255)]


def preview(stage: Path, gun: str, out: Path) -> str:
    """PNG of the gun's viewmodel (bind pose, arms left out) with every built attachment on its tag: side and top."""
    import xbin
    from PIL import Image, ImageDraw
    d = stage / "model_export" / gun
    view = xbin.read_xmodel(d / f"{gun}_view.xmodel_bin")
    bones = {b["name"].lower(): b for b in view["bones"]}
    hands = {i for i, m in enumerate(view["materials"]) if "hands" in m["name"].lower()}
    parts = [("gun", (150, 150, 150), [[view["verts"][c["vert"]]["offset"] for c in f["corners"]]
                                        for f in view["faces"] if f["material"] not in hands])]
    for i, f in enumerate(sorted(d.glob(f"{gun}_att_*_view.xmodel_bin"))):
        m = xbin.read_xmodel(f)
        tag = next((c.split("tag=", 1)[1] for c in m["comments"] if "tag=" in c), "tag_weapon")
        b = bones.get(tag.lower())
        if not b:
            continue
        r = [[b["x"][k], b["y"][k], b["z"][k]] for k in range(3)]
        def world(p):
            q = _mv(r, p)
            return [q[k] + b["offset"][k] for k in range(3)]
        mid = f.stem[len(gun) + 5:-5]
        parts.append((mid, COLORS[i % len(COLORS)], [[world(m["verts"][c["vert"]]["offset"]) for c in fc["corners"]]
                                                     for fc in m["faces"]]))
    allp = [p for _, _, tris in parts for tri in tris for p in tri]
    lo = [min(p[k] for p in allp) for k in range(3)]
    hi = [max(p[k] for p in allp) for k in range(3)]
    W, pad = 900, 30
    scale = min((W - 2 * pad) / max(hi[0] - lo[0], 1e-3), 600 / max(hi[1] - lo[1], hi[2] - lo[2], 1e-3))
    def panel(ax_v, sign, light):
        h = int((hi[ax_v] - lo[ax_v]) * scale) + 2 * pad
        img = Image.new("RGB", (W, h), (24, 26, 30))
        dr = ImageDraw.Draw(img)
        depth_ax = 3 - ax_v  # side view (v = z): depth along y; top view (v = y): depth along z
        tris = []
        for _, col, ts in parts:
            for tri in ts:
                e1 = [tri[1][k] - tri[0][k] for k in range(3)]; e2 = [tri[2][k] - tri[0][k] for k in range(3)]
                n = [e1[1] * e2[2] - e1[2] * e2[1], e1[2] * e2[0] - e1[0] * e2[2], e1[0] * e2[1] - e1[1] * e2[0]]
                ln = math.sqrt(sum(c * c for c in n)) or 1.0
                shade = 0.35 + 0.65 * abs(sum(n[k] * light[k] for k in range(3)) / ln)
                z = sum(p[depth_ax] for p in tri) / 3 * sign
                tris.append((z, [(pad + (p[0] - lo[0]) * scale, pad + (hi[ax_v] - p[ax_v]) * scale) for p in tri],
                             tuple(int(c * shade) for c in col)))
        for _, poly, col in sorted(tris, key=lambda x: x[0]):
            dr.polygon(poly, fill=col)
        return img
    side = panel(2, 1, (0.3, -0.8, 0.5))   # looking from the right (-y towards +y is camera's left)
    top = panel(1, 1, (0.3, 0.3, 0.9))
    legend = 22 * len(parts) + 10
    img = Image.new("RGB", (W, side.height + top.height + legend), (24, 26, 30))
    img.paste(side, (0, 0)); img.paste(top, (0, side.height))
    dr = ImageDraw.Draw(img)
    for i, (mid, col, ts) in enumerate(parts):
        y = side.height + top.height + 5 + 22 * i
        dr.rectangle([10, y, 26, y + 14], fill=col)
        dr.text((34, y), f"{mid} ({len(ts)} tris)", fill=(230, 230, 230))
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)
    return f"{out} ({len(parts) - 1} attachments)"


def main(argv) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Preview the built Rust attachment models on each gun (side + top view)")
    ap.add_argument("cmd", choices=["preview"])
    ap.add_argument("guns", nargs="*", help="e.g. rust_ak (default: every gun with attachment models)")
    ap.add_argument("--stage", default=str(REPO / "build" / "mods" / "bo3_rust"), help="build.py's stage folder")
    ap.add_argument("--out", default=str(REPO / "build" / "attachment_previews"))
    a = ap.parse_args(argv)
    stage = Path(a.stage)
    guns = a.guns or sorted({p.parent.name for p in (stage / "model_export").glob("*/*_att_*_view.xmodel_bin")})
    if not guns:
        print(f"no attachment models under {stage / 'model_export'}; build first")
        return 1
    for g in guns:
        print("  " + preview(stage, g, Path(a.out) / f"{g}.png"))
    return 0


if __name__ == "__main__":
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    sys.exit(main(sys.argv[1:]))
