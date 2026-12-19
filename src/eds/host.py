"""What a host of the platform runs of the product.

The deployment hands each host that needs it the product's code in one file
(`bundle`), which Debian's own Python and Debian's own libraries run:

    python3 -I eds.pyz prepare-database ZONE
    python3 -I eds.pyz load-vocabulary
    python3 -I eds.pyz list-unmapped
    python3 -I eds.pyz report-completeness
    python3 -I eds.pyz draw-keys
    python3 -I eds.pyz take-deposits
    python3 -I eds.pyz load-deposits
    python3 -I eds.pyz keep-to-retention
    python3 -I eds.pyz answer-rights
    python3 -I eds.pyz select-people
    python3 -I eds.pyz tell-officer [--check]
    python3 -I eds.pyz lend-renewal | end-renewal
    python3 -I eds.pyz renew-keys [--check]
    python3 -I eds.pyz open-reidentification
    python3 -I eds.pyz keep-projects
    python3 -I eds.pyz copy-projects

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
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from functools import partial
from importlib import resources
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from psycopg import Connection

    from eds.intake.transit import Said
    from eds.warehouse.vocabulary import Kind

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
# What it writes of the restricted team's door (role `reidentification`).
REIDENTIFICATION = Path("/etc/eds-blueprint/reidentification.json")
# And how the hospital's data-protection officer is written to (role `officer`).
OFFICER = Path("/etc/eds-blueprint/officer.json")
# What the warehouse's host is told of the projects and their workspaces (role `workspaces`).
PROJECTS = Path("/etc/eds-blueprint/projects.json")
# Where the deployment puts what the site gives of OMOP's vocabulary, and finds
# the codes that have no meaning in it (role `vocabulary`).
VOCABULARY = Path("/var/lib/eds-blueprint-vocabulary")
# And where it writes how complete what it was given is (role `completeness`).
COMPLETENESS = Path("/var/lib/eds-blueprint-completeness")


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


@contextmanager
def _warehouse(undone: str) -> Iterator[Connection]:
    """The warehouse of this host, as its tables' owner; a failure is told after `undone`."""
    import psycopg

    from eds.database import DATABASES, QUIET
    from eds.warehouse.apart import InTheWayError
    from eds.warehouse.vocabulary import VocabularyError

    warehouse = DATABASES["warehouse"]
    try:
        with psycopg.connect(
            host=SOCKET,
            dbname=warehouse.name,
            connect_timeout=CONNECT_SECONDS,
            # Tables are worked out again here too: the server writes no error of it.
            options=f"-c {QUIET} -c role={warehouse.owner}",
            autocommit=True,
        ) as connection:
            yield connection
    except (VocabularyError, InTheWayError) as error:
        raise CannotError(str(error)) from error
    except psycopg.Error as error:
        what = error.sqlstate or str(error).partition("\n")[0]
        raise CannotError(f"{undone}: {type(error).__name__} ({what})") from error
    except OSError as error:
        raise CannotError(f"{undone}: {_about(error)}") from error


def _tell(lines: Iterable[str], kinds: Iterable[Kind]) -> int:
    """Says it, and what the codes of the warehouse mean."""
    for line in lines:
        sys.stdout.write(f"{line}\n")
    for kind in kinds:
        sys.stdout.write(
            f"{kind.name}: {kind.without} codes of {kind.codes} without a concept, "
            f"on {kind.rows_without} rows of {kind.rows}\n"
        )
    return 0


def _load_vocabulary(folder: Path) -> int:
    from eds.warehouse.vocabulary import apply

    site_map = folder / "map.csv"
    with _warehouse("the vocabulary is not applied") as connection:
        applied = apply(
            connection,
            folder / "athena.zip",
            site_map if site_map.is_file() else None,
            folder / "unmapped.csv",
        )
    if applied is None:
        return 0
    absent = [f"it holds no {name}: its codes mean nothing yet" for name in applied.absent]
    return _tell(
        [f"vocabulary {applied.version}: {applied.concepts} concepts", *absent], applied.kinds
    )


