"""Where the copies of their data that people asked for wait to be handed to them.

The service of the intake zone writes them, the door of the restricted team
gives them out, and neither reaches what the other does. They are kept in
memory, for as long as the request that asks for one is open, and say nothing
of who it is about: a number of the register, and pseudonyms.

A copy is a file of one JSON value per line, the first about the whole, so
that years of care are never in memory at once.
"""

from __future__ import annotations

import errno
import json
import os
import shutil
from collections.abc import Collection, Iterator, Mapping
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import Any

from eds.intake.dictionary import platform_dictionary
from eds.nominative.correspondence import Pseudonym
from eds.warehouse.person import Copy, Held, Row, shown

SUFFIX = ".jsonl"
# What copies leave free of the memory they are in, which holds this host's keys too.
LEFT_FREE = 64 * 1024**2
# How many rows are written between two looks at it.
LOOKED_AT_EVERY = 1000


@cache
def _columns() -> dict[str, list[str]]:
    """What a row of each table has, in this version of the dictionary."""
    return {table.id: [one.id for one in shown(table)] for table in platform_dictionary().reaching}


def _about(line: str) -> dict[str, Any] | None:
    """What a copy's first line says, unless another version of the product wrote it."""
    about: dict[str, Any] = json.loads(line)
    return about if about.get("columns") == _columns() else None


@dataclass(frozen=True)
class Answer:
    """A copy as it was written."""

    made_at: datetime
    people: tuple[Held, ...]
    meanings: Mapping[str, Mapping[str, str]]
    rows: Iterator[Row]


@dataclass(frozen=True)
class Answers:
    """The folder of these copies, which its group reads (role `intake`)."""

    folder: Path

    def _path(self, request: int) -> Path:
        return self.folder / f"{request}{SUFFIX}"

    def requests(self) -> frozenset[int]:
        """The requests a copy was made for."""
        names = (path.name.removesuffix(SUFFIX) for path in self.folder.glob(f"*{SUFFIX}"))
        return frozenset(int(name) for name in names if name.isdecimal())

    def sweep(self, open_requests: Collection[int]) -> None:
        """Destroys what a run that was cut short left, and what is known of closed requests."""
        for path in self.folder.glob(".*.new"):
            path.unlink(missing_ok=True)
        for path in self.folder.glob(".*.failed"):
            if path.name.split(".")[1] not in {str(one) for one in open_requests}:
                path.unlink(missing_ok=True)

    def failed(self, request: int, at: datetime) -> None:
        """Remembers that this copy could not be made; a memory that is full may not."""
        with suppress(OSError):
            path = self.folder / f".{request}.failed"
            path.touch()
            os.utime(path, (at.timestamp(), at.timestamp()))

    def failed_at(self, request: int) -> datetime | None:
        try:
            last = (self.folder / f".{request}.failed").stat().st_mtime
        except FileNotFoundError:
            return None
        return datetime.fromtimestamp(last, UTC)

    def people(self, request: int) -> tuple[Pseudonym, ...] | None:
        """Whom its copy is about, if it is there for this version to read."""
        try:
            with self._path(request).open(encoding="utf-8") as file:
                about = _about(file.readline())
        except FileNotFoundError:
            return None
        return None if about is None else tuple(Pseudonym(one) for one, _ in about["people"])

    def write(self, request: int, made_at: datetime, copy: Copy) -> None:
        """Writes a copy, whole or not at all."""
        written = self.folder / f".{request}.new"
        written.unlink(missing_ok=True)
        try:
            with written.open("x", encoding="utf-8") as file:
                about = {
                    "columns": _columns(),
                    "made_at": made_at.isoformat(),
                    "people": [[held.pseudonym, dict(held.rows)] for held in copy.people],
                    "meanings": copy.meanings,
                }
                file.write(json.dumps(about, ensure_ascii=False) + "\n")
                for number, row in enumerate(copy.rows):
                    if (
                        number % LOOKED_AT_EVERY == 0
                        and shutil.disk_usage(self.folder).free < LEFT_FREE
                    ):
                        raise OSError(errno.ENOSPC, "No room left for a copy")
                    file.write(json.dumps(row, ensure_ascii=False) + "\n")
            written.chmod(0o640)
            written.replace(self._path(request))
            (self.folder / f".{request}.failed").unlink(missing_ok=True)
        finally:
            written.unlink(missing_ok=True)

    def drop(self, request: int) -> None:
        self._path(request).unlink(missing_ok=True)

    def read(self, request: int) -> Answer | None:
        """The copy, if it is there; its rows are read as they are asked for."""
        try:
            file = self._path(request).open(encoding="utf-8")
        except FileNotFoundError:
            return None
        about = _about(file.readline())
        if about is None:
            file.close()
            return None

        def rows() -> Iterator[Row]:
            with file:
                for line in file:
                    person, table, source, values = json.loads(line)
                    yield Row(person, table, source, tuple(values))

        return Answer(
            made_at=datetime.fromisoformat(about["made_at"]),
            people=tuple(Held(Pseudonym(one), rows) for one, rows in about["people"]),
            meanings=about["meanings"],
            rows=rows(),
        )
