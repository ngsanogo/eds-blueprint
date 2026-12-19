"""How long the door listens to a caller, and to how many from one place.

The server takes a bounded number of connections. One workstation that opens
them all and says nothing would keep the others out, in an emergency too. A
connection therefore says what it wants within seconds, takes its answer as it
comes, and an address holds a share of them.

What has not finished coming in (TLS) is bounded in time alone.
"""

from __future__ import annotations

import asyncio
import time
from ipaddress import ip_address, ip_network
from typing import Any, ClassVar

import h11
from uvicorn.protocols.http.h11_impl import H11Protocol

from eds.door.journal import say

# How long a caller may take to come in, to say each request whole, and to take its answer.
REQUEST_SECONDS = 10

# What every caller is given together: far more browsers than a team has.
CONNECTIONS = 200
# What one address is given of them: several people may share one.
CONNECTIONS_EACH = 40
# An address over its share is told of once in that time: people at work may be kept out by it.
TOLD_SECONDS = 60


class Patience(H11Protocol):
    """A connection that is given up when its request does not come, or its answer stays.

    Nothing is written of a caller who says nothing: browsers open connections
    they may never use.
    """

    _told: ClassVar[float | None] = None

    _late: asyncio.TimerHandle | None = None
    _stays: asyncio.TimerHandle | None = None

    def connection_made(self, transport: asyncio.Transport) -> None:  # type: ignore[override]
        super().connection_made(transport)
        whose = _whose(self)
        if sum(1 for one in self.connections if _whose(one) == whose) > CONNECTIONS_EACH:
            self._tell(f"`{whose}` holds {CONNECTIONS_EACH} connections, and is given no more")
            transport.abort()
        else:
            self._expect()

    def connection_lost(self, exc: Exception | None) -> None:
        self._heard()
        self._taken()
        super().connection_lost(exc)

    def pause_writing(self) -> None:
        super().pause_writing()
        self._taken()
        self._stays = self.loop.call_later(REQUEST_SECONDS, self.transport.abort)

    def resume_writing(self) -> None:
        self._taken()
        super().resume_writing()

    def data_received(self, data: bytes) -> None:
        self._expect()
        super().data_received(data)
        if self.conn.their_state not in (h11.IDLE, h11.SEND_BODY):
            self._heard()

    def _expect(self) -> None:
        """From the first word of a request, or from the start of the connection."""
        if self._late is None:
            self._late = self.loop.call_later(REQUEST_SECONDS, self.transport.abort)

    def _heard(self) -> None:
        if self._late is not None:
            self._late.cancel()
            self._late = None

    def _taken(self) -> None:
        if self._stays is not None:
            self._stays.cancel()
            self._stays = None

    @classmethod
    def _tell(cls, what: str) -> None:
        now = time.monotonic()
        if cls._told is None or now - cls._told >= TOLD_SECONDS:
            cls._told = now
            say(what)


def _whose(connection: Any) -> str | None:
    """The address a connection comes from; in IPv6, its network: one machine has many there."""
    if not connection.client:
        return None
    address = ip_address(connection.client[0])
    if address.version == 4:
        return str(address)
    if address.ipv4_mapped:
        return str(address.ipv4_mapped)
    return str(ip_network((address.packed, 64), strict=False))


class Loop(asyncio.SelectorEventLoop):
    """The event loop of a door: a caller that does not finish coming in is given up too."""

    async def create_server(self, *given: Any, **asked: Any) -> asyncio.Server:
        if asked.get("ssl") is not None:
            asked["ssl_handshake_timeout"] = REQUEST_SECONDS
            asked["ssl_shutdown_timeout"] = REQUEST_SECONDS
        return await super().create_server(*given, **asked)
