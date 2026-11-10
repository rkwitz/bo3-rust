"""Breadcrumb tracer for BO3 GSC: find the exact line of a script error on retail Steam BO3.

    python tools/trace_gsc.py IN.gsc [IN2.gsc ...] -o OUTDIR      # write traced copies to OUTDIR
    python tools/trace_gsc.py IN.gsc --inplace                     # overwrite (use on build/ copies only)
    python tools/trace_gsc.py IN.gsc --only "init_spawnable|wallbuy"  # trace only matching functions

Why: retail BO3 shows a script error with the file name only ("missing line information"), and writes
no console log. But dvars survive a script error: the game drops to the menu and the console still works.
So every traced statement first runs

    SetDvar( "bo3_rust_trace", "T" + GetTime() + " _zm_weapons.gsc:412 init_spawnable_weapon_upgrade" );

and every traced function entry also sets "bo3_rust_trace_fn". After the error popup, open the console
(~) and type   bo3_rust_trace   then   bo3_rust_trace_fn   : the game prints their values, which name
the last line that ran before the error. GSC threads don't switch between two statements without a
wait, so the last crumb is the failing statement (or the one just before it on the same line).

Nothing touches the game exe or process; it's plain GSC compiled by the Mod Tools linker. The crumb is
put at the start of the original line, so line numbers (and linker errors) stay the same as the source.
Traced scripts are slower; use them for debugging builds only.

Rules (conservative, so it never changes meaning): a crumb goes only at the start of a line inside a
function where the previous code line ended with ; { } (or a case label), and never before
} { else case default # lines, inside block comments, or #define continuations.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

DVAR = "bo3_rust_trace"
DVAR_FN = "bo3_rust_trace_fn"
FN_RE = re.compile(r"^\s*(?:(?:private|autoexec|function)\s+)*([A-Za-z_]\w*)\s*\(")
SKIP_START = re.compile(r"^(?:\}|\{|else\b|case\b|default\b|#|/#|#/)")
KEYWORDS = {"if", "while", "for", "foreach", "switch", "return", "wait", "thread", "else"}


def code_only(line: str, in_block: bool) -> tuple[str, bool]:
    """Return the line with comments and string contents removed, and the block-comment state after it."""
    out = []
    i, n = 0, len(line)
    while i < n:
        if in_block:
            j = line.find("*/", i)
            if j < 0:
                return "".join(out), True
            i, in_block = j + 2, False
            continue
        c = line[i]
        if line.startswith("//", i):
            break
        if line.startswith("/*", i):
            in_block, i = True, i + 2
            continue
        if c == '"':
            j = i + 1
            while j < n and line[j] != '"':
                j += 2 if line[j] == "\\" else 1
            out.append('""')
            i = j + 1
            continue
        out.append(c)
        i += 1
    return "".join(out), in_block


def trace(src: str, fname: str, only: re.Pattern | None) -> tuple[str, int]:
    lines = src.splitlines(keepends=True)
    depth = 0
    in_block = False
    prev = "{"           # last significant char of the previous code line
    prev_case = False
    cont = False         # inside a #define continuation
    pending_fn = None
    cur_fn = None
    fn_entry = False
    added = 0
    out = []
    for no, raw in enumerate(lines, 1):
        start_block = in_block
        code, in_block = code_only(raw.rstrip("\r\n"), in_block)
        s = code.strip()
        insert = ""
        if s and not start_block and not cont and depth > 0 and not SKIP_START.match(s) \
                and (prev in ";{}" or prev_case) and (only is None or (cur_fn and only.search(cur_fn))):
            crumb = f"{fname}:{no} {cur_fn}"
            # "T" + GetTime() makes the value a runtime string, so bo3_watch.py --memory can tell the live
            # dvar value apart from the crumb literals stored in the compiled script.
            insert = f'SetDvar( "{DVAR}", "T" + GetTime() + " {crumb}" ); '
            if fn_entry:
                insert = f'SetDvar( "{DVAR_FN}", "T" + GetTime() + " {crumb}" ); ' + insert
            added += 1
        if s:
            fn_entry = False
        # structure bookkeeping
        if s.startswith("#"):
            cont = s.endswith("\\")
        elif cont:
            cont = s.endswith("\\")
        elif s and s not in ("/#", "#/"):
            if depth == 0:
                m = FN_RE.match(s)
                if m and m.group(1) not in KEYWORDS:
                    pending_fn = m.group(1)
            for ch in s:
                if ch == "{":
                    if depth == 0:
                        cur_fn, fn_entry = pending_fn, True
                    depth += 1
                elif ch == "}":
                    depth = max(0, depth - 1)
                    if depth == 0:
                        cur_fn = None
            prev = s[-1]
            prev_case = bool(re.match(r"^(case\b.*|default\s*):$", s))
        out.append(insert + raw if insert else raw)
    return "".join(out), added


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="+", type=Path)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("-o", "--out", type=Path, help="write traced copies here (same file names)")
    g.add_argument("--inplace", action="store_true", help="overwrite the inputs (build/ copies only!)")
    ap.add_argument("--only", help="regex: trace only functions whose name matches")
    a = ap.parse_args()
    only = re.compile(a.only) if a.only else None
    for f in a.files:
        if f.suffix.lower() != ".gsc":
            print(f"skip {f}: only server .gsc is traced (client .csc isn't supported)")
            continue
        text = f.read_text(encoding="utf-8", errors="replace")
        if DVAR in text:
            print(f"skip {f}: already traced")
            continue
        new, n = trace(text, f.name, only)
        dst = f if a.inplace else a.out / f.name
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(new, encoding="utf-8", newline="")
        print(f"{f.name}: {n} crumbs -> {dst}")
    print(f'After a script error: open the console (~) and type  {DVAR}  and  {DVAR_FN}')
    return 0


if __name__ == "__main__":
    sys.exit(main())
