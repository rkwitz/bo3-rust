"""Check that nothing from the games is tracked or staged in Git. Run before every push.

    python tools/check_repo.py

Fails (exit 1) if a tracked or staged file is under reference/ or build/, has a game/media extension, is
ignored by .gitignore but tracked anyway, or is a binary file. Our repo should be text only.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BAD_DIRS = ("reference/", "build/", "dist/", "mods/", "usermaps/")
TEXT_EXT = {".py", ".cs", ".md", ".gsc", ".csc", ".gsh", ".json", ".zone", ".cfg", ".str", ".csv", ".ps1", ".bat", ".txt",
            ".example", ".gitignore", ".gitattributes"}


def git(*args: str) -> list[str]:
    out = subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True, check=True).stdout
    return [line for line in out.splitlines() if line]


def main() -> int:
    files = sorted(set(git("ls-files")) | set(git("diff", "--cached", "--name-only", "--diff-filter=AM")))
    tracked_but_ignored = set(git("ls-files", "-ci", "--exclude-standard"))
    problems = []
    for f in files:
        path = REPO / f
        if f.startswith(BAD_DIRS):
            problems.append((f, "inside a folder that must never be committed"))
        elif f in tracked_but_ignored:
            problems.append((f, "matches .gitignore (game file or generated output)"))
        elif path.is_file():
            ext = path.suffix.lower() or path.name
            data = path.read_bytes()[:8192]
            if b"\0" in data:
                problems.append((f, "binary file"))
            elif ext not in TEXT_EXT:
                problems.append((f, f"unexpected file type {ext!r}; add it to TEXT_EXT if it is our own text"))
    if problems:
        print("Not safe to push:")
        for f, why in problems:
            print(f"  {f}: {why}")
        print("\nUnstage with: git rm --cached <file>")
        return 1
    print(f"ok: {len(files)} tracked files, all our own text")
    return 0


if __name__ == "__main__":
    sys.exit(main())
