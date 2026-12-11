from __future__ import annotations

import csv
import hashlib
import html
import io
import json
from datetime import UTC, date, datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path

import pytest

from eds.compliance.dossier import (
    DELIVERED_HEADING,
    DEMONSTRATION,
    DEMONSTRATION_BANNER,
    INDEPENDENCE,
    PLANNED_HEADING,
    RESERVE,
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
from eds.compliance.evidence import EvidenceError, Outcome, Target
from eds.compliance.model import Export
from eds.compliance.registry import load_registry
from eds.compliance.site import Declaration, DeclaredAnswer, Site
from tests.support import (
    RegistryWriter,
    evidence_run,
    mixed,
    organisational,
    partial,
    planned,
    technical,
)

TEST = "tests/test_network.py::test_undeclared_flow_is_dropped"
GENERATED_AT = datetime(2026, 12, 1, 10, 30, tzinfo=UTC)


@pytest.fixture
def dossier(write_registry: RegistryWriter) -> Dossier:
    """One point of each answer: Vrai, À établir, Faux, N/A."""
    points = [
        organisational(),
        technical(),
        mixed(criterion="Les traces sont relues | tous les deux mois."),
        planned(technical("SEC-3", row=4)),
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


def rendered(dossier: Dossier) -> dict[str, str]:
    """Every file the dossier writes about the points, by name."""
    return {
        "index.html": render_html(dossier),
        "index.md": render_index(dossier),
        "matrice.md": render_matrix(dossier),
        "matrice.csv": render_csv(dossier),
        "ecarts.md": render_gaps(dossier),
        "fiches.md": render_sheets(dossier),
        "dossier.json": render_json(dossier),
    }


def carried(name: str, text: str) -> str:
    """What a file says, as a reader of its format gets it."""
    if name.endswith(".html"):
        return html.unescape(text)
    if name.endswith(".json"):
        return " ".join(str(value) for value in json.loads(text)["notices"].values())
    return text


def test_every_file_says_what_the_dossier_is_and_is_not(dossier: Dossier) -> None:
    files = rendered(dossier)
    assert set(files) | {"preuves/01-code.json", "MANIFEST.sha256"} == set(written_names(dossier))
    for name, text in files.items():
        said = carried(name, text)
        assert RESERVE in said, name
        assert INDEPENDENCE in said, name
        assert DEMONSTRATION not in said, name
    for row in csv.DictReader(io.StringIO(files["matrice.csv"])):
        assert row["reserve"] == f"{RESERVE} {INDEPENDENCE}"
    for name in ("index.md", "matrice.md", "ecarts.md", "fiches.md"):
        # Before anything else: right under the title.
        assert files[name].split("\n")[2] == f"> {RESERVE}", name


def test_no_file_pronounces_conformity(dossier: Dossier) -> None:
    # The only mentions are the notices that say the dossier declares none.
    notices = (RESERVE, "Aucune de ces réponses n'est une déclaration de conformité.")
    for name, text in rendered(dossier).items():
        said = html.unescape(text) if name.endswith(".html") else text
        if name.endswith(".json"):
            said = json.dumps(json.loads(text), ensure_ascii=False)
        for notice in notices:
            said = said.replace(notice, "")
        assert "conform" not in said.lower(), name


def written_names(dossier: Dossier) -> list[str]:
    return [
        "MANIFEST.sha256",
        "dossier.json",
        "ecarts.md",
        "fiches.md",
        "index.html",
        "index.md",
        "matrice.csv",
        "matrice.md",
        *(
            f"preuves/{rank:02d}-{run.target.value}.json"
            for rank, run in enumerate(dossier.runs, 1)
        ),
    ]


def test_the_index_opens_with_the_reserve_and_the_summary(dossier: Dossier) -> None:
    index = render_index(dossier)
    assert index.startswith(f"# Dossier de preuves\n\n> {RESERVE}\n>\n> {INDEPENDENCE}\n")
    assert (
        "- Référentiel : Référentiel de démonstration "
        "(Autorité d'exemple, délibération n° 2000-001 du 3 janvier 2000)"
    ) in index
    assert (
        "- Check-list : <https://example.org/check-list.pdf>, publiée le 1er février 2001, "
        "lue le 2 novembre 2026 pour en reformuler les critères"
    ) in index
    assert "- Établissement : Centre hospitalier d'exemple" in index
    assert "- Généré le : 2026-12-01T10:30:00+00:00" in index
    assert "| Type de point | Vrai | Faux | N/A | À établir | Total |" in index
    assert "| Technique | 1 | 0 | 1 | 1 | 3 |" in index
    assert "| Mixte | 0 | 1 | 0 | 0 | 1 |" in index
    assert "| Organisationnel | 1 | 0 | 0 | 0 | 1 |" in index
    assert "| **Total** | **2** | **1** | **1** | **1** | **5** |" in index
    assert "| `preuves/01-code.json` | le code du produit | 0.1.0 | `0123abc` |" in index
    assert "Un relevé de preuves n'est pas signé" in index


def test_the_index_counts_what_the_product_delivers(dossier: Dossier) -> None:
    index = render_index(dossier)
    assert "| Livré | 3 |" in index
    assert "| Livré en partie | 0 |" in index
    assert "| Prévu, non livré | 1 |" in index
    assert "| Établissement seul | 1 |" in index
    assert "Un point prévu ou livré en partie n'est jamais « Vrai »." in index


def test_the_manifest_is_said_to_show_accidents_only(dossier: Dossier) -> None:
    said = "le manifeste n'est pas signé et se recalcule avec le dossier"
    assert said in render_index(dossier)
    assert said in html.unescape(render_html(dossier))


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
        "| **Vrai** |  | Technique | Livré | Filtrage réseau |"
    ) in matrix
    # A pipe in the registry's text must not break the table.
    assert "Les traces sont relues \\| tous les deux mois." in matrix
    assert "| **Faux** | Relecture non réalisée. | Mixte |" in matrix
    assert "| **N/A** | Aucune saisie manuelle. |" in matrix
    assert "| Technique | Prévu, non livré | Filtrage réseau |" in matrix
    assert "| Organisationnel | Établissement seul | Kit documentaire |" in matrix


def test_the_csv_holds_one_row_per_point(dossier: Dossier) -> None:
    rows = list(csv.DictReader(io.StringIO(render_csv(dossier))))
    assert [row["point"] for row in rows] == ["1.1", "SEC-1", "SEC-2", "SEC-3", "SEC-4"]
    assert rows[1]["reponse"] == "Vrai"
    assert (rows[1]["preuves_reussies"], rows[1]["preuves_total"]) == ("1", "1")
    assert rows[3]["reponse"] == "À établir"
    assert (rows[3]["preuves_reussies"], rows[3]["preuves_total"]) == ("0", "1")
    assert [row["livraison"] for row in rows] == [
        "Établissement seul",
        "Livré",
        "Livré",
        "Prévu, non livré",
        "Livré",
    ]


def test_gaps_list_what_is_neither_true_nor_not_applicable(dossier: Dossier) -> None:
    gaps = render_gaps(dossier)
    assert gaps.index("## Points « Faux »") < gaps.index("## Points « À établir »")
    assert "**[SEC-2](fiches.md#point-sec-2)** — Filtrage des flux (livré)" in gaps
    assert "  - Relecture non réalisée." in gaps
    assert "**[SEC-3](fiches.md#point-sec-3)** — Filtrage des flux (prévu, non livré)" in gaps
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
    assert (
        "Aucun écart : les preuves et les déclarations fournies établissent chaque point"
        in render_gaps(clean)
    )


def test_sheets_detail_proofs_evidence_and_declarations(dossier: Dossier) -> None:
    sheets = render_sheets(dossier)
    assert '<a id="point-sec-1"></a>' in sheets
    assert (
        f"| Un flux non déclaré est rejeté. | produit | réussie | `{TEST}` "
        "| `preuves/01-code.json` |"
    ) in sheets
    assert "| La purge supprime toute donnée échue. | produit | à venir |  |  |" in sheets
    assert "- Document de l'établissement : Décision de gouvernance" in sheets
    assert "- Attestée par : Déléguée à la protection des données, le 2026-11-30" in sheets
    assert "- Pièce : `pieces/decision-gouvernance.pdf`" in sheets
    assert "**Motif**\n\n- Aucune saisie manuelle." in sheets
    assert "**Ce qui manque**\n\n- Relecture non réalisée." in sheets


def section(sheets: str, point_id: str) -> str:
    """The sheet of one point."""
    return sheets.split(f"\n## {point_id} — ")[1].split("\n## ")[0]


def test_what_is_planned_is_never_written_as_what_is_done(
    write_registry: RegistryWriter,
) -> None:
    points = [
        organisational(planned="Un registre gardera la date de la décision."),
        technical(),
        planned(technical("SEC-2", row=3)),
        partial(technical("SEC-3", row=4), said="Les flux sortants seront aussi filtrés."),
    ]
    registry = load_registry(write_registry(points), "demo")
    runs = [evidence_run({TEST: Outcome.PASSED})]
    dossier = build_dossier(registry, runs, None, generated_at=GENERATED_AT, product_version="1")
    sheets = render_sheets(dossier)

    delivered = section(sheets, "SEC-1")
    assert f"**{DELIVERED_HEADING}**\n\nChaque hôte applique un pare-feu" in delivered
    assert PLANNED_HEADING not in delivered
    assert "- Livraison : Livré (preuves ayant un test : 1 sur 1)" in delivered

    waiting = section(sheets, "SEC-2")
    assert f"**{PLANNED_HEADING}**\n\nUne purge supprimera toute donnée échue." in waiting
    assert DELIVERED_HEADING not in waiting
    assert "- Réponse : **À établir**" in waiting
    assert "- Livraison : Prévu, non livré (preuves ayant un test : 0 sur 1)" in waiting

    half = section(sheets, "SEC-3")
    assert half.index(DELIVERED_HEADING) < half.index(PLANNED_HEADING)
    assert f"**{PLANNED_HEADING}**\n\nLes flux sortants seront aussi filtrés." in half
    assert "- Réponse : **À établir**" in half
    assert "- Livraison : Livré en partie (preuves ayant un test : 1 sur 2)" in half

    site = section(sheets, "1.1")
    assert "**Ce qui revient à l'établissement**\n\nL'établissement fournit la décision" in site
    assert f"**{PLANNED_HEADING}**\n\nUn registre gardera la date de la décision." in site
    assert DELIVERED_HEADING not in site
    assert "- Livraison : Établissement seul\n" in site

    by_id = {point["id"]: point for point in json.loads(render_json(dossier))["points"]}
    assert (by_id["SEC-2"]["state"], by_id["SEC-2"]["response"]) == ("planned", None)
    assert by_id["SEC-2"]["planned"] == "Une purge supprimera toute donnée échue."
    assert (by_id["SEC-3"]["state"], by_id["SEC-3"]["answer"]) == ("partial", "À établir")
    assert by_id["1.1"]["establishment"].startswith("L'établissement fournit")

    page = html.unescape(render_html(dossier))
    assert page.count(f"<h3>{PLANNED_HEADING}</h3>") == 3
    assert page.count('<div class="prevu">') == 3
    assert page.count(f"<h3>{DELIVERED_HEADING}</h3>") == 2
    states = [point["data-livraison"] for point in Page(page).points]
    assert states == ["site", "delivered", "planned", "partial"]


def test_the_json_carries_the_whole_dossier(dossier: Dossier) -> None:
    document = json.loads(render_json(dossier))
    assert document["schema_version"] == 2
    assert document["title"] == "Dossier de preuves"
    assert document["demonstration"] is False
    assert document["notices"] == {
        "demonstration": None,
        "reserve": RESERVE,
        "independence": INDEPENDENCE,
    }
    assert document["framework"]["adopted_by"] == "délibération n° 2000-001"
    assert document["delivery"] == {"site": 1, "delivered": 3, "planned": 1}
    assert document["site"] == "Centre hospitalier d'exemple"
    assert document["summary"] == {"Vrai": 2, "Faux": 1, "À établir": 1, "N/A": 1}
    by_id = {point["id"]: point for point in document["points"]}
    assert by_id["SEC-1"]["proofs"][0] == {
        "id": "undeclared-flow-dropped",
        "scope": "product",
        "claim": "Un flux non déclaré est rejeté.",
        "test": TEST,
        "status": "passed",
        "run": "preuves/01-code.json",
    }
    assert (by_id["SEC-1"]["answer"], by_id["SEC-1"]["on_lab"]) == ("Vrai", False)
    assert by_id["SEC-3"]["proofs"][0]["status"] == "planned"
    assert by_id["1.1"]["declaration"]["attested_on"] == "2026-11-30"
    assert by_id["SEC-1"]["declaration"] is None


def test_every_written_file_is_in_the_manifest(dossier: Dossier, tmp_path: Path) -> None:
    out = tmp_path / "dossier"
    written = write_dossier(dossier, out)

    names = sorted(str(path.relative_to(out)) for path in written)
    assert names == written_names(dossier)
    assert names[-1] == "preuves/01-code.json"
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
    # The only ways out lead to the regulator's own texts.
    outside = [link for link in page.links if link.startswith(("http", "//"))]
    assert outside == ["https://example.org/referentiel.pdf", "https://example.org/check-list.pdf"]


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
    assert "<h1>Dossier de preuves</h1>" in text
    assert "3 points sur 5 sont établis" in text
    # The notices open the page and close it.
    assert html.unescape(text).count(RESERVE) == 2
    assert html.unescape(text).count(INDEPENDENCE) == 2
    assert 'class="bandeau"' not in text
    assert "Centre hospitalier d&#39;exemple" in text
    assert '<time datetime="2026-12-01T10:30:00+00:00">1er décembre 2026 à 10:30</time>' in text
    assert '<a href="preuves/01-code.json">code</a>' in text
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
    observed = evidence_run({}, target=Target.LAB).model_copy(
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


DEPLOYED = technical()["proofs"][0] | {"scope": "deployment"}


def observed_on(write_registry: RegistryWriter, target: Target) -> Dossier:
    """A deployed technical point proven on `target`, a mixed one, and one proven on the code."""
    points = [
        organisational(),
        technical(proofs=[DEPLOYED]),
        mixed(proofs=[DEPLOYED]),
        technical(
            "SEC-3",
            row=4,
            proofs=[technical()["proofs"][0] | {"test": "tests/test_network.py::test_rules"}],
        ),
    ]
    registry = load_registry(write_registry(points), "demo")
    runs = [
        evidence_run({"tests/test_network.py::test_rules": Outcome.PASSED}),
        evidence_run({TEST: Outcome.PASSED}, target=target, finished_after=timedelta(minutes=9)),
    ]
    return build_dossier(registry, runs, None, generated_at=GENERATED_AT, product_version="0.1.0")


def test_a_dossier_from_the_lab_is_a_demonstration_in_every_file(
    write_registry: RegistryWriter, tmp_path: Path
) -> None:
    dossier = observed_on(write_registry, Target.LAB)
    assert dossier.demonstration
    files = rendered(dossier)
    for name, text in files.items():
        said = carried(name, text)
        # First of the notices, and the two others still there.
        assert said.index(DEMONSTRATION) < said.index(RESERVE) < said.index(INDEPENDENCE), name
    for name in ("index.md", "matrice.md", "ecarts.md", "fiches.md"):
        assert files[name].split("\n")[2] == f"> {DEMONSTRATION}", name
    assert files["index.md"].startswith("# Dossier de démonstration\n")
    assert "- Établissement : aucun (laboratoire de conteneurs)" in files["index.md"]
    assert "| `preuves/02-lab.json` | le laboratoire de conteneurs |" in files["index.md"]
    for row in csv.DictReader(io.StringIO(files["matrice.csv"])):
        assert row["reserve"].startswith(DEMONSTRATION)

    document = json.loads(files["dossier.json"])
    assert document["title"] == "Dossier de démonstration"
    assert document["demonstration"] is True
    assert document["site"] is None

    page = files["index.html"]
    assert "<title>Dossier de démonstration</title>" in page
    assert "<h1>Dossier de démonstration</h1>" in page
    assert f'<p class="bandeau" role="note">{DEMONSTRATION_BANNER}</p>' in html.unescape(page)
    assert "Sur le laboratoire, 2 points sur 4 sont établis" in page
    assert "<dd>aucun (laboratoire de conteneurs)</dd>" in page

    out = tmp_path / "dossier"
    names = [str(path.relative_to(out)) for path in write_dossier(dossier, out)]
    assert {"preuves/01-code.json", "preuves/02-lab.json"} <= set(names)


def test_an_answer_the_lab_gave_is_never_written_as_a_sites(
    write_registry: RegistryWriter,
) -> None:
    dossier = observed_on(write_registry, Target.LAB)
    files = rendered(dossier)

    index = files["index.md"]
    assert "| Type de point | Vrai | Vrai (lab) | Faux (lab) | N/A (lab) | À établir | Total |" in (
        index
    )
    assert "| Technique | 1 | 1 | 0 | 0 | 0 | 2 |" in index
    assert "« (lab) » suit une réponse tirée d'une preuve exécutée sur le laboratoire" in index

    rows = {row["point"]: row for row in csv.DictReader(io.StringIO(files["matrice.csv"]))}
    assert [rows[point]["reponse"] for point in ("1.1", "SEC-1", "SEC-2", "SEC-3")] == [
        "À établir",
        "Vrai (lab)",
        "À établir",
        # Proven on the code alone: true of the product wherever it runs.
        "Vrai",
    ]
    assert "| Seuls les flux déclarés sont ouverts. | **Vrai (lab)** |  |" in files["matrice.md"]
    assert "**Vrai** |  | Technique | Livré |" in files["matrice.md"]
    assert "- Réponse : **Vrai (lab)**" in section(files["fiches.md"], "SEC-1")

    by_id = {point["id"]: point for point in json.loads(files["dossier.json"])["points"]}
    assert (by_id["SEC-1"]["answer"], by_id["SEC-1"]["on_lab"]) == ("Vrai (lab)", True)
    assert (by_id["SEC-3"]["answer"], by_id["SEC-3"]["on_lab"]) == ("Vrai", False)
    assert json.loads(files["dossier.json"])["summary"] == {
        "À établir": 2,
        "Vrai (lab)": 1,
        "Vrai": 1,
    }

    page = Page(files["index.html"])
    assert [point["data-reponse"] for point in page.points] == [
        "a-etablir",
        "vrai-lab",
        "a-etablir",
        "vrai",
    ]
    assert (
        '<span class="reponse vrai lab"><span class="pastille vrai lab"></span>Vrai (lab)</span>'
        in (files["index.html"])
    )
    assert (
        'data-valeur="vrai-lab" aria-pressed="false"><span class="pastille vrai lab">'
        in (files["index.html"])
    )


def test_a_failure_on_the_lab_is_a_gap_of_the_lab(write_registry: RegistryWriter) -> None:
    registry = load_registry(
        write_registry([organisational(), technical(proofs=[DEPLOYED])]), "demo"
    )
    runs = [evidence_run({TEST: Outcome.FAILED}, target=Target.LAB)]
    dossier = build_dossier(registry, runs, None, generated_at=GENERATED_AT, product_version="1")
    gaps = render_gaps(dossier)
    assert gaps.index("## Points « Faux (lab) »") < gaps.index("## Points « À établir »")
    assert "## Points « Faux »" not in gaps


def test_a_dossier_from_a_site_is_the_sites(write_registry: RegistryWriter) -> None:
    dossier = observed_on(write_registry, Target.SITE)
    assert not dossier.demonstration
    files = rendered(dossier)
    for name, text in files.items():
        assert "(lab)" not in text, name
        said = carried(name, text)
        assert DEMONSTRATION not in said, name
        assert "Dossier de démonstration" not in said, name
        assert DEMONSTRATION_BANNER not in said, name
    assert "| `preuves/02-site.json` | l'installation de l'établissement |" in files["index.md"]
    rows = {row["point"]: row for row in csv.DictReader(io.StringIO(files["matrice.csv"]))}
    assert rows["SEC-1"]["reponse"] == "Vrai"


def test_the_lab_never_answers_for_an_establishment(write_registry: RegistryWriter) -> None:
    registry = load_registry(
        write_registry([organisational(), technical(proofs=[DEPLOYED])]), "demo"
    )
    lab = evidence_run({TEST: Outcome.PASSED}, target=Target.LAB)
    site = Site(name="Centre hospitalier d'exemple", declarations={})
    with pytest.raises(EvidenceError, match="cannot be read with a site's declarations"):
        build_dossier(registry, [lab], site, generated_at=GENERATED_AT, product_version="1")
    on_site = evidence_run({TEST: Outcome.PASSED}, target=Target.SITE)
    with pytest.raises(EvidenceError, match="never stand in for a site's"):
        build_dossier(
            registry, [lab, on_site], None, generated_at=GENERATED_AT, product_version="1"
        )
