"""The report of completeness, on stays whose gaps are known."""

from __future__ import annotations

import csv
import stat
from datetime import date
from pathlib import Path

import pytest
from psycopg.sql import SQL, Identifier

from eds.warehouse.completeness import (
    COLUMNS,
    DURING_A_STAY,
    FEWEST_STAYS,
    SMALLEST,
    STAY,
    Completeness,
    Month,
    Series,
    measure,
    render,
    write,
)
from tests.databases import ask
from tests.warehouse.conftest import Open

CARE, LABORATORY = "dossier-patient", "laboratoire"
# What a row of each table says, beside whose it is.
SAYS: dict[str, dict[str, object]] = {
    "diagnostic": {"code_cim10": "I10", "type_diagnostic": "DP", "date_recueil": date(2026, 1, 1)},
    "mesure": {
        "code_loinc": "8867-4",
        "valeur": 70,
        "unite": "/min",
        "date_mesure": date(2026, 1, 1),
    },
}


class Warehouse:
    """A warehouse in which each stay is put where a test wants it."""

    def __init__(self, open_as: Open) -> None:
        self.owner = open_as(None)
        self.loader = open_as("eds_loading")
        self.drawn = 0

    def put(self, table: str, **said: object) -> None:
        self.owner.execute(
            SQL("insert into core.{} ({}) values ({})").format(
                Identifier(table),
                SQL(", ").join(map(Identifier, said)),
                SQL(", ").join(SQL("%s") for _ in said),
            ),
            [*said.values()],
        )

    def deposit(self, source: str, extracted: date) -> int:
        self.drawn += 1
        [(number,)] = ask(
            self.owner,
            "insert into core.deposit (source, name, extracted_at) values (%s, %s, %s) "
            "returning deposit_id",
            source,
            f"depot-{self.drawn}",
            extracted,
        )
        return int(number)

    def stays(
        self, deposit: int, month: date, count: int, kind: str = "MCO", **seen: int
    ) -> list[int]:
        """So many stays that began that month, the first ones with a row of each table named."""
        made = []
        for rank in range(count):
            self.drawn += 1
            name = self.drawn.to_bytes(16, "big")
            [(person,)] = ask(
                self.owner,
                "insert into core.person (pseudonym) values (%s) returning person_id",
                name,
            )
            [(stay,)] = ask(
                self.owner, "insert into core.stay (pseudonym) values (%s) returning stay_id", name
            )
            whose = {"deposit_id": deposit, "patient_id": person, "sejour_id": stay}
            began = month.replace(day=1 + rank % 28)
            self.put("sejour", **whose, finess="000000000", type_sejour=kind, date_debut=began)
            for table, how_many in seen.items():
                if rank < how_many:
                    self.put(table, **whose, **SAYS[table])
            made.append(int(stay))
        return made


@pytest.fixture
def held(warehouse: Open) -> Warehouse:
    return Warehouse(warehouse)


def of(found: Completeness, table: str, source: str = CARE, kind: str = "MCO") -> Series:
    (one,) = (s for s in found.series if (s.source, s.kind, s.table) == (source, kind, table))
    return one


def series(table: str, *months: tuple[int, int]) -> Series:
    """The months of 2026, as stays and stays with a row."""
    return Series(
        CARE, "MCO", table, tuple(Month(date(2026, n, 1), *one) for n, one in enumerate(months, 1))
    )


def test_a_gap_in_what_a_source_extracted_is_found(held: Warehouse) -> None:
    """The table put in use in February, lost in April; the stays themselves are all there."""
    deposit = held.deposit(CARE, date(2026, 7, 10))
    for month, seen in ((1, 0), (2, 30), (3, 32), (4, 3), (5, 31), (6, 32)):
        held.stays(deposit, date(2026, month, 1), 40, diagnostic=40, mesure=seen)
    # The month of the extraction is not over: its few stays are no gap.
    held.stays(deposit, date(2026, 7, 1), 3)
    found = measure(held.loader)
    measured = of(found, "mesure")
    assert [(m.month.month, m.stays, m.seen) for m in measured.months] == [
        (1, 40, 0),
        (2, 40, 30),
        (3, 40, 32),
        (4, 40, 3),
        (5, 40, 31),
        (6, 40, 32),
    ]
    assert (measured.since, measured.low) == (date(2026, 2, 1), (date(2026, 4, 1),))
    assert of(found, "diagnostic").low == of(found, STAY).low == ()
    assert found.extracted_on == {CARE: date(2026, 7, 10)}
    assert {table for _, table in found.held} == {"diagnostic", "mesure"}


