"""Generate the bo3-rust test map (usermap zm_rust_test): a flat floor, a wall buy for every Rust gun,
one mystery box, and a shooting range with stationary zombies for testing damage and hit sounds.

Everything here is written from scratch by this script; nothing from the Mod Tools is copied into the repo.
The only thing it reads from your install is the usermap sound zone template (to stay in step with your Mod Tools).

    python tools/make_testmap.py              # write the map + usermap sources into <BO3_DIR>
    python tools/make_testmap.py --out build/testmap   # write them somewhere else (to look at them)

It writes:
    <root>/map_source/zm/zm_rust_test.map                      the Radiant map (generated)
    <root>/usermaps/zm_rust_test/zone_source/zm_rust_test.zone  (copied from testmap/)
    <root>/usermaps/zm_rust_test/scripts/zm/zm_rust_test.gsc/.csc (copied from testmap/)
    <root>/usermaps/zm_rust_test/sound/zoneconfig/zm_rust_test.szc (from your Mod Tools template)

Then compile it with the Mod Tools Launcher (see testmap/README.md): Compile BSP, Light, Link.

Layout (BO3 units, 1 Rust metre = 39.37 units; the floor has a 128-unit grid texture):
    player spawn at (0, 0) facing +x, down the range
    range: zombies at 10, 25, 50 and 100 m straight ahead (+x)
    gallery: behind the spawn (-x), two rows of panels, one wall buy per panel, every Rust gun in mod/weapon_map.json
    mystery box at the far end of the gallery

Wall buys name the Rust gun directly (zombie_weapon_upgrade "rust_<x>"). Guns that aren't built yet are dropped
by bo3_rust_wallbuys::remap() at map start, so new guns appear on this map without recompiling it.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import uuid
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))

MAP = "zm_rust_test"
NS = uuid.UUID("6f1d3c2a-9b7e-4c55-8a0e-b03a5e5717e5")   # stable GUIDs so re-generating gives the same file
METRE = 39.37

# Floor and sky
FLOOR = (-2560.0, 4352.0, -1536.0, 1536.0)   # x0, x1, y0, y1 (top at z = 0)
SKY_PAD = 256.0
SKY_TOP = 2048.0

# Gallery of wall buys (behind the spawn)
GALLERY_X0 = -256.0            # first panel nearest the spawn
PANEL_STEP = 112.0             # panel centre to panel centre
PANEL_W = 88.0
PANEL_H = 112.0
PANEL_T = 8.0
GALLERY_HALF = 224.0           # distance from the aisle centre line to each row's face

DUMMY_METRES = (10, 25, 50, 100)
WALL_MODEL = "wpn_t7_ar_shva_world"   # any stock zm world model; only used for the wall buy trigger size


class Ids:
    def __init__(self) -> None:
        self.n = 0

    def guid(self) -> str:
        self.n += 1
        return "{" + str(uuid.uuid5(NS, str(self.n))).upper() + "}"


def fmt(v: float) -> str:
    return f"{v:g}"


def box_brush(ids: Ids, x0, x1, y0, y1, z0, z1, mat: str, extra: str = "") -> str:
    """An axis-aligned box brush. Face order and winding follow the Mod Tools' own template map."""
    p = lambda x, y, z: f"( {fmt(x)} {fmt(y)} {fmt(z)} )"
    tex = f"{mat} 128 128 0 0 0 0 lightmap_gray 16384 16384 0 0 0 0"
    faces = [
        (p(x0, y0, z0), p(x1, y0, z0), p(x1, y1, z0)),   # bottom
        (p(x0, y0, z0), p(x0, y0, z1), p(x1, y0, z1)),   # -y
        (p(x1, y1, z0), p(x1, y0, z0), p(x1, y0, z1)),   # +x
        (p(x1, y1, z0), p(x1, y1, z1), p(x0, y1, z1)),   # +y
        (p(x0, y1, z1), p(x0, y0, z1), p(x0, y0, z0)),   # -x
        (p(x0, y1, z1), p(x1, y1, z1), p(x1, y0, z1)),   # top
    ]
    body = "".join(f" {a} {b} {c} {tex}\n" for a, b, c in faces)
    return "{\n" + f" guid \"{ids.guid()}\"\n" + extra + body + "}\n"


