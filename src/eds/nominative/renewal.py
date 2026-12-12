"""Renews the keys of the table of correspondence, without anyone losing their pseudonym.

Every row is read with the keys it was sealed with and sealed again with the
new ones, in one transaction: the table is under one pair of keys or the
other, never both. A run that stops leaves it as it was.

The new keys are in the secrets store, and saved, before this begins. Which
pair the table is under is asked of the table itself: a renewal cut short, or
a table restored from a backup older than the last one, is taken up from there.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from itertools import batched
from typing import Any, LiteralString, NamedTuple

from psycopg import Connection

from eds.nominative.correspondence import LOCK
from eds.nominative.keys import Keys, KeysError

# Holds the right to read every identity; nobody signs in as it.
ACCOUNT = "eds_renewal"
# How many rows are in memory at once.
BATCH = 5_000


class Renewed(NamedTuple):
    """How many rows were sealed again."""

    people: int
    stays: int
    professionals: int
    words: int
    # People that open requests name.
    asked: int


def sealed_with(connection: Connection, candidates: Sequence[Keys]) -> int:
    """Which of these keys open the table; the first when it holds nobody yet."""
    held = connection.execute("select mark, sealed from correspondence.sealed_with").fetchone()
    if held is None:
        return 0
    mark, sealed = held
    for rank, keys in enumerate(candidates):
        if keys.mark("keys") == mark:
            keys.unseal(sealed, "keys", mark)
            return rank
    raise KeysError("none of these keys is the one the table of correspondence was sealed with")


def lend(connection: Connection) -> None:
    """Lets the account that pseudonymises renew the keys; said by the server's administrator."""
    connection.execute(
        "grant eds_renewal to eds_pseudonymisation with inherit false, set true, admin false"
    )


def take_back(connection: Connection) -> None:
    connection.execute("revoke eds_renewal from eds_pseudonymisation")


type Again = Callable[[Keys, Keys, tuple[Any, ...]], tuple[Any, ...]]


def _person(held: Keys, new: Keys, row: tuple[Any, ...]) -> tuple[Any, ...]:
    pseudonym, numbering, old, sealed, sealed_identity = row
    identifier = held.unseal(sealed, "identifier", old)
    identity = held.unseal(sealed_identity, "identity", old)
    mark = new.mark("person", numbering, identifier)
    return (
        pseudonym,
        mark,
        new.seal(identifier, "identifier", mark),
        new.seal(identity, "identity", mark),
        new.mark("identity", mark, identity),
    )


def _stay(held: Keys, new: Keys, row: tuple[Any, ...]) -> tuple[Any, ...]:
    pseudonym, numbering, old, sealed = row
    identifier = held.unseal(sealed, "identifier", old)
    mark = new.mark("stay", numbering, identifier)
    return pseudonym, mark, new.seal(identifier, "identifier", mark)


def _professional(held: Keys, new: Keys, row: tuple[Any, ...]) -> tuple[Any, ...]:
    pseudonym, old, sealed = row
    identifier = held.unseal(sealed, "identifier", old)
    mark = new.mark("professional", identifier)
    return pseudonym, mark, new.seal(identifier, "identifier", mark)


def _word(held: Keys, new: Keys, row: tuple[Any, ...]) -> tuple[Any, ...]:
    number, numbering, old, sealed = row
    identifier = held.unseal(sealed, "opposition", old)
    mark = new.mark("person", numbering, identifier)
    return number, mark, new.seal(identifier, "opposition", mark)


def _subject(held: Keys, new: Keys, row: tuple[Any, ...]) -> tuple[Any, ...]:
    number, numbering, old, sealed = row
    identifier = held.unseal(sealed, "asked", old)
    mark = new.mark("person", numbering, identifier)
    return number, mark, new.seal(identifier, "asked", mark)


