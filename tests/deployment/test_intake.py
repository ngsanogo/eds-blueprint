"""Deployment proofs of the way in for data (SEC-ALI-1, SEC-LOG-1, SEC-LOG-4)."""

from __future__ import annotations

import ipaddress
import re
from typing import Any

import pytest

from eds.database import DATABASES
from eds.intake.deposit import Rule
from eds.intake.doors import FLOW, GROUP
from eds.intake.transit import ACCOUNT
from eds.network.matrix import Zone
from tests.deployment.observing import Site

SERVICE = "eds-intake"
SYSTEMS_OF_CARE = "source-systems"
# No file of a deposit is ever this old where deposits pass.
LONGEST_HOURS = 24
# A rule that lets packets in from somewhere, as nft prints it.
FROM = re.compile(r"ip6? saddr (\{[^}]*\}|\S+) .*accept comment \"([^\"]+)\"")


def _none(problems: list[str]) -> None:
    """Every problem found on the site is reported, not only the first one."""
    if problems:
        pytest.fail("\n".join(problems), pytrace=False)


def _intake(site: Site) -> dict[str, Any]:
    seen = [held.intake for held in site.observations.values() if held.intake is not None]
    if len(seen) != 1:
        pytest.fail(f"{len(seen)} hosts run the service of the intake zone", pytrace=False)
    return seen[0]


def test_a_made_up_deposit_goes_from_its_source_to_the_warehouse(site: Site) -> None:
    """What the check accepts is loaded, what it does not is refused, and both are answered.

    Run where the inventory names a machine that plays a source: a lab. The
    files are the ones a source writes, closed to everyone but itself.
    """
    trial = site.deposit
    if trial is None:
        pytest.skip("the inventory names no machine that deposits made-up patients")
    problems = [f"`{name}` could not be sent" for name, done in trial.sent.items() if not done]
    right, wrong = trial.reports[trial.right], trial.reports[trial.wrong]
    if right is None or right["refusals"] or right["loaded_at"] is None:
        problems.append(f"`{trial.right}` was not loaded: {right}")
    if wrong is None or wrong["loaded_at"] is not None:
        problems.append(f"`{trial.wrong}` was not refused: {wrong}")
    elif [refusal["rule"] for refusal in wrong["refusals"]] != [Rule.UNDECLARED_FILE]:
        problems.append(f"`{trial.wrong}` was refused for another reason: {wrong['refusals']}")
    if trial.left:
        problems.append(f"{len(trial.left)} entries are still in the source's folder")
    _none(problems)


def test_whoever_opposes_is_not_in_the_warehouse(site: Site) -> None:
    """Every pseudonym the nominative zone has forgotten is gone from the warehouse.

    Where the inventory names a machine that plays a source, a patient it has
    just deposited then opposes: nothing of theirs is loaded with the deposit
    that says so, and what the one before had brought is taken out.
    """
    seen = _intake(site)["zones"]
    problems = []
    if seen["held"]:
        problems.append(f"the warehouse holds {seen['held']} pseudonyms that stand for nobody")
    if seen["known"]:
        problems.append(f"the nominative zone holds {seen['known']} who have left the warehouse")
    if site.deposit is not None:
        report = site.deposit.reports[site.deposit.opposing]
        if report is None or report["loaded_at"] is None or report["opposed"] != 1:
            problems.append(f"`{site.deposit.opposing}` was not loaded without them: {report}")
        if not seen["forgotten"]:
            problems.append("nobody was forgotten: nothing shows that the warehouse forgets")
    _none(problems)


