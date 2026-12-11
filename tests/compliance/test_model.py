from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from eds.compliance.model import Evidence, Export, Framework, Origin, Point
from tests.support import FRAMEWORK, mixed, organisational, technical


def test_a_point_of_each_type_is_accepted() -> None:
    for data in (technical(), mixed(), organisational()):
        assert Point.model_validate(data).id == data["id"]


def test_unknown_fields_are_refused() -> None:
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        Point.model_validate(technical(owner="someone"))


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (technical(proofs=[]), "a technical point needs at least one proof"),
        (mixed(proofs=[]), "a mixed point needs at least one proof"),
        (mixed(evidence=[]), "a mixed point needs evidence supplied by the site"),
        (
            mixed(evidence=[{"kind": "generated-report", "description": "Rapport"}]),
            "a mixed point needs evidence supplied by the site",
        ),
        (organisational(evidence=[]), "an organisational point needs evidence supplied"),
        (
            technical(na_by_design="Hors périmètre."),
            "the check-list offers no N/A for this point",
        ),
    ],
)
def test_incoherent_points_are_refused(data: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        Point.model_validate(data)


def test_a_technical_point_out_of_scope_by_design_needs_no_proof() -> None:
    point = Point.model_validate(
        technical(allows_na=True, na_by_design="Hors périmètre.", proofs=[])
    )
    assert point.proofs == ()


def test_proof_ids_are_unique_within_a_point() -> None:
    proof = technical()["proofs"][0]
    with pytest.raises(ValidationError, match="proof ids must be unique"):
        Point.model_validate(technical(proofs=[proof, proof]))


@pytest.mark.parametrize(
    "test",
    [
        "tests/test_network.py::test_flow[tcp]",  # one parametrisation, not the function
        "src/eds/cli.py::main",  # not a test
        "tests/test_network.py",  # a whole file
    ],
)
def test_a_proof_names_one_whole_test_function(test: str) -> None:
    proof = technical()["proofs"][0] | {"test": test}
    with pytest.raises(ValidationError, match="String should match pattern"):
        Point.model_validate(technical(proofs=[proof]))


def test_a_proof_may_wait_for_its_test() -> None:
    proof = technical()["proofs"][0] | {"test": None}
    assert Point.model_validate(technical(proofs=[proof])).proofs[0].test is None


def test_only_a_technical_point_needs_no_declaration() -> None:
    assert not Point.model_validate(technical()).needs_declaration
    assert Point.model_validate(mixed()).needs_declaration
    assert Point.model_validate(organisational()).needs_declaration


def test_framework_sections_are_unique() -> None:
    sections = [{"id": "1", "title": "A"}, {"id": "1", "title": "B"}]
    with pytest.raises(ValidationError, match="section ids must be unique"):
        Framework.model_validate(FRAMEWORK | {"sections": sections})


def test_only_a_piece_the_platform_produces_names_an_export() -> None:
    piece = {"kind": "config-export", "description": "Matrice de flux déployée"}
    assert Evidence.model_validate(piece | {"export": "flow-matrix"}).export is Export.FLOW_MATRIX
    assert Evidence.model_validate(piece).export is None
    with pytest.raises(ValidationError, match="a piece the site supplies cannot name"):
        Evidence.model_validate(piece | {"kind": "site-document", "export": "flow-matrix"})
    with pytest.raises(ValidationError):
        Evidence.model_validate(piece | {"export": "unknown-export"})


def test_every_export_says_what_the_platform_draws_it_from() -> None:
    assert {export: export.origin for export in Export} == {
        Export.FLOW_MATRIX: Origin.INVENTORY,
        Export.HOST_RULESETS: Origin.INVENTORY,
        Export.TLS_PARAMETERS: Origin.PROOFS,
        Export.SIGN_IN_TRIAL: Origin.PROOFS,
        Export.ENTITLEMENT_PROFILES: Origin.RELEASE,
    }
