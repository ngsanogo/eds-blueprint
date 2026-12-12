"""Deployment proofs of encryption in transit and of hosts' certificates (SEC-RES-3, SEC-AUT-3)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from ipaddress import ip_address
from typing import Any

import pytest
from cryptography import x509
from cryptography.x509.verification import PolicyBuilder, Store, VerificationError

from eds.compliance.model import Export
from eds.network.matrix import Channel
from eds.network.topology import resolve
from eds.pki.policy import GROUPS, PROTOCOLS, WEAK_GROUP, certificate_problems, suite_conforms
from eds.pki.report import TlsService, render_tls_report
from tests.deployment.observing import Site

# Every TLS flow of the matrix is in one of these four sets. A flow machines
# start on their own is added to the first: its service must then end the
# session of a caller that shows no certificate of the authority. A flow in
# the second is started by a person, who proves who they are once the session
# is open: `test_identity.py` shows how. A flow in the third goes to a service
# of the establishment, which knows the platform as it chooses to: by an
# account for the directory, by the host's address for the mail relay, or by
# its certificate if that relay asks for one. What the platform proves there
# is that it checks the server: `test_directory.py` and
# `tests/nominative/test_officer.py` show it. SEC-AUT-3 is delivered in part
# for them.
MUTUALLY_AUTHENTICATED = frozenset(
    {
        "certificate-authority",
        "traces",
        "sessions",
        "identities",
        "warehouse-loading",
        "project-extraction",
    }
)
STARTED_BY_PEOPLE = frozenset(
    {"identity", "administrator-sign-in", "administrator-certificates", "reidentification"}
)
TO_THE_ESTABLISHMENT = frozenset({"directory", "officer-mail"})
# The provider takes no certificate from the restricted team's door, which
# asks it, as any browser may, to exchange a person's code: it proves with
# PKCE that it asked for that code (`tests/reidentification/test_signin.py`).
FOR_PEOPLE = frozenset({"reidentification-sign-in"})
# The authority lets a host in to enrol with a token: it asks for the
# certificate when a host renews one, not when the session opens.
ASKED_ON_RENEWAL = frozenset({"certificate-authority"})
# A certificate is renewed long before this share of its life has passed.
OLDEST_SHARE = 0.5
# How far a host's clock may be from that of the machine that asks.
CLOCKS = timedelta(seconds=10)
SOUND_RENEWALS = {"success", "exec-condition"}  # renewed, or not due yet
# What `passwd --status` says of an account no password opens.
LOCKED = "L"
PASSWORD_STATES = {"P": "opens with a password", "NP": "opens without any password"}
NOBODY = 65534
FIRST_PERSON = 1000
# How a database lets an account in without a password: as the system account
# of the same name on its own host, or by a certificate of the site's authority.
WITHOUT_PASSWORD = frozenset({"peer", "cert"})
# How the identity provider knows a client by a key the client alone holds.
BY_SIGNATURE = "client-jwt"


def _none(problems: list[str]) -> None:
    """Every problem found on the site is reported, not only the first one."""
    if problems:
        pytest.fail("\n".join(problems), pytrace=False)


def test_no_service_listens_in_cleartext(site: Site) -> None:
    """Beyond the loopback, every listening port speaks SSH or TLS, as its flow declares."""
    problems = []
    spoken: dict[str, dict[int, str]] = {}
    for host in site.topology.hosts:
        listeners = site.observations[host.name].listeners
        spoken[host.name] = {listener["port"]: listener["speaks"] for listener in listeners}
        if not listeners:
            problems.append(f"{host.name}: no listening port was seen, not even SSH")
        problems += [
            f"{host.name}: port {listener['port']} speaks neither TLS nor SSH "
            + (
                "(it takes no connection)"
                if listener["said"] is None
                else f"(it first says {listener['said']!r})"
            )
            for listener in listeners
            if listener["speaks"] == "other"
        ]
    hosts = {host.name for host in site.topology.hosts}
    for flow in site.matrix.flows:
        served_by = [name for name in resolve(flow.destination, site.topology) if name in hosts]
        if flow.channel is Channel.CLEARTEXT or not served_by:
            continue
        assert flow.port is not None
        speaking = {
            name: spoken[name][flow.port] for name in served_by if flow.port in spoken[name]
        }
        if not speaking:
            problems.append(f"`{flow.id}`: nothing listens on port {flow.port}")
        problems += [
            f"`{flow.id}`: {name} speaks {protocol} on port {flow.port}, not {flow.channel.value}"
            for name, protocol in speaking.items()
            if protocol != flow.channel.value
        ]
    _none(problems)


def _refusal(offer: dict[str, Any], what: str) -> list[str]:
    """Nothing when the endpoint refused the offer; else why that is not established."""
    if offer["outcome"] == "accepted":
        return [f"accepts {what} ({offer['protocol']}, {offer['suite']})"]
    if offer["outcome"] == "not offered":
        return [f"could not be offered {what}: nothing shows it refuses them"]
    return []


def _written_up(where: str, service: dict[str, Any]) -> TlsService:
    offers = (service["default"], service["tls12"])
    return TlsService(
        name=where,
        negotiated=tuple(
            (offer["protocol"], offer["suite"])
            for offer in offers
            if offer["outcome"] == "accepted"
        ),
        old_protocols=service["old_protocols"]["outcome"],
        other_suites=service["outside_policy"]["outcome"],
        groups=tuple(name for name, outcome in service["groups"].items() if outcome == "accepted"),
        chain=tuple(
            x509.load_pem_x509_certificate(pem.encode("ascii"))
            for pem in service["default"]["chain"]
        ),
    )


def test_tls_services_follow_the_policy(site: Site, evidence_reports: dict[Export, str]) -> None:
    """Each TLS service keeps to TLS 1.2 and 1.3, and to the policy's suites, groups and keys."""
    services = [
        (f"{host.name}:{listener['port']}", listener)
        for host in site.topology.hosts
        for listener in site.observations[host.name].listeners
        if listener["speaks"] == "tls"
    ]
    if not services:
        pytest.fail("no TLS service was seen on the site", pytrace=False)
    evidence_reports[Export.TLS_PARAMETERS] = render_tls_report(
        [_written_up(where, service) for where, service in services],
        observed_at=datetime.now(UTC),
    )
    problems = []
    for where, service in services:
        found = []
        default = service["default"]
        if not service["steady"]:
            found.append("stopped answering while it was questioned: its refusals show nothing")
        if default["protocol"] not in PROTOCOLS:
            found.append(f"negotiates {default['protocol']}")
        for offer in (default, service["tls12"]):
            if offer["outcome"] == "accepted" and not suite_conforms(
                offer["protocol"], offer["suite"]
            ):
                found.append(f"negotiates {offer['suite']} in {offer['protocol']}")
        found += _refusal(service["old_protocols"], "TLS 1.0 or 1.1")
        found += _refusal(service["outside_policy"], "suites outside the policy")
        accepted = {name for name, outcome in service["groups"].items() if outcome == "accepted"}
        if WEAK_GROUP in accepted:
            found.append(f"exchanges keys on {WEAK_GROUP}")
        if not accepted & GROUPS:
            found.append("accepts none of the policy's key-exchange groups")
        for pem in default["chain"]:
            certificate = x509.load_pem_x509_certificate(pem.encode("ascii"))
            subject = certificate.subject.rfc4514_string()
            found += [
                f"certificate `{subject}`: {problem}"
                for problem in certificate_problems(certificate)
            ]
        problems += [f"{where}: {problem}" for problem in found]
    _none(problems)


