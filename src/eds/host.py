"""What a host of the platform runs of the product.

The deployment hands each host that needs it the product's code in one file
(`bundle`), which Debian's own Python and Debian's own libraries run:

    python3 -I eds.pyz prepare-database ZONE
    python3 -I eds.pyz draw-keys
    python3 -I eds.pyz take-deposits
    python3 -I eds.pyz load-deposits

A command says on its standard output what it did, one thing per line, and
nothing when it did nothing. What keeps it from its work is said on its
standard error, without ever quoting a row.
"""

from __future__ import annotations

import argparse
import os
import sys
import traceback
import zipfile
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from importlib import resources
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from eds.intake.transit import Said

ENTRY = "from eds.host import main\n\nraise SystemExit(main())\n"
# Every file bears this date: the same code always makes the same file.
EPOCH = (1980, 1, 1, 0, 0, 0)
# The database server of the host, as its own account reaches it.
SOCKET = "/run/postgresql"
CONNECT_SECONDS = 10
CANNOT_RUN = 2
# What the deployment writes of the intake zone's service (role `intake`), and
# where systemd hands that service the keys and the certificate it signs in with.
INTAKE = Path("/etc/eds-blueprint/intake.json")
CREDENTIALS = "CREDENTIALS_DIRECTORY"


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


def _said(error: Any) -> str:
    """Why a database could not be prepared; nothing of a patient's is in it yet."""
    # A connection that failed has no message from the server: the library's own, then.
    return error.diag.message_primary or str(error).partition("\n")[0] or type(error).__name__


def _prepare_database(zone: str) -> int:
    # Loaded here: a host has the libraries of what it runs, and no others.
    import psycopg

    from eds.database import DATABASES, prepare

    def connect(database: str) -> psycopg.Connection:
        return psycopg.connect(
            host=SOCKET, dbname=database, connect_timeout=CONNECT_SECONDS, autocommit=True
        )

    try:
        changes = prepare(connect, DATABASES[zone])
    except psycopg.Error as error:
        raise CannotError(f"`{zone}`'s database is not ready: {_said(error)}") from error
    except ValueError as error:
        raise CannotError(f"`{zone}`'s database is not ready: {error}") from error
    for change in changes:
        sys.stdout.write(f"{change}\n")
    return 0


def _about(error: OSError) -> str:
    """Why a file of the platform's own could not be used, and which."""
    return f"{error.strerror}: {error.filename}" if error.filename else str(error.strerror)


def _report(lines: Iterable[Said]) -> int:
    """Says each thing as it happens; an error tells the host's operator to look."""
    failed = False
    for line in lines:
        failed = failed or line.failed
        stream = sys.stderr if line.failed else sys.stdout
        stream.write(f"{line.text}\n")
        stream.flush()
    return CANNOT_RUN if failed else 0


def _draw_keys() -> int:
    from eds.nominative.keys import Keys

    # The one command that prints a secret: the deployment files it and shows it to nobody.
    sys.stdout.write(Keys.draw().written())
    return 0


def _take_deposits(settings: Path) -> int:
    from eds.intake.settings import SettingsError, read_settings
    from eds.intake.transit import take

    try:
        held = read_settings(settings)
        return _report(take(held.places(), held.largest_bytes, datetime.now(UTC)))
    except SettingsError as error:
        raise CannotError(str(error)) from error
    except OSError as error:
        raise CannotError(f"deposits cannot be taken: {_about(error)}") from error


def _load_deposits(settings: Path, credentials: Path) -> int:
    from eds.intake.dictionary import platform_dictionary
    from eds.intake.service import connector, load_taken
    from eds.intake.settings import SettingsError, read_settings
    from eds.intake.sources import CatalogueError, load_catalogue
    from eds.nominative.keys import Keys, KeysError

    try:
        held = read_settings(settings)
        dictionary = platform_dictionary()
        return _report(
            load_taken(
                held.places(),
                dictionary,
                load_catalogue(held.catalogue, dictionary),
                connector(held.databases, credentials),
                Keys.read(credentials / "keys.json"),
                lambda: datetime.now(UTC),
            )
        )
    except (SettingsError, CatalogueError, KeysError) as error:
        raise CannotError(str(error)) from error
    except OSError as error:
        raise CannotError(f"deposits cannot be loaded: {_about(error)}") from error


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="eds", description="What a host of the platform runs.")
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    database = commands.add_parser(
        "prepare-database",
        help="make a zone's database on this host, or bring it up to date, as its server's account",
    )
    database.add_argument("zone", choices=("nominative", "warehouse"))
    commands.add_parser(
        "draw-keys", help="print new keys for a table of correspondence that holds nobody yet"
    )
    commands.add_parser(
        "take-deposits", help="take what sources deposited out of their reach, and empty the rest"
    )
    commands.add_parser("load-deposits", help="check, pseudonymise and load what was taken")
    arguments = parser.parse_args(argv)
    try:
        match arguments.command:
            case "prepare-database":
                return _prepare_database(arguments.zone)
            case "draw-keys":
                return _draw_keys()
            case "take-deposits":
                return _take_deposits(INTAKE)
            case _:
                return _load_deposits(INTAKE, Path(os.environ.get(CREDENTIALS, "/nonexistent")))
    except CannotError as error:
        sys.stderr.write(f"{error}\n")
        return CANNOT_RUN
    except Exception as error:
        # Its message may quote a row, and goes to the journal: only where it came from does.
        places = "".join(traceback.format_tb(error.__traceback__))
        sys.stderr.write(f"stopped by a fault of the program: {type(error).__name__}\n{places}")
        return CANNOT_RUN
