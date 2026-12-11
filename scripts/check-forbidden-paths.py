#!/usr/bin/env python3
"""Refuse tracked paths that must never enter the product history."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

# Basenames and path fragments that mean credentials or local-only material.
FORBIDDEN_BASENAMES = {
    ".env",
    ".env.local",
    ".env.production",
    "id_rsa",
    "id_ed25519",
    "credentials.json",
}
# Path fragments that mean local key material, not the Ansible role named
# `secrets` under deploy/roles/secrets/.
FORBIDDEN_FRAGMENTS = (
    "/.lab/",
    "/.lab/secrets/",
    "secrets_keys_dir",
    ".pem",
    ".pk8",
    ".p12",
    ".pfx",
)


def tracked_files() -> list[Path]:
    git = shutil.which("git")
    if git is None:
        raise RuntimeError("git is not on PATH")
    raw = subprocess.check_output([git, "ls-files", "-z"], text=False)
    return [Path(p.decode()) for p in raw.split(b"\0") if p]


def main() -> int:
    failed = False
    for path in tracked_files():
        name = path.name
        posix = path.as_posix()
        if name in FORBIDDEN_BASENAMES or any(f in posix for f in FORBIDDEN_FRAGMENTS):
            # Allow documented examples that are clearly placeholders.
            if "example" in posix.lower() or posix.endswith(".example"):
                continue
            print(f"{path}: forbidden path for a published product tree", file=sys.stderr)
            failed = True
    if failed:
        return 1
    print("No forbidden credential paths tracked.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
