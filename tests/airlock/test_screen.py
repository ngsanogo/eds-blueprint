"""A file is refused for an identifier, an individual line, or a small count."""

from __future__ import annotations

import pytest

from eds.airlock.screen import ScreenError, screen

_NOTE = "Ces contrôles ne suffisent pas à établir que le fichier est anonyme."


def test_an_identifier_a_person_key_and_a_small_count_are_refused() -> None:
    assert "ID" in screen("nom\nx\n").reasons
    assert "ROW" in screen("person_id\n1\n").reasons
    assert screen("effectif\n3\n").reasons == ("SMALL",)


def test_an_aggregate_above_the_threshold_passes() -> None:
    report = screen("effectif,annee\n12,2020\n15,2021\n")
    assert report.outcome == "pass"
    assert report.reasons == ()
    assert report.rows == 2
    assert _NOTE in report.text()
    assert "2020" not in report.text()


def test_a_name_is_refused_and_does_not_enter_the_report() -> None:
    report = screen("nom,effectif\nada,12\n")
    assert report.outcome == "fail"
    assert "ID" in report.reasons
    assert "ada" not in report.text()


def test_a_person_key_is_an_individual_line() -> None:
    report = screen("person_id,effectif\n1,20\n")
    assert "ROW" in report.reasons


def test_a_small_count_is_refused() -> None:
    report = screen("effectif\n3\n12\n")
    assert report.reasons == ("SMALL",)


def test_a_semicolon_table_is_read_as_columns() -> None:
    report = screen("nom;effectif\nada;12\n")
    assert "ID" in report.reasons
    assert "ada" not in report.text()


def test_a_class_is_weighed_by_its_count() -> None:
    wide = "annee,sexe,effectif\n1980,f,12\n"
    assert screen(wide, quasi=("annee", "sexe"), k=10).outcome == "pass"
    narrow = "annee,sexe,effectif\n1980,f,12\n1981,m,1\n"
    assert "CLASS" in screen(narrow, quasi=("annee", "sexe"), k=2).reasons


def test_a_small_class_is_refused_when_quasi_identifiers_are_named() -> None:
    payload = "annee,sexe,effectif\n1980,f,12\n1981,m,1\n"
    assert "CLASS" in screen(payload, quasi=("annee", "sexe"), k=2).reasons
    assert screen(payload, quasi=("annee", "sexe"), k=2, threshold=2).outcome == "fail"


def test_an_address_or_a_long_number_in_a_cell_is_an_identifier() -> None:
    assert "ID" in screen("note\nperson@example.org\n").reasons
    assert "ID" in screen("valeur\n123456789012345\n").reasons
    assert "example.org" not in screen("note\nperson@example.org\n").text()


def test_a_file_over_the_limit_is_refused_whole() -> None:
    with pytest.raises(ScreenError, match="SIZE"):
        screen("a" * 1_000_001)
