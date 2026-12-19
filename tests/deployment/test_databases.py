"""Deployment proofs of the zones' databases (5.2.1.1, 5.8, SEC-LOG-5)."""

from __future__ import annotations

import re
from itertools import combinations
from typing import Any

import pytest

from eds.database import DATABASES
from eds.network.matrix import Zone
from tests.deployment.observing import Site

# What the tables of each zone's database are under.
SCHEMAS = {
    "nominative": {"correspondence"},
    "warehouse": {"core", "omop", "project"},
    "workspaces": {"airlock", "study"},
}
# What a project's own tables are under, on the workspaces' server: those its members read, those
# being made and those being destroyed. `test_workspaces.py` says which there may be.
A_PROJECTS = re.compile(r"(s|n|gone)_[a-z0-9_]+")
# The server's own account, which comes in from its own host and no other.
ADMINISTRATOR = "postgres"
# How a database refuses: that account does not come in from there, or not with that certificate.
NO_WAY_IN = "28000"


def _none(problems: list[str]) -> None:
    """Every problem found on the site is reported, not only the first one."""
    if problems:
        pytest.fail("\n".join(problems), pytrace=False)


def _kept(site: Site) -> dict[str, dict[str, Any]]:
    """What each host that keeps a zone's database holds, by host."""
    return {
        host.name: seen["kept"]
        for host in site.topology.hosts
        if (seen := site.observations[host.name].databases) is not None and seen["kept"]
    }


def _of_a_project(member: str, other: str) -> bool:
    """That a member reads their own project, or that the accounts' owner keeps one it made."""
    member, other = member.strip('"'), other.strip('"')
    if member == DATABASES["workspaces"].owner:
        return other.startswith(("eds_p_", "eds_m_"))
    project, theirs, _ = member.removeprefix("eds_m_").partition("/")
    return bool(theirs) and other == f"eds_p_{project}"


def test_identities_and_the_warehouse_are_on_two_servers(site: Site) -> None:
    """The table of correspondence is on one server, the warehouse on another, and neither on both.

    Each server that keeps a zone's database says which databases it holds
    and what their tables are under: one zone's, and nothing of the other's.
    """
    kept = _kept(site)
    problems = []
    keepers = []
    for zone, schemas in SCHEMAS.items():
        name = DATABASES[zone].name
        found = [
            host
            for host, held in kept.items()
            if any(schemas & set(names) for names in held["databases"].values())
        ]
        if len(found) != 1:
            problems.append(f"the tables of `{zone}` are on {found or 'no host'}")
        keepers += found
        for host in found:
            databases = kept[host]["databases"]
            if set(databases) != {ADMINISTRATOR, name} or databases[ADMINISTRATOR]:
                problems.append(f"{host}: holds more than `{zone}`: {databases}")
            elif {
                held
                for held in databases[name]
                if zone != "workspaces" or not A_PROJECTS.fullmatch(held)
            } != schemas:
                problems.append(f"{host}: {databases[name]} is not what `{zone}` holds")
    if len(set(keepers)) != len(keepers):
        problems.append(f"two zones share a server: {keepers}")
    _none(problems)


def test_no_account_is_on_both_databases(site: Site) -> None:
    """No account of one zone's database is known to the other's, and none acts as another.

    On the workspaces' server, a member's account acts as its one project's,
    and nothing signs in as the owner that makes both.
    Each server has its own administrator, which bears the same name on both:
    it comes in from that server alone, as its system account, and no
    password opens it or any other account.
    """
    kept = _kept(site)
    problems = []
    known = []
    for host, held in kept.items():
        names = {account["name"] for account in held["accounts"]}
        if ADMINISTRATOR not in names or not held["ways_in"] or held["acting_as"] is None:
            problems.append(f"{host}: the accounts of its database could not be read")
            continue
        known.append(names - {ADMINISTRATOR})
        for account in held["accounts"]:
            if account["password"]:
                problems.append(f"{host}: the account `{account['name']}` has a password")
            if account["superuser"] and account["name"] != ADMINISTRATOR:
                problems.append(f"{host}: the account `{account['name']}` administers the server")
        problems += [
            f"{host}: `{member}` acts as `{other}`"
            for member, other in held["acting_as"]
            if not _of_a_project(member, other)
        ]
        problems += [
            f"{host}: its administrator comes in by {way}"
            for way in held["ways_in"]
            if {ADMINISTRATOR, "all"} & set(way["account"].split(","))
            and (way["type"], way["method"]) != ("local", "peer")
        ]
    if len(known) != len(SCHEMAS) or not all(known):
        problems.append(f"not every database was read, or knows its zone's accounts: {known}")
    else:
        shared = [name for left, right in combinations(known, 2) for name in sorted(left & right)]
        problems += [f"`{name}` is on two databases" for name in shared]
    _none(problems)


def test_only_the_intake_zone_signs_in_to_a_zones_database(site: Site) -> None:
    """Each host knocks at both databases as every account: a certificate opens one account.

    The intake zone's host, with its own certificate, signs in as the account
    that files identities and as the one that loads the warehouse. With that
    of the restricted team's door, it signs in as the account that looks
    identities up, and nowhere else. Asking for any other account is refused.
    So is any other host, with a certificate of the site's authority, when
    its packets arrive at all.
    """
    problems = []
    let_in = set()
    for host in site.topology.hosts:
        seen = site.observations[host.name].databases
        if seen is None or not seen["doors"]:
            problems.append(f"{host.name}: knocked at no door")
            continue
        for door in seen["doors"]:
            zone, account, outcome = door["zone"], door["account"], door["outcome"]
            where = f"{host.name}: `{account}` at the database of `{zone}`, by `{door['shown']}`"
            database = DATABASES[zone]
            if door["shown"] == "host":
                expected = Zone(database.fed_from) in host.zones and account == database.fed_by
            elif door["shown"] == "team":
                expected = (
                    database.asked_by is not None
                    and Zone.INTAKE in host.zones
                    and account == database.asked_by
                )
            else:
                expected = False
            if outcome == "kept":
                let_in.add((zone, account))
                if not expected:
                    problems.append(f"{where} is let in")
            elif expected:
                problems.append(f"{where} is not let in: {door}")
            elif outcome not in {"filtered", "denied"} and door.get("kind") != NO_WAY_IN:
                problems.append(f"{where}: nothing shows why it is refused: {door}")
    problems += [
        f"`{account}` signs in to `{zone}` from nowhere"
        for zone, database in DATABASES.items()
        for account in database.signs_in
        if (zone, account) not in let_in
    ]
    _none(problems)
