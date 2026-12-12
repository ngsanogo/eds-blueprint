from __future__ import annotations

import re
from ipaddress import ip_network

import pytest

from eds.network.filtering import (
    Rule,
    host_rules,
    is_declared,
    probe_ports,
    render_flow_table,
    render_nftables,
    render_table,
)
from eds.network.matrix import FlowMatrix, platform_matrix
from eds.network.topology import Topology, from_inventory, resolve
from tests.support import EXTERNALS, SMALL_FORMAT, inventory

MATRIX = platform_matrix()
TOPOLOGY = from_inventory(inventory(), MATRIX)

# What a ruleset accepts besides declared flows: answers to what it let through,
# the host talking to itself, and IPv6 neighbour discovery.
BASELINE = {
    "ct state established,related accept",
    'iif "lo" accept',
    'oif "lo" accept',
    "icmpv6 type { nd-neighbor-solicit, nd-neighbor-advert } ip6 hoplimit 255 accept",
}
FLOW_LINE = re.compile(
    r"^(?P<family>ip6?) (?P<side>[sd]addr) (?P<peer>[0-9a-f.:/]+) "
    r'(?P<protocol>tcp|udp) dport (?P<port>\d+) accept comment "(?P<flow>[a-z0-9-]+)"$'
)


def accepted(ruleset: str) -> list[str]:
    return [line.strip() for line in ruleset.splitlines() if "accept" in line]


def with_flow(matrix: FlowMatrix, **flow: object) -> FlowMatrix:
    data = matrix.model_dump()
    data["flows"] = [*data["flows"], flow]
    return FlowMatrix.model_validate(data)


# A flow the platform does not need.
EXTRA = {
    "id": "extra",
    "source": "intake",
    "destination": "warehouse",
    "protocol": "tcp",
    "port": 5499,
    "channel": "tls",
    "purpose": "Flux de plus",
}


def test_default_deny_in_every_direction() -> None:
    ruleset = render_nftables(MATRIX, TOPOLOGY, "eds")
    for hook in ("input", "forward", "output"):
        assert f"type filter hook {hook} priority filter; policy drop;" in ruleset


def test_only_the_platform_table_is_replaced() -> None:
    ruleset = render_nftables(MATRIX, TOPOLOGY, "eds")
    assert "flush ruleset" not in ruleset
    assert ruleset.index("delete table inet eds_blueprint") < ruleset.index(
        "table inet eds_blueprint {"
    )


@pytest.mark.parametrize("host", sorted(SMALL_FORMAT))
def test_accepted_flows_come_only_from_the_matrix(host: str) -> None:
    """Every `accept` of a host's ruleset is the baseline or a declared flow."""
    flows = {flow.id: flow for flow in MATRIX.flows}
    own = ip_network(TOPOLOGY.host(host).address)
    from_matrix = 0
    for line in accepted(render_nftables(MATRIX, TOPOLOGY, host)):
        if line in BASELINE:
            continue
        match = FLOW_LINE.match(line)
        assert match is not None, f"an accept rule has no declared flow behind it: {line}"
        flow = flows[match["flow"]]
        assert match["protocol"] == flow.protocol
        expected_port = flow.port or TOPOLOGY.externals[flow.destination].port
        assert int(match["port"]) == expected_port

        inbound = match["side"] == "saddr"
        mine, theirs = (
            (flow.destination, flow.source) if inbound else (flow.source, flow.destination)
        )
        assert host in resolve(mine, TOPOLOGY), f"{host} is not a party of `{flow.id}`"
        allowed = set(resolve(theirs, TOPOLOGY).values()) - {own}
        assert ip_network(match["peer"]) in allowed, f"`{flow.id}` opens more than declared"
        from_matrix += 1
    assert from_matrix == sum(len(rule.peers) for rule in host_rules(MATRIX, TOPOLOGY, host))


def test_a_flow_exists_exactly_when_the_matrix_declares_it() -> None:
    before = render_nftables(MATRIX, TOPOLOGY, "eds")
    assert "5499" not in before

    declared = with_flow(MATRIX, **EXTRA)
    warehouse = render_nftables(declared, TOPOLOGY, "eds")
    intake = render_nftables(declared, TOPOLOGY, "nom")
    assert 'ip saddr 192.0.2.12 tcp dport 5499 accept comment "extra"' in warehouse
    assert 'ip daddr 192.0.2.13 tcp dport 5499 accept comment "extra"' in intake
    # No other host hears of it, and nothing else changed for those two.
    for host in ("adm", "svc", "esp"):
        assert render_nftables(declared, TOPOLOGY, host) == render_nftables(MATRIX, TOPOLOGY, host)
    assert set(accepted(warehouse)) - set(accepted(before)) == {
        'ip saddr 192.0.2.12 tcp dport 5499 accept comment "extra"'
    }


def test_rules_per_host() -> None:
    assert host_rules(MATRIX, TOPOLOGY, "adm")[:2] == (
        Rule("in", "bastion-entry", "tcp", 22, (ip_network("192.0.2.1"),)),
        Rule(
            "out",
            "administration",
            "tcp",
            22,
            tuple(ip_network(f"192.0.2.{last}") for last in (11, 12, 13, 14)),
        ),
    )
    inbound = [rule for rule in host_rules(MATRIX, TOPOLOGY, "eds") if rule.direction == "in"]
    assert inbound == [
        Rule("in", "administration", "tcp", 22, (ip_network("192.0.2.10"),)),
        Rule("in", "warehouse-loading", "tcp", 5432, (ip_network("192.0.2.12"),)),
    ]


def test_a_host_never_needs_a_rule_to_reach_itself() -> None:
    co_located = with_flow(MATRIX, **(EXTRA | {"destination": "nominative"}))
    assert "5499" not in render_nftables(co_located, TOPOLOGY, "nom")


