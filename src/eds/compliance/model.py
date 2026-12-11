"""The compliance registry's data model.

One `Point` per row of a regulator's check-list. A point names the component
that owns it, the proofs (automated tests) that establish its technical part,
and the evidence a site must add for whatever no test can establish.

Text fields rendered into the audit dossier (`title`, `criterion`, `response`,
`claim`, `description`, `label`) are in French: the dossier is read by French
data-protection officers and by the CNIL.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, StringConstraints, model_validator

Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$")]
PointId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9]+([.-][A-Za-z0-9]+)*$")]
SectionId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9]+([.-][A-Za-z0-9]+)*$")]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
# A whole test function or method, never one parametrisation of it.
TestId = Annotated[str, StringConstraints(pattern=r"^tests/[\w./-]+\.py(::\w+){1,2}$")]

# Roadmap phases: 0 framing … 7 pilot.
LAST_PHASE = 7


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class PointType(StrEnum):
    """Who can establish the point."""

    TECHNICAL = "technical"  # the platform alone, by its proofs
    MIXED = "mixed"  # the platform's proofs and a human validation
    ORGANISATIONAL = "organisational"  # the site alone, by its documents


class ProofScope(StrEnum):
    """What a proof is run against."""

    PRODUCT = "product"  # the code of a release, in continuous integration
    DEPLOYMENT = "deployment"  # an installed platform: the lab, or a site


class EvidenceKind(StrEnum):
    CONFIG_EXPORT = "config-export"  # configuration exported from the platform
    SCAN_REPORT = "scan-report"  # output of a scanner run on the platform
    GENERATED_REPORT = "generated-report"  # report the platform produces
    SITE_DOCUMENT = "site-document"  # document the site supplies
    SITE_ATTESTATION = "site-attestation"  # validation a named person records

    @property
    def from_site(self) -> bool:
        return self in (EvidenceKind.SITE_DOCUMENT, EvidenceKind.SITE_ATTESTATION)


class Proof(Model):
    """An automated test and the single claim it establishes."""

    id: Slug
    scope: ProofScope
    claim: Text
    # None while the owning component is not built yet.
    test: TestId | None = None


class Origin(StrEnum):
    """What the platform draws a piece from."""

    RELEASE = "release"  # the product itself: the same for every site
    INVENTORY = "inventory"  # the site's inventory
    PROOFS = "proofs"  # what the deployment proofs observed on the site


class Export(StrEnum):
    """A piece the platform produces itself, for the dossier to attach."""

    FLOW_MATRIX = "flow-matrix"
    HOST_RULESETS = "host-rulesets"
    TLS_PARAMETERS = "tls-parameters"
    SIGN_IN_TRIAL = "sign-in-trial"
    ENTITLEMENT_PROFILES = "entitlement-profiles"

    @property
    def origin(self) -> Origin:
        return _ORIGINS[self]


_ORIGINS = {
    Export.FLOW_MATRIX: Origin.INVENTORY,
    Export.HOST_RULESETS: Origin.INVENTORY,
    Export.TLS_PARAMETERS: Origin.PROOFS,
    Export.SIGN_IN_TRIAL: Origin.PROOFS,
    Export.ENTITLEMENT_PROFILES: Origin.RELEASE,
}


class Evidence(Model):
    kind: EvidenceKind
    description: Text
    # Set when the platform produces this piece itself; the dossier then attaches it.
    export: Export | None = None

    @model_validator(mode="after")
    def _only_the_platform_exports(self) -> Self:
        if self.export is not None and self.kind.from_site:
            raise ValueError("a piece the site supplies cannot name an `export`")
        return self


class Point(Model):
    id: PointId
    # Position in the regulator's check-list, which fixes the dossier's order.
    row: int = Field(ge=1)
    section: SectionId
    title: Text
    criterion: Text
    checklist_page: int = Field(ge=1)
    allows_na: bool
    type: PointType
    component: Slug
    phase: int = Field(ge=0, le=LAST_PHASE)
    response: Text
    # Set when the product's scope makes the point not applicable.
    na_by_design: Text | None = None
    proofs: tuple[Proof, ...] = ()
    evidence: tuple[Evidence, ...] = ()

    @model_validator(mode="after")
    def _is_coherent(self) -> Self:
        proof_ids = [proof.id for proof in self.proofs]
        if len(proof_ids) != len(set(proof_ids)):
            raise ValueError("proof ids must be unique within a point")
        if self.na_by_design is not None and not self.allows_na:
            raise ValueError("na_by_design is set but the check-list offers no N/A for this point")
        needs_site = any(evidence.kind.from_site for evidence in self.evidence)
        match self.type:
            case PointType.TECHNICAL:
                if not self.proofs and self.na_by_design is None:
                    raise ValueError("a technical point needs at least one proof")
            case PointType.MIXED:
                if not self.proofs:
                    raise ValueError("a mixed point needs at least one proof")
                if not needs_site:
                    raise ValueError("a mixed point needs evidence supplied by the site")
            case PointType.ORGANISATIONAL:
                if not needs_site:
                    raise ValueError("an organisational point needs evidence supplied by the site")
        return self

    @property
    def needs_declaration(self) -> bool:
        """Whether a person at the site must attest the point."""
        return self.type is not PointType.TECHNICAL


class Section(Model):
    id: SectionId
    title: Text


class Framework(Model):
    """A regulator's check-list: its identity and the order of its sections."""

    id: Slug
    title: Text
    publisher: Text
    version: Text
    checklist_url: HttpUrl
    reference_url: HttpUrl
    sections: tuple[Section, ...]

    @model_validator(mode="after")
    def _sections_are_unique(self) -> Self:
        ids = [section.id for section in self.sections]
        if len(ids) != len(set(ids)):
            raise ValueError("section ids must be unique")
        return self


class Component(Model):
    id: Slug
    label: Text
    phase: int = Field(ge=0, le=LAST_PHASE)
