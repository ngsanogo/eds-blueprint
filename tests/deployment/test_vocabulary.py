"""Deployment proof of what the codes of the warehouse mean (ADR 25)."""

from __future__ import annotations

import pytest

from tests.deployment.observing import Site


def test_the_warehouse_speaks_the_vocabulary_its_site_gave(site: Site) -> None:
    """The archive and the site's own file are the ones applied, and the rows bear them out.

    A person's sex is the one thing every deposit says and every vocabulary
    names: without a concept for it, the tables were worked out with another
    vocabulary, or before this one.
    """
    given = [held.vocabulary for held in site.observations.values() if held.vocabulary is not None]
    if not given:
        pytest.skip("the site gave its warehouse no vocabulary")
    (seen,) = given
    problems = [
        f"the {what} applied is not the one the host keeps"
        for what in ("archive", "map")
        if seen["applied"] is None or seen["applied"][what] != seen["kept"][what]
    ]
    if not seen["concepts"]:
        problems.append("the vocabulary holds no concept")
    if seen["mapped"] and not seen["said"]:
        problems.append("nothing of what the site maps is applied")
    if seen["without_sex"]:
        problems.append(f"{seen['without_sex']} people of known sex have no concept for it")
    if seen["list"].get("ActiveState") != "active" or not seen["listed"]:
        problems.append("the codes without a concept are not listed every week")
    if problems:
        pytest.fail("\n".join(problems), pytrace=False)
