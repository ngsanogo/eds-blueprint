"""Looking up who is behind a pseudonym, or which pseudonym someone was given.

It takes two people. One records a request: why, under which reference the
hospital files it, and whom it is about. Another, who sees the same, accepts
or refuses it. The first then opens what was accepted, for a week, and each
time is written down. Nobody is looked up who was not in the request.

Someone who exercises their rights asks for something to be done: to have
their data, to leave the warehouse, to be there and used no more, or to be
used again. The request says which, and once it is accepted the first person
has it carried out.

A study that looks for people, or a warning to whoever was given a drug, may
say what happened to them instead of naming them. They are looked for before
anyone accepts: the second person sees how many they are, the first does not,
and no one is added after.

A medical emergency is told to the hospital's data-protection officer, from
the moment it is accepted.

This zone does not reach the warehouse: it says what is to be done there, or
whom to look for, and is told the answer.

The database holds these rules (`migrations/0005_requests.sql` and those
after it). Who a person is, the caller knows from the identity
provider: it is never what they typed.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from datetime import date, datetime
from enum import StrEnum
from typing import Any, NamedTuple

from psycopg import Connection, Error
from psycopg.sql import SQL
from psycopg.types.json import Jsonb
from pydantic import ValidationError

from eds.intake.criteria import Criteria, Event
from eds.nominative.correspondence import Identity, Pseudonym, check_keys
from eds.nominative.keys import Keys

# How many people a request may name or describe.
MOST_PEOPLE = 10_000


class Purpose(StrEnum):
    """Why an identity may be looked up: the référentiel's purposes, and no other."""

    STUDY_RECONTACT = "study-recontact"
    GENETIC_FINDING = "genetic-finding"
    INCIDENTAL_FINDING = "incidental-finding"
    HEALTH_RISK = "health-risk"
    EXERCISE_OF_RIGHTS = "exercise-of-rights"
    MEDICAL_EMERGENCY = "medical-emergency"


# Those that may start from what happened to people.
DESCRIBES = frozenset({Purpose.STUDY_RECONTACT, Purpose.HEALTH_RISK})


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
    NOT_SELECTED = "ER011"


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


# The codes some row of the warehouse bears, and their names: the others are nowhere in it.
type Codes = Mapping[Event, Mapping[str, str]]


class ToSelect(NamedTuple):
    """Whom a request describes, to be looked for in the warehouse."""

    request: int
    # Nothing when they were not written by this version, which cannot read them.
    criteria: Criteria | None


class Search(StrEnum):
    """How the search for the people a request describes ended."""

    DONE = "done"
    # It lasted too long, or could not be made. There will be no other.
    STOPPED = "stopped"


class Selection(NamedTuple):
    """Whom a request describes, and what became of the search for them."""

    criteria: Criteria | None
    search: Search | None
    # Once the request is accepted: `found` says them to who decides.
    codes: Codes | None


class Found(NamedTuple):
    """What the warehouse answered, for the person who accepts or refuses."""

    people: int
    codes: Codes

    @property
    def is_acceptable(self) -> bool:
        return 0 < self.people <= MOST_PEOPLE


class ToTell(NamedTuple):
    """A medical emergency that opened identities, and that the officer was not told of yet."""

    request: int
    reference: str
    people: int
    recorded_by: str
    recorded_at: datetime
    decided_by: str
    decided_at: datetime
    open_until: datetime