def _refused(answer: dict[str, Any]) -> bool:
    """The authority answered no: an HTTP refusal, or a TLS alert before any answer."""
    if "status" in answer:
        return 400 <= int(answer["status"]) < 500
    return "ALERT" in str(answer["error"])


def _sessions(site: Site) -> list[str]:
    """What is wrong with how the services of automatic flows treated each caller's session."""
    problems = []
    tried_on = set()
    for host in site.topology.hosts:
        state = site.observations[host.name].pki or {}
        for tried in state.get("sessions", []):
            if tried["flow"] not in MUTUALLY_AUTHENTICATED - ASKED_ON_RENEWAL:
                continue
            tried_on.add(tried["flow"])
            where = f"{host.name}: `{tried['flow']}` at {tried['address']}:{tried['port']}"
            if tried["own_certificate"]["outcome"] != "kept":
                problems.append(f"{where}: its own certificate is not let in")
            problems += [
                f"{where}: a caller {caller} is not turned away"
                for key, caller in (
                    ("without_certificate", "without a certificate"),
                    ("with_a_stranger", "with a certificate nobody signed"),
                )
                if tried[key]["outcome"] != "ended"
            ]
    problems += [
        f"`{flow}`: no host tried it"
        for flow in sorted(MUTUALLY_AUTHENTICATED - ASKED_ON_RENEWAL - tried_on)
    ]
    return problems


