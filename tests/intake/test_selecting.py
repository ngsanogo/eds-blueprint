"""From criteria someone typed to the people who are written to."""

from __future__ import annotations

from pathlib import Path

import psycopg
import pytest
from psycopg import Connection
from psycopg.types.json import Jsonb

from eds.intake.criteria import Criteria, Event
from eds.intake.dictionary import WHO, Dictionary
from eds.intake.selection import select_people
from eds.intake.service import Connect
from eds.intake.transit import Said
from eds.nominative.requests import (
    MOST_PEOPLE,
    Purpose,
    RequestError,
    Search,
    ask,
    consult,
    decide,
    found,
    request,
)
from eds.warehouse.selection import Found, select
from tests.databases import Server
from tests.intake.test_service import Host
from tests.nominative.asking import ASKS, DECIDES


class Study:
    """A hospital with patients, and a team that looks for some of them."""

    def __init__(self, root: Path, server: Server) -> None:
        self.host = Host(root, server)
        self.host.send()
        self.host.load()
        self.team = server.connect(self.host.names["nominative"], "eds_reidentification")
        weighed = [
            row for row in self.host.deposit.rows("mesure") if row["code_loinc"] == "29463-7"
        ]
        self.weighed = {row[WHO] for row in weighed}

    def describe(self, *codes: str) -> int:
        criteria = Criteria.model_validate({"having": [{"event": "result", "codes": codes}]})
        return ask(
            self.team,
            self.host.keys,
            ASKS,
            Purpose.STUDY_RECONTACT,
            "PROT-1",
            criteria=criteria,
        )

    def run(self, connect: Connect | None = None) -> list[Said]:
        return list(select_people(self.host.deposit.dictionary, connect or self.host.connect))


@pytest.fixture
def study(tmp_path: Path, server: Server) -> Study:
    return Study(tmp_path, server)


def test_whoever_meets_the_criteria_is_found_accepted_and_written_to(study: Study) -> None:
    weighed, nobody = study.describe("29463-7"), study.describe("1-8")
    assert study.run() == [
        Said(f"request {number}: whom it describes was looked for") for number in (weighed, nobody)
    ]
    assert found(study.team, DECIDES, nobody) == (0, {Event.RESULT: {}})
    decide(study.team, DECIDES, weighed, accepted=True)
    people = consult(study.team, study.host.keys, ASKS, weighed)
    alive = {one.identifier for one in people}
    assert alive
    assert alive <= study.weighed
    # What is settled is not looked for again, and the warehouse is left alone.
    assert study.run() == []


def test_the_warehouse_is_not_asked_when_nobody_is_looked_for(study: Study) -> None:
    asked = []

    def connect(zone: str) -> Connection:
        asked.append(zone)
        return study.host.connect(zone)

    assert study.run(connect) == []
    assert asked == ["nominative"]


def test_a_warehouse_that_does_not_answer_is_asked_again(study: Study) -> None:
    number = study.describe("29463-7")

    def connect(zone: str) -> Connection:
        if zone == "warehouse":
            raise psycopg.OperationalError("connection refused\nfor IPP0000001")
        return study.host.connect(zone)

    (said,) = study.run(connect)
    assert said.failed
    assert said.text == "whom requests describe is not looked for: connection refused"
    assert found(study.team, DECIDES, number) is None
    assert [one.failed for one in study.run()] == [False]
    assert found(study.team, DECIDES, number)


def test_a_search_that_lasts_is_stopped_for_good_and_the_others_are_answered(
    study: Study, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The server ends its session: the next search has another."""
    long, short = study.describe("1-8"), study.describe("29463-7")

    def search(
        connection: Connection, dictionary: Dictionary, criteria: Criteria, most: int
    ) -> Found:
        if criteria.having[0].codes == ("1-8",):
            with connection.transaction():
                connection.execute("set local transaction_timeout = 1")
                connection.execute("select pg_sleep(9)")
        return select(connection, dictionary, criteria, most)

    monkeypatch.setattr("eds.intake.selection.select", search)
    stopped, answered = study.run()
    said = f"request {long}: the search lasted more than 10min, and was stopped"
    assert stopped == Said(said, failed=True)
    assert not answered.failed
    assert ended(study, long) is Search.STOPPED
    assert found(study.team, DECIDES, short)
    assert study.run() == []


def test_a_search_the_server_cannot_do_keeps_no_other_waiting(
    study: Study, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A disk that is full is no answer: it is looked for again."""
    heavy, light = study.describe("1-8"), study.describe("29463-7")

    def search(
        connection: Connection, dictionary: Dictionary, criteria: Criteria, most: int
    ) -> Found:
        if criteria.having[0].codes == ("1-8",):
            raise psycopg.errors.DiskFull("no space left for IPP0000001")
        return select(connection, dictionary, criteria, most)

    with monkeypatch.context() as patched:
        patched.setattr("eds.intake.selection.select", search)
        failed, answered = study.run()
    assert failed.failed
    assert failed.text.startswith(f"request {heavy}: whom it describes is not looked for: ")
    assert "IPP" not in failed.text
    assert not answered.failed
    assert found(study.team, DECIDES, light)
    assert found(study.team, DECIDES, heavy) is None
    assert study.run() == [Said(f"request {heavy}: whom it describes was looked for")]


def test_a_request_waits_while_the_vocabulary_is_replaced(
    study: Study, monkeypatch: pytest.MonkeyPatch
) -> None:
    """That lasts longer than a search may: the request would be closed for nothing."""
    number = study.describe("29463-7")
    monkeypatch.setattr("eds.warehouse.selection.VOCABULARY_WAIT", "100ms")
    monkeypatch.setattr("eds.warehouse.selection.LONGEST", "2s")
    applying = study.host.server.connect(study.host.names["warehouse"])
    with applying.transaction(force_rollback=True):
        applying.execute("truncate omop.concept cascade")
        assert study.run() == [Said(f"request {number}: waits for the vocabulary being applied")]
    assert ended(study, number) is None
    assert study.run() == [Said(f"request {number}: whom it describes was looked for")]


def ended(study: Study, number: int) -> Search | None:
    held = request(study.team, number).selection
    assert held is not None
    return held.search


def test_criteria_that_cannot_be_read_are_looked_for_once(study: Study) -> None:
    number = study.describe("29463-7")
    other = study.describe("29463-7")
    study.host.server.connect(study.host.names["nominative"]).execute(
        "update correspondence.request set criteria = %s where number = %s",
        [Jsonb({"having": [{"event": "allergy"}]}), number],
    )
    assert study.run() == [
        Said(f"request {number}: its criteria cannot be read", failed=True),
        Said(f"request {other}: whom it describes was looked for"),
    ]
    assert ended(study, number) is Search.STOPPED
    assert study.run() == []


def test_too_many_people_are_counted(study: Study, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("eds.intake.selection.MOST_PEOPLE", 1)
    number = study.describe("29463-7")
    study.run()
    answer = found(study.team, DECIDES, number)
    assert answer is not None
    assert 1 < answer.people < MOST_PEOPLE
    with pytest.raises(RequestError, match="not-selected"):
        decide(study.team, DECIDES, number, accepted=True)
