"""A site's topology: which host carries which zones, at which address.

It is read from the Ansible inventory, the one place where a site describes
itself:

- a group per zone (`admin`, `services`, …) lists the hosts of that zone;
- each of those hosts sets `eds_blueprint_address`, its address on the platform's
  network;
- `eds_blueprint_externals` gives the addresses of the parties outside the platform
  that the flow matrix names (resolvers, time servers, package mirror, …).
"""

from __future__ import annotations

from ipaddress import IPv4Address, IPv4Network, IPv6Address, IPv6Network
from typing import Any

from pydantic import Field, ValidationError

from eds.compliance.model import Model
from eds.network.matrix import SEPARATED, FlowMatrix, Zone

type Address = IPv4Address | IPv6Address
type Network = IPv4Network | IPv6Network


class Host(Model):
    name: str
    address: Address
    zones: frozenset[Zone]


class ExternalParty(Model):
    networks: tuple[Network, ...] = Field(min_length=1)
    port: int | None = Field(default=None, ge=1, le=65535)


class Topology(Model):
    hosts: tuple[Host, ...]
    externals: dict[str, ExternalParty]

    def host(self, name: str) -> Host:
        for host in self.hosts:
            if host.name == name:
                return host
        raise KeyError(name)

    def in_zone(self, zone: Zone) -> tuple[Host, ...]:
        return tuple(host for host in self.hosts if zone in host.zones)


class TopologyError(Exception):
    """The inventory does not describe a usable topology; `problems` says why."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("\n".join(problems))
        self.problems = problems


def _network_of(address: Address) -> Network:
    return IPv4Network(address) if isinstance(address, IPv4Address) else IPv6Network(address)


def check(topology: Topology, matrix: FlowMatrix) -> list[str]:
    """Why this topology cannot carry the platform; empty when it can."""
    problems = []
    for zone in Zone:
        if not topology.in_zone(zone):
            problems.append(f"zone `{zone.value}` has no host")

    seen: dict[Address, str] = {}
    for host in topology.hosts:
        if host.address in seen:
            problems.append(
                f"`{host.name}` and `{seen[host.address]}` share the address {host.address}"
            )
        seen[host.address] = host.name
        for pair in sorted(SEPARATED, key=sorted):
            if pair <= host.zones:
                first, second = sorted(zone.value for zone in pair)
                problems.append(
                    f"`{host.name}` carries `{first}` and `{second}`, which never share a host"
                )

    for external in matrix.externals:
        party = topology.externals.get(external.id)
        if party is None:
            problems.append(
                f"external `{external.id}` is not declared in `eds_blueprint_externals`"
            )
            continue
        if external.site_port and party.port is None:
            problems.append(f"external `{external.id}` needs a `port`")
        if not external.site_port and party.port is not None:
            problems.append(f"external `{external.id}`: the flow matrix fixes its port")
        for network in party.networks:
            inside = [host.name for host in topology.hosts if host.address in network]
            if inside:
                problems.append(
                    f"external `{external.id}`: {network} contains platform host(s) "
                    f"{', '.join(sorted(inside))}"
                )
    for name in sorted(set(topology.externals) - {external.id for external in matrix.externals}):
        problems.append(f"external `{name}` is not a party of the flow matrix")
    return problems


def from_inventory(inventory: dict[str, Any], matrix: FlowMatrix) -> Topology:
    """Build and check the topology from `ansible-inventory --list` output."""
    hostvars: dict[str, dict[str, Any]] = inventory.get("_meta", {}).get("hostvars", {})
    zones_of: dict[str, set[Zone]] = {}
    for zone in Zone:
        for name in inventory.get(zone.value, {}).get("hosts", []):
            zones_of.setdefault(name, set()).add(zone)

    problems = []
    hosts = []
    externals: dict[str, Any] | None = None
    for name in sorted(zones_of):
        variables = hostvars.get(name, {})
        address = variables.get("eds_blueprint_address")
        if address is None:
            problems.append(f"`{name}` has no `eds_blueprint_address`")
            continue
        try:
            hosts.append(Host(name=name, address=address, zones=frozenset(zones_of[name])))
        except ValidationError:
            problems.append(f"`{name}`: `{address}` is not an IP address")
        declared = variables.get("eds_blueprint_externals")
        if externals is None:
            externals = declared
        elif declared != externals:
            problems.append(f"`{name}` sees a different `eds_blueprint_externals` than other hosts")
    if not zones_of:
        problems.append("no host belongs to a zone group")

    parties = {}
    for external_id, data in (externals or {}).items():
        try:
            parties[external_id] = ExternalParty.model_validate(data)
        except ValidationError as error:
            for item in error.errors():
                where = ".".join(str(part) for part in item["loc"])
                problems.append(f"external `{external_id}`: {where}: {item['msg']}")
    if problems:
        raise TopologyError(problems)

    topology = Topology(hosts=tuple(hosts), externals=parties)
    problems = check(topology, matrix)
    if problems:
        raise TopologyError(problems)
    return topology


def resolve(party: str, topology: Topology) -> dict[str, Network]:
    """The networks a party of the matrix stands for, by owner name.

    A platform host is one network of a single address under its own name; an
    external's networks are keyed by the external's name and the network.
    """
    if party == "platform":
        return {host.name: _network_of(host.address) for host in topology.hosts}
    if party in {zone.value for zone in Zone}:
        return {host.name: _network_of(host.address) for host in topology.in_zone(Zone(party))}
    return {f"{party}:{network}": network for network in topology.externals[party].networks}