class MapWriter:
    def __init__(self) -> None:
        self.ids = Ids()
        self.world_brushes: list[str] = []
        self.entities: list[str] = []

    def brush(self, *a, **k) -> None:
        self.world_brushes.append(box_brush(self.ids, *a, **k))

    def ent(self, kv: dict[str, str], brushes: list[str] | None = None) -> None:
        lines = [f"guid \"{self.ids.guid()}\""] + [f"\"{k}\" \"{v}\"" for k, v in kv.items()]
        body = "\n".join(lines) + "\n"
        for i, b in enumerate(brushes or []):
            body += f"// brush {i}\n{b}"
        self.entities.append(body)

    def volume(self, kv: dict[str, str], x0, x1, y0, y1, z0, z1, mat: str) -> None:
        self.ent(kv, [box_brush(self.ids, x0, x1, y0, y1, z0, z1, mat)])

    def text(self) -> str:
        out = ['iwmap 4', '"script_startingnumber" 0', '"000_Global" flags expanded  active', '"The Map" flags expanded ']
        world = {
            "classname": "worldspawn", "lightingquality": "1024", "samplescale": "1",
            "skyboxmodel": "skybox_default_day", "ssi": "default_day", "wsi": "default_day", "fsi": "default",
            "gravity": "800", "lutmaterial": "luts_t7_default", "numOmniShadowSlices": "24", "numSpotShadowSlices": "64",
            "sky_intensity_factor0": "1", "sky_intensity_factor1": "1",
            "state_alias_1": "State 1", "state_alias_2": "State 2", "state_alias_3": "State 3", "state_alias_4": "State 4",
        }
        wl = [f"guid \"{self.ids.guid()}\""] + [f"\"{k}\" \"{v}\"" for k, v in world.items()]
        wtxt = "\n".join(wl) + "\n" + "".join(f"// brush {i}\n{b}" for i, b in enumerate(self.world_brushes))
        out.append("// entity 0\n{\n" + wtxt + "}")
        for i, e in enumerate(self.entities, start=1):
            out.append(f"// entity {i}\n{{\n{e}}}")
        return "\n".join(out) + "\n"


def rust_guns() -> list[str]:
    data = json.loads((REPO / "mod" / "weapon_map.json").read_text(encoding="utf-8"))
    return list(data["rust_guns"].keys())


