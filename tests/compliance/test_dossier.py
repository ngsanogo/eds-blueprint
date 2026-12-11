from __future__ import annotations

import csv
import hashlib
import io
import json
from datetime import UTC, date, datetime
from html.parser import HTMLParser
from pathlib import Path

import pytest

from eds.compliance.dossier import (
    DISCLAIMER,
    Dossier,
    DossierError,
    build_dossier,
    render_csv,
    render_gaps,
    render_html,
    render_index,
    render_json,
    render_matrix,
    render_sheets,
    write_dossier,
)
from eds.compliance.evidence import Outcome
from eds.compliance.model import Export, ProofScope
from eds.compliance.registry import load_registry
from eds.compliance.site import Declaration, DeclaredAnswer, Site
from tests.support import RegistryWriter, evidence_run, mixed, organisational, technical

TEST = "tests/test_network.py::test_undeclared_flow_is_dropped"
GENERATED_AT = datetime(2026, 12, 1, 10, 30, tzinfo=UTC)


@pytest.fixture
def dossier(write_registry: RegistryWriter) -> Dossier:
    """One point of each answer: Vrai, À établir, Faux, N/A."""
    planned = technical()["proofs"][0] | {"test": None}
    points = [
        organisational(),
        technical(),
        mixed(criterion="Les traces sont relues | tous les deux mois."),
        technical("SEC-3", row=4, proofs=[planned]),
        technical("SEC-4", row=5, allows_na=True, na_by_design="Aucune saisie manuelle."),
    ]
    registry = load_registry(write_registry(points), "demo")
    site = Site(
        name="Centre hospitalier d'exemple",
        declarations={
            "1.1": Declaration(
                answer=DeclaredAnswer.TRUE,
                attested_by="Déléguée à la protection des données",
                attested_on=date(2026, 11, 30),
                documents=("pieces/decision-gouvernance.pdf",),
            ),
            "SEC-2": Declaration(
                answer=DeclaredAnswer.FALSE, justification="Relecture non réalisée."
            ),
        },
    )
    runs = [evidence_run({TEST: Outcome.PASSED})]
    return build_dossier(registry, runs, site, generated_at=GENERATED_AT, product_version="0.1.0")


def test_the_index_opens_with_the_disclaimer_and_the_summary(dossier: Dossier) -> None:
    index = render_index(dossier)
    assert f"> {DISCLAIMER}" in index
    assert "- Établissement : Centre hospitalier d'exemple" in index
    assert "- Généré le : 2026-12-01T10:30:00+00:00" in index
    assert "| Type de point | Vrai | Faux | N/A | À établir | Total |" in index
    assert "| Technique | 1 | 0 | 1 | 1 | 3 |" in index
    assert "| Mixte | 0 | 1 | 0 | 0 | 1 |" in index
    assert "| Organisationnel | 1 | 0 | 0 | 0 | 1 |" in index
    assert "| **Total** | **2** | **1** | **1** | **1** | **5** |" in index
    assert "| `preuves/01-product.json` | produit | ci | 0.1.0 | `0123abc` |" in index


def test_the_index_says_so_when_nothing_was_supplied(write_registry: RegistryWriter) -> None:
    registry = load_registry(write_registry(), "demo")
    bare = build_dossier(registry, [], None, generated_at=GENERATED_AT, product_version="0.1.0")
    index = render_index(bare)
    assert "- Établissement : non renseigné" in index
    assert "Aucun relevé de preuves n'a été fourni." in index


def test_the_matrix_follows_the_checklist(dossier: Dossier) -> None:
    matrix = render_matrix(dossier)
    assert matrix.index("## Gouvernance") < matrix.index("## Sécurité")
    assert (
        "| [SEC-1](fiches.md#point-sec-1) | Seuls les flux déclarés sont ouverts. "
        "| **Vrai** |  | Technique | Filtrage réseau |"
    ) in matrix
    # A pipe in the registry's text must not break the table.
    assert "Les traces sont relues \\| tous les deux mois." in matrix
    assert "| **Faux** | Relecture non réalisée. | Mixte |" in matrix
    assert "| **N/A** | Aucune saisie manuelle. |" in matrix


def test_the_csv_holds_one_row_per_point(dossier: Dossier) -> None:
    rows = list(csv.DictReader(io.StringIO(render_csv(dossier))))
    assert [row["point"] for row in rows] == ["1.1", "SEC-1", "SEC-2", "SEC-3", "SEC-4"]
    assert rows[1]["reponse"] == "Vrai"
    assert (rows[1]["preuves_reussies"], rows[1]["preuves_total"]) == ("1", "1")
    assert rows[3]["reponse"] == "À établir"
    assert (rows[3]["preuves_reussies"], rows[3]["preuves_total"]) == ("0", "1")


