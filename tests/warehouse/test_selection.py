"""Criteria find the people they describe: all of them, and nobody else."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from psycopg import errors

from eds.intake.criteria import KINDS, Criteria, Criterion, Event
from eds.intake.dictionary import PATIENT, STAY, WHO, platform_dictionary
from eds.nominative.correspondence import Pseudonym
from eds.warehouse import selection
from eds.warehouse.loading import withhold
from eds.warehouse.selection import select
from tests.databases import Server, ask
from tests.intake.deposits import Deposit, Rows
from tests.intake.zones import Zones
from tests.warehouse.vocabulary import add_concept

DICTIONARY = platform_dictionary()
MANY = 1000


@pytest.fixture
def deposit(tmp_path: Path) -> Deposit:
    made = Deposit(tmp_path / "example", patients=40)
    # Everyone is alive, until a test says otherwise.
    made.change(PATIENT, lambda rows: edit(rows, date_deces="", source_deces=""))
    made.change(
        STAY, lambda rows: edit([r for r in rows if r["mode_sortie"] == "9"], mode_sortie="8")
    )
    return made


def edit(rows: Rows, **values: str) -> None:
    for row in rows:
        row.update(values)


@pytest.fixture
def zones(server: Server) -> Zones:
    return Zones(server)


def happened(deposit: Deposit, criterion: Criterion) -> set[str]:
    """To whom, as someone would find it by reading the files of the source."""
    stays = {row["sejour_id"]: row[WHO] for row in deposit.rows(STAY)}
    found = set()
    for table in DICTIONARY.reaching:
        for column in table.reaching:
            if column.kind is not KINDS[criterion.event]:
                continue
            for row in deposit.rows(table.id):
                on = row[table.collected][:10]
                if not row[column.id].startswith(criterion.codes):
                    continue
                if criterion.since and on < criterion.since.isoformat():
                    continue
                if criterion.until and on > criterion.until.isoformat():
                    continue
                if criterion.value is not None and not answers(row, criterion):
                    continue
                found.add(row.get(WHO) or stays[row["sejour_id"]])
    return found


def answers(row: dict[str, str], criterion: Criterion) -> bool:
    assert criterion.comparison is not None
    assert criterion.value is not None
    above = criterion.comparison.value == ">="
    beyond = row.get("comparateur", "")
    if beyond and beyond[0] != criterion.comparison.value[0]:
        return False
    value = Decimal(row["valeur"])
    return value >= criterion.value if above else value <= criterion.value


def described(deposit: Deposit, criteria: Criteria) -> set[str]:
    found = {
        row[WHO]
        for row in deposit.rows(PATIENT)
        if criteria.sex in (None, row["sexe"])
        and (criteria.born_from or 0) <= int(row["date_naissance"][:4])
        and int(row["date_naissance"][:4]) <= (criteria.born_until or 9999)
    }
    for one in criteria.having:
        found &= happened(deposit, one)
    for one in criteria.without:
        found -= happened(deposit, one)
    return found


def found(zones: Zones, criteria: Criteria) -> set[str]:
    """The numbers of the patients the warehouse finds."""
    answer = select(zones.loader, DICTIONARY, criteria, MANY)
    assert answer.people == len(answer.pseudonyms) == len(set(answer.pseudonyms))
    by_pseudonym = {}
    for row in ask(
        zones.nominative,
        "select encode(pseudonym, 'hex'), mark, identifier from correspondence.person",
    ):
        by_pseudonym[row[0]] = zones.keys.unseal(row[2], "identifier", row[1])
    return {by_pseudonym[one] for one in answer.pseudonyms}


def common(deposit: Deposit, table: str, column: str, length: int = 9) -> str:
    """The code most of the rows of a table begin with."""
    return Counter(row[column][:length] for row in deposit.rows(table)).most_common(1)[0][0]


def middle(deposit: Deposit, table: str, column: str) -> date:
    days = sorted(row[column][:10] for row in deposit.rows(table))
    return date.fromisoformat(days[len(days) // 2])


def weight(deposit: Deposit) -> str:
    """What half of the people weigh."""
    held = sorted(
        Decimal(row["valeur"]) for row in deposit.rows("mesure") if row["code_loinc"] == "29463-7"
    )
    return str(held[len(held) // 2])


type Made = Callable[[Deposit], dict[str, Any]]


def a_diagnosis(deposit: Deposit, **more: Any) -> dict[str, Any]:
    return {"event": "diagnosis", "codes": [common(deposit, "diagnostic", "code_cim10", 3)], **more}


def an_analysis(deposit: Deposit, table: str = "biologie", **more: Any) -> dict[str, Any]:
    return {"event": "result", "codes": [common(deposit, table, "code_loinc")], **more}


CASES: dict[str, Made] = {
    "the beginning of a code": lambda d: {"having": [a_diagnosis(d)]},
    "a whole code": lambda d: {
        "having": [{"event": "diagnosis", "codes": [common(d, "diagnostic", "code_cim10")]}]
    },
    "any of several codes": lambda d: {
        "having": [
            {
                "event": "diagnosis",
                "codes": sorted({row["code_cim10"][:3] for row in d.rows("diagnostic")})[:3],
            }
        ]
    },
    "an act": lambda d: {"having": [{"event": "act", "codes": [common(d, "acte", "code_ccam")]}]},
    "a drug prescribed or given": lambda d: {
        "having": [
            {
                "event": "drug",
                "codes": [
                    common(d, "prescription", "code_atc", 3),
                    common(d, "administration", "code_atc"),
                ],
            }
        ]
    },
    "a result": lambda d: {"having": [an_analysis(d)]},
    "a measure": lambda d: {
        "having": [
            {"event": "result", "codes": ["29463-7"], "comparison": ">=", "value": weight(d)}
        ]
    },
    "since a day": lambda d: {
        "having": [a_diagnosis(d, since=middle(d, "diagnostic", "date_recueil"))]
    },
    "until a day, its last hour included": lambda d: {
        "having": [an_analysis(d, until=middle(d, "biologie", "date_prelevement"))]
    },
    "two things at once": lambda d: {"having": [a_diagnosis(d), an_analysis(d, "mesure")]},
    "one thing and not another": lambda d: {
        "having": [an_analysis(d, "mesure")],
        "without": [a_diagnosis(d), an_analysis(d)],
    },
    "women": lambda d: {"having": [an_analysis(d, "mesure")], "sex": "f"},
    "men": lambda d: {"having": [an_analysis(d, "mesure")], "sex": "h"},
    "years of birth": lambda d: {
        "having": [an_analysis(d, "mesure")],
        "born_from": 1940,
        "born_until": 1975,
    },
}


@pytest.mark.parametrize("case", CASES)
def test_the_people_found_are_those_the_source_describes(
    deposit: Deposit, zones: Zones, case: str
) -> None:
    criteria = Criteria.model_validate(CASES[case](deposit))
    expected = described(deposit, criteria)
    # The example has some who meet it, and some who do not.
    assert 0 < len(expected) < len(deposit.rows(PATIENT)), case
    zones.load(deposit)
    assert found(zones, criteria) == expected


def test_a_result_is_compared_as_the_laboratory_gave_it(deposit: Deposit, zones: Zones) -> None:
    """`< 5` is at most 7, is not known to be at most 3, and is never at least anything."""
    code = common(deposit, "biologie", "code_loinc")
    low, high, exact = [row[WHO] for row in deposit.rows(PATIENT)][:3]
    sample = next(row for row in deposit.rows("biologie") if row["code_loinc"] == code)

    def one(who: str, comparator: str, value: str) -> dict[str, str]:
        return sample | {WHO: who, "sejour_id": "", "comparateur": comparator, "valeur": value}

    def change(rows: Rows) -> None:
        rows[:] = [row for row in rows if row["code_loinc"] != code]
        rows += [one(low, "<", "5"), one(high, ">=", "5"), one(exact, "", "5")]

    deposit.change("biologie", change)
    zones.load(deposit)
    for comparison, value, expected in (
        ("<=", 7, {low, exact}),
        ("<=", 5, {low, exact}),
        ("<=", 3, set()),
        (">=", 3, {high, exact}),
        (">=", 5, {high, exact}),
        (">=", 7, set()),
    ):
        criterion = {"event": "result", "codes": [code], "comparison": comparison, "value": value}
        criteria = Criteria.model_validate({"having": [criterion]})
        assert found(zones, criteria) == expected, (comparison, value)
        assert described(deposit, criteria) == expected


def everyone(deposit: Deposit) -> Criteria:
    """Criteria that all the patients who were measured meet."""
    codes = sorted({row["code_loinc"] for row in deposit.rows("mesure")})
    return Criteria.model_validate({"having": [{"event": "result", "codes": codes}]})


def test_nobody_who_died_is_found(deposit: Deposit, zones: Zones) -> None:
    """Whether a source gave the day, or only said how their last stay ended."""
    criteria = everyone(deposit)
    here, elsewhere, *alive = sorted(described(deposit, criteria))
    deposit.change(
        PATIENT,
        lambda rows: edit(
            [row for row in rows if row[WHO] == elsewhere],
            date_deces="2026-11-01",
            source_deces="insee",
        ),
    )
    deposit.change(
        STAY, lambda rows: edit([row for row in rows if row[WHO] == here][:1], mode_sortie="9")
    )
    zones.load(deposit)
    assert found(zones, criteria) == set(alive)


def test_whoever_has_the_use_of_their_data_restricted_is_not_found(
    deposit: Deposit, zones: Zones
) -> None:
    criteria = everyone(deposit)
    zones.load(deposit)
    first, *others = sorted(described(deposit, criteria))
    pseudonym = zones.known(first)
    assert pseudonym is not None
    withhold([Pseudonym(pseudonym)], [], zones.loader)
    assert found(zones, criteria) == set(others)


def test_more_people_than_asked_for_are_counted_and_not_named(
    deposit: Deposit, zones: Zones
) -> None:
    criteria = everyone(deposit)
    zones.load(deposit)
    people = len(described(deposit, criteria))
    assert select(zones.loader, DICTIONARY, criteria, people - 1)[:2] == (people, ())
    assert len(select(zones.loader, DICTIONARY, criteria, people).pseudonyms) == people


def test_codes_are_named_and_those_nobody_bears_are_missing(deposit: Deposit, zones: Zones) -> None:
    whole = next(row["code_cim10"] for row in deposit.rows("diagnostic") if row["code_cim10"][3:])
    drug = common(deposit, "administration", "code_atc")
    zones.load(deposit)
    absent = next(
        code
        for code in ("Q86", "Q87")
        if not any(row["code_cim10"].startswith(code) for row in deposit.rows("diagnostic"))
    )
    add_concept(zones.warehouse, "Condition", "CIM10", f"{whole[:3]}.{whole[3:]}", name="A disease")
    add_concept(zones.warehouse, "Condition", "CIM10", absent, name="A disease nobody has")
    criteria = Criteria.model_validate(
        {
            "having": [{"event": "diagnosis", "codes": [whole, whole[:3], absent]}],
            "without": [{"event": "drug", "codes": [drug]}],
        }
    )
    codes = select(zones.loader, DICTIONARY, criteria, MANY).codes
    assert codes[Event.DIAGNOSIS][whole] == "A disease"
    assert whole[:3] in codes[Event.DIAGNOSIS]
    assert absent not in codes[Event.DIAGNOSIS]
    assert list(codes[Event.DRUG]) == [drug]


def test_a_search_that_lasts_is_stopped(
    deposit: Deposit, zones: Zones, monkeypatch: pytest.MonkeyPatch
) -> None:
    zones.load(deposit)
    criteria = everyone(deposit)
    assert select(zones.loader, DICTIONARY, criteria, MANY).people
    # What comes after has the time it takes.
    assert ask(zones.loader, "show transaction_timeout") == [("0",)]
    monkeypatch.setattr(selection, "LONGEST", "300ms")
    # Without that bound, this test fails instead of waiting too.
    zones.loader.execute("set lock_timeout = '10s'")
    with zones.warehouse.transaction():
        # Nobody reads the patients until this one is done: a search would wait for ever.
        zones.warehouse.execute("lock table omop.person in access exclusive mode")
        with pytest.raises(errors.TransactionTimeout):
            select(zones.loader, DICTIONARY, criteria, MANY)
    assert zones.loader.closed


def test_a_search_reads_one_moment(
    deposit: Deposit, zones: Zones, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What is loaded while it runs is all there, or not at all."""
    criteria = everyone(deposit)
    zones.load(deposit)
    expected = len(described(deposit, criteria))
    read = selection._borne

    def then_emptied(*given: Any) -> Any:
        borne = read(*given)
        zones.warehouse.execute("delete from core.mesure")
        return borne

    monkeypatch.setattr(selection, "_borne", then_emptied)
    assert select(zones.loader, DICTIONARY, criteria, MANY).people == expected
    assert select(zones.loader, DICTIONARY, criteria, MANY).people == 0