def test_an_unknown_host_has_no_ruleset() -> None:
    with pytest.raises(KeyError):
        render_nftables(MATRIX, TOPOLOGY, "absent")


def test_declared_flows_and_rules_agree() -> None:
    """`is_declared`, which the deployment proofs trust, matches the generated rules."""
    declared = with_flow(MATRIX, **EXTRA)
    ports = (*probe_ports(declared, TOPOLOGY), 8080)
    for source in TOPOLOGY.hosts:
        for destination in TOPOLOGY.hosts:
            if source is destination:
                continue
            for port in ports:
                expected = is_declared(
                    declared,
                    TOPOLOGY,
                    source=source.address,
                    destination=destination.address,
                    protocol="tcp",
                    port=port,
                )
                source_net = ip_network(source.address)
                destination_net = ip_network(destination.address)
                let_in = any(
                    rule.direction == "in" and rule.port == port and source_net in rule.peers
                    for rule in host_rules(declared, TOPOLOGY, destination.name)
                )
                let_out = any(
                    rule.direction == "out" and rule.port == port and destination_net in rule.peers
                    for rule in host_rules(declared, TOPOLOGY, source.name)
                )
                assert let_in == let_out == expected, (source.name, destination.name, port)


def test_is_declared_knows_externals_and_protocols() -> None:
    adm = TOPOLOGY.host("adm").address
    eds = TOPOLOGY.host("eds").address
    workstation = TOPOLOGY.externals["admin-workstations"].networks[0].network_address
    resolver = TOPOLOGY.externals["dns"].networks[0].network_address

    def declared(source: object, destination: object, protocol: str, port: int) -> bool:
        return is_declared(
            MATRIX,
            TOPOLOGY,
            source=source,  # type: ignore[arg-type]
            destination=destination,  # type: ignore[arg-type]
            protocol=protocol,  # type: ignore[arg-type]
            port=port,
        )

    assert declared(workstation, adm, "tcp", 22)
    assert not declared(workstation, eds, "tcp", 22)
    assert declared(adm, eds, "tcp", 22)
    assert not declared(eds, adm, "tcp", 22)
    assert declared(eds, resolver, "udp", 53)
    assert not declared(eds, resolver, "udp", 123)


def test_probe_ports_are_the_declared_tcp_ports() -> None:
    assert probe_ports(MATRIX, TOPOLOGY) == (
        *(22, 53, 443, 587, 636, 2222),
        *(2514, 3142, 5432, 8443, 30344),
    )


def test_networks_and_ipv6_are_rendered_per_family() -> None:
    externals = EXTERNALS | {
        "admin-workstations": {"networks": ["198.51.100.0/24", "2001:db8:1::/64"]}
    }
    hosts = SMALL_FORMAT | {"adm": ("2001:db8::10", ["admin"])}
    topology: Topology = from_inventory(inventory(hosts, externals), MATRIX)

    bastion = render_nftables(MATRIX, topology, "adm")
    assert 'ip saddr 198.51.100.0/24 tcp dport 22 accept comment "bastion-entry"' in bastion
    assert 'ip6 saddr 2001:db8:1::/64 tcp dport 22 accept comment "bastion-entry"' in bastion
    warehouse = render_nftables(MATRIX, topology, "eds")
    assert 'ip6 saddr 2001:db8::10 tcp dport 22 accept comment "administration"' in warehouse


def test_the_flow_table_lists_every_flow_with_its_addresses() -> None:
    table = render_flow_table(MATRIX, TOPOLOGY)
    assert table.startswith("# Matrice de flux déployée\n")
    assert (
        "| `bastion-entry` | admin-workstations (192.0.2.1) | admin (adm 192.0.2.10) "
        "| tcp | 22 | SSH | Accès des administrateurs au bastion |"
    ) in table
    assert "| `packages` |" in table
    assert "| tcp | 3142 | En clair |" in table
    assert table.count("\n| `") == len(MATRIX.flows)
    assert "\n## Flux en clair\n" in table
    assert "- `time` : Heure seulement, aucune donnée de l'entrepôt ;" in table


def test_a_matrix_without_cleartext_says_nothing_of_it() -> None:
    flows = [flow for flow in MATRIX.flows if flow.cleartext_reason is None]
    used = {party for flow in flows for party in (flow.source, flow.destination)}
    externals = [external for external in MATRIX.externals if external.id in used]
    encrypted = FlowMatrix(externals=tuple(externals), flows=tuple(flows))
    assert "Flux en clair" not in render_flow_table(encrypted, TOPOLOGY)


def test_a_network_inside_another_is_not_repeated() -> None:
    externals = EXTERNALS | {
        "admin-workstations": {
            "networks": ["198.51.100.0/24", "198.51.100.7", "198.51.100.128/25", "203.0.113.9"]
        }
    }
    topology = from_inventory(inventory(externals=externals), MATRIX)
    (entry,) = [rule for rule in host_rules(MATRIX, topology, "adm") if rule.direction == "in"]
    assert entry.peers == (ip_network("198.51.100.0/24"), ip_network("203.0.113.9"))


def test_the_file_loads_the_table_and_replaces_only_it() -> None:
    table = render_table(MATRIX, TOPOLOGY, "eds")
    file = render_nftables(MATRIX, TOPOLOGY, "eds")
    assert table.startswith("table inet eds_blueprint {\n")
    assert file.endswith(table)
    assert file.removesuffix(table).splitlines() == [
        "#!/usr/sbin/nft -f",
        "# Generated from the flow matrix. Do not edit: the next run overwrites this file.",
        "# Host: eds (192.0.2.13), zones: warehouse",
        "",
        "table inet eds_blueprint",
        "delete table inet eds_blueprint",
        "",
    ]
