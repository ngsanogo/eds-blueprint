from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import pytest
from psycopg import Connection

from eds.intake.pseudonymise import PseudonymisedDeposit, pseudonymise
from eds.nominative.keys import Keys
from eds.warehouse.apart import made_apart
from eds.warehouse.omop import fill
from eds.warehouse.vocabulary import TABLES
from tests.databases import Server
from tests.intake.deposits import Deposit
from tests.warehouse.vocabulary import write_vocabulary

# After every deposit the tests make, the next ones of a source included.
LATE = datetime(2027, 3, 1, tzinfo=UTC)

# Opens the test's warehouse with the rights of an account.
type Open = Callable[[str | None], Connection]
# Takes people out of a deposit, as the intake zone does.
type Pseudonymise = Callable[[Deposit], PseudonymisedDeposit]


@contextmanager
def _as_owner(connection: Connection) -> Iterator[None]:
    """As a site's warehouse does it, where a test's connection may do anything."""
    connection.execute("set local role eds_warehouse_owner")
    yield
    connection.execute("set local role none")


@contextmanager
def applying(owner: Connection) -> Iterator[int]:
    """Works OMOP out again for everyone; the new tables take the others' place when it ends."""
    with owner.transaction(), _as_owner(owner), made_apart(owner) as new:
        new.lend(*TABLES, "source_to_concept_map")
        yield fill(owner, new)


def rebuild(owner: Connection) -> int:
    """The same, with nothing meanwhile; returns how many people."""
    with applying(owner) as people:
        return people


@pytest.fixture
def warehouse(server: Server) -> Iterator[Open]:
    """A warehouse whose site loaded a vocabulary."""
    name = server.make("warehouse")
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
    with server.connect(server.make("nominative"), "eds_pseudonymisation") as intake:
        yield lambda deposit: pseudonymise(deposit.check(LATE), intake, keys)


@pytest.fixture
def deposit(tmp_path: Path) -> Deposit:
    return Deposit(tmp_path / "out", patients=12)
