"""Takes a copy of everything the warehouse holds about someone, for them to have.

It is asked with their pseudonym and nothing else. The copy says what the
sources deposited (`core`), under the data dictionary's names, and not what
OMOP makes of it. A stay and a prescriber, which the warehouse knows by a
pseudonym too, are numbered from 1: that tells them apart, and leads nowhere.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any, NamedTuple

from psycopg import Connection
from psycopg.sql import SQL, Identifier

from eds.intake.dictionary import PATIENT, STAY, DataField, Dictionary, Table
from eds.intake.values import Kind
from eds.nominative.correspondence import Pseudonym
from eds.warehouse.apart import hold
from eds.warehouse.omop import transform

# How many rows are in memory at once.
BATCH = 5_000
# The classifications whose codes the site's vocabulary names, as `0_kinds.sql` calls them.
CLASSIFICATIONS = (Kind.CIM10, Kind.CCAM, Kind.ATC)

type Value = str | int | None


class Held(NamedTuple):
    """Someone, and how many rows each table has about them."""

    pseudonym: Pseudonym
    rows: Mapping[str, int]


class Row(NamedTuple):
    """One row: whose, of which table, which source gave it, and its values (`shown`)."""

    person: int
    table: str
    source: str
    values: tuple[Value, ...]


@dataclass(frozen=True)
class Copy:
    """What the warehouse holds about some people, at one moment."""

    people: tuple[Held, ...]
    # What the codes found mean, by classification, where the vocabulary says it.
    meanings: Mapping[str, Mapping[str, str]]
    # Person by person, table by table, in the order of the days.
    rows: Iterator[Row]


def shown(table: Table) -> tuple[DataField, ...]:
    """The fields of a table's rows a copy has: all but whose they are, which it is about."""
    return tuple(
        column
        for column in table.reaching
        if not (column.refers == PATIENT or (table.id == PATIENT and column.id == table.key))
    )


def _text(value: Any) -> Value:
    if isinstance(value, date | datetime):
        return value.isoformat()
    return format(value, "f") if isinstance(value, Decimal) else value


def _numbers(connection: Connection, pseudonyms: Sequence[Pseudonym]) -> list[int | None]:
    """The warehouse's own number for each, or none."""
    rows = connection.execute(
        "select encode(pseudonym, 'hex'), person_id from core.person "
        "where pseudonym = any(%s::bytea[])",
        [[bytes.fromhex(one) for one in pseudonyms]],
    ).fetchall()
    known: dict[str, int] = dict(rows)
    return [known.get(one) for one in pseudonyms]


def _count(connection: Connection, table: Table, number: int | None) -> int:
    row = connection.execute(
        SQL("select count(*) from {} where patient_id = %s").format(Identifier("core", table.id)),
        [number],
    ).fetchone()
    return int(row[0]) if row else 0


def _meanings(connection: Connection, numbers: Sequence[int]) -> dict[str, dict[str, str]]:
    """What OMOP's tables were worked out with, for the codes of these people."""
    connection.execute("create temp table touched (person_id integer primary key) on commit drop")
    connection.execute("insert into touched select unnest(%s::integer[])", [list(numbers)])
    transform(connection, "0_kinds.sql", "2_concepts.sql")
    found: dict[str, dict[str, str]] = {}
    for kind, value, name in connection.execute(
        "select held.kind, held.value, concept.concept_name "
        "from held join omop.concept using (concept_id) "
        "where held.kind = any(%s) and concept.concept_id <> 0 "
        "order by held.kind, held.value",
        [[kind.name for kind in CLASSIFICATIONS]],
    ):
        found.setdefault(kind, {})[value] = name
    return found


def _rows(
    connection: Connection, dictionary: Dictionary, people: Sequence[tuple[int, Held]]
) -> Iterator[Row]:
    for rank, (number, held) in enumerate(people):
        stays = connection.execute(
            "select sejour_id from core.sejour where patient_id = %s "
            "group by sejour_id order by min(date_debut), sejour_id",
            [number],
        ).fetchall()
        stay = {row[0]: place for place, row in enumerate(stays, start=1)}
        prescriber: dict[int, int] = {}
        for table in dictionary.reaching:
            if not held.rows[table.id]:
                continue
            columns = shown(table)
            query = SQL(
                "select deposit.source, {} from {} as held join core.deposit using (deposit_id) "
                "where held.patient_id = %s order by held.{}, held.row_id"
            ).format(
                SQL(", ").join(Identifier("held", column.id) for column in columns),
                Identifier("core", table.id),
                Identifier(table.collected),
            )
            with connection.cursor(name="copied") as cursor:
                cursor.itersize = BATCH
                cursor.execute(query, [number])
                for source, *values in cursor:
                    for place, column in enumerate(columns):
                        if values[place] is None:
                            continue
                        if STAY in (column.refers, table.id) and column.kind is Kind.IDENTIFIER:
                            values[place] = stay.get(values[place])
                        elif column.kind is Kind.RPPS:
                            values[place] = prescriber.setdefault(
                                values[place], len(prescriber) + 1
                            )
                    yield Row(rank, table.id, source, tuple(map(_text, values)))


@contextmanager
def about(
    connection: Connection, dictionary: Dictionary, pseudonyms: Sequence[Pseudonym]
) -> Iterator[Copy]:
    """A copy of all there is about these people, as it is now; read it before leaving."""
    with connection.transaction():
        # Counts, meanings and rows are those of one moment, whatever is loaded meanwhile.
        connection.execute("set transaction isolation level repeatable read")
        hold(connection)
        numbers = _numbers(connection, pseudonyms)
        people = [
            (
                number if number is not None else 0,
                Held(
                    pseudonym,
                    {table.id: _count(connection, table, number) for table in dictionary.reaching},
                ),
            )
            for pseudonym, number in zip(pseudonyms, numbers, strict=True)
        ]
        meanings = _meanings(connection, [number for number in numbers if number is not None])
        yield Copy(
            tuple(held for _, held in people), meanings, _rows(connection, dictionary, people)
        )
