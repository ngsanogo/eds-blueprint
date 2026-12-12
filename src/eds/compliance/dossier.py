"""The audit dossier: the registry answered point by point, for a reader who
will not read the code.

It is written in French, in the check-list's own vocabulary. It reports what
the proofs and the site's declarations establish, and pronounces no
conformity: only the data controller declares one. It is not a validation by
a data-protection officer, and the project is independent of the regulator.
Every file of the dossier says so, because any of them can be read alone.

What a point says the platform does is kept apart from what it is meant to
do: the second is written under a heading that says it is neither delivered
nor proven.

A dossier built from the lab's evidence is a demonstration. Every file says
that it describes the container lab and no establishment, and an answer the
lab gave is written "Vrai (lab)", never as a site's "Vrai".
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from jinja2 import Environment, PackageLoader, StrictUndefined

from eds.compliance.assessment import (
    Answer,
    PointAssessment,
    ProofStatus,
    assess,
    labelled,
)
from eds.compliance.evidence import EvidenceRun, Target
from eds.compliance.model import (
    Evidence,
    EvidenceKind,
    Export,
    Origin,
    Point,
    PointType,
    ProofScope,
    State,
)
from eds.compliance.registry import Registry
from eds.compliance.site import Site

TYPE_LABELS = {
    PointType.TECHNICAL: "Technique",
    PointType.MIXED: "Mixte",
    PointType.ORGANISATIONAL: "Organisationnel",
}
SCOPE_LABELS = {ProofScope.PRODUCT: "produit", ProofScope.DEPLOYMENT: "déploiement"}
EVIDENCE_LABELS = {
    EvidenceKind.CONFIG_EXPORT: "Export de configuration",
    EvidenceKind.SCAN_REPORT: "Rapport de scan",
    EvidenceKind.GENERATED_REPORT: "Rapport généré par la plateforme",
    EvidenceKind.SITE_DOCUMENT: "Document de l'établissement",
    EvidenceKind.SITE_ATTESTATION: "Attestation de l'établissement",
}
EXPORT_FOLDERS = {
    Export.FLOW_MATRIX: "pieces/matrice-de-flux",
    Export.HOST_RULESETS: "pieces/regles-de-filtrage",
    Export.TLS_PARAMETERS: "pieces/parametres-tls",
    Export.SIGN_IN_TRIAL: "pieces/essai-d-authentification",
    Export.TRACE_REVIEW: "pieces/controle-des-traces",
    Export.ENTITLEMENT_PROFILES: "pieces/profils-d-habilitation",
    Export.DATA_DICTIONARY: "pieces/dictionnaire-des-donnees",
    Export.SOURCE_CATALOGUE: "pieces/catalogue-des-sources",
}
# How to obtain a piece that is not attached; `eds audit` always attaches the others.
NOT_ATTACHED = {
    Origin.INVENTORY: (
        "non jointe : relancer `eds audit` avec l'inventaire du site (`--inventory`)"
    ),
    Origin.SOURCES: (
        "non jointe : relancer `eds audit` avec le catalogue des sources du site (`--sources`)"
    ),
    Origin.PROOFS: "non jointe : elle vient des preuves de déploiement du site (`--evidence`)",
}
STATE_LABELS = {
    State.DELIVERED: "Livré",
    State.PARTIAL: "Livré en partie",
    State.PLANNED: "Prévu, non livré",
    State.SITE: "Établissement seul",
}
TARGET_LABELS = {
    Target.CODE: "le code du produit",
    Target.LAB: "le laboratoire de conteneurs",
    Target.SITE: "l'installation de l'établissement",
}

# What every file of the dossier tells its reader, whichever file is read alone.
RESERVE = (
    "Ce dossier est produit automatiquement à partir des preuves exécutées et des "
    "déclarations de l'établissement. Il rapporte ce qu'elles établissent. Il ne vaut ni "
    "validation par le délégué à la protection des données, ni avis juridique, ni "
    "déclaration de conformité : seul le responsable de traitement peut déclarer sa "
    "conformité à la CNIL."
)
INDEPENDENCE = (
    "EDS Blueprint est un projet indépendant. Ni ce logiciel ni ce dossier ne sont émis, "
    "relus ou approuvés par la CNIL, par l'ANSSI ou par un autre organisme public. Les "
    "critères repris ici sont des reformulations du projet : le texte du référentiel et de "
    "sa check-list est celui de la CNIL, et lui seul fait foi."
)
# Added in front of the two others when a proof was observed on the lab.
DEMONSTRATION = (
    "Dossier de démonstration. Ses preuves de déploiement ont été exécutées sur le "
    "laboratoire de conteneurs du projet, et non sur l'installation d'un établissement. "
    "Les réponses suivies de « (lab) » décrivent ce laboratoire : elles ne disent rien "
    "d'aucun établissement et ne se reportent dans aucune check-list."
)
DEMONSTRATION_BANNER = (
    "Démonstration sur le laboratoire de conteneurs : ce dossier ne dit rien d'aucun établissement."
)

# The headings a point's texts are written under: what is done, what is meant, what is left.
DELIVERED_HEADING = "Ce que fait la plateforme"
PLANNED_HEADING = "Réponse prévue — non livrée, non prouvée"
ESTABLISHMENT_HEADING = "Ce qui revient à l'établissement"

READING = (
    "« Vrai » et « N/A » rapportent ce que les preuves exécutées et les déclarations de "
    "l'établissement établissent ; « À établir » signale un point que ni les unes ni les "
    "autres n'établissent encore. Aucune de ces réponses n'est une déclaration de conformité."
)
READING_LAB = (
    "« (lab) » suit une réponse tirée d'une preuve exécutée sur le laboratoire de "
    "conteneurs : elle décrit ce laboratoire, jamais un établissement."
)
DELIVERY_READING = (
    "La livraison dit ce que le produit contient aujourd'hui. « Livré » : chaque preuve du "
    "point a son test. « Livré en partie » : certaines preuves attendent encore le leur. "
    "« Prévu, non livré » : aucune preuve n'a de test, et ce que le dossier en dit est une "
    "intention du projet, pas un fait. « Établissement seul » : le point ne dépend que de "
    "l'établissement. Un point prévu ou livré en partie n'est jamais « Vrai »."
)
MANIFEST_NOTE = (
    "l'empreinte SHA-256 de chaque fichier. Elle révèle une altération accidentelle, rien "
    "de plus : le manifeste n'est pas signé et se recalcule avec le dossier"
)
RUNS_NOTE = (
    "Un relevé de preuves n'est pas signé : il rapporte ce qu'a obtenu la personne qui a "
    "exécuté les preuves."
)


ANSWER_KEYS = {
    Answer.TRUE: "vrai",
    Answer.FALSE: "faux",
    Answer.NA: "na",
    Answer.PENDING: "a-etablir",
}
STATUS_KEYS = {
    ProofStatus.PASSED: "reussie",
    ProofStatus.FAILED: "echec",
    ProofStatus.SKIPPED: "attente",
    ProofStatus.MISSING: "attente",
    ProofStatus.PLANNED: "a-venir",
}
MONTHS = [
    "janvier",
    "février",
    "mars",
    "avril",
    "mai",
    "juin",
    "juillet",
    "août",
    "septembre",
    "octobre",
    "novembre",
    "décembre",
]


class DossierError(Exception):
    """The dossier cannot be written where it was asked."""


@dataclass(frozen=True)
class Dossier:
    registry: Registry
    site: Site | None
    runs: tuple[EvidenceRun, ...]
    assessments: tuple[PointAssessment, ...]
    generated_at: datetime
    product_version: str
    # What the platform exported for this site: file name and content, by export.
    exports: Mapping[Export, Mapping[str, str]]

    @property
    def demonstration(self) -> bool:
        """Whether the lab was observed: the dossier then describes no establishment."""
        return any(run.target is Target.LAB for run in self.runs)

    @property
    def title(self) -> str:
        return "Dossier de démonstration" if self.demonstration else "Dossier de preuves"

    @property
    def notices(self) -> tuple[str, ...]:
        """What every file says before anything else."""
        return ((DEMONSTRATION,) if self.demonstration else ()) + (RESERVE, INDEPENDENCE)

    @property
    def establishment(self) -> str:
        if self.demonstration:
            return "aucun (laboratoire de conteneurs)"
        return self.site.name if self.site is not None else "non renseigné"

    def attached(self, evidence: Evidence) -> list[str]:
        """The dossier's files that are this piece; none when it was not exported."""
        if evidence.export is None:
            return []
        folder = EXPORT_FOLDERS[evidence.export]
        return [f"{folder}/{name}" for name in sorted(self.exports.get(evidence.export, {}))]