def test_an_automatic_exchange_needs_a_certificate_of_the_authority(site: Site) -> None:
    """An exchange hosts start on their own is refused without a certificate the authority signed.

    Each host opens every TLS flow the matrix lets it start: without a
    certificate, then with one nobody signed, then with its own. The service
    ends the first two sessions and keeps the third. The authority itself is
    tried on a renewal, where it asks for the certificate; the host's own
    certificate is tried there on a request that changes nothing.
    """
    over_tls = {flow.id for flow in site.matrix.flows if flow.channel is Channel.TLS}
    problems = [
        f"`{flow}`: nothing here proves who calls"
        for flow in sorted(
            over_tls
            - MUTUALLY_AUTHENTICATED
            - STARTED_BY_PEOPLE
            - TO_THE_ESTABLISHMENT
            - FOR_PEOPLE
        )
    ]
    problems += _sessions(site)
    for host in site.topology.hosts:
        state = site.observations[host.name].pki or {}
        tried = state.get("renewal", {"error": "the host holds no certificate to try with"})
        if "error" in tried:
            problems.append(f"{host.name}: the exchange could not be tried: {tried['error']}")
            continue
        without, intruder, own = (
            tried["without_certificate"],
            tried["with_a_stranger"],
            tried["own_certificate"],
        )
        if own.get("status") != 200:
            problems.append(f"{host.name}: its own certificate is not let in: {own}")
        if "status" not in without or not _refused(without):
            problems.append(f"{host.name}: renewal without a certificate is not refused: {without}")
        if not _refused(intruder):
            problems.append(
                f"{host.name}: renewal with a certificate nobody signed is not refused: {intruder}"
            )
    _none(problems)


def _provider_accounts(host: str, provider: dict[str, Any]) -> list[str]:
    """What a password opens in the identity provider's database or in its administration."""
    database = provider["database"]
    if not database["accounts"] or not database["ways_in"]:
        return [f"{host}: the accounts of the identity provider's database could not be read"]
    problems = [
        f"{host}: the database account `{account['name']}` has a password"
        for account in database["accounts"]
        if account["password"]
    ]
    problems += [
        f"{host}: the database lets `{way['account']}` in by `{way['method']}`"
        for way in database["ways_in"]
        if way["method"] not in WITHOUT_PASSWORD
    ]
    if not database["sessions"]:
        problems.append(f"{host}: the identity provider holds no session with its database")
    elif not all(held["tls"] and held["certificate"] for held in database["sessions"]):
        problems.append(
            f"{host}: the identity provider reaches its database without TLS or a certificate"
        )

    if not provider["administered"]:
        return [*problems, f"{host}: the identity provider refuses the deployment key"]
    administration = provider["administration"]
    if administration["without_the_key"]:
        problems.append(f"{host}: the identity provider is administered without deployment's key")
    if administration["with_the_secret_drawn"]:
        problems.append(f"{host}: a secret opens the identity provider's administration")
    problems += [
        f"{host}: the client `{client}` administers the identity provider by `{known_by}`"
        for client, known_by in administration["acting_alone"]
        if known_by != BY_SIGNATURE
    ]
    key = provider["key"]
    if key is None or key["owner"] != "root" or key["open_to_others"]:
        problems.append(f"{host}: deployment's key to the identity provider is not root's alone")
    return problems


