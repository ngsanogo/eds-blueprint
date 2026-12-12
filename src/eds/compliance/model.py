"""The compliance registry's data model.

One `Point` per row of a regulator's check-list. A point names the component
that owns it, the proofs (automated tests) that establish its technical part,
and the evidence a site must add for whatever no test can establish.

A point also says what is delivered today. `response` holds only what the
platform does and a test proves; `planned` holds what it is meant to do, in
the future tense; `establishment` holds what only the site can establish.
`state` names which of these a reader is looking at, and is checked against
the proofs: nothing reads as delivered that no test proves.

Text fields rendered into the dossier (`title`, `criterion`, `response`,
`planned`, `establishment`, `na_by_design`, `claim`, `description`, `label`)
are in French: the dossier is meant for the data-protection officer and the
teams of a French establishment. Criteria are the project's paraphrases; the
official wording is the regulator's, at the addresses the framework names.
"""

from __future__ import annotations

from datetime import date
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


class State(StrEnum):
    """What the platform delivers of a point today, as its proofs show."""

    DELIVERED = "delivered"  # every proof names a test
    PARTIAL = "partial"  # some proofs name a test, the others wait for theirs
    PLANNED = "planned"  # no proof names a test: nothing is delivered
    SITE = "site"  # no proof at all: the site alone establishes the point

    @classmethod
    def of(cls, proofs: tuple[Proof, ...]) -> State:
        """The state the proofs of a point show."""
        written = sum(proof.test is not None for proof in proofs)
        if not proofs:
            return cls.SITE
        if written == len(proofs):
            return cls.DELIVERED
        return cls.PARTIAL if written else cls.PLANNED


class Origin(StrEnum):
    """What the platform draws a piece from."""

    RELEASE = "release"  # the product itself: the same for every site
    INVENTORY = "inventory"  # the site's inventory
    SOURCES = "sources"  # the site's catalogue of sources
    PROOFS = "proofs"  # what the deployment proofs observed on the site


class Export(StrEnum):
    """A piece the platform produces itself, for the dossier to attach."""

    FLOW_MATRIX = "flow-matrix"
    HOST_RULESETS = "host-rulesets"
    TLS_PARAMETERS = "tls-parameters"
    SIGN_IN_TRIAL = "sign-in-trial"
    TRACE_REVIEW = "trace-review"
    ENTITLEMENT_PROFILES = "entitlement-profiles"
    DATA_DICTIONARY = "data-dictionary"
    SOURCE_CATALOGUE = "source-catalogue"

    @property
    def origin(self) -> Origin:
        return _ORIGINS[self]


_ORIGINS = {
    Export.FLOW_MATRIX: Origin.INVENTORY,
    Export.HOST_RULESETS: Origin.INVENTORY,
    Export.TLS_PARAMETERS: Origin.PROOFS,
    Export.SIGN_IN_TRIAL: Origin.PROOFS,
    Export.TRACE_REVIEW: Origin.PROOFS,
    Export.ENTITLEMENT_PROFILES: Origin.RELEASE,
    Export.DATA_DICTIONARY: Origin.RELEASE,
    Export.SOURCE_CATALOGUE: Origin.SOURCES,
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
    # What is delivered today; it must be the state the proofs show.
    state: State
    # What the platform does today: every sentence of it rests on a proof that names a test.
    response: Text | None = None
    # What the platform is meant to do, in the future tense: not delivered, not proven.
    planned: Text | None = None
    # What only the site can establish, by its documents or a person's attestation.
    establishment: Text | None = None
    # Why the product's scope makes the point not applicable; its proofs show the exclusion holds.
    na_by_design: Text | None = None
    proofs: tuple[Proof, ...] = ()
    evidence: tuple[Evidence, ...] = ()

    @model_validator(mode="after")
    def _is_coherent(self) -> Self:
        proof_ids = [proof.id for proof in self.proofs]
        if len(proof_ids) != len(set(proof_ids)):
            raise ValueError("proof ids must be unique within a point")
        if self.na_by_design is not None:
            if not self.allows_na:
                raise ValueError(
                    "na_by_design is set but the check-list offers no N/A for this point"
                )
            if not self.proofs:
                raise ValueError(
                    "na_by_design needs at least one proof: an exclusion nothing tests is a promise"
                )
        needs_site = any(evidence.kind.from_site for evidence in self.evidence)
        match self.type:
            case PointType.TECHNICAL:
                if not self.proofs:
                    raise ValueError("a technical point needs at least one proof")
                if self.establishment is not None:
                    raise ValueError(
                        "a technical point leaves nothing to the site: it takes no `establishment`"
                    )
            case PointType.MIXED:
                if not self.proofs:
                    raise ValueError("a mixed point needs at least one proof")
                if not needs_site:
                    raise ValueError("a mixed point needs evidence supplied by the site")
            case PointType.ORGANISATIONAL:
                if not needs_site:
                    raise ValueError("an organisational point needs evidence supplied by the site")
                if self.establishment is None:
                    raise ValueError(
                        "an organisational point says what the site establishes: "
                        "`establishment` is missing"
                    )
        return self

    @model_validator(mode="after")
    def _says_only_what_is_delivered(self) -> Self:
        shown = State.of(self.proofs)
        if self.state is not shown:
            raise ValueError(
                f"state is `{self.state.value}` but the proofs show `{shown.value}`: "
                f"{sum(proof.test is not None for proof in self.proofs)} of "
                f"{len(self.proofs)} proofs name a test"
            )
        # `response` is the present tense: it exists only where a test proves something.
        delivers = self.state in (State.DELIVERED, State.PARTIAL)
        if delivers and self.response is None:
            raise ValueError(f"a `{self.state.value}` point says what is delivered in `response`")
        if not delivers and self.response is not None:
            raise ValueError(
                f"a `{self.state.value}` point delivers nothing yet: it takes no `response`, "
                "what is meant goes in `planned`"
            )
        # `planned` is the future tense: it exists only where something is still to come.
        awaits = self.state in (State.PARTIAL, State.PLANNED)
        if awaits and self.planned is None:
            raise ValueError(f"a `{self.state.value}` point says what is to come in `planned`")
        if self.state is State.DELIVERED and self.planned is not None:
            raise ValueError(
                "a `delivered` point has nothing left to plan: a claim still to come is a proof "
                "without a test"
            )
        return self

    @property
    def needs_declaration(self) -> bool:
        """Whether a person at the site must attest the point."""
        return self.type is not PointType.TECHNICAL


class Section(Model):
    id: SectionId
    title: Text


class Framework(Model):
    """A regulator's check-list: its identity, its source and the order of its sections.

    The registry paraphrases the check-list; the regulator's own wording is the
    reference, and these fields say exactly where it is.
    """

    id: Slug
    # The official title of the text the check-list goes with.
    title: Text
    publisher: Text
    # The act that adopted the text, with its number and date.
    adopted_by: Text
    adopted_on: date
    # Where the act, the text and the check-list are published.
    act_url: HttpUrl
    reference_url: HttpUrl
    checklist_url: HttpUrl
    checklist_published_on: date
    # The day the check-list was read to write the registry's paraphrases.
    checklist_consulted_on: date
    # The conditions the publisher states for reusing its texts, and where it states them.
    reuse_terms: Text
    reuse_terms_url: HttpUrl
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
