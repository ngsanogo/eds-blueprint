from __future__ import annotations

import ssl
from pathlib import Path
from typing import Any

import yaml

from eds.backup.save import LONGEST_DAYS
from eds.network.matrix import Channel, Zone, platform_matrix
from eds.pki.policy import GROUPS, suite_conforms
from eds.traces import purge
from eds.traces.purge import retention

DEPLOY = Path(__file__).parents[2] / "deploy"
ROLE = DEPLOY / "roles" / "traces"
# The groups of the policy, under the names OpenSSL's configuration takes.
CONFIGURED_AS = {"P-256": "prime256v1", "P-384": "secp384r1", "P-521": "secp521r1"}


def defaults() -> dict[str, Any]:
    read: dict[str, Any] = yaml.safe_load(
        (ROLE / "defaults" / "main.yml").read_text(encoding="utf-8")
    )
    return read


def test_the_collector_is_where_the_matrix_sends_traces() -> None:
    flow = {flow.id: flow for flow in platform_matrix().flows}["traces"]
    assert flow.channel is Channel.TLS
    assert (flow.source, flow.destination) == ("platform", Zone.SERVICES)
    settings = defaults()
    assert settings["traces_port"] == flow.port
    assert "groups['services']" in settings["traces_collector"]
    # The collector lets in the hosts of every zone.
    assert all(f"'{zone.value}'" in settings["traces_senders"] for zone in Zone)


def test_traces_travel_within_the_tls_policy() -> None:
    tls = defaults()["traces_tls"]
    assert tls["MinProtocol"] == "TLSv1.2"
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.set_ciphers(tls["CipherString"])
    before_tls13 = {
        cipher["name"] for cipher in context.get_ciphers() if cipher["protocol"] != "TLSv1.3"
    }
    assert before_tls13
    assert all(suite_conforms("TLSv1.2", suite) for suite in before_tls13)
    assert {CONFIGURED_AS.get(name, name) for name in tls["Groups"].split(":")} <= GROUPS


def test_the_role_installs_the_purge_the_product_proves() -> None:
    settings = defaults()
    source = settings["traces_tool_source"].replace("{{ playbook_dir }}", str(DEPLOY))
    assert Path(source).resolve() == Path(purge.__file__).resolve()
    days, copies = settings["traces_retention_days"], settings["traces_copies_days"]
    assert retention(days, copies) == days


def test_the_purge_counts_the_copies_the_backups_keep() -> None:
    """A trace's copy outlives it by what a backup lives on the storage, and no more."""
    assert defaults()["traces_copies_days"] == LONGEST_DAYS
