"""Runs the door: one process, over TLS alone, with a certificate of its own.

That certificate shows browsers which site they are on, and the nominative
zone's database which service signs in. It is renewed beside this process,
which takes the new one when its files change.
"""

from __future__ import annotations

import asyncio
import ssl
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from functools import partial
from urllib.parse import urlsplit

import psycopg
import uvicorn
from psycopg import Connection

from eds.database import DATABASES
from eds.intake.answers import Answers
from eds.nominative.keys import Keys
from eds.reidentification.address import BACK
from eds.reidentification.app import Door, Walls, say
from eds.reidentification.connections import CONNECTIONS, Loop, Patience
from eds.reidentification.settings import Settings
from eds.reidentification.signin import Keycloak, Provider, Sessions

# The zone whose database it asks, and who it signs in there as.
NOMINATIVE = DATABASES["nominative"]
CONNECT_SECONDS = 10
# Ten thousand people are looked up well within it.
STATEMENT_SECONDS = 60
# How long a server may say nothing, not even that it is there, before it is taken for lost. Its
# own limit on a statement is of no use then.
SILENT_SECONDS = 60
# How often the certificate's files are looked at.
CERTIFICATE_SECONDS = 60
# What TLS 1.2 may use; `eds.pki.policy` is what the proofs hold it to.
SUITES = "ECDHE+AESGCM:ECDHE+CHACHA20"
CURVE = "prime256v1"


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


def tls(settings: Settings) -> ssl.SSLContext:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.set_ciphers(SUITES)
    context.set_ecdh_curve(CURVE)
    context.load_cert_chain(settings.certificate, settings.key)
    return context


def _written(settings: Settings) -> tuple[int, int]:
    return settings.certificate.stat().st_mtime_ns, settings.key.stat().st_mtime_ns


async def keep_certificate(settings: Settings, context: ssl.SSLContext) -> None:
    """Has new connections use the certificate its files hold, once they changed."""
    held = _written(settings)
    while True:
        await asyncio.sleep(CERTIFICATE_SECONDS)
        try:
            found = _written(settings)
            if found != held:
                # Tried apart first: a certificate without its key would stop the one in use.
                tls(settings)
                context.load_cert_chain(settings.certificate, settings.key)
                held = found
                say("the certificate was renewed, and is in use")
        except OSError as error:
            # Half written, or gone for a moment: the one before is still good.
            say(f"the certificate cannot be read, the one before stays: {type(error).__name__}")


def door(settings: Settings, keys: Callable[[], Keys], provider: Provider | None = None) -> Door:
    at = urlsplit(settings.url)
    provider = provider or Keycloak(
        settings.issuer, settings.root, f"{settings.url}{BACK}", f"{settings.url}/"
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


async def _serve(settings: Settings, opened: Door) -> None:
    context = tls(settings)
    config = uvicorn.Config(
        Walls(opened.app(), opened.host, opened.provider),
        host=settings.address,
        port=settings.port,
        # An address holds the code a sign-in brings back: none is written down.
        access_log=False,
        log_level="warning",
        server_header=False,
        proxy_headers=False,
        ws="none",
        lifespan="off",
        http=Patience,
        limit_concurrency=CONNECTIONS,
        timeout_graceful_shutdown=10,
    )
    config.load()
    config.ssl = context
    beside = asyncio.create_task(keep_certificate(settings, context))
    try:
        say(f"the door is open at {settings.url}")
        await uvicorn.Server(config).serve()
    finally:
        beside.cancel()
        with suppress(asyncio.CancelledError):
            await beside


def serve(settings: Settings) -> None:
    # Read again for each request: a renewal puts new ones there (ADR 28).
    keys = partial(Keys.read, settings.keys)
    keys()  # refuses to start without them
    asyncio.run(_serve(settings, door(settings, keys)), loop_factory=Loop)