def test_gaps_list_what_is_neither_true_nor_not_applicable(dossier: Dossier) -> None:
    gaps = render_gaps(dossier)
    assert gaps.index("Points non conformes") < gaps.index("Points à établir")
    assert "**[SEC-2](fiches.md#point-sec-2)**" in gaps
    assert "  - Relecture non réalisée." in gaps
    assert "**[SEC-3](fiches.md#point-sec-3)**" in gaps
    assert "SEC-1" not in gaps
    assert "SEC-4" not in gaps


def test_gaps_say_so_when_there_is_none(write_registry: RegistryWriter) -> None:
    registry = load_registry(write_registry([organisational(), technical()]), "demo")
    site = Site(
        name="Centre hospitalier d'exemple",
        declarations={
            "1.1": Declaration(
                answer=DeclaredAnswer.TRUE, attested_by="DPO", attested_on=date(2026, 11, 30)
            )
        },
    )
    runs = [evidence_run({TEST: Outcome.PASSED})]
    clean = build_dossier(registry, runs, site, generated_at=GENERATED_AT, product_version="0.1.0")
    assert "Aucun écart" in render_gaps(clean)


def test_sheets_detail_proofs_evidence_and_declarations(dossier: Dossier) -> None:
    sheets = render_sheets(dossier)
    assert '<a id="point-sec-1"></a>' in sheets
    assert (
        f"| Un flux non déclaré est rejeté. | produit | réussie | `{TEST}` "
        "| `preuves/01-product.json` |"
    ) in sheets
    assert "| Un flux non déclaré est rejeté. | produit | à venir |  |  |" in sheets
    assert "- Document de l'établissement : Décision de gouvernance" in sheets
    assert "- Attestée par : Déléguée à la protection des données, le 2026-11-30" in sheets
    assert "- Pièce : `pieces/decision-gouvernance.pdf`" in sheets
    assert "**Motif**\n\n- Aucune saisie manuelle." in sheets
    assert "**Ce qui manque**\n\n- Relecture non réalisée." in sheets


def test_the_json_carries_the_whole_dossier(dossier: Dossier) -> None:
    document = json.loads(render_json(dossier))
    assert document["site"] == "Centre hospitalier d'exemple"
    assert document["summary"] == {"Vrai": 2, "Faux": 1, "À établir": 1, "N/A": 1}
    by_id = {point["id"]: point for point in document["points"]}
    assert by_id["SEC-1"]["proofs"][0] == {
        "id": "undeclared-flow-dropped",
        "scope": "product",
        "claim": "Un flux non déclaré est rejeté.",
        "test": TEST,
        "status": "passed",
        "run": "preuves/01-product.json",
    }
    assert by_id["SEC-3"]["proofs"][0]["status"] == "planned"
    assert by_id["1.1"]["declaration"]["attested_on"] == "2026-11-30"
    assert by_id["SEC-1"]["declaration"] is None


def test_every_written_file_is_in_the_manifest(dossier: Dossier, tmp_path: Path) -> None:
    out = tmp_path / "dossier"
    written = write_dossier(dossier, out)

    names = sorted(str(path.relative_to(out)) for path in written)
    assert names == [
        "MANIFEST.sha256",
        "dossier.json",
        "ecarts.md",
        "fiches.md",
        "index.html",
        "index.md",
        "matrice.csv",
        "matrice.md",
        "preuves/01-product.json",
    ]
    manifest = (out / "MANIFEST.sha256").read_text(encoding="utf-8").splitlines()
    assert len(manifest) == len(names) - 1
    for line in manifest:
        digest, name = line.split("  ", 1)
        assert hashlib.sha256((out / name).read_bytes()).hexdigest() == digest


def test_writing_is_deterministic(dossier: Dossier, tmp_path: Path) -> None:
    write_dossier(dossier, tmp_path / "one")
    write_dossier(dossier, tmp_path / "two")
    one = (tmp_path / "one" / "MANIFEST.sha256").read_text(encoding="utf-8")
    assert one == (tmp_path / "two" / "MANIFEST.sha256").read_text(encoding="utf-8")


def test_an_existing_dossier_is_never_overwritten(dossier: Dossier, tmp_path: Path) -> None:
    out = tmp_path / "dossier"
    write_dossier(dossier, out)
    with pytest.raises(DossierError, match="already exists"):
        write_dossier(dossier, out)

    empty = tmp_path / "empty"
    empty.mkdir()
    assert write_dossier(dossier, empty)


class Page(HTMLParser):
    """What a browser would load and where its links lead."""

    def __init__(self, text: str) -> None:
        super().__init__()
        self.ids: list[str] = []
        self.links: list[str] = []
        self.loaded: list[str] = []
        self.points: list[dict[str, str | None]] = []
        self.feed(text)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if (identifier := attributes.get("id")) is not None:
            self.ids.append(identifier)
        if tag == "a" and (target := attributes.get("href")) is not None:
            self.links.append(target)
        if tag in {"link", "img", "iframe", "object", "embed"} or "src" in attributes:
            self.loaded.append(tag)
        if tag == "details":
            self.points.append(attributes)