def test_a_month_without_a_stay_is_a_month_all_the_same(held: Warehouse) -> None:
    deposit = held.deposit(CARE, date(2026, 2, 1))
    for month in (date(2025, 10, 1), date(2025, 11, 1), date(2026, 1, 1)):
        held.stays(deposit, month, FEWEST_STAYS)
    stays = of(measure(held.loader), STAY)
    assert [month.stays for month in stays.months] == [FEWEST_STAYS, FEWEST_STAYS, 0, FEWEST_STAYS]
    assert stays.low == (date(2025, 12, 1),)


def test_each_source_and_each_type_of_stay_is_judged_apart(held: Warehouse) -> None:
    """Another source's rows about a stay do not fill the gap of the one that declared it."""
    care = held.deposit(CARE, date(2026, 3, 1))
    laboratory = held.deposit(LABORATORY, date(2026, 3, 1))
    (stay, *_) = held.stays(care, date(2026, 1, 1), 2, mesure=0)
    held.stays(care, date(2026, 1, 1), 5, kind="PSY", mesure=5)
    [(person,)] = ask(held.owner, "select patient_id from core.sejour where sejour_id = %s", stay)
    held.put("mesure", deposit_id=laboratory, patient_id=person, sejour_id=stay, **SAYS["mesure"])
    found = measure(held.loader)
    assert [m.seen for m in of(found, "mesure").months] == [0, 0]
    assert [m.seen for m in of(found, "mesure", kind="PSY").months] == [5, 0]
    assert LABORATORY not in {one.source for one in found.series}


def test_a_stay_deposited_twice_counts_once_as_it_was_last_said(held: Warehouse) -> None:
    first = held.deposit(CARE, date(2026, 2, 1))
    (stay,) = held.stays(first, date(2026, 1, 1), 1, mesure=1)
    second = held.deposit(CARE, date(2026, 3, 1))
    [(person,)] = ask(held.owner, "select patient_id from core.sejour")
    whose = {"deposit_id": second, "patient_id": person, "sejour_id": stay}
    held.put("sejour", **whose, finess="0", type_sejour="SMR", date_debut=date(2026, 2, 2))
    held.put("mesure", **whose, **SAYS["mesure"])
    found = measure(held.loader)
    assert of(found, "mesure", kind="SMR").months == (Month(date(2026, 2, 1), 1, 1),)
    assert {one.kind for one in found.series} == {"SMR"}


def test_rows_without_a_stay_are_counted_apart(held: Warehouse) -> None:
    deposit = held.deposit(CARE, date(2026, 2, 1))
    held.stays(deposit, date(2026, 1, 1), 12, mesure=12)
    [(person,), *_] = ask(held.owner, "select patient_id from core.sejour")
    for _ in range(SMALLEST):
        held.put("mesure", deposit_id=deposit, patient_id=person, **SAYS["mesure"])
    found = measure(held.loader)
    assert found.held[CARE, "mesure"] == (12 + SMALLEST, SMALLEST)
    assert f"{SMALLEST} sur {12 + SMALLEST} de `mesure`" in render(found)


