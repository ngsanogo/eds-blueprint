"""Deployment proofs of the network filtering (SEC-RES-1, SEC-RES-2, 12.2)."""

from __future__ import annotations

import ipaddress

import pytest

from eds.network.filtering import is_declared, render_nftables, render_table
from eds.network.matrix import Flow
from eds.network.topology import Topology, resolve
from tests.deployment.observing import WITNESSES, Site

# The packet went through: something answered, even to say nothing listens.
DELIVERED = {"open", "refused"}
# The packet did not go through.
DROPPED = {"filtered", "denied", "unreachable"}


def _lines(ruleset: str | None) -> list[str]:
    return [line.strip() for line in (ruleset or "").splitlines() if line.strip()]


def _none(problems: list[str]) -> None:
    """Every problem found on the site is reported, not only the first one."""
    if problems:
        pytest.fail("\n".join(problems), pytrace=False)


def test_every_host_denies_by_default(site: Site) -> None:
    """The loaded table drops by default on its three hooks, and comes back at boot."""
    problems = []
    for host in site.topology.hosts:
        seen = site.observations[host.name]
        loaded = _lines(seen.table)
        for hook in ("input", "forward", "output"):
            if f"type filter hook {hook} priority filter; policy drop;" not in loaded:
                problems.append(f"{host.name}: `{hook}` does not drop by default")
        if not seen.loads_at_boot:
            problems.append(f"{host.name}: the ruleset is not loaded at boot")
        if seen.ruleset_file != render_nftables(site.matrix, site.topology, host.name):
            problems.append(f"{host.name}: the ruleset loaded at boot is not the generated one")
    _none(problems)


def test_loaded_rules_are_the_generated_ones(site: Site) -> None:
    """Rule for rule, each host runs what the flow matrix generates: nothing added by hand."""
    problems = []
    for host in site.topology.hosts:
        loaded = _lines(site.observations[host.name].table)
        expected = _lines(render_table(site.matrix, site.topology, host.name))
        if not loaded:
            problems.append(f"{host.name}: the platform's table is not loaded")
            continue
        extra = [f"{host.name}: not generated: {line}" for line in loaded if line not in expected]
        missing = [f"{host.name}: not loaded: {line}" for line in expected if line not in loaded]
        problems += extra + missing
        if loaded != expected and not extra and not missing:
            problems.append(f"{host.name}: the rules are loaded in another order")
    _none(problems)


def _opened_to(address: str, site: Site) -> set[tuple[str, int]]:
    """The doors the matrix opens to an address outside the platform, by host and port."""
    outside = ipaddress.ip_address(address)
    return {
        (host, flow.port)
        for flow in site.matrix.flows
        if flow.source in site.topology.externals and flow.port is not None
        if any(outside in network for network in site.topology.externals[flow.source].networks)
        for host in resolve(flow.destination, site.topology)
    }


def test_an_outside_machine_reaches_no_host(site: Site) -> None:
    """From a machine that is in no zone, every port of every host is silent.

    But for the doors the matrix opens to its address: the lab's one machine
    of this kind is also a source, and may deposit.
    """
    if not site.witnesses:
        pytest.skip(f"no machine in the `{WITNESSES}` group to try from")
    problems = []
    for witness in site.witnesses:
        doors = _opened_to(site.observations[witness].address, site)
        for host in site.topology.hosts:
            for port in site.ports:
                outcome = site.outcome(witness, host.address, port)
                if outcome not in DROPPED and (host.name, port) not in doors:
                    problems.append(f"{witness} -> {host.name}:{port} is {outcome}")
    _none(problems)


def _within_one_host(flow: Flow, topology: Topology) -> bool:
    """Whether both ends of a flow are one and the same host on this site."""
    ends = {*resolve(flow.source, topology), *resolve(flow.destination, topology)}
    return len(ends) == 1


def test_declared_flows_are_open(site: Site) -> None:
    """Every declared TCP flow that starts on a platform host gets through.

    Flows that start outside the platform, and UDP flows, cannot be told apart
    from here; `test_loaded_rules_are_the_generated_ones` covers their rules.
    Between two zones of one host, a flow meets no filter: what it ends in is
    tried by the proofs of that service.
    """
    hosts = {host.name: host for host in site.topology.hosts}
    problems = []
    tried = set()
    for flow in site.matrix.flows:
        if flow.protocol != "tcp":
            continue
        port = flow.port or site.topology.externals[flow.destination].port
        assert port is not None
        sources = [hosts[name] for name in resolve(flow.source, site.topology) if name in hosts]
        for source in sources:
            for owner, network in resolve(flow.destination, site.topology).items():
                if owner == source.name or network.num_addresses != 1:
                    continue
                address = network.network_address
                outcome = site.outcome(source.name, address, port)
                if outcome not in DELIVERED:
                    problems.append(f"`{flow.id}`: {source.name} -> {address}:{port} is {outcome}")
                tried.add(flow.id)
    startable = {
        flow.id
        for flow in site.matrix.flows
        if flow.protocol == "tcp"
        and site.matrix.external(flow.source) is None
        and not _within_one_host(flow, site.topology)
    }
    problems += [f"`{flow}` could not be tried" for flow in sorted(startable - tried)]
    _none(problems)


def test_undeclared_flows_are_dropped(site: Site) -> None:
    """Between two platform hosts, a port the matrix does not declare is silent."""
    problems = []
    tried = 0
    for source in site.topology.hosts:
        for destination in site.topology.hosts:
            if source is destination:
                continue
            for port in site.ports:
                declared = is_declared(
                    site.matrix,
                    site.topology,
                    source=source.address,
                    destination=destination.address,
                    protocol="tcp",
                    port=port,
                )
                if declared:
                    continue
                tried += 1
                outcome = site.outcome(source.name, destination.address, port)
                if outcome not in DROPPED:
                    problems.append(f"{source.name} -> {destination.name}:{port} is {outcome}")
    assert tried
    _none(problems)


def test_no_host_reaches_the_internet(site: Site) -> None:
    """No platform host gets out to the Internet, where a machine beside them does."""
    if not site.internet:
        pytest.skip("no Internet address to try: pass --internet-target")
    if not site.witnesses:
        pytest.skip(f"no machine in the `{WITNESSES}` group to compare with")
    problems = []
    for name, addresses in site.internet.items():
        # Without this, a network with no way out at all would prove nothing.
        assert any(
            site.outcome(witness, address, port) == "open"
            for witness in site.witnesses
            for address, port in addresses
        ), f"{name} is not reachable from a machine outside the platform either"
        for host in site.topology.hosts:
            for address, port in addresses:
                outcome = site.outcome(host.name, address, port)
                if outcome not in DROPPED:
                    problems.append(f"{host.name} -> {name} ({address}:{port}) is {outcome}")
    _none(problems)
