"""Read BO3 .xmodel_bin / .xanim_bin and write .xmodel_export / .xanim_export text.

The Mod Tools ship models and anims only as *_bin: "*LZ4*" + uint32 size + one LZ4 block, holding the
binary form of the text export format (each text keyword is a 16-bit chunk id, data 4-byte aligned).
The text writer here produces what export2bin.exe (in BO3_DIR\\bin) turns back into *_bin, which is how
tools/build.py and our tests check it.

    python tools/xbin.py info  <file.xmodel_bin|.xanim_bin>
    python tools/xbin.py totext <file_bin> <out_export>     # e.g. to diff against what we write

Library use: read_xmodel(path) / read_xanim(path) -> dict, write_xmodel_export(model, path),
write_xanim_export(anim, path). Pure Python; uses the lz4 package for speed if it is installed.
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

# chunk ids (16-bit hashes of the text keywords)
COMMENT, MODEL, ANIMATION, VERSION = 0xC355, 0x46C8, 0x7AAC, 0x24D1
NUMBONES, BONE_DEF, BONE_POSE = 0x76BA, 0xF099, 0xDD9A
OFFSET, SCALE, AX_X, AX_Y, AX_Z = 0x9383, 0x1C56, 0xDCFD, 0xCCDC, 0xFCBF
NUMVERTS, NUMVERTS32, VERT, VERT32 = 0x950D, 0x2AEC, 0x8F03, 0xB097
VERT_BONES, VERT_BONE = 0xEA46, 0xF1AB
NUMFACES, TRI, TRI16, NORMAL, COLOR, UV = 0xBE92, 0x562F, 0x6711, 0x89EC, 0x6DD8, 0x1AD4
NUMOBJECTS, OBJECT, NUMMATERIALS, MATERIAL = 0x62AF, 0x87D4, 0xA1B2, 0xA700
# material parameters, in file order, with their payload sizes (after the 4-byte chunk head)
MAT_PARAMS = [("COLOR", 0x6DD8, 4, "B"), ("TRANSPARENCY", 0x6DAB, 16, "f"), ("AMBIENTCOLOR", 0x37FF, 16, "f"),
              ("INCANDESCENCE", 0x4265, 16, "f"), ("COEFFS", 0xC835, 8, "f"), ("GLOW", 0xFE0C, 8, "fi"),
              ("REFRACTIVE", 0x7E24, 8, "if"), ("SPECULARCOLOR", 0x317C, 16, "f"),
              ("REFLECTIVECOLOR", 0xE593, 16, "f"), ("REFLECTIVE", 0x7D76, 8, "if"), ("BLINN", 0x83C7, 8, "f"),
              ("PHONG", 0x5CD2, 4, "f")]
# xanim
NUMPARTS, PART_DEF, FRAMERATE, NUMFRAMES, FRAME, PART_POSE = 0x9279, 0x360B, 0x92D3, 0xB917, 0xC723, 0x745A
NUMKEYS, NOTETRACK = 0x7A6C, 0x1675  # NUMKEYS n, then NOTETRACK + uint32 frame + "name"


# ---------------------------------------------------------------- LZ4
def _lz4_block(src: bytes, size: int) -> bytes:
    try:
        import lz4.block  # type: ignore
        return lz4.block.decompress(src, uncompressed_size=size)
    except ImportError:
        pass
    dst = bytearray()
    i, n = 0, len(src)
    while i < n:
        tok = src[i]; i += 1
        lit = tok >> 4
        if lit == 15:
            while True:
                b = src[i]; i += 1; lit += b
                if b != 255:
                    break
        dst += src[i:i + lit]; i += lit
        if i >= n:
            break
        off = src[i] | (src[i + 1] << 8); i += 2
        m = tok & 15
        if m == 15:
            while True:
                b = src[i]; i += 1; m += b
                if b != 255:
                    break
        m += 4
        start = len(dst) - off
        if off >= m:
            dst += dst[start:start + m]
        else:
            for k in range(m):
                dst.append(dst[start + k])
    return bytes(dst)


def unpack_bin(path) -> bytes:
    raw = Path(path).read_bytes()
    if raw[:5] != b"*LZ4*":
        raise ValueError(f"{path}: not an LZ4 *_bin file")
    size = struct.unpack_from("<I", raw, 5)[0]
    return _lz4_block(raw[9:], size)


# ---------------------------------------------------------------- reader
class _R:
    def __init__(self, d: bytes):
        self.d, self.i = d, 0

    def peek(self) -> int:
        return struct.unpack_from("<H", self.d, self.i)[0]

    def more(self) -> bool:
        return self.i + 2 <= len(self.d)

    def head(self, want=None) -> int:
        cid, small = struct.unpack_from("<HH", self.d, self.i)
        if want is not None and cid != want:
            raise ValueError(f"expected chunk {want:#06x}, got {cid:#06x} at {self.i:#x}")
        self.i += 4
        return small

    def u32(self) -> int:
        v = struct.unpack_from("<I", self.d, self.i)[0]; self.i += 4; return v

    def i32(self) -> int:
        v = struct.unpack_from("<i", self.d, self.i)[0]; self.i += 4; return v

    def f(self, n: int):
        v = struct.unpack_from(f"<{n}f", self.d, self.i); self.i += 4 * n; return v

    def s(self) -> str:
        e = self.d.index(b"\0", self.i)
        v = self.d[self.i:e].decode("latin-1")
        self.i += (e + 1 - self.i + 3) & ~3
        return v

    def vec3(self, want):  # OFFSET / SCALE: chunk head + 3 floats
        self.head(want); return self.f(3)

    def axis(self, want):  # X/Y/Z: int16 x in the head, then int16 y, z
        x = self.head(want)
        y, z = struct.unpack_from("<hh", self.d, self.i); self.i += 4
        return tuple(v / 32767.0 for v in (struct.unpack("<h", struct.pack("<H", x))[0], y, z))

    def comments(self, out: list):
        while self.more() and self.peek() == COMMENT:
            self.head(); out.append(self.s())


def _pose(r: _R) -> dict:
    p = {"offset": r.vec3(OFFSET)}
    if r.peek() == SCALE:
        p["scale"] = r.vec3(SCALE)
    p["x"], p["y"], p["z"] = r.axis(AX_X), r.axis(AX_Y), r.axis(AX_Z)
    return p


def read_xmodel(path) -> dict:
    r = _R(unpack_bin(path))
    m = {"comments": [], "bones": [], "verts": [], "faces": [], "objects": [], "materials": []}
    r.comments(m["comments"])
    r.head(MODEL)
    m["version"] = r.head(VERSION)
    nb = r.head(NUMBONES)
    for _ in range(nb):
        r.head(BONE_DEF)
        idx, parent = r.i32(), r.i32()
        m["bones"].append({"index": idx, "parent": parent, "name": r.s()})
    for _ in range(nb):
        b = r.head(BONE_POSE)
        m["bones"][b].update(_pose(r))
    if r.peek() == NUMVERTS32:
        r.head(); nv = r.u32()
    else:
        nv = r.head(NUMVERTS)
    for _ in range(nv):
        if r.peek() == VERT32:
            r.head(); vi = r.u32()
        else:
            vi = r.head(VERT)
        off = r.vec3(OFFSET)
        weights = []
        for _ in range(r.head(VERT_BONES)):
            bi = r.head(VERT_BONE)
            weights.append((bi, r.f(1)[0]))
        m["verts"].append({"index": vi, "offset": off, "weights": weights})
    r.head(NUMFACES); nf = r.u32()
    for _ in range(nf):
        if r.peek() == TRI16:
            r.head(); obj, mat = struct.unpack_from("<HH", r.d, r.i); r.i += 4
        else:
            small = r.head(TRI); obj, mat = small & 0xFF, small >> 8
        corners = []
        for _ in range(3):
            if r.peek() == VERT32:
                r.head(); vi = r.u32()
            else:
                vi = r.head(VERT)
            nx = r.head(NORMAL)
            ny, nz = struct.unpack_from("<hh", r.d, r.i); r.i += 4
            normal = tuple(v / 32767.0 for v in (struct.unpack("<h", struct.pack("<H", nx))[0], ny, nz))
            r.head(COLOR); rgba = tuple(r.d[r.i:r.i + 4]); r.i += 4
            uvs = [r.f(2) for _ in range(r.head(UV))]
            corners.append({"vert": vi, "normal": normal, "color": rgba, "uv": uvs})
        m["faces"].append({"object": obj, "material": mat, "corners": corners})
    for _ in range(r.head(NUMOBJECTS)):
        oi = r.head(OBJECT)
        m["objects"].append({"index": oi, "name": r.s()})
    for _ in range(r.head(NUMMATERIALS)):
        mi = r.head(MATERIAL)
        mat = {"index": mi, "name": r.s(), "type": r.s(), "image": r.s()}
        while r.more() and r.peek() in {p[1] for p in MAT_PARAMS}:
            cid = r.peek()
            name, _, size, kind = next(p for p in MAT_PARAMS if p[1] == cid)
            r.head()
            raw = r.d[r.i:r.i + size]; r.i += size
            if kind == "B":
                mat[name] = tuple(raw)
            elif kind == "f":
                mat[name] = struct.unpack(f"<{size // 4}f", raw)
            else:
                mat[name] = struct.unpack("<" + kind, raw)
        m["materials"].append(mat)
    m["_trailing_bytes"] = len(r.d) - r.i
    return m


def read_xanim(path) -> dict:
    r = _R(unpack_bin(path))
    a = {"comments": [], "parts": [], "frames": [], "notetracks": []}
    r.comments(a["comments"])
    r.head(ANIMATION)
    a["version"] = r.head(VERSION)
    for _ in range(r.head(NUMPARTS)):
        pi = r.head(PART_DEF)
        a["parts"].append({"index": pi, "name": r.s()})
    a["framerate"] = r.head(FRAMERATE)
    r.head(NUMFRAMES); nfr = r.u32()
    for _ in range(nfr):
        r.head(FRAME); fi = r.u32()
        parts = {}
        for _ in range(len(a["parts"])):
            pi = r.head(PART_POSE)
            parts[pi] = _pose(r)
        a["frames"].append({"index": fi, "parts": parts})
    # notetracks: NUMKEYS n, then n x (NOTETRACK chunk, uint32 frame, "name")
    if r.more() and r.peek() == NUMKEYS:
        for _ in range(r.head(NUMKEYS)):
            if not r.more() or r.peek() != NOTETRACK:
                break
            r.head(NOTETRACK)
            fr = r.u32()
            a["notetracks"].append({"frame": fr, "name": r.s()})
    a["_trailing"] = r.d[r.i:].hex()
    return a


def read_xmodel_export(path) -> dict:
    """Parse a text .xmodel_export (v6/v7) into the same dict shape read_xmodel returns."""
    toks = [ln.strip() for ln in Path(path).read_text(encoding="latin-1").splitlines()]
    toks = [t for t in toks if t and not t.startswith("//")]
    m = {"bones": [], "verts": [], "faces": [], "objects": [], "materials": []}
    nums = lambda t: [float(x) for x in t.replace(",", " ").split()[1:]]  # noqa: E731
    i = 0

    def take():
        nonlocal i
        t = toks[i]; i += 1; return t

    def quoted(t):
        return t.split('"')[1::2]

    while i < len(toks):
        t = take(); k = t.split()[0]
        if k == "VERSION":
            m["version"] = int(t.split()[1])
        elif k == "NUMBONES":
            n = int(t.split()[1])
            for _ in range(n):
                p = take().split()
                m["bones"].append({"index": int(p[1]), "parent": int(p[2]), "name": quoted(" ".join(p))[0]})
            for _ in range(n):
                b = m["bones"][int(take().split()[1])]
                b["offset"] = tuple(nums(take()))
                if toks[i].startswith("SCALE"):
                    b["scale"] = tuple(nums(take()))
                b["x"], b["y"], b["z"] = (tuple(nums(take())) for _ in range(3))
        elif k in ("NUMVERTS", "NUMVERTS32"):
            for _ in range(int(t.split()[1])):
                vi = int(take().split()[1]); off = tuple(nums(take()))
                w = []
                for _ in range(int(take().split()[1])):
                    p = take().split(); w.append((int(p[1]), float(p[2])))
                m["verts"].append({"index": vi, "offset": off, "weights": w})
        elif k == "NUMFACES":
            for _ in range(int(t.split()[1])):
                p = take().split()
                face = {"object": int(p[1]), "material": int(p[2]), "corners": []}
                for _ in range(3):
                    vi = int(take().split()[1]); n = tuple(nums(take()))
                    col = tuple(round(x * 255) for x in nums(take()))
                    uvp = nums(take()); uvs = [tuple(uvp[1 + 2 * j:3 + 2 * j]) for j in range(int(uvp[0]))]
                    face["corners"].append({"vert": vi, "normal": n, "color": col, "uv": uvs})
                m["faces"].append(face)
        elif k == "NUMOBJECTS":
            for _ in range(int(t.split()[1])):
                p = take(); m["objects"].append({"index": int(p.split()[1]), "name": quoted(p)[0]})
        elif k == "NUMMATERIALS":
            for _ in range(int(t.split()[1])):
                p = take(); q = quoted(p)
                m["materials"].append({"index": int(p.split()[1]), "name": q[0], "type": q[1], "image": q[2] if len(q) > 2 else ""})
                while i < len(toks) and toks[i].split()[0] in {mp[0] for mp in MAT_PARAMS}:
                    i += 1
    return m


def check_xmodel(m: dict) -> list[str]:
    """Sanity checks on a model dict before handing it to the linker. Returns a list of problems."""
    errs = []
    names = [b["name"] for b in m["bones"]]
    if not names or m["bones"][0]["parent"] != -1:
        errs.append("first bone must be the root (parent -1)")
    if len(set(n.lower() for n in names)) != len(names):
        errs.append("duplicate bone names")
    for b in m["bones"][1:]:
        if not (0 <= b["parent"] < b["index"]):
            errs.append(f"bone {b['name']} parent {b['parent']} must come before it")
    nb, nv = len(m["bones"]), len(m["verts"])
    for v in m["verts"]:
        if not v["weights"] or any(not (0 <= bi < nb) for bi, _ in v["weights"]):
            errs.append(f"vert {v['index']} has bad weights"); break
        if abs(sum(w for _, w in v["weights"]) - 1) > 1e-3:
            errs.append(f"vert {v['index']} weights don't sum to 1"); break
    for f in m["faces"]:
        if any(not (0 <= c["vert"] < nv) for c in f["corners"]):
            errs.append("face references a missing vert"); break
        if not (0 <= f["material"] < len(m["materials"])) or not (0 <= f["object"] < len(m["objects"])):
            errs.append("face references a missing material/object"); break
    return errs


# ---------------------------------------------------------------- binary writer (what the linker prefers)
def _lz4_pack(data: bytes) -> bytes:
    try:
        import lz4.block  # type: ignore
        block = lz4.block.compress(data, store_size=False)
    except ImportError:
        # a valid LZ4 block made of one literal run (no compression)
        n = len(data)
        if n < 15:
            block = bytes([n << 4]) + data
        else:
            rest, ext = n - 15, bytearray()
            while rest >= 255:
                ext.append(255); rest -= 255
            ext.append(rest)
            block = bytes([0xF0]) + bytes(ext) + data
    return b"*LZ4*" + struct.pack("<I", len(data)) + block


class _W:
    def __init__(self):
        self.b = bytearray()

    def head(self, cid: int, small: int = 0):
        self.b += struct.pack("<HH", cid, small & 0xFFFF)

    def s(self, text: str):
        raw = text.encode("latin-1") + b"\0"
        self.b += raw + b"\0" * ((-len(raw)) % 4)

    def f(self, *vals):
        self.b += struct.pack(f"<{len(vals)}f", *vals)

    def axis(self, cid: int, v):
        q = [max(-32767, min(32767, int(round(c * 32767.0)))) for c in v]
        self.b += struct.pack("<Hhhh", cid, q[0], q[1], q[2])


def _w_pose(w: _W, p: dict):
    w.head(OFFSET); w.f(*p["offset"])
    if "scale" in p:
        w.head(SCALE); w.f(*p["scale"])
    w.axis(AX_X, p["x"]); w.axis(AX_Y, p["y"]); w.axis(AX_Z, p["z"])


def xmodel_bin_bytes(m: dict, comments=None) -> bytes:
    """Binary (uncompressed) xmodel in the layout read_xmodel understands, VERSION 7."""
    w = _W()
    for c in (m.get("comments", []) if comments is None else comments):
        w.head(COMMENT); w.s(c)
    w.head(MODEL); w.head(VERSION, m.get("version", 7))
    w.head(NUMBONES, len(m["bones"]))
    for i, b in enumerate(m["bones"]):
        w.head(BONE_DEF); w.b += struct.pack("<ii", i, b["parent"]); w.s(b["name"])
    for i, b in enumerate(m["bones"]):
        w.head(BONE_POSE, i); _w_pose(w, b)
    nv = len(m["verts"]); big = nv > 0xFFFF
    if big:
        w.head(NUMVERTS32); w.b += struct.pack("<I", nv)
    else:
        w.head(NUMVERTS, nv)

    def vert_ref(i):
        if big:
            w.head(VERT32); w.b += struct.pack("<I", i)
        else:
            w.head(VERT, i)

    for i, v in enumerate(m["verts"]):
        vert_ref(i)
        w.head(OFFSET); w.f(*v["offset"])
        w.head(VERT_BONES, len(v["weights"]))
        for bi, wt in v["weights"]:
            w.head(VERT_BONE, bi); w.f(wt)
    w.head(NUMFACES); w.b += struct.pack("<I", len(m["faces"]))
    wide = len(m["objects"]) > 255 or len(m["materials"]) > 255
    for f in m["faces"]:
        if wide:
            w.head(TRI16); w.b += struct.pack("<HH", f["object"], f["material"])
        else:
            w.head(TRI, (f["object"] & 0xFF) | (f["material"] << 8))
        for c in f["corners"]:
            vert_ref(c["vert"])
            w.axis(NORMAL, c["normal"])
            w.head(COLOR); w.b += bytes(int(x) for x in c.get("color", (255, 255, 255, 255)))
            uvs = c["uv"] or [(0.0, 0.0)]
            w.head(UV, len(uvs))
            for u in uvs:
                w.f(*u)
    w.head(NUMOBJECTS, len(m["objects"]))
    for i, o in enumerate(m["objects"]):
        w.head(OBJECT, i); w.s(o["name"])
    w.head(NUMMATERIALS, len(m["materials"]))
    defaults = {"COLOR": (0, 0, 0, 255), "TRANSPARENCY": (0.0, 0.0, 0.0, 1.0), "AMBIENTCOLOR": (0.0, 0.0, 0.0, 1.0),
                "INCANDESCENCE": (0.0, 0.0, 0.0, 1.0), "COEFFS": (0.8, 0.0), "GLOW": (0.0, 0), "REFRACTIVE": (6, 1.0),
                "SPECULARCOLOR": (-1.0, -1.0, -1.0, 1.0), "REFLECTIVECOLOR": (-1.0, -1.0, -1.0, 1.0),
                "REFLECTIVE": (-1, -1.0), "BLINN": (-1.0, -1.0), "PHONG": (-1.0,)}
    for i, mt in enumerate(m["materials"]):
        w.head(MATERIAL, i); w.s(mt["name"]); w.s(mt.get("type", "Lambert")); w.s(mt.get("image", ""))
        for name, cid, size, kind in MAT_PARAMS:
            val = mt.get(name, defaults[name])
            w.head(cid)
            if kind == "B":
                w.b += bytes(int(x) for x in val)
            elif kind == "f":
                w.f(*val)
            else:
                w.b += struct.pack("<" + kind, *val)
    return bytes(w.b)


def write_xmodel_bin(m: dict, path, comment: str = "Written by bo3-rust tools/xbin.py") -> None:
    Path(path).write_bytes(_lz4_pack(xmodel_bin_bytes(m, comments=[comment])))


def xanim_bin_bytes(a: dict, comments=None) -> bytes:
    """Binary (uncompressed) xanim in the layout read_xanim understands. Poses are model space (like stock)."""
    w = _W()
    for c in (a.get("comments", []) if comments is None else comments):
        w.head(COMMENT); w.s(c)
    w.head(ANIMATION); w.head(VERSION, a.get("version", 4))
    w.head(NUMPARTS, len(a["parts"]))
    for i, p in enumerate(a["parts"]):
        w.head(PART_DEF, i); w.s(p["name"])
    w.head(FRAMERATE, int(a.get("framerate", 30)))
    w.head(NUMFRAMES); w.b += struct.pack("<I", len(a["frames"]))
    for fi, fr in enumerate(a["frames"]):
        w.head(FRAME); w.b += struct.pack("<I", fr.get("index", fi))
        for pi in range(len(a["parts"])):
            w.head(PART_POSE, pi); _w_pose(w, fr["parts"][pi])
    notes = a.get("notetracks", [])
    w.head(NUMKEYS, len(notes))
    for n in notes:
        w.head(NOTETRACK); w.b += struct.pack("<I", int(n["frame"])); w.s(n["name"])
    if a.get("_trailing"):
        w.b += bytes.fromhex(a["_trailing"])
    return bytes(w.b)


def write_xanim_bin(a: dict, path, comment: str = "Written by bo3-rust tools/xbin.py") -> None:
    Path(path).write_bytes(_lz4_pack(xanim_bin_bytes(a, comments=[comment])))


# ---------------------------------------------------------------- text writers
def _fmt(v) -> str:
    return f"{v:.6f}"


def _pose_lines(p: dict) -> list[str]:
    o = p["offset"]
    out = [f"OFFSET {_fmt(o[0])}, {_fmt(o[1])}, {_fmt(o[2])}"]
    s = p.get("scale", (1.0, 1.0, 1.0))
    out.append(f"SCALE {_fmt(s[0])}, {_fmt(s[1])}, {_fmt(s[2])}")
    for k in ("x", "y", "z"):
        v = p[k]
        out.append(f"{k.upper()} {_fmt(v[0])}, {_fmt(v[1])}, {_fmt(v[2])}")
    return out


def write_xmodel_export(m: dict, path, comment: str = "Written by bo3-rust tools/xbin.py") -> None:
    """m: {"bones":[{name,parent,offset,x,y,z[,scale]}], "verts":[{offset,weights:[(bone,w)]}],
    "faces":[{object,material,corners:[{vert,normal,color(rgba 0-255),uv:[(u,v)]}]*3}],
    "objects":[{name}], "materials":[{name,type,image}]}. Uses VERSION 6 keywords."""
    L = [f"// {comment}", "", "MODEL", "VERSION 6", "", f"NUMBONES {len(m['bones'])}"]
    for i, b in enumerate(m["bones"]):
        L.append(f'BONE {i} {b["parent"]} "{b["name"]}"')
    L.append("")
    for i, b in enumerate(m["bones"]):
        L += [f"BONE {i}", *_pose_lines(b), ""]
    L.append(f"NUMVERTS {len(m['verts'])}")
    for i, v in enumerate(m["verts"]):
        o = v["offset"]
        L += [f"VERT {i}", f"OFFSET {_fmt(o[0])}, {_fmt(o[1])}, {_fmt(o[2])}", f"BONES {len(v['weights'])}"]
        L += [f"BONE {bi} {_fmt(w)}" for bi, w in v["weights"]]
        L.append("")
    L.append(f"NUMFACES {len(m['faces'])}")
    for f in m["faces"]:
        L.append(f"TRI {f['object']} {f['material']} 0 0")
        for c in f["corners"]:
            n = c["normal"]; col = c.get("color", (255, 255, 255, 255))
            uv = c["uv"][0] if c["uv"] else (0.0, 0.0)
            L += [f"VERT {c['vert']}", f"NORMAL {_fmt(n[0])} {_fmt(n[1])} {_fmt(n[2])}",
                  "COLOR " + " ".join(_fmt(x / 255.0) for x in col), f"UV 1 {_fmt(uv[0])} {_fmt(uv[1])}"]
        L.append("")
    L.append(f"NUMOBJECTS {len(m['objects'])}")
    L += [f'OBJECT {i} "{o["name"]}"' for i, o in enumerate(m["objects"])]
    L += ["", f"NUMMATERIALS {len(m['materials'])}"]
    for i, mt in enumerate(m["materials"]):
        L += [f'MATERIAL {i} "{mt["name"]}" "{mt.get("type", "Lambert")}" "{mt.get("image", "")}"',
              "COLOR 0.000000 0.000000 0.000000 1.000000", "TRANSPARENCY 0.000000 0.000000 0.000000 1.000000",
              "AMBIENTCOLOR 0.000000 0.000000 0.000000 1.000000", "INCANDESCENCE 0.000000 0.000000 0.000000 1.000000",
              "COEFFS 0.800000 0.000000", "GLOW 0.000000 0", "REFRACTIVE 6 1.000000",
              "SPECULARCOLOR -1.000000 -1.000000 -1.000000 1.000000",
              "REFLECTIVECOLOR -1.000000 -1.000000 -1.000000 1.000000", "REFLECTIVE -1 -1.000000",
              "BLINN -1.000000 -1.000000", "PHONG -1.000000", ""]
    Path(path).write_text("\n".join(L) + "\n", encoding="latin-1", newline="\n")


def write_xanim_export(a: dict, path, comment: str = "Written by bo3-rust tools/xbin.py") -> None:
    """a: {"parts":[{name}], "framerate":30, "frames":[{"parts":{part_index: pose}}]} (pose like a bone)."""
    L = [f"// {comment}", "", "ANIMATION", "VERSION 3", "", f"NUMPARTS {len(a['parts'])}"]
    L += [f'PART {i} "{p["name"]}"' for i, p in enumerate(a["parts"])]
    L += ["", f"FRAMERATE {a.get('framerate', 30)}", f"NUMFRAMES {len(a['frames'])}"]
    for fi, fr in enumerate(a["frames"]):
        L.append(f"FRAME {fi}")
        for pi in range(len(a["parts"])):
            p = fr["parts"][pi]
            L += [f"PART {pi}", *[ln for ln in _pose_lines(p) if not ln.startswith("SCALE")], ""]
    L += ["NOTETRACKS", ""]
    for pi in range(len(a["parts"])):
        L += [f"PART {pi}", "NUMTRACKS 0", ""]
    Path(path).write_text("\n".join(L) + "\n", encoding="latin-1", newline="\n")


def _main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[0] not in ("info", "totext"):
        print(__doc__); return 1
    p = Path(argv[1])
    is_anim = ".xanim" in p.name.lower()
    data = read_xanim(p) if is_anim else read_xmodel(p)
    if argv[0] == "info":
        if is_anim:
            print(f"xanim v{data['version']}: {len(data['parts'])} parts, {len(data['frames'])} frames @ {data['framerate']} fps")
            print("parts:", " ".join(x["name"] for x in data["parts"]))
        else:
            print(f"xmodel v{data['version']}: {len(data['bones'])} bones, {len(data['verts'])} verts, "
                  f"{len(data['faces'])} faces, {len(data['objects'])} objects, {len(data['materials'])} materials, "
                  f"{data['_trailing_bytes']} trailing bytes")
            for b in data["bones"]:
                o = b["offset"]
                print(f"  bone {b['index']:3d} parent {b['parent']:3d} {b['name']:<32} offset {o[0]:9.3f} {o[1]:9.3f} {o[2]:9.3f}")
            print("materials:", ", ".join(f"{x['name']} ({x['image']})" for x in data["materials"]))
        return 0
    out = Path(argv[2])
    (write_xanim_export if is_anim else write_xmodel_export)(data, out)
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