def test_nothing_outlives_its_retention(site: Site) -> None:
    """What was kept long enough is destroyed every night, and was last night."""
    intake = _intake(site)
    seen, units = intake["zones"], intake["units"]
    timer = units["eds-blueprint-intake-retention.timer"]
    problems = []
    if (timer.get("ActiveState"), timer.get("UnitFileState")) != ("active", "enabled"):
        problems.append(f"it is not planned: {timer}")
    if units["eds-blueprint-intake-retention.service"].get("Result") != "success":
        problems.append("its last run failed")
    if seen["purged_seconds_ago"] is None:
        if intake["declared"]:
            problems.append("it never ran")
    elif seen["purged_seconds_ago"] > 2 * 24 * 3600:
        problems.append(f"it last ran {seen['purged_seconds_ago'] / 3600:.0f} hours ago")
    elif seen["overdue"]:
        problems.append(
            f"the warehouse holds {seen['overdue']} rows it should have destroyed "
            f"(kept from {seen['kept_from']})"
        )
    _none(problems)


def test_a_source_does_nothing_but_deposit(site: Site) -> None:
    """The sources' door gives no terminal, no tunnel, and no sight of anything but one's folder."""
    intake = _intake(site)
    settings = intake["settings"]
    wanted = {
        "allowgroups": GROUP,
        "authenticationmethods": "publickey",
        "passwordauthentication": "no",
        "kbdinteractiveauthentication": "no",
        "disableforwarding": "yes",
        "permittty": "no",
        "permituserenvironment": "no",
        "permitrootlogin": "no",
    }
    problems = [
        f"the door has `{name}` at `{settings.get(name)}`"
        for name, value in wanted.items()
        if settings.get(name) != value
    ]
    if not settings.get("forcecommand", "").startswith("internal-sftp"):
        problems.append(f"the door runs `{settings.get('forcecommand')}`")
    if not settings.get("chrootdirectory", "").endswith("/%u"):
        problems.append(f"the door confines to `{settings.get('chrootdirectory')}`")
    if site.deposit is not None:
        tried = dict(site.deposit.tried)
        if tried.pop("sees") != ["incoming", "reports"]:
            problems.append("a source sees more than its own folder, or less")
        problems += [f"a source {what}" for what, could in tried.items() if could]
    _none(problems)


def test_no_file_stays_a_day_where_deposits_pass(site: Site) -> None:
    """Nothing is a day old there, and what removes it runs, now and after a boot."""
    intake = _intake(site)
    problems = []
    if intake["transit"]["oldest"] >= LONGEST_HOURS:
        problems.append(f"a deposit left files {intake['transit']['oldest']:.0f} hours ago")
    timer = intake["units"]["eds-blueprint-intake-take.timer"]
    if (timer["ActiveState"], timer["UnitFileState"]) != ("active", "enabled"):
        problems.append(f"nothing looks for deposits: {timer}")
    if intake["units"]["eds-blueprint-intake-take.service"]["Result"] != "success":
        problems.append("the last look for deposits failed")
    _none(problems)


def test_a_sources_folder_opens_to_it_and_to_the_service_alone(site: Site) -> None:
    """Each source writes in a folder of its own, that no other account enters or could replace."""
    intake = _intake(site)
    problems = []
    for path, held in intake["folders"].items():
        expected = SERVICE if path.endswith("intake") else "root"
        if held is None or held["owner"] != expected or int(held["mode"], 8) & 0o022:
            problems.append(f"{path} could be changed by another account: {held}")
        elif held["owner"] == SERVICE and held["mode"] != "0o700":
            problems.append(f"{path} is open to others: {held}")
    for account, folders in intake["sources"].items():
        expected_of = {
            "confined": {"owner": "root", "group": account, "mode": "0o751"},
            "incoming": {"owner": account, "group": account, "mode": "0o700"},
            "reports": {"owner": SERVICE, "group": account, "mode": "0o2750"},
        }
        problems += [
            f"{account}: `{name}` is held as {folders[name]}"
            for name, expected_held in expected_of.items()
            if folders[name] != expected_held | {"lists": []}
        ]
        if not account.startswith(ACCOUNT):
            problems.append(f"`{account}` is not the account of a source")
    declared = intake["declared"]
    for what, held in (("let in", intake["let_in"]), ("given a key", intake["with_keys"])):
        if sorted(held or []) != declared:
            problems.append(f"{held} are {what}, and {declared} are declared")
    problems += [f"`{name}` has no folder" for name in declared if name not in intake["sources"]]
    if not declared:
        problems.append("no source is declared: nothing shows who gets at a deposit")
    _none(problems)


