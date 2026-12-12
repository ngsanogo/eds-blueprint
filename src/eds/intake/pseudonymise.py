"""Takes people out of a deposit, before anything of it goes to the warehouse.

An accepted deposit is parted in two, in the intake zone. Who its patients
are, and the numbers the hospital knows them, their stays and its
professionals by, go to the nominative zone, sealed. What remains, each row
with pseudonyms in place of those numbers, is all the warehouse's loading is
ever given: it takes a `PseudonymisedDeposit`, and only `pseudonymise` makes
one.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from itertools import batched

from psycopg import Connection

from eds.intake.deposit import CheckedDeposit, RefusedDepositError, Row
from eds.intake.dictionary import PATIENT, STAY, DataField, Dictionary, Reaches, Table
from eds.intake.values import Kind, Value
from eds.nominative.correspondence import Correspondence, Newcomer, Pseudonym, Tally
from eds.nominative.keys import Keys

# How many rows are filed at a time: a deposit is never held whole.
BATCH = 5_000

# What a row keeps of a field: the value, its year, or the pseudonym that replaces it.
Kept = Value | int | None
# By table, or for professionals, the pseudonym of each identifier of the deposit.
Pseudonyms = Mapping[str, Mapping[str, Pseudonym]]
PROFESSIONAL = "professional"


class UnknownIdentifierError(Exception):
    """An identifier has no pseudonym, and goes nowhere. Says which field, never its value."""


def _pseudonym(given: Mapping[str, Pseudonym], value: Value | None, where: str) -> Pseudonym:
    # A failed look-up would quote the identifier.
    pseudonym = given.get(str(value))
    if pseudonym is None:
        raise UnknownIdentifierError(f"`{where}` holds an identifier without a pseudonym")
    return pseudonym


def _replaced_from(column: DataField, table: Table) -> str:
    """Where the pseudonym of a field's value is found."""
    if column.kind is Kind.RPPS:
        return PROFESSIONAL
    if column.kind is Kind.IDENTIFIER:
        return column.refers or table.id
    raise ValueError(f"`{table.id}.{column.id}`: nothing gives a pseudonym to a {column.kind}")


@dataclass(frozen=True)
class PseudonymisedDeposit:
    """What a deposit holds once nobody in it is named any more."""

    source: str
    deposit: str
    extracted_at: datetime
    dictionary: Dictionary
    # What filing its people changed, in numbers.
    tally: Tally
    _checked: CheckedDeposit = field(repr=False)
    _pseudonyms: Pseudonyms = field(repr=False)

    @property
    def tables(self) -> tuple[Table, ...]:
        """The tables the source deposits, in the dictionary's order."""
        held = {count.table for count in self._checked.report.tables}
        return tuple(table for table in self.dictionary.tables if table.id in held)

    def rows(self, table_id: str) -> Iterator[tuple[Kept, ...]]:
        """A table's rows, one value for each field of `Table.reaching`."""
        table = self.dictionary.by_id[table_id]
        keep = [_keeper(column, table, self._pseudonyms) for column in table.reaching]
        for row in self._checked.rows(table_id):
            yield tuple(kept(row) for kept in keep)


def _keeper(column: DataField, table: Table, pseudonyms: Pseudonyms) -> Callable[[Row], Kept]:
    """What a row keeps of one field."""
    name = column.id
    match column.reaches:
        case Reaches.AS_IS:
            return lambda row: row[name]
        case Reaches.YEAR:

            def year(row: Row) -> int | None:
                value = row[name]
                return None if value is None else _day(value).year

            return year
        case Reaches.PSEUDONYM:
            replacing = pseudonyms[_replaced_from(column, table)]

            def replaced(row: Row) -> Pseudonym | None:
                value = row[name]
                return None if value is None else _pseudonym(replacing, value, f"{table.id}.{name}")

            return replaced
        case Reaches.NEVER:
            raise ValueError(f"`{table.id}.{name}` never reaches the warehouse")


def _day(value: Value | None) -> date:
    if not isinstance(value, date):
        raise TypeError("only a date has a day")
    return value.date() if isinstance(value, datetime) else value


def _written(value: Value | None) -> str | None:
    if value is None or isinstance(value, str):
        return value
    return value.isoformat() if isinstance(value, date) else str(value)


def _people(checked: CheckedDeposit, numbering: str, filed: Correspondence) -> dict[str, Pseudonym]:
    patient = checked.dictionary.by_id[PATIENT]
    identity = checked.dictionary.identity
    given: dict[str, Pseudonym] = {}
    for rows in batched(checked.rows(PATIENT), BATCH, strict=False):
        given |= filed.people(
            numbering,
            [
                Newcomer(
                    identifier=str(row[str(patient.key)]),
                    identity={column.id: _written(row[column.id]) for column in identity},
                    verified_on=_day(row[patient.collected]),
                )
                for row in rows
            ],
        )
    return given


def _stays(
    checked: CheckedDeposit,
    numbering: str,
    people: Mapping[str, Pseudonym],
    filed: Correspondence,
) -> dict[str, Pseudonym]:
    stay = checked.dictionary.by_id[STAY]
    owner = next(column.id for column in stay.fields if column.refers == PATIENT)
    given: dict[str, Pseudonym] = {}
    for rows in batched(checked.rows(STAY), BATCH, strict=False):
        given |= filed.stays(
            numbering,
            [
                (str(row[str(stay.key)]), _pseudonym(people, row[owner], f"{STAY}.{owner}"))
                for row in rows
            ],
        )
    return given


def _professionals(
    checked: CheckedDeposit, tables: set[str], filed: Correspondence
) -> dict[str, Pseudonym]:
    numbers = set()
    for table in checked.dictionary.tables:
        columns = [column.id for column in table.reaching if column.kind is Kind.RPPS]
        if columns and table.id in tables:
            for row in checked.rows(table.id):
                numbers |= {str(row[column]) for column in columns if row[column] is not None}
    return filed.professionals(numbers)


def pseudonymise(
    checked: CheckedDeposit, connection: Connection, keys: Keys
) -> PseudonymisedDeposit:
    """Files who a deposit speaks of in the nominative zone, and gives what is left.

    Filed whole or not at all. The same deposit filed twice changes nothing
    the second time, so that what failed after can be done again.
    """
    report, source = checked.report, checked.source
    if (
        not report.accepted
        or source is None
        or report.deposit is None
        or report.extracted_at is None
    ):
        raise RefusedDepositError("a refused deposit is not read")
    held = {count.table for count in report.tables}
    filed = Correspondence(connection, keys)
    with connection.transaction():
        filed.begin()
        people = _people(checked, source.numbering, filed) if PATIENT in held else {}
        stays = _stays(checked, source.numbering, people, filed) if STAY in held else {}
        professionals = _professionals(checked, held, filed)
    return PseudonymisedDeposit(
        source=source.id,
        deposit=report.deposit,
        extracted_at=report.extracted_at,
        dictionary=checked.dictionary,
        tally=filed.tally,
        _checked=checked,
        _pseudonyms={PATIENT: people, STAY: stays, PROFESSIONAL: professionals},
    )
