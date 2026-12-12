"""Deployment proofs of administrators' way in, and of what they do as root (ADR 15)."""

from __future__ import annotations

from typing import Any

import pytest

from eds.administration.administrators import GROUP, WORKSTATIONS
from eds.network.matrix import Zone
from eds.network.topology import resolve
from tests.deployment import observe
from tests.deployment.access import ACCEPTED, REFUSED, SHOWN, session_line
from tests.deployment.observing import Site

RUNNING = {"enabled": "enabled", "active": "active"}
TRUSTED = "/etc/ssh/eds-blueprint-administrators.pub"
# What every server's door says, whatever host it is.
DOOR = {
    "allowgroups": GROUP,
    "permitrootlogin": "no",
    "authenticationmethods": "publickey",
    "pubkeyauthentication": "yes",
    "trustedusercakeys": TRUSTED,
    "authorizedkeysfile": "none",
    "authorizedprincipalsfile": "none",
    "passwordauthentication": "no",
    "kbdinteractiveauthentication": "no",
    "hostbasedauthentication": "no",
    "gssapiauthentication": "no",
    "permitemptypasswords": "no",
    "loglevel": "VERBOSE",
    "allowagentforwarding": "no",
    "x11forwarding": "no",
    "permittunnel": "no",
    "allowstreamlocalforwarding": "no",
    "gatewayports": "no",
    "permituserenvironment": "no",
    "permituserrc": "no",
}


def test_the_hosts_look_for_the_line_the_session_prints() -> None:
    """The probe runs on the hosts with the standard library alone: it writes the session's
    line again, and it must be the one the workstation's session prints."""
    assert observe.SESSION_LINE.format(marker="0a1b") == session_line("0a1b")
    assert observe.SHOWN == SHOWN
    assert observe.logged({"key_id": "alice-martin", "serial": 7}) == "ID alice-martin (serial 7)"


def _none(problems: list[str]) -> None:
    """Every problem found on the site is reported, not only the first one."""
    if problems:
        pytest.fail("\n".join(problems), pytrace=False)


def _administration(site: Site) -> dict[str, dict[str, Any]]:
    seen = {}
    for host in site.topology.hosts:
        observed = site.observations[host.name].administration
        if observed is None:
            pytest.fail(f"{host.name}: the host said nothing of its administration", pytrace=False)
        seen[host.name] = observed
    return seen


def _store(site: Site) -> dict[str, Any]:
    stores: list[dict[str, Any]] = [
        seen["store"] for seen in _administration(site).values() if seen["store"]
    ]
    if len(stores) != 1:
        pytest.fail(f"the site has {len(stores)} stores of sessions, not one", pytrace=False)
    return stores[0]


def administration_networks(site: Site) -> dict[str, list[str]]:
    """Where administrators come from, and the bastion's own networks, as the site declares."""
    return {
        "workstations": sorted(
            str(network) for network in resolve(WORKSTATIONS, site.topology).values()
        ),
        "bastions": sorted(str(network) for network in resolve(Zone.ADMIN, site.topology).values()),
    }


def _bastion(site: Site) -> str:
    return site.topology.in_zone(Zone.ADMIN)[0].name


def test_only_a_certificate_the_platform_signed_for_the_person_opens_the_servers(
    site: Site,
) -> None:
    """From an administrator's workstation, the certificate they got by signing in opens the
    bastion and, through it, every server; nothing else does.

    Their key alone, the same key certified by an authority the site does not
    trust, the certificate shown for `root`, and a password are all refused;
    the bastion offers no other way to sign in than a key.
    """
    access = site.access
    problems = []
    if access.bastion.outcome != ACCEPTED:
        problems.append(
            f"the bastion refused the administrator's certificate: {access.bastion.said}"
        )
    problems += [
        f"{host}: refused the administrator's certificate through the bastion: {tried.said}"
        for host, tried in access.behind.items()
        if tried.outcome != ACCEPTED
    ]
    if set(access.behind) | {_bastion(site)} != {host.name for host in site.topology.hosts}:
        problems.append("not every server of the platform was tried")
    problems += [
        f"{what} opened the door"
        for what, tried in access.refused.items()
        if tried.outcome != REFUSED
    ]
    if access.methods != {"publickey"}:
        problems.append(f"the bastion offers {sorted(access.methods)} to sign in, not a key alone")
    _none(problems)


