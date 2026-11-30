"""CHALKHIDE28: hide the stock wall-buy chalk outline of every BO3 gun the mod replaces, by editing the Mod Tools.

Why: the mod draws its own Rust outline on each wall (tools/chalk_art.py). The old BO3 outline is a decal whose image,
i_t7_zm_chalk_buy_<gun>_c, the mod can override in its fastfile, but the Mod Tools' own texture_assets/t7_zombies.gdt
defines that image name too, and the linker takes the stock entry over the mod's (gdtdb "Duplicate 'image' asset").
So this tool points those stock entries (only the ones of BO3 guns with a Rust replacement, mod/chalk_map.json +
mod/weapon_map.json) at a fully transparent image of the same size, saved next to the stock chalk images. Nothing
else in the GDT changes. tools/build.py then zones those image names, and the mod's copy (the blank) wins in game.

    python tools/modtools_chalk_blank.py --status            what is applied
    python tools/modtools_chalk_blank.py --apply              edit (keeps t7_zombies.gdt.bo3_rust_orig once)
    python tools/modtools_chalk_blank.py --restore            put the original GDT back
    --also "<other BO3 folder>"                              a second Mod Tools install gdtdb also scans

Run --apply once per machine before building (SETUP.md). The game must not be running a build at the time.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
GDT_REL = Path("texture_assets") / "t7_zombies.gdt"
TEX_DIR = Path("texture_assets") / "t7_materials_zombie"
BLANK = "bo3_rust_chalk_blank_{w}x{h}.tif"


def replaced_chalks() -> dict[str, str]:
    """{chalk name: BO3 gun} for every chalk whose BO3 gun has a Rust replacement."""
    chalk = json.loads((REPO / "mod" / "chalk_map.json").read_text())["chalk"]
    bo3 = json.loads((REPO / "mod" / "weapon_map.json").read_text()).get("bo3_weapons", {})
    return {c: v["bo3"] for c, v in chalk.items() if (bo3.get(v["bo3"]) or {}).get("rust")}


def entry_span(text: str, name: str):
    m = re.search(r'\n\t"' + re.escape(name) + r'" \( "image\.gdf" \)\r?\n\t\{', text)
    if not m:
        return None
    end = text.index("\n\t}", m.end())
    return m.start(), end


def plan(game: Path):
    """[(chalk, image name, stock baseImage, blank file, size)] for the replaced chalks this install defines."""
    from PIL import Image
    text = (game / GDT_REL).read_bytes().decode("latin-1")  # keep the CRLF line ends
    out = []
    for chalk in sorted(replaced_chalks()):
        img = f"i_t7_zm_chalk_buy_{chalk}_c"
        sp = entry_span(text, img)
        if not sp:
            continue
        stock_tif = game / TEX_DIR / f"t7_zm_chalk_buy_{chalk}_c.tif"
        size = Image.open(stock_tif).size if stock_tif.exists() else (1024, 512)
        out.append((chalk, img, sp, BLANK.format(w=size[0], h=size[1]), size))
    return text, out


def status(game: Path) -> list[str]:
    text, items = plan(game)
    rows = []
    for chalk, img, (a, b), blank, size in items:
        applied = blank in text[a:b]
        rows.append(f"   {img}: {'blank' if applied else 'stock'} ({size[0]}x{size[1]})")
    return rows


def apply(game: Path) -> None:
    from PIL import Image
    gdt = game / GDT_REL
    orig = gdt.with_name(gdt.name + ".bo3_rust_orig")
    if not orig.exists():
        shutil.copy2(gdt, orig)
    text, items = plan(game)
    for chalk, img, (a, b), blank, size in reversed(items):  # back to front: spans stay valid
        tif = game / TEX_DIR / blank
        if not tif.exists():
            Image.new("RGBA", size, (0, 0, 0, 0)).save(tif, compression="tiff_lzw")
        block = text[a:b]
        new = re.sub(r'("baseImage" ")[^"]*(")', lambda m_: m_.group(1) + "texture_assets\\\\t7_materials_zombie\\\\"
                     + blank + m_.group(2), block, count=1)
        text = text[:a] + new + text[b:]
    gdt.write_text(text, encoding="latin-1", newline="")
    print(f"{game.name}: {len(items)} stock chalk images point at a blank ({', '.join(c for c, *_ in items)})")


def restore(game: Path) -> None:
    gdt = game / GDT_REL
    orig = gdt.with_name(gdt.name + ".bo3_rust_orig")
    if not orig.exists():
        print(f"{game.name}: nothing to restore (no {orig.name})")
        return
    shutil.copy2(orig, gdt)
    print(f"{game.name}: {GDT_REL} restored")


def main() -> int:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import doctor
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--apply", action="store_true")
    g.add_argument("--restore", action="store_true")
    g.add_argument("--status", action="store_true")
    ap.add_argument("--also", action="append", default=[], help="another Black Ops III folder gdtdb scans")
    a = ap.parse_args()
    env = doctor.load_env()
    bo3 = doctor.find_game(env, "BO3_DIR", "Call of Duty Black Ops III", "BlackOps3.exe")
    if not bo3:
        raise SystemExit("BO3 not found. Run python tools/doctor.py")
    for game in [Path(bo3)] + [Path(x) for x in a.also]:
        if not (game / GDT_REL).exists():
            print(f"{game}: no {GDT_REL}, skipped")
            continue
        if a.apply:
            apply(game)
        elif a.restore:
            restore(game)
        print("\n".join([f"{game}:"] + status(game)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
