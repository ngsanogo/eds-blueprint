"""What a door tells its operator, through the journal of its host."""

from __future__ import annotations

import sys


def say(line: str) -> None:
    """One line of the journal."""
    sys.stdout.write(f"{line}\n")
    sys.stdout.flush()
