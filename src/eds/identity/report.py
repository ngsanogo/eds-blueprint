"""What the identity provider did when signing in was tried on a site, written up for the dossier.

The trial is the deployment proofs': two made-up people who hold no
entitlement, one with an authenticator application and one without, sign in
through a client that asks for everything a client can, and are then removed.
Made-up people of the establishment's directory then sign in from a
workstation, as people do (ADR 17).
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any

from eds.identity.policy import FAILURES_BEFORE_CLOSING

# How many characters each kind of a password is drawn from.
ALPHABETS = {"upper": 26, "lower": 26, "digit": 10}
KINDS = {"upper": "majuscules", "lower": "minuscules", "digit": "chiffres"}
# What the provider asks of a person next, in the words of the report.
ASKED = {
    "code": "le code de l'application d'authentification",
    "enrolment": "l'enregistrement d'un second facteur",
    "renewal": "le changement du mot de passe temporaire",
    "password": "le mot de passe, à nouveau",
    "nothing": "rien",
}
OTHER = "autre chose"
# What the authority answers when it signs a certificate.
SIGNED = 201
ATTEMPTS = (
    ("password_alone", "Le mot de passe seul"),
    ("wrong_code", "Le mot de passe, puis un code faux"),
    ("right_code", "Le mot de passe, puis le bon code"),
    ("without_second_factor", "Le mot de passe d'une personne sans second facteur"),
)
# What a person of the establishment's directory tries, in the order the proofs try it.
DIRECTORY_ATTEMPTS = {
    "first sign-in, password": "Première connexion : le mot de passe que détient l'annuaire",
    "first sign-in, authenticator added": "Puis une application d'authentification enregistrée",
    "password alone": "Connexion suivante : le mot de passe seul",
    "password and code": "Le mot de passe, puis le bon code",
    "outside the directory's filter": (
        "Le bon mot de passe d'une personne que l'annuaire n'autorise pas sur la plateforme"
    ),
    "closed, right password": "Le bon mot de passe, après les échecs consécutifs",
    "removed from the directory": (
        "Le bon mot de passe d'une personne retirée de l'annuaire après s'être connectée"
    ),
}
EXCHANGES = (
    ("password_grant", "Le mot de passe et le bon code"),
    ("grant_without_second_factor", "Le mot de passe d'une personne sans second facteur"),
)


def entropy(length: int, kinds: Iterable[str]) -> float:
    """The entropy, in bits, of a password of this length drawn from these kinds of characters."""
    return length * math.log2(sum(ALPHABETS[kind] for kind in kinds))


def _yes(answer: object) -> str:
    return "oui" if answer else "non"


def _table(head: tuple[str, ...], rows: Iterable[tuple[str, ...]]) -> list[str]:
    return [
        "| " + " | ".join(head) + " |",
        "| " + " | ".join("---" for _ in head) + " |",
        *("| " + " | ".join(row) + " |" for row in rows),
    ]


def _decimal(number: float) -> str:
    return f"{number:.1f}".replace(".", ",")


def _directory(trial: Mapping[str, Any]) -> list[str]:
    """What people of the establishment's directory met, and what reached the directory."""
    tries, checked = trial["tries"], trial["checked"]
    certificate = trial["certificate"]
    asked_for_one = (
        "non essayé."
        if certificate is None
        else f"statut {certificate}, certificat délivré : {_yes(certificate == SIGNED)}."
    )
    return [
        "## Personnes de l'annuaire de l'établissement",
        "",
        "Trois personnes fictives ont été créées dans l'annuaire de l'établissement pour "
        "l'essai, puis retirées : une que l'annuaire autorise sur la plateforme, une autre qu'il "
        "autorise et qui se trompe de mot de passe, une qu'il n'autorise pas. Elles se présentent "
        "depuis un poste de travail, comme dans un navigateur.",
        "",
        *_table(
            ("Ce qui est présenté", "Ce que le fournisseur demande ensuite", "Session ouverte"),
            (
                (
                    said,
                    ASKED.get(tries[step]["asked"], OTHER) if step in tries else "non essayé",
                    _yes(tries[step]["opened"]) if step in tries else "non essayé",
                )
                for step, said in DIRECTORY_ATTEMPTS.items()
            ),
        ),
        "",
        f"Pour {trial['failures']} mots de passe faux suivis du bon, l'annuaire a vérifié "
        f"{checked.get('mistaken', 0)} mots de passe ; le fournisseur ferme le compte au bout de "
        f"{FAILURES_BEFORE_CLOSING} échecs et ne l'interroge plus ensuite. L'annuaire n'a "
        "vérifié aucun mot de passe de la personne qu'il n'autorise pas : "
        f"{_yes(not checked.get('outside'))}.",
        "",
        "Une personne de l'annuaire, une fois connectée, demande à l'autorité de la plateforme un "
        f"certificat d'administration : {asked_for_one}",
        "",
    ]


