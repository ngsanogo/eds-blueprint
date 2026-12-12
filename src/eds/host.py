"""What a host of the platform runs of the product.

The deployment hands each host that needs it the product's code in one file
(`bundle`), which Debian's own Python and Debian's own libraries run:

    python3 -I eds.pyz prepare-database ZONE

A command says on its standard output what it changed, one thing per line,
and nothing when it changed nothing. What keeps it from its work is said in
one line on its standard error.
"""

from __future__ import annotations

import argparse
import sys
import zipfile
from collections.abc import Sequence
from importlib import resources
from importlib.resources.abc import Traversable
from pathlib import Path

ENTRY = "from eds.host import main\n\nraise SystemExit(main())\n"
# Every file bears this date: the same code always makes the same file.
EPOCH = (1980, 1, 1, 0, 0, 0)
# The database server of the host, as its own account reaches it.
SOCKET = "/run/postgresql"
CONNECT_SECONDS = 10
CANNOT_RUN = 2


class CannotError(Exception):
    """Something kept a command from its work; the message says what."""


def _files(held: Traversable, under: str) -> list[tuple[str, bytes]]:
    found = []
    for item in held.iterdir():
        name = f"{under}/{item.name}"
        if item.is_dir():
            if item.name != "__pycache__":
                found += _files(item, name)
        elif not item.name.endswith(".pyc"):
            found.append((name, item.read_bytes()))
    return found


def bundle(into: Path) -> None:
    """Writes the product's code as one file Python runs, the same for the same code."""
    files = [("__main__.py", ENTRY.encode()), *sorted(_files(resources.files("eds"), "eds"))]
    written = into.with_name(f".{into.name}.new")
    with zipfile.ZipFile(written, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files:
            entry = zipfile.ZipInfo(name, EPOCH)
            entry.compress_type = zipfile.ZIP_DEFLATED
            entry.external_attr = 0o644 << 16
            archive.writestr(entry, content)
    written.replace(into)


def _prepare_database(zone: str) -> tuple[str, ...]:
    # Loaded here: a host has the libraries of what it runs, and no others.
    import psycopg

    from eds.database import DATABASES, prepare

    def connect(database: str) -> psycopg.Connection:
        return psycopg.connect(
            host=SOCKET, dbname=database, connect_timeout=CONNECT_SECONDS, autocommit=True
        )

    try:
        return prepare(connect, DATABASES[zone])
    except psycopg.Error as error:
        # A connection that failed has no message from the server: the library's own, then.
        said = error.diag.message_primary or str(error).partition("\n")[0]
        raise CannotError(said or type(error).__name__) from error
    except ValueError as error:
        raise CannotError(str(error)) from error


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="eds", description="What a host of the platform runs.")
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    database = commands.add_parser(
        "prepare-database",
        help="make a zone's database on this host, or bring it up to date, as its server's account",
    )
    database.add_argument("zone", choices=("nominative", "warehouse"))
    arguments = parser.parse_args(argv)
    try:
        for changed in _prepare_database(arguments.zone):
            sys.stdout.write(f"{changed}\n")
    except CannotError as error:
        sys.stderr.write(f"`{arguments.zone}`'s database is not ready: {error}\n")
        return CANNOT_RUN
    return 0
