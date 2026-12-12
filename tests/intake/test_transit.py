"""What becomes of what a source writes in its folder."""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, NamedTuple

import pytest

from eds.intake.deposit import MANIFEST, Report, Rule, Sent
from eds.intake.transit import LONGEST_STAY, MOST_FILES, QUIET, Places, Said, order, take

SOURCE = "dossier-patient"
DEPOSIT = "20261130-1"
SENT = Sent(SOURCE, DEPOSIT)
GIB = 1024**3


class Door:
    """The folder of one source on the intake zone's host, and what takes deposits from it."""

    def __init__(self, root: Path) -> None:
        self.confined = root / "deposits" / f"source-{SOURCE}"
        self.incoming = self.confined / "incoming"
        self.reports = self.confined / "reports"
        self.places = Places(root / "deposits", root / "transit", os.getuid(), os.getgid())
        for folder in (self.incoming, self.reports, self.places.transit):
            folder.mkdir(parents=True)

    def write(self, files: dict[str, bytes] | None = None, name: str = DEPOSIT) -> Path:
        """What a source writes, its manifest last unless the test leaves it out."""
        folder = self.incoming / name
        folder.mkdir()
        for file, content in (files or {"patient.csv": b"patient_id\n"}).items():
            (folder / file).write_bytes(content)
        (folder / MANIFEST).write_bytes(b"{}")
        return folder

    def take(self, after: timedelta = QUIET, largest: int = GIB) -> list[Said]:
        """As run so long from now, and a little: no test waits."""
        return list(take(self.places, largest, datetime.now(UTC) + after + timedelta(seconds=5)))

    @property
    def taken(self) -> list[str]:
        return sorted(path.name for path in self.places.taken.iterdir())

    @property
    def left(self) -> list[str]:
        return sorted(path.name for path in self.incoming.iterdir())

    def refused_for(self, deposit: str = DEPOSIT) -> list[Rule]:
        report = Report.model_validate_json((self.reports / f"{deposit}.json").read_bytes())
        assert (report.source, report.deposit) == (SOURCE, deposit)
        return [refusal.rule for refusal in report.refusals]


@pytest.fixture
def door(tmp_path: Path) -> Door:
    return Door(tmp_path)


def test_a_whole_deposit_is_taken_out_of_its_sources_reach(door: Door) -> None:
    written = door.write({"patient.csv": b"patient_id\nP1\n"})
    # A source may still hold open a file it has finished with.
    with (written / "patient.csv").open("ab") as still_open:
        assert door.take() == [Said(f"`{DEPOSIT}` of `{SOURCE}`: taken")]
        still_open.write(b"P2\n")
    assert door.left == []
    assert door.taken == [f"{SOURCE}.{DEPOSIT}"]
    copy = door.places.taken / f"{SOURCE}.{DEPOSIT}"
    assert (copy / "patient.csv").read_bytes() == b"patient_id\nP1\n"
    assert [oct(path.stat().st_mode & 0o777) for path in (copy, copy / MANIFEST)] == [
        "0o700",
        "0o600",
    ]


def test_a_deposit_still_on_its_way_is_left_alone(door: Door) -> None:
    written = door.write()
    assert door.take(after=timedelta()) == []
    (written / MANIFEST).unlink()
    assert door.take(after=timedelta(hours=2)) == []
    assert door.left == [DEPOSIT]
    assert door.taken == []


def test_a_deposit_never_completed_is_removed_within_the_day_and_its_source_told(
    door: Door,
) -> None:
    (door.write() / MANIFEST).unlink()
    (said,) = door.take(after=LONGEST_STAY)
    assert said == Said(f"`{DEPOSIT}` of `{SOURCE}`: refused (never-completed), and removed")
    assert door.left == door.taken == []
    assert door.refused_for() == [Rule.NEVER_COMPLETED]


def test_a_deposit_waits_no_more_than_a_day_before_and_after_it_is_taken(door: Door) -> None:
    """Its day is counted from the first file written, wherever the deposit is."""
    door.write()
    door.take(after=timedelta(hours=1))
    assert door.taken == [f"{SOURCE}.{DEPOSIT}"]
    assert door.take(after=LONGEST_STAY - timedelta(minutes=5)) == []
    (said,) = door.take(after=LONGEST_STAY)
    assert "not-loaded-in-time" in said.text
    assert door.taken == []
    assert door.refused_for() == [Rule.NOT_LOADED_IN_TIME]
    # One nobody came to take in its day, the host being stopped.
    door.write()
    door.take(after=LONGEST_STAY)
    assert door.left == door.taken == []
    assert door.refused_for() == [Rule.NOT_LOADED_IN_TIME]


