"""Build the bo3-rust mod into <BO3_DIR>\\mods\\<MOD_NAME>\\ and link it with the Mod Tools.

Usage:
    python tools/build.py                 # convert + stage + copy + gdtdb + link
    python tools/build.py --no-link       # everything up to the copy into mods\\ (no Mod Tools run)
    python tools/build.py --only-weapon rust_sar

Needs: .env or Steam autodetect for BO3 (with Mod Tools) and Rust, Blender (BLENDER_EXE or default install),
Python with Pillow, and the Rust extraction for each weapon (python tools/extract_rust.py --weapon <w>).

What it does, per weapon in mod/weapons/*.json:
  1. Rust textures (reference/rust/<w>/textures) -> BO3 .tif images (colour, normal, gloss, spec, occlusion).
  2. Rust viewmodel FBX -> <xmodel>.xmodel_bin via Blender + tools/blender_rust_viewmodel.py, lined up with
     the AP9 (Kuda) so the stock AP9 viewmodel anims hold it. Alignment is measured from your Mod Tools files.
  3. A GDT made by cloning the stock entries named in the JSON from your Mod Tools install
     (weapon, attachment, xmodel, material, images) and applying our overrides.
Then it copies mod/zone_source (and scripts/gamedata when they exist) plus the generated files into
<BO3_DIR>\\mods\\<MOD_NAME>\\, runs gdtdb /update and linker_modtools.exe with the TA_* environment the
Mod Tools Launcher uses (set for these processes only), and writes logs to build/logs/.
It writes only inside build/, reference/ and <BO3_DIR>\\mods\\<MOD_NAME>\\ (plus the Mod Tools' own caches:
gdtdb\\gdt.db and share\\assetconvert, which the launcher also updates). It never starts the game.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import doctor  # noqa: E402
import xbin  # noqa: E402

REPO = doctor.REPO
MOD_SRC = REPO / "mod"
BUILD = REPO / "build"
LOGS = BUILD / "logs"

BLOCK_RE = re.compile(r'^\t"([^"]+)" ([(\[]) "([^"]+)" [)\]]\s*$')
FIELD_RE = re.compile(r'^\t\t"([^"]+)" "(.*)"\s*$')


# ------------------------------------------------------------------ GDT text
def parse_gdt(path: Path) -> dict[str, dict]:
    """{entry name: {"kind": "(" or "[", "type": gdf or parent, "fields": {k: v}}} (insertion ordered)."""
    entries, cur = {}, None
    for line in path.read_text(encoding="latin-1").splitlines():
        m = BLOCK_RE.match(line)
        if m:
            cur = {"kind": m.group(2), "type": m.group(3), "fields": {}}
            entries[m.group(1)] = cur
            continue
        f = FIELD_RE.match(line)
        if f and cur is not None:
            cur["fields"][f.group(1)] = f.group(2)
    return entries


def gdt_text(entries: list[tuple[str, str, dict]]) -> str:
    out = ["{"]
    for name, gdf, fields in entries:
        out += [f'\t"{name}" ( "{gdf}" )', "\t{"]
        out += [f'\t\t"{k}" "{v}"' for k, v in sorted(fields.items(), key=lambda kv: kv[0].lower())]
        out.append("\t}")
    out.append("}")
    return "\r\n".join(out) + "\r\n"


def gdt_path(p: str) -> str:
    """GDT strings escape backslashes, so a Windows path is written with doubled ones (as the stock GDTs do)."""
    return p.replace("\\", "\\\\")


def clone(entries: dict, name: str, overrides: dict, what: str) -> dict:
    if name not in entries:
        raise SystemExit(f"{what}: stock entry '{name}' not found")
    e = entries[name]
    if e["kind"] != "(":
        raise SystemExit(f"{what}: '{name}' is a derived entry; pick its base entry")
    fields = dict(e["fields"])
    unknown = [k for k in overrides if not k.startswith("_") and k not in fields]
    if unknown:
        print(f"   note: {what} adds fields the stock entry doesn't have: {', '.join(unknown)}")
    fields.update({k: v for k, v in overrides.items() if not k.startswith("_")})
    return fields


# ------------------------------------------------------------------ helpers
def run(cmd: list[str], log: Path, env=None, cwd=None, timeout=3600) -> int:
    LOGS.mkdir(parents=True, exist_ok=True)
    print("   $ " + " ".join(f'"{c}"' if " " in str(c) else str(c) for c in cmd))
    with open(log, "w", encoding="utf-8", errors="replace") as fh:
        p = subprocess.run([str(c) for c in cmd], stdout=fh, stderr=subprocess.STDOUT, env=env, cwd=cwd, timeout=timeout)
    print(f"   exit {p.returncode}, log {log.relative_to(REPO)}")
    return p.returncode


def find_blender(env: dict) -> Path:
    b = env.get("BLENDER_EXE") or shutil.which("blender")
    if not b and sys.platform == "win32":
        hits = sorted(Path(r"C:\Program Files\Blender Foundation").glob("Blender*/blender.exe"))
        b = str(hits[-1]) if hits else None
    if not b or not Path(b).exists():
        raise SystemExit("Blender not found; set BLENDER_EXE in .env")
    return Path(b)


def material_stats(model: dict, mat_name: str):
    idx = next((m["index"] for m in model["materials"] if m["name"] == mat_name), None)
    if idx is None:
        raise SystemExit(f"material {mat_name} not in reference model")
    pts = [model["verts"][c["vert"]]["offset"] for f in model["faces"] if f["material"] == idx for c in f["corners"]]
    ctr = [sum(p[i] for p in pts) / len(pts) for i in range(3)]
    mn = [min(p[i] for p in pts) for i in range(3)]
    mx = [max(p[i] for p in pts) for i in range(3)]
    return ctr, mn, mx


def bone_pose(model: dict, name: str) -> dict:
    b = next((b for b in model["bones"] if b["name"].lower() == name.lower()), None)
    if b is None:
        raise SystemExit(f"bone {name} not found")
    return {k: list(b[k]) for k in ("offset", "x", "y", "z")}


# ------------------------------------------------------------------ steps
def convert_textures(w: dict, ref: Path, out: Path) -> dict[str, dict[str, str]]:
    """Returns {material key: {map letter: tif path}}."""
    from PIL import Image
    tex_dir = ref / "textures"
    out.mkdir(parents=True, exist_ok=True)
    result = {}
    for key, prefix in w["textures"].items():
        if key.startswith("_"):
            continue
        def find(suffix):
            hits = sorted(tex_dir.glob(f"{prefix}_{suffix} @*.png")) or sorted(tex_dir.glob(f"{prefix}_{suffix}*.png"))
            return hits[0] if hits else None
        bc, nrm, sg, ao = find("bc"), find("nrm"), find("sg"), find("ao")
        if not bc:
            raise SystemExit(f"no {prefix}_bc texture in {tex_dir}; run tools/extract_rust.py first")
        maps = {}
        base = f"{w['name']}_{key}"
        def save(img, letter):
            p = out / f"{base}_{letter}.tif"
            img.save(p, compression="tiff_lzw")
            maps[letter] = p
        save(Image.open(bc).convert("RGB"), "c")
        if nrm:
            save(Image.open(nrm).convert("RGB"), "n")
        if sg:
            im = Image.open(sg).convert("RGBA")
            save(im.convert("RGB"), "s")
            save(im.getchannel("A"), "g")
        if ao:
            save(Image.open(ao).convert("RGB").getchannel("R"), "o")
        result[key] = {k: str(v) for k, v in maps.items()}
        print(f"   {base}: {', '.join(sorted(maps))}")
    return result


def build_weapon(w: dict, bo3: Path, mod_name: str, stage: Path, blender: Path) -> str:
    name = w["name"]
    ref = REPO / "reference" / "rust" / w["rust_weapon"]
    if not (ref / "weapon_data.json").exists():
        raise SystemExit(f"{ref} missing. Run: python tools/extract_rust.py --weapon {w['rust_weapon']}")
    vm = w["viewmodel"]
    print(f"[{name}] textures")
    tex = convert_textures(w, ref, stage / "images" / name)

    print(f"[{name}] measuring the AP9 for alignment")
    al = vm["align_to"]
    ap9 = xbin.read_xmodel(bo3 / al["model"])
    trig, _, _ = material_stats(ap9, al["trigger_material"])
    _, bmn, bmx = material_stats(ap9, al["barrel_material"])
    align = {"trigger": [trig[0], 0.0, trig[2]], "bore_z": (bmn[2] + bmx[2]) / 2}
    fixed = {tag: bone_pose(xbin.read_xmodel(bo3 / src), tag) for tag, src in vm["anim_bones_from"].items() if not tag.startswith("_")}
    print(f"   trigger x {align['trigger'][0]:.2f} z {align['trigger'][2]:.2f}, bore z {align['bore_z']:.2f}; fixed bones {', '.join(fixed)}")

    print(f"[{name}] viewmodel -> xmodel_bin (Blender)")
    xdir = stage / "model_export" / name
    xdir.mkdir(parents=True, exist_ok=True)
    xout = xdir / f"{vm['xmodel']}.xmodel_bin"  # the linker reads *_bin directly ("XMODEL_EXPORT ... phased out")
    cfg = {"fbx": str(ref / vm["fbx"]), "out": str(xout), "report": str(xdir / f"{vm['xmodel']}.json"),
           "units_per_blender_unit": vm.get("units_per_blender_unit", 3937.0), "align": align,
           "bone_groups": vm["bone_groups"], "fixed_bones": fixed,
           "trigger_group": vm.get("trigger_group", "trigger"), "barrel_mesh": vm.get("barrel_mesh", "barrel"),
           "materials": {k: f"mtl_{name}_{v}" for k, v in vm["materials"].items()}}
    cfg_path = BUILD / f"{name}_viewmodel.json"
    cfg_path.write_text(json.dumps(cfg, indent=2))
    rc = run([blender, "-b", "--factory-startup", "--python", REPO / "tools" / "blender_rust_viewmodel.py", "--", cfg_path],
             LOGS / f"{name}_blender.log")
    if rc != 0 or not xout.exists() or "XMODEL_OK" not in (LOGS / f"{name}_blender.log").read_text(errors="replace"):
        raise SystemExit(f"Blender conversion failed, see build/logs/{name}_blender.log")
    errs = xbin.check_xmodel(xbin.read_xmodel(xout))
    if errs:
        raise SystemExit("exported model failed checks: " + "; ".join(errs))

    print(f"[{name}] GDT")
    base = w["base"]
    wgdt = parse_gdt(bo3 / base["weapon_gdt"])
    mgdt = parse_gdt(bo3 / base["model_gdt"])
    mod_rel = f"mods\\{mod_name}"
    out_entries = []
    # xmodel
    xm = clone(mgdt, base["model_entry"], {"filename": gdt_path(f"..\\{mod_rel}\\model_export\\{name}\\{xout.name}")}, "xmodel")
    out_entries.append((vm["xmodel"], "xmodel.gdf", xm))
    # images + materials
    map_field = {"c": "colorMap", "n": "normalMap", "g": "cosinePowerMap", "s": "specColorMap", "o": "occMap"}
    for key, maps in tex.items():
        mat_over = {f: "" for f in map_field.values()}
        for letter, path in maps.items():
            img_name = f"i_{name}_{key}_{letter}"
            rel = Path(path).relative_to(stage)
            img = clone(mgdt, base["image_entries"][letter], {"baseImage": gdt_path(f"{mod_rel}\\{str(rel).replace('/', chr(92))}")}, "image")
            out_entries.append((img_name, "image.gdf", img))
            mat_over[map_field[letter]] = img_name
        out_entries.append((f"mtl_{name}_{key}", "material.gdf", clone(mgdt, base["material_entry"], mat_over, "material")))
    # attachment + weapon
    out_entries.append((f"au_{name}_none", "attachmentunique.gdf", clone(wgdt, base["attachment_entry"], {}, "attachment")))
    wf = clone(wgdt, base["weapon_entry"], w["fields"], "weapon")
    out_entries.append((w["asset"], wgdt[base["weapon_entry"]]["type"], wf))
    gdir = stage / "source_data"
    gdir.mkdir(parents=True, exist_ok=True)
    (gdir / f"{name}.gdt").write_text(gdt_text(out_entries), encoding="latin-1", newline="")
    print(f"   {len(out_entries)} entries -> source_data/{name}.gdt")
    return w["asset"]


def main() -> int:
    ap = argparse.ArgumentParser(description="Build and link the bo3-rust mod")
    ap.add_argument("--no-link", action="store_true", help="stop after copying into mods\\<MOD_NAME>")
    ap.add_argument("--only-weapon", help="build just this weapon json (name)")
    a = ap.parse_args()

    env = doctor.load_env()
    bo3 = doctor.find_game(env, "BO3_DIR", "Call of Duty Black Ops III", "BlackOps3.exe")
    if not bo3 or not (bo3 / "bin" / "linker_modtools.exe").exists():
        raise SystemExit("BO3 with Mod Tools not found. Run python tools/doctor.py")
    mod_name = env.get("MOD_NAME", "bo3_rust")
    blender = find_blender(env)
    stage = BUILD / "mods" / mod_name
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    print(f"BO3 {bo3}\nmod {mod_name}\nstage {stage}\n")

    for wj in sorted((MOD_SRC / "weapons").glob("*.json")):
        w = json.loads(wj.read_text())
        if a.only_weapon and w["name"] != a.only_weapon:
            continue
        build_weapon(w, bo3, mod_name, stage, blender)

    for sub in ("zone_source", "scripts", "gamedata", "sound"):
        if (MOD_SRC / sub).is_dir():
            shutil.copytree(MOD_SRC / sub, stage / sub, dirs_exist_ok=True)

    dest = bo3 / "mods" / mod_name
    print(f"\n[copy] {stage} -> {dest}")
    dest.mkdir(parents=True, exist_ok=True)
    for sub in ("zone_source", "scripts", "gamedata", "sound", "source_data", "model_export", "images"):
        if (dest / sub).exists():
            shutil.rmtree(dest / sub)  # only folders this build owns
        if (stage / sub).exists():
            shutil.copytree(stage / sub, dest / sub)
    if a.no_link:
        print("done (--no-link)")
        return 0

    tenv = dict(os.environ)
    root = str(bo3) + "\\"
    tenv.update({"TA_GAME_PATH": root, "TA_TOOLS_PATH": root, "TA_LOCAL_ASSET_CACHE": root + "share\\assetconvert\\"})
    print("\n[gdtdb] /update")
    rc = run([bo3 / "gdtdb" / "gdtdb.exe", "/update"], LOGS / "gdtdb.log", env=tenv, cwd=bo3 / "gdtdb")
    if rc != 0:
        print("   gdtdb returned non-zero; see build/logs/gdtdb.log")
    print("\n[linker]")
    # One zone per linker call (the linker refuses several). -modsource is a flag; the zone name follows it.
    zones = [z.stem for z in sorted((stage / "zone_source").glob("*.zone"))]
    rc = 0
    for z in zones:
        log = LOGS / f"linker_{z}.log"
        r = run([bo3 / "bin" / "linker_modtools.exe", "-language", "english", "-fs_game", mod_name, "-modsource", z],
                log, env=tenv, cwd=bo3 / "bin")
        rc = rc or r
        lines = log.read_text(errors="replace").splitlines()
        errs = [ln for ln in lines if "ERROR" in ln.upper()]
        print("\n".join("   | " + ln for ln in (errs[:25] or lines[-12:])))
    ffs = sorted(dest.rglob("*.ff"))
    print(f"\nlinker exit {rc}; fastfiles in mods\\{mod_name}: {', '.join(f.name for f in ffs) or 'none'}")
    return 0 if rc == 0 and ffs else 1


if __name__ == "__main__":
    sys.exit(main())
