"""Destroys what the warehouse may or need keep no longer, and says who has left it.

A row goes on the same rule as a deposit's row stays out (`eds.intake.deposit`),
so that what is destroyed one night does not come back with the next deposit.
The OMOP tables of whoever loses a row are worked out again from what is left.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from types import MappingProxyType
from typing import NamedTuple

from psycopg import Connection
from psycopg.sql import SQL, Identifier
from psycopg.types.json import Jsonb

from eds.nominative.correspondence import REMEMBERED_DAYS, Pseudonym
from eds.warehouse.omop import LOCK, transform


class Withdrawn(NamedTuple):
    """What a site has decided it needs no longer, and what that took out."""

    source: str
    tables: tuple[str, ...]
    decision: str
    decided_on: date
    # By table, the rows that went this time.
    rows: Mapping[str, int] = MappingProxyType({})


@dataclass(frozen=True)
class Purged:
    """What a run destroyed, in numbers."""

    # The first day of collection that is still kept.
    kept_from: date
    # By table, the rows that went.
    rows: dict[str, int]
    # The decisions that took some of them out.
    withdrawn: tuple[Withdrawn, ...]
    # Those of whom nothing is left.
    people: int
    stays: int
    professionals: int


def keep_until(connection: Connection, source: str, day: date | None) -> None:
    """Writes the last day the data of a source may be kept, or that it has none of its own."""
    connection.execute(
        "update core.deposit set kept_until = %s "
        "where source = %s and kept_until is distinct from %s",
        [day, source, day],
    )


def gone(connection: Connection) -> tuple[Pseudonym, ...]:
    """Whoever left the warehouse of late: the nominative zone must not hold them either."""
    rows = connection.execute(
        "select encode(pseudonym, 'hex') from core.gone "
        "where gone_at > now() - make_interval(days => %s)",
        [REMEMBERED_DAYS],
    ).fetchall()
    return tuple(Pseudonym(pseudonym) for (pseudonym,) in rows)


def purge(
    connection: Connection,
    oldest: date,
    today: date,
    kept_until: Mapping[str, date | None],
    withdrawn: Sequence[Withdrawn],
    tell: Callable[[Sequence[Pseudonym]], object],
) -> Purged:
    """Takes out every row collected before `oldest`, and what may or need be kept no longer.

    `kept_until` gives the sources of the catalogue: a research's last day, and
    one that is not there any more keeps the day it had. `withdrawn` goes
    whatever its age. `tell` is given whoever has left the warehouse, before
    it is done for good here: if it fails, so does all of this.
    """
    with connection.transaction():
        connection.execute("select pg_advisory_xact_lock(%s)", [LOCK])
        for source, day in kept_until.items():
            keep_until(connection, source, day)
        connection.execute(
            "create temp table retention on commit drop as "
            "select %s::date as oldest, %s::date as today",
            [oldest, today],
        )
        connection.execute(
            "create temp table withdrawn (source text, table_id text) on commit drop"
        )
        for one in withdrawn:
            connection.execute(
                "insert into withdrawn select %s, unnest(%s::text[])", [one.source, [*one.tables]]
            )
        transform(connection, "1_purge.sql")
        counted = connection.execute(
            "select source, table_id, count(*) from purged group by source, table_id"
        ).fetchall()
        rows: Counter[str] = Counter()
        for _, table, count in counted:
            rows[table] += count
        done = tuple(
            one._replace(rows=took)
            for one in withdrawn
            if (
                took := {
                    table: count
                    for source, table, count in counted
                    if source == one.source and table in one.tables
                }
            )
        )
        people = stays = 0
        if rows:
            transform(connection, "1_forget.sql")
            # And whoever lost some rows, and not all.
            connection.execute(
                "insert into touched select distinct person_id from purged on conflict do nothing"
            )
            connection.execute("analyze touched")
            people, stays = _counted(connection, "leaving"), _counted(connection, "lost")
            transform(connection, "0_kinds.sql", "2_concepts.sql", "3_omop.sql", "4_forgotten.sql")
        transform(connection, "5_professionals.sql")
        purged = Purged(
            kept_from=oldest,
            rows=dict(rows),
            withdrawn=done,
            people=people,
            stays=stays,
            professionals=_counted(connection, "unnamed"),
        )
        connection.execute(
            "insert into core.purge "
            "(kept_from, removed, withdrawn, people, stays, professionals) "
            "values (%s, %s, %s, %s, %s, %s)",
            [
                oldest,
                Jsonb(purged.rows),
                Jsonb([_written(one) for one in done]),
                people,
                stays,
                purged.professionals,
            ],
        )
        tell(gone(connection))
    return purged


def _written(one: Withdrawn) -> dict[str, object]:
    """A line of the report a site keeps of what it withdrew."""
    return {
        "source": one.source,
        "decision": one.decision,
        "decided_on": one.decided_on.isoformat(),
        "removed": dict(one.rows),
    }


def _counted(connection: Connection, table: str) -> int:
    row = connection.execute(SQL("select count(*) from {}").format(Identifier(table))).fetchone()
    return int(row[0]) if row else 0
