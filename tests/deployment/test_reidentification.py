"""Deployment proofs of the restricted team's door (5.5, 6.2, 9.2, 9.6, SEC-REI-1, 2, 4 and 5)."""

from __future__ import annotations

from datetime import datetime
from ipaddress import ip_address

import pytest
from cryptography import x509
from cryptography.x509.verification import PolicyBuilder, Store, VerificationError

from eds.database import DATABASES
from eds.nominative.requests import Reason
from tests.deployment.observing import Site
from tests.deployment.reidentifying import PATIENT
from tests.deployment.test_encryption import OLDEST_SHARE, SOUND_RENEWALS

RUNNING = {"enabled": "enabled", "active": "active"}
# How PostgreSQL refuses an account what it was not given.
NOT_ITS_RIGHT = "42501"
# Both factors, in the order the provider asks for them.
FACTORS = ["password", "code"]
IN_MEMORY = "tmpfs"
# What it takes to write to someone.
TO_WRITE_TO_THEM = [
    "Numéro du patient",
    "Établissement",
    "Nom de naissance",
    "Prénoms",
    "Date de naissance",
]
# The account that answers in the warehouse, which loads deposits too.
LOADS = "eds-intake"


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
            "carried out without a claim": 409,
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


def test_people_who_exercise_their_rights_are_answered(site: Site) -> None:
    """Someone gets their data and is then shown to no study; someone leaves both zones for ever.

    Run where the proofs deposit made-up patients: a lab. Each was asked for
    by one person of the team and accepted by another, and the warehouse is
    reached by the service that loads deposits, never by the door.
    """
    trial = site.reidentification.rights
    if trial is None or site.deposit is None:
        pytest.skip("the inventory names no machine that deposits made-up patients")
    problems = _differences(
        {
            "leaves before a decision": 409,
            "leaves by who accepted": 409,
            "leaves before being looked up": 409,
            "is looked up, and leaves after": 200,
            "is looked up, and restricted after": 200,
            "a copy before it is asked for": 409,
            "a copy is asked for": 303,
            "is used no more": 303,
            "leaves": 303,
            "leaves twice": 409,
            "a copy by who accepted": 409,
            "a copy": 200,
        },
        dict(trial.statuses),
    )
    if trial.about != [PATIENT]:
        problems.append(f"the copy is about {len(trial.about)} people, or not who asked")
    if not trial.copied.get(site.deposit.source):
        problems.append(f"the copy holds nothing of the last deposit: {trial.copied}")
    if not trial.left:
        problems.append("the door does not say that who asked to leave has left")
    if not trial.restricted:
        problems.append("the door does not say that who asked for it is used no more")
    if trial.found_again != 0:
        problems.append("who left is still in the table of correspondence")
    # Whom that table forgot and the warehouse holds is told by
    # `test_intake.py::test_whoever_opposes_is_not_in_the_warehouse`; here, that it was asked.
    for host in site.topology.hosts:
        intake = site.observations[host.name].intake
        if intake is None:
            continue
        if intake["zones"]["held"] or not intake["zones"]["forgotten"]:
            problems.append(f"the warehouse holds {intake['zones']['held']} who left")
        withheld = intake["zones"]["restricted"]
        if not withheld["people"] or withheld["kept"] != withheld["people"] or withheld["shown"]:
            problems.append(f"of those whose data may not be used, the warehouse says: {withheld}")
    stores = [
        seen["store"]
        for host in site.topology.hosts
        if (seen := site.observations[host.name].traces) and seen["store"] is not None
    ]
    if not stores:
        problems.append("the site has no trace collector")
    for store in stores:
        problems += [
            f"request {one['request']} ({one['claim']}) left no trace"
            for one, found in zip(trial.exercised, store["exercised"], strict=True)
            if not found
        ]
    _none(problems)


def test_a_study_finds_who_to_write_to(site: Site) -> None:
    """Medical criteria give the team those who meet them in the warehouse, and nobody else.

    One person described them, the warehouse found them, another accepted
    them, and the first learnt it then, and read what it takes to write to
    them. Whoever has the use of their data restricted meets these criteria
    and is not there.
    """
    trial = site.reidentification.study
    if trial is None:
        pytest.skip("the inventory names no machine that deposits made-up patients")
    problems = _differences(
        {
            "accepted once they are found": 303,
            "the list, by who accepted": 409,
            "the list": 200,
            "opened": 200,
        },
        dict(trial.statuses),
    )
    if not trial.described:
        problems.append("the deposit holds nobody who meets these criteria: nothing is shown")
    if sorted(trial.found) != trial.described:
        problems.append(f"{len(trial.found)} people were found, not {len(trial.described)}")
    if trial.told:
        problems.append("whoever described them knew how many they are before anyone accepted")
    if trial.people != len(trial.found):
        problems.append(f"{trial.people} people were accepted, and {len(trial.found)} are shown")
    if trial.labels != TO_WRITE_TO_THEM:
        problems.append(f"of each, the door says {trial.labels}")
    _none(problems)


