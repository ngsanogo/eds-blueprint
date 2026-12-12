from __future__ import annotations

from pathlib import Path

import pytest

from tests.intake.deposits import Deposit


@pytest.fixture
def deposit(tmp_path: Path) -> Deposit:
    return Deposit(tmp_path / "example")
