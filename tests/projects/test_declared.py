"""What a site writes of its projects is checked before any host is touched."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import pytest
import yaml

from eds.projects.declared import ProjectsError, load_projects, render_projects
from eds.projects.tables import given_tables
from tests.projects.conftest import TODAY, declare, project


def _write(folder: Path, *projects: dict[str, Any]) -> Path:
    path = folder / "projects.yaml"
    path.write_text(yaml.safe_dump({"projects": list(projects)}), encoding="utf-8")
    return path


def test_the_sites_file_is_read_as_it_is_written(tmp_path: Path) -> None:
    given = project(people={"born_from": 1950}, tables={"measurement": ["value_as_number"]})
    assert load_projects(_write(tmp_path, given), TODAY) == declare(given)
    assert load_projects(_write(tmp_path), TODAY) == declare()


@pytest.mark.parametrize(
    ("given", "why"),
    [
        ({"id": "Cardio"}, "projects.0.id: String should match"),
        ({"id": "a-project-too-long"}, "projects.0.id: String should have at most 16"),
        ({"tables": {"note": []}}, "no project is given a table `note`"),
        ({"tables": {"person": ["location_id"]}}, "no project is given a column"),
        ({"tables": {"person": ["year_of_birth"]}}, "comes with the table: do not name it"),
        ({"tables": {"person": ["person_id"]}}, "comes with the table: do not name it"),
        ({"tables": {"person": ["gender_source_value"] * 2}}, "names a column twice"),
        ({"tables": {}}, "projects.0.tables: "),
        ({"tables": {"visit_occurrence": {"codes": ["E11"]}}}, "`visit_occurrence` bear no code"),
        ({"tables": {"measurement": {"codes": ["E11"]}}}, "`E11` is no code of a result"),
        ({"ends_on": date(2026, 1, 1)}, "it ends before its opinion was given"),
        ({"members": [{"id": "ada"}, {"id": "ada"}]}, "a member is named twice"),
        ({"members": [{"id": "a/b"}]}, "projects.0.members.0.id: String should match"),
        ({"members": [{"id": "ada", "until": date(2030, 1, 1)}]}, "`ada` would stay after it ends"),
        ({"people": {"born_from": 1990, "born_until": 1980}}, "the last year of birth comes"),
        (
            {"period": {"since": date(2025, 1, 1), "until": date(2024, 1, 1)}},
            "it ends before it begins",
        ),
        ({"purpose": "?"}, "projects.0.purpose: Extra inputs are not permitted"),
        (
            {"opinion": {"reference": "AVIS-9", "given_on": date(2026, 5, 5), "favourable": True}},
            "the opinion on `cardio` is yet to be given",
        ),
    ],
)
def test_what_a_site_writes_wrongly_is_told(
    tmp_path: Path, given: dict[str, Any], why: str
) -> None:
    with pytest.raises(ProjectsError) as refused:
        load_projects(_write(tmp_path, project(**given)), TODAY)
    (problem,) = refused.value.problems
    assert problem.startswith(f"{tmp_path}/projects.yaml: ")
    assert why in problem


@pytest.mark.parametrize(
    ("table", "columns"),
    {
        "person": ["month_of_birth", "day_of_birth", "birth_datetime", "location_id"],
        "visit_occurrence": ["care_site_id", "provider_id", "visit_source_value"],
        "condition_occurrence": ["provider_id", "stop_reason"],
        "drug_exposure": ["provider_id", "sig", "lot_number"],
        "procedure_occurrence": ["provider_id"],
        "measurement": ["provider_id"],
        "observation": ["provider_id", "value_as_string"],
        "note": [],
        "location": [],
        "care_site": [],
        "provider": [],
    }.items(),
)
def test_what_could_point_to_someone_is_given_to_no_project(
    tmp_path: Path, table: str, columns: list[str]
) -> None:
    """Neither a birthday, nor a place, nor who treated them, nor a text someone wrote."""
    held = given_tables().get(table)
    assert held is None or not {*columns} & {*held.given}
    for asked in [[column] for column in columns] or [[]]:
        with pytest.raises(ProjectsError, match="no project is given a"):
            load_projects(_write(tmp_path, project(tables={table: asked})), TODAY)


def test_two_projects_do_not_bear_the_same_name(tmp_path: Path) -> None:
    with pytest.raises(ProjectsError, match="project ids must be unique"):
        load_projects(_write(tmp_path, project(), project()), TODAY)


def test_a_file_that_cannot_be_read_is_told(tmp_path: Path) -> None:
    with pytest.raises(ProjectsError, match="cannot be read: No such file"):
        load_projects(tmp_path / "absent.yaml", TODAY)
    path = tmp_path / "projects.yaml"
    path.write_text("projects: [", encoding="utf-8")
    with pytest.raises(ProjectsError, match="is not YAML"):
        load_projects(path, TODAY)


def test_the_committee_reads_what_each_project_is_given() -> None:
    shown = render_projects(
        declare(
            project(
                title="Cœur | reins",
                people={"born_from": 1950, "sex": "f"},
                period={"since": date(2020, 1, 1)},
                tables={
                    "measurement": {"columns": ["value_as_number"], "codes": ["29463-7", "8302-2"]}
                },
                members=[{"id": "ada"}, {"id": "bea", "until": date(2026, 12, 31)}],
            ),
            project("past", ends_on=date(2026, 5, 1)),
            project(
                "refused",
                opinion={"reference": "AVIS-2", "given_on": date(2026, 4, 1), "favourable": False},
            ),
        ),
        TODAY,
    )
    # As French is printed, which the lines below are not.
    assert "'" not in shown and " :" not in shown
    shown = shown.replace("\N{RIGHT SINGLE QUOTATION MARK}", "'").replace("\N{NO-BREAK SPACE}", " ")
    assert "## Cœur \\| reins (`cardio`)" in shown
    assert "- État : ouvert jusqu'au 01/06/2027" in shown
    assert (
        "- Périmètre : femmes, naissance à partir de 1950, données à partir du 01/01/2020" in shown
    )
    assert "- Membres : `ada`, `bea` (jusqu'au 31/12/2026)" in shown
    assert "| `measurement` | `measurement_id`, `person_id`," in shown
    assert "| `value_as_number` | celles dont le code commence par `29463-7`, `8302-2` |" in shown
    assert "| aucune | toutes |" in shown
    assert "- État : terminé le 01/05/2026" in shown
    assert "- État : non ouvert : avis défavorable" in shown
    assert "Aucun projet" in render_projects(declare(), TODAY)