def test_the_officer_is_told_of_each_medical_emergency(site: Site) -> None:
    """An emergency opens at once, and the officer has a message about it within minutes.

    Run where the officer's mail arrives in made-up hands: a lab. The message
    says who asked, who accepted and under which reference. It holds neither
    the number nor the pseudonym of who was looked up.
    """
    trial = site.reidentification.emergency
    if trial is None:
        pytest.skip("the inventory names no machine that gets a made-up officer's mail")
    problems = _differences({"accepted": 303, "opened": 200}, dict(trial.statuses))
    if trial.found != trial.known:
        problems.append(f"the door shows {trial.found} people, not {trial.known}")
    if not trial.told:
        problems.append("the door does not say that the relay took the message")
    received = [
        message for name in site.witnesses for message in site.observations[name].mail or []
    ]
    if len(received) != 1:
        problems.append(f"the officer received {len(received)} messages about it, not one")
    for message in received:
        said = (str(trial.request), trial.reference, trial.asks, trial.decides)
        problems += [
            f"the message does not say {one}" for one in said if one not in message["text"]
        ]
        if any(one in "".join(message.values()) for one in trial.kept_back):
            problems.append("the message says whom it is about")
    _none(problems)


def test_the_hospitals_relay_would_take_a_message_to_the_officer(site: Site) -> None:
    """What writes to the officer looks every minute, and the relay takes their address now.

    Asked over TLS from the host that writes, as its account, up to the point
    where a message would follow: none does.
    """
    problems = []
    hosts = {
        host.name: seen
        for host in site.topology.hosts
        if (seen := site.observations[host.name].officer)
    }
    if len(hosts) != 1:
        problems.append(f"{len(hosts)} hosts write to the officer, not one")
    for name, seen in hosts.items():
        if seen["asked"]["code"] != 0:
            problems.append(f"{name}: {seen['asked']['said']}")
        timer, service = seen["timer"], seen["service"]
        if {state: timer[state] for state in RUNNING} != RUNNING:
            problems.append(f"{name}: nothing looks for emergencies to tell of: {timer}")
        if service["User"] != LOADS or service["CapabilityBoundingSet"]:
            problems.append(f"{name}: what writes to the officer has more rights than it needs")
        if service["Result"] != "success":
            problems.append(f"{name}: its last run ended in `{service['Result']}`")
        owned = {"owner": "root", "group": seen["account"], "mode": "0o640", "lists": []}
        if seen["settings"] != owned:
            problems.append(f"{name}: its settings are held as {seen['settings']}")
    _none(problems)


def test_copies_of_peoples_data_are_in_memory_for_the_door_alone(site: Site) -> None:
    """What the warehouse answers waits in memory, and the door's account alone reads it."""
    problems = []
    teams = {
        host.name: seen
        for host in site.topology.hosts
        if (seen := site.observations[host.name].team)
    }
    if not teams:
        problems.append("no host keeps the restricted team's door")
    for name, team in teams.items():
        held, owned = team["answers"], {"owner": LOADS, "group": team["account"], "lists": []}
        if held["filesystem"] != IN_MEMORY:
            problems.append(f"{name}: copies are kept on `{held['filesystem']}`")
        if held["folder"] != owned | {"mode": "0o2750"}:
            problems.append(f"{name}: their folder is held as {held['folder']}")
        problems += [
            f"{name}: a copy is held as {one}"
            for one in held["files"]
            if one != owned | {"mode": "0o640"}
        ]
        if site.reidentification.rights is not None and not held["files"]:
            problems.append(f"{name}: no copy is there: nothing shows how one is held")
        for unit, seen in team["answering"].items():
            service, timer = seen["service"], seen["timer"]
            if service["User"] != LOADS or service["CapabilityBoundingSet"]:
                problems.append(f"{name}: {unit} runs with more rights than it needs")
            if service["Result"] != "success":
                problems.append(f"{name}: the last run of {unit} ended in `{service['Result']}`")
            if {state: timer[state] for state in RUNNING} != RUNNING:
                problems.append(f"{name}: nothing starts {unit}: {timer}")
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
