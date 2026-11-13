"""Draft mod/weapons/<name>.json for a Rust melee weapon (held, swung with fire) from its extraction, using the
Combat Knife pilot (mod/weapons/rust_knife.json) as the template.

    python tools/new_melee.py rust_hatchet            draft one (name from mod/weapon_map.json rust_melee)
    python tools/new_melee.py --all                   every rust_melee entry that's extracted and has no JSON yet
    python tools/new_melee.py rust_hatchet --force    overwrite an existing JSON

The viewmodel, materials and textures come from tools/new_weapon.py's draft (same Rust prefab chain); this adds what
a melee weapon needs instead of gun parts: swing / second swing / deploy / holster / admire clips, Rust's attack
rate as fireTime, the "melee" block build.py turns into the _bo3_rust_melee.gsc row, and the Rust swing, strike
and deploy sounds. Nothing here is game data: it only writes names and numbers into our own JSON.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import new_weapon as nw  # noqa: E402

TEMPLATE = nw.WEAPONS / "rust_knife.json"


def find_clip(ref: Path, clips: list[dict], vname: str, *names: str) -> str | None:
    """new_weapon.pick_clip, plus rigs whose clips carry the rig name (v_salvaged_axe_attack_1)."""
    c = nw.pick_clip(ref, clips, vname, *names)
    if c:
        return c
    files = {f.name.split(" @")[0] for f in (ref / "anims").glob("*.json")}
    for n in names:
        for real in sorted(files):
            if real.lower().startswith("v_") and real.lower().endswith("_" + n.lower()):
                return real
    return None


def pick_sound(wavs: list[str], rust_ref: str, kind: str) -> tuple[str, list[str]] | None:
    """(stem pattern, variants) for Rust's first-person <tool>-<kind>[-N] sounds, the set named most like the tool.
    Third-person (-3p), soft and muted variants are left out; the -3p set is the fallback for the swing."""
    sets = {}
    for w in wavs:
        m = re.match(rf"^(.*-{kind})(?:-0?(\d+))?(-3p)?$", w)
        if not m or "soft" in w or "muted" in w:
            continue
        sets.setdefault((m.group(1), bool(m.group(3))), []).append((m.group(2), w))
    if not sets:
        return None
    key = max(sets, key=lambda k: (not k[1], nw.sim(k[0].rsplit("-", 1)[0], rust_ref)))
    base, third = key
    items = sorted(sets[key], key=lambda x: x[1])
    if len(items) == 1 or any(n is None for n, _ in items):
        return items[0][1], ["1"]
    # numbered set: keep the file's own digits (salvaged-cleaver-swing-01 vs salvaged-axe-attack-1)
    pat = re.sub(r"\d+(-3p)?$", "{n}", items[0][1]) + ("-3p" if third else "")
    return pat, [re.search(r"(\d+)(-3p)?$", w).group(1) for _, w in items]


def draft(name: str, wmap: dict, template: dict) -> tuple[dict, list[str]]:
    info = wmap["rust_melee"][name]
    ref = nw.RUST / info["rust_ref"]
    data = json.loads((ref / "weapon_data.json").read_text(encoding="utf-8"))
    s = data.get("summary") or {}
    if s.get("kind") != "melee":
        raise SystemExit(f"kind {s.get('kind')}, not melee")
    # new_weapon's draft for the viewmodel/materials/textures (it wants a rust_guns entry)
    gm = dict(wmap, rust_guns=dict(wmap["rust_guns"], **{name: {"rust_ref": info["rust_ref"], "display": info["display"],
                                                                  "class": "special", "in_box": info.get("in_box", True)}}))
    base, notes = nw.draft(name, gm, json.loads(nw.TEMPLATE.read_text(encoding="utf-8")))
    notes = [n for n in notes if not n.startswith("BLOCKER Rust anim clips missing")
             and not n.startswith("BLOCKER no '*-gunshot")]
    vname = base["rust_anims"]["gun_fbx"].split("/")[-2]
    clips = json.loads((ref / "clips.json").read_text(encoding="utf-8")) if (ref / "clips.json").exists() else []
    fc = lambda *n: find_clip(ref, clips, vname, *n)  # noqa: E731
    c_idle = fc("idle")
    c_fire = fc("attack-1", "attack1", "attack_1", "slash-1", "attack")
    c_fire2 = fc("attack-2", "attack2", "attack_2", "slash-2")
    c_deploy = fc("deploy")
    c_holster = fc("holster")
    c_admire = fc("admire")
    missing = [n for n, c in (("idle", c_idle), ("attack", c_fire), ("deploy", c_deploy)) if not c]
    if missing:
        raise SystemExit(f"clips missing: {', '.join(missing)} (run extract_rust.py --controllers {info['rust_ref']})")
    if "Strike" not in _events(ref, c_fire):
        notes.append(f"CHECK {c_fire} has no Strike event: the hit lands at 40% of the clip")

    out = json.loads(json.dumps(template))
    ra = out["rust_anims"]
    for k in ("hands_fbx", "gun_fbx", "hands_avatar", "gun_avatar", "gun_body_bone", "barrel_mesh"):
        ra[k] = base["rust_anims"][k]
    anims = [{"name": "idle", "clip": c_idle}, {"name": "fire", "clip": c_fire}, {"name": "raise", "clip": c_deploy}]
    gdt = {"idleAnim": "idle", "emptyIdleAnim": "idle", "fireAnim": "fire", "lastShotAnim": "fire",
           "adsFireAnim": "fire", "adsLastShotAnim": "fire", "raiseAnim": "raise", "firstRaiseAnim": "raise",
           "emptyRaiseAnim": "raise", "dropAnim": "drop", "emptyDropAnim": "drop"}
    if c_fire2:
        anims.append({"name": "fire2", "clip": c_fire2})
        gdt["adsFireAnim"] = gdt["adsLastShotAnim"] = "fire2"
    if c_holster:
        anims.append({"name": "drop", "clip": c_holster})
    else:  # no Rust holster: the same 8-frame swing-down the guns use
        anims.append({"name": "drop", "type": "pose_raise", "frames": 8, "reverse": True})
    if c_admire:
        anims.append({"name": "inspect", "clip": c_admire})
    ra["anims"] = anims
    ra["gdt_anims"] = gdt
    ra["_comment"] = f"Drafted by tools/new_melee.py from reference/rust/{info['rust_ref']} ({vname})."

    out["viewmodel"] = base["viewmodel"]
    out["textures"] = base["textures"]
    out["texture_tuning"] = base.get("texture_tuning", out.get("texture_tuning"))
    f = out["fields"]
    rd = float(s.get("repeatDelay_s") or 1.0)
    dd = float(s.get("deployDelay_s") or 1.0)
    f.update({"displayName": f"BO3_RUST_{name.upper()}", "gunModel": f"{name}_view", "ammoName": name, "clipName": name,
              "fireType": "Full Auto" if s.get("automatic") else "Single Shot", "fireTime": f"{rd:g}",
              "lastFireTime": f"{rd:g}", "raiseTime": f"{dd:g}", "firstRaiseTime": f"{dd:g}", "emptyRaiseTime": f"{dd:g}"})

    # sounds: Rust's swing (fire), strike (played by the script on a hit) and deploy (raise)
    wavs = nw.wav_stems(ref)
    snd = {}
    sw = pick_sound(wavs, info["rust_ref"], "attack") or pick_sound(wavs, info["rust_ref"], "swing")
    if sw:
        snd["fire"] = {"variants": sw[1], "layers": [[sw[0], 0, 1.0]]}
    else:
        notes.append("CHECK no swing sound (no *-attack / *-swing WAV)")
    simple = {}
    st = pick_sound(wavs, info["rust_ref"], "strike")
    if st:
        simple["strike"] = [st[0].format(n=st[1][0])]
    dep = sorted(w for w in wavs if w.endswith("-deploy-3p") or w == "deploy")
    if dep:
        simple["raise"] = simple["first_raise"] = [dep[0]]
    if simple:
        snd["simple"] = simple
    if snd.get("fire"):
        out["sounds"] = snd
    else:
        out.pop("sounds", None)
    out["melee"] = dict(out["melee"])

    out.update({"_comment": f"Rust {info['display']} as a held BO3 melee weapon. Drafted by tools/new_melee.py from "
                f"reference/rust/{info['rust_ref']} (Rust: {s.get('damage')} dmg, {rd:g} s per swing, "
                f"{s.get('range_m')} m reach, {s.get('attack_radius_m')} m radius). Tune in game.",
                "name": name, "asset": f"{name}_zm", "rust_weapon": info["rust_ref"],
                "zm": {"cost": 500, "walls": [], "in_box": bool(info.get("in_box")), "vo": "pistol"}})
    out["_draft"] = notes or ["no issues found"]
    return out, notes


def _events(ref: Path, clip: str | None) -> list[str]:
    if not clip:
        return []
    hits = sorted((ref / "anims").glob(clip + ".json")) or sorted((ref / "anims").glob(clip + " @*.json"))
    if not hits:
        return []
    j = json.loads(hits[0].read_text(encoding="utf-8"))
    return [e.get("functionName", "") for e in j.get("m_Events", [])]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("names", nargs="*")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--out", type=Path, default=nw.WEAPONS)
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    wmap = json.loads((nw.REPO / "mod" / "weapon_map.json").read_text(encoding="utf-8"))
    template = json.loads(TEMPLATE.read_text(encoding="utf-8"))
    names = a.names or ([n for n in wmap["rust_melee"] if not n.startswith("_")] if a.all else [])
    for n in names:
        if n not in wmap["rust_melee"]:
            print(f"{n}: not in mod/weapon_map.json rust_melee")
            continue
        dest = a.out / f"{n}.json"
        if dest.exists() and not a.force:
            print(f"{n}: {dest.name} exists (use --force)")
            continue
        try:
            w, notes = draft(n, wmap, template)
        except SystemExit as e:
            print(f"{n}: skipped: {e}")
            continue
        dest.write_text(json.dumps(w, indent=2) + "\n", encoding="utf-8")
        print(f"{n}: wrote {dest.name}  fire {w['rust_anims']['anims'][1]['clip']}, body {w['rust_anims']['gun_body_bone']}, "
              f"sounds {sorted((w.get('sounds') or {}).get('simple', {}))} + {'swing' if w.get('sounds') else 'no swing'}")
        for x in notes:
            print(f"   - {x}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
