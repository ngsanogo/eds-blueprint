#!/usr/bin/env python3
"""Drops the traces older than the retention, and nothing younger.

Runs on the host that keeps the traces, with nothing but the standard library.
A store holds one directory per sending host and, inside, one entry per day,
named after the day: a file of journal lines (`2026-12-10.log`), or a
directory of recorded sessions (`2026-12-10/`). The purge works on those
names: a day is dropped whole once it is older than the retention, never
before. It is given every store it keeps; without one, it only says whether
the retention is one it accepts.

The retention is bounded, because the référentiel asks for six months to a
year. A day holds traces up to a day apart, and the purge runs once a day: a
trace is dropped between `days - 1` and `days + 1` days after it was received.
Hence at least 185 days, so that none goes before 184 days, the longest six
months there are; and at most 364, so that none reaches 365 days.

A trace also has copies, in the backups of the store, which outlive it by a
bounded time: the retention leaves them that time too, so that no copy of a
trace reaches 365 days either.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

SHORTEST = 185
LONGEST = 364


class RetentionError(ValueError):
    """The retention asked for is outside what the référentiel allows."""


def retention(days: int, copies: int = 0) -> int:
    """`days`, if traces may be kept that long when their copies outlive them by `copies` days."""
    if not SHORTEST <= days <= LONGEST:
        raise RetentionError(
            f"traces are kept between {SHORTEST} and {LONGEST} days (six months to a year), "
            f"not {days}"
        )
    if days + copies > LONGEST:
        raise RetentionError(
            f"traces kept {days} days have copies that outlive them by {copies}: one would reach "
            f"a year; keep traces {LONGEST - copies} days at most"
        )
    return days


def _day_of(entry: Path) -> date | None:
    """The day an entry of a sender's directory holds; None for anything else."""
    if entry.is_dir() and not entry.is_symlink():
        name = entry.name
    elif entry.is_file() and entry.suffix == ".log":
        name = entry.stem
    else:
        return None
    try:
        return date.fromisoformat(name)
    except ValueError:
        return None


def expired(store: Path, days: int, today: date) -> list[Path]:
    """The days older than the retention; anything else in the store is left alone."""
    last_dropped = today - timedelta(days=retention(days))
    found = []
    for sender in sorted(store.iterdir()):
        if not sender.is_dir() or sender.is_symlink():
            continue
        for entry in sorted(sender.iterdir()):
            day = _day_of(entry)
            if day is not None and day <= last_dropped:
                found.append(entry)
    return found


def purge(store: Path, days: int, today: date) -> list[Path]:
    dropped = expired(store, days, today)
    for entry in dropped:
        if entry.is_dir():
            shutil.rmtree(entry)
        else:
            entry.unlink()
    return dropped


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--days", type=int, required=True, help="how long a trace is kept")
    parser.add_argument(
        "--copies",
        type=int,
        default=0,
        help="how long a copy of a trace, in a backup, may outlive it",
    )
    parser.add_argument(
        "--store",
        type=Path,
        action="append",
        default=[],
        help="directory of traces to purge; given once per store",
    )
    arguments = parser.parse_args(argv)
    try:
        kept = retention(arguments.days, arguments.copies)
    except RetentionError as error:
        print(error, file=sys.stderr)
        return 2
    if not arguments.store:
        print(f"traces are kept {kept} days")
        return 0
    missing = [store for store in arguments.store if not store.is_dir()]
    for store in missing:
        print(f"no trace store at {store}", file=sys.stderr)
    today = datetime.now(UTC).date()
    for store in arguments.store:
        if store in missing:
            continue
        dropped = purge(store, kept, today)
        if dropped:
            days = "day" if len(dropped) == 1 else "days"
            print(f"{store}: dropped {len(dropped)} {days} of traces older than {kept} days")
        else:
            print(f"{store}: nothing to drop, no trace is older than {kept} days")
    return 2 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
