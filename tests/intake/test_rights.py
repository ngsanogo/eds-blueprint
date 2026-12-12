"""What takes deposits, run with the rights its unit leaves it, and no other.

Root with two capabilities is neither a person nor the root of a test: what
it may do to a file depends on whom the file belongs to at that moment. `make
test-hosts` runs this in Debian, with those rights.
"""

from __future__ import annotations

import os
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from eds.intake.deposit import Rule
from eds.intake.transit import Places
from tests.intake.test_transit import DEPOSIT, Door

ROLE = Path(__file__).parents[2] / "deploy/roles/intake"
UNIT = ROLE / "templates/eds-blueprint-intake-take.service.j2"
# Their numbers, in the mask Linux shows (capabilities(7)).
NUMBERS = {"CAP_CHOWN": 0, "CAP_DAC_OVERRIDE": 1}
# The accounts of a source and of the service: neither is this one.
A_SOURCE, THE_SERVICE = 3001, 3002


def _held() -> int:
    """The capabilities this process runs with."""
    status = Path("/proc/self/status")
    if os.geteuid() != 0 or not status.is_file():
        return 0
    found = re.search(r"^CapEff:\s*([0-9a-f]+)$", status.read_text(), re.MULTILINE)
    return int(found[1], 16) if found else 0


@pytest.fixture
def door(tmp_path: Path) -> Door:
    """A door whose source and service are accounts of their own, as on a host."""
    unit = re.search(r"^CapabilityBoundingSet=(.+)$", UNIT.read_text(), re.MULTILINE)
    assert unit is not None
    if _held() != sum(1 << NUMBERS[name] for name in unit[1].split()):
        pytest.skip("run as root with the two rights of the unit: `make test-hosts`")
    made = Door(tmp_path)
    made.places = Places(made.places.deposits, made.places.transit, THE_SERVICE, THE_SERVICE)
    os.chown(made.places.transit, THE_SERVICE, THE_SERVICE)
    made.reports.chmod(0o2750)
    os.chown(made.reports, THE_SERVICE, A_SOURCE)
    made.incoming.chmod(0o700)
    os.chown(made.incoming, A_SOURCE, A_SOURCE)
    return made


def _deposit(door: Door, name: str = DEPOSIT) -> None:
    """A deposit as its source leaves it: closed to everyone else."""
    written = door.write(name=name)
    for path in (*written.iterdir(), written):
        path.chmod(0o700 if path is written else 0o600)
        os.chown(path, A_SOURCE, A_SOURCE)


def test_a_source_deposit_is_taken_and_given_to_the_service(door: Door) -> None:
    _deposit(door)
    assert [said.failed for said in door.take()] == [False]
    assert door.left == []
    (copy,) = door.places.taken.iterdir()
    for path in (copy, *copy.iterdir()):
        assert (path.stat().st_uid, path.stat().st_gid) == (THE_SERVICE, THE_SERVICE)
    # Its day is counted from the moment it came.
    assert abs(datetime.now(UTC).timestamp() - copy.stat().st_mtime) < 60


def test_what_stayed_too_long_is_removed_and_its_source_told(door: Door) -> None:
    _deposit(door)
    assert door.take()
    _deposit(door, "20261130-2")
    assert [said.failed for said in door.take(after=timedelta(days=1))] == [False, False]
    assert (door.left, door.taken) == ([], [])
    for deposit in (DEPOSIT, "20261130-2"):
        assert door.refused_for(deposit) == [Rule.NOT_LOADED_IN_TIME]
        answer = (door.reports / f"{deposit}.md").stat()
        assert (answer.st_gid, oct(answer.st_mode & 0o777)) == (A_SOURCE, "0o640")