# What reads the rows of a table, and what writes them back sealed again.
_PEOPLE: tuple[LiteralString, LiteralString, Again] = (
    "select pseudonym, numbering, mark, identifier, identity from correspondence.person",
    "update correspondence.person as held set mark = new.mark, identifier = new.identifier, "
    "identity = new.identity, identity_mark = new.identity_mark "
    "from unnest(%s::bytea[], %s::bytea[], %s::bytea[], %s::bytea[], %s::bytea[]) "
    "as new (pseudonym, mark, identifier, identity, identity_mark) "
    "where held.pseudonym = new.pseudonym",
    _person,
)
_STAYS: tuple[LiteralString, LiteralString, Again] = (
    "select pseudonym, numbering, mark, identifier from correspondence.stay",
    "update correspondence.stay as held set mark = new.mark, identifier = new.identifier "
    "from unnest(%s::bytea[], %s::bytea[], %s::bytea[]) as new (pseudonym, mark, identifier) "
    "where held.pseudonym = new.pseudonym",
    _stay,
)
_PROFESSIONALS: tuple[LiteralString, LiteralString, Again] = (
    "select pseudonym, mark, identifier from correspondence.professional",
    "update correspondence.professional as held set mark = new.mark, identifier = new.identifier "
    "from unnest(%s::bytea[], %s::bytea[], %s::bytea[]) as new (pseudonym, mark, identifier) "
    "where held.pseudonym = new.pseudonym",
    _professional,
)
_WORDS: tuple[LiteralString, LiteralString, Again] = (
    "select number, numbering, mark, identifier from correspondence.opposition",
    "update correspondence.opposition as held set mark = new.mark, identifier = new.identifier "
    "from unnest(%s::bigint[], %s::bytea[], %s::bytea[]) as new (number, mark, identifier) "
    "where held.number = new.number",
    _word,
)
_SUBJECTS: tuple[LiteralString, LiteralString, Again] = (
    "select number, numbering, mark, identifier from correspondence.subject where mark is not null",
    "update correspondence.subject as held set mark = new.mark, identifier = new.identifier "
    "from unnest(%s::bigint[], %s::bytea[], %s::bytea[]) as new (number, mark, identifier) "
    "where held.number = new.number",
    _subject,
)


def _seal_again(
    connection: Connection,
    held: Keys,
    new: Keys,
    table: tuple[LiteralString, LiteralString, Again],
) -> int:
    read, write, again = table
    count = 0
    # It reads the rows as they were when it was opened, and none of those written meanwhile.
    with connection.cursor(name="sealed") as rows:
        rows.itersize = BATCH
        rows.execute(read)
        for batch in batched(rows, BATCH, strict=False):
            sealed = [again(held, new, row) for row in batch]
            done = connection.execute(write, [list(column) for column in zip(*sealed, strict=True)])
            count += done.rowcount
    return count


def renew(connection: Connection, held: Keys, new: Keys) -> Renewed:
    """Seals everything again; `lend` was said before, or the database refuses."""
    with connection.transaction():
        # Waits for a deposit being filed, and has the next one wait.
        connection.execute("select pg_advisory_xact_lock(%s)", [LOCK])
        sealed_with(connection, [held])
        connection.execute("set local role eds_renewal")
        # Waits for a request being recorded, and has the next one wait.
        connection.execute("select from correspondence.sealed_with for update")
        renewed = Renewed(
            *(
                _seal_again(connection, held, new, table)
                for table in (_PEOPLE, _STAYS, _PROFESSIONALS, _WORDS, _SUBJECTS)
            )
        )
        mark = new.mark("keys")
        connection.execute(
            "update correspondence.sealed_with set mark = %s, sealed = %s",
            [mark, new.seal("keys", "keys", mark)],
        )
        connection.execute(
            "insert into correspondence.renewal (people, stays, professionals, words, asked) "
            "values (%s, %s, %s, %s, %s)",
            [*renewed],
        )
    return renewed
