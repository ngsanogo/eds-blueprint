"""Looking up who is behind a pseudonym, or which pseudonym someone was given.

It takes two people. One records a request: why, under which reference the
hospital files it, and whom it is about. Another, who sees the same, accepts
or refuses it. The first then opens what was accepted, for a week, and each
time is written down. Nobody is looked up who was not in the request.

Someone who exercises their rights asks for something to be done: to have
their data, to leave the warehouse, to be there and used no more, or to be
used again. The request says which, and once it is
accepted the first person has it carried out. This zone does not reach the
warehouse: it says what is to be done there, and is told when it was.

The database holds these rules (`migrations/0005_requests.sql` and
`0006_rights.sql`). Who a person is, the caller knows from the identity
provider: it is never what they typed.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import date, datetime
from enum import StrEnum
from typing import Any, NamedTuple

from psycopg import Connection, Error
from psycopg.sql import SQL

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


class Claim(StrEnum):
    """What someone who exercises their rights asks for."""

    ACCESS = "access"
    ERASURE = "erasure"
    # Kept, and used no more; then used again.
    RESTRICTION = "restriction"
    RESTRICTION_END = "restriction-end"


class Reason(StrEnum):
    """Why a request is not answered, by the code the database gives."""

    UNKNOWN = "ER001"
    ALREADY_DECIDED = "ER002"
    CLOSED = "ER003"
    SAME_PERSON = "ER004"
    NOT_ACCEPTED = "ER005"
    NOT_THEIRS = "ER006"
    OTHER_KEYS = "ER007"
    NOTHING_TO_DO = "ER008"
    ALREADY_DONE = "ER009"
    NOT_LOOKED_UP = "ER010"


class RequestError(Exception):
    """A request cannot be recorded, decided or opened; `reason` says why."""

    def __init__(self, reason: Reason) -> None:
        super().__init__(reason.name.lower().replace("_", "-"))
        self.reason = reason


class Named(NamedTuple):
    """Someone a request is about, by the number the hospital knows them by."""

    numbering: str
    identifier: str


class Exercise(NamedTuple):
    """What became of the rights someone exercised."""

    # How many of the people of the request the table knew.
    people: int
    asked_at: datetime
    done_at: datetime | None
    # For a copy alone: when the team had it in hand.
    handed_at: datetime | None


class ToDo(NamedTuple):
    """What an accepted request has done in the warehouse."""

    request: int
    claim: Claim
    # Whether the warehouse answered once already.
    done: bool
    # Whose data is asked for. Who leaves is in the list of the forgotten.
    pseudonyms: tuple[Pseudonym, ...]


class Request(NamedTuple):
    """What the register says of a request. It names nobody."""

    number: int
    purpose: Purpose
    reference: str
    claim: Claim | None
    # The day the hospital received it, for someone who exercises their rights.
    received_on: date | None
    people: int
    recorded_by: str
    recorded_at: datetime
    decided_by: str | None
    decided_at: datetime | None
    accepted: bool | None
    open_until: datetime
    exercise: Exercise | None

    @property
    def answered_at(self) -> datetime | None:
        """When whoever exercised their rights had what they asked for, or the team had it."""
        if self.exercise is None:
            return None
        return self.exercise.handed_at if self.claim is Claim.ACCESS else self.exercise.done_at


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
    claim: Claim | None = None,
    received_on: date | None = None,
) -> int:
    """Records a request, and returns its number.

    Someone who exercises their rights is in `people`, with what they ask for
    and the day the hospital received it; every other purpose starts from
    `pseudonyms`.
    """
    marks = {keys.mark("person", *one): one for one in people}
    with _answered():
        row = connection.execute(
            "select correspondence.ask(%s, %s, %s, %s, %s, %s::bytea[], %s::text[], "
            "%s::bytea[], %s::bytea[], %s)",
            [
                member,
                purpose.value,
                reference,
                claim.value if claim is not None else None,
                received_on,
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
_REGISTER = SQL(
    "select number, purpose, reference, claim, received_on, request.people, recorded_by, "
    "recorded_at, decided_by, decided_at, accepted, open_until, "
    "exercise.people, asked_at, done_at, handed_at "
    "from correspondence.request left join correspondence.exercise on exercise.request = number "
)


def _read(row: tuple[Any, ...]) -> Request:
    *held, known, asked_at, done_at, handed_at = row
    number, purpose, reference, claim, *rest = held
    exercise = Exercise(known, asked_at, done_at, handed_at) if asked_at is not None else None
    what = Claim(claim) if claim is not None else None
    return Request._make((number, Purpose(purpose), reference, what, *rest, exercise))


def requests(connection: Connection) -> tuple[Request, ...]:
    """The requests that are open and the last of the others, the latest first."""
    rows = connection.execute(
        _REGISTER
        + SQL(
            "where open_until > now() or number in "
            "(select number from correspondence.request "
            "where open_until <= now() order by number desc limit %s) order by number desc"
        ),
        [CLOSED_READ],
    ).fetchall()
    return tuple(_read(row) for row in rows)


def request(connection: Connection, number: int) -> Request:
    row = connection.execute(_REGISTER + SQL("where number = %s"), [number]).fetchone()
    if row is None:
        raise RequestError(Reason.UNKNOWN)
    return _read(row)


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


def carry_out(connection: Connection, keys: Keys, member: str, request: int) -> None:
    """Has what an accepted request asks for done: once, and for good.

    Whoever asks to leave the warehouse opposes being there from today.
    """
    check_keys(connection, keys)
    # Each number goes from the request to the register of oppositions, sealed for it.
    rows = connection.execute(
        "select mark, identifier from correspondence.subject "
        "where request = %s and mark is not null order by number",
        [request],
    ).fetchall()
    opposing = [
        keys.seal(keys.unseal(sealed, "asked", mark), "opposition", mark) for mark, sealed in rows
    ]
    with _answered():
        connection.execute(
            "select correspondence.carry_out(%s, %s, %s::bytea[], %s::bytea[], %s)",
            [member, request, [mark for mark, _ in rows], opposing, keys.mark("keys")],
        )


def to_carry_out(connection: Connection) -> tuple[ToDo, ...]:
    """What the warehouse is to be asked, for the service that reaches it."""
    rows = connection.execute("select * from correspondence.to_carry_out()").fetchall()
    return tuple(
        ToDo(
            request,
            Claim(claim),
            done,
            tuple(Pseudonym(one.hex()) for one in pseudonyms or ()),
        )
        for request, claim, done, pseudonyms in rows
    )


def carried_out(connection: Connection, request: int) -> None:
    """Writes down that the warehouse did what this request asked for."""
    connection.execute("select correspondence.carried_out(%s)", [request])


def handed_over(connection: Connection, member: str, request: int) -> None:
    """Writes down that the team has the copy that someone asked for."""
    connection.execute("select correspondence.handed_over(%s, %s)", [member, request])


def looked_up(connection: Connection, request: int) -> bool:
    """Whether who recorded a request saw whom it names."""
    row = connection.execute("select correspondence.looked_up(%s)", [request]).fetchone()
    return row is not None and bool(row[0])


def numberings(connection: Connection) -> tuple[str, ...]:
    """Whose numbers the people of the table bear, whatever the catalogue of sources says now."""
    rows = connection.execute("select correspondence.numberings()").fetchall()
    return tuple(numbering for (numbering,) in rows)


def close_requests(connection: Connection) -> int:
    """Forgets whom the requests that are closed named; returns how many they were."""
    row = connection.execute("select correspondence.close_requests()").fetchone()
    return int(row[0]) if row else 0
