"""The registry this repository ships: what must stay true as it grows."""

from __future__ import annotations

from pathlib import Path

import pytest

from eds.compliance.model import Proof
from eds.compliance.registry import Registry, check_test_references, load_registry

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
