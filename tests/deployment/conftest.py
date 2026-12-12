"""Deployment proofs: they observe a deployed site, then judge what they saw.

    pytest tests/deployment --inventory deploy/inventories/<site> --root <file> \
        [--via host:port=address:port] [--emergency-certificate <file>] \
        --evidence-out=<file> --evidence-target=site

`--evidence-target` says what is observed: `site` for an establishment's own
installation, `lab` for the container lab, whose results never stand in for a
site's. The proofs act on what they observe (they make and remove made-up
people, close a trial account, probe every host): run them only on an
installation you answer for.

They run on an administrator's workstation, as the administrator the
inventory deploys with. An administrator's tries come first (`access.py`),
then people of the establishment's directory sign in (`directory.py`), a source
deposits (`depositing.py`) and the restricted team looks someone up
(`reidentifying.py`), then the site is observed once per session
(`observing.py`), then the traces of all that are reviewed (`reviewing.py`);
the tests only read what was seen.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from eds.network.filtering import probe_ports
from eds.network.inventory import read_inventory
from eds.network.matrix import platform_matrix
from eds.network.topology import from_inventory
from tests.deployment.access import try_access
from tests.deployment.depositing import try_deposit
from tests.deployment.directory import try_directory
from tests.deployment.observing import (
    UNDECLARED_PORTS,
    WITNESSES,
    Site,
    host_targets,
    observe,
    resolve_target,
)
from tests.deployment.reidentifying import try_reidentification
from tests.deployment.reviewing import ask_review


@pytest.fixture(scope="session")
def site(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> Site:
    inventory: Path | None = request.config.getoption("--inventory")
    if inventory is None:
        pytest.skip("a deployment proof needs a deployed site: pass --inventory")
    listed = read_inventory(inventory)
    matrix = platform_matrix()
    topology = from_inventory(listed, matrix)
    witnesses = tuple(sorted(listed.get(WITNESSES, {}).get("hosts", [])))
    ports = tuple(sorted({*probe_ports(matrix, topology), *UNDECLARED_PORTS}))
    internet = {
        target: resolve_target(target) for target in request.config.getoption("--internet-target")
    }
    beyond = [address for addresses in internet.values() for address in addresses]

    from_a_host = host_targets(topology, matrix, ports) + beyond
    from_a_witness = [(str(host.address), port) for host in topology.hosts for port in ports]
    targets = {host.name: from_a_host for host in topology.hosts}
    targets |= dict.fromkeys(witnesses, from_a_witness + beyond)

    # The administrator's tries come first: the site is observed with what they left.
    access = try_access(
        listed,
        topology,
        tmp_path_factory.mktemp("access"),
        request.config.getoption("--emergency-certificate"),
    )
    root: Path | None = request.config.getoption("--root")
    if root is None:
        pytest.fail(
            "people sign in over TLS: pass the root certificate of the site (`--root`)",
            pytrace=False,
        )
    # People of the directory come next: the observation sweeps what they leave.
    directory = try_directory(
        inventory,
        listed,
        topology,
        matrix,
        tmp_path_factory.mktemp("directory"),
        root,
        request.config.getoption("--via"),
    )
    # A source deposits before the site is observed: nothing of it may be left in transit.
    deposit = try_deposit(inventory, listed, topology, matrix, tmp_path_factory.mktemp("deposit"))
    # Then the restricted team looks up one of the patients deposited, where the proofs do it,
    # and another leaves.
    reidentification = try_reidentification(
        inventory,
        listed,
        topology,
        matrix,
        tmp_path_factory.mktemp("reidentification"),
        root,
        request.config.getoption("--via"),
        leaving=deposit.leaving if deposit is not None else None,
    )
    observations, held_root, during = observe(
        inventory,
        targets,
        topology,
        matrix,
        tmp_path_factory.mktemp("observations"),
        access.request(topology),
        reidentification,
    )
    review = ask_review(inventory, tmp_path_factory.mktemp("review"))
    return Site(
        matrix=matrix,
        topology=topology,
        witnesses=witnesses,
        ports=ports,
        internet=internet,
        root=held_root,
        observations=observations,
        during=during,
        access=access,
        directory=directory,
        deposit=deposit,
        reidentification=reidentification,
        review=review,
    )
