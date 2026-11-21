"""Decode Unity AnimationClips (as dumped to JSON by AssetStudioModCLI -m jsonDump) into per-frame bone transforms.

Rust's viewmodel clips are generic (non-humanoid) Mecanim clips: m_MuscleClip.m_Clip holds a StreamedClip
(cubic segments, one key per curve change), a DenseClip and a ConstantClip. m_ClipBindingConstant.genericBindings
maps curve indices to (transform path hash, attribute); the Avatar's m_TOS maps path hashes to paths like
"pelvis/spine1/.../r_hand". The Avatar's skeleton pose gives the default (bind) local transforms.

    clip = load_clip("reload @123.json"); avatar = load_avatar("v_sarAvatar @456.json")
    frames = sample(clip, avatar)             # [{path: (t, q, s)}], local, Unity space, 30 fps
    world = world_matrices(frames[0], avatar) # {path: 4x4 list}, Unity space, metres

Pure Python, stdlib only.
"""
from __future__ import annotations

import json
import math
import struct
from pathlib import Path

ATTR_SIZE = {1: 3, 2: 4, 3: 3, 4: 3}  # position, rotation (quaternion), scale, euler


def load_json(path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_clip(path) -> dict:
    return load_json(path)


def load_avatar(path) -> dict:
    return load_json(path)


def _streamed_keys(words: list[int]):
    """StreamedClip data (uint32 words) -> list of (time, [(curve index, (a, b, c, d))])."""
    raw = struct.pack(f"<{len(words)}I", *[w & 0xFFFFFFFF for w in words])
    i, out = 0, []
    while i + 8 <= len(raw):
        t, n = struct.unpack_from("<fI", raw, i); i += 8
        keys = []
        for _ in range(n):
            idx, a, b, c, d = struct.unpack_from("<i4f", raw, i); i += 20
            keys.append((idx, (a, b, c, d)))
        out.append((t, keys))
    return out


class Curve:
    """Piecewise cubic: segment k starts at times[k] with v(dt) = ((a*dt + b)*dt + c)*dt + d."""
    def __init__(self):
        self.times: list[float] = []
        self.coeffs: list[tuple] = []

    def add(self, t, co):
        self.times.append(t); self.coeffs.append(co)

    def eval(self, t: float) -> float:
        ts = self.times
        if not ts:
            return 0.0
        lo, hi = 0, len(ts) - 1
        if t <= ts[0]:
            k = 0
        elif t >= ts[hi]:
            k = hi
        else:
            while lo < hi:  # last segment with start <= t
                mid = (lo + hi + 1) // 2
                if ts[mid] <= t:
                    lo = mid
                else:
                    hi = mid - 1
            k = lo
        a, b, c, d = self.coeffs[k]
        dt = max(0.0, t - ts[k])
        return ((a * dt + b) * dt + c) * dt + d


def bindings_layout(clip: dict) -> list[tuple[int, int, int]]:
    """-> per curve index: (path hash, attribute, component)."""
    out = []
    for b in clip["m_ClipBindingConstant"]["genericBindings"]:
        n = ATTR_SIZE.get(b["attribute"], 1) if b.get("typeID", 4) == 4 else 1
        for comp in range(n):
            out.append((b["path"], b["attribute"], comp))
    return out


def tos(avatar: dict) -> dict[int, str]:
    return {e["Key"]: e["Value"] for e in avatar["m_TOS"]}


def clip_names(clip: dict, avatar: dict) -> dict[int, str]:
    """BINDROOT: path hash -> avatar path for a clip. A hash that matches no avatar path retries CRC32 of each path
    without its first node (v_lr300Avatar nests the rig under "Armature/", its clips bind the paths below it)."""
    names = tos(avatar)
    missing = {h for h, _, _ in bindings_layout(clip)} - names.keys()
    if missing:
        import zlib
        alt = {zlib.crc32(p_.split("/", 1)[1].encode()): p_ for p_ in names.values() if "/" in p_}
        names = {**names, **{h: alt[h] for h in missing if h in alt}}
    return names


def default_pose(avatar: dict) -> dict[str, tuple]:
    """Bind pose from the Avatar skeleton: {path: (t, q, s)} local, Unity space."""
    av = avatar["m_Avatar"]
    names = tos(avatar)
    skel = av["m_AvatarSkeleton"]["data"] if "data" in av["m_AvatarSkeleton"] else av["m_AvatarSkeleton"]
    ids = skel["m_ID"]
    pose = av["m_AvatarSkeletonPose"]["data"] if "data" in av["m_AvatarSkeletonPose"] else av["m_AvatarSkeletonPose"]
    out = {}
    for h, x in zip(ids, pose["m_X"]):
        p = names.get(h)
        if p is None:
            continue
        t, q, s = x["t"], x["q"], x["s"]
        out[p] = ((t["x"], t["y"], t["z"]), (q["x"], q["y"], q["z"], q["w"]), (s["x"], s["y"], s["z"]))
    return out


def sample(clip: dict, avatar: dict, fps: float | None = None) -> tuple[list[dict], float]:
    """-> (frames, fps). Each frame {path: (t, q, s)} local transforms (bind pose where a channel isn't animated)."""
    mc = clip["m_MuscleClip"]
    data = mc["m_Clip"]["data"] if "data" in mc["m_Clip"] else mc["m_Clip"]
    sc, dc, cc = data["m_StreamedClip"], data["m_DenseClip"], data["m_ConstantClip"]
    layout = bindings_layout(clip)
    names = clip_names(clip, avatar)
    fps = fps or float(clip.get("m_SampleRate", 30.0))
    start, stop = float(mc["m_StartTime"]), float(mc["m_StopTime"])
    nframes = max(1, int(round((stop - start) * fps)) + 1)

    n_stream = sc["curveCount"]
    curves = [Curve() for _ in range(n_stream)]
    for t, keys in _streamed_keys(sc["data"]):
        if not math.isfinite(t) or abs(t) > 1e30:
            continue  # sentinel frames
        for idx, co in keys:
            if 0 <= idx < n_stream:
                curves[idx].add(t, co)
    n_dense = dc["m_CurveCount"]
    dense = dc["m_SampleArray"]
    consts = cc["data"]

    def value(ci: int, t: float) -> float:
        if ci < n_stream:
            return curves[ci].eval(t)
        ci -= n_stream
        if ci < n_dense:
            f = min(dc["m_FrameCount"] - 1, max(0, int(round((t - dc["m_BeginTime"]) * dc["m_SampleRate"]))))
            return dense[f * n_dense + ci]
        return consts[ci - n_dense]

    base = default_pose(avatar)
    frames = []
    for fi in range(nframes):
        t = start + fi / fps
        chans: dict[str, dict[int, list]] = {}
        for ci, (h, attr, comp) in enumerate(layout):
            p = names.get(h)
            if p is None:
                continue
            chans.setdefault(p, {}).setdefault(attr, [0.0] * ATTR_SIZE.get(attr, 1))[comp] = value(ci, t)
        fr = {}
        for p, b in base.items():
            tt, qq, ss = b
            c = chans.get(p, {})
            if 1 in c:
                tt = tuple(c[1])
            if 2 in c:
                q = c[2]; n = math.sqrt(sum(x * x for x in q)) or 1.0
                qq = tuple(x / n for x in q)
            elif 4 in c:
                qq = euler_to_quat(c[4])
            if 3 in c:
                ss = tuple(c[3])
            fr[p] = (tt, qq, ss)
        frames.append(fr)
    return frames, fps


def euler_to_quat(e) -> tuple:
    # Unity euler (degrees), applied Z, X, Y
    x, y, z = (math.radians(v) / 2 for v in e)
    cx, sx, cy, sy, cz, sz = math.cos(x), math.sin(x), math.cos(y), math.sin(y), math.cos(z), math.sin(z)
    return (sx * cy * cz + cx * sy * sz, cx * sy * cz - sx * cy * sz, cx * cy * sz - sx * sy * cz, cx * cy * cz + sx * sy * sz)


def trs_matrix(t, q, s) -> list[list[float]]:
    x, y, z, w = q
    r = [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
         [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
         [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]
    return [[r[i][0] * s[0], r[i][1] * s[1], r[i][2] * s[2], t[i]] for i in range(3)] + [[0.0, 0.0, 0.0, 1.0]]


def matmul(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(4)) for j in range(4)] for i in range(4)]


def world_matrices(frame: dict[str, tuple]) -> dict[str, list]:
    """Local transforms keyed by path -> world (animator space) matrices, parents from the paths."""
    out: dict[str, list] = {}
    for p in sorted(frame, key=lambda s: s.count("/")):
        m = trs_matrix(*frame[p])
        parent = p.rsplit("/", 1)[0] if "/" in p else None
        out[p] = matmul(out[parent], m) if parent and parent in out else m
    return out


def resolve_sound(ev: str, stems, es: dict | None = None) -> str | None:
    """RELOADSOUND: the WAV stem a clip event plays: the event name (or its event_sounds mapping) when that WAV
    exists, else the shortest non-3p stem containing the event name (letters/digits, >= 4), else None."""
    import re as _re
    s = (es or {}).get(ev, ev)
    if s in stems:
        return s
    if s.lower().startswith("attack_") and len(s) > 11:  # SLOTSOUND: attack_pumpaction -> pumpaction
        r_ = resolve_sound(s[7:], stems)
        if r_:
            return r_
    n = _re.sub(r"[^a-z0-9]", "", s.lower())
    if len(n) < 4:
        return None
    c = [x for x in stems if n in _re.sub(r"[^a-z0-9]", "", x.lower()) and "3p" not in x.lower()]
    return min(c, key=len) if c else None


def events(clip: dict, sound_defs: dict | None = None) -> list[tuple[float, str]]:
    """(time, name) per clip event. A PlaySoundFirstPerson event with no data string is named after the first WAV
    stem of its SoundDefinition (sound_defs.json: {pathid: [stems]}, extract_rust.py --sound-defs)."""
    out = []
    for e in clip.get("m_Events", []):
        name = (e.get("data") or "").strip()
        if not name and sound_defs and e.get("functionName") == "PlaySoundFirstPerson":
            stems = sound_defs.get(str((e.get("objectReferenceParameter") or {}).get("m_PathID")))
            name = stems[0] if stems else ""
        out.append((float(e["time"]), name or e.get("functionName", "")))
    return out
