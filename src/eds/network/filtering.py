"""Each host's filtering rules, derived from the flow matrix and nothing else.

The same derivation serves three readers: the firewall (`render_nftables`),
the auditor (`render_flow_table`) and the deployment proofs (`is_declared`),
so what is enforced, what is documented and what is tested cannot drift.
"""

from __future__ import annotations

from dataclasses import dataclass
from ipaddress import IPv4Network, IPv6Network
from typing import Literal

from eds.network.matrix import Channel, Flow, FlowMatrix
from eds.network.topology import Address, Network, Topology, resolve

TABLE = "eds_blueprint"
# What a refused packet is logged under, followed by its direction.
REFUSED = "eds-blueprint drop"
CHANNEL_LABELS = {Channel.SSH: "SSH", Channel.TLS: "TLS", Channel.CLEARTEXT: "En clair"}


@dataclass(frozen=True)
class Rule:
    """One accepted flow, seen from one host."""

    direction: Literal["in", "out"]
    flow: str
    protocol: Literal["tcp", "udp"]
    port: int
    peers: tuple[Network, ...]


def _port(flow: Flow, topology: Topology) -> int:
    if flow.port is not None:
        return flow.port
    port = topology.externals[flow.destination].port
    assert port is not None  # noqa: S101 - guaranteed by topology.check
    return port


def _widest[N: (IPv4Network, IPv6Network)](networks: list[N]) -> list[N]:
    """`networks` in address order, without those another one already contains."""
    return sorted(
        network
        for network in networks
        if not any(network != other and network.subnet_of(other) for other in networks)
    )


def _sorted(networks: set[Network]) -> tuple[Network, ...]:
    """Each peer once, IPv4 first: a network inside another one adds nothing."""
    v4 = _widest([network for network in networks if isinstance(network, IPv4Network)])
    v6 = _widest([network for network in networks if isinstance(network, IPv6Network)])
    return (*v4, *v6)


def host_rules(matrix: FlowMatrix, topology: Topology, host_name: str) -> tuple[Rule, ...]:
    """The flows `host_name` accepts and opens, in the matrix's order."""
    topology.host(host_name)  # an unknown host is an error, not an empty ruleset
    rules = []
    for flow in matrix.flows:
        sources = resolve(flow.source, topology)
        destinations = resolve(flow.destination, topology)
        port = _port(flow, topology)
        if host_name in destinations:
            peers = {network for owner, network in sources.items() if owner != host_name}
            if peers:
                rules.append(Rule("in", flow.id, flow.protocol, port, _sorted(peers)))
        if host_name in sources:
            peers = {network for owner, network in destinations.items() if owner != host_name}
            if peers:
                rules.append(Rule("out", flow.id, flow.protocol, port, _sorted(peers)))
    return tuple(rules)


def is_declared(
    matrix: FlowMatrix,
    topology: Topology,
    *,
    source: Address,
    destination: Address,
    protocol: Literal["tcp", "udp"],
    port: int,
) -> bool:
    """Whether the matrix declares a flow from `source` to `destination` on that port."""
    for flow in matrix.flows:
        if flow.protocol != protocol or _port(flow, topology) != port:
            continue
        from_source = any(source in net for net in resolve(flow.source, topology).values())
        to_destination = any(
            destination in net for net in resolve(flow.destination, topology).values()
        )
        if from_source and to_destination:
            return True
    return False


def _element(network: Network) -> str:
    single = network.num_addresses == 1
    return str(network.network_address) if single else str(network)


def _accept(rule: Rule) -> list[str]:
    """nftables statements for a rule: one per peer, the way `nft` prints them."""
    side = "saddr" if rule.direction == "in" else "daddr"
    return [
        f"{'ip' if peer.version == 4 else 'ip6'} {side} {_element(peer)} "
        f'{rule.protocol} dport {rule.port} accept comment "{rule.flow}"'
        for peer in rule.peers
    ]


