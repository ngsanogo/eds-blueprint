"""The table of correspondence: which pseudonym stands for which person.

A pseudonym is drawn at random the first time an identifier is met, and found
again ever after: nothing of the identifier goes into it, so that nobody can
compute one from the other, whatever they know, without this table.

Two people who come to this table have different rights (`migrations/`):
whoever pseudonymises a deposit files identities and cannot read them back;
whoever re-identifies says why, and the database writes it down first.
"""

from __future__ import annotations

import json
import secrets
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
from typing import Any, LiteralString, NamedTuple, NewType

from psycopg import Connection

from eds.nominative.keys import Keys, KeysError

PACKAGE = "eds.nominative"
# 128 bits, as the registry's SEC-PSE-1.3 claims: not a UUID, which holds 122.
PSEUDONYM_BYTES = 16
# One deposit at a time: two would draw two pseudonyms for one newcomer.
LOCK = 8_421_002

# The sixteen bytes drawn, in hexadecimal.
Pseudonym = NewType("Pseudonym", str)
# What a deposit says of someone and the warehouse is not told: a name, a birth date…
Identity = Mapping[str, str | None]


class Purpose(StrEnum):
    """Why an identity may be looked up: the référentiel's purposes, and no other."""

    STUDY_RECONTACT = "study-recontact"
    GENETIC_FINDING = "genetic-finding"
    INCIDENTAL_FINDING = "incidental-finding"
    HEALTH_RISK = "health-risk"
    EXERCISE_OF_RIGHTS = "exercise-of-rights"
    MEDICAL_EMERGENCY = "medical-emergency"


class Newcomer(NamedTuple):
    """Someone a deposit speaks of, as it identifies them."""

    identifier: str
    identity: Identity
    verified_on: date


class Person(NamedTuple):
    """Someone looked up, for a purpose."""

    pseudonym: Pseudonym
    numbering: str
    identifier: str
    identity: Identity


@dataclass
class Tally:
    """What filing a deposit changed, in numbers alone."""

    new_people: int = 0
    known_people: int = 0
    changed_identities: int = 0
    new_stays: int = 0
    known_stays: int = 0
    # Stays the hospital has since given to another patient.
    moved_stays: int = 0
    new_professionals: int = 0
    known_professionals: int = 0


def _drawn() -> bytes:
    return secrets.token_bytes(PSEUDONYM_BYTES)


def _check_keys(connection: Connection, keys: Keys) -> bool:
    """Whether the table was begun; refuses keys that are not those it was begun with."""
    held = connection.execute("select mark, sealed from correspondence.sealed_with").fetchone()
    if held is None:
        return False
    mark, sealed = held
    if mark != keys.mark("keys"):
        raise KeysError("these keys are not those the table of correspondence was sealed with")
    keys.unseal(sealed, "keys", mark)
    return True


