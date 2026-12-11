"""The entitlement profiles: the closed list of ways a person is let in.

A profile says which zones' services its holder uses and which levels of
patient data that opens. The rules below hold whatever the list becomes:
identities are reached by a profile that opens nothing else, and only where
identities are kept; a project's workspace is reached by a profile given for
that project, which does not open the warehouse.
"""

from __future__ import annotations

from enum import StrEnum
from functools import cache
from importlib import resources
from typing import Self

import yaml
from pydantic import Field, model_validator

from eds.compliance.model import Model, Slug, Text
from eds.network.matrix import Zone

# Where identities are: deposits before pseudonymisation, and the correspondence table.
HOLD_IDENTITIES = frozenset({Zone.INTAKE, Zone.NOMINATIVE})


class DataLevel(StrEnum):
    """How close to a patient the data is."""

    AGGREGATED = "aggregated"
    PSEUDONYMISED = "pseudonymised"
    IDENTIFYING = "identifying"


class Validation(StrEnum):
    """Who validates an entitlement before it gives any right."""

    GOVERNANCE = "governance"  # one of the bodies that govern the warehouse
    LINE_MANAGER = "line-manager"  # for those who administer systems and see no data


class Profile(Model):
    id: Slug
    label: Text
    # What a holder does with it, in one sentence: the profile's perimeter.
    scope: Text
    zones: frozenset[Zone] = Field(min_length=1)
    # Always stated; empty for a profile that opens no patient data.
    data: frozenset[DataLevel]
    # An entitlement to it names one approved project.
    per_project: bool = False
    validated_by: Validation

    @model_validator(mode="after")
    def _keeps_the_separations(self) -> Self:
        identifying = DataLevel.IDENTIFYING in self.data
        if identifying and len(self.data) > 1:
            raise ValueError(
                f"profile `{self.id}`: identifying data is never opened with another level"
            )
        if identifying != bool(self.zones & HOLD_IDENTITIES) or (
            identifying and not self.zones <= HOLD_IDENTITIES
        ):
            raise ValueError(
                f"profile `{self.id}`: identifying data and the zones that hold identities "
                "go together, and with nothing else"
            )
        if Zone.WORKSPACES in self.zones and not self.per_project:
            raise ValueError(
                f"profile `{self.id}`: a workspace is opened for one project, by a profile "
                "given per project"
            )
        if {Zone.WORKSPACES, Zone.WAREHOUSE} <= self.zones:
            raise ValueError(
                f"profile `{self.id}`: the warehouse stays out of reach of a project's workspace"
            )
        if self.validated_by is Validation.LINE_MANAGER and self.data:
            raise ValueError(
                f"profile `{self.id}`: access to patient data is validated by the governance"
            )
        return self


class UnknownProfileError(LookupError):
    """An entitlement names a profile that is not in the list."""


class Profiles(Model):
    profiles: tuple[Profile, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _names_each_profile_once(self) -> Self:
        ids = [profile.id for profile in self.profiles]
        if len(ids) != len(set(ids)):
            raise ValueError("profile ids must be unique")
        return self

    def profile(self, profile_id: str) -> Profile:
        for profile in self.profiles:
            if profile.id == profile_id:
                return profile
        raise UnknownProfileError(f"`{profile_id}` is not an entitlement profile")


def parse_profiles(text: str) -> Profiles:
    return Profiles.model_validate(yaml.safe_load(text))


@cache
def platform_profiles() -> Profiles:
    """The profiles the platform ships with."""
    source = resources.files("eds.entitlements").joinpath("profiles.yaml")
    return parse_profiles(source.read_text(encoding="utf-8"))


ZONE_LABELS = {
    Zone.ADMIN: "Administration",
    Zone.SERVICES: "Services communs",
    Zone.INTAKE: "Alimentation",
    Zone.NOMINATIVE: "Nominative",
    Zone.WAREHOUSE: "Entrepôt",
    Zone.WORKSPACES: "Espaces de travail",
    Zone.AIRLOCK: "Sas d'export",
}
DATA_LABELS = {
    DataLevel.AGGREGATED: "agrégées",
    DataLevel.PSEUDONYMISED: "pseudonymisées",
    DataLevel.IDENTIFYING: "directement identifiantes",
}
VALIDATION_LABELS = {
    Validation.GOVERNANCE: "Instance de gouvernance",
    Validation.LINE_MANAGER: "Responsable hiérarchique",
}
NO_DATA = "aucune"


def render_profiles(profiles: Profiles) -> str:
    """The profiles as a Markdown table, for the audit dossier."""
    lines = [
        "# Profils d'habilitation",
        "",
        "La liste est fermée : une habilitation désigne l'un de ces profils. Aucun profil "
        "n'ouvre à la fois des données directement identifiantes et des données pseudonymisées.",
        "",
        "| Profil | Périmètre | Zones | Données ouvertes | Par projet | Validation |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for profile in profiles.profiles:
        zones = ", ".join(ZONE_LABELS[zone] for zone in Zone if zone in profile.zones)
        data = ", ".join(DATA_LABELS[level] for level in DataLevel if level in profile.data)
        lines.append(
            f"| {profile.label} (`{profile.id}`) | {profile.scope} | {zones} | {data or NO_DATA} "
            f"| {'oui' if profile.per_project else 'non'} "
            f"| {VALIDATION_LABELS[profile.validated_by]} |"
        )
    lines.append("")
    return "\n".join(lines)
