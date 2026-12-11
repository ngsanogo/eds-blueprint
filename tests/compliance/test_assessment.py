from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from eds.compliance.assessment import Answer, PointAssessment, ProofStatus, assess, gate
from eds.compliance.evidence import EvidenceError, EvidenceRun, Outcome, Target
from eds.compliance.model import ProofScope
from eds.compliance.registry import load_registry
from eds.compliance.site import Declaration, DeclaredAnswer, Site
from tests.support import (
    PLANNED_PROOF,
    RegistryWriter,
    evidence_run,
    mixed,
    organisational,
    partial,
    planned,
    technical,
)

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
        result = assess_one(write_registry, planned(technical()), PASSED)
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
        runs = [evidence_run({TEST: Outcome.FAILED})]
        result = assess_one(write_registry, partial(technical()), runs)
        assert result.answer is Answer.FALSE
        assert len(result.reasons) == 2


class TestWhatIsNotDelivered:
    """A point with a proof still to write is never "Vrai", whatever else is green."""

    @pytest.mark.parametrize("point", [planned(technical()), partial(technical())])
    def test_a_technical_point_stays_to_be_established(
        self, write_registry: RegistryWriter, point: dict[str, Any]
    ) -> None:
        result = assess_one(write_registry, point, PASSED)
        assert result.answer is Answer.PENDING
        assert result.label == "À établir"

    @pytest.mark.parametrize("point", [planned(mixed()), partial(mixed())])
    def test_a_declaration_does_not_make_up_for_a_missing_proof(
        self, write_registry: RegistryWriter, point: dict[str, Any]
    ) -> None:
        assert assess_one(write_registry, point, PASSED, attested()).answer is Answer.PENDING


class TestNotApplicable:
    def test_by_design_is_only_a_promise_until_its_proof_is_written(
        self, write_registry: RegistryWriter
    ) -> None:
        point = planned(technical(allows_na=True, na_by_design="Aucune saisie manuelle."))
        for runs in ([], PASSED):
            result = assess_one(write_registry, point, runs)
            assert result.answer is Answer.PENDING
            assert "non encore implémentée" in result.reasons[0]

    def test_by_design_needs_every_one_of_its_proofs(self, write_registry: RegistryWriter) -> None:
        point = partial(technical(allows_na=True, na_by_design="Données génétiques refusées."))
        result = assess_one(write_registry, point, PASSED)
        assert result.proofs[0].status is ProofStatus.PASSED
        assert result.answer is Answer.PENDING

    def test_by_design_holds_only_while_its_proof_passes(
        self, write_registry: RegistryWriter
    ) -> None:
        point = technical(allows_na=True, na_by_design="Données génétiques refusées.")
        proven = assess_one(write_registry, point, PASSED)
        assert proven.answer is Answer.NA
        assert proven.reasons == ("Données génétiques refusées.",)
        assert assess_one(write_registry, point, []).answer is Answer.PENDING
        skipped = [evidence_run({TEST: Outcome.SKIPPED})]
        assert assess_one(write_registry, point, skipped).answer is Answer.PENDING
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


DEPLOYED = technical()["proofs"][0] | {"scope": "deployment"}
ON_LAB = [evidence_run({TEST: Outcome.PASSED}, target=Target.LAB)]
ON_SITE = [evidence_run({TEST: Outcome.PASSED}, target=Target.SITE)]


class TestWhereTheProofsRan:
    """The lab's results never stand in for a site's."""

    def test_a_target_says_which_proofs_it_can_establish(self) -> None:
        assert Target.CODE.scope is ProofScope.PRODUCT
        assert Target.LAB.scope is Target.SITE.scope is ProofScope.DEPLOYMENT

    def test_an_answer_from_the_lab_is_written_as_the_labs(
        self, write_registry: RegistryWriter
    ) -> None:
        point = technical(proofs=[DEPLOYED])
        on_lab = assess_one(write_registry, point, ON_LAB)
        assert (on_lab.answer, on_lab.on_lab, on_lab.label) == (Answer.TRUE, True, "Vrai (lab)")
        on_site = assess_one(write_registry, point, ON_SITE)
        assert (on_site.answer, on_site.on_lab, on_site.label) == (Answer.TRUE, False, "Vrai")

    def test_a_failure_and_an_exclusion_seen_on_the_lab_are_the_labs_too(
        self, write_registry: RegistryWriter
    ) -> None:
        failed = [evidence_run({TEST: Outcome.FAILED}, target=Target.LAB)]
        assert assess_one(write_registry, technical(proofs=[DEPLOYED]), failed).label == (
            "Faux (lab)"
        )
        excluded = technical(allows_na=True, na_by_design="Aucun export.", proofs=[DEPLOYED])
        assert assess_one(write_registry, excluded, ON_LAB).label == "N/A (lab)"

    def test_what_the_lab_leaves_to_establish_carries_no_mark(
        self, write_registry: RegistryWriter
    ) -> None:
        awaiting = assess_one(write_registry, mixed(proofs=[DEPLOYED]), ON_LAB)
        assert (awaiting.answer, awaiting.on_lab, awaiting.label) == (
            Answer.PENDING,
            False,
            "À établir",
        )

    def test_a_proof_of_the_code_is_not_the_labs(self, write_registry: RegistryWriter) -> None:
        runs = [*PASSED, evidence_run({}, target=Target.LAB)]
        assert assess_one(write_registry, technical(), runs).label == "Vrai"

    def test_the_lab_is_not_read_with_a_sites_declarations(
        self, write_registry: RegistryWriter
    ) -> None:
        with pytest.raises(EvidenceError, match="say nothing about an establishment"):
            assess_one(write_registry, mixed(proofs=[DEPLOYED]), ON_LAB, attested())

    def test_the_lab_is_not_read_with_a_sites_evidence(
        self, write_registry: RegistryWriter
    ) -> None:
        root = write_registry([organisational(), technical(proofs=[DEPLOYED])])
        registry = load_registry(root, "demo")
        with pytest.raises(EvidenceError, match="never stand in for a site's"):
            assess(registry, ON_LAB + ON_SITE, None)
        with pytest.raises(EvidenceError, match="never stand in for a site's"):
            gate(registry, ON_LAB + ON_SITE, scopes=frozenset(ProofScope), release=False)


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
        root = write_registry([organisational(), planned(technical())])
        registry = load_registry(root, "demo")
        assert gate(registry, [], scopes=PRODUCT, release=False) == []
        assert gate(registry, [], scopes=PRODUCT, release=True) == [
            "SEC-1/purge-after-retention: no test proves this claim yet"
        ]

    def test_a_release_does_not_wait_for_optional_proofs_of_organisational_points(
        self, write_registry: RegistryWriter
    ) -> None:
        point = organisational(
            state="planned", planned="Un registre gardera la décision.", proofs=[PLANNED_PROOF]
        )
        registry = load_registry(write_registry([point]), "demo")
        assert gate(registry, [], scopes=PRODUCT, release=True) == []
