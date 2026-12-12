"""Made-up deposits: accepted as they are, the same for a seed, and about nobody."""

from __future__ import annotations

from pathlib import Path

from eds.intake.dictionary import platform_dictionary
from eds.intake.example import FIRST_NAMES, SITUATIONS, SURNAMES, USUAL
from tests.intake.deposits import Deposit


def test_made_up_deposits_are_accepted_whatever_the_seed(tmp_path: Path) -> None:
    for seed in range(5):
        report = Deposit(tmp_path / str(seed), patients=80, seed=seed).check().report
        assert report.accepted
        assert report.faults == ()
        assert all(count.kept == count.rows > 0 for count in report.tables)


def test_a_seed_makes_one_deposit(tmp_path: Path) -> None:
    first, again, other = (
        Deposit(tmp_path / name, seed=seed).folder for name, seed in (("a", 7), ("b", 7), ("c", 8))
    )
    names = sorted(path.name for path in first.iterdir())
    assert {n: (first / n).read_bytes() for n in names} == {
        n: (again / n).read_bytes() for n in names
    }
    assert (first / "patient.csv").read_bytes() != (other / "patient.csv").read_bytes()


def test_nobody_in_it_can_be_taken_for_someone(tmp_path: Path) -> None:
    deposit = Deposit(tmp_path / "example", patients=80)
    for row in deposit.rows("patient"):
        assert row["nom"] in SURNAMES
        assert row["prenom"] in {name for names in FIRST_NAMES.values() for name in names}
        # A birth abroad, in a country whose code is given to none.
        assert row["ins"] == "" or row["ins"][5:10] == "99000"
    assert {row["prescripteur_rpps"][:2] for row in deposit.rows("prescription")} == {"99"}
    assert {row["finess"][:2] for row in deposit.rows("sejour")} == {"99"}


def test_every_analysis_has_usual_values() -> None:
    codes = {analysis.code for analysis in platform_dictionary().analyses}
    assert set(USUAL) == codes
    for situation in SITUATIONS:
        assert set(situation.analyses) | set(situation.unusual or {}) <= codes