def build_dossier(
    registry: Registry,
    runs: list[EvidenceRun],
    site: Site | None,
    *,
    generated_at: datetime,
    product_version: str,
    exports: Mapping[Export, Mapping[str, str]] | None = None,
) -> Dossier:
    """Answer the registry from these runs and declarations.

    Raises `EvidenceError` when they would let the lab answer for a site.
    """
    assessments = assess(registry, runs, site)
    attached = {export: dict(files) for export, files in (exports or {}).items()}
    for run in runs:
        for export, report in run.reports.items():
            attached.setdefault(export, {})[f"{run.target.value}.md"] = report
    return Dossier(
        exports=attached,
        registry=registry,
        site=site,
        runs=tuple(sorted(runs, key=lambda run: run.finished_at)),
        assessments=assessments,
        generated_at=generated_at,
        product_version=product_version,
    )


def _cell(text: str) -> str:
    """Text made safe for one cell of a Markdown table."""
    return " ".join(text.split()).replace("|", "\\|")


def _anchor(point_id: str) -> str:
    return "point-" + "".join(char if char.isalnum() else "-" for char in point_id.lower())


def _stamp(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


def _date(day: date) -> str:
    first = "1er" if day.day == 1 else str(day.day)
    return f"{first} {MONTHS[day.month - 1]} {day.year}"


def _heading(dossier: Dossier, title: str) -> list[str]:
    """The top of a Markdown file: its title, then what every file says."""
    lines = [f"# {title}", ""]
    for notice in dossier.notices:
        lines += [f"> {notice}", ">"]
    return [*lines[:-1], ""]


def _columns(dossier: Dossier) -> list[tuple[Answer, bool]]:
    """The answers a summary counts: the lab's are counted apart, never with a site's."""
    given = {(item.answer, item.on_lab) for item in dossier.assessments}
    columns = []
    for answer in Answer:
        settled = answer is not Answer.PENDING
        if not (dossier.demonstration and settled) or (answer, False) in given:
            columns.append((answer, False))
        if dossier.demonstration and settled:
            columns.append((answer, True))
    return columns


def _adoption(dossier: Dossier) -> str:
    framework = dossier.registry.framework
    return f"{framework.publisher}, {framework.adopted_by} du {_date(framework.adopted_on)}"


def _delivery(point: Point) -> str:
    """What is delivered of a point, with the count that shows it."""
    label = STATE_LABELS[point.state]
    if point.state is State.SITE:
        return label
    written = sum(proof.test is not None for proof in point.proofs)
    return f"{label} (preuves ayant un test : {written} sur {len(point.proofs)})"


def _texts(point: Point) -> list[tuple[str, str]]:
    """A point's texts, each under the heading that says what it is worth."""
    texts = [
        (DELIVERED_HEADING, point.response),
        (PLANNED_HEADING, point.planned),
        (ESTABLISHMENT_HEADING, point.establishment),
    ]
    return [(heading, text) for heading, text in texts if text is not None]


def render_index(dossier: Dossier) -> str:
    framework = dossier.registry.framework
    columns = _columns(dossier)
    counts = Counter((item.point.type, item.answer, item.on_lab) for item in dossier.assessments)
    states = Counter(item.point.state for item in dossier.assessments)
    lines = [
        *_heading(dossier, dossier.title),
        f"- Référentiel : {framework.title} ({_adoption(dossier)})",
        f"- Texte du référentiel : <{framework.reference_url}>",
        f"- Check-list : <{framework.checklist_url}>, publiée le "
        f"{_date(framework.checklist_published_on)}, lue le "
        f"{_date(framework.checklist_consulted_on)} pour en reformuler les critères",
        f"- Établissement : {dossier.establishment}",
        f"- Version d'EDS Blueprint : {dossier.product_version}",
        f"- Généré le : {_stamp(dossier.generated_at)}",
        "",
        "## Synthèse",
        "",
        "| Type de point | "
        + " | ".join(labelled(answer, on_lab=on_lab) for answer, on_lab in columns)
        + " | Total |",
        "| --- | " + " | ".join("---:" for _ in columns) + " | ---: |",
    ]
    for point_type in PointType:
        row = [counts[(point_type, answer, on_lab)] for answer, on_lab in columns]
        cells = " | ".join(str(value) for value in row)
        lines.append(f"| {TYPE_LABELS[point_type]} | {cells} | {sum(row)} |")
    totals = [
        sum(counts[(point_type, answer, on_lab)] for point_type in PointType)
        for answer, on_lab in columns
    ]
    lines.append(
        "| **Total** | "
        + " | ".join(f"**{value}**" for value in totals)
        + f" | **{sum(totals)}** |"
    )
    lines += ["", READING + (f" {READING_LAB}" if dossier.demonstration else "")]
    lines += [
        "",
        "## Ce que le produit livre",
        "",
        "| Livraison | Points |",
        "| --- | ---: |",
        *(f"| {STATE_LABELS[state]} | {states[state]} |" for state in State),
        "",
        DELIVERY_READING,
        "",
        "## Relevés de preuves pris en compte",
        "",
    ]
    if dossier.runs:
        lines += [
            "| Fichier | Ce qui a été observé | Version | Révision | Fin d'exécution | Tests |",
            "| --- | --- | --- | --- | --- | ---: |",
        ]
        for name, run in _run_files(dossier):
            lines.append(
                f"| `{name}` | {TARGET_LABELS[run.target]} "
                f"| {run.product_version} | `{run.revision or 'inconnue'}` "
                f"| {_stamp(run.finished_at)} | {len(run.outcomes)} |"
            )
        lines += ["", RUNS_NOTE]
    else:
        lines.append("Aucun relevé de preuves n'a été fourni.")
    lines += [
        "",
        "## Contenu",
        "",
        "- [`index.html`](index.html) : le dossier en une page, à ouvrir dans un navigateur",
        "- [`matrice.md`](matrice.md) : la check-list, point par point",
        "- [`matrice.csv`](matrice.csv) : la même matrice, pour un tableur",
        "- [`ecarts.md`](ecarts.md) : les points qui ne sont ni « Vrai » ni « N/A »",
        "- [`fiches.md`](fiches.md) : le détail de chaque point (preuves, pièces attendues)",
        "- [`dossier.json`](dossier.json) : l'ensemble, lisible par un programme",
        "- `preuves/` : les relevés de preuves, tels que fournis",
        f"- `MANIFEST.sha256` : {MANIFEST_NOTE}",
        "",
    ]
    return "\n".join(lines)


def render_matrix(dossier: Dossier) -> str:
    registry = dossier.registry
    by_section: dict[str, list[PointAssessment]] = {}
    for item in dossier.assessments:
        by_section.setdefault(item.point.section, []).append(item)
    lines = _heading(dossier, "Matrice de la check-list")
    for section in registry.framework.sections:
        lines += [
            f"## {section.title}",
            "",
            "| Point | Critère | Réponse | Raison ou justification | Type | Livraison "
            "| Composant |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
        for item in by_section.get(section.id, []):
            point = item.point
            component = registry.components[point.component].label
            lines.append(
                f"| [{point.id}](fiches.md#{_anchor(point.id)}) | {_cell(point.criterion)} "
                f"| **{item.label}** | {_cell(' ; '.join(item.reasons))} "
                f"| {TYPE_LABELS[point.type]} | {STATE_LABELS[point.state]} "
                f"| {_cell(component)} |"
            )
        lines.append("")
    return "\n".join(lines)


def render_csv(dossier: Dossier) -> str:
    """The matrix for a spreadsheet.

    The notices travel in a column: a comment line would break every reader of
    the format, and a line of their own would be lost at the first sort.
    """
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(
        [
            "point",
            "section",
            "critere",
            "reponse",
            "raison_ou_justification",
            "type",
            "livraison",
            "composant",
            "preuves_reussies",
            "preuves_total",
            "reserve",
        ]
    )
    reserve = " ".join(dossier.notices)
    for item in dossier.assessments:
        point = item.point
        passed = sum(result.status is ProofStatus.PASSED for result in item.proofs)
        writer.writerow(
            [
                point.id,
                point.section,
                point.criterion,
                item.label,
                " ; ".join(item.reasons),
                TYPE_LABELS[point.type],
                STATE_LABELS[point.state],
                dossier.registry.components[point.component].label,
                passed,
                len(item.proofs),
                reserve,
            ]
        )
    return buffer.getvalue()


def render_gaps(dossier: Dossier) -> str:
    lines = _heading(dossier, "Écarts")
    found = False
    for answer, on_lab in _columns(dossier):
        if answer.established:
            continue
        items = [
            item for item in dossier.assessments if item.answer is answer and item.on_lab is on_lab
        ]
        if not items:
            continue
        found = True
        lines += [f"## Points « {labelled(answer, on_lab=on_lab)} »", ""]
        for item in items:
            point = item.point
            lines.append(
                f"- **[{point.id}](fiches.md#{_anchor(point.id)})** — {point.title} "
                f"({STATE_LABELS[point.state].lower()})"
            )
            lines += [f"  - {reason}" for reason in item.reasons]
        lines.append("")
    if not found:
        lines += [
            "Aucun écart : les preuves et les déclarations fournies établissent chaque point "
            "(« Vrai » ou « N/A »).",
            "",
        ]
    return "\n".join(lines)


def render_sheets(dossier: Dossier) -> str:
    registry = dossier.registry
    run_names = {id(run): name for name, run in _run_files(dossier)}
    lines = _heading(dossier, "Fiches par point")
    for item in dossier.assessments:
        point = item.point
        lines += [
            f'<a id="{_anchor(point.id)}"></a>',
            "",
            f"## {point.id} — {point.title}",
            "",
            f"- Critère : {point.criterion}",
            f"- Réponse : **{item.label}**",
            f"- Type : {TYPE_LABELS[point.type]}",
            f"- Livraison : {_delivery(point)}",
            f"- Composant : {registry.components[point.component].label}",
            f"- Check-list : page {point.checklist_page}",
            "",
        ]
        for heading, text in _texts(point):
            lines += [f"**{heading}**", "", text, ""]
        if item.reasons:
            heading = "Motif" if item.answer is Answer.NA else "Ce qui manque"
            lines += [f"**{heading}**", ""]
            lines += [f"- {reason}" for reason in item.reasons]
            lines.append("")
        if item.proofs:
            lines += [
                "| Preuve | Portée | État | Test | Relevé |",
                "| --- | --- | --- | --- | --- |",
            ]
            for result in item.proofs:
                proof = result.proof
                test = f"`{proof.test}`" if proof.test is not None else ""
                run = f"`{run_names[id(result.run)]}`" if result.run is not None else ""
                lines.append(
                    f"| {_cell(proof.claim)} | {SCOPE_LABELS[proof.scope]} "
                    f"| {result.status.value} | {test} | {run} |"
                )
            lines.append("")
        if point.evidence:
            lines += ["**Pièces attendues**", ""]
            for evidence in point.evidence:
                line = f"- {EVIDENCE_LABELS[evidence.kind]} : {evidence.description}"
                files = dossier.attached(evidence)
                if files:
                    line += " (jointe : " + ", ".join(f"`{name}`" for name in files) + ")"
                elif evidence.export is not None and evidence.export.origin in NOT_ATTACHED:
                    line += f" ({NOT_ATTACHED[evidence.export.origin]})"
                lines.append(line)
            lines.append("")
        declaration = dossier.site.declarations.get(point.id) if dossier.site else None
        if declaration is not None:
            lines += ["**Déclaration de l'établissement**", ""]
            lines.append(f"- Réponse déclarée : {declaration.answer.value}")
            if declaration.justification is not None:
                lines.append(f"- Justification : {declaration.justification}")
            if declaration.attested_by is not None:
                lines.append(
                    f"- Attestée par : {declaration.attested_by}, le {declaration.attested_on}"
                )
            lines += [f"- Pièce : `{document}`" for document in declaration.documents]
            lines.append("")
    return "\n".join(lines)


def render_json(dossier: Dossier) -> str:
    run_names = {id(run): name for name, run in _run_files(dossier)}
    points: list[dict[str, Any]] = []
    for item in dossier.assessments:
        point = item.point
        declaration = dossier.site.declarations.get(point.id) if dossier.site else None
        points.append(
            {
                "id": point.id,
                "section": point.section,
                "title": point.title,
                "criterion": point.criterion,
                "type": point.type.value,
                "component": point.component,
                # The answer as it is written everywhere: the lab's carries its mark.
                "answer": item.label,
                "on_lab": item.on_lab,
                "reasons": list(item.reasons),
                "state": point.state.value,
                "response": point.response,
                "planned": point.planned,
                "establishment": point.establishment,
                "proofs": [
                    {
                        "id": result.proof.id,
                        "scope": result.proof.scope.value,
                        "claim": result.proof.claim,
                        "test": result.proof.test,
                        "status": result.status.name.lower(),
                        "run": run_names[id(result.run)] if result.run is not None else None,
                    }
                    for result in item.proofs
                ],
                "evidence": [
                    {
                        "kind": evidence.kind.value,
                        "description": evidence.description,
                        "files": dossier.attached(evidence),
                    }
                    for evidence in point.evidence
                ],
                "declaration": declaration.model_dump(mode="json") if declaration else None,
            }
        )
    framework = dossier.registry.framework
    document = {
        "schema_version": 2,
        "title": dossier.title,
        "notices": {
            "demonstration": DEMONSTRATION if dossier.demonstration else None,
            "reserve": RESERVE,
            "independence": INDEPENDENCE,
        },
        "demonstration": dossier.demonstration,
        "generated_at": _stamp(dossier.generated_at),
        "product_version": dossier.product_version,
        "framework": {
            "id": framework.id,
            "title": framework.title,
            "publisher": framework.publisher,
            "adopted_by": framework.adopted_by,
            "adopted_on": framework.adopted_on.isoformat(),
            "reference_url": str(framework.reference_url),
            "checklist_url": str(framework.checklist_url),
            "checklist_consulted_on": framework.checklist_consulted_on.isoformat(),
        },
        "site": dossier.site.name if dossier.site is not None else None,
        "summary": dict(Counter(item.label for item in dossier.assessments)),
        "delivery": dict(Counter(item.point.state.value for item in dossier.assessments)),
        "points": points,
    }
    return json.dumps(document, ensure_ascii=False, indent=2) + "\n"


def _established(answers: list[Answer]) -> int:
    return sum(answer.established for answer in answers)


def _statement(answers: list[Answer], *, demonstration: bool) -> str:
    """The dossier's first sentence: how much of the check-list is established, and where."""
    established, total = _established(answers), len(answers)
    if established == 0:
        said = f"aucun des {total} points n'est encore établi"
    elif established == total:
        said = f"les {total} points sont établis"
    elif established == 1:
        said = f"1 point sur {total} est établi"
    else:
        said = f"{established} points sur {total} sont établis"
    if demonstration:
        return f"Sur le laboratoire, {said}"
    return said[0].upper() + said[1:]


def _short(revision: str | None) -> str:
    """A revision an eye can compare; the page keeps the whole of it as a tooltip."""
    if revision is None:
        return "inconnue"
    commit, _, dirty = revision.partition("-")
    return commit[:12] + (", arbre modifié" if dirty else "")


def _day(moment: datetime) -> str:
    return f"{_date(moment.date())} à {moment:%H:%M}"


def _answer_view(answer: Answer, *, on_lab: bool) -> dict[str, str]:
    """How an answer is named, filtered and drawn on the page."""
    key = ANSWER_KEYS[answer]
    return {
        "label": labelled(answer, on_lab=on_lab),
        "key": f"{key}-lab" if on_lab else key,
        "style": f"{key} lab" if on_lab else key,
    }


def render_html(dossier: Dossier) -> str:
    """The whole dossier as one page that needs nothing but itself to be read."""
    registry = dossier.registry
    framework = registry.framework
    run_names = {id(run): name for name, run in _run_files(dossier)}

    def view(item: PointAssessment) -> dict[str, Any]:
        point = item.point
        declaration = dossier.site.declarations.get(point.id) if dossier.site else None
        return {
            "id": point.id,
            "anchor": _anchor(point.id),
            "title": point.title,
            "criterion": point.criterion,
            "texts": [
                {"heading": heading, "text": text, "planned": heading is PLANNED_HEADING}
                for heading, text in _texts(point)
            ],
            "type": TYPE_LABELS[point.type],
            "type_key": point.type.value,
            "state": STATE_LABELS[point.state],
            "state_key": point.state.value,
            "delivery": _delivery(point),
            "component": registry.components[point.component].label,
            "page": point.checklist_page,
            "answer": _answer_view(item.answer, on_lab=item.on_lab),
            "reasons": item.reasons,
            "reasons_heading": "Motif" if item.answer is Answer.NA else "Ce qui manque",
            "reasons_missing": item.answer is not Answer.NA,
            "proofs": [
                {
                    "claim": result.proof.claim,
                    "test": result.proof.test,
                    "scope": SCOPE_LABELS[result.proof.scope],
                    "status": result.status.value,
                    "status_key": STATUS_KEYS[result.status],
                    "run": run_names[id(result.run)] if result.run is not None else None,
                    "run_label": result.run.target.value if result.run is not None else None,
                }
                for result in item.proofs
            ],
            "evidence": [
                {
                    "kind": EVIDENCE_LABELS[evidence.kind],
                    "description": evidence.description,
                    "files": [
                        {"path": path, "name": path.rsplit("/", 1)[1]}
                        for path in dossier.attached(evidence)
                    ],
                    "origin": evidence.export.origin.value if evidence.export else None,
                }
                for evidence in point.evidence
            ],
            "declaration": declaration,
        }

    sections = []
    for section in framework.sections:
        items = [item for item in dossier.assessments if item.point.section == section.id]
        established = _established([item.answer for item in items])
        sections.append(
            {
                "title": section.title,
                "points": [view(item) for item in items],
                "progress": f"{established} établi{'s' if established > 1 else ''} "
                f"sur {len(items)}",
            }
        )

    answers = Counter((item.answer, item.on_lab) for item in dossier.assessments)
    types = Counter(item.point.type for item in dossier.assessments)
    states = Counter(item.point.state for item in dossier.assessments)
    environment = Environment(
        loader=PackageLoader("eds.compliance"),
        autoescape=True,
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    return environment.get_template("dossier.html").render(
        title=dossier.title,
        framework=framework,
        adoption=_adoption(dossier),
        checklist_dates=f"publiée le {_date(framework.checklist_published_on)}, lue le "
        f"{_date(framework.checklist_consulted_on)}",
        establishment=dossier.establishment,
        site=dossier.site.name if dossier.site is not None else None,
        generated={"iso": _stamp(dossier.generated_at), "text": _day(dossier.generated_at)},
        version=dossier.product_version,
        notices=dossier.notices,
        banner=DEMONSTRATION_BANNER if dossier.demonstration else None,
        reading=[READING, *([READING_LAB] if dossier.demonstration else []), DELIVERY_READING],
        manifest_note=MANIFEST_NOTE,
        runs_note=RUNS_NOTE,
        statement=_statement(
            [item.answer for item in dossier.assessments], demonstration=dossier.demonstration
        ),
        total=len(dossier.assessments),
        sections=sections,
        answers=[
            {**_answer_view(answer, on_lab=on_lab), "count": answers[(answer, on_lab)]}
            for answer, on_lab in _columns(dossier)
        ],
        types=[
            {"key": kind.value, "label": TYPE_LABELS[kind], "count": types[kind]}
            for kind in PointType
        ],
        states=[
            {"key": state.value, "label": STATE_LABELS[state], "count": states[state]}
            for state in State
        ],
        runs=[
            {
                "file": name,
                "observed": TARGET_LABELS[run.target],
                "version": run.product_version,
                "revision": run.revision or "inconnue",
                "revision_short": _short(run.revision),
                "finished": _day(run.finished_at),
                "tests": len(run.outcomes),
            }
            for name, run in _run_files(dossier)
        ],
    )


def _run_files(dossier: Dossier) -> list[tuple[str, EvidenceRun]]:
    """The name each evidence run takes under ``preuves/``: its rank, and what it observed."""
    return [
        (f"preuves/{index:02d}-{run.target.value}.json", run)
        for index, run in enumerate(dossier.runs, start=1)
    ]


def write_dossier(dossier: Dossier, out: Path) -> list[Path]:
    """Write the dossier into `out`, which must not hold anything yet."""
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise DossierError(f"{out}: already exists and is not an empty directory")
    files: dict[str, str] = {
        "index.html": render_html(dossier),
        "index.md": render_index(dossier),
        "matrice.md": render_matrix(dossier),
        "matrice.csv": render_csv(dossier),
        "ecarts.md": render_gaps(dossier),
        "fiches.md": render_sheets(dossier),
        "dossier.json": render_json(dossier),
    }
    for name, run in _run_files(dossier):
        files[name] = run.model_dump_json(indent=2) + "\n"
    for export, exported in dossier.exports.items():
        for name, content in exported.items():
            files[f"{EXPORT_FOLDERS[export]}/{name}"] = content

    written = []
    manifest = []
    for name, content in sorted(files.items()):
        path = out / name
        path.parent.mkdir(parents=True, exist_ok=True)
        data = content.encode("utf-8")
        path.write_bytes(data)
        manifest.append(f"{hashlib.sha256(data).hexdigest()}  {name}")
        written.append(path)
    manifest_path = out / "MANIFEST.sha256"
    manifest_path.write_text("\n".join(manifest) + "\n", encoding="utf-8")
    written.append(manifest_path)
    return written