def render_sign_in_report(
    provider: str,
    trial: Mapping[str, Any],
    settings: Mapping[str, Any],
    *,
    observed_at: datetime,
    directory: Mapping[str, Any] | None = None,
) -> str:
    """The trial of one site's identity provider, as its own host reported it."""
    closed = trial["closing"]["closed"]
    states = ", ".join("fermé" if state else "ouvert" for state in closed)
    after = trial["closing"]["then"]
    stored = trial["stored"]
    lines = [
        "# Relevé de l'essai d'authentification",
        "",
        f"Le fournisseur d'identité de `{provider}` a été essayé le "
        f"{observed_at:%Y-%m-%d à %H:%M} UTC avec deux personnes fictives, sans habilitation, "
        "créées pour l'essai puis supprimées : l'une a un mot de passe et une application "
        "d'authentification, l'autre un mot de passe seul. Elles se présentent par un client "
        "créé pour l'essai, autorisé à tout ce qu'un client peut demander.",
        "",
        "## Ouverture de session",
        "",
        *_table(
            ("Ce qui est présenté", "Ce que le fournisseur demande ensuite", "Session ouverte"),
            (
                (said, ASKED.get(trial[step]["asked"], OTHER), _yes(trial[step]["opened"]))
                for step, said in ATTEMPTS
            ),
        ),
        "",
        "Une session est dite ouverte quand un jeton est remis, aussitôt ou au même navigateur "
        "qui se présente à nouveau.",
        "",
        "## Jeton demandé contre un mot de passe",
        "",
        *_table(
            ("Ce que le client remet", "Réponse du fournisseur", "Jeton remis"),
            (
                (said, f"statut {trial[step]['status']}", _yes(trial[step]["token"]))
                for step, said in EXCHANGES
            ),
        ),
        "",
        "## Mots de passe",
        "",
        f"Politique en place : `{settings['passwordPolicy']}`.",
        "",
        *_table(
            ("Mot de passe proposé", "Entropie", "Accepté"),
            (
                (
                    f"{tried['shape']['length']} caractères "
                    f"({', '.join(KINDS[kind] for kind in tried['shape']['kinds'])})",
                    f"{_decimal(entropy(tried['shape']['length'], tried['shape']['kinds']))} bits",
                    "non vérifié" if tried["taken"] is None else _yes(tried["taken"]),
                )
                for tried in trial["passwords"]
            ),
        ),
        "",
        f"Après chacun de {len(closed)} échecs consécutifs, le compte est : {states}. "
        f"Le bon mot de passe ouvre ensuite une session : {_yes(after['opened'])} "
        f"(le fournisseur demande {ASKED.get(after['asked'], OTHER)}). "
        f"Un compte fermé se rouvre seul après {settings['waitIncrementSeconds']} secondes.",
        "",
    ]
    common = trial.get("common_passwords") or []
    if common:
        lines += [
            "### Mots de passe couramment utilisés",
            "",
            *_table(
                ("Mot de passe de la liste", "Accepté"),
                (
                    (
                        tried["password"],
                        "non vérifié" if tried["taken"] is None else _yes(tried["taken"]),
                    )
                    for tried in common
                ),
            ),
            "",
        ]
    temporary = trial.get("temporary_password")
    if temporary and "refused" not in temporary:
        lines += [
            "### Mot de passe temporaire",
            "",
            f"Après présentation du mot de passe temporaire et du code, le fournisseur demande "
            f"{ASKED.get(temporary['asked'], OTHER)} ; une session s'ouvre : "
            f"{_yes(temporary['opened'])}.",
            "",
        ]
    renewal = trial.get("renewal") or {}
    if renewal.get("made"):
        lines += [
            "### Renouvellement des comptes d'administration",
            "",
            f"Un compte privilégié dont le mot de passe a été vieilli de plus d'un an se voit "
            f"imposer `UPDATE_PASSWORD` : "
            f"{_yes('UPDATE_PASSWORD' in (renewal.get('after') or []))}.",
            "",
        ]
    if stored is None:
        lines.append("La forme sous laquelle un mot de passe est conservé n'a pas pu être lue.")
    else:
        lines.append(
            f"Un mot de passe est conservé transformé par `{stored['function']}`, avec un sel de "
            f"{stored['salt_bits']} bits ; le mot de passe lui-même figure dans ce qui est "
            f"conservé : {_yes(stored['in_clear'])}."
        )
    lines.append("")
    if directory is not None:
        lines += ["", *_directory(directory)]
    return "\n".join(lines)