def render_table(matrix: FlowMatrix, topology: Topology, host_name: str) -> str:
    """The platform's table on `host_name`, as `nft list table` prints it once loaded.

    Default deny on input, forward and output; what it accepts is exactly what
    the matrix declares for this host.
    """
    rules = host_rules(matrix, topology, host_name)
    neighbour_discovery = "nd-neighbor-solicit, nd-neighbor-advert"

    def chain(name: str, direction: Literal["in", "out"], interface: str) -> list[str]:
        accepted = [line for rule in rules if rule.direction == direction for line in _accept(rule)]
        return [
            f"    chain {name} {{",
            f"        type filter hook {name} priority filter; policy drop;",
            "        ct state established,related accept",
            "        ct state invalid drop",
            f'        {interface} "lo" accept',
            f"        icmpv6 type {{ {neighbour_discovery} }} ip6 hoplimit 255 accept",
            *(f"        {line}" for line in accepted),
            f'        limit rate 10/minute burst 5 packets log prefix "{REFUSED} {direction}: "',
            "    }",
        ]

    lines = [
        f"table inet {TABLE} {{",
        *chain("input", "in", "iif"),
        "",
        "    chain forward {",
        "        type filter hook forward priority filter; policy drop;",
        "    }",
        "",
        *chain("output", "out", "oif"),
        "}",
        "",
    ]
    return "\n".join(lines)


def render_nftables(matrix: FlowMatrix, topology: Topology, host_name: str) -> str:
    """The complete nftables configuration file of `host_name`.

    Loading it replaces the platform's table, and only that table, atomically.
    """
    host = topology.host(host_name)
    zones = ", ".join(sorted(zone.value for zone in host.zones))
    lines = [
        "#!/usr/sbin/nft -f",
        "# Generated from the flow matrix. Do not edit: the next run overwrites this file.",
        f"# Host: {host.name} ({host.address}), zones: {zones}",
        "",
        f"table inet {TABLE}",
        f"delete table inet {TABLE}",
        "",
        render_table(matrix, topology, host_name),
    ]
    return "\n".join(lines)


def _describe(party: str, topology: Topology) -> str:
    members = []
    for owner, network in resolve(party, topology).items():
        element = _element(network)
        members.append(element if owner.startswith(f"{party}:") else f"{owner} {element}")
    return f"{party} ({', '.join(members)})" if members else f"{party} (aucun hôte)"


def render_flow_table(matrix: FlowMatrix, topology: Topology) -> str:
    """The deployed flow matrix as a Markdown table, for the audit dossier."""
    lines = [
        "# Matrice de flux déployée",
        "",
        "Tout flux absent de ce tableau est rejeté par le pare-feu de chaque hôte, "
        "en entrée comme en sortie.",
        "",
        "| Flux | Source | Destination | Protocole | Port | Protection | Objet |",
        "| --- | --- | --- | --- | ---: | --- | --- |",
    ]
    for flow in matrix.flows:
        lines.append(
            f"| `{flow.id}` | {_describe(flow.source, topology)} "
            f"| {_describe(flow.destination, topology)} | {flow.protocol} "
            f"| {_port(flow, topology)} | {CHANNEL_LABELS[flow.channel]} | {flow.purpose} |"
        )
    cleartext = [flow for flow in matrix.flows if flow.cleartext_reason is not None]
    if cleartext:
        lines += [
            "",
            "## Flux en clair",
            "",
            "Ces flux ne sont pas chiffrés. Chacun va vers un service de l'établissement.",
            "",
            *(f"- `{flow.id}` : {flow.cleartext_reason}." for flow in cleartext),
        ]
    lines.append("")
    return "\n".join(lines)


def probe_ports(matrix: FlowMatrix, topology: Topology) -> tuple[int, ...]:
    """The TCP ports worth probing between hosts: every declared one."""
    return tuple(sorted({_port(flow, topology) for flow in matrix.flows if flow.protocol == "tcp"}))
