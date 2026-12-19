"""What the platform's databases share: how they are made, and how their tables change.

A zone's database is made, on its host, by the server's own account. Its
tables belong to an account nobody signs in with and which administers
nothing, so that what runs with their owner's rights holds no others.

The tables are made by the numbered SQL files of the zone's package, applied
in their order, each once and whole. A file that was released is never
edited: a change is the next file.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from importlib import resources
from typing import LiteralString, NamedTuple

from psycopg import Connection, Error, sql

# The server says in its journal that a conversion failed by quoting the value.
# Who brings rows in gets such a message back, and the server writes none: who
# came in, and who was turned away, it still writes.
QUIET = "log_min_messages=log"
MIGRATION = re.compile(r"([0-9]{4})_[a-z0-9_]+\.sql")
# Two deployments at once wait for each other. The number has no meaning.
LOCK = 8_421_001


def what_failed(error: Error) -> str:
    """Why a database did not do it. Its message may quote a row: the state does not."""
    return error.sqlstate or type(error).__name__


class Database(NamedTuple):
    """One zone's database, and who comes to it."""

    name: str
    # The package whose migrations make its tables.
    package: str
    # Who the tables belong to.
    owner: str
    # Who the migrations give rights to.
    accounts: tuple[str, ...]
    # The one that brings deposits in, with the certificate of the intake zone's host.
    fed_by: str
    # The one the door of the restricted team signs in as, with a certificate of
    # its own: what opens the first must not open this one (ADR 30).
    asked_by: str | None = None
    # The zone whose host certificate opens `fed_by`. The intake zone feeds the
    # nominative zone and the warehouse; the warehouse feeds a workspace.
    fed_from: str = "intake"
    # Signs in on this server alone, by the name of its system account. No
    # certificate from another host opens it.
    local: tuple[str, ...] = ()

    @property
    def signs_in(self) -> tuple[str, ...]:
        """Who comes in from another host. Nobody signs in as any other account."""
        return (self.fed_by,) if self.asked_by is None else (self.fed_by, self.asked_by)

    @property
    def logs_in(self) -> tuple[str, ...]:
        """Who may open a session, from another host or from this server alone."""
        return self.signs_in + self.local


DATABASES = {
    "nominative": Database(
        name="nominative",
        package="eds.nominative",
        owner="eds_nominative_owner",
        accounts=("eds_pseudonymisation", "eds_reidentification", "eds_renewal"),
        fed_by="eds_pseudonymisation",
        asked_by="eds_reidentification",
    ),
    "warehouse": Database(
        name="warehouse",
        package="eds.warehouse",
        owner="eds_warehouse_owner",
        accounts=("eds_loading", "eds_reading", "eds_projects"),
        fed_by="eds_loading",
        local=("eds_projects",),
    ),
    "workspaces": Database(
        name="workspaces",
        package="eds.workspaces",
        owner="eds_workspaces_owner",
        accounts=("eds_extraction", "eds_airlock"),
        fed_by="eds_extraction",
        fed_from="warehouse",
    ),
}


class Migration(NamedTuple):
    number: int
    name: str
    text: str


def migrations(package: str) -> tuple[Migration, ...]:
    """The numbered files of `package`, in the order they apply."""
    found = []
    for file in resources.files(package).joinpath("migrations").iterdir():
        named = MIGRATION.fullmatch(file.name)
        if named is None:
            raise ValueError(f"`{file.name}` is not a migration's name")
        found.append(Migration(int(named[1]), file.name, file.read_text(encoding="utf-8")))
    found.sort()
    if [migration.number for migration in found] != list(range(1, len(found) + 1)):
        raise ValueError(f"the migrations of `{package}` are not numbered 1, 2, 3…")
    return tuple(found)


def migrate(connection: Connection, package: str) -> tuple[str, ...]:
    """Applies what the database does not have yet; returns the names of those files."""
    applied = []
    with connection.transaction():
        connection.execute("select pg_advisory_xact_lock(%s)", [LOCK])
        connection.execute(
            "create table if not exists public.eds_migration ("
            "number integer primary key, name text not null, "
            "applied_at timestamptz not null default now())"
        )
        rows = connection.execute("select number, name from public.eds_migration").fetchall()
        held = {int(number): str(name) for number, name in rows}
        known = migrations(package)
        for number, name in held.items():
            if number > len(known) or known[number - 1].name != name:
                raise ValueError(f"the database was made by another version: it has `{name}`")
        for migration in known[len(held) :]:
            # The product's own file: nothing from outside is ever put in it.
            connection.execute(migration.text.encode())
            connection.execute(
                "insert into public.eds_migration (number, name) values (%s, %s)",
                [migration.number, migration.name],
            )
            applied.append(migration.name)
    return tuple(applied)


