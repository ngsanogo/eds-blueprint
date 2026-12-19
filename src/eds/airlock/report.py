"""What goes with an export: what was checked, what was found, and who let it out.

The report is in French, like everything an auditor reads. It is made from
the register, which holds no cell of the file, and says what the checks
cannot see: it never says that a file is anonymous.
"""

from __future__ import annotations

from datetime import datetime
from functools import cache
from importlib import resources
from zoneinfo import ZoneInfo

import yaml

from eds.airlock.exports import Check, Export
from eds.compliance.model import Model
from eds.french import french, set_in_french

PARIS = ZoneInfo("Europe/Paris")


class CheckText(Model):
    looks_for: str
    found: str


class Texts(Model):
    checks: dict[Check, CheckText]
    unseen: tuple[str, ...]


@cache
def texts() -> Texts:
    read = resources.files("eds.airlock").joinpath("texts.yaml").read_text("utf-8")
    return Texts.model_validate(set_in_french(yaml.safe_load(read)))


def _moment(at: datetime) -> str:
    return f"{at.astimezone(PARIS):%d/%m/%Y à %H:%M}"


def _line(text: str, **held: object) -> str:
    """One line of French. What a person typed goes in it as they typed it."""
    return french(text).format(**held)


def _decision(export: Export) -> list[str]:
    if export.decided_by is None or export.decided_at is None:
        return [_line("Personne n'a encore décidé de cet export.")]
    said = [
        _line(
            "Cet export a été {verb} par {who} le {at}.",
            verb="accepté" if export.accepted else "refusé",
            who=export.decided_by,
            at=_moment(export.decided_at),
        )
    ]
    if export.accepted and export.refused_for:
        said.append(_line("Les contrôles automatiques l'avaient mis en quarantaine."))
    if export.comment is not None:
        # One paragraph, whatever was typed.
        said.append(_line("Motif : {why}", why=" ".join(export.comment.split())))
    return said


def report(export: Export) -> str:
    """The re-identification risk report of an export, in Markdown."""
    counts = ", ".join(str(rank) for rank in export.counts)
    lines = [
        _line(
            "# Export n° {number} : rapport de risque de ré-identification", number=export.number
        ),
        "",
        _line("- Projet : {project}", project=export.project),
        _line("- Fichier : {name}", name=export.name),
        _line(
            "- Demandé par {who} le {at}", who=export.requested_by, at=_moment(export.requested_at)
        ),
        _line("- Lignes : {lines}", lines=export.lines),
        _line(
            "- Rang des colonnes d'effectif, selon le demandeur : {counts}",
            counts=counts or "aucune",
        ),
        _line("- Empreinte SHA-256 du fichier : {digest}", digest=export.digest.hex()),
        "",
        _line("## Contrôles automatiques"),
        "",
    ]
    for check, text in texts().checks.items():
        lines.append(
            _line(
                "- {looks_for} : {outcome}",
                looks_for=text.looks_for,
                outcome=text.found if check in export.refused_for else "rien trouvé.",
            )
        )
    lines += [
        "",
        _line(
            "Ces contrôles ne suffisent pas à établir que le fichier est anonyme. "
            "Ils ne voient pas ceci :"
        ),
        "",
        *(f"- {one}" for one in texts().unseen),
        "",
        _line("## Décision"),
        "",
        *_decision(export),
        "",
    ]
    return "\n".join(lines)
