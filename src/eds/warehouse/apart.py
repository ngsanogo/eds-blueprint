"""Makes the OMOP tables anew beside those being read, then puts them in their place.

Rows go in several times as fast where no index is kept meanwhile, and no
reader waits: until the transaction ends, whoever reads the warehouse finds
the tables as they were. The new ones take everything from those they replace,
read from the database itself: columns, constraints, indexes, rights, settings
and the numbers already given. Where a site added something else to them,
nothing is done rather than lose it.
"""

from __future__ import annotations

import time
from collections.abc import Iterable
from typing import LiteralString, Self

from psycopg import Connection
from psycopg.errors import DeadlockDetected, LockNotAvailable
from psycopg.sql import SQL, Composed, Identifier

SCHEMA = "omop"
_BEFORE = "omop_before"
_HELD = "person"
# What an index or a key is made with, for each of them: deployment runs one at a time.
_MEMORY = "512MB"
# How long those who read may be kept waiting at once, how long they are then left alone, and
# how many times that is tried. Less than a second: PostgreSQL then looks for who waits for
# each other, and would stop one of them.
HOLDS, RESTS, TRIES = "500ms", 5.0, 100
# Shared by who reads for long and can begin again: they are stopped, and not waited for. The
# number has no meaning.
GIVES_WAY = 8_421_039
# How long whatever tidies the tables may go on before they are made anew.
TIDIES = "10min"

# In what order they are made: keys, indexes, then what points to another table's key.
_POINTERS = 2

# How to make again what `create table … like` leaves out: keys first, then
# indexes, then what points to another table's key.
_MADE: LiteralString = """
select relname, conname, case contype when 'f' then 2 else 0 end as rank,
    format('alter table omop.%I add constraint %I %s', relname, conname,
        pg_get_constraintdef(pg_constraint.oid))
from pg_constraint join pg_class on pg_class.oid = conrelid
where relnamespace = 'omop'::regnamespace and contype in ('p', 'u', 'f')
union all
select held.relname, kept.relname, 1, pg_get_indexdef(indexrelid)
from pg_index
join pg_class as held on held.oid = indrelid
join pg_class as kept on kept.oid = indexrelid
where held.relnamespace = 'omop'::regnamespace
    and not exists (select from pg_constraint where conindid = indexrelid and contype in ('p', 'u'))
order by 3, 1, 2
"""
# The rights on the schema, its tables, their columns and its sequences, how each table is to be
# tidied, and what is said of the schema.
_GIVEN: LiteralString = """
select format('grant %s on %s omop%s to %s%s', privilege_type, of, named,
    case grantee when 0 then 'public' else quote_ident(pg_get_userbyid(grantee)) end,
    case when is_grantable then ' with grant option' else '' end)
from (
    select 'schema' as of, '' as named, nspacl as acl from pg_namespace where nspname = 'omop'
    union all
    select case relkind when 'S' then 'sequence' else 'table' end, '.' || quote_ident(relname),
        relacl
    from pg_class where relnamespace = 'omop'::regnamespace and relkind in ('r', 'S')
) as held, aclexplode(acl)
union all
select format('grant %s (%I) on omop.%I to %s%s', privilege_type, attname, relname,
    case grantee when 0 then 'public' else quote_ident(pg_get_userbyid(grantee)) end,
    case when is_grantable then ' with grant option' else '' end)
from pg_attribute join pg_class on pg_class.oid = attrelid, aclexplode(attacl)
where relnamespace = 'omop'::regnamespace and relkind = 'r'
union all
select format('alter table omop.%I set (%s)', relname, array_to_string(reloptions, ', '))
from pg_class
where relnamespace = 'omop'::regnamespace and relkind = 'r' and reloptions is not null
union all
select format('comment on schema omop is %L', obj_description('omop'::regnamespace))
where obj_description('omop'::regnamespace) is not null
"""
_NUMBERED: LiteralString = """
select relname, attname from pg_attribute join pg_class on pg_class.oid = attrelid
where relnamespace = 'omop'::regnamespace and relkind = 'r' and attidentity <> ''
"""
# What the product never gives these tables, and would be lost with them. What else depends on
# one, a view or another table's key, keeps it from being dropped.
_ADDED: LiteralString = """
select 'a trigger on ' || relname from pg_trigger join pg_class on pg_class.oid = tgrelid
where relnamespace = 'omop'::regnamespace and not tgisinternal
union select 'a rule on ' || relname from pg_rewrite join pg_class on pg_class.oid = ev_class
where relnamespace = 'omop'::regnamespace and relkind = 'r'
union select 'a policy on ' || relname from pg_policy join pg_class on pg_class.oid = polrelid
where relnamespace = 'omop'::regnamespace
union select 'row security on ' || relname from pg_class
where relnamespace = 'omop'::regnamespace and (relrowsecurity or relforcerowsecurity)
union select 'a publication of ' || relname from pg_publication_rel
join pg_class on pg_class.oid = prrelid where relnamespace = 'omop'::regnamespace
union select 'default privileges' from pg_default_acl
where defaclnamespace = 'omop'::regnamespace
order by 1
"""