def build_map(guns: list[str]) -> str:
    m = MapWriter()
    fx0, fx1, fy0, fy1 = FLOOR
    sx0, sx1, sy0, sy1 = fx0 - SKY_PAD, fx1 + SKY_PAD, fy0 - SKY_PAD, fy1 + SKY_PAD

    # flat floor (16 units thick) and a sealed sky box around everything
    m.brush(fx0, fx1, fy0, fy1, -16, 0, "script_floor_ceiling")
    t = 32.0
    m.brush(sx0 - t, sx1 + t, sy0 - t, sy1 + t, -256 - t, -256, "sky")        # under
    m.brush(sx0 - t, sx1 + t, sy0 - t, sy1 + t, SKY_TOP, SKY_TOP + t, "sky")  # over
    m.brush(sx0 - t, sx0, sy0, sy1, -256, SKY_TOP, "sky")
    m.brush(sx1, sx1 + t, sy0, sy1, -256, SKY_TOP, "sky")
    m.brush(sx0 - t, sx1 + t, sy0 - t, sy0, -256, SKY_TOP, "sky")
    m.brush(sx0 - t, sx1 + t, sy1, sy1 + t, -256, SKY_TOP, "sky")

    # player start, spawn points, intermission camera
    m.ent({"classname": "info_player_start", "angles": "0 0 0", "origin": "0 0 40"})
    m.ent({"classname": "script_struct", "angles": "0 0 0", "origin": "0 0 28", "script_int": "2000",
           "script_noteworthy": "start_room", "script_string": "zclassic_start_room zcleansed_start_room zgrief_start_room",
           "target": "initial_spawn_points", "targetname": "player_respawn_point"})
    for i, (x, y) in enumerate([(0, -64), (0, 64), (-64, -64), (-64, 64)]):
        m.ent({"classname": "script_struct", "angles": "0 0 0", "origin": f"{x} {y} 28", "script_int": str(1 + i % 2),
               "script_noteworthy": "initial_spawn", "script_string": "zcleansed_start_room",
               "targetname": "initial_spawn_points"})
    m.ent({"classname": "script_struct", "angles": "15 0 0", "origin": "-384 0 256", "target": "intermission_b",
           "targetname": "intermission"})
    m.ent({"classname": "script_struct", "angles": "15 0 0", "origin": "-383 0 256", "targetname": "intermission_b"})

    # one zone over the whole floor; riser spots out on the range (only used if normal rounds are switched on)
    m.volume({"classname": "info_volume", "script_noteworthy": "player_volume", "target": "start_zone_spawners",
              "targetname": "start_zone"}, fx0, fx1, fy0, fy1, -64, 512, "volume")
    for x, y in [(2400, -1200), (2400, 1200), (3600, 0)]:
        m.ent({"classname": "script_struct", "angles": "0 180 0", "origin": f"{x} {y} 0",
               "script_noteworthy": "riser_location", "script_string": "find_flesh", "targetname": "start_zone_spawners"})
    m.ent({"classname": "script_struct", "origin": "3600 600 0", "script_noteworthy": "dog_location",
           "targetname": "start_zone_spawners"})

    # zombie spawner (the test script spawns the stationary zombies from it)
    m.ent({"classname": "actor_spawner_zm_factory_zombie", "ALERTONSPAWN": "0", "MAKEROOM": "1", "SCRIPT_FORCESPAWN": "1",
           "angles": "0 180 0", "count": "9999", "export": "1", "origin": "3800 -600 8",
           "script_disable_bleeder": "1", "script_forcespawn": "1", "script_noteworthy": "zombie_spawner",
           "SPAWNER": "1", "model": "c_zom_test_body1", "script_dropammo": "1", "spawnflags": "19"})

    # stationary zombies down the range
    for metres in DUMMY_METRES:
        m.ent({"classname": "script_struct", "angles": "0 180 0", "origin": f"{fmt(round(metres * METRE))} 0 0",
               "script_int": str(metres), "targetname": "rust_dummy"})

    # wall buy gallery: north row faces -y, south row faces +y
    half = (len(guns) + 1) // 2
    rows = [(guns[:half], 1), (guns[half:], -1)]   # side: +1 = north (y > 0), -1 = south
    for row, side in rows:
        for i, gun in enumerate(row):
            cx = GALLERY_X0 - i * PANEL_STEP
            face = side * GALLERY_HALF
            y0, y1 = (face, face + PANEL_T) if side > 0 else (face - PANEL_T, face)
            m.brush(cx - PANEL_W / 2, cx + PANEL_W / 2, y0, y1, 0, PANEL_H, "script_wall")
            out_yaw = -90 if side > 0 else 90          # direction a player stands in, seen from the panel
            yaw = (out_yaw - 90) % 360                 # wall buy structs face along local +y
            sy = face - side * 1.0
            tgt = f"rust_wall_{gun}"
            m.ent({"classname": "script_struct", "angles": f"0 {yaw} 0", "origin": f"{fmt(cx)} {fmt(sy)} 56",
                   "target": tgt, "targetname": "weapon_upgrade", "zombie_weapon_upgrade": gun})
            m.ent({"classname": "script_struct", "angles": f"0 {yaw} 0", "origin": f"{fmt(cx)} {fmt(sy)} 54",
                   "model": WALL_MODEL, "targetname": tgt})

    # mystery box at the far end of the gallery, facing back down the aisle (+x)
    end_x = GALLERY_X0 - half * PANEL_STEP - 64
    m.ent({"classname": "misc_prefab", "angles": "0 90 0", "origin": f"{fmt(end_x)} 0 0",
           "model": "_prefabs/zm/zm_core/buyable_magic_box_start.map"})

    # lighting and visibility volumes over everything
    for cls, mat, extra in [
        ("volume_sun", "sun_volume", {"ssi": "default_day", "grid_density": "32", "shadowBiasScale": "1",
                                       "shadowSplitDistance": "2000", "ssi1": "default_day", "streamLighting": "1"}),
        ("umbra_volume", "umbra_volume", {}),
        ("volume_fpstool", "volume_fpstool", {}),
    ]:
        m.volume({"classname": cls, **extra}, sx0, sx1, sy0, sy1, -64, SKY_TOP - 64, mat)
    m.ent({"classname": "reflection_probe", "origin": "0 0 128", "radius": "4096", "ao_power": "2", "ao_range": "16",
           "ao_strength": "1", "blend_maxs": "3 3 3", "blend_mins": "3 3 3", "box": "1", "client_server": "ClientSide",
           "debugColor": "1 1 1", "debug_render_index_x": "64", "exploderFade": "1", "grid_density": "16",
           "high_detail": "1", "in_play_space": "1", "name": "probe", "placement_offset": "72",
           "size_max": "72 72 72", "size_min": "72 72 72"})
    return m.text()


