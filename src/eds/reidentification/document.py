"""Sets the copy of someone's data as they read it: in French, each code with its meaning.

The copy is read as it is written out: however long someone's care was, a
few rows of it are in memory.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from functools import cache
from itertools import islice

from eds.intake.answers import Answer
from eds.intake.dictionary import STAY, DataField, Reaches, Table, platform_dictionary
from eds.intake.values import Kind
from eds.nominative.correspondence import Pseudonym
from eds.nominative.requests import Person
from eds.reidentification.texts import french
from eds.warehouse.person import Row, Value, shown


@dataclass(frozen=True)
class Listed:
    """One table of someone's copy; its rows are read once."""

    label: str
    columns: tuple[str, ...]
    rows: Iterator[list[str]]


@dataclass(frozen=True)
class Part:
    """What is held about one person: who they are, how much there is, then all of it."""

    person: Person
    identity: tuple[tuple[str, str], ...]
    counts: tuple[tuple[str, int], ...]
    tables: Iterator[Listed]


def identity_value(item: DataField, value: str | None) -> str:
    """A value of an identity as a person reads it, and not as a deposit writes it."""
    if value is None:
        return ""
    if item.kind is Kind.DATE:
        return f"{date.fromisoformat(value):%d/%m/%Y}"
    meaning = platform_dictionary().values.get(item.list or "", {}).get(value)
    return value if meaning is None else french(meaning)


def parts(answer: Answer, people: Mapping[Pseudonym, Person]) -> Iterator[Part]:
    """Each person of a copy in turn: a part is read whole before the next."""
    dictionary = platform_dictionary()
    for held in answer.people:
        person = people[held.pseudonym]
        yield Part(
            person=person,
            identity=tuple(
                (french(item.label), identity_value(item, person.identity.get(item.id)))
                for item in dictionary.identity
            ),
            counts=tuple(
                (french(dictionary.by_id[table].label), count) for table, count in held.rows.items()
            ),
            tables=_tables(answer, held.rows),
        )


def _tables(answer: Answer, rows: Mapping[str, int]) -> Iterator[Listed]:
    for name, count in rows.items():
        if count:
            table = platform_dictionary().by_id[name]
            columns = shown(table)
            yield Listed(
                label=french(table.label),
                columns=(*map(_heading, columns), "Source"),
                rows=_rows(table, columns, islice(answer.rows, count), answer.meanings),
            )


def _rows(
    table: Table,
    columns: Sequence[DataField],
    rows: Iterator[Row],
    meanings: Mapping[str, Mapping[str, str]],
) -> Iterator[list[str]]:
    for row in rows:
        yield [
            *(
                _set(table, column, value, meanings)
                for column, value in zip(columns, row.values, strict=True)
            ),
            row.source,
        ]


def _heading(column: DataField) -> str:
    # A stay and a prescriber are numbered in the copy: theirs is not the hospital's number.
    if column.kind is Kind.IDENTIFIER:
        return platform_dictionary().by_id[STAY].label
    if column.kind is Kind.RPPS:
        return "Prescripteur"
    label = french(column.label)
    return f"{label} (année seule)" if column.reaches is Reaches.YEAR else label


@cache
def _analyses() -> Mapping[tuple[str, str], str]:
    return {(one.table, one.code): french(one.label) for one in platform_dictionary().analyses}


def _set(
    table: Table, column: DataField, value: Value, meanings: Mapping[str, Mapping[str, str]]
) -> str:
    if value is None:
        return ""
    text = str(value)
    if column.reaches is Reaches.YEAR:
        return text
    match column.kind:
        case Kind.IDENTIFIER | Kind.RPPS:
            return f"n° {text}"
        case Kind.DATE:
            return f"{date.fromisoformat(text):%d/%m/%Y}"
        case Kind.MOMENT:
            return f"{datetime.fromisoformat(text):%d/%m/%Y %H:%M}"
        case Kind.NUMBER:
            return text.replace(".", ",")
        case Kind.CODE:
            meaning = platform_dictionary().values[str(column.list)].get(text)
            return text if meaning is None else french(meaning)
        case Kind.ANALYSIS:
            name = _analyses().get((table.id, text))
        case _:
            name = meanings.get(column.kind.name, {}).get(text)
    return f"{name} ({text})" if name else text
