"""Works the OMOP tables out from what was deposited, with the SQL of `transforms/`.

It needs the database and nothing else: whoever gives the warehouse another
vocabulary does it on its own host, which reads no deposit and has no key.
"""

from __future__ import annotations

from importlib import resources

from psycopg import Connection
from psycopg.sql import SQL, Identifier

from eds.warehouse.apart import Apart

PACKAGE = "eds.warehouse"
# The warehouse changes for one reason at a time. The number has no meaning.
LOCK = 8_421_003
# The tables `3_omop.sql` works out whole. It only adds to those of places.
FILLED = frozenset(
    {
        "condition_occurrence",
        "death",
        "drug_exposure",
        "measurement",
        "observation",
        "observation_period",
        "person",
        "procedure_occurrence",
        "provider",
        "visit_detail",
        "visit_occurrence",
    }
)


def transform(connection: Connection, *names: str) -> None:
    """Runs these files of `transforms/`, in the transaction the caller began."""
    for name in names:
        file = resources.files(PACKAGE).joinpath("transforms", name)
        # The product's own file: nothing from outside is ever put in it.
        connection.execute(file.read_bytes())


def count_touched(connection: Connection) -> int:
    """How many people the files run before had their rows worked out again."""
    row = connection.execute("select count(*) from touched").fetchone()
    return int(row[0]) if row else 0


def kinds_of_codes(connection: Connection) -> None:
    """Writes, for the time of a transaction, what kinds of codes there are (`domain_of`)."""
    transform(connection, "0_kinds.sql")


def _touch_everyone(connection: Connection) -> None:
    connection.execute(
        "create temp table touched on commit drop as "
        "select distinct patient_id as person_id from core.patient"
    )
    connection.execute("analyze touched")


def meanings_for_everyone(connection: Connection) -> None:
    """Works out, for the time of a transaction, what each code of the warehouse means."""
    _touch_everyone(connection)
    transform(connection, "0_kinds.sql", "2_concepts.sql")


def fill(connection: Connection, new: Apart) -> int:
    """Works new OMOP tables out for everyone, the vocabulary being there; returns how many people.

    Places keep the numbers they were given, and a table the product does not
    fill keeps the rows a site put there. Everything else has the number of
    its row in `core`.
    """
    new.keep(*(new.left - FILLED))
    # What is looked up, or written twice, while the others are filled.
    early = ("person", "location", "care_site", "provider")
    new.finish(early)
    meanings_for_everyone(connection)
    transform(connection, "3_omop.sql")
    # They were empty when they were finished.
    tables = SQL(", ").join(Identifier("omop", table) for table in early)
    connection.execute(SQL("analyze {}").format(tables))
    return count_touched(connection)