def find_root(args) -> Path:
    if args.out:
        return Path(args.out).resolve()
    import doctor
    bo3 = doctor.find_game(doctor.load_env(), "BO3_DIR", "Call of Duty Black Ops III", "BlackOps3.exe")
    if not bo3:
        raise SystemExit("BO3 not found; set BO3_DIR in .env (see SETUP.md)")
    if not (bo3 / "map_source" / "_prefabs" / "zm" / "zm_core").exists():
        raise SystemExit(f"{bo3}\\map_source\\_prefabs not found; install the Mod Tools (and run tools\\link_modtools.ps1)")
    return bo3


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", help="write here instead of into the BO3 / Mod Tools folder")
    args = ap.parse_args()
    root = find_root(args)
    guns = rust_guns()

    mp = root / "map_source" / "zm" / f"{MAP}.map"
    mp.parent.mkdir(parents=True, exist_ok=True)
    mp.write_text(build_map(guns), encoding="latin-1", newline="\r\n")
    print(f"map: {mp}  ({len(guns)} wall buys, {len(DUMMY_METRES)} stationary zombies, 1 mystery box)")

    um = root / "usermaps" / MAP
    src = REPO / "testmap"
    for rel in (f"zone_source/{MAP}.zone", f"scripts/zm/{MAP}.gsc", f"scripts/zm/{MAP}.csc"):
        dst = um / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src / rel, dst)
        print(f"     {dst}")

    # sound zone: take the Mod Tools' own usermap template so it matches your install
    szc = um / "sound" / "zoneconfig" / f"{MAP}.szc"
    szc.parent.mkdir(parents=True, exist_ok=True)
    tpl = root / "rex" / "templates" / "ZM Mod Level" / "usermaps" / "template" / "sound" / "zoneconfig" / "template.szc"
    if tpl.exists():
        szc.write_text(tpl.read_text(encoding="latin-1").replace('"template"', f'"{MAP}"'), encoding="latin-1")
        print(f"     {szc}")
    else:
        print(f"     (no {tpl}; let the Mod Tools Launcher make the sound zone)")
    print("\nNext: Mod Tools Launcher > zm_rust_test > tick Compile BSP, Light, Link > Build. See testmap/README.md.")
    return 0


if __name__ == "__main__":
    import buildlock  # one build tool at a time (build/.lock)

    with buildlock.hold("make_testmap.py"):
        raise SystemExit(main())
