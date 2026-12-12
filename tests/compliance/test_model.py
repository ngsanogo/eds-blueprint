from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from eds.compliance.model import Evidence, Export, Framework, Origin, Point, State
from tests.support import FRAMEWORK, mixed, organisational, partial, planned, technical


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
        (
            technical(allows_na=True, na_by_design="Hors périmètre.", proofs=[]),
            "na_by_design needs at least one proof",
        ),
        (
            technical(establishment="L'établissement relit les règles."),
            "a technical point leaves nothing to the site",
        ),
        (
            organisational(establishment=None),
            "an organisational point says what the site establishes",
        ),
    ],
)
def test_incoherent_points_are_refused(data: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        Point.model_validate(data)


def test_a_point_out_of_scope_by_design_names_the_proof_of_its_exclusion() -> None:
    point = Point.model_validate(technical(allows_na=True, na_by_design="Hors périmètre."))
    assert [proof.id for proof in point.proofs] == ["undeclared-flow-dropped"]


def test_the_state_of_a_point_is_what_its_proofs_show() -> None:
    assert {State.of(Point.model_validate(data).proofs) for data in (technical(), mixed())} == {
        State.DELIVERED
    }
    assert Point.model_validate(partial(technical())).state is State.PARTIAL
    assert Point.model_validate(planned(mixed())).state is State.PLANNED
    assert Point.model_validate(organisational()).state is State.SITE


@pytest.mark.parametrize(
    ("data", "shown"),
    [
        (technical(state="partial", planned="Une purge suivra."), "delivered"),
        (technical(state="planned"), "delivered"),
        (partial(technical()) | {"state": "delivered"}, "partial"),
        (partial(technical()) | {"state": "planned"}, "partial"),
        (planned(technical()) | {"state": "delivered"}, "planned"),
        (planned(technical()) | {"state": "partial"}, "planned"),
        (organisational(state="delivered"), "site"),
        (mixed(state="site"), "delivered"),
    ],
)
def test_a_state_the_proofs_do_not_show_is_refused(data: dict[str, Any], shown: str) -> None:
    with pytest.raises(ValidationError, match=f"but the proofs show `{shown}`"):
        Point.model_validate(data)


@pytest.mark.parametrize(
    ("data", "message"),
    [
        # Nothing reads as done that no test proves.
        (
            planned(technical()) | {"response": "Une purge supprime toute donnée échue."},
            "a `planned` point delivers nothing yet: it takes no `response`",
        ),
        (
            organisational(response="La plateforme garde la décision."),
            "a `site` point delivers nothing yet: it takes no `response`",
        ),
        # What is done and what is to come are both said, each in its place.
        (technical(response=None), "a `delivered` point says what is delivered in `response`"),
        (
            partial(technical()) | {"response": None},
            "a `partial` point says what is delivered in `response`",
        ),
        (
            partial(technical()) | {"planned": None},
            "a `partial` point says what is to come in `planned`",
        ),
        (
            planned(technical()) | {"planned": None},
            "a `planned` point says what is to come in `planned`",
        ),
        (
            technical(planned="Une purge suivra."),
            "a `delivered` point has nothing left to plan",
        ),
    ],
)
def test_what_is_delivered_and_what_is_planned_are_kept_apart(
    data: dict[str, Any], message: str
) -> None:
    with pytest.raises(ValidationError, match=message):
        Point.model_validate(data)


def test_a_point_left_to_the_site_may_say_what_the_platform_will_bring() -> None:
    point = Point.model_validate(organisational(planned="Un registre en gardera la date."))
    assert point.state is State.SITE
    assert point.response is None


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
    assert Point.model_validate(planned(technical())).proofs[0].test is None


def test_only_a_technical_point_needs_no_declaration() -> None:
    assert not Point.model_validate(technical()).needs_declaration
    assert Point.model_validate(mixed()).needs_declaration
    assert Point.model_validate(organisational()).needs_declaration


@pytest.mark.parametrize(
    "field",
    [
        "adopted_by",
        "adopted_on",
        "act_url",
        "reference_url",
        "checklist_url",
        "checklist_published_on",
        "checklist_consulted_on",
        "reuse_terms",
        "reuse_terms_url",
    ],
)
def test_a_framework_says_exactly_where_its_official_text_is(field: str) -> None:
    Framework.model_validate(FRAMEWORK)
    without = {key: value for key, value in FRAMEWORK.items() if key != field}
    with pytest.raises(ValidationError, match=field):
        Framework.model_validate(without)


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
        Export.TRACE_REVIEW: Origin.PROOFS,
        Export.ENTITLEMENT_PROFILES: Origin.RELEASE,
        Export.DATA_DICTIONARY: Origin.RELEASE,
        Export.SOURCE_CATALOGUE: Origin.SOURCES,
    }
