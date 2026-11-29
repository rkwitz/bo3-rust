"""GUNCACHE28: per-gun build cache for tools/build.py.

Building a gun (build_weapon) writes its own files into the stage (images/<gun>, model_export/<gun>, its GDT, sounds,
fx), appends lines to a few shared stage files (sound alias tables and the like) and adds entries to module-level
tables (build.ATT_ZONE, build.FX_GDT, attachment_models.ENTRIES). The cache records exactly that per gun: the stage
diff (new/changed files, appends to existing text files) and the table deltas, under build/cache/guns/<gun>/, keyed
on a hash of everything the gun is built from:

  * the gun's weapon json (after build.py's own json preprocessing),
  * its Rust reference folder (reference/rust/<rust_weapon>/) and the shared reference folders (_projectiles, _fx),
    by path, size and mtime,
  * the build code: every tools/*.py except the ones listed in NOT_GUN_CODE, and every mod/*.json data file,
  * the BO3 Mod Tools source GDTs the gun clones from (by size and mtime) and the mod name.

A gun whose key matches is restored instead of rebuilt. A gun whose build rewrites (not appends to) a file another
gun wrote is not cached (printed), so it always rebuilds. build.py --full ignores and replaces the cache.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path

NOT_GUN_CODE = {"chalk_art.py", "make_testmap.py", "compile_map.py", "bo3_watch.py", "bo3_autotest.py",
                "check_repo.py", "check_gsc_calls.py", "gun_cache.py", "doctor.py", "buildlock.py",
                "hip_truth_check.py", "weapon_map.py"}
TEXT_EXT = {".csv", ".gdt", ".zone", ".json", ".txt", ".gsh", ".gsc", ".csc", ".efx", ".szc", ".str"}
FORMAT = "guncache-2"  # (restore of shared text files fixed in place; entries stay valid)  # bump when what an entry records changes
REGENERATED = {"source_data/rust_fx.gdt"}  # rewritten whole from build.FX_GDT after the gun loop


def _stat_tree(root: Path) -> list:
    out = []
    if root.is_dir():
        for dp, dn, fn in os.walk(root):
            dn.sort()
            for f in sorted(fn):
                p = Path(dp) / f
                st = p.stat()
                out.append((p.relative_to(root).as_posix(), st.st_size, st.st_mtime_ns))
    return out


def key(w: dict, repo: Path, bo3: Path, mod_name: str) -> str:
    h = hashlib.sha256()
    h.update(FORMAT.encode())
    h.update(json.dumps(w, sort_keys=True).encode())
    h.update(mod_name.encode())
    for f in sorted((repo / "tools").glob("*.py")):
        if f.name not in NOT_GUN_CODE:
            h.update(f.name.encode() + f.read_bytes())
    for f in sorted((repo / "mod").glob("*.json")):
        if f.name != "chalk_map.json":
            h.update(f.name.encode() + f.read_bytes())
    rr = repo / "reference" / "rust"
    for sub in [w.get("rust_weapon", ""), "_projectiles", "_fx"] + list(w.get("texture_from", [])):
        if sub:
            h.update(json.dumps(_stat_tree(rr / sub)).encode())
    for g in sorted((bo3 / "source_data").glob("*.gdt")) + sorted((bo3 / "xanim_export").glob("*.gdt")):
        st = g.stat()
        h.update(f"{g.name}:{st.st_size}:{st.st_mtime_ns}".encode())
    return h.hexdigest()


class Snapshot:
    """The stage before a gun is built: every file's size/mtime, and the text of the small text files."""

    def __init__(self, stage: Path):
        self.stage = stage
        self.files = {}
        self.text = {}
        for rel, size, mt in _stat_tree(stage):
            self.files[rel] = (size, mt)
            if Path(rel).suffix.lower() in TEXT_EXT and size < 8 << 20:
                self.text[rel] = (stage / rel).read_bytes()

    def diff(self):
        """-> (new_or_replaced [rel], appends {rel: bytes}, rewritten [rel])"""
        new, appends, rewritten = [], {}, []
        for rel, size, mt in _stat_tree(self.stage):
            if rel in REGENERATED:
                continue
            old = self.files.get(rel)
            if old is None:
                new.append(rel)
            elif old != (size, mt):
                data = (self.stage / rel).read_bytes()
                prev = self.text.get(rel)
                if prev is not None and data.startswith(prev):
                    appends[rel] = data[len(prev):]
                elif prev is not None and data == prev:
                    continue
                else:
                    rewritten.append(rel)
        return new, appends, rewritten


