"""A project receives only what it was allowed, under pseudonyms the warehouse never used."""

from __future__ import annotations

from datetime import date

import psycopg
import pytest

from eds.projects.extract import ProjectError, admit, copy_project, record
from tests.databases import Server, ask

ENDS = date(2027, 6, 1)
OPINION = date(2026, 1, 15)
HEX = "0123456789abcdef"


def _person(
    connection: psycopg.Connection, person: int, year: int, source: str, gender: int = 8507
) -> None:
    connection.execute(
        "insert into omop.person (person_id, gender_concept_id, year_of_birth, "
        "race_concept_id, ethnicity_concept_id, person_source_value) "
        "values (%s, %s, %s, 0, 0, %s)",
        [person, gender, year, source],
    )


def _visit(connection: psycopg.Connection, visit: int, person: int, source: str) -> None:
    connection.execute(
        "insert into omop.visit_occurrence (visit_occurrence_id, person_id, visit_concept_id, "
        "visit_start_date, visit_end_date, visit_type_concept_id, visit_source_value) "
        "values (%s, %s, 0, '2024-01-01', '2024-01-02', 0, %s)",
        [visit, person, source],
    )


def _condition(connection: psycopg.Connection, condition: int, person: int, visit: int) -> None:
    connection.execute(
        "insert into omop.condition_occurrence (condition_occurrence_id, person_id, "
        "condition_concept_id, condition_start_date, condition_type_concept_id, "
        "visit_occurrence_id, provider_id) values (%s, %s, 0, '2024-01-01', 0, %s, 7)",
        [condition, person, visit],
    )


def _drug(connection: psycopg.Connection, drug: int, person: int) -> None:
    connection.execute(
        "insert into omop.drug_exposure (drug_exposure_id, person_id, drug_concept_id, "
        "drug_exposure_start_date, drug_exposure_end_date, drug_type_concept_id) "
        "values (%s, %s, 0, '2024-01-01', '2024-01-02', 0)",
        [drug, person],
    )


def test_a_project_past_its_end_is_not_extracted(server: Server) -> None:
    warehouse_name = server.make("warehouse")
    workspace_name = server.make("workspaces")
    with server.connect(warehouse_name) as warehouse, server.connect(workspace_name) as workspace:
        _person(warehouse, 1, 1980, HEX * 2)
        warehouse.execute("set role eds_projects")
        record(
            warehouse,
            "cardio",
            title="A study",
            opinion="AVIS-1",
            opinion_on=OPINION,
            favourable=True,
            ends_on=ENDS,
            cohort=False,
            tables=["person"],
        )
        admit(warehouse, "cardio", "ada", ENDS)
        workspace.execute("set role eds_extraction")
        copy_project(warehouse, workspace, "cardio")
        warehouse.execute("reset role")
        warehouse.execute(
            "update project.project set opinion_on = '2019-01-01', ends_on = '2020-01-01' "
            "where slug = 'cardio'"
        )
        _person(warehouse, 4, 1981, "11" * 16)
        warehouse.execute("set role eds_projects")
        copy_project(warehouse, workspace, "cardio")
        assert ask(workspace, "select count(*) from s_cardio.person") == [(1,)]
    with server.connect(workspace_name) as reader:
        reader.execute("set role eds_m_ada")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            reader.execute("select 1 from s_cardio.person")


def test_a_project_is_refused_without_a_favourable_opinion(server: Server) -> None:
    name = server.make("warehouse")
    with server.connect(name) as warehouse:
        warehouse.execute("set role eds_projects")
        with pytest.raises(ProjectError, match="PJ001"):
            record(
                warehouse,
                "cardio",
                title="A study",
                opinion="AVIS-1",
                opinion_on=OPINION,
                favourable=False,
                ends_on=ENDS,
                cohort=False,
                tables=["person"],
            )


