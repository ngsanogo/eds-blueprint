from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from eds.network.matrix import (
    SEPARATED,
    Channel,
    FlowMatrix,
    Zone,
    parse_matrix,
    platform_matrix,
)

EXTERNAL = {"id": "dns", "label": "Serveurs de noms"}
FLOW = {
    "id": "name-resolution",
    "source": "platform",
    "destination": "dns",
    "protocol": "udp",
    "port": 53,
    "channel": "cleartext",
    "purpose": "Résolution de noms",
    "cleartext_reason": "Noms de machines seulement",
}
ENCRYPTED = FLOW | {"protocol": "tcp", "channel": "tls", "cleartext_reason": None}


def matrix(externals: list[dict[str, Any]], flows: list[dict[str, Any]]) -> FlowMatrix:
    return FlowMatrix.model_validate({"externals": externals, "flows": flows})


def test_the_shipped_matrix_is_valid() -> None:
    shipped = platform_matrix()
    assert shipped.flows
    assert shipped.external("dns") is not None
    assert shipped.external("absent") is None


def test_the_bastion_is_alone_on_its_host() -> None:
    for zone in Zone:
        if zone is not Zone.ADMIN:
            assert frozenset({Zone.ADMIN, zone}) in SEPARATED


def test_two_pairs_of_zones_alone_may_share_a_host() -> None:
    assert len(SEPARATED) == 19
    assert frozenset({Zone.INTAKE, Zone.NOMINATIVE}) not in SEPARATED
    assert frozenset({Zone.WORKSPACES, Zone.AIRLOCK}) not in SEPARATED


@pytest.mark.parametrize(
    ("externals", "flows", "message"),
    [
        ([EXTERNAL, EXTERNAL], [FLOW], "external ids must be unique"),
        ([EXTERNAL], [FLOW, FLOW], "flow ids must be unique"),
        ([EXTERNAL | {"id": "admin"}], [FLOW], "cannot take the name of a zone"),
        ([EXTERNAL], [FLOW | {"source": "nowhere"}], "unknown party `nowhere`"),
        ([EXTERNAL], [FLOW | {"source": "dns"}], "neither end is on the platform"),
        ([EXTERNAL], [FLOW | {"port": None}], "the port is left to the site exactly when"),
        ([EXTERNAL | {"site_port": True}], [FLOW], "the port is left to the site exactly when"),
        ([EXTERNAL, EXTERNAL | {"id": "ntp"}], [FLOW], "externals without any flow"),
        ([EXTERNAL], [FLOW | {"cleartext_reason": None}], "a reason is given exactly when"),
        ([EXTERNAL], [ENCRYPTED | {"cleartext_reason": "Aucune"}], "a reason is given exactly"),
        (
            [EXTERNAL],
            [FLOW, FLOW | {"id": "inner", "destination": "warehouse"}],
            "only a flow to one of the site's own services may be in cleartext",
        ),
        ([EXTERNAL], [ENCRYPTED | {"protocol": "udp"}], "`tls` runs over tcp"),
    ],
)
def test_incoherent_matrices_are_refused(
    externals: list[dict[str, Any]], flows: list[dict[str, Any]], message: str
) -> None:
    with pytest.raises(ValidationError, match=message):
        matrix(externals, flows)


def test_a_site_port_is_left_out_of_the_matrix() -> None:
    accepted = matrix([EXTERNAL | {"site_port": True}], [FLOW | {"port": None}])
    assert accepted.flows[0].port is None


def test_a_matrix_is_read_from_yaml() -> None:
    text = """
externals:
  - {id: dns, label: Serveurs de noms}
flows:
  - {id: name-resolution, source: platform, destination: dns, protocol: udp, port: 53,
     channel: cleartext, purpose: Résolution de noms, cleartext_reason: Noms seulement}
"""
    assert parse_matrix(text).flows[0].destination == "dns"


def test_nothing_between_two_hosts_of_the_platform_goes_in_cleartext() -> None:
    shipped = platform_matrix()
    site_services = {external.id for external in shipped.externals}
    cleartext = [flow for flow in shipped.flows if flow.channel is Channel.CLEARTEXT]
    assert {flow.destination for flow in cleartext} <= site_services
    assert all(flow.cleartext_reason for flow in cleartext)
    # What does go in cleartext is known by name: a new one is a decision, not an accident.
    assert {flow.id for flow in cleartext} == {
        "name-resolution-udp",
        "name-resolution-tcp",
        "time",
        "packages",
    }
