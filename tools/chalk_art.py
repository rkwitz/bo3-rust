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
    """CHALK28 build step: for every chalk in mod/chalk_map.json whose BO3 gun has a built Rust counterpart, draw that
    Rust gun to images/chalk/<image>.tif and add the image under the stock name (the stock entry from
    texture_assets/t7_zombies.gdt, re-pointed at our file, not streamed) to source_data/rust_chalk.gdt.
    The stock materials (t7_zm_chalk_buy_<chalk>) are left alone. Returns the zone lines."""
    import json
    from pathlib import Path
    from PIL import Image
    stage, bo3_dir = Path(stage), Path(bo3_dir)
    data = json.loads((Path(__file__).resolve().parent.parent / "mod" / "chalk_map.json").read_text())
    cfg, place = data["chalk"], data["placement"]
    stock_gdt = bo3_dir / "texture_assets" / "t7_zombies.gdt"
    stock = parse_gdt(stock_gdt) if stock_gdt.exists() else {}
    template = stock.get("i_t7_zm_chalk_buy_shiva_c", {}).get("fields")
    if not template:
        print("   chalk: texture_assets/t7_zombies.gdt has no i_t7_zm_chalk_buy_shiva_c; stock chalk kept")
        return []
    out_dir = stage / "images" / "chalk"
    out_dir.mkdir(parents=True, exist_ok=True)
    entries, zone = [], []
    for chalk, c in cfg.items():
        rust = wall_map.get(c["bo3"])
        model = stage / "model_export" / str(rust) / f"{rust}_world.xmodel_bin"
        if not rust or not model.exists():
            continue
        img = f"i_t7_zm_chalk_buy_{chalk}_c"
        pl = c.get("placement") or place[f"{c['size'][0]}x{c['size'][1]}"]
        rgba = render(model, *c["size"], origin=pl["origin"], ppi=pl["px_per_inch"])
        Image.fromarray(rgba, "RGBA").save(out_dir / f"{img}.tif", compression="tiff_lzw")
        fields = dict(template)
        fields.update({"baseImage": gdt_path("\\".join(("mods", mod_name, "images", "chalk", img + ".tif"))),
                       "streamable": "0"})
        entries.append((img, "image.gdf", fields))
        zone.append(f"image,{img}")
        print(f"   chalk {chalk} ({c['bo3']}) -> {rust}")
    if entries:
        gdir = stage / "source_data"
        gdir.mkdir(parents=True, exist_ok=True)
        (gdir / "rust_chalk.gdt").write_text(gdt_text(entries), encoding="latin-1", newline="")
    return zone
