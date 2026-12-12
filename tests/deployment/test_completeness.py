"""Deployment proof that the warehouse's host says how complete what it was given is."""

from __future__ import annotations

import pytest

from tests.deployment.observing import Site

WRITTEN = ["completeness.csv", "completeness.md"]


def test_the_warehouse_says_how_complete_its_sources_are(site: Site) -> None:
    """Its service wrote the report when asked, of every source there is, and for no one else."""
    (seen,) = [
        held.completeness for held in site.observations.values() if held.completeness is not None
    ]
    problems = []
    if seen["timer"].get("ActiveState") != "active":
        problems.append("nothing makes the report every week")
    if seen["service"].get("Result") != "success" or seen["made"] != WRITTEN:
        problems.append(f"the report was asked for, and {seen['made']} written: {seen['service']}")
    if seen["sources"] != seen["deposited"]:
        problems.append(f"it speaks of {seen['sources']}, and {seen['deposited']} deposited")
    if seen["open"]:
        problems.append(f"other accounts may read {seen['open']}")
    if problems:
        pytest.fail("\n".join(problems), pytrace=False)
