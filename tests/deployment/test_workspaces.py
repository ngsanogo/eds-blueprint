"""Deployment proofs of the projects' workspaces (3.2.3, SEC-ESP-1, SEC-ESP-2, SEC-JOU-1)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from eds.network.matrix import Zone
from eds.projects.declared import Projects, load_projects
from tests.deployment.observing import Site

DROPPED = {"filtered", "denied", "unreachable"}


def _none(problems: list[str]) -> None:
    """Every problem found on the site is reported, not only the first one."""
    if problems:
        pytest.fail("\n".join(problems), pytrace=False)


def _seen(site: Site) -> dict[str, Any]:
    seen = site.observations[site.topology.in_zone(Zone.WAREHOUSE)[0].name].projects
    assert seen is not None
    assert seen["kept"], "the workspaces could not be brought back to what the site declares"
    return seen


def _declared(seen: dict[str, Any], folder: Path) -> Projects:
    """What the site's file says, as the warehouse's host holds it."""
    held = folder / "projects.yaml"
    held.write_text(seen["declared"], encoding="utf-8")
    return load_projects(held, datetime.now(UTC).date())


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


def test_each_workspace_is_a_declared_projects_and_its_members_alone_read_it(
    site: Site, tmp_path: Path
) -> None:
    """One for each project that is open, with its tables, and an account for each member.

    A project that was only just declared may have no data yet. The accounts
    are those of people in one project: whoever reads a workspace reads no
    other.
    """
    seen = _seen(site)
    today = datetime.now(UTC).date()
    wanted = _declared(seen, tmp_path).open(today)
    problems = [
        f"`{slug}` has a workspace, and is not open"
        for slug in seen["workspaces"]
        if slug not in wanted
    ]
    for slug, held in seen["workspaces"].items():
        if slug not in wanted:
            continue
        members = [f"eds_m_{slug}/{who}" for who in sorted(wanted[slug].admitted(today))]
        if sorted(held["read_by"]) != members:
            problems.append(f"`{slug}` is read by {held['read_by']}, and not by {members}")
        if set(held["tables"]) != set(wanted[slug].asked()):
            problems.append(f"`{slug}` holds {held['tables']}, and not what it asked for")
        if held["shared"]:
            problems.append(f"`{slug}`: {held['shared']} people bear the warehouse's pseudonym")
    if site.deposit is not None:
        empty = {slug for slug in wanted if not seen["workspaces"].get(slug, {}).get("people")}
        problems += [f"`{slug}` has nobody in its workspace" for slug in sorted(empty)]
    _none(problems)


def test_whoever_left_the_warehouse_left_the_workspaces(site: Site) -> None:
    """Within the minute, and without waiting for another copy.

    Where the proofs made a deposit, somebody then asked to leave: they were in
    the projects copied before they did.
    """
    seen = _seen(site)
    _none(
        [
            f"`{slug}`: {held['strangers']} people are in its workspace and left the warehouse"
            for slug, held in seen["workspaces"].items()
            if held["strangers"]
        ]
        + [
            f"{name} is not active: {state}"
            for name, state in seen["units"].items()
            if name.endswith(".timer") and state.get("ActiveState") != "active"
        ]
    )
    if site.deposit is not None:
        assert any(held["left"] for held in seen["workspaces"].values())
