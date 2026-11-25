"""Static check of our GSC/CSC: every call to one of OUR functions must resolve.

BO3's linker doesn't resolve script calls; an unresolved one only shows when the game loads the script ("Unresolved
external ... with 0 parameters"). This catches the cases we can know about offline:

  * an unqualified call (name(...) / &name) to a function that we define somewhere (in a .gsc/.csc or a generated
    .gsh) must be defined in the calling file's namespace: in the file itself or in a header #insert'ed while that
    namespace is current (a header #insert'ed before #namespace lands in the file's default namespace instead);
  * a qualified call ns::name(...) / &ns::name to one of our namespaces must name a function defined there.

Engine/stock functions (anything we don't define) aren't checked.

    python tools/check_gsc_calls.py [--headers DIR ...] [FILES...]   # default: mod/scripts and testmap/scripts

Exit code 1 and a list of problems when something doesn't resolve.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
RE_NS = re.compile(r"^\s*#namespace\s+(\w+)\s*;", re.M)
RE_INSERT = re.compile(r"^\s*#insert\s+([\w\\/.]+)\s*;", re.M)
RE_DEF = re.compile(r"^\s*(?:autoexec\s+|private\s+)*function\s+(?:autoexec\s+|private\s+)*(\w+)\s*\(", re.M)
RE_QCALL = re.compile(r"&?\b(\w+)::(\w+)\s*\(|&(\w+)::(\w+)")
RE_CALL = re.compile(r"(?<![\w:&.])(\w+)\s*\(|&(\w+)\b(?!\s*::)")
KEYWORDS = {"if", "while", "for", "foreach", "switch", "return", "function", "waittill", "notify", "endon", "wait",
            "isdefined", "array", "thread", "case", "else", "in", "new", "assert", "assertmsg", "waittillframeend",
            "vectorscale"}


def strip(text: str) -> str:
    """Drop comments and string literals (keeps line structure)."""
    text = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), text, flags=re.S)
    text = re.sub(r"//[^\n]*", "", text)
    return re.sub(r'"(?:\\.|[^"\\])*"', '""', text)


def find_header(name: str, header_dirs: list[Path]) -> Path | None:
    rel = name.replace("\\", "/")
    for d in header_dirs:
        p = d / rel
        if p.exists():
            return p
    return None


def scan(path: Path, header_dirs: list[Path], defs: set, events: list, ours_ns: set) -> None:
    """Record (namespace, name) definitions and the calls, with the namespace in force at each point."""
    text = strip(path.read_text(encoding="latin-1"))
    default_ns = path.stem.lower()
    marks = sorted([(m.start(), "ns", m.group(1).lower()) for m in RE_NS.finditer(text)]
                   + [(m.start(), "ins", m.group(1)) for m in RE_INSERT.finditer(text)])

    def ns_at(pos: int) -> str:
        cur = default_ns
        for p, kind, val in marks:
            if p > pos:
                break
            if kind == "ns":
                cur = val
        return cur
    for m in RE_NS.finditer(text):
        ours_ns.add(m.group(1).lower())
    for m in RE_DEF.finditer(text):
        defs.add((ns_at(m.start()), m.group(1).lower()))
    for p, kind, val in marks:
        if kind != "ins" or not val.lower().startswith(("scripts\\zm\\_bo3_rust", "scripts/zm/_bo3_rust", "scripts\\zm\\zm_rust")):
            continue
        h = find_header(val, header_dirs)
        if h is None:
            events.append((path, 0, f"#insert {val}: header not found"))
            continue
        ht = strip(h.read_text(encoding="latin-1"))
        for dm in RE_DEF.finditer(ht):
            defs.add((ns_at(p), dm.group(1).lower()))
    lines = text.split("\n")
    for i, line in enumerate(lines, 1):
        pos = sum(len(x) + 1 for x in lines[:i - 1])
        if RE_DEF.match(line):
            continue
        for m in RE_QCALL.finditer(line):
            ns, fn = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
            events.append((path, i, ("q", ns.lower(), fn.lower())))
        for m in RE_CALL.finditer(line):
            fn = (m.group(1) or m.group(2) or "").lower()
            if fn and fn not in KEYWORDS:
                events.append((path, i, ("u", ns_at(pos), fn)))


def check(files: list[Path], header_dirs: list[Path]) -> list[str]:
    defs: set = set()
    events: list = []
    ours_ns: set = set()
    for f in files:
        scan(f, header_dirs, defs, events, ours_ns)
    our_names = {n for _ns, n in defs}
    probs = []
    for path, line, ev in events:
        where = f"{path.relative_to(REPO) if path.is_relative_to(REPO) else path}:{line}"
        if isinstance(ev, str):
            probs.append(f"{where}: {ev}")
        elif ev[0] == "q":
            _q, ns, fn = ev
            if ns in ours_ns and (ns, fn) not in defs:
                probs.append(f"{where}: {ns}::{fn}() is not defined in namespace {ns}")
        else:
            _u, ns, fn = ev
            if fn in our_names and (ns, fn) not in defs:
                homes = sorted({n for n, f in defs if f == fn})
                probs.append(f"{where}: {fn}() isn't defined in namespace {ns} (defined in: {', '.join(homes)}); "
                             f"#insert its header after #namespace, or call it as <namespace>::{fn}()")
    return sorted(set(probs))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="*", type=Path)
    ap.add_argument("--headers", nargs="*", type=Path, default=[],
                    help="extra roots for #insert'ed headers (e.g. the build stage with the generated _bo3_rust_data.gsh)")
    a = ap.parse_args()
    files = a.files or sorted(list((REPO / "mod" / "scripts").rglob("*.gsc")) + list((REPO / "mod" / "scripts").rglob("*.csc"))
                              + list((REPO / "testmap" / "scripts").rglob("*.gsc")) + list((REPO / "testmap" / "scripts").rglob("*.csc")))
    roots = [p for p in a.headers] + [REPO / "mod", REPO / "testmap", REPO / "build" / "mods" / "bo3_rust"]
    probs = check(files, roots)
    for p in probs:
        print("GSC CALL: " + p)
    print(f"check_gsc_calls: {len(files)} scripts, {len(probs)} problem(s)")
    return 1 if probs else 0


if __name__ == "__main__":
    sys.exit(main())