def test_the_page_needs_nothing_but_itself(dossier: Dossier) -> None:
    text = render_html(dossier)
    page = Page(text)
    assert page.loaded == []
    assert "@import" not in text
    assert "url(" not in text
    outside = [link for link in page.links if link.startswith(("http", "//"))]
    assert outside == ["https://example.org/check-list.pdf"]


def test_the_page_shows_every_point_once_and_the_scale_leads_to_it(dossier: Dossier) -> None:
    page = Page(render_html(dossier))
    assert len(page.ids) == len(set(page.ids))
    assert [point["id"] for point in page.points] == [
        "point-1-1",
        "point-sec-1",
        "point-sec-2",
        "point-sec-3",
        "point-sec-4",
    ]
    assert [point["data-reponse"] for point in page.points] == [
        "vrai",
        "vrai",
        "faux",
        "a-etablir",
        "na",
    ]
    scale = [link for link in page.links if link.startswith("#")]
    assert scale == [f"#{point['id']}" for point in page.points]


def test_the_page_opens_with_what_is_established(dossier: Dossier) -> None:
    text = render_html(dossier)
    assert '<html lang="fr">' in text
    assert "3 points sur 5 sont établis" in text
    assert DISCLAIMER.replace("'", "&#39;") in text
    assert "Centre hospitalier d&#39;exemple" in text
    assert '<time datetime="2026-12-01T10:30:00+00:00">1er décembre 2026 à 10:30</time>' in text
    assert '<a href="preuves/01-product.json">ci</a>' in text
    assert '<code title="0123abc">0123abc</code>' in text
    assert "Attestée par Déléguée à la protection des données, le 2026-11-30" in text


@pytest.mark.parametrize(
    ("passed", "statement"),
    [
        (0, "Aucun des 2 points n&#39;est encore établi"),
        (1, "1 point sur 2 est établi"),
        (2, "Les 2 points sont établis"),
    ],
)
def test_the_first_sentence_counts_what_is_established(
    write_registry: RegistryWriter, passed: int, statement: str
) -> None:
    tests = [f"tests/test_network.py::test_{name}" for name in ("one", "two")]
    points = [
        technical(f"SEC-{rank}", row=rank, proofs=[technical()["proofs"][0] | {"test": test}])
        for rank, test in enumerate(tests, start=1)
    ]
    registry = load_registry(write_registry(points), "demo")
    runs = [evidence_run(dict.fromkeys(tests[:passed], Outcome.PASSED))]
    page = render_html(
        build_dossier(registry, runs, None, generated_at=GENERATED_AT, product_version="0.1.0")
    )
    assert statement in page


def test_the_page_escapes_what_a_site_wrote(write_registry: RegistryWriter) -> None:
    registry = load_registry(write_registry([organisational()]), "demo")
    site = Site(
        name="<script>alert(1)</script>",
        declarations={
            "1.1": Declaration(
                answer=DeclaredAnswer.FALSE, justification='"><img src=x onerror=alert(1)>'
            )
        },
    )
    page = render_html(
        build_dossier(registry, [], site, generated_at=GENERATED_AT, product_version="0.1.0")
    )
    assert "<script>alert(1)</script>" not in page
    assert "<img" not in page
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page
    assert "Aucun relevé de preuves n'a été fourni" in page
    assert Page(page).loaded == []


def test_a_revision_is_shortened_for_the_eye(write_registry: RegistryWriter) -> None:
    registry = load_registry(write_registry([technical(row=1)]), "demo")
    long = "889658620c380cdbe5defde528df63f1e313fdc5-dirty"
    runs = [
        evidence_run({TEST: Outcome.PASSED}).model_copy(update={"revision": long}),
        evidence_run({}).model_copy(update={"revision": None}),
    ]
    page = render_html(
        build_dossier(registry, runs, None, generated_at=GENERATED_AT, product_version="0.1.0")
    )
    assert f'<code title="{long}">889658620c38, arbre modifié</code>' in page
    assert '<code title="inconnue">inconnue</code>' in page


FLOW_TABLE = {"kind": "config-export", "description": "Matrice de flux", "export": "flow-matrix"}


def exporting(write_registry: RegistryWriter, exports: dict[Export, dict[str, str]]) -> Dossier:
    registry = load_registry(write_registry([technical(row=1, evidence=[FLOW_TABLE])]), "demo")
    return build_dossier(
        registry, [], None, generated_at=GENERATED_AT, product_version="0.1.0", exports=exports
    )