@pytest.mark.parametrize(
    ("one", "since", "low"),
    [
        # Too few stays in a month to speak of its share.
        (series("mesure", (40, 40), (FEWEST_STAYS - 1, 0), (40, 40)), 1, ()),
        (series("mesure", (40, 40), (FEWEST_STAYS, 0), (40, 40)), 1, (2,)),
        # Half of what is usual is not low.
        (series("mesure", (40, 40), (40, 20), (40, 40)), 1, ()),
        (series("mesure", (40, 40), (40, 19), (40, 40)), 1, (2,)),
        # A system put in use late: the months before it are not what is usual.
        (series("mesure", (40, 0), (40, 0), (40, 0), (40, 38), (40, 0)), 4, (5,)),
        # What was never there has no usual month.
        (series("mesure", (40, 0), (40, 0)), None, ()),
        (series("mesure", (5, 5), (5, 0)), None, ()),
        (series("mesure", (40, 5), (40, SMALLEST - 6)), None, ()),
        (series("mesure", (40, 5), (40, SMALLEST - 5)), 1, ()),
        # The stays are judged by their number, whole months without one included.
        (series(STAY, (90, 0), (100, 0), (0, 0), (110, 0)), 1, (3,)),
        (series(STAY, (2, 0), (100, 0), (100, 0)), 2, ()),
        (series(STAY, (FEWEST_STAYS - 1, 0), (0, 0)), None, ()),
    ],
)
def test_a_month_is_low_against_what_is_usual_since_it_began(
    one: Series, since: int | None, low: tuple[int, ...]
) -> None:
    assert one.since == (None if since is None else date(2026, since, 1))
    assert one.low == tuple(date(2026, month, 1) for month in low)


@pytest.fixture
def small(held: Warehouse) -> Warehouse:
    """A source whose numbers are small enough to speak of someone."""
    deposit = held.deposit(CARE, date(2026, 4, 1))
    for month in (1, 2):
        held.stays(deposit, date(2026, month, 1), 40, diagnostic=40, mesure=2)
    held.stays(deposit, date(2026, 3, 1), SMALLEST - 1, kind="HAD", diagnostic=7)
    return held


def test_the_report_and_its_numbers_tell_of_no_one(small: Warehouse, tmp_path: Path) -> None:
    """A number below eleven is written nowhere, nor the share that would give it."""
    write(measure(small.loader), tmp_path)
    report = (tmp_path / "completeness.md").read_text(encoding="utf-8")
    few = f"moins de {SMALLEST}"
    assert f"| `HAD` | `sejour` | {few} |" in report
    assert f"| `HAD` | `diagnostic` | {few} | {few} |" in report
    # 5 % of eighty stays is four of them.
    assert f"| `MCO` | `mesure` | 80 | {few} | trop peu pour juger | | |" in report
    assert "| `MCO` | `diagnostic` | 80 | 100 % | 100 % | 01/2026 | aucun |" in report
    with (tmp_path / "completeness.csv").open(encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))
    assert tuple(rows[0]) == COLUMNS
    numbers = {row[name] for row in rows for name in ("sejours", "renseignes")}
    assert numbers == {"", "0", "40"}
    for name in ("completeness.md", "completeness.csv"):
        assert stat.S_IMODE((tmp_path / name).stat().st_mode) == 0o600
    # Made again over the one before, and nothing else is left there.
    write(measure(small.loader), tmp_path)
    assert {path.name for path in tmp_path.iterdir()} == {"completeness.md", "completeness.csv"}


def test_the_report_says_what_never_came(small: Warehouse) -> None:
    absent = [table for table in DURING_A_STAY if table not in ("diagnostic", "mesure")]
    said = render(measure(small.loader))
    assert f"Aucune ligne de : {', '.join(f'`{table}`' for table in absent)}." in said
    assert "Dernière extraction : 01/04/2026." in said


def test_low_months_that_follow_are_said_as_one() -> None:
    full, none = (40, 40), (40, 0)
    one = series("mesure", full, none, none, none, full, none, full, full, full)
    said = render(Completeness({CARE: date(2026, 10, 1)}, {}, (one,)))
    assert "| de 02/2026 à 04/2026, 06/2026 |" in said


def test_an_empty_warehouse_has_a_report(held: Warehouse, tmp_path: Path) -> None:
    write(measure(held.loader), tmp_path)
    assert "Aucun dépôt n'a encore été chargé." in (tmp_path / "completeness.md").read_text()
