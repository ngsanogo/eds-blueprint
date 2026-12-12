from __future__ import annotations

from collections.abc import Callable, Iterator

import pytest
from psycopg import Connection

from eds.nominative.correspondence import PACKAGE
from eds.nominative.keys import Keys
from tests.databases import Server

# Opens the test's nominative database with the rights of an account.
type Open = Callable[[str | None], Connection]


@pytest.fixture
def keys() -> Keys:
    return Keys.draw()


@pytest.fixture
def nominative(server: Server) -> Iterator[Open]:
    name = server.make(PACKAGE)
    opened: list[Connection] = []

    def open_as(role: str | None) -> Connection:
        opened.append(server.connect(name, role))
        return opened[-1]

    yield open_as
    for connection in opened:
        connection.close()
