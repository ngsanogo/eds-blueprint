from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from eds.identity.report import entropy, render_sign_in_report

NOW = datetime(2026, 12, 10, 9, 30, tzinfo=UTC)
SETTINGS = {"passwordPolicy": "length(14) and digits(1)", "waitIncrementSeconds": 900}


def trial(**changed: Any) -> dict[str, Any]:
    """What a sound provider does, unless told otherwise."""
    return {
        "password_alone": {"asked": "code", "opened": False},
        "wrong_code": {"asked": "code", "opened": False},
        "right_code": {"asked": "nothing", "opened": True},
        "without_second_factor": {"asked": "enrolment", "opened": False},
        "password_grant": {"status": 401, "token": False},
        "grant_without_second_factor": {"status": 401, "token": False},
        "passwords": [
            {"shape": {"length": 14, "kinds": ["upper", "lower", "digit"]}, "taken": True},
            {"shape": {"length": 13, "kinds": ["upper", "lower", "digit"]}, "taken": False},
        ],
        "closing": {
            "closed": [False, False, True],
            "then": {"asked": "password", "opened": False},
        },
        "stored": {"function": "argon2", "salt_bits": 128, "in_clear": False},
    } | changed


def test_the_recommendations_example_carries_eighty_bits() -> None:
    assert entropy(14, ["upper", "lower", "digit"]) == pytest.approx(83.4, abs=0.05)
    assert entropy(13, ["upper", "lower", "digit"]) < 80 < entropy(14, ["upper", "lower", "digit"])
    assert entropy(16, ["digit"]) == pytest.approx(53.2, abs=0.05)


def test_the_report_says_what_was_tried_and_what_the_provider_did() -> None:
    report = render_sign_in_report("svc", trial(), SETTINGS, observed_at=NOW)
    assert report.startswith("# Relevé de l'essai d'authentification\n")
    assert "Le fournisseur d'identité de `svc` a été essayé le 2026-12-10 à 09:30 UTC" in report
    assert "| Le mot de passe seul | le code de l'application d'authentification | non |" in report
    assert "| Le mot de passe, puis le bon code | rien | oui |" in report
    assert (
        "| Le mot de passe d'une personne sans second facteur "
        "| l'enregistrement d'un second facteur | non |"
    ) in report
    assert "| Le mot de passe et le bon code | statut 401 | non |" in report
    assert "Politique en place : `length(14) and digits(1)`." in report
    assert "| 14 caractères (majuscules, minuscules, chiffres) | 83,4 bits | oui |" in report
    assert "| 13 caractères (majuscules, minuscules, chiffres) | 77,4 bits | non |" in report
    assert "Après chacun de 3 échecs consécutifs, le compte est : ouvert, ouvert, fermé." in report
    assert "Un compte fermé se rouvre seul après 900 secondes." in report
    assert "transformé par `argon2`, avec un sel de 128 bits" in report
    assert "figure dans ce qui est conservé : non." in report


def test_the_report_hides_nothing_of_a_weak_provider() -> None:
    weak = trial(
        password_alone={"asked": "nothing", "opened": True},
        without_second_factor={"asked": "a consent", "opened": True},
        password_grant={"status": 200, "token": True},
        passwords=[{"shape": {"length": 14, "kinds": ["lower"]}, "taken": None}],
        stored=None,
    )
    report = render_sign_in_report("svc", weak, SETTINGS, observed_at=NOW)
    assert "| Le mot de passe seul | rien | oui |" in report
    assert "| Le mot de passe d'une personne sans second facteur | autre chose | oui |" in report
    assert "| Le mot de passe et le bon code | statut 200 | oui |" in report
    assert "| 14 caractères (minuscules) | 65,8 bits | non vérifié |" in report
    assert "n'a pas pu être lue" in report


def test_the_report_covers_common_temporary_and_renewed_passwords() -> None:
    report = render_sign_in_report(
        "svc",
        trial(
            common_passwords=[
                {"password": "Password123456", "taken": False},
                {"password": "Welcome1234567", "taken": None},
            ],
            temporary_password={"asked": "renewal", "opened": False},
            renewal={"made": True, "after": ["UPDATE_PASSWORD"]},
        ),
        SETTINGS,
        observed_at=NOW,
    )
    assert "### Mots de passe couramment utilisés" in report
    assert "| Password123456 | non |" in report
    assert "| Welcome1234567 | non vérifié |" in report
    assert "### Mot de passe temporaire" in report
    assert "le changement du mot de passe temporaire" in report
    assert "### Renouvellement des comptes d'administration" in report
    assert "imposer `UPDATE_PASSWORD` : oui." in report


def directory_trial(**changed: Any) -> dict[str, Any]:
    """What people of a sound directory meet, unless told otherwise."""
    refused = {"asked": "password", "opened": False}
    return {
        "tries": {
            "first sign-in, password": {"asked": "enrolment", "opened": False},
            "first sign-in, authenticator added": {"asked": "nothing", "opened": True},
            "password alone": {"asked": "code", "opened": False},
            "password and code": {"asked": "nothing", "opened": True},
            "outside the directory's filter": refused,
            "closed, right password": refused,
            "removed from the directory": refused,
        },
        "checked": {"directory": 2, "mistaken": 5, "outside": 0},
        "failures": 7,
        "certificate": 403,
    } | changed


def test_the_report_says_what_people_of_the_directory_met() -> None:
    report = render_sign_in_report(
        "svc", trial(), SETTINGS, observed_at=NOW, directory=directory_trial()
    )
    assert "## Personnes de l'annuaire de l'établissement" in report
    assert (
        "| Première connexion : le mot de passe que détient l'annuaire "
        "| l'enregistrement d'un second facteur | non |"
    ) in report
    assert "| Connexion suivante : le mot de passe seul | le code de l'application" in report
    assert (
        "| Le bon mot de passe d'une personne retirée de l'annuaire après s'être connectée "
        "| le mot de passe, à nouveau | non |"
    ) in report
    assert "Pour 7 mots de passe faux suivis du bon, l'annuaire a vérifié 5 mots de passe" in report
    assert "qu'il n'autorise pas : oui." in report
    assert "statut 403, certificat délivré : non." in report
    # Without the directory's trial, the report says nothing of it.
    assert "annuaire" not in render_sign_in_report("svc", trial(), SETTINGS, observed_at=NOW)


def test_the_report_states_what_went_wrong_with_the_directory_as_it_is() -> None:
    tries = directory_trial()["tries"]
    del tries["password and code"]
    tries["outside the directory's filter"] = {"asked": "nothing", "opened": True}
    report = render_sign_in_report(
        "svc",
        trial(),
        SETTINGS,
        observed_at=NOW,
        directory=directory_trial(
            tries=tries, checked={"mistaken": 9, "outside": 1}, certificate=None
        ),
    )
    assert "| Le mot de passe, puis le bon code | non essayé | non essayé |" in report
    assert (
        "| Le bon mot de passe d'une personne que l'annuaire n'autorise pas sur la plateforme "
        "| rien | oui |"
    ) in report
    assert "l'annuaire a vérifié 9 mots de passe" in report
    assert "qu'il n'autorise pas : non." in report
    assert "certificat d'administration : non essayé." in report