class InTheWayError(Exception):
    """Something kept the new tables from taking the others' place: nothing was changed."""


def hold(connection: Connection, *, gives_way: bool = False) -> None:
    """Keeps the tables where they are until this transaction ends.

    For whoever reads them as they are at one moment: to be called before
    anything is read, or the new tables would be found, and seen empty. Who
    reads for long and gives way has its query cancelled when new tables are
    ready.
    """
    # First: whatever selects sets the moment, and nothing would be held then.
    connection.execute(SQL("lock table {} in access share mode").format(Identifier(SCHEMA, _HELD)))
    if gives_way:
        connection.execute("select pg_advisory_xact_lock_shared(%s)", [GIVES_WAY])


class Apart:
    """New OMOP tables to fill, empty, in a transaction their owner began.

    `finish` each once its rows are in. They take the others' place at the end
    of the `with` they are filled in, if it ends well.
    """

    def __init__(self, connection: Connection) -> None:
        self._connection = connection
        added = ", ".join(str(what) for (what,) in connection.execute(_ADDED))
        if added:
            raise InTheWayError(f"`omop` was given {added}: it would be lost, nothing is changed")
        rows = connection.execute(_MADE).fetchall()
        self._made = [(str(table), int(rank), str(how)) for table, _, rank, how in rows]
        self._given = [str(how) for (how,) in connection.execute(_GIVEN)]
        numbered = connection.execute(_NUMBERED).fetchall()
        self.tables = [
            str(name)
            for (name,) in connection.execute(
                "select relname from pg_class "
                "where relnamespace = 'omop'::regnamespace and relkind = 'r' order by relname"
            )
        ]
        self._keep_tidiers_out()
        connection.execute(SQL("alter schema omop rename to {}").format(Identifier(_BEFORE)))
        connection.execute("create schema omop")
        connection.execute(SQL("set local maintenance_work_mem = {}").format(_MEMORY))
        for table in self.tables:
            connection.execute(
                SQL("create table {} (like {} including all excluding indexes)").format(
                    Identifier(SCHEMA, table), Identifier(_BEFORE, table)
                )
            )
        for table, column in numbered:
            self._count_on(str(table), str(column))
        self._left = set(self.tables)
        self._lent: list[str] = []

    def __enter__(self) -> Self:
        return self

    def __exit__(self, failed: type[BaseException] | None, *_: object) -> None:
        # Cut short, they are undone with the transaction, and the others are where they were.
        if failed is None:
            self._replace()

    def _keep_tidiers_out(self) -> None:
        """No reader waits for this lock. Autovacuum gives way to it, and starts on none of them.

        It would be in the way at the end, where nothing waits long enough for it to give way.
        """
        tables = SQL(", ").join(Identifier(SCHEMA, table) for table in self.tables)
        try:
            with self._connection.transaction():
                self._connection.execute(SQL("set local lock_timeout = {}").format(TIDIES))
                self._connection.execute(
                    SQL("lock table {} in share update exclusive mode").format(tables)
                )
        except LockNotAvailable:
            raise InTheWayError("the warehouse is being tidied: nothing is changed") from None
        # `set local` outlives a savepoint that is kept.
        self._connection.execute("set local lock_timeout to default")

    def _count_on(self, table: str, column: str) -> None:
        """A number once given to a row is never another's."""
        (before,) = self._connection.execute(
            "select pg_get_serial_sequence(%s, %s)", [f"{_BEFORE}.{table}", column]
        ).fetchone() or (None,)
        self._connection.execute(
            SQL(
                "select setval(pg_get_serial_sequence(%s, %s), last_value, is_called) from {}"
            ).format(Identifier(*str(before).split("."))),
            [f"{SCHEMA}.{table}", column],
        )

    @property
    def left(self) -> frozenset[str]:
        """Those that were neither finished nor lent yet."""
        return frozenset(self._left)

    def keep(self, *tables: str) -> None:
        """Takes the rows of these as they are."""
        for table in tables:
            self._connection.execute(
                SQL("insert into {} overriding system value table {}").format(
                    Identifier(SCHEMA, table), Identifier(_BEFORE, table)
                )
            )

    def lend(self, *tables: str) -> None:
        """Reads these where they are: they do not change, and only move at the end."""
        for table in tables:
            new, before = Identifier(SCHEMA, table), Identifier(_BEFORE, table)
            self._connection.execute(SQL("drop table {}").format(new))
            self._connection.execute(SQL("create view {} as table {}").format(new, before))
        self._lent += tables
        self._left -= set(tables)

    def finish(self, tables: Iterable[str] | None = None) -> None:
        """Gives these their keys and indexes: all those that have none yet, unless named."""
        wanted = self._left & set(self.tables if tables is None else tables)
        for table, rank, how in self._made:
            if table in wanted and rank != _POINTERS:
                self._connection.execute(how.encode())
        for table in sorted(wanted):
            self._connection.execute(SQL("analyze {}").format(Identifier(SCHEMA, table)))
        self._left -= wanted

    def _replace(self) -> None:
        self.finish()
        for table, rank, how in self._made:
            if rank == _POINTERS and table not in self._lent:
                self._connection.execute(how.encode())
        # What `hold` takes comes first: who reads then has all the others too.
        tables = sorted(self.tables, key=lambda table: table != _HELD)
        before = SQL(", ").join(Identifier(_BEFORE, table) for table in tables)
        self._wait_for_readers(before)
        for table in self._lent:
            self._connection.execute(SQL("drop view {}").format(Identifier(SCHEMA, table)))
            self._connection.execute(
                SQL("alter table {} set schema {}").format(
                    Identifier(_BEFORE, table), Identifier(SCHEMA)
                )
            )
        for how in self._given:
            self._connection.execute(how.encode())
        # Neither takes anything else with it: what depends on them stops all of this.
        left = [Identifier(_BEFORE, table) for table in tables if table not in self._lent]
        self._connection.execute(SQL("drop table {}").format(SQL(", ").join(left)))
        self._connection.execute(SQL("drop schema {}").format(Identifier(_BEFORE)))

    def _ask_for_room(self) -> None:
        """Stops the queries of who said they give way."""
        # The tables' owner may stop nobody: whoever opened the session may, for this alone.
        (role,) = self._connection.execute("select current_setting('role')").fetchone() or ("none",)
        self._connection.execute("set local role none")
        self._connection.execute(
            "select pg_cancel_backend(pid) from pg_locks join pg_database on oid = database "
            "where datname = current_database() and locktype = 'advisory' "
            "and (classid, objid, objsubid) = (0, %s, 1) and granted",
            [GIVES_WAY],
        )
        self._connection.execute("select set_config('role', %s, true)", [role])

    def _wait_for_readers(self, tables: Composed) -> None:
        for tried in range(TRIES):
            if tried:
                time.sleep(RESTS)
            self._ask_for_room()
            try:
                with self._connection.transaction():
                    self._connection.execute(SQL("set local lock_timeout = {}").format(HOLDS))
                    self._connection.execute(
                        SQL("lock table {} in access exclusive mode").format(tables)
                    )
            except (LockNotAvailable, DeadlockDetected):
                continue
            # What is left to do waits for nobody who reads: only for who tidies their large values.
            self._connection.execute(SQL("set local lock_timeout = {}").format(TIDIES))
            return
        raise InTheWayError("the warehouse is being read, and was all along: nothing is changed")
