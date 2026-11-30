"""CHALK28: a Rust gun's wall-buy chalk drawing in BO3's chalk style, from its built world model.

BO3 draws a wall buy's chalk as a map surface with the material t7_zm_chalk_buy_<gun> (lit, emissive, scrolling
"chalk glow") whose colour image i_t7_zm_chalk_buy_<gun>_c is a plain outline of the BO3 gun: one thick white line
around its side silhouette, muzzle to the right, on transparent black. tools/build.py renders the Rust gun that
replaces each BO3 gun (mod/weapon_map.json) the same way and ships the image under the stock name, so every wall
of that BO3 gun shows the Rust gun's outline with the stock material.

    render(world_xmodel_bin, width, height) -> RGBA uint8 array

One rule for every wall: the side view (BO3 model X = muzzle direction, Z = up) drawn where the wall model really
sits on the chalk: the model origin at a fixed pixel of the image and a fixed pixels-per-inch (per axis, since the
chalk surface is not stretched evenly), from mod/chalk_map.json "placement" (calibrated in game, see there). The
wall gun spawns at its origin, so every gun's outline then lies around its own model. A gun too big for the image
at that scale is shrunk about the origin until it fits (printed).

    write(stage, mod_name, bo3_dir, wall_map, gdt_text, parse_gdt, gdt_path) -> zone lines   (the build step; mod/chalk_map.json)
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

import xbin

FIT_W, FIT_H = 0.90, 0.78      # largest share of the image the gun may cover (width, height)
STROKE = 0.018                 # outline width, share of the gun's drawn length
SIMPLIFY = 0.012               # closing radius that merges small gaps/details, share of the drawn length
SS = 2                         # supersampling


def _disk(r: int) -> np.ndarray:
    import cv2
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))


def render(model_path, width: int, height: int, origin=None, ppi=None, seed: int = 1) -> np.ndarray:
    import cv2
    m = xbin.read_xmodel(model_path)
    P = np.array([v["offset"] for v in m["verts"]], float)
    tris = np.array([[c["vert"] for c in f["corners"]] for f in m["faces"]], int)
    W, H = width * SS, height * SS
    # side view: muzzle (+X) to the right, up (+Z) up (the stock chalk images face this way)
    u, v = P[:, 0], P[:, 2]
    span_u, span_v = u.max() - u.min(), v.max() - v.min()
    if origin is None:
        s = min(W * FIT_W / max(span_u, 1e-6), H * FIT_H / max(span_v, 1e-6))
        px = (u - (u.min() + u.max()) / 2) * s + W / 2
        py = H / 2 - (v - (v.min() + v.max()) / 2) * s
    else:
        # CHALKFIT28: model origin at a fixed image pixel, fixed px/in per axis; shrink about the origin if it overflows
        ox, oy = origin[0] * SS, origin[1] * SS
        kx, ky = ppi[0] * SS, ppi[1] * SS
        margin = 0.03 * W
        f = 1.0
        for lim, val in ((ox - margin, -u.min() * kx), (W - margin - ox, u.max() * kx),
                         (oy - margin, v.max() * ky), (H - margin - oy, -v.min() * ky)):
            if val > lim > 0:
                f = min(f, lim / val)
        if f < 1.0:
            print(f"   chalk {Path(model_path).stem}: shrunk to {f:.2f} to fit the image")
        kx, ky = kx * f, ky * f
        s = kx
        px = ox + u * kx
        py = oy - v * ky
    pts = np.round(np.stack([px, py], -1)[tris] * 16).astype(np.int32)    # 4 fractional bits
    mask = np.zeros((H, W), np.uint8)
    cv2.fillPoly(mask, list(pts), 255, lineType=cv2.LINE_8, shift=4)
    length = span_u * s
    r = max(1, int(round(SIMPLIFY * length)))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, _disk(r))
    # fill holes: everything not reachable from the border is inside
    flood = mask.copy()
    cv2.floodFill(flood, np.zeros((H + 2, W + 2), np.uint8), (0, 0), 255)
    mask = mask | cv2.bitwise_not(flood)
    half = max(1, int(round(STROKE * length / 2)))
    stroke = cv2.dilate(mask, _disk(half)) & ~cv2.erode(mask, _disk(half))
    # chalk: soft edge and a grainy, slightly uneven line
    a = cv2.GaussianBlur(stroke.astype(np.float32) / 255, (0, 0), SS * 0.8)
    rng = np.random.default_rng(seed)
    grain = cv2.GaussianBlur(rng.random((H, W)).astype(np.float32), (0, 0), SS * 1.2)
    grain = (grain - grain.min()) / max(float(grain.max() - grain.min()), 1e-6)
    fine = rng.random((H, W)).astype(np.float32)
    a = np.clip(a * (0.55 + 0.30 * grain + 0.25 * fine) * 1.1, 0, 1)
    img = np.zeros((H, W, 4), np.float32)
    img[..., :3] = (0.78 + 0.2 * grain)[..., None]
    img[..., 3] = a
    img = cv2.resize(img, (width, height), interpolation=cv2.INTER_AREA)
    return (np.clip(img, 0, 1) * 255 + 0.5).astype(np.uint8)


def preview(rgba: np.ndarray) -> "Image.Image":
    """The drawing over a dark wall colour, for a human look."""
    from PIL import Image
    a = rgba[..., 3:4].astype(float) / 255
    bg = np.zeros_like(rgba[..., :3], float); bg[:] = (58, 46, 38)
    rgb = rgba[..., :3].astype(float) * a + bg * (1 - a)
    return Image.fromarray(rgb.astype(np.uint8), "RGB")


def write(stage, mod_name: str, bo3_dir, wall_map: dict, gdt_text, parse_gdt, gdt_path) -> list[str]:
    """CHALKQUAD28 build step. Overriding the stock chalk images could never line up everywhere: each wall's chalk is a
    decal brush with its own size and UV placement in each compiled map, and one image is reused on many walls.
    So instead:
      * the maps' compiled chalk materials (wc/, mc/) of every BO3 gun we replace (mod/chalk_map.json) draw nothing
        (CHALKHIDE28 below), so the stock outline disappears;
      * every built Rust gun gets its own outline model, <gun>_chalk: one flat quad in the gun's own frame (the XZ
        plane, X = muzzle, Z = up, inches) carrying the outline drawn from its world model at true scale, with a
        clone of the stock chalk material (lit_emissive_scroll_transparent). _bo3_rust_wallbuys.csc spawns it at the
        wall gun's own origin and angles, pushed back onto the wall, so it lines up with the gun by construction on
        any wall of any map.
    Returns the zone lines."""
    import json
    from pathlib import Path
    from PIL import Image
    stage, bo3_dir = Path(stage), Path(bo3_dir)
    data = json.loads((Path(__file__).resolve().parent.parent / "mod" / "chalk_map.json").read_text())
    cfg, quad = data["chalk"], data.get("quad", {})
    stock_gdt = bo3_dir / "texture_assets" / "t7_zombies.gdt"
    stock = parse_gdt(stock_gdt) if stock_gdt.exists() else {}
    img_t = stock.get("i_t7_zm_chalk_buy_shiva_c", {}).get("fields")
    mtl_t = stock.get("t7_zm_chalk_buy_arak", {}).get("fields")
    if not img_t or not mtl_t:
        print("   chalk: texture_assets/t7_zombies.gdt lacks the stock chalk image/material; stock chalk kept")
        return []
    out_dir = stage / "images" / "chalk"
    out_dir.mkdir(parents=True, exist_ok=True)
    entries, zone = [], []

    def image_entry(name, tif):
        f = dict(img_t)
        f.update({"baseImage": gdt_path("\\".join(("mods", mod_name, "images", "chalk", tif))), "streamable": "0"})
        entries.append((name, "image.gdf", f))

    # 1. CHALKHIDE28: the stock chalk image i_t7_zm_chalk_buy_<x>_c of every BO3 gun we replace goes into our
    # fastfile as a blank, which wins over the map's copy in game. Two cases:
    #   * the Mod Tools' texture_assets/t7_zombies.gdt defines that image (arak, shiva, ...): our own entry would be a
    #     gdtdb duplicate the linker resolves to the stock one (builds 38-46), so tools/modtools_chalk_blank.py
    #     --apply points the stock entry at a blank instead and we only zone the name; skipped (printed) until applied;
    #   * the Mod Tools don't define it (hvk30, stg44, ...): our own blank entry, no duplicate.
    # (Overriding the maps' compiled materials wc/ / mc/ t7_zm_chalk_buy_<x> doesn't work: the linker resolves a
    # "wc/x" zone line to the GDT material "x", build 47.)
    blank = out_dir / "bo3_rust_chalk_blank.tif"
    Image.new("RGBA", (64, 32), (0, 0, 0, 0)).save(blank, compression="tiff_lzw")
    own, applied, pending = [], [], []
    for chalk, c in cfg.items():
        if not wall_map.get(c["bo3"]):
            continue
        img = f"i_t7_zm_chalk_buy_{chalk}_c"
        st = stock.get(img)
        if st is None:
            image_entry(img, blank.name)
            own.append(chalk)
        elif "bo3_rust_chalk_blank" in st["fields"].get("baseImage", ""):
            applied.append(chalk)
        else:
            pending.append(chalk)
            continue
        zone.append(f"image,{img}")
    print(f"   stock chalk hidden: Mod Tools entry blanked: {', '.join(applied) or 'none'}; own blank: "
          f"{', '.join(own) or 'none'}")
    if pending:
        print(f"   stock chalk NOT hidden (run python tools/modtools_chalk_blank.py --apply): {', '.join(pending)}")

    # 2. one outline quad model per built Rust gun
    W, H = int(quad.get("width", 1024)), int(quad.get("height", 512))
    margin = float(quad.get("margin_in", 1.5))
    for d in sorted(p_ for p_ in (stage / "model_export").iterdir() if p_.is_dir()):
        gun = d.name
        world = d / f"{gun}_world.xmodel_bin"
        if not world.exists():
            continue
        m = xbin.read_xmodel(world)
        P = np.array([v["offset"] for v in m["verts"]], float)
        x0, x1, z0, z1 = P[:, 0].min() - margin, P[:, 0].max() + margin, P[:, 2].min() - margin, P[:, 2].max() + margin
        k = min(W / (x1 - x0), H / (z1 - z0)) / 1.04  # px per inch; render() keeps a 3 % border
        xc, zc = (x0 + x1) / 2, (z0 + z1) / 2
        ox, oy = W / 2 - xc * k, H / 2 + zc * k  # image pixel of the model origin
        rgba = render(world, W, H, origin=(ox, oy), ppi=(k, k))
        Image.fromarray(rgba, "RGBA").save(out_dir / f"{gun}_chalk.tif", compression="tiff_lzw")
        image_entry(f"i_{gun}_chalk", f"{gun}_chalk.tif")
        mf = dict(mtl_t)
        mf.update({"colorMap": f"i_{gun}_chalk", "colorMap00": f"i_{gun}_chalk", "usage": "<not in editor>"})
        entries.append((f"mtl_{gun}_chalk", "material.gdf", mf))
        # the quad: image corners in the gun frame (u -> +X, v -> -Z), both faces
        qx0, qx1 = -ox / k, (W - ox) / k
        qz0, qz1 = (oy - H) / k, oy / k
        corners = [(qx0, qz1, 0.0, 0.0), (qx1, qz1, 1.0, 0.0), (qx1, qz0, 1.0, 1.0), (qx0, qz0, 0.0, 1.0)]
        model = {"bones": [{"name": "tag_origin", "parent": -1, "offset": (0.0, 0.0, 0.0),
                            "x": (1.0, 0.0, 0.0), "y": (0.0, 1.0, 0.0), "z": (0.0, 0.0, 1.0)}],
                 "verts": [{"offset": (x, 0.0, z), "weights": [(0, 1.0)]} for x, z, _, _ in corners],
                 "faces": [], "objects": [{"name": f"{gun}_chalk"}], "materials": [{"name": f"mtl_{gun}_chalk"}]}
        for tri, n in (((0, 1, 2), (0.0, -1.0, 0.0)), ((0, 2, 3), (0.0, -1.0, 0.0)),
                       ((0, 2, 1), (0.0, 1.0, 0.0)), ((0, 3, 2), (0.0, 1.0, 0.0))):
            model["faces"].append({"object": 0, "material": 0, "corners": [
                {"vert": i, "normal": n, "color": (255, 255, 255, 255), "uv": [(corners[i][2], corners[i][3])]}
                for i in tri]})
        xbin.write_xmodel_bin(model, d / f"{gun}_chalk.xmodel_bin", comment=f"bo3-rust wall-buy outline quad for {gun}")
        gg = stage / "source_data" / f"{gun}.gdt"
        we = (parse_gdt(gg).get(f"{gun}_world") or {}).get("fields") if gg.exists() else None
        if not we:
            print(f"   chalk {gun}: no {gun}_world GDT entry to clone; skipped")
            continue
        xf = dict(we)
        fn = gdt_path("\\".join(("..", "mods", mod_name, "model_export", gun, f"{gun}_chalk.xmodel_bin")))
        xf.update({"filename": fn, "lowestLod": "", "lowLod": "", "mediumLod": "", "lod4File": "",
                   "cullOutDiameter": "0"})
        for key in [k_ for k_ in xf if k_.startswith("autogen") and not k_.endswith("Percent")]:
            xf[key] = "0"
        entries.append((f"{gun}_chalk", "xmodel.gdf", xf))
        zone.append(f"xmodel,{gun}_chalk")
        print(f"   chalk quad {gun}_chalk: {qx1 - qx0:.1f} x {qz1 - qz0:.1f} in, {k:.1f} px/in")
    if entries:
        gdir = stage / "source_data"
        gdir.mkdir(parents=True, exist_ok=True)
        (gdir / "rust_chalk.gdt").write_text(gdt_text(entries), encoding="latin-1", newline="")
    return zone
