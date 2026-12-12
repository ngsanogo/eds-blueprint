"""Deployment proofs of a project's workspace (SEC-ESP-1, SEC-JOU-1)."""

from __future__ import annotations

from eds.network.matrix import Zone
from tests.deployment.observing import Site

DROPPED = {"filtered", "denied", "unreachable"}


def test_a_workspace_cannot_open_the_warehouse(site: Site) -> None:
    """The copy is pushed. The workspace's host has no route back to the warehouse."""
    warehouse = site.topology.in_zone(Zone.WAREHOUSE)[0]
    workspace = site.topology.in_zone(Zone.WORKSPACES)[0]
    assert site.outcome(workspace.name, str(warehouse.address), 5432) in DROPPED
    assert site.outcome(warehouse.name, str(workspace.address), 5432) == "open"


def test_the_workspace_host_runs_r_and_python_and_audits_queries(site: Site) -> None:
    host = site.topology.in_zone(Zone.WORKSPACES)[0]
    seen = site.observations[host.name].workspace
    assert seen is not None
    assert seen["python"] == "1"
    assert seen["r"] == "1"
    assert "pgaudit" in seen["libraries"]
