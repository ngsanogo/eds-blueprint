"""Runs a door: one process, over TLS alone, with a certificate of its own.

The certificate is renewed beside this process, which takes the new one when
its files change.
"""

from __future__ import annotations

import asyncio
import ssl
from contextlib import suppress
from pathlib import Path

import uvicorn
from pydantic import Field

from eds.compliance.model import Model
from eds.door.address import URL
from eds.door.connections import CONNECTIONS, Loop, Patience
from eds.door.entrance import Entrance
from eds.door.journal import say

# How often the certificate's files are looked at.
CERTIFICATE_SECONDS = 60
# What TLS 1.2 may use; `eds.pki.policy` is what the proofs hold it to.
SUITES = "ECDHE+AESGCM:ECDHE+CHACHA20"
CURVE = "prime256v1"


class Place(Model):
    """Where a door is, and how people and the provider know it: every door's settings."""

    # The address it listens on, and the one people type: `https://` and a name its
    # certificate carries.
    address: str = Field(min_length=1)
    port: int = Field(ge=1, le=65535)
    url: str = Field(pattern=f"^{URL.pattern}$")
    # The realm people sign in to, as the provider names itself.
    issuer: str = Field(pattern=r"^https://[^/\s]+/realms/[a-z0-9-]+$")
    # The certificate of this service alone, and the root it trusts. They are
    # read again when they change.
    certificate: Path
    key: Path
    root: Path


def tls(place: Place) -> ssl.SSLContext:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.set_ciphers(SUITES)
    context.set_ecdh_curve(CURVE)
    context.load_cert_chain(place.certificate, place.key)
    return context


def _written(place: Place) -> tuple[int, int]:
    return place.certificate.stat().st_mtime_ns, place.key.stat().st_mtime_ns


async def keep_certificate(place: Place, context: ssl.SSLContext) -> None:
    """Has new connections use the certificate its files hold, once they changed."""
    held = _written(place)
    while True:
        await asyncio.sleep(CERTIFICATE_SECONDS)
        try:
            found = _written(place)
            if found != held:
                # Tried apart first: a certificate without its key would stop the one in use.
                tls(place)
                context.load_cert_chain(place.certificate, place.key)
                held = found
                say("the certificate was renewed, and is in use")
        except OSError as error:
            # Half written, or gone for a moment: the one before is still good.
            say(f"the certificate cannot be read, the one before stays: {type(error).__name__}")


async def serve(place: Place, door: Entrance) -> None:
    context = tls(place)
    config = uvicorn.Config(
        door.app(),
        host=place.address,
        port=place.port,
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
    beside = asyncio.create_task(keep_certificate(place, context))
    try:
        say(f"the door is open at {place.url}")
        await uvicorn.Server(config).serve()
    finally:
        beside.cancel()
        with suppress(asyncio.CancelledError):
            await beside


def run(place: Place, door: Entrance) -> None:
    """Serves until it is told to stop."""
    asyncio.run(serve(place, door), loop_factory=Loop)