def test_the_bastion_leads_to_the_servers_ssh_and_nowhere_else(site: Site) -> None:
    """Asked to lead to another port of a server, or to an address off the platform, the
    bastion refuses; it led to every server's SSH port for the other tries."""
    _none(
        [
            f"the bastion led to {where}"
            for where, tried in site.access.hops.items()
            # Refused for where it leads, not for who asks.
            if tried.outcome != REFUSED or "forwarding failed" not in tried.said
        ]
    )


def test_every_server_has_the_same_door(site: Site) -> None:
    """sshd, asked what it decides for someone coming from elsewhere, gives the same answer on
    every server: declared administrators only, by certificate only, nothing travelling with a
    session but its terminal, and its log names the certificate. The bastion lets in who comes
    from an administrator's workstation and lets a session hop to the servers' SSH port; the
    servers let in who comes through the bastion, and let nothing hop."""
    problems = []
    seen = _administration(site)
    addresses = sorted(f"{host.address}:22" for host in site.topology.hosts)
    access = administration_networks(site)
    for name, observed in seen.items():
        door = observed["door"]
        if door is None:
            problems.append(f"{name}: sshd would not say what it runs with")
            continue
        problems += [
            f"{name}: {setting} is {door.get(setting)!r}, not {wanted!r}"
            for setting, wanted in DOOR.items()
            if door.get(setting) != wanted
        ]
        # Who sshd lets in by where they come from: a wall behind the filtering.
        came_from = "workstations" if name == _bastion(site) else "bastions"
        wanted = sorted(f"*@{network}" for network in access[came_from])
        if sorted((door.get("allowusers") or "").split()) != wanted:
            problems.append(f"{name}: lets in from {door.get('allowusers')!r}, not {wanted}")
        if name == _bastion(site):
            if door.get("allowtcpforwarding") != "local":
                problems.append(f"{name}: the bastion lets sessions forward more than locally")
            if sorted((door.get("permitopen") or "").split()) != addresses:
                problems.append(f"{name}: the bastion leads to {door.get('permitopen')!r}")
        elif door.get("disableforwarding") != "yes":
            problems.append(f"{name}: a session may forward something through this server")
    _none(problems)


def test_every_server_trusts_the_authority_and_the_emergency_key_alone(site: Site) -> None:
    """The keys a server trusts to sign administrators' certificates are two: the one the
    platform's authority publishes, and the emergency authority's, kept offline."""
    seen = _administration(site)
    authorities = [
        observed["authority_key"] for observed in seen.values() if observed["authority_key"]
    ]
    if len(authorities) != 1 or len(authorities[0]) != 1:
        pytest.fail(
            "the authority's SSH key could not be read where it is published", pytrace=False
        )
    emergency = {key for observed in seen.values() for key in observed["emergency_key"] or []}
    if len(emergency) != 1:
        pytest.fail("the emergency authority's key could not be read", pytrace=False)
    wanted = sorted({*authorities[0], *emergency})
    _none(
        [
            f"{name}: trusts {observed['trusted']}, not the authority and the emergency key"
            for name, observed in seen.items()
            if observed["trusted"] != wanted
        ]
    )


def test_an_emergency_certificate_opens_the_bastion_and_says_so(site: Site) -> None:
    """A certificate the offline authority signed opens the bastion while the platform's
    authority is not needed; the bastion's log says it was an emergency one."""
    access = site.access
    if access.emergency is None or access.emergency_tried is None:
        pytest.skip("no emergency certificate was given to try (--emergency-certificate)")
    problems = []
    if not access.emergency.key_id.startswith(f"emergency {access.administrator} "):
        problems.append(f"the emergency certificate is named {access.emergency.key_id!r}")
    if access.emergency_tried.outcome != ACCEPTED:
        problems.append(
            f"the bastion refused the emergency certificate: {access.emergency_tried.said}"
        )
    bastion = str(site.topology.host(_bastion(site)).address)
    if bastion not in (_store(site)["emergency"] or []):
        problems.append("the trace store does not show the bastion's line naming the emergency")
    _none(problems)


