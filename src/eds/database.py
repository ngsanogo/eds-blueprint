"""What the platform's databases share: how their tables are made and change.

A zone's tables are made by the numbered SQL files of its package, applied in
their order, each once and whole. A file that was released is never edited: a
change is the next file.
"""

from __future__ import annotations

import re
from importlib import resources
from typing import NamedTuple

from psycopg import Connection

MIGRATION = re.compile(r"([0-9]{4})_[a-z0-9_]+\.sql")
# Two deployments at once wait for each other. The number has no meaning.
LOCK = 8_421_001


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
