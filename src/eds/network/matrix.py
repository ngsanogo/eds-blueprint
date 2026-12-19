"""The flow matrix: which party may open which port on which other party."""

from __future__ import annotations

from enum import StrEnum
from functools import cache
from importlib import resources
from itertools import combinations
from typing import Literal, Self

import yaml
from pydantic import Field, model_validator

from eds.compliance.model import Model, Slug, Text

# Stands for every host of the platform, whatever its zones.
PLATFORM = "platform"


class Zone(StrEnum):
    ADMIN = "admin"
    SERVICES = "services"
    INTAKE = "intake"
    NOMINATIVE = "nominative"
    WAREHOUSE = "warehouse"
    WORKSPACES = "workspaces"
    AIRLOCK = "airlock"


# The only zones that may share a host, as a small site has them: identities with what makes
# pseudonyms of them, and a project's data with its one way out.
TOGETHER: frozenset[frozenset[Zone]] = frozenset(
    {
        frozenset({Zone.INTAKE, Zone.NOMINATIVE}),
        frozenset({Zone.WORKSPACES, Zone.AIRLOCK}),
    }
)
# Every other two never do, whatever the size of the installation.
SEPARATED = frozenset(map(frozenset, combinations(Zone, 2))) - TOGETHER


class Channel(StrEnum):
    """What protects a flow on the wire."""

    SSH = "ssh"
    TLS = "tls"
    CLEARTEXT = "cleartext"


class External(Model):
    """A party outside the platform; the site's inventory gives its addresses."""

    id: Slug
    label: Text
    # Whether the site, not the matrix, fixes the port this party listens on.
    site_port: bool = False


class Flow(Model):
    id: Slug
    source: Slug
    destination: Slug
    protocol: Literal["tcp", "udp"]
    # None: the port the site declares for the destination.
    port: int | None = Field(default=None, ge=1, le=65535)
    channel: Channel
    purpose: Text
    # Why this flow may go unencrypted; exported with the flow table.
    cleartext_reason: Text | None = None


class FlowMatrix(Model):
    externals: tuple[External, ...]
    flows: tuple[Flow, ...]

    @model_validator(mode="after")
    def _is_coherent(self) -> Self:
        external_ids = [external.id for external in self.externals]
        if len(external_ids) != len(set(external_ids)):
            raise ValueError("external ids must be unique")
        reserved = {PLATFORM, *(zone.value for zone in Zone)}
        if reserved & set(external_ids):
            raise ValueError("an external cannot take the name of a zone or of the platform")
        flow_ids = [flow.id for flow in self.flows]
        if len(flow_ids) != len(set(flow_ids)):
            raise ValueError("flow ids must be unique")

        site_ports = {external.id for external in self.externals if external.site_port}
        parties = reserved | set(external_ids)
        used: set[str] = set()
        for flow in self.flows:
            for party in (flow.source, flow.destination):
                if party not in parties:
                    raise ValueError(f"flow `{flow.id}`: unknown party `{party}`")
            if flow.source in external_ids and flow.destination in external_ids:
                raise ValueError(f"flow `{flow.id}`: neither end is on the platform")
            if (flow.port is None) != (flow.destination in site_ports):
                raise ValueError(
                    f"flow `{flow.id}`: the port is left to the site exactly when the "
                    "destination is an external that declares its own"
                )
            if (flow.channel is Channel.CLEARTEXT) != (flow.cleartext_reason is not None):
                raise ValueError(
                    f"flow `{flow.id}`: a reason is given exactly when the flow is in cleartext"
                )
            if flow.channel is Channel.CLEARTEXT and flow.destination not in external_ids:
                raise ValueError(
                    f"flow `{flow.id}`: only a flow to one of the site's own services "
                    "may be in cleartext"
                )
            if flow.channel is not Channel.CLEARTEXT and flow.protocol != "tcp":
                raise ValueError(f"flow `{flow.id}`: `{flow.channel}` runs over tcp")
            used |= {flow.source, flow.destination}
        unused = set(external_ids) - used
        if unused:
            raise ValueError(f"externals without any flow: {sorted(unused)}")
        return self

    def external(self, external_id: str) -> External | None:
        for external in self.externals:
            if external.id == external_id:
                return external
        return None


def parse_matrix(text: str) -> FlowMatrix:
    return FlowMatrix.model_validate(yaml.safe_load(text))


@cache
def platform_matrix() -> FlowMatrix:
    """The matrix the platform ships with."""
    source = resources.files("eds.network").joinpath("flows.yaml")
    return parse_matrix(source.read_text(encoding="utf-8"))
