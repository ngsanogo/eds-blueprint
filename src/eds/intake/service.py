"""Checks, pseudonymises and loads the deposits taken from their sources.

It is the one path from a source to the warehouse: what the check refuses
goes no further, what it accepts loses whoever it names in the nominative
zone, and what is left is loaded. Whoever opposes being in the warehouse is
taken out of it before that, and stays out; whoever had the use of their data
restricted is loaded, and shown to nobody. The source is answered, and the
deposit removed, as soon as its fate is known.

When the platform is at fault (a database that does not answer, keys that
are not there), the deposit waits for the next run, and those of the same
source behind it: they are loaded in their order.

Every night it also destroys what has been kept long enough.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import date, datetime, timedelta
from pathlib import Path

import psycopg
from psycopg import Connection, Error

from eds.database import DATABASES
from eds.intake.deposit import Refusal, Report, Sent, check_deposit
from eds.intake.dictionary import Dictionary
from eds.intake.pseudonymise import UnknownIdentifierError, pseudonymise
from eds.intake.settings import Servers
from eds.intake.sources import Catalogue
from eds.intake.transit import (
    BusyError,
    Places,
    Said,
    alone,
    order,
    sent_as,
    taken_as,
    write_report,
)
from eds.nominative.correspondence import leave, wishes
from eds.nominative.keys import Keys, KeysError
from eds.nominative.renewal import renew, sealed_with
from eds.nominative.requests import close_requests
from eds.warehouse.loading import LoadRefusedError, load, settle
from eds.warehouse.retention import Withdrawn, gone, purge

# Opens the database of a zone, as the account this service signs in as there.
type Connect = Callable[[str], Connection]

CONNECT_SECONDS = 10
# How long the night's run waits for a deposit to be loaded: a site's first
# one may take hours, and the next night is soon enough.
LONGEST_WAIT = timedelta(hours=3)


def connector(servers: Servers, credentials: Path) -> Connect:
    """Signs in to each database with the host's certificate, over TLS alone."""
    at = {"nominative": servers.nominative, "warehouse": servers.warehouse}

    def connect(zone: str) -> Connection:
        database = DATABASES[zone]
        return psycopg.connect(
            host=at[zone].host,
            port=at[zone].port,
            dbname=database.name,
            user=database.fed_by,
            sslmode="verify-full",
            sslrootcert=str(credentials / "root_ca.crt"),
            sslcert=str(credentials / "host.crt"),
            sslkey=str(credentials / "host.key"),
            connect_timeout=CONNECT_SECONDS,
            # A server that stops answering is given up on after a minute; one
            # that works for an hour on a long statement is not.
            keepalives_idle=30,
            keepalives_interval=10,
            keepalives_count=3,
            autocommit=True,
        )

    return connect


def what_failed(error: Error) -> str:
    """Why a database did not do what it was asked, without its message when it may quote a row."""
    if error.sqlstate is None:
        # Nothing was asked yet: it is the library that says why it could not connect.
        return str(error).partition("\n")[0] or type(error).__name__
    return f"the database answered {error.sqlstate} ({type(error).__name__})"


def _load(
    places: Places,
    sent: Sent,
    dictionary: Dictionary,
    catalogue: Catalogue,
    connect: Connect,
    keys: Keys,
    clock: Callable[[], datetime],
) -> tuple[Report, str]:
    """What became of one deposit: what its source is answered, and what the journal says."""
    folder = places.taken / taken_as(sent)
    checked = check_deposit(folder, dictionary, catalogue, clock(), sent)
    report = checked.report
    if not report.accepted:
        rules = ", ".join(sorted({refusal.rule for refusal in report.refusals}))
        return report, f"refused ({rules})"
    with connect("warehouse") as warehouse:
        left = gone(warehouse)
    with connect("nominative") as nominative:
        # First: whoever comes back gets another pseudonym, even in a table
        # brought back from a backup.
        leave(nominative, left)
        pseudonymised = pseudonymise(checked, nominative, keys)
        wanted = wishes(nominative)
    try:
        with connect("warehouse") as warehouse:
            # Apart from what follows: it is done even when the deposit is refused below.
            settle(wanted, warehouse)
            loaded = load(pseudonymised, warehouse)
    except LoadRefusedError as refused:
        refusals = (Refusal(rule=refused.rule),)
        return report.model_copy(update={"refusals": refusals}), f"refused ({refused.rule})"
    rows = sum(loaded.rows.values())
    opposed = pseudonymised.tally.opposed_people
    fate = f"loaded, {rows} rows about {loaded.people} people"
    if opposed:
        fate += f", {opposed} set aside who oppose it"
    return report.model_copy(update={"loaded_at": clock(), "opposed": opposed}), fate


