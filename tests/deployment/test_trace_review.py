"""Deployment proofs of the traces' review (SEC-JOU-3, ADR 19)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml

from eds.compliance.model import Export
from eds.traces.review import SCHEDULED, previous_period
from tests.deployment.observing import Site

RUNNING = {"enabled": "enabled", "active": "active"}
DEFAULTS = Path(__file__).parents[2] / "deploy" / "roles" / "traces" / "defaults" / "main.yml"


def _none(problems: list[str]) -> None:
    """Every problem found on the site is reported, not only the first one."""
    if problems:
        pytest.fail("\n".join(problems), pytrace=False)


def _reviews(site: Site) -> dict[str, dict[str, Any]]:
    """The review each collector of the site runs, by host."""
    return {
        host.name: seen["store"]["review"]
        for host in site.topology.hosts
        if (seen := site.observations[host.name].traces) and seen["store"] is not None
    }


def test_the_traces_are_reviewed_on_a_schedule(site: Site) -> None:
    """The collector's timer starts the review every month, or every week, and at the next boot
    when the host was down then; started, the review writes the report of the period before.

    Reports are root's alone, and the purge drops them with the traces they quote.
    """
    calendar = yaml.safe_load(DEFAULTS.read_text(encoding="utf-8"))["traces_review_calendar"]
    today = datetime.now(UTC).date()
    reviews = _reviews(site)
    problems = [] if len(reviews) == 1 else [f"the site reviews its traces {len(reviews)} times"]
    for collector, review in reviews.items():
        if {name: review["timer"].get(name) for name in RUNNING} != RUNNING:
            problems.append(f"{collector}: the review's timer is not running, or not at boot")
        if review["every"] not in calendar:
            problems.append(f"{collector}: a review every {review['every']} is not one allowed")
            continue
        if f"OnCalendar={calendar[review['every']]} " not in review["calendar"]:
            problems.append(f"{collector}: the review runs on {review['calendar']!r}")
        if review["persistent"] != "yes":
            problems.append(f"{collector}: a review missed while the host was down is never run")
        if (review["started"], review["result"]) != (0, "success"):
            problems.append(
                f"{collector}: the review, started, ended {review['started']} ({review['result']})"
            )
        period = previous_period(review["every"], today)
        owed = f"{period.first}_{period.last}.md"
        if not any(
            path.startswith(f"{SCHEDULED}/") and path.endswith(f"/{owed}")
            for path in review["reports"]
        ):
            problems.append(f"{collector}: no report of {owed} among {review['reports']}")
        if review["open_to_others"]:
            problems.append(
                f"{collector}: reports open to others than root: {review['open_to_others']}"
            )
        purged = (site.observations[collector].administration or {}).get("purged", [])
        if review["store"] not in purged:
            problems.append(f"{collector}: the reports are never purged ({purged})")
    _none(problems)


def test_the_review_selects_what_the_proofs_did(
    site: Site, evidence_reports: dict[Export, str]
) -> None:
    """The report an operator asks for, after the proofs, selects their failed sign-ins and the
    account the identity provider closed, and lists what the administrator did as root on every
    host, and the emergency certificate they came in with. It quotes no token."""
    review = site.review
    evidence_reports[Export.TRACE_REVIEW] = review.report
    twin = review.twin
    mistaken = site.directory.names["mistaken"]
    problems = []
    if mistaken not in [burst["key"] for burst in twin["failures"]["by_account"]]:
        problems.append(
            f"the {site.directory.failures} failed sign-ins of {mistaken} are not selected"
        )
    if mistaken not in [closed["account"] for closed in twin["failures"]["closed"]]:
        problems.append(f"the account the provider closed, {mistaken}, is not selected")
    administrator = site.access.administrator
    acted_on = {
        row["host"] for row in twin["administration"]["root"] if row["account"] == administrator
    }
    missing = sorted({host.name for host in site.topology.hosts} - acted_on)
    if missing:
        problems.append(f"what {administrator} did as root is not listed for {', '.join(missing)}")
    if site.access.emergency is not None:
        certificates = [event["detail"] for event in twin["administration"]["emergencies"]]
        if site.access.emergency.key_id not in certificates:
            problems.append(f"the emergency certificate is not selected (only {certificates})")
    if not any(path.startswith(f"{SCHEDULED}/") for path in review.handed):
        problems.append(f"the scheduled reports were not handed over with it: {review.handed}")
    # A token the authority wrote in its journal starts so; none reaches the report.
    if "eyJ" in review.report or "eyJ" in str(twin):
        problems.append("the report quotes a token")
    _none(problems)
