from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from eds.compliance.registry import Registry, load_registry
from eds.compliance.site import DeclaredAnswer, SiteError, load_site
from tests.support import RegistryWriter, mixed, organisational, technical

ATTESTED = {
    "answer": "vrai",
    "attested_by": "Déléguée à la protection des données",
    "attested_on": "2026-11-30",
}


@pytest.fixture
def registry(write_registry: RegistryWriter) -> Registry:
    points = [organisational(), technical(), mixed(allows_na=True)]
    return load_registry(write_registry(points), "demo")


def write_site(tmp_path: Path, declarations: dict[str, Any]) -> Path:
    path = tmp_path / "site.yaml"
    site = {"name": "Centre hospitalier d'exemple", "declarations": declarations}
    path.write_text(yaml.safe_dump(site, allow_unicode=True), encoding="utf-8")
    return path


def problems_of(path: Path, registry: Registry) -> list[str]:
    with pytest.raises(SiteError) as raised:
        load_site(path, registry)
    return raised.value.problems


def test_a_complete_site_file_is_accepted(tmp_path: Path, registry: Registry) -> None:
    path = write_site(
        tmp_path,
        {
            "1.1": ATTESTED | {"documents": ["pieces/decision-gouvernance.pdf"]},
            "SEC-2": {"answer": "n/a", "justification": "Aucun export n'est réalisé."},
        },
    )
    site = load_site(path, registry)
    assert site.name == "Centre hospitalier d'exemple"
    assert site.declarations["1.1"].answer is DeclaredAnswer.TRUE
    assert site.declarations["SEC-2"].answer is DeclaredAnswer.NA


def test_a_site_may_declare_nothing_yet(tmp_path: Path, registry: Registry) -> None:
    path = tmp_path / "site.yaml"
    path.write_text("name: Centre hospitalier d'exemple\n", encoding="utf-8")
    assert load_site(path, registry).declarations == {}


@pytest.mark.parametrize(
    ("declaration", "message"),
    [
        ({"answer": "vrai"}, "needs attested_by and attested_on"),
        ({"answer": "faux"}, "a `faux` declaration needs a justification"),
        ({"answer": "n/a"}, "a `n/a` declaration needs a justification"),
        ({"answer": "peut-être"}, "Input should be"),
    ],
)
def test_incomplete_declarations_are_refused(
    tmp_path: Path, registry: Registry, declaration: dict[str, Any], message: str
) -> None:
    (problem,) = problems_of(write_site(tmp_path, {"1.1": declaration}), registry)
    assert message in problem
    assert "declarations.1.1" in problem


def test_declarations_are_checked_against_the_registry(tmp_path: Path, registry: Registry) -> None:
    na = {"answer": "n/a", "justification": "Sans objet."}
    path = write_site(tmp_path, {"9.9": ATTESTED, "1.1": na, "SEC-1": ATTESTED})
    problems = problems_of(path, registry)
    assert len(problems) == 3
    assert any("`9.9` is not a point of the registry" in problem for problem in problems)
    assert any("`1.1` cannot be declared N/A" in problem for problem in problems)
    assert any("`SEC-1` is technical" in problem for problem in problems)


def test_a_technical_point_may_be_declared_false_or_not_applicable(
    tmp_path: Path, write_registry: RegistryWriter
) -> None:
    registry = load_registry(write_registry([organisational(), technical(allows_na=True)]), "demo")
    path = write_site(tmp_path, {"SEC-1": {"answer": "n/a", "justification": "Zone non déployée."}})
    assert load_site(path, registry).declarations["SEC-1"].answer is DeclaredAnswer.NA


def test_unreadable_and_invalid_files_are_site_errors(tmp_path: Path, registry: Registry) -> None:
    assert "No such file" in problems_of(tmp_path / "absent.yaml", registry)[0]
    broken = tmp_path / "broken.yaml"
    broken.write_text("name: [unclosed", encoding="utf-8")
    assert "invalid YAML" in problems_of(broken, registry)[0]