def _list_unmapped(folder: Path) -> int:
    from eds.warehouse.vocabulary import list_unmapped

    with _warehouse("the list is the one before") as connection:
        kinds = list_unmapped(connection, folder / "unmapped.csv")
    return _tell([], kinds)


def _report_completeness(folder: Path) -> int:
    from eds.warehouse.completeness import measure, write

    with _warehouse("the report is the one before") as connection:
        found = measure(connection)
        write(found, folder)
    for one in found.series:
        if one.low:
            sys.stdout.write(f"{one.source}, {one.kind}: {one.table}, low months: {len(one.low)}\n")
    return 0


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


def _keep_to_retention(settings: Path, credentials: Path) -> int:
    from eds.intake.dictionary import platform_dictionary
    from eds.intake.service import connector, keep_to_retention
    from eds.intake.settings import SettingsError, read_settings
    from eds.intake.sources import CatalogueError, load_catalogue

    try:
        held = read_settings(settings)
        dictionary = platform_dictionary()
        return _report(
            keep_to_retention(
                held.places(),
                dictionary,
                load_catalogue(held.catalogue, dictionary),
                connector(held.databases, credentials),
                datetime.now(UTC).date(),
            )
        )
    except (SettingsError, CatalogueError) as error:
        raise CannotError(str(error)) from error
    except OSError as error:
        raise CannotError(f"nothing is destroyed tonight: {_about(error)}") from error


def _answer_rights(settings: Path, credentials: Path) -> int:
    from eds.intake.answers import Answers
    from eds.intake.dictionary import platform_dictionary
    from eds.intake.rights import answer_rights
    from eds.intake.service import connector
    from eds.intake.settings import SettingsError, read_settings

    try:
        held = read_settings(settings)
        return _report(
            answer_rights(
                held.places(),
                Answers(held.answers),
                platform_dictionary(),
                connector(held.databases, credentials),
                lambda: datetime.now(UTC),
            )
        )
    except SettingsError as error:
        raise CannotError(str(error)) from error


def _select_people(settings: Path, credentials: Path) -> int:
    from eds.intake.dictionary import platform_dictionary
    from eds.intake.selection import select_people
    from eds.intake.service import connector
    from eds.intake.settings import SettingsError, read_settings

    try:
        held = read_settings(settings)
        connect = connector(held.databases, credentials)
        return _report(select_people(platform_dictionary(), connect))
    except SettingsError as error:
        raise CannotError(str(error)) from error


def _tell_officer(settings: Path, officer: Path, credentials: Path, *, check: bool) -> int:
    from eds.intake.service import connector
    from eds.intake.settings import SettingsError, read, read_settings
    from eds.reidentification import officer as told

    try:
        mail = read(officer, told.Mail)
        shown = told.Certificate(credentials / "host.crt", credentials / "host.key")
        if check:
            told.check(mail, shown)
            return 0
        connect = connector(read_settings(settings).databases, credentials)
        return _report(told.tell_officer(mail, shown, lambda: connect("nominative")))
    except (SettingsError, told.MailError) as error:
        raise CannotError(str(error)) from error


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


def _lend_renewal(lent: bool) -> int:
    import psycopg

    from eds.database import DATABASES
    from eds.nominative.renewal import lend, take_back

    try:
        with psycopg.connect(
            host=SOCKET,
            dbname=DATABASES["nominative"].name,
            connect_timeout=CONNECT_SECONDS,
            autocommit=True,
        ) as connection:
            (lend if lent else take_back)(connection)
    except psycopg.Error as error:
        what = "lent" if lent else "taken back"
        raise CannotError(f"the right to renew the keys is not {what}: {_said(error)}") from error
    return 0


