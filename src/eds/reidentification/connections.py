"""How long the door listens to a caller, and to how many from one place.

The server takes a bounded number of connections. One workstation that opens
them all and says nothing would keep the team out, in an emergency too. A
connection therefore says what it wants within seconds, and an address holds a
share of them.
"""

from __future__ import annotations

import asyncio
from typing import Any

import h11
from uvicorn.protocols.http.h11_impl import H11Protocol

# What every caller is given together: far more browsers than the team has.
CONNECTIONS = 200
# What one address is given of them: several people may share one.
CONNECTIONS_EACH = 40
# How long a caller may take to come in, then to say each request whole.
REQUEST_SECONDS = 10


class Patience(H11Protocol):
    """A connection that is given up when its request does not come."""

    _late: asyncio.TimerHandle | None = None

    def connection_made(self, transport: asyncio.Transport) -> None:  # type: ignore[override]
        super().connection_made(transport)
        near = sum(1 for one in self.connections if _address(one) == _address(self))
        if near > CONNECTIONS_EACH:
            transport.abort()
        else:
            self._expect()

    def connection_lost(self, exc: Exception | None) -> None:
        self._heard()
        super().connection_lost(exc)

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


def _address(connection: Any) -> str | None:
    return connection.client[0] if connection.client else None


class Loop(asyncio.SelectorEventLoop):
    """The event loop of the door: a caller that does not finish coming in is given up too."""

    async def create_server(self, *given: Any, **asked: Any) -> asyncio.Server:
        if asked.get("ssl") is not None:
            asked["ssl_handshake_timeout"] = REQUEST_SECONDS
        return await super().create_server(*given, **asked)