@dataclass
class Correspondence:
    """Gives every identifier of a deposit its pseudonym, inside one transaction."""

    connection: Connection
    keys: Keys
    tally: Tally = field(default_factory=Tally)

    def begin(self) -> None:
        """To be called first, in the transaction that files the deposit."""
        self.connection.execute("select pg_advisory_xact_lock(%s)", [LOCK])
        if not _check_keys(self.connection, self.keys):
            mark = self.keys.mark("keys")
            self.connection.execute(
                "insert into correspondence.sealed_with (mark, sealed) values (%s, %s)",
                [mark, self.keys.seal("keys", "keys", mark)],
            )

    def _known(self, query: LiteralString, marks: Iterable[bytes]) -> dict[bytes, tuple[Any, ...]]:
        rows = self.connection.execute(query, [list(marks)]).fetchall()
        return {row[0]: row[1:] for row in rows}

    def people(self, numbering: str, batch: Sequence[Newcomer]) -> dict[str, Pseudonym]:
        """The pseudonym of each, whose identity is filed when it is new or newly checked."""
        marks = {self.keys.mark("person", numbering, one.identifier): one for one in batch}
        known = self._known(
            "select mark, pseudonym, identity_mark, verified_on from correspondence.person "
            "where mark = any(%s)",
            marks,
        )
        given: dict[str, Pseudonym] = {}
        new, changed = [], []
        for mark, one in marks.items():
            identity = json.dumps(dict(one.identity), ensure_ascii=False, sort_keys=True)
            identity_mark = self.keys.mark("identity", mark, identity)
            if mark not in known:
                pseudonym = _drawn()
                sealed = self.keys.seal(one.identifier, "identifier", mark)
                sealed_identity = self.keys.seal(identity, "identity", mark)
                new.append((pseudonym, mark, sealed, sealed_identity, identity_mark, one))
            else:
                pseudonym, held_mark, verified_on = known[mark]
                if held_mark != identity_mark and one.verified_on >= verified_on:
                    sealed_identity = self.keys.seal(identity, "identity", mark)
                    changed.append((mark, sealed_identity, identity_mark, one.verified_on))
            given[one.identifier] = Pseudonym(pseudonym.hex())
        if new:
            self.connection.execute(
                "insert into correspondence.person (pseudonym, numbering, mark, identifier, "
                "identity, identity_mark, verified_on) "
                "select pseudonym, %s, mark, identifier, identity, identity_mark, verified_on "
                "from unnest(%s::bytea[], %s::bytea[], %s::bytea[], %s::bytea[], %s::bytea[], "
                "%s::date[]) as new (pseudonym, mark, identifier, identity, identity_mark, "
                "verified_on)",
                [
                    numbering,
                    *([row[column] for row in new] for column in range(5)),
                    [row[5].verified_on for row in new],
                ],
            )
        if changed:
            self.connection.execute(
                "update correspondence.person set identity = new.identity, "
                "identity_mark = new.identity_mark, verified_on = new.verified_on "
                "from unnest(%s::bytea[], %s::bytea[], %s::bytea[], %s::date[]) "
                "as new (mark, identity, identity_mark, verified_on) where person.mark = new.mark",
                [[row[column] for row in changed] for column in range(4)],
            )
        self.tally.new_people += len(new)
        self.tally.known_people += len(known)
        self.tally.changed_identities += len(changed)
        return given

    def stays(self, numbering: str, batch: Sequence[tuple[str, Pseudonym]]) -> dict[str, Pseudonym]:
        """The pseudonym of each stay, given with that of its patient."""
        marks = {self.keys.mark("stay", numbering, stay): (stay, of) for stay, of in batch}
        known = self._known(
            "select mark, pseudonym, person from correspondence.stay where mark = any(%s)", marks
        )
        given: dict[str, Pseudonym] = {}
        new, moved = [], []
        for mark, (stay, of) in marks.items():
            person = bytes.fromhex(of)
            if mark not in known:
                pseudonym = _drawn()
                new.append((pseudonym, person, mark, self.keys.seal(stay, "identifier", mark)))
            else:
                pseudonym, held = known[mark]
                if held != person:
                    moved.append((mark, person))
            given[stay] = Pseudonym(pseudonym.hex())
        if new:
            self.connection.execute(
                "insert into correspondence.stay (pseudonym, person, numbering, mark, identifier) "
                "select pseudonym, person, %s, mark, identifier "
                "from unnest(%s::bytea[], %s::bytea[], %s::bytea[], %s::bytea[]) "
                "as new (pseudonym, person, mark, identifier)",
                [numbering, *([row[column] for row in new] for column in range(4))],
            )
        if moved:
            self.connection.execute(
                "update correspondence.stay set person = new.person "
                "from unnest(%s::bytea[], %s::bytea[]) as new (mark, person) "
                "where stay.mark = new.mark",
                [[row[column] for row in moved] for column in range(2)],
            )
        self.tally.new_stays += len(new)
        self.tally.known_stays += len(known)
        self.tally.moved_stays += len(moved)
        return given

    def professionals(self, numbers: Iterable[str]) -> dict[str, Pseudonym]:
        """The pseudonym of each professional, whose number is one for the whole country."""
        marks = {self.keys.mark("professional", number): number for number in numbers}
        known = self._known(
            "select mark, pseudonym from correspondence.professional where mark = any(%s)", marks
        )
        new = [
            (_drawn(), mark, self.keys.seal(number, "identifier", mark))
            for mark, number in marks.items()
            if mark not in known
        ]
        if new:
            self.connection.execute(
                "insert into correspondence.professional (pseudonym, mark, identifier) "
                "select * from unnest(%s::bytea[], %s::bytea[], %s::bytea[])",
                [[row[column] for row in new] for column in range(3)],
            )
        self.tally.new_professionals += len(new)
        self.tally.known_professionals += len(known)
        drawn = {mark: pseudonym for pseudonym, mark, _ in new}
        return {
            number: Pseudonym((known[mark][0] if mark in known else drawn[mark]).hex())
            for mark, number in marks.items()
        }


def consult(
    connection: Connection,
    keys: Keys,
    purpose: Purpose,
    request: str,
    *,
    pseudonyms: Iterable[Pseudonym] = (),
    identifiers: Iterable[tuple[str, str]] = (),
) -> tuple[Person, ...]:
    """Who these pseudonyms stand for, or which these people were given.

    `identifiers` are pairs: whose numbers, and the number. `request` is the
    recorded request this answers. Both are written down by the database,
    with the caller's account, before it answers.
    """
    _check_keys(connection, keys)
    found = connection.execute(
        "select pseudonym, numbering, mark, identifier, identity "
        "from correspondence.consult(%s, %s, %s::bytea[], %s::bytea[])",
        [
            purpose.value,
            request,
            [bytes.fromhex(pseudonym) for pseudonym in pseudonyms],
            [keys.mark("person", numbering, identifier) for numbering, identifier in identifiers],
        ],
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
