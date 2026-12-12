"""What a code means in the vocabulary of the site, which the product does not know."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from psycopg import Connection

from eds.warehouse.loading import load
from eds.warehouse.omop import rebuild
from tests.databases import ask
from tests.intake.deposits import Deposit
from tests.warehouse.conftest import Open, Pseudonymise
from tests.warehouse.vocabulary import add_concept, concept_named, maps_to, site_says

LOADS = "eds_loading"


def diagnoses(connection: Connection, code: str) -> list[tuple[Any, ...]]:
    return connection.execute(
        "select 'condition', condition_concept_id, condition_source_concept_id "
        "from omop.condition_occurrence where condition_source_value = %(code)s "
        "union all select 'observation', observation_concept_id, observation_source_concept_id "
        "from omop.observation where observation_source_value = %(code)s order by 1, 2",
        {"code": code},
    ).fetchall()


def one_diagnosis(deposit: Deposit, code: str) -> None:
    deposit.change("diagnostic", lambda rows: rows.__delitem__(slice(1, None)))
    deposit.change("diagnostic", lambda rows: rows[0].update(code_cim10=code))


def test_a_code_the_vocabulary_lacks_is_kept_and_means_nothing(
    deposit: Deposit, pseudonymised: Pseudonymise, warehouse: Open
) -> None:
    one_diagnosis(deposit, "E112")
    load(pseudonymised(deposit), warehouse(LOADS))
    assert diagnoses(warehouse(None), "E112") == [("condition", 0, 0)]


def test_a_code_gives_a_row_for_each_thing_it_means(
    deposit: Deposit, pseudonymised: Pseudonymise, warehouse: Open
) -> None:
    owner, loader = warehouse(None), warehouse(LOADS)
    one_diagnosis(deposit, "E112")
    # OMOP writes it with a point. France's own code comes before the world's.
    french = add_concept(owner, "Condition", "CIM10", "E11.2", standard=False)
    world = add_concept(owner, "Condition", "ICD10", "E11.2", standard=False)
    maps_to(owner, world, add_concept(owner, "Condition", "SNOMED", "world"))
    diabetes = add_concept(owner, "Condition", "SNOMED", "a")
    kidney = add_concept(owner, "Condition", "SNOMED", "b")
    history = add_concept(owner, "Observation", "SNOMED", "c")
    # What does not count: a withdrawn link, a withdrawn concept, one that is
    # no standard, one whose domain is no diagnosis's.
    maps_to(owner, french, add_concept(owner, "Condition", "SNOMED", "d"), invalid="D")
    maps_to(owner, french, add_concept(owner, "Condition", "SNOMED", "e", invalid="U"))
    maps_to(owner, french, add_concept(owner, "Condition", "SNOMED", "f", standard=False))
    maps_to(owner, french, add_concept(owner, "Device", "SNOMED", "g"))
    for standard in (diabetes, kidney, history):
        maps_to(owner, french, standard)
    load(pseudonymised(deposit), loader)
    assert diagnoses(owner, "E112") == [
        ("condition", diabetes, french),
        ("condition", kidney, french),
        ("observation", history, french),
    ]
    # The rows of one diagnosis have one origin, and each its number.
    numbers = owner.execute(
        "select condition_occurrence_id from omop.condition_occurrence union all "
        "select observation_id from omop.observation"
    ).fetchall()
    assert len({number for (number,) in numbers}) == 3
    assert len({number // 100 for (number,) in numbers}) == 1


def test_a_diagnosis_that_is_only_a_circumstance_is_no_condition(
    deposit: Deposit, pseudonymised: Pseudonymise, warehouse: Open
) -> None:
    owner = warehouse(None)
    one_diagnosis(deposit, "Z511")
    source = add_concept(owner, "Observation", "ICD10", "Z51.1", standard=False)
    chemotherapy = add_concept(owner, "Observation", "SNOMED", "a")
    maps_to(owner, source, chemotherapy)
    load(pseudonymised(deposit), warehouse(LOADS))
    assert diagnoses(owner, "Z511") == [("observation", chemotherapy, source)]


def test_a_meaning_that_has_no_table_to_go_to_does_not_lose_the_diagnosis(
    deposit: Deposit, pseudonymised: Pseudonymise, warehouse: Open
) -> None:
    owner = warehouse(None)
    one_diagnosis(deposit, "Z950")
    source = add_concept(owner, "Device", "CIM10", "Z95.0", standard=False)
    maps_to(owner, source, add_concept(owner, "Device", "SNOMED", "a"))
    load(pseudonymised(deposit), warehouse(LOADS))
    assert diagnoses(owner, "Z950") == [("condition", 0, source)]


def test_an_extension_the_vocabulary_lacks_is_set_aside(
    deposit: Deposit, pseudonymised: Pseudonymise, warehouse: Open
) -> None:
    owner = warehouse(None)
    one_diagnosis(deposit, "M6289+0")
    source = add_concept(owner, "Condition", "CIM10", "M62.89", standard=False)
    load(pseudonymised(deposit), warehouse(LOADS))
    assert diagnoses(owner, "M6289+0") == [("condition", 0, source)]


def test_the_site_has_the_last_word(
    deposit: Deposit, pseudonymised: Pseudonymise, warehouse: Open
) -> None:
    owner = warehouse(None)
    deposit.change("acte", lambda rows: [row.update(code_ccam="HHFA001") for row in rows])
    deposit.change("administration", lambda rows: [row.update(voie="orale") for row in rows])
    # OMOP holds the French acts and maps none of them.
    source = add_concept(owner, "Procedure", "CCAM", "HHFA001", standard=False)
    theirs = add_concept(owner, "Procedure", "SNOMED", "a")
    maps_to(owner, source, add_concept(owner, "Procedure", "SNOMED", "b"))
    site_says(owner, "CCAM", "HHFA001", theirs)
    site_says(owner, "eds:voie", "orale", concept_named(owner, "Oral"))
    site_says(owner, "eds:type-sejour", "consultation", concept_named(owner, "Inpatient Visit"))
    load(pseudonymised(deposit), warehouse(LOADS))
    acts = owner.execute(
        "select distinct procedure_concept_id, procedure_source_concept_id "
        "from omop.procedure_occurrence"
    ).fetchall()
    assert acts == [(theirs, source)]
    routes = owner.execute(
        "select distinct route_concept_id from omop.drug_exposure where route_source_value='orale'"
    ).fetchall()
    assert (concept_named(owner, "Oral"),) in routes
    assert concept_named(owner, "Outpatient Visit") not in {
        row[0] for row in owner.execute("select visit_concept_id from omop.visit_occurrence")
    }


def test_a_value_the_site_gives_two_meanings_has_the_first(
    deposit: Deposit, pseudonymised: Pseudonymise, warehouse: Open
) -> None:
    owner = warehouse(None)
    one_diagnosis(deposit, "E112")
    deposit.change("diagnostic", lambda rows: rows[0].update(type_diagnostic="DP"))
    first = add_concept(owner, "Condition Status", "Condition Status", "a")
    second = add_concept(owner, "Condition Status", "Condition Status", "b")
    for concept in (second, first):
        site_says(owner, "eds:type-diagnostic", "DP", concept)
    load(pseudonymised(deposit), warehouse(LOADS))
    held = owner.execute(
        "select condition_status_concept_id, condition_status_source_value "
        "from omop.condition_occurrence"
    ).fetchall()
    assert held == [(first, "DP")]


def test_a_new_vocabulary_is_applied_without_the_sources(
    deposit: Deposit, pseudonymised: Pseudonymise, warehouse: Open
) -> None:
    owner, loader = warehouse(None), warehouse(LOADS)
    one_diagnosis(deposit, "E112")
    load(pseudonymised(deposit), loader)
    assert diagnoses(owner, "E112") == [("condition", 0, 0)]
    for file in deposit.folder.iterdir():
        file.unlink()
    source = add_concept(owner, "Condition", "CIM10", "E11.2", standard=False)
    standard = add_concept(owner, "Condition", "SNOMED", "a")
    maps_to(owner, source, standard)
    rebuild(loader)
    assert diagnoses(owner, "E112") == [("condition", standard, source)]


def test_every_kind_of_record_says_how_it_was_recorded(
    deposit: Deposit, pseudonymised: Pseudonymise, warehouse: Open
) -> None:
    owner = warehouse(None)
    load(pseudonymised(deposit), warehouse(LOADS))
    for table, column in (
        ("visit_occurrence", "visit_type_concept_id"),
        ("visit_detail", "visit_detail_type_concept_id"),
        ("condition_occurrence", "condition_type_concept_id"),
        ("procedure_occurrence", "procedure_type_concept_id"),
        ("measurement", "measurement_type_concept_id"),
        ("drug_exposure", "drug_type_concept_id"),
        ("observation_period", "period_type_concept_id"),
        ("death", "death_type_concept_id"),
    ):
        rows = ask(
            owner, "select distinct {column} from {table}", column=column, table=f"omop.{table}"
        )
        assert rows, table
        assert (0,) not in rows, table


def test_the_product_writes_no_concept_number() -> None:
    folder = Path(__file__).parents[2] / "src/eds/warehouse/transforms"
    files = sorted(folder.glob("*.sql"))
    assert len(files) == 6
    for file in files:
        text = "\n".join(
            line.partition("--")[0] for line in file.read_text(encoding="utf-8").splitlines()
        )
        numbers = {word for word in text.replace("(", " ").split() if word.strip(",;)").isdigit()}
        assert {word.strip(",;)") for word in numbers} <= {"0", "1", "2", "3", "4", "100"}, file