def test_what_the_platform_exports_is_attached(
    write_registry: RegistryWriter, tmp_path: Path
) -> None:
    exports = {
        Export.FLOW_MATRIX: {"matrice-de-flux.md": "# Matrice de flux déployée\n"},
        Export.HOST_RULESETS: {
            "eds.nft": "table inet eds_blueprint {}\n",
            "adm.nft": "table inet eds_blueprint {}\n",
        },
    }
    dossier = exporting(write_registry, exports)
    out = tmp_path / "dossier"
    write_dossier(dossier, out)

    attached = out / "pieces" / "matrice-de-flux" / "matrice-de-flux.md"
    assert attached.read_text(encoding="utf-8") == "# Matrice de flux déployée\n"
    assert sorted(path.name for path in (out / "pieces" / "regles-de-filtrage").iterdir()) == [
        "adm.nft",
        "eds.nft",
    ]
    manifest = (out / "MANIFEST.sha256").read_text(encoding="utf-8")
    assert "  pieces/matrice-de-flux/matrice-de-flux.md\n" in manifest
    assert "  pieces/regles-de-filtrage/adm.nft\n" in manifest

    piece = "pieces/matrice-de-flux/matrice-de-flux.md"
    assert f"Matrice de flux (jointe : `{piece}`)" in render_sheets(dossier)
    assert f'Jointe : <a href="{piece}">matrice-de-flux.md</a>' in render_html(dossier)
    assert json.loads(render_json(dossier))["points"][0]["evidence"] == [
        {"kind": "config-export", "description": "Matrice de flux", "files": [piece]}
    ]


def test_a_piece_the_platform_could_export_is_asked_for(write_registry: RegistryWriter) -> None:
    dossier = exporting(write_registry, {})
    assert "Matrice de flux (non jointe : relancer `eds audit`" in render_sheets(dossier)
    assert "Non jointe : relancez <code>eds audit</code>" in render_html(dossier)
    assert json.loads(render_json(dossier))["points"][0]["evidence"][0]["files"] == []


def test_a_piece_of_the_release_needs_nothing_from_the_site(
    write_registry: RegistryWriter, tmp_path: Path
) -> None:
    piece = {
        "kind": "config-export",
        "description": "Liste des profils",
        "export": "entitlement-profiles",
    }
    registry = load_registry(write_registry([technical(row=1, evidence=[piece])]), "demo")
    dossier = build_dossier(
        registry,
        [],
        None,
        generated_at=GENERATED_AT,
        product_version="0.1.0",
        exports={Export.ENTITLEMENT_PROFILES: {"profils-d-habilitation.md": "# Profils\n"}},
    )
    write_dossier(dossier, tmp_path / "dossier")
    attached = "pieces/profils-d-habilitation/profils-d-habilitation.md"
    assert (tmp_path / "dossier" / attached).read_text(encoding="utf-8") == "# Profils\n"
    assert f"Liste des profils (jointe : `{attached}`)" in render_sheets(dossier)
    assert f'Jointe : <a href="{attached}">profils-d-habilitation.md</a>' in render_html(dossier)

    # Nothing the site could add would bring it: no hint is given when it is absent.
    without = build_dossier(registry, [], None, generated_at=GENERATED_AT, product_version="0.1.0")
    assert "- Export de configuration : Liste des profils\n" in render_sheets(without)
    assert "Non jointe" not in render_html(without)


def test_what_the_proofs_observed_is_attached(
    write_registry: RegistryWriter, tmp_path: Path
) -> None:
    piece = {"kind": "scan-report", "description": "Relevé TLS", "export": "tls-parameters"}
    registry = load_registry(write_registry([technical(row=1, evidence=[piece])]), "demo")
    observed = evidence_run({}, scope=ProofScope.DEPLOYMENT).model_copy(
        update={"reports": {Export.TLS_PARAMETERS: "# Relevé des paramètres TLS\n"}}
    )
    without = build_dossier(registry, [], None, generated_at=GENERATED_AT, product_version="0.1.0")
    assert "Relevé TLS (non jointe : elle vient des preuves de déploiement" in render_sheets(
        without
    )
    assert "Non jointe : elle vient des preuves de déploiement du site" in render_html(without)

    dossier = build_dossier(
        registry, [observed], None, generated_at=GENERATED_AT, product_version="0.1.0"
    )
    write_dossier(dossier, tmp_path / "dossier")
    attached = tmp_path / "dossier" / "pieces" / "parametres-tls" / "lab.md"
    assert attached.read_text(encoding="utf-8") == "# Relevé des paramètres TLS\n"
    assert "Relevé TLS (jointe : `pieces/parametres-tls/lab.md`)" in render_sheets(dossier)
    assert 'Jointe : <a href="pieces/parametres-tls/lab.md">lab.md</a>' in render_html(dossier)
