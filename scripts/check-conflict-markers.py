#!/usr/bin/env python3
"""Refuse unresolved merge conflict markers in tracked text files."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

# Git conflict markers, including Prettier-rewritten forms inside lists.
MARKER_PREFIXES = ("<<<<<<<", "|||||||", ">>>>>>>")

SKIP_SUFFIXES = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".ico",
    ".pdf",
    ".woff",
    ".woff2",
    ".ttf",
    ".otf",
    ".zip",
    ".gz",
    ".tgz",
    ".deb",
    ".whl",
}


def tracked_files() -> list[Path]:
    git = shutil.which("git")
    if git is None:
        raise RuntimeError("git is not on PATH")
    raw = subprocess.check_output([git, "ls-files", "-z"], text=False)
    return [Path(p.decode()) for p in raw.split(b"\0") if p]


def main() -> int:
    failed = False
    for path in tracked_files():
        if not path.is_file() or path.suffix.lower() in SKIP_SUFFIXES:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for number, line in enumerate(text.splitlines(), start=1):
            stripped = line.lstrip()
            if any(stripped.startswith(prefix) for prefix in MARKER_PREFIXES):
                print(f"{path}:{number}: unresolved conflict marker", file=sys.stderr)
                failed = True
    if failed:
        return 1
    print("No unresolved conflict markers.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