def test_only_declared_administrators_may_act_as_root(site: Site) -> None:
    """On every server, sudo lets the declared administrators run a command as another account,
    and nobody else; the administrators' group holds them alone, and no password opens their
    accounts: a certificate does."""
    problems = []
    declared = sorted(name for name in _declared(site))
    for name, observed in _administration(site).items():
        if observed["may_act_as_another"] != declared:
            problems.append(
                f"{name}: sudo lets {observed['may_act_as_another']} act as another, not {declared}"
            )
        if observed["group"] != declared:
            problems.append(f"{name}: the administrators' group holds {observed['group']}")
        passwords = {
            account["name"]: account["password"] for account in site.observations[name].accounts
        }
        problems += [
            f"{name}: {person}'s account opens with a password"
            for person in declared
            if passwords.get(person) != "L"
        ]
    _none(problems)


def _declared(site: Site) -> set[str]:
    declared = {tuple(seen["declared"]) for seen in _administration(site).values()}
    if len(declared) != 1:
        pytest.fail(
            "the servers do not agree on who the declared administrators are", pytrace=False
        )
    return set(next(iter(declared)))


def test_every_session_as_root_is_recorded_in_the_store_of_sessions(site: Site) -> None:
    """A session opened as root on each server, in a terminal, is in the store of sessions on
    the collector, filed under that server, with what the terminal showed and the person who
    opened it; each host holds sessions itself while that store cannot be reached."""
    access = site.access
    store = _store(site)
    problems = [
        f"{name}: the session as root could not be opened: {tried.said}"
        for name, tried in access.sessions.items()
        if tried.outcome != ACCEPTED or access.shown not in tried.output
    ]
    if {name: store["service"].get(name) for name in RUNNING} != RUNNING:
        problems.append("the store of sessions is not running, or not at boot")
    if store["owner"] != 0 or store["open_to_others"]:
        problems.append("the store of sessions is open to others than root")
    for host in site.topology.hosts:
        recorded = store["recorded"].get(host.name)
        if recorded is None:
            problems.append(f"{host.name}: its session as root is not in the store")
            continue
        if (recorded["by"], recorded["as"]) != (access.administrator, "root"):
            problems.append(
                f"{host.name}: the session is filed as {recorded['by']} → {recorded['as']}"
            )
        if not recorded["shown"]:
            problems.append(f"{host.name}: the store does not hold what the terminal showed")
        if recorded["open_to_others"]:
            problems.append(f"{host.name}: the session's record is open to others than root")
        held = _administration(site)[host.name]["held"]
        if {name: held.get(name) for name in RUNNING} != RUNNING:
            problems.append(f"{host.name}: it cannot hold sessions while the store is away")
    _none(problems)


def test_a_host_whose_certificate_the_store_refuses_is_still_administered(site: Site) -> None:
    """The collector refuses a certificate while the session opens, not once it is open.

    sudo then turns to the sessions its host holds: whoever comes to give
    another certificate to a host that was off for too long can act as root.
    Refused later, sudo would stop there, and so would the deployment.
    """
    problems = []
    for host in site.topology.hosts:
        tried = [
            one
            for one in (site.observations[host.name].pki or {}).get("sessions", [])
            if one["flow"] == "sessions"
        ]
        if not tried:
            problems.append(f"{host.name}: did not try the store of sessions")
        problems += [
            f"{host.name}: the store refuses a certificate too late for sudo to turn elsewhere: "
            f"{one['with_a_stranger']}"
            for one in tried
            if one["with_a_stranger"].get("while") != "opening"
        ]
    _none(problems)


def test_the_trace_store_names_who_came_in_and_what_they_ran_as_root(site: Site) -> None:
    """Each server's own lines reach the trace store: the bastion and every server name the
    certificate an administrator came in with (its identifier is the person's name, with its
    serial number), and the command sudo ran for them."""
    store = _store(site)
    problems = []
    for host in site.topology.hosts:
        if str(host.address) not in store["certificate"]:
            problems.append(
                f"{host.name}: the trace store does not show who came in, by which certificate"
            )
        if str(host.address) not in store["commands"]:
            problems.append(f"{host.name}: the trace store does not show the command run as root")
    _none(problems)


def test_sessions_are_kept_as_long_as_the_traces(site: Site) -> None:
    """Each host's purge drops old days from the sessions it holds; the collector's, from the
    store of sessions too, with the traces' retention (proved in `test_traces`)."""
    seen = _administration(site)
    problems = []
    for name, observed in seen.items():
        stores = set(observed["purged"])
        if observed["held_store"] not in stores:
            problems.append(f"{name}: the sessions it holds are never purged")
        if observed["store"] and observed["store"]["path"] not in stores:
            problems.append(f"{name}: the store of sessions is never purged")
    _none(problems)
