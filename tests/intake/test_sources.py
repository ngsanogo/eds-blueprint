"""The catalogue of sources: what a site may declare."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import pytest
import yaml

from eds.intake.dictionary import platform_dictionary
from eds.intake.sources import CatalogueError, load_catalogue, render_catalogue

CARE: dict[str, Any] = {
    "id": "dossier-patient",
    "label": "Dossier patient",
    "nature": "care-record",
    "justification": "Dossier de soins des patients de l'établissement.",
    "numbering": "hopital",
    "tables": ["patient", "sejour", "diagnostic"],
}
RESEARCH: dict[str, Any] = {
    "id": "cohorte-exemple",
    "label": "Cohorte d'exemple",
    "nature": "research",
    "justification": "Suivi des patients de la cohorte.",
    "numbering": "cohorte-exemple",
    "protocol": "Protocole 0001 | exemple",
    "kept_until": "2030-06-30",
    "tables": ["patient", "mesure", "sejour"],
    "tolerated_percent": 0.5,
}


def written(tmp_path: Path, *sources: dict[str, Any]) -> Path:
    path = tmp_path / "sources.yaml"
    path.write_text(yaml.safe_dump({"sources": list(sources)}), encoding="utf-8")
    return path


def test_care_records_and_past_research_are_declared(tmp_path: Path) -> None:
    catalogue = load_catalogue(written(tmp_path, CARE, RESEARCH), platform_dictionary())
    care, research = catalogue.source("dossier-patient"), catalogue.source("cohorte-exemple")
    assert care is not None
    assert research is not None
    assert not care.expired(date(2100, 1, 1))
    assert not research.expired(date(2030, 6, 30))
    assert research.expired(date(2030, 7, 1))
    assert catalogue.source("autre") is None
    shown = render_catalogue(catalogue)
    assert "| Dossier patient (`dossier-patient`) | Dossier de prise en charge |" in shown
    assert "Recherche antérieure : Protocole 0001 \\| exemple" in shown
    assert "| `hopital` | `patient`, `sejour`, `diagnostic` |" in shown
    assert "| jusqu'au 30/06/2030 | 0.5 % |" in shown


@pytest.mark.parametrize(
    ("source", "reason"),
    [
        (CARE | {"nature": "web"}, "nature"),
        (CARE | {"justification": ""}, "justification"),
        (CARE | {"numbering": ""}, "numbering"),
        ({name: said for name, said in CARE.items() if name != "numbering"}, "numbering"),
        (CARE | {"protocol": "0001"}, "only a research"),
        (RESEARCH | {"kept_until": None}, "the day its data is `kept_until`"),
        (RESEARCH | {"protocol": None}, "names its `protocol`"),
        (CARE | {"tables": []}, "tables"),
        (CARE | {"tables": ["patient", "patient"]}, "names a table twice"),
        (CARE | {"tables": ["patient", "genome"]}, "names no table: `genome`"),
        (CARE | {"tables": ["patient", "acte"]}, "deposits `acte` without `sejour`"),
        (CARE | {"tolerated_percent": 6}, "tolerated_percent"),
        (CARE | {"contact": "quelqu'un"}, "contact"),
    ],
)
def test_a_source_that_says_too_little_is_refused(
    tmp_path: Path, source: dict[str, Any], reason: str
) -> None:
    with pytest.raises(CatalogueError, match=reason):
        load_catalogue(written(tmp_path, source), platform_dictionary())


def test_a_catalogue_is_a_file_that_names_each_source_once(tmp_path: Path) -> None:
    with pytest.raises(CatalogueError, match="must be unique"):
        load_catalogue(written(tmp_path, CARE, CARE), platform_dictionary())
    with pytest.raises(CatalogueError, match="cannot be read"):
        load_catalogue(tmp_path / "absent.yaml", platform_dictionary())
    broken = tmp_path / "broken.yaml"
    broken.write_text("sources: [", encoding="utf-8")
    with pytest.raises(CatalogueError, match="is not YAML"):
        load_catalogue(broken, platform_dictionary())
