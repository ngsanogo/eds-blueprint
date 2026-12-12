"""The registry this repository ships: what must stay true as it grows."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from eds.compliance.assessment import Answer, PointAssessment, assess
from eds.compliance.evidence import EvidenceRun, Outcome, Target
from eds.compliance.model import PointType, Proof, ProofScope, State
from eds.compliance.registry import Registry, check_test_references, load_registry
from eds.compliance.site import Declaration, DeclaredAnswer, Site
from eds.compliance.stats import count, render_markdown
from tests.support import evidence_run

PROJECT_ROOT = Path(__file__).resolve().parents[2]
# Rows of the CNIL check-list: a point is never dropped, only answered.
CHECKLIST_ROWS = 116


@pytest.fixture(scope="module")
def registry() -> Registry:
    return load_registry(PROJECT_ROOT / "compliance")


def test_every_checklist_row_has_its_point(registry: Registry) -> None:
    assert len(registry.points) == CHECKLIST_ROWS


def test_named_tests_exist(registry: Registry) -> None:
    assert check_test_references(registry, PROJECT_ROOT) == []


def test_a_point_never_lands_before_its_component(registry: Registry) -> None:
    early = [
        point.id
        for point in registry.points
        if point.phase < registry.components[point.component].phase
    ]
    assert early == []


def test_a_proof_shared_by_several_points_is_one_proof(registry: Registry) -> None:
    """The same proof id means the same claim, scope and test wherever it appears."""
    seen: dict[str, Proof] = {}
    conflicting = []
    for point in registry.points:
        for proof in point.proofs:
            if seen.setdefault(proof.id, proof) != proof:
                conflicting.append(f"{point.id}/{proof.id}")
    assert conflicting == []


def every_proof_green(registry: Registry, installation: Target) -> list[EvidenceRun]:
    """The best evidence there can be today: each test the registry names, passed."""
    named: dict[ProofScope, dict[str, Outcome]] = {scope: {} for scope in ProofScope}
    for point in registry.points:
        for proof in point.proofs:
            if proof.test is not None:
                named[proof.scope][proof.test] = Outcome.PASSED
    return [
        evidence_run(named[ProofScope.PRODUCT]),
        evidence_run(named[ProofScope.DEPLOYMENT], target=installation),
    ]


def every_point_attested(registry: Registry) -> Site:
    attested = Declaration(
        answer=DeclaredAnswer.TRUE, attested_by="DPO", attested_on=date(2026, 12, 1)
    )
    return Site(
        name="Centre hospitalier d'exemple",
        declarations={point.id: attested for point in registry.points if point.needs_declaration},
    )


def established(assessments: tuple[PointAssessment, ...]) -> dict[State, set[str]]:
    found: dict[State, set[str]] = {state: set() for state in State}
    for item in assessments:
        if item.answer.established:
            found[item.point.state].add(item.point.id)
    return found


def test_nothing_planned_is_established_even_with_every_proof_green(registry: Registry) -> None:
    """Not on the lab, and not on a site whose every declaration is made."""
    on_lab = assess(registry, every_proof_green(registry, Target.LAB), None)
    on_site = assess(
        registry, every_proof_green(registry, Target.SITE), every_point_attested(registry)
    )
    for assessments in (on_lab, on_site):
        found = established(assessments)
        assert found[State.PLANNED] == set()
        assert found[State.PARTIAL] == set()
    # What a site can establish today: what is delivered, and what is its own. A
    # delivered point the platform rules out by design answers that it does not apply.
    established_today = [p for p in registry.points if p.state in (State.DELIVERED, State.SITE)]
    ruled_out = {point.id for point in established_today if point.na_by_design is not None}
    assert {item.point.id for item in on_site if item.answer is Answer.NA} == ruled_out
    assert {item.point.id for item in on_site if item.answer is Answer.TRUE} == {
        point.id for point in established_today
    } - ruled_out


def test_an_exclusion_by_design_is_not_applicable_only_once_proven(registry: Registry) -> None:
    excluded = {point.id: point for point in registry.points if point.na_by_design is not None}
    assert set(excluded) == {"SEC-ALI-2", "SEC-LOG-6.1", "SEC-LOG-6.2", "SEC-PSE-4"}
    answers = {
        item.point.id: item.answer
        for item in assess(registry, every_proof_green(registry, Target.SITE), None)
        if item.point.id in excluded
    }
    for point_id, point in excluded.items():
        proven = point.state is State.DELIVERED
        assert answers[point_id] is (Answer.NA if proven else Answer.PENDING), point_id


def test_the_lab_establishes_nothing_under_a_sites_name(registry: Registry) -> None:
    on_lab = assess(registry, every_proof_green(registry, Target.LAB), None)
    for item in on_lab:
        if not item.answer.established:
            continue
        # Only a technical point is settled without a site, and the lab's mark says where.
        assert item.point.type is PointType.TECHNICAL, item.point.id
        deployed = any(proof.scope is ProofScope.DEPLOYMENT for proof in item.point.proofs)
        assert item.on_lab is deployed, item.point.id
        assert item.label.endswith("(lab)") is deployed, item.point.id


def test_a_point_left_to_the_site_is_organisational(registry: Registry) -> None:
    for point in registry.points:
        assert (point.state is State.SITE) is (point.type is PointType.ORGANISATIONAL), point.id


COVERAGE = ("<!-- registry-coverage:start -->\n", "<!-- registry-coverage:end -->")


def test_the_readme_publishes_the_registrys_own_figures(registry: Registry) -> None:
    """What `eds registry stats --markdown` prints is what the README shows."""
    readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
    start, end = COVERAGE
    assert readme.count(start) == readme.count(end) == 1
    published = readme.split(start)[1].split(end)[0]
    assert published == render_markdown(count(registry)), (
        "the README's coverage figures are stale: paste the output of "
        "`uv run eds registry stats --markdown` between its two markers"
    )
