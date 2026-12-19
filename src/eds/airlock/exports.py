"""Taking a table out of a workspace.

A member of a project asks for it from their own session. The database reads
the sheet, checks it, and keeps it written again from the cells it checked.
Someone else accepts it or refuses it; what the checks refused is in
quarantine, and leaves only when that person says why it may. Whoever asked
then takes it, for a week.

The checks find what a rule can find: a value shaped like a number that names
someone, a line about too few people. They never say that a sheet is anonymous.

The database holds these rules (`eds/workspaces/migrations/0002_airlock.sql`).
Who a person is, the caller knows from the identity provider or from the
session: it is never what they typed.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import datetime
from enum import StrEnum
from typing import Any, NamedTuple

from psycopg import Connection, Error
from psycopg.sql import SQL


class Check(StrEnum):
    """What the checks look for, and refuse a sheet for."""

    IDENTIFIER = "identifier"
    # Nothing says how many people a line is about: it may be one.
    NO_COUNT = "no-count"
    SMALL_COUNT = "small-count"
    UNREADABLE_COUNT = "unreadable-count"
    EXTREME = "extreme"
    LONG_TEXT = "long-text"
    FORMULA = "formula"


class Reason(StrEnum):
    """Why the airlock does not do what it is asked, by the code the database gives."""

    NOT_A_MEMBER = "EX001"
    UNKNOWN = "EX002"
    ALREADY_DECIDED = "EX003"
    SAME_PERSON = "EX004"
    CLOSED = "EX005"
    UNREADABLE = "EX006"
    COMMENT_NEEDED = "EX007"
    NOT_ACCEPTED = "EX008"
    NOT_THEIRS = "EX009"
    TOO_MANY_WAITING = "EX010"
    UNFIT = "EX011"


class ExportError(Exception):
    """An export cannot be asked for, decided or taken; `reason` says why."""

    def __init__(self, reason: Reason, detail: str = "") -> None:
        super().__init__(reason.name.lower().replace("_", "-"))
        self.reason = reason
        # For what cannot be read or kept: which line or which field, and what is wrong with it.
        self.detail = detail


class Asked(NamedTuple):
    """An export that was recorded, and what the checks refused it for."""

    number: int
    refused_for: tuple[Check, ...]


class File(NamedTuple):
    """What someone who decides looks at."""

    note: str
    sheet: str


class Export(NamedTuple):
    """What the register says of an export. It holds no cell of it."""

    number: int
    project: str
    name: str
    requested_by: str
    requested_at: datetime
    # SHA-256 of the file as it leaves.
    digest: bytes
    lines: int
    # Which columns count people, as whoever asked said: their rank, from 1.
    counts: tuple[int, ...]
    refused_for: tuple[Check, ...]
    decided_by: str | None
    decided_at: datetime | None
    accepted: bool | None
    comment: str | None
    open_until: datetime
    taken_at: datetime | None

    @property
    def is_quarantined(self) -> bool:
        """Whether the checks refused it, and nobody decided otherwise."""
        return bool(self.refused_for) and self.accepted is not True


@contextmanager
def _answered() -> Iterator[None]:
    try:
        yield
    except Error as error:
        if error.sqlstate in set(Reason):
            # Without its cause: the reason says it all, and the detail holds no cell.
            raise ExportError(Reason(error.sqlstate), error.diag.message_detail or "") from None
        raise


def submit(
    connection: Connection, name: str, note: str, sheet: str, counts: Iterable[str]
) -> Asked:
    """Asks for a sheet to leave, as the member whose session this is, for their project.

    `counts` names the columns that say how many people each line is about.
    """
    with _answered():
        row = connection.execute(
            "select number, refused_for from airlock.submit(%s, %s, %s, %s::text[])",
            [name, note, sheet, [*counts]],
        ).fetchone()
    assert row is not None  # noqa: S101 - the function gives one row, or fails
    return Asked(row[0], tuple(Check(one) for one in row[1]))


# How many of the exports that are closed are read: the register keeps them all.
CLOSED_READ = 100
_REGISTER = SQL(
    "select number, project, name, requested_by, requested_at, digest, lines, counts, "
    "refused_for, decided_by, decided_at, accepted, comment, open_until, taken_at "
    "from airlock.export "
)


def _read(row: tuple[Any, ...]) -> Export:
    held = Export._make(row)
    return held._replace(
        counts=tuple(held.counts), refused_for=tuple(Check(one) for one in held.refused_for)
    )


def exports(connection: Connection) -> tuple[Export, ...]:
    """The exports that are open and the last of the others, the latest first."""
    rows = connection.execute(
        _REGISTER
        + SQL(
            "where open_until > now() or number in "
            "(select number from airlock.export "
            "where open_until <= now() order by number desc limit %s) order by number desc"
        ),
        [CLOSED_READ],
    ).fetchall()
    return tuple(_read(row) for row in rows)


def export(connection: Connection, number: int) -> Export:
    row = connection.execute(_REGISTER + SQL("where number = %s"), [number]).fetchone()
    if row is None:
        raise ExportError(Reason.UNKNOWN)
    return _read(row)


def read(connection: Connection, member: str, number: int) -> File:
    """The file of an export nobody decided on yet, and what its member says of it.

    It is for whoever decides, hence never for whoever asked. The journal says who read it.
    """
    with _answered():
        row = connection.execute(
            "select note, sheet from airlock.read(%s, %s)", [member, number]
        ).fetchone()
    assert row is not None  # noqa: S101 - the function gives one row, or fails
    return File(*row)


def decide(
    connection: Connection, member: str, number: int, *, accepted: bool, comment: str = ""
) -> None:
    """Has a second person accept an export, or refuse it: once, and for good.

    A refusal says why, and so does what leaves though the checks refused it.
    """
    with _answered():
        connection.execute(
            "select airlock.decide(%s, %s, %s, %s)", [member, number, accepted, comment]
        )


def take(connection: Connection, member: str, number: int) -> str:
    """The sheet that leaves, for whoever asked for it."""
    with _answered():
        row = connection.execute("select airlock.take(%s, %s)", [member, number]).fetchone()
    assert row is not None  # noqa: S101 - a function that returns one value gives one row
    return str(row[0])


def close_exports(connection: Connection) -> int:
    """Forgets the files of the exports that are closed; returns how many they were."""
    row = connection.execute("select airlock.close_exports()").fetchone()
    return int(row[0]) if row else 0