class Request(NamedTuple):
    """What the register says of a request. It names nobody."""

    number: int
    purpose: Purpose
    reference: str
    claim: Claim | None
    # The day the hospital received it, for someone who exercises their rights.
    received_on: date | None
    # How many it names. How many it describes is known once it is accepted.
    people: int | None
    recorded_by: str
    recorded_at: datetime
    decided_by: str | None
    decided_at: datetime | None
    accepted: bool | None
    open_until: datetime
    exercise: Exercise | None
    selection: Selection | None
    # When the data-protection officer was told, for a medical emergency.
    officer_told_at: datetime | None

    @property
    def is_stopped(self) -> bool:
        """Whether the search for its people was given up, which closed it."""
        return self.selection is not None and self.selection.search is Search.STOPPED

    def is_open(self, now: datetime) -> bool:
        # Those two closed it, by the database's clock and not by this one.
        return self.open_until > now and self.accepted is not False and not self.is_stopped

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
    criteria: Criteria | None = None,
) -> int:
    """Records a request, and returns its number.

    Someone who exercises their rights is in `people`, with what they ask for
    and the day the hospital received it; every other purpose starts from
    `pseudonyms`, and some of them from `criteria` instead (`DESCRIBES`).
    """
    marks = {keys.mark("person", *one): one for one in people}
    with _answered():
        row = connection.execute(
            "select correspondence.ask(%s, %s, %s, %s, %s, %s, %s::bytea[], %s::text[], "
            "%s::bytea[], %s::bytea[], %s)",
            [
                member,
                purpose.value,
                reference,
                claim.value if claim is not None else None,
                received_on,
                Jsonb(criteria.model_dump(mode="json")) if criteria is not None else None,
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
    "exercise.people, asked_at, done_at, handed_at, criteria, search, codes, officer_told_at "
    "from correspondence.request left join correspondence.exercise on exercise.request = number "
)


def _criteria(held: object) -> Criteria | None:
    """Criteria as they were recorded; nothing when a version that wrote them otherwise did.

    The register outlives the way they are written, and is read whole: one
    old request does not take the others away.
    """
    try:
        return Criteria.model_validate(held)
    except ValidationError:
        return None


def _codes(held: Mapping[str, Mapping[str, str]]) -> Codes:
    """Those of the events this version knows, for the same reason."""
    return {event: held[event.value] for event in Event if event.value in held}


def _read(row: tuple[Any, ...]) -> Request:
    *held, known, asked_at, done_at, handed_at, criteria, search, codes, officer_told_at = row
    number, purpose, reference, claim, *rest = held
    exercise = Exercise(known, asked_at, done_at, handed_at) if asked_at is not None else None
    what = Claim(claim) if claim is not None else None
    selection = None
    if criteria is not None:
        selection = Selection(
            _criteria(criteria),
            Search(search) if search is not None else None,
            _codes(codes) if codes is not None else None,
        )
    return Request._make(
        (number, Purpose(purpose), reference, what, *rest, exercise, selection, officer_told_at)
    )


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


def found(connection: Connection, member: str, request: int) -> Found | None:
    """What the warehouse answered to an open request, for someone who may decide on it.

    Nothing to who recorded it: a count answers any question about one person,
    once the criteria are narrow enough.
    """
    row = connection.execute(
        "select people, codes from correspondence.found(%s, %s)", [member, request]
    ).fetchone()
    return Found(row[0], _codes(row[1])) if row else None


def decide(connection: Connection, member: str, request: int, *, accepted: bool) -> None:
    """Has a second person accept a request, or refuse it: once, and for good."""
    with _answered():
        connection.execute("select correspondence.decide(%s, %s, %s)", [member, request, accepted])


def consult(
    connection: Connection, keys: Keys, member: str, request: int, *, as_file: bool = False
) -> tuple[Person, ...]:
    """The people an accepted request named, and who they are; those unknown here are missing.

    The register tells a list that leaves as a file from one read on a page.
    """
    check_keys(connection, keys)
    with _answered():
        found = connection.execute(
            "select pseudonym, numbering, mark, identifier, identity "
            "from correspondence.consult(%s, %s, %s)",
            [member, request, as_file],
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


def to_select(connection: Connection) -> tuple[ToSelect, ...]:
    """Whom the warehouse is to be searched for, for the service that reaches it."""
    rows = connection.execute("select * from correspondence.to_select()").fetchall()
    return tuple(ToSelect(number, _criteria(said)) for number, said in rows)


def selected(
    connection: Connection,
    request: int,
    people: int,
    pseudonyms: Iterable[Pseudonym],
    codes: Codes,
) -> None:
    """Writes down whom a request describes: once, and nobody is added after."""
    connection.execute(
        "select correspondence.selected(%s, %s, %s::bytea[], %s)",
        [request, people, [bytes.fromhex(one) for one in pseudonyms], Jsonb(codes)],
    )


def search_stopped(connection: Connection, request: int) -> None:
    """Closes a request whose people will not be found: nobody is kept waiting for it."""
    connection.execute("select correspondence.search_stopped(%s)", [request])


def to_tell(connection: Connection) -> tuple[ToTell, ...]:
    """What the data-protection officer was not told yet, for the service that writes to them."""
    rows = connection.execute("select * from correspondence.to_tell()").fetchall()
    return tuple(ToTell._make(row) for row in rows)


def told(connection: Connection, request: int) -> None:
    """Writes down that the hospital's mail relay took the message about this request."""
    connection.execute("select correspondence.told(%s)", [request])


def close_requests(connection: Connection) -> int:
    """Forgets whom the requests that are closed named; returns how many they were."""
    row = connection.execute("select correspondence.close_requests()").fetchone()
    return int(row[0]) if row else 0