def test_what_is_not_a_deposit_goes_within_the_day_and_is_not_named(door: Door) -> None:
    (door.incoming / "DUPONT Jeanne.csv").write_bytes(b"1")
    (door.incoming / DEPOSIT).write_bytes(b"a file and not a folder")
    nested = door.incoming / "extraction" / "hier"
    nested.mkdir(parents=True)
    (nested / "patient.csv").write_bytes(b"1")
    assert door.take(after=timedelta(hours=1)) == []
    said = door.take(after=LONGEST_STAY)
    assert door.left == []
    assert len(said) == 3
    assert "DUPONT" not in "".join(line.text for line in said)
    assert "extraction" not in "".join(line.text for line in said)


def _with_a_folder(door: Door) -> None:
    written = door.write()
    (written / "pieces").mkdir()


def _with_a_link(door: Door) -> None:
    written = door.write()
    (written / "patient.csv").unlink()
    (written / "patient.csv").symlink_to("/etc/passwd")


def _with_a_pipe(door: Door) -> None:
    written = door.write()
    os.mkfifo(written / "sejour.csv")


def _with_many_files(door: Door) -> None:
    door.write({f"{number}.csv": b"" for number in range(MOST_FILES)})


@pytest.mark.parametrize("written", [_with_a_folder, _with_a_link, _with_a_pipe, _with_many_files])
def test_what_a_deposit_never_holds_is_refused_unopened(
    door: Door, written: Callable[[Door], None]
) -> None:
    written(door)
    door.take()
    assert door.left == door.taken == []
    assert door.refused_for() == [Rule.NOT_A_DEPOSIT]
    assert Path("/etc/passwd").exists()


def test_a_deposit_too_large_is_refused(door: Door) -> None:
    door.write({"patient.csv": b"0" * 100})
    door.take(largest=50)
    assert door.left == door.taken == []
    assert door.refused_for() == [Rule.TOO_LARGE]


def test_a_deposit_waits_for_room_and_the_operator_is_told(
    door: Door, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Disk(NamedTuple):
        free: int

    door.write()
    monkeypatch.setattr(shutil, "disk_usage", lambda _: Disk(free=GIB))
    (said,) = door.take()
    assert said.failed
    assert door.left == [DEPOSIT]
    monkeypatch.undo()
    assert [said.failed for said in door.take()] == [False]


def test_the_same_name_again_waits_for_the_first(door: Door) -> None:
    door.write({"patient.csv": b"first"})
    door.take()
    door.write({"patient.csv": b"second"})
    assert door.take() == []
    assert door.left == [DEPOSIT]
    held = door.places.taken / f"{SOURCE}.{DEPOSIT}" / "patient.csv"
    assert held.read_bytes() == b"first"


def test_a_copy_cut_short_is_made_again(door: Door) -> None:
    door.take()
    cut = door.places.copying / f"{SOURCE}.{DEPOSIT}"
    cut.mkdir()
    (cut / "patient.csv").write_bytes(b"half")
    door.write({"patient.csv": b"whole"})
    door.take()
    assert list(door.places.copying.iterdir()) == []
    assert (door.places.taken / cut.name / "patient.csv").read_bytes() == b"whole"


def test_a_folder_that_became_a_link_is_not_followed(door: Door, tmp_path: Path) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / MANIFEST).write_bytes(b"{}")
    (door.incoming / DEPOSIT).symlink_to(elsewhere)
    assert door.take() == []
    door.take(after=LONGEST_STAY)
    assert door.left == []
    assert (elsewhere / MANIFEST).exists()


def test_one_entry_in_the_way_does_not_keep_the_others(
    door: Door, monkeypatch: pytest.MonkeyPatch
) -> None:
    door.write(name="20261130-1")
    door.write(name="20261130-2")
    remove = shutil.rmtree

    def refusing(path: Any, **more: Any) -> None:
        if path == "20261130-1":
            raise PermissionError(1, "Operation not permitted")
        remove(path, **more)

    monkeypatch.setattr(shutil, "rmtree", refusing)
    said = door.take()
    assert Said(f"`20261130-1` of `{SOURCE}`: Operation not permitted", failed=True) in said
    assert Said(f"`20261130-2` of `{SOURCE}`: taken") in said


def test_the_answer_is_for_the_sources_people_and_its_programs(door: Door) -> None:
    (door.write() / MANIFEST).unlink()
    door.take(after=LONGEST_STAY)
    assert sorted(path.name for path in door.reports.iterdir()) == [
        f"{DEPOSIT}.json",
        f"{DEPOSIT}.md",
    ]
    assert "# Dépôt refusé" in (door.reports / f"{DEPOSIT}.md").read_text(encoding="utf-8")
    assert json.loads((door.reports / f"{DEPOSIT}.json").read_text())["loaded_at"] is None
    assert (door.reports / f"{DEPOSIT}.md").stat().st_mode & 0o777 == 0o640


def test_deposits_go_by_day_then_by_number() -> None:
    assert sorted(["20261130-10", "20261201-1", "20261130-9", "autre"], key=order) == [
        "20261130-9",
        "20261130-10",
        "20261201-1",
        "autre",
    ]
