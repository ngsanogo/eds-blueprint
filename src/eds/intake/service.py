"""Checks, pseudonymises and loads the deposits taken from their sources.

It is the one path from a source to the warehouse: what the check refuses
goes no further, what it accepts loses whoever it names in the nominative
zone, and what is left is loaded. Whoever opposes being in the warehouse is
taken out of it before that, and stays out. The source is answered, and the
deposit removed, as soon as its fate is known.

When the platform is at fault (a database that does not answer, keys that
are not there), the deposit waits for the next run, and those of the same
source behind it: they are loaded in their order.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import Path

import psycopg
from psycopg import Connection, Error

from eds.database import DATABASES
from eds.intake.deposit import Refusal, Report, Sent, check_deposit
from eds.intake.dictionary import Dictionary
from eds.intake.pseudonymise import UnknownIdentifierError, pseudonymise
from eds.intake.settings import Servers
from eds.intake.sources import Catalogue
from eds.intake.transit import Places, Said, order, sent_as, taken_as, write_report
from eds.nominative.correspondence import forgotten
from eds.nominative.keys import Keys, KeysError
from eds.warehouse.loading import LoadRefusedError, forget, load

# Opens the database of a zone, as the account this service signs in as there.
type Connect = Callable[[str], Connection]

CONNECT_SECONDS = 10


def connector(servers: Servers, credentials: Path) -> Connect:
    """Signs in to each database with the host's certificate, over TLS alone."""
    at = {"nominative": servers.nominative, "warehouse": servers.warehouse}

    def connect(zone: str) -> Connection:
        database = DATABASES[zone]
        return psycopg.connect(
            host=at[zone].host,
            port=at[zone].port,
            dbname=database.name,
            user=database.signs_in,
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
    with connect("nominative") as nominative:
        pseudonymised = pseudonymise(checked, nominative, keys)
        gone = forgotten(nominative)
    try:
        with connect("warehouse") as warehouse:
            # Apart from what follows: it is done even when the deposit is refused below.
            forget(gone, warehouse)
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


def load_taken(
    places: Places,
    dictionary: Dictionary,
    catalogue: Catalogue,
    connect: Connect,
    keys: Keys,
    clock: Callable[[], datetime],
) -> Iterator[Said]:
    """Gives every deposit taken its fate, source by source and in their order."""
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