def keep_to_retention(
    places: Places, dictionary: Dictionary, catalogue: Catalogue, connect: Connect, today: date
) -> Iterator[Said]:
    """Destroys what was kept long enough, in both zones, and settles who has left either.

    To be run every night. It also has a zone brought back from a backup
    forget again whoever the other no longer has.
    """
    everything = tuple(table.id for table in dictionary.reaching)
    try:
        with (
            alone(places, LONGEST_WAIT),
            connect("nominative") as nominative,
            connect("warehouse") as warehouse,
        ):
            closed = close_requests(nominative)
            lost = settle(wishes(nominative), warehouse)
            purged = purge(
                warehouse,
                catalogue.oldest(today),
                today,
                {source.id: source.kept_until for source in catalogue.sources},
                [
                    Withdrawn(one.source, one.tables or everything, one.decision, one.decided_on)
                    for one in catalogue.withdrawn
                ],
                lambda left: leave(nominative, left),
            )
    except BusyError as busy:
        yield Said(f"nothing is destroyed tonight: {busy}", failed=True)
    except Error as error:
        yield Said(f"nothing is destroyed tonight: {what_failed(error)}", failed=True)
    else:
        if closed:
            yield Said(f"requests that are closed named {closed} people: forgotten")
        if lost:
            yield Said(
                f"{lost} requests to leave the warehouse, or on the use of one's data, are in the "
                "register no more: the nominative zone was brought back from a backup. Record "
                "again what was asked since that backup (ADR 31)",
                failed=True,
            )
        rows = _rows_of(purged.rows)
        for one in purged.withdrawn:
            yield Said(f"`{one.source}`, withdrawn on {one.decided_on}: {_rows_of(one.rows)}")
        yield Said(
            f"kept from {purged.kept_from}: {rows or 'no row'} destroyed; nothing is left of "
            f"{purged.people} people, {purged.stays} stays, {purged.professionals} professionals"
        )


def renew_keys(places: Places, connect: Connect, newest_first: Sequence[Keys]) -> Said:
    """Puts the table of correspondence under the newest of these keys.

    What it is under now is one of the others: the pair before, or an older
    one when the table comes from a backup. It waits for whoever loads a
    deposit, and has the others wait.
    """
    with alone(places, LONGEST_WAIT), connect("nominative") as nominative:
        rank = sealed_with(nominative, newest_first)
        if rank == 0:
            return Said("the table of correspondence is under the newest keys: nothing to do")
        done = renew(nominative, newest_first[rank], newest_first[0])
    return Said(
        "the table of correspondence is under new keys: "
        f"{done.people} people, {done.stays} stays, {done.professionals} professionals and "
        f"{done.words} words on being in the warehouse were sealed again"
    )


def _rows_of(rows: Mapping[str, int]) -> str:
    return ", ".join(f"{count} of {table}" for table, count in sorted(rows.items()))


def load_taken(
    places: Places,
    dictionary: Dictionary,
    catalogue: Catalogue,
    connect: Connect,
    keys: Keys,
    clock: Callable[[], datetime],
) -> Iterator[Said]:
    """Gives every deposit taken its fate; leaves them to the next run when another is at work."""
    try:
        with alone(places):
            yield from _load_waiting(places, dictionary, catalogue, connect, keys, clock)
    except BusyError as busy:
        yield Said(f"deposits wait for the next run: {busy}")


def _load_waiting(
    places: Places,
    dictionary: Dictionary,
    catalogue: Catalogue,
    connect: Connect,
    keys: Keys,
    clock: Callable[[], datetime],
) -> Iterator[Said]:
    """Source by source, and in their order."""
    waiting = sorted(
        (sent_as(folder.name) for folder in places.taken.iterdir()),
        key=lambda sent: (sent.source, order(sent.deposit)),
    )
    held_up: set[str] = set()
    for sent in waiting:
        if sent.source in held_up:
            continue
        name = f"`{sent.deposit}` of `{sent.source}`"
        left = "not loaded"
        try:
            report, fate = _load(places, sent, dictionary, catalogue, connect, keys, clock)
            left = "not answered"
            write_report(places, sent, report)
            shutil.rmtree(places.taken / taken_as(sent))
        except Error as error:
            problem = what_failed(error)
        except (KeysError, UnknownIdentifierError) as error:
            # Neither ever quotes what it is about.
            problem = str(error)
        except OSError as error:
            # Never the file it is about: a source names its files as it likes.
            problem = error.strerror or type(error).__name__
        else:
            yield Said(f"{name}: {fate}")
            continue
        held_up.add(sent.source)
        yield Said(f"{name}: {left}, will be tried again: {problem}", failed=True)