def test_a_code_that_only_restricted_people_bear_is_not_said_to_be_there(
    deposit: Deposit, zones: Zones
) -> None:
    stays = {row["sejour_id"]: row[WHO] for row in deposit.rows(STAY)}
    deposit.change("diagnostic", lambda rows: edit(rows[:1], code_cim10="Q870"))
    bears = deposit.rows("diagnostic")[0]
    zones.load(deposit)
    criteria = Criteria.model_validate({"having": [{"event": "diagnosis", "codes": ["Q87"]}]})
    assert select(zones.loader, DICTIONARY, criteria, MANY)[::2] == (
        1,
        {Event.DIAGNOSIS: {"Q87": ""}},
    )
    pseudonym = zones.known(stays[bears["sejour_id"]])
    assert pseudonym is not None
    withhold([Pseudonym(pseudonym)], [], zones.loader)
    assert select(zones.loader, DICTIONARY, criteria, MANY) == (0, (), {Event.DIAGNOSIS: {}})


def test_a_day_is_a_whole_day(deposit: Deposit, zones: Zones) -> None:
    """What happened at 23:59 happened that day, and so did what is only known by its day."""
    code = common(deposit, "biologie", "code_loinc")
    who = deposit.rows(PATIENT)[0][WHO]
    on = date(2026, 3, 5)

    def sampled(rows: Rows) -> None:
        sample = next(row for row in rows if row["code_loinc"] == code)
        rows[:] = [row for row in rows if row["code_loinc"] != code]
        rows.append(sample | {WHO: who, "sejour_id": "", "date_prelevement": f"{on}T23:59"})

    deposit.change("biologie", sampled)
    diagnosed = deposit.rows("diagnostic")[0]
    deposit.change(
        "diagnostic", lambda rows: edit(rows[:1], code_cim10="Q870", date_recueil=f"{on}")
    )
    (stayed,) = [
        row[WHO] for row in deposit.rows(STAY) if row["sejour_id"] == diagnosed["sejour_id"]
    ]
    zones.load(deposit)
    before, after = on - timedelta(days=1), on + timedelta(days=1)
    for event, one, whom in (("result", code, who), ("diagnosis", "Q870", stayed)):
        for since, until, expected in (
            (on, on, {whom}),
            (None, before, set()),
            (after, None, set()),
        ):
            criterion = {"event": event, "codes": [one], "since": since, "until": until}
            assert found(zones, Criteria.model_validate({"having": [criterion]})) == expected
