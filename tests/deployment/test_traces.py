"""Deployment proofs of where traces go and how long they are kept (SEC-JOU-4)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

import pytest

from eds.traces.purge import LONGEST, SHORTEST
from tests.deployment.observing import Site

RUNNING = {"enabled": "enabled", "active": "active"}
SECONDS_A_DAY = 86400


def _none(problems: list[str]) -> None:
    """Every problem found on the site is reported, not only the first one."""
    if problems:
        pytest.fail("\n".join(problems), pytrace=False)


def _stores(site: Site) -> dict[str, dict[str, Any]]:
    """What each collector of the site keeps, by host."""
    return {
        host.name: seen["store"]
        for host in site.topology.hosts
        if (seen := site.observations[host.name].traces) and seen["store"] is not None
    }


def test_every_host_sends_its_traces_to_the_collector(site: Site) -> None:
    """A line each host wrote in its journal as the proofs began is in the collector's store.

    The collector files it under the address it came from: that is where the
    proof looks for it. The store belongs to root and is closed to others.
    """
    problems = []
    for host in site.topology.hosts:
        service = (site.observations[host.name].traces or {}).get("service", {})
        if {name: service.get(name) for name in RUNNING} != RUNNING:
            problems.append(f"{host.name}: its trace service is not running, or not at boot")
    stores = _stores(site)
    if len(stores) != 1:
        problems.append(f"the site has {len(stores)} trace collectors, not one")
    for collector, store in stores.items():
        if store["days"] is None:
            problems.append(f"{collector}: the trace store does not exist")
            continue
        problems += [
            f"{collector}: the line {host.name} wrote did not arrive under {host.address}"
            for host in site.topology.hosts
            if str(host.address) not in store["marked"]
        ]
        if store["owner"] != 0 or store["open_to_others"]:
            problems.append(f"{collector}: the trace store is open to others than root")
    _none(problems)


def test_a_trace_says_which_account_wrote_it_whatever_name_it_took(site: Site) -> None:
    """The journal says it, and a name written to pass for what the journal says changes nothing."""
    problems = [
        f"{collector}: nothing says who wrote the line `{line}` of {host.name}"
        for collector, store in _stores(site).items()
        for line, senders in store["told_apart"].items()
        for host in site.topology.hosts
        if str(host.address) not in senders
    ]
    _none(problems)


def _too_old(days: list[str], retention: int, today: date) -> list[str]:
    return [day for day in days if (today - date.fromisoformat(day)).days > retention]


def test_no_trace_outlives_the_retention(site: Site) -> None:
    """Traces are dropped after the retention, six months to a year, and not before.

    On the collector: the retention is within bounds; no day of traces is
    older; the purge is scheduled, and the installed purge, tried on a store
    made for the occasion, drops the days of traces and of sessions past the
    retention and keeps the others. On each host: its own journal is held to the same retention.
    """
    now = datetime.now(UTC)
    problems = []
    retention = None
    for collector, store in _stores(site).items():
        retention = store["retention_days"]
        if retention is None or not SHORTEST <= retention <= LONGEST:
            problems.append(f"{collector}: traces are kept {retention} days, outside the bounds")
            continue
        if {name: store["timer"][name] for name in RUNNING} != RUNNING:
            problems.append(f"{collector}: the purge is not scheduled")
        if store["last_purge"] != "success":
            problems.append(f"{collector}: the last purge ended in `{store['last_purge']}`")
        trial = store["trial"]
        young = [age for age in trial["tried"] if age < retention]
        if trial["status"] != 0 or trial["kept"] != young or trial["kept_sessions"] != young:
            problems.append(
                f"{collector}: tried on days aged {trial['tried']}, the purge kept "
                f"{trial['kept']} of traces, {trial['kept_sessions']} of sessions, "
                f"and said: {trial['said']}"
            )
        problems += [
            f"{collector}: traces of {day} from {sender} are older than {retention} days"
            for sender, days in (store["days"] or {}).items()
            for day in _too_old(days, retention, now.date())
        ]
    if retention is None:
        problems.append("no collector says how long traces are kept")
    for host in site.topology.hosts:
        journal = (site.observations[host.name].traces or {}).get("journal")
        if journal is None:
            problems.append(f"{host.name}: its journal could not be read")
            continue
        kept = journal["settings"].get("MaxRetentionSec")
        if retention is not None and kept != f"{retention}day":
            problems.append(f"{host.name}: its own journal is kept `{kept}`, not {retention} days")
        if journal["settings"].get("SplitMode") != "none":
            problems.append(
                f"{host.name}: its journal keeps a file per user, which no retention reaches "
                "once that user is gone"
            )
        oldest = journal["oldest"]
        if oldest is not None and now.timestamp() - oldest > (LONGEST + 1) * SECONDS_A_DAY:
            problems.append(f"{host.name}: its own journal goes back more than a year")
    _none(problems)
