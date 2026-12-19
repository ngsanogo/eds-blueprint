"""A warehouse with made-up people, and the workspaces' server beside it."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime, time
from typing import Any
from uuid import uuid4

import pytest
from psycopg.sql import SQL, Identifier

from eds.intake.transit import Said
from eds.projects import spaces
from eds.projects.copying import copy_due
from eds.projects.declared import Projects
from eds.projects.keeping import keep
from tests.databases import Server, ask

TODAY = date(2026, 5, 4)
NIGHT = time(1, 30)


def at(day: date = TODAY, hour: int = 12) -> datetime:
    return datetime(day.year, day.month, day.day, hour, tzinfo=UTC)


def project(slug: str = "cardio", **given: Any) -> dict[str, Any]:
    """What a site writes of a project. Columns alone may be given for a table."""
    tables = given.pop("tables", {"person": []})
    return {
        "id": slug,
        "title": "A made-up study",
        "opinion": {"reference": "AVIS-1", "given_on": date(2026, 1, 15), "favourable": True},
        "ends_on": date(2027, 6, 1),
        "tables": {
            table: {"columns": asked} if isinstance(asked, list) else asked
            for table, asked in tables.items()
        },
        "members": [{"id": "ada"}],
        **given,
    }


def declare(*projects: dict[str, Any]) -> Projects:
    return Projects.model_validate({"projects": projects})


class Site:
    def __init__(self, server: Server) -> None:
        self.server = server
        self.names = server.make("warehouse"), server.make("workspaces")
        self.owner = server.connect(self.names[0])
        self.administrator = server.connect(self.names[1])
        # With the rights a site's service has, and no other.
        self.warehouse = server.connect(self.names[0], "eds_projects")
        self.workspace = server.connect(self.names[1], "eds_extraction")

    def close(self) -> None:
        # A test may have cut the service's own.
        with self.server.connect(self.names[1], "eds_extraction") as workspace:
            for slug, space in spaces.held(self.administrator).items():
                spaces.empty(workspace, slug)
                for member in space.members:
                    spaces.dismiss(workspace, slug, member)
                spaces.close_space(workspace, slug)
        for connection in (self.owner, self.administrator, self.warehouse, self.workspace):
            connection.close()

    def keep(self, declared: Projects | None, today: date = TODAY) -> list[Said]:
        return list(keep(self.warehouse, self.workspace, declared, today))

    def copy(self, declared: Projects, now: datetime | None = None) -> list[Said]:
        return list(copy_due(self.warehouse, self.workspace, lambda: declared, now or at(), NIGHT))

    def run(self, declared: Projects, now: datetime | None = None) -> None:
        """Both passes, as a site's timers start them; neither may fail."""
        now = now or at()
        said = [*self.keep(declared, now.date()), *self.copy(declared, now)]
        assert not [line for line in said if line.failed], said

    def read(
        self, question: str, slug: str = "cardio", member: str = "ada"
    ) -> list[tuple[Any, ...]]:
        """What a member is answered, in a session that is theirs."""
        with self.server.connect(self.names[1]) as session:
            session.execute(f"grant connect on database {self.names[1]} to public".encode())
        with self.server.connect(self.names[1], f"eds_m_{slug}/{member}") as session:
            session.execute(SQL("set search_path = {}").format(Identifier(spaces.schema(slug))))
            return session.execute(question.encode()).fetchall()

    def person(self, number: int, born: int = 1980, sex: str = "f") -> str:
        """Someone new in the warehouse; returns the warehouse's pseudonym of them."""
        pseudonym = uuid4().hex
        self.owner.execute(
            "insert into core.person (person_id, pseudonym) overriding system value "
            "values (%s, decode(%s, 'hex')) on conflict do nothing",
            [number, pseudonym],
        )
        self.show(number, born, sex)
        return pseudonym

    def show(self, number: int, born: int = 1980, sex: str = "f") -> None:
        """Has what studies read speak of someone the warehouse knows."""
        self.owner.execute(
            "insert into omop.person (person_id, gender_concept_id, year_of_birth, "
            "race_concept_id, ethnicity_concept_id, location_id, care_site_id, "
            "person_source_value, gender_source_value) "
            "select person_id, 8532, %s, 0, 0, 4, 8, encode(pseudonym, 'hex'), %s "
            "from core.person where person_id = %s",
            [born, sex, number],
        )

    def withhold(self, number: int) -> None:
        """Has nothing that studies read speak of them any more."""
        for table in (
            "measurement",
            "condition_occurrence",
            "visit_occurrence",
            "observation_period",
            "death",
            "person",
        ):
            self.owner.execute(
                SQL("delete from {} where person_id = %s").format(Identifier("omop", table)),
                [number],
            )

    def forget(self, number: int) -> None:
        self.withhold(number)
        self.owner.execute("delete from core.person where person_id = %s", [number])

    def stay(self, number: int, person: int, day: date = date(2024, 3, 1)) -> str:
        pseudonym = uuid4().hex
        self.owner.execute(
            "insert into omop.visit_occurrence (visit_occurrence_id, person_id, "
            "visit_concept_id, visit_start_date, visit_start_datetime, visit_end_date, "
            "visit_type_concept_id, care_site_id, visit_source_value, "
            "preceding_visit_occurrence_id) values (%s, %s, 9201, %s, %s, %s, 32817, 5, %s, "
            "(select max(visit_occurrence_id) from omop.visit_occurrence where person_id = %s))",
            [number, person, day, at(day), day, pseudonym, person],
        )
        return pseudonym

    def weigh(
        self,
        number: int,
        person: int,
        stay: int,
        kilos: float,
        day: date = date(2024, 3, 1),
        code: str = "29463-7",
    ) -> None:
        self.owner.execute(
            "insert into omop.measurement (measurement_id, person_id, measurement_concept_id, "
            "measurement_date, measurement_datetime, measurement_type_concept_id, "
            "value_as_number, provider_id, visit_occurrence_id, measurement_source_value, "
            "measurement_event_id) "
            "values (%s, %s, 3025315, %s, %s, 32817, %s, 7, %s, %s, 9)",
            [number, person, day, at(day), kilos, stay, code],
        )

    def known(self, slug: str = "cardio") -> dict[int, tuple[int, str]]:
        """Who is who in a project, as the warehouse alone knows it."""
        rows = ask(
            self.owner,
            "select warehouse_id, local_id, encode(person.pseudonym, 'hex') from project.person "
            "join project.project using (project_id) where slug = %s and closed_at is null "
            "order by warehouse_id",
            slug,
        )
        return {person: (number, pseudonym) for person, number, pseudonym in rows}


@pytest.fixture
def site(server: Server) -> Iterator[Site]:
    made = Site(server)
    try:
        yield made
    finally:
        made.close()
