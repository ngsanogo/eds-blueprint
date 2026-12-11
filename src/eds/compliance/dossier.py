"""The audit dossier: the registry answered point by point, for a reader who
will not read the code.

It is written in French, in the check-list's own vocabulary. It reports what
the proofs and the site's declarations establish; it is not a validation by a
data-protection officer, and it says so on its first page.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from jinja2 import Environment, PackageLoader, StrictUndefined

from eds.compliance.assessment import Answer, PointAssessment, ProofStatus, assess
from eds.compliance.evidence import EvidenceRun
from eds.compliance.model import (
    Evidence,
    EvidenceKind,
    Export,
    Origin,
    PointType,
    ProofScope,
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
    Export.ENTITLEMENT_PROFILES: "pieces/profils-d-habilitation",
}
# How to obtain a piece that is not attached; `eds audit` always attaches the others.
NOT_ATTACHED = {
    Origin.INVENTORY: (
        "non jointe : relancer `eds audit` avec l'inventaire du site (`--inventory`)"
    ),
    Origin.PROOFS: "non jointe : elle vient des preuves de déploiement du site (`--evidence`)",
}
DISCLAIMER = (
    "Ce dossier est produit automatiquement à partir des preuves exécutées et des "
    "déclarations de l'établissement. Il ne vaut ni validation par le délégué à la "
    "protection des données, ni avis juridique, ni déclaration de conformité : seul le "
    "responsable de traitement peut déclarer sa conformité à la CNIL."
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
    attached = {export: dict(files) for export, files in (exports or {}).items()}
    for run in runs:
        for export, report in run.reports.items():
            attached.setdefault(export, {})[f"{run.target}.md"] = report
    return Dossier(
        exports=attached,
        registry=registry,
        site=site,
        runs=tuple(sorted(runs, key=lambda run: run.finished_at)),
        assessments=assess(registry, runs, site),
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


def render_index(dossier: Dossier) -> str:
    framework = dossier.registry.framework
    site_name = dossier.site.name if dossier.site is not None else "non renseigné"
    counts = Counter((item.point.type, item.answer) for item in dossier.assessments)
    lines = [
        "# Dossier de conformité",
        "",
        f"> {DISCLAIMER}",
        "",
        f"- Référentiel : {framework.title} ({framework.publisher}, {framework.version})",
        f"- Check-list : <{framework.checklist_url}>",
        f"- Établissement : {site_name}",
        f"- Version d'EDS Blueprint : {dossier.product_version}",
        f"- Généré le : {_stamp(dossier.generated_at)}",
        "",
        "## Synthèse",
        "",
        "| Type de point | " + " | ".join(answer.value for answer in Answer) + " | Total |",
        "| --- | " + " | ".join("---:" for _ in Answer) + " | ---: |",
    ]
    for point_type in PointType:
        row = [counts[(point_type, answer)] for answer in Answer]
        cells = " | ".join(str(value) for value in row)
        lines.append(f"| {TYPE_LABELS[point_type]} | {cells} | {sum(row)} |")
    totals = [sum(counts[(point_type, answer)] for point_type in PointType) for answer in Answer]
    lines.append(
        "| **Total** | "
        + " | ".join(f"**{value}**" for value in totals)
        + f" | **{sum(totals)}** |"
    )
    lines += [
        "",
        "Un point n'est conforme que s'il est « Vrai » ou « N/A ». « À établir » signale un "
        "point que ni les preuves ni les déclarations fournies n'établissent encore.",
        "",
        "## Relevés de preuves pris en compte",
        "",
    ]
    if dossier.runs:
        lines += [
            "| Fichier | Portée | Cible | Version | Révision | Fin d'exécution | Tests |",
            "| --- | --- | --- | --- | --- | --- | ---: |",
        ]
        for name, run in _run_files(dossier):
            lines.append(
                f"| `{name}` | {SCOPE_LABELS[run.scope]} | {_cell(run.target)} "
                f"| {run.product_version} | `{run.revision or 'inconnue'}` "
                f"| {_stamp(run.finished_at)} | {len(run.outcomes)} |"
            )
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
        "- `MANIFEST.sha256` : l'empreinte de chaque fichier du dossier",
        "",
    ]
    return "\n".join(lines)


def render_matrix(dossier: Dossier) -> str:
    registry = dossier.registry
    by_section: dict[str, list[PointAssessment]] = {}
    for item in dossier.assessments:
        by_section.setdefault(item.point.section, []).append(item)
    lines = ["# Matrice de conformité", ""]
    for section in registry.framework.sections:
        lines += [
            f"## {section.title}",
            "",
            "| Point | Critère | Réponse | Raison ou justification | Type | Composant |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        for item in by_section.get(section.id, []):
            point = item.point
            component = registry.components[point.component].label
            lines.append(
                f"| [{point.id}](fiches.md#{_anchor(point.id)}) | {_cell(point.criterion)} "
                f"| **{item.answer.value}** | {_cell(' ; '.join(item.reasons))} "
                f"| {TYPE_LABELS[point.type]} | {_cell(component)} |"
            )
        lines.append("")
    return "\n".join(lines)


def render_csv(dossier: Dossier) -> str:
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
            "composant",
            "preuves_reussies",
            "preuves_total",
        ]
    )
    for item in dossier.assessments:
        point = item.point
        passed = sum(result.status is ProofStatus.PASSED for result in item.proofs)
        writer.writerow(
            [
                point.id,
                point.section,
                point.criterion,
                item.answer.value,
                " ; ".join(item.reasons),
                TYPE_LABELS[point.type],
                dossier.registry.components[point.component].label,
                passed,
                len(item.proofs),
            ]
        )
    return buffer.getvalue()


def render_gaps(dossier: Dossier) -> str:
    lines = ["# Écarts", ""]
    found = False
    for answer, heading in (
        (Answer.FALSE, "Points non conformes (« Faux »)"),
        (Answer.PENDING, "Points à établir"),
    ):
        items = [item for item in dossier.assessments if item.answer is answer]
        if not items:
            continue
        found = True
        lines += [f"## {heading}", ""]
        for item in items:
            point = item.point
            lines.append(f"- **[{point.id}](fiches.md#{_anchor(point.id)})** — {point.title}")
            lines += [f"  - {reason}" for reason in item.reasons]
        lines.append("")
    if not found:
        lines += ["Aucun écart : chaque point est « Vrai » ou « N/A ».", ""]
    return "\n".join(lines)


def render_sheets(dossier: Dossier) -> str:
    registry = dossier.registry
    run_names = {id(run): name for name, run in _run_files(dossier)}
    lines = ["# Fiches par point", ""]
    for item in dossier.assessments:
        point = item.point
        lines += [
            f'<a id="{_anchor(point.id)}"></a>',
            "",
            f"## {point.id} — {point.title}",
            "",
            f"- Critère : {point.criterion}",
            f"- Réponse : **{item.answer.value}**",
            f"- Type : {TYPE_LABELS[point.type]}",
            f"- Composant : {registry.components[point.component].label}",
            f"- Check-list : page {point.checklist_page}",
            "",
            point.response,
            "",
        ]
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
                "answer": item.answer.value,
                "reasons": list(item.reasons),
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
        "schema_version": 1,
        "generated_at": _stamp(dossier.generated_at),
        "product_version": dossier.product_version,
        "framework": {"id": framework.id, "title": framework.title, "version": framework.version},
        "site": dossier.site.name if dossier.site is not None else None,
        "summary": dict(Counter(item.answer.value for item in dossier.assessments)),
        "points": points,
    }
    return json.dumps(document, ensure_ascii=False, indent=2) + "\n"


def _established(answers: list[Answer]) -> int:
    return sum(answer in (Answer.TRUE, Answer.NA) for answer in answers)


def _statement(answers: list[Answer]) -> str:
    """The dossier's first sentence: how much of the check-list is established."""
    established, total = _established(answers), len(answers)
    if established == 0:
        return f"Aucun des {total} points n'est encore établi"
    if established == total:
        return f"Les {total} points sont établis"
    if established == 1:
        return f"1 point sur {total} est établi"
    return f"{established} points sur {total} sont établis"


