"""Loads the warehouse, from deposits nobody in which is named any more.

`load` takes a `PseudonymisedDeposit` and nothing else, and only
`eds.intake.pseudonymise` makes one, from a deposit the check accepted. The
database takes nothing else either: a person, a stay or a professional is
sixteen bytes there, which no identifier a hospital writes is.

The work is done by the SQL of `transforms/`, in the order of its files and
in one transaction: a deposit is loaded whole or not at all.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from importlib import resources

from psycopg import Connection, sql

from eds.intake.deposit import Rule
from eds.intake.dictionary import DataField, Dictionary, Reaches, Table
from eds.intake.pseudonymise import Kept, PseudonymisedDeposit
from eds.intake.values import Kind

PACKAGE = "eds.warehouse"
# One deposit at a time. The number has no meaning.
LOCK = 8_421_003

_TYPES = {Kind.DATE: "date", Kind.MOMENT: "timestamp", Kind.NUMBER: "numeric"}


class LoadRefusedError(Exception):
    """The deposit is not one this warehouse can load now. Names the deposit alone."""

    def __init__(self, rule: Rule, message: str) -> None:
        super().__init__(message)
        self.rule = rule


@dataclass(frozen=True)
class Loaded:
    """What loading a deposit did, in numbers."""

    source: str
    deposit: str
    # By table of the dictionary, the rows that came in.
    rows: dict[str, int]
    # The people whose rows were worked out again.
    people: int


def _type(column: DataField) -> str:
    """What the database holds of a field."""
    match column.reaches:
        case Reaches.PSEUDONYM:
            return "bytea"
        case Reaches.YEAR:
            return "integer"
        case _:
            return _TYPES.get(column.kind, "text")


def _receive(connection: Connection, dictionary: Dictionary) -> None:
    """One empty table for each of the dictionary's, for this transaction alone."""
    for table in dictionary.tables:
        columns = sql.SQL(", ").join(
            sql.SQL("{} {}").format(sql.Identifier(column.id), sql.SQL(_type(column)))
            for column in table.reaching
        )
        connection.execute(
            sql.SQL("create temp table {} ({}) on commit drop").format(_incoming(table), columns)
        )


def _incoming(table: Table) -> sql.Identifier:
    return sql.Identifier(f"incoming_{table.id}")


def _copied(given: PseudonymisedDeposit, table: Table) -> Iterator[tuple[Kept, ...]]:
    """The table's rows, its pseudonyms as the database reads sixteen bytes."""
    pseudonyms = [column.reaches is Reaches.PSEUDONYM for column in table.reaching]
    for row in given.rows(table.id):
        yield tuple(
            f"\\x{value}" if is_pseudonym and value is not None else value
            for value, is_pseudonym in zip(row, pseudonyms, strict=True)
        )


def _transform(connection: Connection, *names: str) -> None:
    for name in names:
        file = resources.files(PACKAGE).joinpath("transforms", name)
        # The product's own file: nothing from outside is ever put in it.
        connection.execute(file.read_bytes())


def _count(connection: Connection) -> int:
    row = connection.execute("select count(*) from touched").fetchone()
    return int(row[0]) if row else 0


def _refuse_out_of_order(given: PseudonymisedDeposit, connection: Connection) -> None:
    last = connection.execute(
        "select name, extracted_at from core.deposit where source = %s "
        "order by extracted_at desc limit 1",
        [given.source],
    ).fetchone()
    if last is not None and last[1] > given.extracted_at:
        raise LoadRefusedError(
            Rule.LATER_ONE_LOADED,
            f"`{given.deposit}` is not loaded: `{last[0]}` of `{given.source}` is later",
        )
    same = connection.execute(
        "select extracted_at from core.deposit where source = %s and name = %s",
        [given.source, given.deposit],
    ).fetchone()
    if same is not None and same[0] != given.extracted_at:
        raise LoadRefusedError(
            Rule.NAME_ALREADY_LOADED,
            f"`{given.deposit}` is not loaded: another deposit of `{given.source}` is so named",
        )


def load(given: PseudonymisedDeposit, connection: Connection) -> Loaded:
    """What a source says of these patients replaces what it had said of them.

    The same deposit loaded twice leaves the warehouse saying what it said.
    An older one than the last loaded from its source is refused: it would
    bring back what the source has since corrected.
    """
    if not isinstance(given, PseudonymisedDeposit):
        raise TypeError("only a pseudonymised deposit is loaded")
    rows = {}
    with connection.transaction():
        connection.execute("select pg_advisory_xact_lock(%s)", [LOCK])
        _refuse_out_of_order(given, connection)
        connection.execute(
            "insert into core.deposit (source, name, extracted_at) values (%s, %s, %s) "
            "on conflict (source, name) do update set loaded_at = now()",
            [given.source, given.deposit, given.extracted_at],
        )
        connection.execute(
            "create temp table incoming_deposit on commit drop as "
            "select deposit_id, source from core.deposit where false"
        )
        connection.execute(
            "insert into incoming_deposit select deposit_id, source from core.deposit "
            "where source = %s and name = %s",
            [given.source, given.deposit],
        )
        _receive(connection, given.dictionary)
        for table in given.tables:
            columns = sql.SQL(", ").join(sql.Identifier(column.id) for column in table.reaching)
            copy = sql.SQL("copy {} ({}) from stdin").format(_incoming(table), columns)
            with connection.cursor() as cursor:
                with cursor.copy(copy) as rows_in:
                    for row in _copied(given, table):
                        rows_in.write_row(row)
                rows[table.id] = cursor.rowcount
            connection.execute(sql.SQL("analyze {}").format(_incoming(table)))
        _transform(connection, "1_core.sql", "2_concepts.sql", "3_omop.sql")
        people = _count(connection)
    return Loaded(source=given.source, deposit=given.deposit, rows=rows, people=people)


def rebuild(connection: Connection) -> int:
    """Works the OMOP tables out again for everyone; returns how many people.

    To be called once the site has changed its vocabulary, or what it maps.
    """
    with connection.transaction():
        connection.execute("select pg_advisory_xact_lock(%s)", [LOCK])
        connection.execute(
            "create temp table touched on commit drop as "
            "select distinct patient_id as person_id from core.patient"
        )
        connection.execute("analyze touched")
        _transform(connection, "2_concepts.sql", "3_omop.sql")
        return _count(connection)
