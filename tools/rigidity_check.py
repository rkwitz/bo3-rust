"""Animated rigidity check: do our viewmodel parts stay attached the way Rust's do?

For every gun and every built anim (vm_<gun>_*.xanim_bin), each Rust gun bone's pose relative to its Rust parent
bone, per frame. Where Rust's own clip keeps that joint's offset fixed (a rigid joint: hinges, sights, clips sitting
in the gun), ours must too: the spread (max distance from the first frame) of our child-in-parent offset over the
anim is reported, and joints that drift more than --tol inches (default 0.1) are flagged. Rust's own offsets are
read from the Avatar (rest) and the clips (any joint the clip translates is skipped: it really moves).

Also, ADS anims: any arm/hand vertex nearer than BO3's viewmodel near plane (--near inches) at the last ADS frame.

    python tools/rigidity_check.py [guns...] [--models DIR] [--tol 0.1]
"""
from __future__ import annotations

import argparse
import glob
import json
import sys
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))
import unity_anim as U  # noqa: E402
import xbin  # noqa: E402
from rust_viewmodel import pose_mat, compose, invert  # noqa: E402
from hip_truth_check import bo3_world, one  # noqa: E402


def rust_moving_joints(g: str) -> tuple[dict, set]:
    """{leaf: parent leaf} of the gun Avatar, and the leaves whose LOCAL position any of the gun's clips animate."""
    w = json.loads((REPO / "mod" / "weapons" / f"{g}.json").read_text())
    ra = w["rust_anims"]; ref = REPO / "reference" / "rust" / w["rust_weapon"]
    gav = U.load_avatar(one(str(ref / ra["gun_avatar"])))
    paths = [p for p in U.world_matrices(U.default_pose(gav)) if p]
    parent = {p.split("/")[-1]: (p.split("/")[-2] if "/" in p else None) for p in paths}
    moving = set()
    clips = {a.get("clip") for a in ra.get("anims", []) if a.get("clip")}
    for c in clips:
        cp = one(str(ref / ra.get("clips_dir", "anims") / c)) or one(str(ref / c))
        if not cp:
            continue
        fr, _ = U.sample(U.load_clip(cp), gav)
        if not fr:
            continue
        for p in paths:
            ts = [np.array(f[p][0]) for f in fr if p in f]
            if ts and max(np.linalg.norm(t - ts[0]) for t in ts) > 1e-4:
                moving.add(p.split("/")[-1])
    return parent, moving


def check_gun(models: Path, g: str, tol: float, near: float):
    d = models / g
    sk = xbin.read_xmodel(d / f"{g}_skeleton.xmodel_bin")
    names = [b["name"] for b in sk["bones"]]
    parent, moving = rust_moving_joints(g)
    pairs = [(c, p) for c, p in parent.items() if p and ("rs_" + c) in names and ("rs_" + p) in names and c not in moving]
    bad = []
    worst = 0.0
    for an in sorted(d.glob(f"vm_{g}_*.xanim_bin")):
        a = xbin.read_xanim(an)
        if len(a["frames"]) < 2 or "drop_instant" in an.stem:
            continue
        rel = {pr: [] for pr in pairs}
        for fi in range(len(a["frames"])):
            W = bo3_world(sk, [(a, fi)])
            for c, p in pairs:
                r = compose(invert(W["rs_" + p]), W["rs_" + c])
                rel[(c, p)].append(np.array(r[1]))
        for (c, p), ts in rel.items():
            sp = max(np.linalg.norm(t - ts[0]) for t in ts)
            worst = max(worst, sp)
            if sp > tol:
                bad.append((an.stem[len(f"vm_{g}_"):], c, p, sp))
    # ADS: the nearest arm/hand vertex at full ADS (idle + ads_up's last frame, as BO3 layers them)
    ads_near = None
    up = d / f"vm_{g}_ads_up.xanim_bin"
    if up.exists():
        vm = xbin.read_xmodel(d / f"{g}_view.xmodel_bin")
        a_up = xbin.read_xanim(up)
        W = bo3_world(sk, [(xbin.read_xanim(d / f"vm_{g}_idle.xanim_bin"), 0), (a_up, len(a_up["frames"]) - 1)])
        vb = [pose_mat(b) for b in vm["bones"]]; vn = [b["name"] for b in vm["bones"]]
        arm = ("hand", "arm", "ulna", "clav", "thumb", "index", "middle", "ring", "little", "finger")
        dmin = 1e9
        for v in vm["verts"]:
            bi = max(v["weights"], key=lambda x: x[1])[0]
            n = vn[bi]
            if not (n.startswith("rs_") and any(k in n.lower() for k in arm)) or n not in W:
                continue
            m = compose(W[n], invert(vb[bi]))
            x = sum(m[0][0][j] * v["offset"][j] for j in range(3)) + m[1][0]
            dmin = min(dmin, x)
        ads_near = dmin if dmin < 1e9 else None
    return {"gun": g, "pairs": len(pairs), "worst": worst, "bad": sorted(bad, key=lambda x: -x[3]), "ads_arm_min_depth": ads_near}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("guns", nargs="*")
    ap.add_argument("--models", type=Path, default=None)
    ap.add_argument("--tol", type=float, default=0.1)
    ap.add_argument("--near", type=float, default=1.0)
    ap.add_argument("--json", type=Path, default=None)
    a = ap.parse_args()
    if a.models is None:
        import doctor
        env = doctor.load_env()
        a.models = Path(doctor.find_game(env, "BO3_DIR", "Call of Duty Black Ops III", "BlackOps3.exe")) / "mods" / "bo3_rust" / "model_export"
    guns = a.guns or sorted(Path(p).name for p in glob.glob(str(a.models / "rust_*")))
    rows = []
    for g in guns:
        try:
            r = check_gun(a.models, g, a.tol, a.near)
        except Exception as e:  # noqa: BLE001
            print(f"{g:15s} skipped: {e}")
            continue
        rows.append(r)
        top = ", ".join(f"{an}:{c}<-{p} {sp:.2f}" for an, c, p, sp in r["bad"][:4])
        an = r.get("ads_arm_min_depth")
        print(f"{g:15s} rigid joints {r['pairs']:3d}  worst drift {r['worst']:.3f} in  over {a.tol}: {len(r['bad']):3d}  "
              f"ADS arm min depth {an if an is None else round(an, 2)} in{' NEAR' if an is not None and an < a.near else ''}  {top}")
    if a.json:
        a.json.write_text(json.dumps(rows, indent=1, default=float))
    return 0


if __name__ == "__main__":
    sys.exit(main())
