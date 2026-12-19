"""Runs the restricted team's door.

Its certificate shows browsers which site they are on, and the nominative
zone's database which service signs in.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import partial
from urllib.parse import urlsplit

import psycopg
from psycopg import Connection

from eds.database import DATABASES
from eds.door.address import BACK
from eds.door.serving import run
from eds.door.signin import Keycloak, Provider, Sessions
from eds.intake.answers import Answers
from eds.nominative.keys import Keys
from eds.reidentification.address import OPENS
from eds.reidentification.app import Door
from eds.reidentification.settings import Settings

# The zone whose database it asks, and who it signs in there as.
NOMINATIVE = DATABASES["nominative"]
CONNECT_SECONDS = 10
# Ten thousand people are looked up well within it.
STATEMENT_SECONDS = 60
# How long a server may say nothing, not even that it is there, before it is taken for lost. Its
# own limit on a statement is of no use then.
SILENT_SECONDS = 60


def connector(settings: Settings) -> Callable[[], Connection]:
    """Signs in to the nominative zone's database as the team's account."""
    return partial(
        psycopg.connect,
        host=settings.nominative.host,
        port=settings.nominative.port,
        dbname=NOMINATIVE.name,
        user=NOMINATIVE.asked_by,
        sslmode="verify-full",
        sslrootcert=str(settings.root),
        sslcert=str(settings.certificate),
        sslkey=str(settings.key),
        connect_timeout=CONNECT_SECONDS,
        options=f"-c statement_timeout={STATEMENT_SECONDS}s",
        # While an answer is waited for, then while a question has not been received.
        keepalives_idle=SILENT_SECONDS // 2,
        keepalives_interval=SILENT_SECONDS // 6,
        keepalives_count=3,
        tcp_user_timeout=SILENT_SECONDS * 1000,
        autocommit=True,
    )


def door(settings: Settings, keys: Callable[[], Keys], provider: Provider | None = None) -> Door:
    at = urlsplit(settings.url)
    provider = provider or Keycloak(
        OPENS, settings.issuer, settings.root, f"{settings.url}{BACK}", f"{settings.url}/"
    )

    def clock() -> datetime:
        return datetime.now(UTC)

    asked = urlsplit(settings.issuer)
    return Door(
        sessions=Sessions(provider, clock),
        connect=connector(settings),
        keys=keys,
        answers=Answers(settings.answers),
        numberings=settings.numberings,
        copy_within=timedelta(days=settings.copy_within_days),
        clock=clock,
        provider=f"{asked.scheme}://{asked.netloc}",
        host=at.netloc,
    )


def serve(settings: Settings) -> None:
    # Read again for each request: a renewal puts new ones there (ADR 28).
    keys = partial(Keys.read, settings.keys)
    keys()  # refuses to start without them
    run(settings, door(settings, keys))