def _enc(o):
    """JSON keeps no tuples, and build.py writes a tuple as a GSC vector, a list as an array: tag tuples."""
    if isinstance(o, tuple):
        return {"__tuple__": [_enc(x) for x in o]}
    if isinstance(o, list):
        return [_enc(x) for x in o]
    if isinstance(o, dict):
        return {k: _enc(v) for k, v in o.items()}
    return o


def _dec(o):
    if isinstance(o, dict):
        if set(o) == {"__tuple__"}:
            return tuple(_dec(x) for x in o["__tuple__"])
        return {k: _dec(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_dec(x) for x in o]
    return o


def _tables():
    import sys
    import attachment_models
    main = sys.modules.get("__main__")
    # build.py usually runs as __main__ (a tool may also have imported a second copy as "build": not that one)
    build = main if getattr(main, "__file__", "").endswith("build.py") else sys.modules["build"]
    return build, attachment_models


def table_state():
    build, am = _tables()
    return len(build.ATT_ZONE), set(build.FX_GDT), set(am.ENTRIES)


def table_delta(before):
    build, am = _tables()
    n, fx, ent = before
    return {"att_zone": build.ATT_ZONE[n:],
            "fx_gdt": {k: build.FX_GDT[k] for k in build.FX_GDT if k not in fx},
            "entries": {k: am.ENTRIES[k] for k in am.ENTRIES if k not in ent}}


def save(cache_root: Path, name: str, k: str, stage: Path, snap: Snapshot, before, result) -> bool:
    new, appends, rewritten = snap.diff()
    d = cache_root / name
    if d.exists():
        shutil.rmtree(d)
    if rewritten:
        print(f"   cache: {name} not cached (rewrites {', '.join(rewritten[:3])})")
        return False
    (d / "files").mkdir(parents=True)
    for rel in new:
        dst = d / "files" / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(stage / rel, dst)
    (d / "appends").mkdir()
    amap = {}
    for i, (rel, data) in enumerate(sorted(appends.items())):
        (d / "appends" / f"{i}.bin").write_bytes(data)
        amap[rel] = f"{i}.bin"
    td = table_delta(before)
    try:
        json.dumps(result)
        json.dumps(td)
    except TypeError:
        shutil.rmtree(d)
        print(f"   cache: {name} not cached (result not JSON)")
        return False
    meta = {"key": k, "files": new, "appends": amap, "result": _enc(result), "tables": _enc(td)}
    (d / "meta.json").write_text(json.dumps(meta))
    return True


def restore(cache_root: Path, name: str, k: str, stage: Path):
    """-> the cached build_weapon result, or None when there is no entry for this key."""
    d = cache_root / name
    try:
        meta = json.loads((d / "meta.json").read_text())
    except (OSError, ValueError):
        return None
    if meta.get("key") != k or not all((d / "files" / r).exists() for r in meta["files"]):
        return None
    for rel in meta["files"]:
        dst = stage / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        src = d / "files" / rel
        if dst.exists() and Path(rel).suffix.lower() in TEXT_EXT:
            # a shared table this gun created when it was built first (sound aliases: header + its rows) that an
            # earlier gun has made this time: add this gun's rows, not its copy of the whole file (that wiped the
            # earlier guns' aliases, build 37)
            data, have = src.read_bytes(), dst.read_bytes()
            head = data.split(b"\n", 1)
            if len(head) == 2 and have.split(b"\n", 1)[0] == head[0]:
                data = head[1]
            with open(dst, "ab") as f:
                f.write(data)
            continue
        shutil.copy2(src, dst)
    for rel, blob in meta["appends"].items():
        p = stage / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "ab") as f:
            f.write((d / "appends" / blob).read_bytes())
    build, am = _tables()
    t = _dec(meta["tables"])
    build.ATT_ZONE.extend(t["att_zone"])
    for kk, v in t["fx_gdt"].items():
        build.FX_GDT[kk] = v
    for kk, v in t["entries"].items():
        am.ENTRIES[kk] = v
    return _dec(meta["result"])
