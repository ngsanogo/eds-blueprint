"""Answering each check-list point from proofs and declarations.

The check-list knows three answers: Vrai, Faux, N/A. This adds a fourth,
"À établir", for a point nobody has established yet: it is never rendered as
Vrai, so that an incomplete dossier cannot be mistaken for a conforming one.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from eds.compliance.evidence import EvidenceRun, Outcome, merge_outcomes
from eds.compliance.model import Point, PointType, Proof, ProofScope
from eds.compliance.registry import Registry
from eds.compliance.site import DeclaredAnswer, Site


class Answer(StrEnum):
    TRUE = "Vrai"
    FALSE = "Faux"
    NA = "N/A"
    PENDING = "À établir"


class ProofStatus(StrEnum):
    PASSED = "réussie"
    FAILED = "en échec"
    SKIPPED = "non exécutée"  # the test ran but skipped
    MISSING = "absente du relevé"  # the test exists but no run reports it
    PLANNED = "à venir"  # the test is not written yet

    @property
    def explanation(self) -> str:
        return {
            ProofStatus.PASSED: "preuve réussie",
            ProofStatus.FAILED: "preuve en échec",
            ProofStatus.SKIPPED: "preuve non exécutée",
            ProofStatus.MISSING: "preuve absente des relevés fournis",
            ProofStatus.PLANNED: "preuve non encore implémentée",
        }[self]


@dataclass(frozen=True)
class ProofResult:
    proof: Proof
    status: ProofStatus
    run: EvidenceRun | None  # the run the status comes from, when there is one


@dataclass(frozen=True)
class PointAssessment:
    point: Point
    answer: Answer
    proofs: tuple[ProofResult, ...]
    # Why the answer is not Vrai; for N/A, why the point does not apply.
    reasons: tuple[str, ...]


def _proof_results(
    point: Point, outcomes: dict[str, tuple[Outcome, EvidenceRun]]
) -> tuple[ProofResult, ...]:
    results = []
    for proof in point.proofs:
        if proof.test is None:
            results.append(ProofResult(proof, ProofStatus.PLANNED, None))
            continue
        found = outcomes.get(proof.test)
        if found is None:
            results.append(ProofResult(proof, ProofStatus.MISSING, None))
            continue
        outcome, run = found
        if run.scope is not proof.scope:
            # A deployment claim is not established by a run on the code alone.
            results.append(ProofResult(proof, ProofStatus.MISSING, None))
            continue
        status = {
            Outcome.PASSED: ProofStatus.PASSED,
            Outcome.FAILED: ProofStatus.FAILED,
            Outcome.SKIPPED: ProofStatus.SKIPPED,
        }[outcome]
        results.append(ProofResult(proof, status, run))
    return tuple(results)


def _assess_point(
    point: Point, outcomes: dict[str, tuple[Outcome, EvidenceRun]], site: Site | None
) -> PointAssessment:
    proofs = _proof_results(point, outcomes)
    declaration = site.declarations.get(point.id) if site is not None else None

    if declaration is not None and declaration.answer is DeclaredAnswer.NA:
        assert declaration.justification is not None  # noqa: S101 - enforced by the model
        return PointAssessment(point, Answer.NA, proofs, (declaration.justification,))

    failed = [result for result in proofs if result.status is ProofStatus.FAILED]
    unproven = [
        result for result in proofs if result.status not in (ProofStatus.PASSED, ProofStatus.FAILED)
    ]
    reasons = [
        f"« {result.proof.claim} » : {result.status.explanation}" for result in failed + unproven
    ]

    if point.na_by_design is not None:
        # The exclusion only holds while what enforces it is proven.
        if failed:
            return PointAssessment(point, Answer.FALSE, proofs, tuple(reasons))
        if unproven:
            return PointAssessment(point, Answer.PENDING, proofs, tuple(reasons))
        return PointAssessment(point, Answer.NA, proofs, (point.na_by_design,))

    declared_false = declaration is not None and declaration.answer is DeclaredAnswer.FALSE
    if declared_false:
        assert declaration is not None and declaration.justification is not None  # noqa: S101
        reasons.append(declaration.justification)
    awaiting_declaration = point.needs_declaration and declaration is None
    if awaiting_declaration:
        reasons.append("déclaration de l'établissement manquante")

    if failed or declared_false:
        answer = Answer.FALSE
    elif unproven or awaiting_declaration:
        answer = Answer.PENDING
    else:
        answer = Answer.TRUE
    return PointAssessment(point, answer, proofs, tuple(reasons))


def assess(
    registry: Registry, runs: list[EvidenceRun], site: Site | None
) -> tuple[PointAssessment, ...]:
    """Answer every point of the registry, in check-list order."""
    outcomes = merge_outcomes(runs)
    return tuple(_assess_point(point, outcomes, site) for point in registry.points)


def gate(
    registry: Registry,
    runs: list[EvidenceRun],
    *,
    scopes: frozenset[ProofScope],
    release: bool,
) -> list[str]:
    """Reasons to refuse a change or a release; empty when it may go.

    Always: every proof of the given scopes that names a test must have
    passed. For a release: no technical or mixed point may be left with a
    proof that has no test, whatever its scope.
    """
    outcomes = merge_outcomes(runs)
    violations = []
    for point in registry.points:
        for result in _proof_results(point, outcomes):
            proof = result.proof
            if result.status is ProofStatus.PLANNED:
                if release and point.type is not PointType.ORGANISATIONAL:
                    violations.append(f"{point.id}/{proof.id}: no test proves this claim yet")
            elif proof.scope in scopes and result.status is not ProofStatus.PASSED:
                violations.append(
                    f"{point.id}/{proof.id}: {proof.test} did not pass ({result.status.name})"
                )
    return violations
