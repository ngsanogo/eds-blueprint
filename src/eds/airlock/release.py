"""Records an export and lets it out only when someone else has accepted it.

The database refuses a release the requester signs, and a failed file that
nobody reviewed. This module carries that decision and never logs a cell.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from psycopg import Connection, Error

from eds.airlock.screen import ScreenError, screen


class AirlockError(Exception):
    """The database refused the export. `code` is EX001 to EX005, or SIZE."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Candidate:
    candidate_id: int
    requester: str
    outcome: str
    released: bool
    report: str


def _raise(error: Error) -> None:
    text = error.diag.message_primary or ""
    if text.startswith("EX"):
        raise AirlockError(text) from error
    raise error


def submit(
    connection: Connection,
    project: str,
    requester: str,
    payload: str,
    *,
    threshold: int = 10,
    k: int = 10,
    quasi: tuple[str, ...] = (),
) -> Candidate:
    """Screens a file and keeps it. A failure stays in quarantine."""
    try:
        checked = screen(payload, threshold=threshold, k=k, quasi=quasi)
    except ScreenError as error:
        raise AirlockError(error.code) from error
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    try:
        row = connection.execute(
            "select airlock.submit(%s, %s, %s, %s, %s, %s)",
            [project, requester, payload, digest, checked.outcome, checked.text()],
        ).fetchone()
    except Error as error:
        _raise(error)
    if row is None:
        raise AirlockError("EX004")
    return _one(connection, int(row[0]))


def approve(connection: Connection, candidate_id: int, approver: str) -> Candidate:
    """Lets a file out when the checks passed and the approver is not the requester."""
    try:
        connection.execute("select airlock.approve(%s, %s)", [candidate_id, approver])
    except Error as error:
        _raise(error)
    return _one(connection, candidate_id)


def review(connection: Connection, candidate_id: int, reviewer: str) -> Candidate:
    """Lets a quarantined file out after someone other than the requester reviews it."""
    try:
        connection.execute("select airlock.review(%s, %s)", [candidate_id, reviewer])
    except Error as error:
        _raise(error)
    return _one(connection, candidate_id)


def _one(connection: Connection, candidate_id: int) -> Candidate:
    row = connection.execute(
        "select candidate_id, requester, outcome, released, report "
        "from airlock.candidate where candidate_id = %s",
        [candidate_id],
    ).fetchone()
    if row is None:
        raise AirlockError("EX004")
    return Candidate(int(row[0]), str(row[1]), str(row[2]), bool(row[3]), str(row[4]))
