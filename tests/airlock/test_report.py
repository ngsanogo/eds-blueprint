"""What goes with an export says what was found, and what cannot be."""

from __future__ import annotations

from psycopg import Connection

from eds.airlock.exports import Check, decide, export, submit
from eds.airlock.report import report, texts
from tests.airlock.conftest import MEMBER, VERIFIER

SMALL = "annee;n\n2020;3\n"


def plain(text: str) -> str:
    return text.replace("\N{NO-BREAK SPACE}", " ").replace("\N{RIGHT SINGLE QUOTATION MARK}", "'")


def test_the_report_of_an_export_says_what_was_checked_and_who_accepted(
    member: Connection, service: Connection
) -> None:
    asked = submit(member, "durees.csv", "Essai", "service;n\nCardiologie;4\n", ["n"])
    before = plain(report(export(service, asked.number)))
    assert "Au moins un effectif est compris entre 1 et 10." in before
    assert "Personne n'a encore décidé de cet export." in before
    decide(service, VERIFIER, asked.number, accepted=True, comment="Des lits,\n# pas des patients")
    said = plain(report(export(service, asked.number)))
    assert "Ces contrôles ne suffisent pas à établir que le fichier est anonyme." in said
    assert f"Cet export a été accepté par {VERIFIER}" in said
    assert "Les contrôles automatiques l'avaient mis en quarantaine." in said
    assert "Motif : Des lits, # pas des patients" in said
    assert f"Demandé par {MEMBER}" in said
    assert export(service, asked.number).digest.hex() in said
    for one in texts().unseen:
        assert plain(one) in said
    # What each of the others found too.
    assert said.count("rien trouvé.") == len(Check) - 1
    # No cell of the file is in it.
    assert "Cardiologie" not in said


def test_every_check_is_said_in_french() -> None:
    assert set(texts().checks) == set(Check)


def test_what_someone_typed_is_left_as_it_is(member: Connection, service: Connection) -> None:
    asked = submit(member, "a.csv", "Essai", SMALL, ["n"])
    why = "d'après {x} : des lits"
    decide(service, VERIFIER, asked.number, accepted=True, comment=why)
    assert why in report(export(service, asked.number))


def test_the_columns_of_counts_are_told_by_their_rank(
    member: Connection, service: Connection
) -> None:
    """A title is a cell like another, and may say who somebody is."""
    said = "Exemple Camille"
    asked = submit(member, "a.csv", "Essai", f"annee;{said};n\n2020;20;30\n", ["n", said])
    held = export(service, asked.number)
    assert held.counts == (2, 3)
    assert "selon le demandeur : 2, 3" in plain(report(held))
    assert said not in report(held)


def test_a_file_nothing_was_found_in_is_not_called_anonymous(
    member: Connection, service: Connection
) -> None:
    asked = submit(member, "a.csv", "Essai", "n\n20\n", ["n"])
    said = plain(report(export(service, asked.number)))
    assert said.count("rien trouvé.") == len(Check)
    assert "ne suffisent pas à établir que le fichier est anonyme" in said