def test_an_extraction_keeps_the_project_and_drops_the_warehouse(server: Server) -> None:
    """Only the allowed tables, only the people in the years, and no warehouse pseudonym."""
    warehouse_name = server.make("warehouse")
    workspace_name = server.make("workspaces")
    with server.connect(warehouse_name) as warehouse, server.connect(workspace_name) as workspace:
        _person(warehouse, 1, 1980, HEX * 2)
        warehouse.execute(
            "update omop.person set location_id = 4, care_site_id = 8 where person_id = 1"
        )
        _person(warehouse, 2, 1970, "ab" * 16)
        _person(warehouse, 5, 1980, "99" * 16, gender=8532)
        _visit(warehouse, 10, 1, "cd" * 16)
        _condition(warehouse, 100, 1, 10)
        _drug(warehouse, 200, 1)
        warehouse.execute("set role eds_projects")
        record(
            warehouse,
            "cardio",
            title="A study",
            opinion="AVIS-1",
            opinion_on=OPINION,
            favourable=True,
            ends_on=ENDS,
            cohort=False,
            tables=["person", "visit_occurrence", "condition_occurrence"],
            year_from=1975,
            gender_concept_id=8507,
        )
        admit(warehouse, "cardio", "ada", ENDS)
        record(
            warehouse,
            "neuro",
            title="Another study",
            opinion="AVIS-2",
            opinion_on=OPINION,
            favourable=True,
            ends_on=ENDS,
            cohort=True,
            tables=["person"],
        )
        admit(warehouse, "neuro", "bea", ENDS)
        workspace.execute("set role eds_extraction")
        copy_project(warehouse, workspace, "cardio")
        copy_project(warehouse, workspace, "neuro")

    with server.connect(workspace_name) as reader:
        people = ask(reader, "select person_id, person_source_value from s_cardio.person")
        assert len(people) == 1
        _person_id, source = people[0]
        assert source not in {HEX * 2, "ab" * 16}
        assert len(source) == 32
        visits = ask(reader, "select visit_source_value from s_cardio.visit_occurrence")
        assert len(visits) == 1 and visits[0][0] not in {source, "cd" * 16}
        conditions = ask(
            reader,
            "select person_id, visit_occurrence_id from s_cardio.condition_occurrence",
        )
        assert conditions == [
            (
                _person_id,
                ask(reader, "select visit_occurrence_id from s_cardio.visit_occurrence")[0][0],
            )
        ]
        drugs = (
            "select 1 from pg_class where relnamespace::regnamespace::text = %s and relname = %s"
        )
        assert ask(reader, drugs, "s_cardio", "drug_exposure") == []
        assert ask(reader, "select provider_id from s_cardio.condition_occurrence") == [(None,)]
        assert ask(reader, "select location_id, care_site_id from s_cardio.person") == [
            (None, None)
        ]
        assert ask(reader, "select min(person_id) from s_cardio.person") == [(1,)]
        assert ask(reader, "select min(person_id) from s_neuro.person") == [(1,)]
        with pytest.raises(psycopg.errors.CheckViolation):
            reader.execute("update s_cardio.person set month_of_birth = 1")
        other = {row[0] for row in ask(reader, "select person_source_value from s_neuro.person")}
        assert len(other) == 3
        assert source not in other
        assert HEX * 2 not in other and "ab" * 16 not in other and "99" * 16 not in other
        reader.execute("set role eds_m_ada")
        assert ask(reader, "select person_source_value from s_cardio.person") == [(source,)]
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            reader.execute("insert into s_cardio.person (person_id) values (1)")
        reader.execute("reset role")
        reader.execute("set role eds_m_bea")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            reader.execute("select 1 from s_cardio.person")


def test_a_cohort_drops_whoever_left_and_keeps_their_pseudonym(server: Server) -> None:
    warehouse_name = server.make("warehouse")
    workspace_name = server.make("workspaces")
    with server.connect(warehouse_name) as warehouse, server.connect(workspace_name) as workspace:
        _person(warehouse, 1, 1980, HEX * 2)
        warehouse.execute(
            "insert into omop.condition_occurrence (condition_occurrence_id, person_id, "
            "condition_concept_id, condition_start_date, condition_type_concept_id) "
            "values (100, 1, 0, '2024-01-01', 0)"
        )
        warehouse.execute("set role eds_projects")
        record(
            warehouse,
            "cardio",
            title="A study",
            opinion="AVIS-1",
            opinion_on=OPINION,
            favourable=True,
            ends_on=ENDS,
            cohort=True,
            tables=["person", "condition_occurrence"],
        )
        workspace.execute("set role eds_extraction")
        copy_project(warehouse, workspace, "cardio")
        kept = ask(workspace, "select person_source_value from s_cardio.person")
        copy_project(warehouse, workspace, "cardio")
        assert ask(workspace, "select person_source_value from s_cardio.person") == kept
        warehouse.execute("reset role")
        warehouse.execute("delete from omop.condition_occurrence where person_id = 1")
        warehouse.execute("delete from omop.person where person_id = 1")
        _person(warehouse, 3, 1990, "ef" * 16)
        warehouse.execute("set role eds_projects")
        copy_project(warehouse, workspace, "cardio")
        gone = ask(workspace, "select person_source_value from s_cardio.person")
        assert kept[0][0] not in {row[0] for row in gone}
        assert ask(workspace, "select count(*) from s_cardio.condition_occurrence") == [(0,)]
        warehouse.execute("reset role")
        _person(warehouse, 1, 1980, HEX * 2)
        warehouse.execute(
            "insert into omop.condition_occurrence (condition_occurrence_id, person_id, "
            "condition_concept_id, condition_start_date, condition_type_concept_id) "
            "values (100, 1, 0, '2024-01-01', 0)"
        )
        warehouse.execute("set role eds_projects")
        copy_project(warehouse, workspace, "cardio")

    with server.connect(workspace_name) as reader:
        sources = {row[0] for row in ask(reader, "select person_source_value from s_cardio.person")}
        assert kept[0][0] in sources
        assert len(sources) == 2
        assert ask(reader, "select count(*) from s_cardio.condition_occurrence") == [(1,)]


