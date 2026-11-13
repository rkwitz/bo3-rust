"""Rust's full-screen scope overlays for the 4x and 8x scopes, as BO3 ADS overlays.

Rust draws a UI material over the whole screen when a scope is at full ADS (scopeMaterialOverride on the mod's
vm.attachment prefab, shader UI/Unlit/Transparent): overlay_scope_1_dirty for the 4x (smallscope) and
overlay_scope_2_dirty for the 8x. reference/rust/_mods/scope_materials.json (extract) names them, and the
PNGs sit under reference/rust/_mods/textures/. BO3 draws the image named in an attachmentunique's adsOverlayShader the same way at full
ADS and stops drawing the gun.

build.py, once before write_attachment_tables():
    ATT_ZONE.extend(write_2d_materials(stage, mod_name, scope_overlays.items(stage), gdt_name="rust_scope_overlays"))
attachments.au_entries(), per au:
    f.update(scope_overlays.au_fields(mid))
"""
from __future__ import annotations

import json
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
MODS = REPO / "reference" / "rust" / "_mods"
RUST_TO_MOD = {"smallscope": "smallscope", "8xscope": "scope8x"}  # scope_materials.json key -> our mod id
MAX_H = 1024


def _overlays() -> dict[str, str]:
    """{our mod id: Rust overlay texture name} from scope_materials.json (UI shader entries only)."""
    p = MODS / "scope_materials.json"
    if not p.exists():
        return {}
    out = {}
    for key, mats in json.loads(p.read_text()).items():
        for m in mats:
            tex = ((m.get("textures") or {}).get("_MainTex") or {}).get("name")
            if key in RUST_TO_MOD and str(m.get("shader", "")).startswith("UI/") and tex:
                out[RUST_TO_MOD[key]] = tex
    return out


def _png(tex: str) -> Path | None:
    src = sorted(MODS.glob(f"textures/**/{tex}.png")) + sorted(MODS.glob(f"textures/**/{tex} @*.png"))
    return src[0] if src else None


def material(mid: str) -> str | None:
    tex = _overlays().get(mid)
    return f"mtl_rust_{tex}" if tex and _png(tex) else None  # no PNG -> no material entry -> don't reference it


def au_fields(mid: str) -> dict:
    # The linker reads adsOverlayShader(LowRes) as an IMAGE name, not a material ("ERROR: image
    # 'mtl_rust_overlay_scope_1_dirty' is missing", 2026-11-13), so point it at write_2d_materials' i_<name> image.
    m = material(mid)
    img = "i_" + m[len("mtl_"):] if m else None
    return {"adsOverlayShader": img, "adsOverlayShaderLowRes": img} if img else {}


def items(stage: Path) -> list[tuple[str, Path]]:
    """[(name, png)] for write_2d_materials: Rust's overlay as is (square, alpha kept), at most MAX_H tall."""
    from PIL import Image
    out = []
    for mid, tex in sorted(_overlays().items()):
        src = _png(tex)
        if not src:
            print(f"   scope overlay {tex} ({mid}): PNG not found under {MODS / 'textures'}; skipped")
            continue
        im = Image.open(src).convert("RGBA")
        if im.height > MAX_H:  # the 2D image is uncompressed: 2048x2048 RGBA is 16 MB
            im = im.resize((round(im.width * MAX_H / im.height), MAX_H), Image.LANCZOS)
        # Square, transparent centre kept as is. (2026-11-13: padding it to 16:9 by compositing onto black made the
        # whole picture opaque, so the screen went black, and BO3 draws the overlay square, so the 16:9 frame came
        # out squeezed and "too tall".)
        frame = im
        w, h = im.size
        dst = stage / "images" / "_rustatt_src" / f"rust_{tex}.png"
        dst.parent.mkdir(parents=True, exist_ok=True)
        frame.save(dst)
        out.append((f"rust_{tex}", dst))
        print(f"   scope overlay {tex} -> mtl_rust_{tex} ({w}x{h}) on {mid}")
    return out
