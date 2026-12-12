"""Deployment proofs of the restricted team's door (5.5, 6.2, SEC-REI-4, SEC-REI-5)."""

from __future__ import annotations

from datetime import datetime
from ipaddress import ip_address

import pytest
from cryptography import x509
from cryptography.x509.verification import PolicyBuilder, Store, VerificationError

from eds.database import DATABASES
from eds.nominative.requests import Reason
from tests.deployment.observing import Site
from tests.deployment.test_encryption import OLDEST_SHARE, SOUND_RENEWALS

RUNNING = {"enabled": "enabled", "active": "active"}
# How PostgreSQL refuses an account what it was not given.
NOT_ITS_RIGHT = "42501"
# Both factors, in the order the provider asks for them.
FACTORS = ["password", "code"]
IN_MEMORY = "tmpfs"


def _none(problems: list[str]) -> None:
    """Every problem found on the site is reported, not only the first one."""
    if problems:
        pytest.fail("\n".join(problems), pytrace=False)


def _differences(wanted: dict[str, object], found: dict[str, object]) -> list[str]:
    return [
        f"{what}: {found.get(what)!r}, not {expected!r}"
        for what, expected in wanted.items()
        if found.get(what) != expected
    ]


def test_only_the_restricted_team_comes_in(site: Site) -> None:
    """The door opens to a person of the team's profile, after both factors, and to nobody else.

    Someone without a session is sent to the identity provider, whatever they
    ask for. Someone who signs in there with another profile is turned away,
    is told so, and is no more inside on their next visit; the trace store
    holds that they were.
    """
    trial = site.reidentification
    wanted: dict[str, object] = {
        "nobody, at the list": {"ends": "password"},
        "nobody, at a request": {"ends": "password"},
        "outside the team": {"asked": FACTORS, "ends": "the door", "status": 403},
        "outside the team, again": {"ends": "the door", "status": 403},
        "who asks": {"asked": FACTORS, "ends": "the door", "status": 200},
        "who decides": {"asked": FACTORS, "ends": "the door", "status": 200},
        "who asked, once gone": {"ends": "password"},
    }
    problems = _differences(wanted, dict(trial.entries))
    problems += _differences(
        {
            f"{who} {what}": 401
            for who in ("nobody", "outside the team")
            for what in ("records", "decides", "opens")
        },
        dict(trial.statuses),
    )
    stores = [
        seen["store"]
        for host in site.topology.hosts
        if (seen := site.observations[host.name].traces) and seen["store"] is not None
    ]
    if not any(store["turned_away"] for store in stores):
        problems.append("the trace store does not say who was turned away")
    if trial.left:
        problems.append(f"the trial left behind {trial.left}")
    _none(problems)


def test_identities_open_to_the_restricted_team_alone(site: Site) -> None:
    """One service looks identities up in their zone's database: the door, with its own account.

    The other account that comes in files identities and cannot read them
    back. The door's runs under a system account that belongs to no group and
    alone reads its certificate's key; nobody without the profile passes it.
    """
    problems = []
    database = DATABASES["nominative"]
    doors = [
        (host.name, door)
        for host in site.topology.hosts
        for door in (site.observations[host.name].databases or {}).get("doors", [])
        if door["zone"] == "nominative" and door["outcome"] == "kept"
    ]
    found = sorted({(door["account"], door["shown"]) for _, door in doors})
    if found != sorted([(database.fed_by, "host"), (str(database.asked_by), "team")]):
        problems.append(f"the nominative zone's database lets in {found}")
    if site.reidentification.entries["outside the team"].get("status") != 403:
        problems.append("someone without the profile is not turned away at the door")
    teams = [seen for host in site.topology.hosts if (seen := site.observations[host.name].team)]
    if len(teams) != 1:
        problems.append(f"the site has {len(teams)} doors for the restricted team, not one")
    for team in teams:
        key = team["key"] or {}
        if (key.get("owner"), key.get("mode"), key.get("lists")) != (team["account"], "0o600", []):
            problems.append(f"the key of the door's certificate is open to others: {key}")
        folder = team["folder"] or {}
        if (folder.get("owner"), folder.get("mode")) != ("root", "0o750"):
            problems.append(f"the door's account may put something else there: {folder}")
        if team["holds"]:
            problems.append(f"the door's account belongs to {team['holds']}")
    _none(problems)