def _short(revision: str | None) -> str:
    """A revision an eye can compare; the page keeps the whole of it as a tooltip."""
    if revision is None:
        return "inconnue"
    commit, _, dirty = revision.partition("-")
    return commit[:12] + (", arbre modifié" if dirty else "")


def _day(moment: datetime) -> str:
    first = "1er" if moment.day == 1 else str(moment.day)
    return f"{first} {MONTHS[moment.month - 1]} {moment.year} à {moment:%H:%M}"


def render_html(dossier: Dossier) -> str:
    """The whole dossier as one page that needs nothing but itself to be read."""
    registry = dossier.registry
    run_names = {id(run): name for name, run in _run_files(dossier)}

    def view(item: PointAssessment) -> dict[str, Any]:
        point = item.point
        declaration = dossier.site.declarations.get(point.id) if dossier.site else None
        return {
            "id": point.id,
            "anchor": _anchor(point.id),
            "title": point.title,
            "criterion": point.criterion,
            "response": point.response,
            "type": TYPE_LABELS[point.type],
            "type_key": point.type.value,
            "component": registry.components[point.component].label,
            "page": point.checklist_page,
            "answer": item.answer.value,
            "answer_key": ANSWER_KEYS[item.answer],
            "reasons": item.reasons,
            "reasons_heading": "Motif" if item.answer is Answer.NA else "Ce qui manque",
            "proofs": [
                {
                    "claim": result.proof.claim,
                    "test": result.proof.test,
                    "scope": SCOPE_LABELS[result.proof.scope],
                    "status": result.status.value,
                    "status_key": STATUS_KEYS[result.status],
                    "run": run_names[id(result.run)] if result.run is not None else None,
                    "run_label": result.run.target if result.run is not None else None,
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
    for section in registry.framework.sections:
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

    answers = Counter(item.answer for item in dossier.assessments)
    types = Counter(item.point.type for item in dossier.assessments)
    environment = Environment(
        loader=PackageLoader("eds.compliance"),
        autoescape=True,
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    return environment.get_template("dossier.html").render(
        framework=registry.framework,
        site=dossier.site.name if dossier.site is not None else None,
        generated={"iso": _stamp(dossier.generated_at), "text": _day(dossier.generated_at)},
        version=dossier.product_version,
        disclaimer=DISCLAIMER,
        statement=_statement([item.answer for item in dossier.assessments]),
        total=len(dossier.assessments),
        sections=sections,
        answers=[
            {"key": ANSWER_KEYS[answer], "label": answer.value, "count": answers[answer]}
            for answer in Answer
        ],
        types=[
            {"key": kind.value, "label": TYPE_LABELS[kind], "count": types[kind]}
            for kind in PointType
        ],
        runs=[
            {
                "file": name,
                "scope": SCOPE_LABELS[run.scope],
                "target": run.target,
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
    """The name each evidence run takes under ``preuves/``."""
    return [
        (f"preuves/{index:02d}-{run.scope.value}.json", run)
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
