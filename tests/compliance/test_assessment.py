from __future__ import annotations

from datetime import date
from typing import Any

from eds.compliance.assessment import Answer, PointAssessment, ProofStatus, assess, gate
from eds.compliance.evidence import EvidenceRun, Outcome
from eds.compliance.model import ProofScope
from eds.compliance.registry import load_registry
from eds.compliance.site import Declaration, DeclaredAnswer, Site
from tests.support import RegistryWriter, evidence_run, mixed, organisational, technical

TEST = "tests/test_network.py::test_undeclared_flow_is_dropped"
PRODUCT = frozenset({ProofScope.PRODUCT})
PASSED = [evidence_run({TEST: Outcome.PASSED})]


def attested() -> Declaration:
    return Declaration(
        answer=DeclaredAnswer.TRUE, attested_by="DPO", attested_on=date(2026, 11, 30)
    )


def site_with(**declarations: Declaration) -> Site:
    return Site(name="Centre hospitalier d'exemple", declarations=declarations)


def assess_one(
    write_registry: RegistryWriter,
    point: dict[str, Any],
    runs: list[EvidenceRun],
    declaration: Declaration | None = None,
) -> PointAssessment:
    registry = load_registry(write_registry([organisational(row=1), point | {"row": 2}]), "demo")
    site = site_with(**{point["id"]: declaration}) if declaration is not None else None
    return assess(registry, runs, site)[1]


class TestTechnicalPoint:
    def test_true_when_every_proof_passed(self, write_registry: RegistryWriter) -> None:
        result = assess_one(write_registry, technical(), PASSED)
        assert result.answer is Answer.TRUE
        assert result.reasons == ()
        assert result.proofs[0].status is ProofStatus.PASSED
        assert result.proofs[0].run is PASSED[0]

    def test_false_when_a_proof_failed(self, write_registry: RegistryWriter) -> None:
        runs = [evidence_run({TEST: Outcome.FAILED})]
        result = assess_one(write_registry, technical(), runs)
        assert result.answer is Answer.FALSE
        assert result.reasons == ("« Un flux non déclaré est rejeté. » : preuve en échec",)

    def test_pending_when_the_proof_was_skipped(self, write_registry: RegistryWriter) -> None:
        runs = [evidence_run({TEST: Outcome.SKIPPED})]
        result = assess_one(write_registry, technical(), runs)
        assert result.answer is Answer.PENDING
        assert result.proofs[0].status is ProofStatus.SKIPPED

    def test_pending_when_no_run_reports_the_proof(self, write_registry: RegistryWriter) -> None:
        result = assess_one(write_registry, technical(), [])
        assert result.answer is Answer.PENDING
        assert result.proofs[0].status is ProofStatus.MISSING

    def test_pending_while_the_test_is_not_written(self, write_registry: RegistryWriter) -> None:
        proof = technical()["proofs"][0] | {"test": None}
        result = assess_one(write_registry, technical(proofs=[proof]), PASSED)
        assert result.answer is Answer.PENDING
        assert result.proofs[0].status is ProofStatus.PLANNED
        assert "non encore implémentée" in result.reasons[0]

    def test_a_run_on_the_code_does_not_establish_a_deployment_claim(
        self, write_registry: RegistryWriter
    ) -> None:
        proof = technical()["proofs"][0] | {"scope": "deployment"}
        result = assess_one(write_registry, technical(proofs=[proof]), PASSED)
        assert result.answer is Answer.PENDING
        assert result.proofs[0].status is ProofStatus.MISSING

    def test_a_failure_outweighs_what_is_only_unproven(
        self, write_registry: RegistryWriter
    ) -> None:
        planned = {
            "id": "declared-flow-open",
            "scope": "product",
            "claim": "Un flux déclaré est joignable.",
        }
        point = technical(proofs=[technical()["proofs"][0], planned])
        runs = [evidence_run({TEST: Outcome.FAILED})]
        result = assess_one(write_registry, point, runs)
        assert result.answer is Answer.FALSE
        assert len(result.reasons) == 2