def test_the_intake_service_alone_writes_in_the_warehouse(site: Site) -> None:
    """One account writes there, one host signs in as it, and one service of that host can.

    The warehouse says which accounts may write in its tables: the one that
    loads, and the tables' owner, which nobody signs in as. The one that looks
    after projects writes in their register alone, which says nothing of a
    patient but a number. Every host knocked
    at it: the first of the intake zone is let in. Root alone reads there the
    key that opens it, and gives it to the service that loads, which runs as an
    account without any other right.
    """
    problems = []
    warehouse = DATABASES["warehouse"]
    writing = [
        held.databases["kept"]["writing"][warehouse.name]
        for held in site.observations.values()
        if held.databases is not None
        and held.databases["kept"]
        and warehouse.name in held.databases["kept"]["writing"]
    ]
    for where in writing or [[]]:
        register = {who for who, schema in where if schema == "project"}
        data = {who for who, schema in where if schema != "project"}
        if data != {warehouse.fed_by, warehouse.owner}:
            problems.append(f"the accounts that write in the warehouse are {sorted(data)}")
        if register != {*warehouse.local, warehouse.owner}:
            problems.append(f"the accounts that write who is in a project are {sorted(register)}")
    if len(writing) != 1:
        problems.append(f"{len(writing)} hosts hold a warehouse")
    let_in = [
        (host.name, door["account"])
        for host in site.topology.hosts
        for door in (site.observations[host.name].databases or {"doors": []})["doors"]
        if door["zone"] == Zone.WAREHOUSE and door["outcome"] == "kept"
    ]
    (serving,) = [name for name, held in site.observations.items() if held.intake is not None]
    if let_in != [(serving, warehouse.fed_by)]:
        problems.append(f"the warehouse lets in {let_in}")
    intake = _intake(site)
    if intake["certificate"] != {"owner": "root", "open_to_others": False}:
        problems.append(f"the key that opens the warehouse is held as {intake['certificate']}")
    service = intake["units"]["eds-blueprint-intake-load.service"]
    if service["User"] != SERVICE or service["CapabilityBoundingSet"]:
        problems.append(f"the service that loads runs with more rights than it needs: {service}")
    _none(problems)


def test_the_warehouses_host_has_no_way_to_a_deposit(site: Site) -> None:
    """Who a deposit names is gone before anything of it reaches that host.

    It knocked at the deposits' door like every machine of the site: the
    sources' machine is answered there, and it is not. It mounts no folder of
    another machine, and deposits pass on a host of their own.
    """
    (port,) = {flow.port for flow in site.matrix.flows if flow.id == FLOW and flow.port}
    serving = [name for name, held in site.observations.items() if held.intake is not None]
    doors = [(str(host.address), port) for host in site.topology.hosts if host.name in serving]
    keeping = [
        name
        for name, held in site.observations.items()
        if held.databases is not None
        and held.databases["kept"]
        and DATABASES["warehouse"].name in held.databases["kept"]["writing"]
    ]
    problems = []
    if not keeping or set(keeping) & set(serving):
        problems.append(f"{keeping} keep the warehouse, and {serving} take deposits")
    if not any(
        held.connections.get(door) == "open"
        for name, held in site.observations.items()
        if name not in {host.name for host in site.topology.hosts}
        for door in doors
    ):
        problems.append("the door answered no machine of the site: nothing shows it was there")
    for name in keeping:
        held = site.observations[name]
        for door in doors:
            if held.connections.get(door, "open") == "open":
                problems.append(f"{name} reaches the door of the deposits")
        shared = (held.databases or {})["kept"]["shared"]
        if shared:
            problems.append(f"{name} mounts the files of another machine: {', '.join(shared)}")
    _none(problems)


