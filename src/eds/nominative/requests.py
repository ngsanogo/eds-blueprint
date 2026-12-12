"""Looking up who is behind a pseudonym, or which pseudonym someone was given.

It takes two people. One records a request: why, under which reference the
hospital files it, and whom it is about. Another, who sees the same, accepts
or refuses it. The first then opens what was accepted, for a week, and each
time is written down. Nobody is looked up who was not in the request.

The database holds these rules (`migrations/0005_requests.sql`). Who a person
is, the caller knows from the identity provider: it is never what they typed.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import datetime
from enum import StrEnum
from typing import NamedTuple

from psycopg import Connection, Error

from eds.nominative.correspondence import Identity, Pseudonym, check_keys
from eds.nominative.keys import Keys


class Purpose(StrEnum):
    """Why an identity may be looked up: the référentiel's purposes, and no other."""

    STUDY_RECONTACT = "study-recontact"
    GENETIC_FINDING = "genetic-finding"
    INCIDENTAL_FINDING = "incidental-finding"
    HEALTH_RISK = "health-risk"
    EXERCISE_OF_RIGHTS = "exercise-of-rights"
    MEDICAL_EMERGENCY = "medical-emergency"


class Reason(StrEnum):
    """Why a request is not answered, by the code the database gives."""

    UNKNOWN = "ER001"
    ALREADY_DECIDED = "ER002"
    CLOSED = "ER003"
    SAME_PERSON = "ER004"
    NOT_ACCEPTED = "ER005"
    NOT_THEIRS = "ER006"
    OTHER_KEYS = "ER007"


class RequestError(Exception):
    """A request cannot be recorded, decided or opened; `reason` says why."""

    def __init__(self, reason: Reason) -> None:
        super().__init__(reason.name.lower().replace("_", "-"))
        self.reason = reason


class Named(NamedTuple):
    """Someone a request is about, by the number the hospital knows them by."""

    numbering: str
    identifier: str


class Request(NamedTuple):
    """What the register says of a request. It names nobody."""

    number: int
    purpose: Purpose
    reference: str
    people: int
    recorded_by: str
    recorded_at: datetime
    decided_by: str | None
    decided_at: datetime | None
    accepted: bool | None
    open_until: datetime


class Person(NamedTuple):
    """Someone looked up, for a request."""

    pseudonym: Pseudonym
    numbering: str
    identifier: str
    identity: Identity


@contextmanager
def _answered() -> Iterator[None]:
    try:
        yield
    except Error as error:
        if error.sqlstate in set(Reason):
            # Without its cause: the reason says it all.
            raise RequestError(Reason(error.sqlstate)) from None
        raise


def ask(
    connection: Connection,
    keys: Keys,
    member: str,
    purpose: Purpose,
    reference: str,
    *,
    pseudonyms: Iterable[Pseudonym] = (),
    people: Iterable[Named] = (),
) -> int:
    """Records a request, and returns its number.

    Someone who exercises their rights is in `people`; every other purpose
    starts from `pseudonyms`.
    """
    marks = {keys.mark("person", *one): one for one in people}
    with _answered():
        row = connection.execute(
            "select correspondence.ask(%s, %s, %s, %s::bytea[], %s::text[], %s::bytea[], "
            "%s::bytea[], %s)",
            [
                member,
                purpose.value,
                reference,
                [bytes.fromhex(one) for one in dict.fromkeys(pseudonyms)],
                [one.numbering for one in marks.values()],
                [*marks],
                [keys.seal(one.identifier, "asked", mark) for mark, one in marks.items()],
                keys.mark("keys"),
            ],
        ).fetchone()
    assert row is not None  # noqa: S101 - a function that returns one value gives one row
    return int(row[0])


# How many of the requests that are closed are read: the register keeps them all.
CLOSED_READ = 100


def requests(connection: Connection) -> tuple[Request, ...]:
    """The requests that are open and the last of the others, the latest first."""
    rows = connection.execute(
        "select number, purpose, reference, people, recorded_by, recorded_at, decided_by, "
        "decided_at, accepted, open_until from correspondence.request "
        "where open_until > now() or number in (select number from correspondence.request "
        "where open_until <= now() order by number desc limit %s) order by number desc",
        [CLOSED_READ],
    ).fetchall()
    return tuple(Request(row[0], Purpose(row[1]), *row[2:]) for row in rows)


def request(connection: Connection, number: int) -> Request:
    row = connection.execute(
        "select number, purpose, reference, people, recorded_by, recorded_at, decided_by, "
        "decided_at, accepted, open_until from correspondence.request where number = %s",
        [number],
    ).fetchone()
    if row is None:
        raise RequestError(Reason.UNKNOWN)
    return Request(row[0], Purpose(row[1]), *row[2:])


def named(connection: Connection, keys: Keys, request: int) -> tuple[Pseudonym | Named, ...]:
    """Whom an open request is about: what the second person decides on."""
    rows = connection.execute(
        "select pseudonym, numbering, mark, identifier from correspondence.subject "
        "where request = %s order by number",
        [request],
    ).fetchall()
    return tuple(
        Pseudonym(pseudonym.hex())
        if pseudonym is not None
        else Named(numbering, keys.unseal(identifier, "asked", mark))
        for pseudonym, numbering, mark, identifier in rows
    )


def decide(connection: Connection, member: str, request: int, *, accepted: bool) -> None:
    """Has a second person accept a request, or refuse it: once, and for good."""
    with _answered():
        connection.execute("select correspondence.decide(%s, %s, %s)", [member, request, accepted])


def consult(connection: Connection, keys: Keys, member: str, request: int) -> tuple[Person, ...]:
    """The people an accepted request named, and who they are; those unknown here are missing."""
    check_keys(connection, keys)
    with _answered():
        found = connection.execute(
            "select pseudonym, numbering, mark, identifier, identity "
            "from correspondence.consult(%s, %s)",
            [member, request],
        ).fetchall()
    return tuple(
        Person(
            Pseudonym(pseudonym.hex()),
            numbering,
            keys.unseal(identifier, "identifier", mark),
            json.loads(keys.unseal(identity, "identity", mark)),
        )
        for pseudonym, numbering, mark, identifier, identity in found
    )


def close_requests(connection: Connection) -> int:
    """Forgets whom the requests that are closed named; returns how many they were."""
    row = connection.execute("select correspondence.close_requests()").fetchone()
    return int(row[0]) if row else 0