def test_no_service_account_opens_with_a_password(site: Site) -> None:
    """The accounts services run under are locked: no password authenticates them.

    These are each host's system accounts, the accounts of the identity
    provider's database, and the client deployment administers that provider
    as. The database takes an account in as the system account of the same
    name or by the host's certificate; the provider grants deployment a token
    for a request signed by a key that stays on its host, and for nothing
    else: not for the client's name alone, not for the secret the provider
    drew for it.
    """
    problems = []
    for host in site.topology.hosts:
        provider = site.observations[host.name].identity
        if provider is not None:
            problems += _provider_accounts(host.name, provider)
        services = [
            account
            for account in site.observations[host.name].accounts
            if 0 < account["uid"] < FIRST_PERSON or account["uid"] == NOBODY
        ]
        if not services:
            problems.append(f"{host.name}: no service account could be read")
        for account in services:
            state = account["password"]
            if state != LOCKED:
                said = PASSWORD_STATES.get(state, "has a password in an unknown state")
                problems.append(f"{host.name}: the account `{account['name']}` {said}")
    _none(problems)


def test_every_host_renews_its_certificate(site: Site) -> None:
    """Each host holds a young certificate of the site's authority, and renews it on a schedule.

    Young: in the first half of its life, where a certificate renewed on time
    always is. On a site older than a certificate's life, that shows renewals
    happened; `make lab-soak` waits that long on the lab. Its age is that of
    the moment it was read, by the host's own clock, which must be right.
    """
    began, ended = site.during
    problems = []
    for host in site.topology.hosts:
        state = site.observations[host.name].pki or {}
        if not state.get("certificate"):
            problems.append(f"{host.name}: holds no certificate")
            continue
        if x509.load_pem_x509_certificate(state["root"].encode("ascii")) != site.root:
            problems.append(f"{host.name}: trusts another root than the site's")
        read_at = datetime.fromisoformat(state["read_at"])
        if not began - CLOCKS <= read_at <= ended + CLOCKS:
            problems.append(f"{host.name}: its clock says {read_at}, between {began} and {ended}")
        verifier = PolicyBuilder().store(Store([site.root])).time(read_at)
        leaf, *issuers = x509.load_pem_x509_certificates(state["certificate"].encode("ascii"))
        for subject in (x509.DNSName(host.name), x509.IPAddress(ip_address(str(host.address)))):
            try:
                verifier.build_server_verifier(subject).verify(leaf, issuers)
            except VerificationError as error:
                problems.append(
                    f"{host.name}: its certificate does not hold for {subject.value}: {error}"
                )
        life = leaf.not_valid_after_utc - leaf.not_valid_before_utc
        share = (read_at - leaf.not_valid_before_utc) / life
        if share > OLDEST_SHARE:
            problems.append(
                f"{host.name}: its certificate has lived {share:.0%} of its life without renewal"
            )
        if state["timer_enabled"] != "enabled" or state["timer_active"] != "active":
            problems.append(f"{host.name}: the renewal is not scheduled")
        if state["last_renewal"] not in SOUND_RENEWALS:
            problems.append(f"{host.name}: the last renewal ended in `{state['last_renewal']}`")
    _none(problems)
