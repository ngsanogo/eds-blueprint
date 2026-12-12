"""What a deposit becomes in the warehouse, and what never gets there."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from psycopg import Connection, errors
from psycopg.sql import SQL, Identifier

from eds.intake.deposit import RefusedDepositError
from eds.intake.dictionary import PATIENT, STAY, Reaches, platform_dictionary
from eds.intake.values import Kind
from eds.warehouse import loading, omop
from eds.warehouse.loading import LoadRefusedError, load
from eds.warehouse.omop import rebuild
from tests.databases import ask
from tests.intake.deposits import EXTRACTED, Deposit, Rows
from tests.warehouse.conftest import Open, Pseudonymise
from tests.warehouse.vocabulary import concept_named

LOADS, READS = "eds_loading", "eds_reading"
EVENTS = {
    "visit_detail": ("passage",),
    "condition_occurrence": ("diagnostic",),
    "procedure_occurrence": ("acte",),
    "measurement": ("biologie", "mesure"),
    "drug_exposure": ("prescription", "administration"),
}


def count(connection: Connection, table: str) -> int:
    return int(ask(connection, "select count(*) from {table}", table=table)[0][0])


def tables_of(connection: Connection) -> list[str]:
    rows = connection.execute(
        "select schemaname || '.' || tablename from pg_tables "
        "where schemaname in ('core', 'omop', 'public') order by 1"
    ).fetchall()
    return [str(row[0]) for row in rows]


def everything(connection: Connection) -> str:
    """All the warehouse holds, as text."""
    return "\n".join(
        str(row[0])
        for table in tables_of(connection)
        for row in ask(
            connection, "select row_to_json(held)::text from {table} as held", table=table
        )
    )


def said(connection: Connection) -> dict[str, Any]:
    """What the OMOP tables say, whatever the numbers of their events."""
    found: dict[str, Any] = {}
    for table in ("person", "death", "visit_occurrence", "observation_period", *EVENTS):
        rows = ask(
            connection,
            "select to_jsonb(held) - %s - 'preceding_visit_detail_id' from {table} as held",
            f"{table}_id",
            table=f"omop.{table}",
        )
        found[table] = sorted(str(row[0]) for row in rows)
    return found


def later(deposit: Deposit, name: str, days: int = 30) -> None:
    """The next deposit of the same source."""
    at = (EXTRACTED + timedelta(days=days)).isoformat()
    deposit.manifest(lambda manifest: manifest.update(deposit=name, extracted_at=at))


def test_only_an_accepted_and_pseudonymised_deposit_is_loaded(
    deposit: Deposit, pseudonymised: Pseudonymise, warehouse: Open
) -> None:
    loader, owner = warehouse(LOADS), warehouse(None)
    # As the check leaves it, with its identifiers, whatever it says of it.
    raws: list[Any] = [deposit.check(), deposit.check().report, {"patient": []}, None]
    for raw in raws:
        with pytest.raises(TypeError, match="only a pseudonymised deposit is loaded"):
            load(raw, loader)
    deposit.change(STAY, lambda rows: rows[0].update(date_debut="hier"))
    with pytest.raises(RefusedDepositError):
        load(pseudonymised(deposit), loader)
    assert count(owner, "core.deposit") == count(owner, "core.person") == 0


@pytest.mark.parametrize("table", ["person", "stay", "professional"])
def test_the_database_itself_takes_no_identifier(warehouse: Open, table: str) -> None:
    loader = warehouse(LOADS)
    for identifier in ("IPP0000001", "990000000000", "x" * 32):
        with pytest.raises(errors.CheckViolation):
            ask(
                loader,
                "insert into {table} (pseudonym) values (%s) returning 1",
                identifier.encode(),
                table=f"core.{table}",
            )
    with pytest.raises(errors.CheckViolation):
        loader.execute(
            "insert into omop.person (person_id, gender_concept_id, year_of_birth, "
            "race_concept_id, ethnicity_concept_id, person_source_value) "
            "values (1, 0, 1980, 0, 0, 'IPP0000001')"
        )


def test_nothing_that_names_someone_is_in_the_warehouse(
    deposit: Deposit, pseudonymised: Pseudonymise, warehouse: Open
) -> None:
    naming = {
        row[column.id]
        for table in deposit.dictionary.tables
        for column in table.fields
        if column.reaches is not Reaches.AS_IS
        for row in deposit.rows(table.id)
    } - {""}
    load(pseudonymised(deposit), warehouse(LOADS))
    held = everything(warehouse(None))
    # The search finds what is there: the sex, the codes, the year of birth.
    assert deposit.rows("diagnostic")[0]["code_cim10"] in held
    assert deposit.rows(PATIENT)[0]["date_naissance"][:4] in held
    words = set(re.findall(r"[\w.-]+", held))
    assert naming & words == set()
    assert [value for value in naming if len(value) > 4 and value in held] == []


def test_what_could_name_someone_stays_empty(warehouse: Open) -> None:
    owner = warehouse(None)
    rows = owner.execute(
        "select conrelid::regclass::text, pg_get_constraintdef(oid) from pg_constraint "
        "where conname = 'left_empty'"
    ).fetchall()
    closed = {
        (table, column)
        for table, rule in rows
        for column in re.findall(r"[a-z_0-9]+", rule.partition("num_nonnulls")[2])
        if not column.isdigit()
    }
    for expected in (
        ("omop.person", "birth_datetime"),
        ("omop.person", "month_of_birth"),
        ("omop.person", "day_of_birth"),
        ("omop.provider", "provider_name"),
        ("omop.provider", "npi"),
        ("omop.location", "address_1"),
        ("omop.location", "latitude"),
        ("omop.drug_exposure", "sig"),
        ("omop.observation", "value_as_string"),
    ):
        assert expected in closed
    # Even their owner puts nothing there.
    for statement in (
        "insert into omop.provider (provider_id, provider_source_value, provider_name) "
        "values (1, repeat('0', 32), 'Exemple')",
        "insert into omop.location (latitude) values (48.85)",
        "insert into omop.person (person_id, gender_concept_id, year_of_birth, race_concept_id, "
        "ethnicity_concept_id, person_source_value, day_of_birth) "
        "values (1, 0, 1980, 0, 0, repeat('0', 32), 12)",
        "insert into omop.note_nlp (note_nlp_id, note_id, lexical_variant, nlp_date) "
        "values (1, 1, 'texte', now())",
    ):
        with pytest.raises(errors.CheckViolation, match="left_empty"):
            owner.execute(statement.encode())


def test_every_table_of_the_model_is_there(warehouse: Open) -> None:
    rows = (
        warehouse(READS)
        .execute(
            "select table_name, count(*) from information_schema.columns "
            "where table_schema = 'omop' group by 1"
        )
        .fetchall()
    )
    # Each table of OMOP 5.4, and how many fields it has.
    assert {str(name): int(fields) for name, fields in rows} == {
        "person": 18,
        "observation_period": 5,
        "visit_occurrence": 17,
        "visit_detail": 19,
        "condition_occurrence": 16,
        "drug_exposure": 23,
        "procedure_occurrence": 16,
        "device_exposure": 19,
        "measurement": 23,
        "observation": 21,
        "death": 7,
        "note": 16,
        "note_nlp": 14,
        "specimen": 15,
        "fact_relationship": 5,
        "location": 12,
        "care_site": 6,
        "provider": 13,
        "payer_plan_period": 17,
        "cost": 22,
        "drug_era": 7,
        "dose_era": 7,
        "condition_era": 6,
        "episode": 13,
        "episode_event": 3,
        "metadata": 9,
        "cdm_source": 11,
        "concept": 10,
        "vocabulary": 5,
        "domain": 3,
        "concept_class": 3,
        "concept_relationship": 6,
        "relationship": 6,
        "concept_synonym": 3,
        "concept_ancestor": 4,
        "source_to_concept_map": 9,
        "drug_strength": 12,
        "cohort": 4,
        "cohort_definition": 7,
    }


def test_what_is_kept_bears_the_dictionarys_names(warehouse: Open) -> None:
    owner = warehouse(None)
    for table in platform_dictionary().reaching:
        rows = owner.execute(
            "select column_name from information_schema.columns "
            "where table_schema = 'core' and table_name = %s",
            [table.id],
        ).fetchall()
        # The patient of a stay is written beside it.
        kept = {"row_id", "deposit_id", "patient_id"} | {column.id for column in table.reaching}
        assert {row[0] for row in rows} == kept, table.id


def test_every_row_is_loaded_and_leads_back_to_its_deposit(
    deposit: Deposit, pseudonymised: Pseudonymise, warehouse: Open
) -> None:
    owner = warehouse(None)
    loaded = load(pseudonymised(deposit), warehouse(LOADS))
    came = {table.id: len(deposit.rows(table.id)) for table in deposit.dictionary.reaching}
    assert (loaded.source, loaded.deposit) == ("dossier-patient", deposit.folder.name)
    assert loaded.rows == came
    assert loaded.people == came[PATIENT]
    assert count(owner, "omop.person") == came[PATIENT]
    assert count(owner, "omop.visit_occurrence") == came[STAY]
    for event, origins in EVENTS.items():
        assert count(owner, f"omop.{event}") == sum(came[origin] for origin in origins), event
        traced = [
            ask(
                owner,
                "select count(*) from {event} as event join {origin} as origin "
                "on origin.row_id = {number} / 100 and origin.patient_id = event.person_id "
                "join core.deposit using (deposit_id) where name = %s",
                deposit.folder.name,
                event=f"omop.{event}",
                origin=f"core.{origin}",
                number=f"{event}_id",
            )[0][0]
            for origin in origins
        ]
        assert traced == [came[origin] for origin in origins], event


def test_omop_says_what_the_deposit_said(
    deposit: Deposit, pseudonymised: Pseudonymise, warehouse: Open
) -> None:
    owner = warehouse(None)
    load(pseudonymised(deposit), warehouse(LOADS))
    male, female = concept_named(owner, "MALE"), concept_named(owner, "FEMALE")
    people = owner.execute(
        "select year_of_birth, gender_concept_id, gender_source_value, location_source_value "
        "from omop.person left join omop.location using (location_id)"
    ).fetchall()
    assert sorted(map(str, people)) == sorted(
        str(
            (
                int(row["date_naissance"][:4]),
                {"h": male, "f": female}.get(row["sexe"], 0),
                row["sexe"],
                row["code_geographique"] or None,
            )
        )
        for row in deposit.rows(PATIENT)
    )
    results = owner.execute(
        "select measurement_source_value, measurement_datetime, value_as_number, "
        "unit_source_value, range_low, range_high, value_source_value from omop.measurement"
    ).fetchall()
    number = platform_dictionary().by_id["biologie"].by_id["valeur"]
    assert number.kind is Kind.NUMBER
    assert sorted((row[0], row[1], float(row[2]), row[3]) for row in results) == sorted(
        (
            row["code_loinc"],
            datetime.fromisoformat(row.get("date_prelevement") or row["date_mesure"]),
            float(row["valeur"]),
            row["unite"],
        )
        for table in ("biologie", "mesure")
        for row in deposit.rows(table)
    )
    weight = concept_named(owner, "Body weight")
    weighed = owner.execute(
        "select distinct measurement_source_value, unit_concept_id from omop.measurement "
        "where measurement_concept_id = %s",
        [weight],
    ).fetchall()
    assert weighed == [("29463-7", concept_named(owner, "kilogram"))]
    died = [row["date_deces"] for row in deposit.rows(PATIENT) if row["date_deces"]]
    assert died
    deaths = owner.execute("select death_date from omop.death").fetchall()
    assert sorted(row[0].isoformat() for row in deaths) == sorted(died)
    prescribers = {row["prescripteur_rpps"] for row in deposit.rows("prescription")} - {""}
    assert count(owner, "omop.provider") == len(prescribers)


def test_a_result_beyond_what_is_measured_keeps_its_sign(
    deposit: Deposit, pseudonymised: Pseudonymise, warehouse: Open
) -> None:
    owner = warehouse(None)
    deposit.change("biologie", lambda rows: [row.update(comparateur="") for row in rows])
    deposit.change("biologie", lambda rows: rows[0].update(comparateur="<", valeur="5"))
    load(pseudonymised(deposit), warehouse(LOADS))
    held = owner.execute(
        "select value_as_number, value_source_value, operator_concept_id from omop.measurement "
        "where operator_concept_id is not null"
    ).fetchall()
    assert held == [(5, "<5", concept_named(owner, "<"))]


def test_a_stay_that_goes_on_ends_for_now_on_the_day_of_the_extraction(
    deposit: Deposit, pseudonymised: Pseudonymise, warehouse: Open
) -> None:
    def goes_on(rows: Rows) -> None:
        rows[0].update(
            type_sejour="hospitalisation",
            date_fin="",
            mode_sortie="",
            date_debut="2026-11-20T10:00",
        )
        rows[1].update(type_sejour="consultation", date_fin="", date_debut="2026-11-20T10:00")

    deposit.change(STAY, goes_on)
    for table in ("passage", "diagnostic", "acte"):
        deposit.change(table, lambda rows: rows.clear())
    load(pseudonymised(deposit), warehouse(LOADS))
    held = (
        warehouse(None)
        .execute(
            "select visit_end_date, visit_end_datetime from omop.visit_occurrence "
            "where visit_start_datetime = '2026-11-20 10:00' order by 1"
        )
        .fetchall()
    )
    assert held == [(date(2026, 11, 20), None), (EXTRACTED.astimezone(UTC).date(), None)]


def test_numbers_do_not_follow_the_order_of_the_file(
    deposit: Deposit, pseudonymised: Pseudonymise, warehouse: Open
) -> None:
    load(pseudonymised(deposit), warehouse(LOADS))
    owner = warehouse(None)
    for table, number in (
        ("person", "person_id"),
        ("stay", "stay_id"),
        ("professional", "professional_id"),
    ):
        rows = ask(
            owner,
            "select pseudonym from {table} order by {number}",
            table=f"core.{table}",
            number=number,
        )
        pseudonyms = [bytes(row[0]) for row in rows]
        assert len(pseudonyms) > 3
        assert pseudonyms == sorted(pseudonyms)
    for table in (PATIENT, "sejour", "diagnostic", "biologie", "administration"):
        rows = ask(owner, "select patient_id from {table} order by row_id", table=f"core.{table}")
        people = [row[0] for row in rows]
        assert people == sorted(people), table


def test_the_same_deposit_loaded_again_changes_nothing(
    deposit: Deposit, pseudonymised: Pseudonymise, warehouse: Open
) -> None:
    loader, owner = warehouse(LOADS), warehouse(None)
    load(pseudonymised(deposit), loader)
    before = said(owner)
    assert sum(map(len, before.values())) > 100
    load(pseudonymised(deposit), loader)
    assert said(owner) == before
    assert count(owner, "core.deposit") == 1


def test_a_source_replaces_what_it_said_of_its_patients_and_of_no_other(
    deposit: Deposit, pseudonymised: Pseudonymise, warehouse: Open
) -> None:
    loader, owner = warehouse(LOADS), warehouse(None)
    load(pseudonymised(deposit), loader)
    gone = deposit.rows(PATIENT)[0]["patient_id"]
    stays = {row["sejour_id"] for row in deposit.rows(STAY) if row["patient_id"] == gone}
    corrected = next(row for row in deposit.rows("mesure") if row["patient_id"] != gone)
    weights = count(owner, "omop.measurement")

    def without(rows: Rows) -> None:
        rows[:] = [
            row
            for row in rows
            if row.get("patient_id") != gone and row.get("sejour_id") not in stays
        ]

    def correct(rows: Rows) -> None:
        rows[0].update(valeur="61.5")
        assert rows[0]["patient_id"] == corrected["patient_id"]

    later(deposit, "20261230-1")
    for table in deposit.dictionary.tables:
        deposit.change(table.id, without)
    deposit.change("mesure", correct)
    loaded = load(pseudonymised(deposit), loader)
    assert loaded.people == len(deposit.rows(PATIENT))
    # Whoever the second deposit does not speak of is still there, whole.
    assert count(owner, "omop.person") == loaded.people + 1
    assert count(owner, "omop.measurement") == weights
    held = owner.execute(
        "select count(*) from omop.measurement where value_as_number = 61.5"
    ).fetchone()
    assert held == (1,)


def test_two_sources_of_one_numbering_meet_in_the_warehouse(
    deposit: Deposit, pseudonymised: Pseudonymise, warehouse: Open
) -> None:
    loader, owner = warehouse(LOADS), warehouse(None)
    load(pseudonymised(deposit), loader)
    before = {table: count(owner, f"omop.{table}") for table in ("person", *EVENTS)}
    deposit.source.update(id="laboratoire", tables=[PATIENT, STAY, "biologie"])
    for table in deposit.dictionary.tables:
        if table.id not in (PATIENT, STAY, "biologie"):
            deposit.file(table.id).unlink()
            deposit.manifest(lambda said, gone=table.id: said["tables"].pop(gone))  # type: ignore[misc]
    deposit.manifest(lambda said: said.update(source="laboratoire"))
    load(pseudonymised(deposit), loader)
    after = {table: count(owner, f"omop.{table}") for table in ("person", *EVENTS)}
    # The same people and the same stays; the laboratory's results beside the record's.
    results = len(deposit.rows("biologie"))
    assert after == before | {"measurement": before["measurement"] + results}
    assert count(owner, "omop.visit_occurrence") == len(deposit.rows(STAY))


def test_deposits_of_a_source_are_loaded_in_their_order(
    deposit: Deposit, pseudonymised: Pseudonymise, warehouse: Open
) -> None:
    loader, owner = warehouse(LOADS), warehouse(None)
    older = pseudonymised(deposit)
    later(deposit, "20261230-1")
    load(pseudonymised(deposit), loader)
    before = said(owner)
    with pytest.raises(LoadRefusedError, match="`20261230-1` of `dossier-patient` is later"):
        load(older, loader)
    # A name is used once.
    later(deposit, "20261230-1", days=60)
    with pytest.raises(LoadRefusedError, match="another deposit of `dossier-patient` is"):
        load(pseudonymised(deposit), loader)
    assert said(owner) == before


def test_a_stay_given_to_another_patient_takes_its_rows_along(
    deposit: Deposit, pseudonymised: Pseudonymise, warehouse: Open
) -> None:
    loader, owner = warehouse(LOADS), warehouse(None)
    load(pseudonymised(deposit), loader)
    # What another system says of the same stays, and will not say again.
    deposit.source.update(id="autre-systeme")
    deposit.manifest(lambda said: said.update(source="autre-systeme"))
    load(pseudonymised(deposit), loader)
    stay = deposit.rows("diagnostic")[0]["sejour_id"]
    was = next(row["patient_id"] for row in deposit.rows(STAY) if row["sejour_id"] == stay)
    now = next(row["patient_id"] for row in deposit.rows(PATIENT) if row["patient_id"] != was)

    def give(rows: Rows) -> None:
        for row in rows:
            if row["sejour_id"] == stay:
                row["patient_id"] = now

    def keep(rows: Rows) -> None:
        rows[:] = [row for row in rows if now in row.values() or row.get("sejour_id") == stay]

    # The first source speaks again, of the new patient alone.
    deposit.source.update(id="dossier-patient")
    deposit.manifest(lambda said: said.update(source="dossier-patient"))
    later(deposit, "20261230-1")
    for table in deposit.dictionary.tables:
        if {"patient_id", "sejour_id"} <= set(table.by_id):
            deposit.change(table.id, give)
    theirs = {row["sejour_id"] for row in deposit.rows(STAY) if row["patient_id"] == now}
    for table in deposit.dictionary.tables:
        if "patient_id" in table.by_id:
            deposit.change(table.id, keep)
        else:
            deposit.change(
                table.id,
                lambda rows: rows.__setitem__(
                    slice(None), [row for row in rows if row["sejour_id"] in theirs]
                ),
            )
    loaded = load(pseudonymised(deposit), loader)
    assert loaded.rows[PATIENT] == 1
    # Both are worked out again: who has the stay, and who had it.
    assert loaded.people == 2
    apart = owner.execute(
        "select count(*) from omop.visit_occurrence as visit join ("
        "select person_id, visit_occurrence_id from omop.condition_occurrence union all "
        "select person_id, visit_occurrence_id from omop.measurement union all "
        "select person_id, visit_occurrence_id from omop.drug_exposure union all "
        "select person_id, visit_occurrence_id from omop.visit_detail union all "
        "select person_id, visit_occurrence_id from omop.procedure_occurrence"
        ") as event using (visit_occurrence_id) where event.person_id <> visit.person_id"
    ).fetchone()
    assert apart == (0,)
    # Every source now says whose it is: working everyone out again changes nothing.
    owners = ask(
        owner,
        "select count(*) from core.sejour group by sejour_id having count(distinct patient_id) > 1",
    )
    assert owners == []
    before = said(owner)
    rebuild(loader)
    assert said(owner) == before


def test_a_failure_leaves_the_warehouse_as_it_was(
    deposit: Deposit,
    pseudonymised: Pseudonymise,
    warehouse: Open,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loader, owner = warehouse(LOADS), warehouse(None)
    load(pseudonymised(deposit), loader)
    before = said(owner)
    real = omop.transform

    def fails(connection: Connection, *names: str) -> None:
        real(connection, *names)
        raise RuntimeError("the program stops here")

    later(deposit, "20261230-1")
    deposit.change("mesure", lambda rows: rows[0].update(valeur="61.5"))
    monkeypatch.setattr(loading, "transform", fails)
    with pytest.raises(RuntimeError):
        load(pseudonymised(deposit), loader)
    assert said(owner) == before
    assert count(owner, "core.deposit") == 1


def test_omop_is_made_again_from_what_was_deposited(
    deposit: Deposit, pseudonymised: Pseudonymise, warehouse: Open
) -> None:
    loader, owner = warehouse(LOADS), warehouse(None)
    load(pseudonymised(deposit), loader)
    before = said(owner)
    for table in ("person", "death", "visit_occurrence", "observation_period", *EVENTS):
        owner.execute(SQL("truncate {} cascade").format(Identifier("omop", table)))
    assert rebuild(loader) == len(deposit.rows(PATIENT))
    assert said(owner) == before


def test_each_account_can_do_its_part_and_no_more(
    deposit: Deposit, pseudonymised: Pseudonymise, warehouse: Open
) -> None:
    loader, reader = warehouse(LOADS), warehouse(READS)
    load(pseudonymised(deposit), loader)
    assert count(reader, "omop.person") > 0
    refused: list[tuple[Connection, str]] = [
        (loader, "delete from core.deposit"),
        (loader, "insert into omop.concept select * from omop.concept"),
        (loader, "delete from omop.source_to_concept_map"),
        (loader, "create table core.copy (held text)"),
        (reader, "select * from core.person"),
        (reader, "select * from core.patient"),
        (reader, "update omop.person set year_of_birth = 1900"),
        (reader, "delete from omop.measurement"),
        (reader, "create table omop.copy (held text)"),
    ]
    for connection, statement in refused:
        with pytest.raises(errors.InsufficientPrivilege):
            connection.execute(statement.encode())
