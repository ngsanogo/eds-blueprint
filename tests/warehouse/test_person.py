"""The copy someone gets of their data is all the warehouse holds about them, and no more."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

import pytest

from eds.intake.dictionary import PATIENT, STAY, WHO, Reaches, platform_dictionary
from eds.intake.values import Kind
from eds.nominative.correspondence import Pseudonym
from eds.warehouse.person import Copy, Held, Row, about, shown
from tests.databases import Server, ask
from tests.intake.deposits import Deposit
from tests.intake.zones import Zones
from tests.warehouse.vocabulary import add_concept

DICTIONARY = platform_dictionary()


@pytest.fixture
def deposit(tmp_path: Path) -> Deposit:
    return Deposit(tmp_path / "example")


@pytest.fixture
def zones(server: Server, deposit: Deposit) -> Zones:
    made = Zones(server)
    made.load(deposit)
    return made


def read(copy: Copy) -> dict[int, dict[str, list[Row]]]:
    found: dict[int, dict[str, list[Row]]] = defaultdict(lambda: defaultdict(list))
    for row in copy.rows:
        found[row.person][row.table].append(row)
    return found


def given(deposit: Deposit, who: str) -> dict[str, Counter[tuple[str, ...]]]:
    """What the source deposited about a patient, but for what the warehouse never gets."""
    stays = {row["sejour_id"]: row[WHO] for row in deposit.rows(STAY)}
    said = {}
    for table in DICTIONARY.reaching:
        columns = [one for one in shown(table) if one.kind not in (Kind.IDENTIFIER, Kind.RPPS)]
        said[table.id] = Counter(
            tuple(
                row[one.id][:4] if one.reaches is Reaches.YEAR else row[one.id] for one in columns
            )
            for row in deposit.rows(table.id)
            if (row.get(WHO) or stays[row["sejour_id"]]) == who
        )
    return said


def copied(rows: dict[str, list[Row]]) -> dict[str, Counter[tuple[str, ...]]]:
    """The same of a copy, each value as a deposit writes it."""
    said = {}
    for table in DICTIONARY.reaching:
        columns = shown(table)
        said[table.id] = Counter(
            tuple(
                written(value, one.kind)
                for value, one in zip(row.values, columns, strict=True)
                if one.kind not in (Kind.IDENTIFIER, Kind.RPPS)
            )
            for row in rows[table.id]
        )
    return said


def written(value: str | int | None, kind: Kind) -> str:
    if value is None:
        return ""
    if kind is Kind.MOMENT:
        return datetime.fromisoformat(str(value)).isoformat(timespec="minutes")
    return str(value)


def test_a_copy_is_all_that_was_deposited_about_someone_and_of_nobody_else(
    deposit: Deposit, zones: Zones
) -> None:
    everyone = [row[WHO] for row in deposit.rows(PATIENT)]
    pseudonyms = [Pseudonym(str(zones.known(who))) for who in everyone]
    with about(zones.loader, DICTIONARY, pseudonyms) as copy:
        found = read(copy)
        for rank, who in enumerate(everyone):
            assert copied(found[rank]) == given(deposit, who)
            assert copy.people[rank] == Held(
                pseudonyms[rank], {table: len(found[rank][table]) for table in copy.people[0].rows}
            )
    assert {row.source for rows in found.values() for one in rows.values() for row in one} == {
        "dossier-patient"
    }


def test_rows_come_in_the_order_of_their_days(deposit: Deposit, zones: Zones) -> None:
    who = deposit.rows(PATIENT)[0][WHO]
    with about(zones.loader, DICTIONARY, [Pseudonym(str(zones.known(who)))]) as copy:
        rows = read(copy)[0]
    assert list(rows) == [table.id for table in DICTIONARY.reaching if rows[table.id]]
    for table in DICTIONARY.reaching:
        place = [one.id for one in shown(table)].index(table.collected)
        days = [str(row.values[place]) for row in rows[table.id]]
        assert days == sorted(days)


def test_stays_and_prescribers_are_numbered_and_nobody_is_named(
    deposit: Deposit, zones: Zones
) -> None:
    """Of another patient or a professional, a copy says nothing that leads to them."""
    assert not any(column.id == WHO for table in DICTIONARY.reaching for column in shown(table))
    who = deposit.rows(PATIENT)[0][WHO]
    stays = sum(row[WHO] == who for row in deposit.rows(STAY))
    with about(zones.loader, DICTIONARY, [Pseudonym(str(zones.known(who)))]) as copy:
        rows = read(copy)[0]
    assert [row.values[0] for row in rows[STAY]] == list(range(1, stays + 1))
    for table in DICTIONARY.reaching:
        for row in rows[table.id]:
            for value, column in zip(row.values, shown(table), strict=True):
                if column.refers == STAY:
                    assert value is None or value in range(1, stays + 1)
    prescribers = [
        (row["prescripteur_rpps"], row["date_prescription"])
        for row in deposit.rows("prescription")
        if row[WHO] == who and row["prescripteur_rpps"]
    ]
    place = [one.id for one in shown(DICTIONARY.by_id["prescription"])].index("prescripteur_rpps")
    numbers = {row.values[place] for row in rows["prescription"]} - {None}
    assert numbers == set(range(1, len({rpps for rpps, _ in prescribers}) + 1))
    held = ask(
        zones.warehouse,
        "select encode(pseudonym, 'hex') from core.stay "
        "union all select encode(pseudonym, 'hex') from core.professional",
    )
    text = str(rows)
    assert not any(pseudonym in text for (pseudonym,) in held)


def test_codes_come_with_what_the_sites_vocabulary_calls_them(
    deposit: Deposit, zones: Zones
) -> None:
    row = deposit.rows("diagnostic")[0]
    code = row["code_cim10"]
    who = next(one[WHO] for one in deposit.rows(STAY) if one["sejour_id"] == row["sejour_id"])
    pseudonym = Pseudonym(str(zones.known(who)))
    with about(zones.loader, DICTIONARY, [pseudonym]) as copy:
        assert copy.meanings == {}
    as_written = f"{code[:3]}.{code[3:]}" if len(code) > 3 else code
    add_concept(zones.warehouse, "Condition", "CIM10", as_written, name="Une maladie")
    # One nobody here has is of no use to them.
    add_concept(zones.warehouse, "Condition", "CIM10", "Z99.9", name="Une autre")
    with about(zones.loader, DICTIONARY, [pseudonym]) as copy:
        assert copy.meanings == {"CIM10": {code: "Une maladie"}}


def test_someone_the_warehouse_does_not_know_has_an_empty_copy(zones: Zones) -> None:
    nobody = Pseudonym("0" * 32)
    with about(zones.loader, DICTIONARY, [nobody]) as copy:
        assert [(one.pseudonym, sum(one.rows.values())) for one in copy.people] == [(nobody, 0)]
        assert list(copy.rows) == []
    with about(zones.loader, DICTIONARY, []) as copy:
        assert copy.people == ()


def test_a_copy_is_of_one_moment(server: Server, deposit: Deposit, zones: Zones) -> None:
    """What is loaded while it is read is not half in it."""
    who = deposit.rows(PATIENT)[0][WHO]
    pseudonym = Pseudonym(str(zones.known(who)))
    with about(zones.loader, DICTIONARY, [pseudonym]) as copy:
        zones.warehouse.execute("delete from core.administration")
        zones.warehouse.execute("delete from core.mesure")
        rows = read(copy)[0]
    assert {table: len(rows[table]) for table in copy.people[0].rows} == dict(copy.people[0].rows)