def test_the_keys_of_identities_are_in_memory_alone(site: Site) -> None:
    """The keys of the table of correspondence are on no disk, in either of their two copies.

    Root alone reads the one of the service that loads deposits. The door of
    the restricted team reads its own, by its account's group, which holds
    nobody else, and cannot change it.
    """
    problems = []
    teams = [seen for host in site.topology.hosts if (seen := site.observations[host.name].team)]
    copies = {"the intake's": _intake(site)["keys"]} | {
        f"the door's ({team['account']})": team["keys"] or {} for team in teams
    }
    if len(copies) != 1 + len(teams) or not teams:
        problems.append(f"the keys have {len(copies)} copies to look at, for {len(teams)} doors")
    for whose, keys in copies.items():
        if keys.get("filesystem") != "tmpfs":
            problems.append(f"{whose} keys are on `{keys.get('filesystem')}`")
        if keys.get("on_disk") != []:
            problems.append(
                f"{whose} keys are on a disk, or were not looked for: {keys.get('on_disk')}"
            )
        if keys.get("owner") != "root":
            problems.append(f"{whose} keys are not root's: {keys}")
    if _intake(site)["keys"].get("open_to_others"):
        problems.append("the intake's keys are open to others")
    for team in teams:
        held = team["keys_held"] or {}
        if (held.get("group"), held.get("mode"), team["holds"]) != (team["account"], "0o440", []):
            problems.append(f"more than the door's account reads its copy: {held}")
        if team["beside"]:
            problems.append(f"the group of the door's account holds {', '.join(team['beside'])}")
    _none(problems)


def test_the_systems_of_care_reach_the_deposits_and_nothing_else(site: Site) -> None:
    """On every host, the one rule that lets these systems in is the deposits', where they come in.

    The rules are read from what each host has loaded, by the addresses they
    name: an address of these systems that another rule lets in is a way in
    the site gave them without saying so.
    """
    care = site.topology.externals[SYSTEMS_OF_CARE].networks
    problems = []
    found = set()
    for host in site.topology.hosts:
        for addresses, flow in FROM.findall(site.observations[host.name].table or ""):
            named = [
                ipaddress.ip_network(one.strip(), strict=False)
                for one in addresses.strip("{} ").split(",")
                if "-" not in one
            ]
            if not any(
                mine.version == net.version and mine.overlaps(net) for mine in care for net in named
            ):
                continue
            if flow == FLOW and Zone.INTAKE in host.zones:
                found.add(host.name)
            else:
                problems.append(f"{host.name}: `{flow}` lets the systems of care in")
    if not found:
        problems.append("no host lets the systems of care deposit")
    _none(problems)


def test_no_database_is_tied_to_another(site: Site) -> None:
    """The zones' databases reach no other server, and none feeds them.

    Neither holds a foreign server, a subscription, nor an extension that
    would reach one; and no flow of the platform starts towards the systems of
    care.
    """
    problems = []
    read = set()
    for host, held in site.observations.items():
        kept = held.databases["kept"] if held.databases is not None else None
        for name, links in (kept["links"] if kept else {}).items():
            read.add(name)
            if links is None:
                problems.append(f"{host}: `{name}` did not say what it is tied to")
            else:
                problems += [f"{host}: `{name}` holds the {kind} `{what}`" for kind, what in links]
    missing = {database.name for database in DATABASES.values()} - read
    problems += [f"`{name}` was not read" for name in sorted(missing)]
    problems += [
        f"`{flow.id}` leaves for the systems of care"
        for flow in site.matrix.flows
        if flow.destination == SYSTEMS_OF_CARE
    ]
    _none(problems)
