from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.databases import Server
from tests.intake.deposits import Deposit
from tests.intake.zones import Zones


@pytest.fixture
def deposit(tmp_path: Path) -> Deposit:
    return Deposit(tmp_path / "example")


@pytest.fixture
def zones(server: Server) -> Iterator[Zones]:
    made = Zones(server)
    yield made
    made.close()