def test_a_project_that_is_not_a_cohort_does_not_take_someone_back(server: Server) -> None:
    warehouse_name = server.make("warehouse")
    workspace_name = server.make("workspaces")
    with server.connect(warehouse_name) as warehouse, server.connect(workspace_name) as workspace:
        _person(warehouse, 1, 1980, HEX * 2)
        warehouse.execute("set role eds_projects")
        record(
            warehouse,
            "cardio",
            title="A study",
            opinion="AVIS-1",
            opinion_on=OPINION,
            favourable=True,
            ends_on=ENDS,
            cohort=False,
            tables=["person"],
        )
        workspace.execute("set role eds_extraction")
        copy_project(warehouse, workspace, "cardio")
        warehouse.execute("reset role")
        warehouse.execute("delete from omop.person where person_id = 1")
        warehouse.execute("set role eds_projects")
        copy_project(warehouse, workspace, "cardio")
        assert ask(workspace, "select count(*) from s_cardio.person") == [(0,)]
        warehouse.execute("reset role")
        _person(warehouse, 1, 1980, HEX * 2)
        warehouse.execute("set role eds_projects")
        copy_project(warehouse, workspace, "cardio")
        assert ask(workspace, "select count(*) from s_cardio.person") == [(0,)]


def test_a_project_that_is_not_a_cohort_does_not_gain_people(server: Server) -> None:
    warehouse_name = server.make("warehouse")
    workspace_name = server.make("workspaces")
    with server.connect(warehouse_name) as warehouse, server.connect(workspace_name) as workspace:
        _person(warehouse, 1, 1980, HEX * 2)
        warehouse.execute("set role eds_projects")
        record(
            warehouse,
            "cardio",
            title="A study",
            opinion="AVIS-1",
            opinion_on=OPINION,
            favourable=True,
            ends_on=ENDS,
            cohort=False,
            tables=["person"],
        )
        workspace.execute("set role eds_extraction")
        copy_project(warehouse, workspace, "cardio")
        warehouse.execute("reset role")
        _person(warehouse, 4, 1981, "11" * 16)
        warehouse.execute("set role eds_projects")
        copy_project(warehouse, workspace, "cardio")
    with server.connect(workspace_name) as reader:
        assert len(ask(reader, "select 1 from s_cardio.person")) == 1


def test_the_account_that_loads_deposits_cannot_read_the_correspondence(server: Server) -> None:
    name = server.make("warehouse")
    with server.connect(name) as warehouse:
        warehouse.execute("set role eds_projects")
        record(
            warehouse,
            "cardio",
            title="A study",
            opinion="AVIS-1",
            opinion_on=OPINION,
            favourable=True,
            ends_on=ENDS,
            cohort=False,
            tables=["person"],
        )
        warehouse.execute("set role eds_loading")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            warehouse.execute("select 1 from project.alias")


def test_a_member_whose_date_has_passed_cannot_read(server: Server) -> None:
    warehouse_name = server.make("warehouse")
    workspace_name = server.make("workspaces")
    with server.connect(warehouse_name) as warehouse, server.connect(workspace_name) as workspace:
        _person(warehouse, 1, 1980, HEX * 2)
        warehouse.execute("set role eds_projects")
        record(
            warehouse,
            "cardio",
            title="A study",
            opinion="AVIS-1",
            opinion_on=OPINION,
            favourable=True,
            ends_on=ENDS,
            cohort=False,
            tables=["person"],
        )
        admit(warehouse, "cardio", "ada", ENDS)
        workspace.execute("set role eds_extraction")
        copy_project(warehouse, workspace, "cardio")
        warehouse.execute("reset role")
        warehouse.execute("update project.member set until = '2020-01-01' where member = 'ada'")
        warehouse.execute("set role eds_projects")
        copy_project(warehouse, workspace, "cardio")
    with server.connect(workspace_name) as reader:
        reader.execute("set role eds_m_ada")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            reader.execute("select 1 from s_cardio.person")


def test_a_member_role_asks_for_its_queries_to_be_traced(server: Server) -> None:
    warehouse_name = server.make("warehouse")
    workspace_name = server.make("workspaces")
    with server.connect(warehouse_name) as warehouse, server.connect(workspace_name) as workspace:
        warehouse.execute("set role eds_projects")
        record(
            warehouse,
            "cardio",
            title="A study",
            opinion="AVIS-1",
            opinion_on=OPINION,
            favourable=True,
            ends_on=ENDS,
            cohort=False,
            tables=["person"],
        )
        admit(warehouse, "cardio", "ada", ENDS)
        workspace.execute("set role eds_extraction")
        copy_project(warehouse, workspace, "cardio")
    with server.connect(workspace_name) as reader:
        assert ask(
            reader,
            "select rolconfig from pg_roles where rolname = 'eds_m_ada'",
        ) == [(["pgaudit.log=read, write"],)]
