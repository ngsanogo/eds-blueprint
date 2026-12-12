from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from psycopg import Connection

from eds.intake.pseudonymise import PseudonymisedDeposit, pseudonymise
from eds.nominative.correspondence import PACKAGE as NOMINATIVE
from eds.nominative.keys import Keys
from eds.warehouse.loading import PACKAGE
from tests.databases import Server
from tests.intake.deposits import Deposit
from tests.warehouse.vocabulary import write_vocabulary

# After every deposit the tests make, the next ones of a source included.
LATE = datetime(2027, 3, 1, tzinfo=UTC)

# Opens the test's warehouse with the rights of an account.
type Open = Callable[[str | None], Connection]
# Takes people out of a deposit, as the intake zone does.
type Pseudonymise = Callable[[Deposit], PseudonymisedDeposit]


@pytest.fixture
def warehouse(server: Server) -> Iterator[Open]:
    """A warehouse whose site loaded a vocabulary."""
    name = server.make(PACKAGE)
    with server.connect(name) as owner:
        write_vocabulary(owner)
    opened: list[Connection] = []

    def open_as(role: str | None) -> Connection:
        opened.append(server.connect(name, role))
        return opened[-1]

    yield open_as
    for connection in opened:
        connection.close()


@pytest.fixture
def pseudonymised(server: Server) -> Iterator[Pseudonymise]:
    keys = Keys.draw()
    with server.connect(server.make(NOMINATIVE), "eds_pseudonymisation") as intake:
        yield lambda deposit: pseudonymise(deposit.check(LATE), intake, keys)


@pytest.fixture
def deposit(tmp_path: Path) -> Deposit:
    return Deposit(tmp_path / "out", patients=12)
