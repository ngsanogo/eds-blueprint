"""Nothing leaves unless someone other than the requester accepts it."""

from __future__ import annotations

from datetime import date

import pytest

from eds.airlock.release import AirlockError, approve, review, submit
from tests.databases import Server

_NOTE = "Ces contrôles ne suffisent pas à établir que le fichier est anonyme."
ENDS = date(2027, 6, 1)


def _member(connection, slug: str = "cardio") -> None:
    connection.execute(
        "insert into study.member (slug, member, until) values (%s, 'ada', %s)",
        [slug, ENDS],
    )


def test_a_passed_file_leaves_only_with_someone_else(server: Server) -> None:
    name = server.make("workspaces")
    with server.connect(name) as connection:
        _member(connection)
        connection.execute("set role eds_airlock")
        held = submit(connection, "cardio", "ada", "effectif,annee\n12,2020\n15,2021\n")
        assert held.outcome == "pass"
        assert held.released is False
        assert _NOTE in held.report
        assert "2020" not in held.report
        with pytest.raises(AirlockError, match="EX002"):
            approve(connection, held.candidate_id, "ada")
        released = approve(connection, held.candidate_id, "lea")
        assert released.released is True


def test_a_failed_file_stays_until_someone_else_reviews_it(server: Server) -> None:
    name = server.make("workspaces")
    with server.connect(name) as connection:
        _member(connection)
        connection.execute("set role eds_airlock")
        held = submit(connection, "cardio", "ada", "nom,effectif\nada,12\n")
        assert held.outcome == "fail"
        with pytest.raises(AirlockError, match="EX003"):
            approve(connection, held.candidate_id, "lea")
        with pytest.raises(AirlockError, match="EX002"):
            review(connection, held.candidate_id, "ada")
        released = review(connection, held.candidate_id, "lea")
        assert released.released is True
        assert "ada" not in released.report
        assert connection.execute(
            "select 1 from airlock.alert where candidate_id = %s", [held.candidate_id]
        ).fetchone() == (1,)


def test_someone_who_is_not_a_member_cannot_submit(server: Server) -> None:
    name = server.make("workspaces")
    with server.connect(name) as connection:
        connection.execute("set role eds_airlock")
        with pytest.raises(AirlockError, match="EX001"):
            submit(connection, "cardio", "ada", "effectif\n12\n")


def test_checks_run_before_anyone_can_accept(server: Server) -> None:
    name = server.make("workspaces")
    with server.connect(name) as connection:
        _member(connection)
        connection.execute("set role eds_airlock")
        held = submit(connection, "cardio", "ada", "effectif\n4\n")
        assert held.outcome == "fail"
        assert held.released is False