def test_an_identity_needs_a_request_another_person_accepted(site: Site) -> None:
    """On the site, a request recorded by one person opens once another accepted it, to the first.

    Neither the door nor the database, asked directly as the door's own
    account, gives an identity before that, to anyone else, or after a
    refusal; that account reads no table and accepts nothing by itself.
    """
    trial = site.reidentification
    problems = _differences(
        {
            "opened before a decision": 409,
            "accepted by who asked": 409,
            "accepted by another": 303,
            "opened by who accepted": 409,
            "opened by who asked": 200,
            "opened after a refusal": 409,
        },
        dict(trial.statuses),
    )
    people = 1 if trial.known else 0
    if trial.opened != people or not trial.as_asked:
        problems.append(f"the accepted request gave {trial.opened} people, or not who it named")
    problems += _differences(
        {
            "reads the table": NOT_ITS_RIGHT,
            "writes itself a request": NOT_ITS_RIGHT,
            "opens what was refused": Reason.NOT_ACCEPTED.value,
            "opens what another asked": Reason.NOT_THEIRS.value,
            # It does open what was accepted: the refusals above are not those of a closed door.
            "opens, then takes it back": people,
        },
        dict(trial.direct),
    )
    _none(problems)


def test_a_consultation_is_in_the_trace_store_even_taken_back(site: Site) -> None:
    """What the trial looked up is in the trace store, with who, under which request, and why.

    Once through the door; once asked of the database by the door's own
    account, which then took it back, so that the register shows nothing.
    The server had said so in its journal, which no transaction undoes.
    """
    problems = []
    stores = [
        seen["store"]
        for host in site.topology.hosts
        if (seen := site.observations[host.name].traces) and seen["store"] is not None
    ]
    if len(stores) != 1:
        problems.append(f"the site has {len(stores)} trace collectors, not one")
    for store in stores:
        how = ("through the door", "by its account, and taken back")
        for one, found, what in zip(
            site.reidentification.consulted, store["consulted"], how, strict=True
        ):
            if not found:
                problems.append(f"request {one['request']}, opened {what}, left no trace")
    _none(problems)


def test_the_door_renews_its_certificate_and_waits_for_its_keys(site: Site) -> None:
    """The door's certificate is its own, young, and holds for its names; its keys are in memory.

    It runs now and starts at boot, where it waits for the keys of the table
    of correspondence: they are on no disk, and nobody but its account reads
    its copy.
    """
    problems = []
    teams = {
        host: seen for host in site.topology.hosts if (seen := site.observations[host.name].team)
    }
    if not teams:
        problems.append("no host keeps the restricted team's door")
    for host, team in teams.items():
        if {name: team["service"][name] for name in RUNNING} != RUNNING:
            problems.append(f"{host.name}: the door is not running, or not at boot")
        keys, held = team["keys"] or {}, team["keys_held"] or {}
        if keys.get("filesystem") != IN_MEMORY or keys.get("on_disk") != []:
            problems.append(f"{host.name}: the door's keys are not in memory alone: {keys}")
        if (held.get("owner"), held.get("group"), held.get("mode"), held.get("lists")) != (
            "root",
            team["account"],
            "0o440",
            [],
        ):
            problems.append(f"{host.name}: the door's keys are open to others: {held}")
        if {name: team["timer"][name] for name in RUNNING} != RUNNING:
            problems.append(f"{host.name}: the door's certificate is not renewed on a schedule")
        if team["last_renewal"] not in SOUND_RENEWALS:
            problems.append(f"{host.name}: its last renewal ended in `{team['last_renewal']}`")
        if team["certificate"] is None:
            problems.append(f"{host.name}: the door holds no certificate")
            continue
        read_at = datetime.fromisoformat(team["read_at"])
        verifier = PolicyBuilder().store(Store([site.root])).time(read_at)
        leaf, *issuers = x509.load_pem_x509_certificates(team["certificate"].encode("ascii"))
        try:
            subject = x509.IPAddress(ip_address(str(host.address)))
            verifier.build_server_verifier(subject).verify(leaf, issuers)
        except VerificationError as error:
            problems.append(f"{host.name}: the door's certificate does not hold: {error}")
        own = (site.observations[host.name].pki or {}).get("certificate")
        if own and x509.load_pem_x509_certificate(own.encode("ascii")).subject == leaf.subject:
            problems.append(f"{host.name}: the door shows the host's own name")
        life = leaf.not_valid_after_utc - leaf.not_valid_before_utc
        if read_at - leaf.not_valid_before_utc > life * OLDEST_SHARE:
            problems.append(f"{host.name}: the door's certificate was not renewed in time")
    _none(problems)