def _renew_keys(settings: Path, credentials: Path, *, check: bool) -> int:
    """Reads the pairs of keys on its standard input, the newest first: they go on no disk."""
    import psycopg

    from eds.intake.service import connector, renew_keys, what_failed
    from eds.intake.settings import SettingsError, read_settings
    from eds.intake.transit import BusyError
    from eds.nominative.keys import Keys, KeysError
    from eds.nominative.renewal import sealed_with

    try:
        held = read_settings(settings)
        connect = connector(held.databases, credentials)
        keys = Keys.read_all(sys.stdin.read())
        if not check:
            return _report([renew_keys(held.places(), connect, keys)])
        with connect("nominative") as nominative:
            sys.stdout.write(f"{sealed_with(nominative, keys)}\n")
        return 0
    except (SettingsError, KeysError, BusyError) as error:
        raise CannotError(str(error)) from error
    except psycopg.Error as error:
        raise CannotError(f"the keys are the ones before: {what_failed(error)}") from error
    except OSError as error:
        raise CannotError(f"the keys are the ones before: {_about(error)}") from error


def _open_reidentification(settings: Path) -> int:
    from eds.intake.settings import SettingsError
    from eds.nominative.keys import KeysError
    from eds.reidentification.serve import serve
    from eds.reidentification.settings import read_settings

    try:
        serve(read_settings(settings))
    except (SettingsError, KeysError) as error:
        raise CannotError(str(error)) from error
    except OSError as error:
        raise CannotError(f"the door cannot open: {_about(error)}") from error
    return 0


@contextmanager
def _projects(settings: Path, credentials: Path) -> Iterator[tuple[Connection, Connection, Any]]:
    """The warehouse of this host, the workspaces' server, and what the service is told."""
    import psycopg

    from eds.database import DATABASES
    from eds.intake.settings import SettingsError, read
    from eds.projects.settings import Settings, reach

    held = DATABASES["warehouse"]
    try:
        told = read(settings, Settings)
        with (
            psycopg.connect(
                host=SOCKET,
                dbname=held.name,
                # The system account of the same name runs this, and opens no other.
                user="eds_projects",
                connect_timeout=CONNECT_SECONDS,
                options="-c lock_timeout=1min",
                autocommit=True,
            ) as warehouse,
            reach(told.workspaces, credentials) as workspace,
        ):
            yield warehouse, workspace, told
    except SettingsError as error:
        raise CannotError(str(error)) from error
    except psycopg.Error as error:
        what = error.sqlstate or str(error).partition("\n")[0]
        raise CannotError(
            f"the workspaces are as before: {type(error).__name__} ({what})"
        ) from error


def _keep_projects(settings: Path, credentials: Path) -> int:
    from eds.projects.declared import ProjectsError, load_projects
    from eds.projects.keeping import keep

    today = datetime.now(UTC).date()
    with _projects(settings, credentials) as (warehouse, workspace, told):
        declared, wrong = None, None
        try:
            declared = load_projects(told.projects, today)
        except ProjectsError as error:
            # Whoever left the warehouse does not wait for the file to be put right.
            wrong = error
        code = _report(keep(warehouse, workspace, declared, today))
    if wrong is not None:
        raise CannotError(str(wrong)) from wrong
    return code


def _copy_projects(settings: Path, credentials: Path) -> int:
    from eds.projects.copying import copy_due
    from eds.projects.declared import ProjectsError, load_projects

    now = datetime.now(UTC)
    try:
        with _projects(settings, credentials) as (warehouse, workspace, told):
            declared = partial(load_projects, told.projects, now.date())
            return _report(copy_due(warehouse, workspace, declared, now, told.nightly))
    except ProjectsError as error:
        raise CannotError(str(error)) from error