class TestNotApplicable:
    def test_by_design_without_proof(self, write_registry: RegistryWriter) -> None:
        point = technical(allows_na=True, na_by_design="Aucune saisie manuelle.", proofs=[])
        result = assess_one(write_registry, point, [])
        assert result.answer is Answer.NA
        assert result.reasons == ("Aucune saisie manuelle.",)

    def test_by_design_holds_only_while_its_proof_passes(
        self, write_registry: RegistryWriter
    ) -> None:
        point = technical(allows_na=True, na_by_design="Données génétiques refusées.")
        assert assess_one(write_registry, point, PASSED).answer is Answer.NA
        assert assess_one(write_registry, point, []).answer is Answer.PENDING
        failed = [evidence_run({TEST: Outcome.FAILED})]
        assert assess_one(write_registry, point, failed).answer is Answer.FALSE

    def test_declared_by_the_site(self, write_registry: RegistryWriter) -> None:
        declaration = Declaration(answer=DeclaredAnswer.NA, justification="Aucun export.")
        result = assess_one(write_registry, technical(allows_na=True), [], declaration)
        assert result.answer is Answer.NA
        assert result.reasons == ("Aucun export.",)


class TestMixedPoint:
    def test_needs_both_the_proof_and_the_declaration(self, write_registry: RegistryWriter) -> None:
        assert assess_one(write_registry, mixed(), PASSED, attested()).answer is Answer.TRUE

        without_declaration = assess_one(write_registry, mixed(), PASSED)
        assert without_declaration.answer is Answer.PENDING
        assert without_declaration.reasons == ("déclaration de l'établissement manquante",)

        without_proof = assess_one(write_registry, mixed(), [], attested())
        assert without_proof.answer is Answer.PENDING

    def test_false_when_the_site_declares_it_false(self, write_registry: RegistryWriter) -> None:
        declaration = Declaration(
            answer=DeclaredAnswer.FALSE, justification="Revue non réalisée cette année."
        )
        result = assess_one(write_registry, mixed(), PASSED, declaration)
        assert result.answer is Answer.FALSE
        assert result.reasons == ("Revue non réalisée cette année.",)


class TestOrganisationalPoint:
    def test_follows_the_declaration(self, write_registry: RegistryWriter) -> None:
        registry = load_registry(write_registry([organisational()]), "demo")
        (pending,) = assess(registry, [], None)
        assert pending.answer is Answer.PENDING
        (true,) = assess(registry, [], site_with(**{"1.1": attested()}))
        assert true.answer is Answer.TRUE
        assert true.reasons == ()


class TestGate:
    def test_passes_when_named_tests_are_green(self, write_registry: RegistryWriter) -> None:
        registry = load_registry(write_registry(), "demo")
        assert gate(registry, PASSED, scopes=PRODUCT, release=False) == []

    def test_refuses_a_proof_that_did_not_pass(self, write_registry: RegistryWriter) -> None:
        registry = load_registry(write_registry([organisational(), technical()]), "demo")
        for runs in ([evidence_run({TEST: Outcome.FAILED})], []):
            (violation,) = gate(registry, runs, scopes=PRODUCT, release=False)
            assert violation.startswith("SEC-1/undeclared-flow-dropped")

    def test_leaves_other_scopes_alone(self, write_registry: RegistryWriter) -> None:
        proof = technical()["proofs"][0] | {"scope": "deployment"}
        root = write_registry([organisational(), technical(proofs=[proof])])
        registry = load_registry(root, "demo")
        assert gate(registry, [], scopes=PRODUCT, release=False) == []
        assert len(gate(registry, [], scopes=frozenset(ProofScope), release=False)) == 1

    def test_tolerates_a_planned_proof_until_the_release(
        self, write_registry: RegistryWriter
    ) -> None:
        proof = technical()["proofs"][0] | {"test": None}
        root = write_registry([organisational(), technical(proofs=[proof])])
        registry = load_registry(root, "demo")
        assert gate(registry, [], scopes=PRODUCT, release=False) == []
        assert gate(registry, [], scopes=PRODUCT, release=True) == [
            "SEC-1/undeclared-flow-dropped: no test proves this claim yet"
        ]

    def test_a_release_does_not_wait_for_optional_proofs_of_organisational_points(
        self, write_registry: RegistryWriter
    ) -> None:
        proof = technical()["proofs"][0] | {"test": None}
        registry = load_registry(write_registry([organisational(proofs=[proof])]), "demo")
        assert gate(registry, [], scopes=PRODUCT, release=True) == []
