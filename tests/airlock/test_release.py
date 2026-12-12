"""Nothing leaves unless the session is someone other than the requester."""

from __future__ import annotations

from datetime import date

import psycopg
import pytest
from psycopg import Connection

from eds.airlock.release import AirlockError, approve, review, submit
from tests.databases import Server, ask

ENDS = date(2027, 6, 1)
_NOTE = "Ces contrôles ne suffisent pas à établir que le fichier est anonyme."


def _ready(connection: Connection) -> None:
    connection.execute("select study.open('cardio')")
    connection.execute("select study.admit('cardio', 'ada', %s)", [ENDS])
    connection.execute("select airlock.entitle('lea')")


def test_a_passed_file_leaves_only_with_someone_else(server: Server) -> None:
    name = server.make("workspaces")
    with server.connect(name) as connection:
        _ready(connection)
        connection.execute("set session authorization eds_m_ada")
        held = submit(connection, "cardio", "effectif,annee\n12,2020\n15,2021\n")
        assert held.outcome == "pass"
        assert held.requester == "ada"
        assert held.released is False
        assert _NOTE in held.report
        assert "2020" not in held.report
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            approve(connection, held.candidate_id)
        connection.execute("reset session authorization")
        connection.execute("set session authorization eds_a_lea")
        released = approve(connection, held.candidate_id)
        assert released.released is True


def test_a_failed_file_stays_until_someone_else_reviews_it(server: Server) -> None:
    name = server.make("workspaces")
    with server.connect(name) as connection:
        _ready(connection)
        connection.execute("set session authorization eds_m_ada")
        held = submit(connection, "cardio", "nom,effectif\nada,12\n")
        assert held.outcome == "fail"
        connection.execute("reset session authorization")
        connection.execute("set session authorization eds_a_lea")
        with pytest.raises(AirlockError, match="EX003"):
            approve(connection, held.candidate_id)
        connection.execute("reset session authorization")
        connection.execute("set session authorization eds_m_ada")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            review(connection, held.candidate_id)
        connection.execute("reset session authorization")
        connection.execute("set session authorization eds_a_lea")
        released = review(connection, held.candidate_id)
        assert released.released is True
        assert "ada" not in released.report
        connection.execute("reset session authorization")
        assert ask(
            connection,
            "select 1 from airlock.alert where candidate_id = %s",
            held.candidate_id,
        ) == [(1,)]


def test_someone_who_is_not_a_member_cannot_submit(server: Server) -> None:
    name = server.make("workspaces")
    with server.connect(name) as connection:
        connection.execute("select study.open('cardio')")
        connection.execute("create role eds_m_bea nologin")
        connection.execute("grant usage on schema airlock to eds_m_bea")
        connection.execute(
            "grant execute on function "
            "airlock.submit(text, text, text[], integer, integer) to eds_m_bea"
        )
        connection.execute("set session authorization eds_m_bea")
        with pytest.raises(AirlockError, match="EX001"):
            submit(connection, "cardio", "effectif\n12\n")


def test_a_person_key_and_a_semicolon_table_are_refused_by_the_database(server: Server) -> None:
    name = server.make("workspaces")
    with server.connect(name) as connection:
        _ready(connection)
        connection.execute("set session authorization eds_m_ada")
        held = submit(connection, "cardio", "person_id;effectif\n1;20\n")
        assert held.outcome == "fail"
        assert "ROW" in held.report
        assert "1" not in held.report.split("refus:")[-1]


def test_checks_run_before_anyone_can_accept(server: Server) -> None:
    name = server.make("workspaces")
    with server.connect(name) as connection:
        _ready(connection)
        connection.execute("set session authorization eds_m_ada")
        held = submit(connection, "cardio", "effectif\n4\n")
        assert held.outcome == "fail"
        assert held.released is False


def test_an_approver_who_is_the_requester_is_refused(server: Server) -> None:
    name = server.make("workspaces")
    with server.connect(name) as connection:
        _ready(connection)
        connection.execute("select airlock.entitle('ada')")
        connection.execute("set session authorization eds_m_ada")
        held = submit(connection, "cardio", "effectif\n12\n")
        connection.execute("reset session authorization")
        connection.execute("set session authorization eds_a_ada")
        with pytest.raises(AirlockError, match="EX002"):
            approve(connection, held.candidate_id)


def test_a_membership_that_has_ended_cannot_submit(server: Server) -> None:
    name = server.make("workspaces")
    with server.connect(name) as connection:
        _ready(connection)
        connection.execute("select study.close_membership('cardio', 'ada')")
        connection.execute("set session authorization eds_m_ada")
        with pytest.raises(AirlockError, match="EX001"):
            submit(connection, "cardio", "effectif\n12\n")