def _credentials() -> Path:
    return Path(os.environ.get(CREDENTIALS, "/nonexistent"))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="eds", description="What a host of the platform runs.")
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    database = commands.add_parser(
        "prepare-database",
        help="make a zone's database on this host, or bring it up to date, as its server's account",
    )
    database.add_argument("zone", choices=("nominative", "warehouse", "workspaces"))
    commands.add_parser(
        "load-vocabulary",
        help="apply the vocabulary and the map the site gives, when either changed",
    )
    commands.add_parser(
        "list-unmapped", help="write the list of the warehouse's codes that have no concept"
    )
    commands.add_parser(
        "report-completeness", help="write how complete, month by month, what was deposited is"
    )
    commands.add_parser("draw-keys", help="print new keys for the table of correspondence")
    commands.add_parser(
        "take-deposits", help="take what sources deposited out of their reach, and empty the rest"
    )
    commands.add_parser("load-deposits", help="check, pseudonymise and load what was taken")
    commands.add_parser(
        "keep-to-retention", help="destroy what both zones have kept as long as they may"
    )
    commands.add_parser(
        "answer-rights", help="do in the warehouse what people who exercise their rights asked for"
    )
    commands.add_parser(
        "select-people", help="look in the warehouse for the people that requests describe"
    )
    officer = commands.add_parser(
        "tell-officer", help="write to the data-protection officer of each medical emergency"
    )
    officer.add_argument(
        "--check",
        action="store_true",
        help="ask the mail relay whether it would, and write nothing",
    )
    commands.add_parser(
        "lend-renewal", help="let the intake zone renew the keys of the table of correspondence"
    )
    commands.add_parser("end-renewal", help="take that right back")
    renewal = commands.add_parser(
        "renew-keys",
        help="put the table of correspondence under the first of the keys given on standard input",
    )
    renewal.add_argument(
        "--check", action="store_true", help="only print the rank of the keys that open it"
    )
    commands.add_parser(
        "open-reidentification", help="serve the pages the restricted team looks identities up in"
    )
    commands.add_parser(
        "keep-projects",
        help="close the projects that ended, shut out who is no longer a member, and take whoever "
        "left the warehouse out of every workspace",
    )
    commands.add_parser(
        "copy-projects",
        help="copy to each workspace what its project is given, under the numbers drawn for it",
    )
    arguments = parser.parse_args(argv)
    try:
        match arguments.command:
            case "prepare-database":
                return _prepare_database(arguments.zone)
            case "load-vocabulary":
                return _load_vocabulary(VOCABULARY)
            case "list-unmapped":
                return _list_unmapped(VOCABULARY)
            case "report-completeness":
                return _report_completeness(COMPLETENESS)
            case "draw-keys":
                return _draw_keys()
            case "take-deposits":
                return _take_deposits(INTAKE)
            case "keep-to-retention":
                return _keep_to_retention(INTAKE, _credentials())
            case "answer-rights":
                return _answer_rights(INTAKE, _credentials())
            case "select-people":
                return _select_people(INTAKE, _credentials())
            case "tell-officer":
                return _tell_officer(INTAKE, OFFICER, _credentials(), check=arguments.check)
            case "lend-renewal" | "end-renewal":
                return _lend_renewal(arguments.command == "lend-renewal")
            case "renew-keys":
                return _renew_keys(INTAKE, _credentials(), check=arguments.check)
            case "open-reidentification":
                return _open_reidentification(REIDENTIFICATION)
            case "keep-projects":
                return _keep_projects(PROJECTS, _credentials())
            case "copy-projects":
                return _copy_projects(PROJECTS, _credentials())
            case _:
                return _load_deposits(INTAKE, _credentials())
    except CannotError as error:
        sys.stderr.write(f"{error}\n")
        return CANNOT_RUN
    except Exception as error:
        # Its message may quote a row, and goes to the journal: only where it came from does.
        places = "".join(traceback.format_tb(error.__traceback__))
        sys.stderr.write(f"stopped by a fault of the program: {type(error).__name__}\n{places}")
        return CANNOT_RUN