def _statement(text: LiteralString, **names: str) -> sql.Composed:
    return sql.SQL(text).format(**{name: sql.Identifier(held) for name, held in names.items()})


def _accounts(connection: Connection, wanted: Database) -> list[str]:
    """Makes the accounts that are missing; few sign in, and none has a password."""
    rows = connection.execute(
        "select rolname, rolcanlogin, rolconfig from pg_roles where rolname = any(%s)",
        [[wanted.owner, *wanted.accounts]],
    ).fetchall()
    held = {str(name): bool(signs_in) for name, signs_in, _ in rows}
    set_for = {str(name): settings or [] for name, _, settings in rows}
    changed = []
    for name in (wanted.owner, *wanted.accounts):
        signs_in = name in wanted.logs_in
        if name not in held:
            connection.execute(_statement("create role {name}", name=name))
            changed.append(f"account {name}")
        if held.get(name, False) is not signs_in:
            change: LiteralString = (
                "alter role {name} login" if signs_in else "alter role {name} nologin"
            )
            connection.execute(_statement(change, name=name))
            changed.append(f"{name} {'signs in' if signs_in else 'no longer signs in'}")
    for name in wanted.logs_in:
        if set_for.get(name) != [QUIET]:
            connection.execute(_statement("alter role {name} reset all", name=name))
            connection.execute(
                _statement("alter role {name} set log_min_messages = log", name=name)
            )
            changed.append(f"{name}'s errors are its own")
    return changed


def _apart(connection: Connection, wanted: Database) -> list[str]:
    """Has no account act as another: what one was lent for a while is taken back."""
    rows = connection.execute(
        "select roleid::regrole::text, member::regrole::text from pg_auth_members "
        "where member::regrole::text = any(%s)",
        [[*wanted.accounts]],
    ).fetchall()
    for lent, member in rows:
        connection.execute(_statement("revoke {lent} from {member}", lent=lent, member=member))
    return [f"{member} no longer acts as {lent}" for lent, member in rows]


def prepare(connect: Callable[[str], Connection], wanted: Database) -> tuple[str, ...]:
    """Makes the database, or brings it up to date; returns what changed.

    `connect` opens one of the server's databases, in autocommit, as the
    account that administers it. Only the accounts of `wanted` may connect to
    its database once this is done.
    """
    with connect("postgres") as server:
        server.execute("select pg_advisory_lock(%s)", [LOCK])
        changed = _accounts(server, wanted) + _apart(server, wanted)
        exists = "select 1 from pg_database where datname = %s"
        if server.execute(exists, [wanted.name]).fetchone() is None:
            server.execute(
                _statement(
                    "create database {name} owner {owner} encoding 'UTF8' template template0",
                    name=wanted.name,
                    owner=wanted.owner,
                )
            )
            changed.append(f"database {wanted.name}")
        server.execute(_statement("revoke all on database {name} from public", name=wanted.name))
        for account in wanted.accounts:
            server.execute(
                _statement(
                    "grant connect on database {name} to {account}",
                    name=wanted.name,
                    account=account,
                )
            )
        # What a deposit brings waits in temporary tables.
        server.execute(
            _statement(
                "grant temporary on database {name} to {account}",
                name=wanted.name,
                account=wanted.fed_by,
            )
        )
    with connect(wanted.name) as owner, owner.transaction():
        # A project's member is an account of this server, whose owner makes it,
        # and says that what it asks is written down.
        if wanted.package == "eds.workspaces":
            owner.execute(_statement("alter role {owner} createrole", owner=wanted.owner))
            owner.execute(
                _statement("grant set on parameter pgaudit.log to {owner}", owner=wanted.owner)
            )
            # Any account may take an advisory lock, and enough of them to leave the server no room
            # for anyone else's.
            owner.execute(
                "do $$ declare one regprocedure; begin "
                "for one in select oid from pg_proc where proname ~ '^pg_(try_)?advisory_' "
                "and pronamespace = 'pg_catalog'::regnamespace loop "
                "execute format('revoke execute on function %s from public', one); end loop; end $$"
            )
            owner.execute(
                _statement(
                    "grant execute on function pg_catalog.pg_advisory_xact_lock(bigint) to {owner}",
                    owner=wanted.owner,
                )
            )
            # Any account may make a large object, outside every schema, and let all others read
            # it: one project's data would be another's, and outlive the first.
            owner.execute(
                "revoke execute on function pg_catalog.lo_creat(integer), "
                "pg_catalog.lo_create(oid), pg_catalog.lo_from_bytea(oid, bytea) from public"
            )
        owner.execute(_statement("set local role {owner}", owner=wanted.owner))
        changed += migrate(owner, wanted.package)
    return tuple(changed)
