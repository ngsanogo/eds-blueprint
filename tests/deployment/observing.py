"""Observing a deployed site, the way it is deployed: through Ansible.

One run gathers, on every machine, the connections it can open, the ruleset it
has loaded, what its listening ports speak, the certificate it holds, where
its traces go, how its secrets are kept, how people sign in and who may
administer it (`observe.yml`, `observe.py`). It leaves nothing there, but one
line each host writes in its own journal and one request the secrets store
refuses, both of which the collector must show, and what the identity provider
records of the two made-up people a sign-in is tried with: they hold no
entitlement and are removed.
"""

from __future__ import annotations

import json
import socket
import subprocess
import sys
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from eds.database import DATABASES
from eds.entitlements.profiles import platform_profiles
from eds.identity import directory, policy
from eds.identity.accounts import (
    MANAGER_ROLES,
    common_passwords,
    identifying_groups,
    privileged_groups,
    research_groups,
)
from eds.identity.realm import REALM, settings
from eds.network.matrix import Channel, FlowMatrix, Zone
from eds.network.topology import Topology, resolve
from eds.pki.policy import GROUPS, OUTSIDE_TLS12, WEAK_GROUP
from tests.deployment.access import Access
from tests.deployment.depositing import DepositTrial
from tests.deployment.directory import DirectoryTrial
from tests.deployment.reidentifying import ReidentificationTrial
from tests.deployment.reviewing import Review

DEPLOY = Path(__file__).parents[2] / "deploy"
PLAYBOOK = Path(__file__).with_name("observe.yml")
WITNESSES = "witnesses"
# Ports no flow declares, probed besides the declared ones: the web without
# TLS, the identity provider's database and what it tells about its health.
UNDECLARED_PORTS = (80, 5432, 9000)
TIMEOUT_SECONDS = 2
# How long the collector is given to show the line every host just wrote.
COLLECTION_SECONDS = 20

# The recommendation's example of a password used alone: fourteen characters of three kinds.
EXAMPLE_PASSWORD = {"length": 14, "kinds": ["upper", "lower", "digit"]}
# The flows that end in a database, and what they ask it for.
ENDS_IN_A_DATABASE = {
    flow: {"database": DATABASES[zone].name, "account": DATABASES[zone].fed_by}
    for flow, zone in (
        ("identities", "nominative"),
        ("warehouse-loading", "warehouse"),
        ("project-extraction", "workspaces"),
    )
}
# Passwords the identity provider is asked to take: the example, then weaker ones.
PASSWORDS: tuple[dict[str, Any], ...] = (
    EXAMPLE_PASSWORD,
    {"length": 13, "kinds": ["upper", "lower", "digit"]},
    {"length": 14, "kinds": ["upper", "lower"]},
    {"length": 14, "kinds": ["lower", "digit"]},
    {"length": 14, "kinds": ["upper", "digit"]},
    {"length": 16, "kinds": ["lower"]},
)

type Target = tuple[str, int]
# A TLS flow a host may start: the flow, the address and port that serve it
# and, for a database, the account and the database to ask for.
type Call = tuple[str, str, int, dict[str, str] | None]


@dataclass(frozen=True)
class Observation:
    """What one machine reported."""

    # The address its own packets bear.
    address: str
    connections: dict[Target, str]
    table: str | None
    ruleset_file: str | None
    loads_at_boot: bool
    # Each TCP port listening beyond the loopback: what it speaks and, for TLS, what it accepts.
    listeners: tuple[dict[str, Any], ...]
    # The host's certificate, its renewal, and what its authority asks; None off the platform.
    pki: dict[str, Any] | None
    # Every local account, with the state of its password.
    accounts: tuple[dict[str, Any], ...]
    # Where the host's traces go and, on the collector, what is kept; None off the platform.
    traces: dict[str, Any] | None
    # On the host that runs it: how the authority's key is sealed; how the secrets store stands.
    authority: dict[str, Any] | None
    secrets: dict[str, Any] | None
    # On the host that runs it: who administers the identity provider, and how people sign in.
    identity: dict[str, Any] | None
    # Who may get in and act as root; on the collector, what administrators' sessions left.
    administration: dict[str, Any] | None
    # What the host keeps of the zones' databases, and what each answers it; None off the platform.
    databases: dict[str, Any] | None
    # On the host deposits come in at: where they pass, and who gets at them.
    intake: dict[str, Any] | None
    # There too: the door of the restricted team, its certificate and its keys.
    team: dict[str, Any] | None
    officer: dict[str, Any] | None
    # What a machine of the hospital's side got for the officer.
    mail: list[dict[str, Any]] | None
    # On the warehouse's host: the site's vocabulary, and what it gives the codes.
    vocabulary: dict[str, Any] | None
    # And there: the report of how complete what was deposited is, made as it was asked for.
    completeness: dict[str, Any] | None
    # On the workspaces' host: R, Python, and the audit library the database loaded.
    workspace: dict[str, Any] | None
    # On the warehouse's, which fills them: what each project's workspace holds, and who reads it.
    projects: dict[str, Any] | None
    # On a host that saves: one more backup, what reached the storage, and a
    # restore of it rehearsed apart.
    backups: dict[str, Any] | None
    rehearsal: dict[str, Any] | None


@dataclass(frozen=True)
class Site:
    matrix: FlowMatrix
    topology: Topology
    witnesses: tuple[str, ...]
    ports: tuple[int, ...]
    # Addresses on the Internet, by the name they were given under.
    internet: dict[str, tuple[Target, ...]]
    # The root certificate the site's administrators hold.
    root: x509.Certificate
    observations: dict[str, Observation]
    # When that began and ended, by the clock of the machine that asks.
    during: tuple[datetime, datetime]
    # What the administrator tried from their workstation before the site was observed.
    access: Access
    # What people of the establishment's directory met when they signed in, then.
    directory: DirectoryTrial
    # What became of made-up patients deposited, where the inventory lets the proofs do it.
    deposit: DepositTrial | None
    # What the restricted team did at its door, and what its database refused.
    reidentification: ReidentificationTrial
    # The report of the traces of all that, asked for as an operator does.
    review: Review

    def outcome(self, machine: str, address: object, port: int) -> str:
        return self.observations[machine].connections[(str(address), port)]


def resolve_target(target: str) -> tuple[Target, ...]:
    name, _, port = target.rpartition(":")
    found = socket.getaddrinfo(name, int(port), family=socket.AF_INET, type=socket.SOCK_STREAM)
    return tuple(sorted({(str(entry[4][0]), int(port)) for entry in found}))


def _single_addresses(topology: Topology, external: str) -> list[str]:
    networks = topology.externals[external].networks
    return [str(network.network_address) for network in networks if network.num_addresses == 1]


def host_targets(site_hosts: Topology, matrix: FlowMatrix, ports: tuple[int, ...]) -> list[Target]:
    """What a platform host is asked to try: every host and every external, on every port."""
    addresses = [str(host.address) for host in site_hosts.hosts]
    for external in matrix.externals:
        addresses += _single_addresses(site_hosts, external.id)
    return [(address, port) for address in sorted(set(addresses)) for port in ports]


def tls_calls(topology: Topology, matrix: FlowMatrix) -> dict[str, list[Call]]:
    """For each host, the TLS flows the matrix lets it start towards a host of the platform."""
    addresses = {host.name: str(host.address) for host in topology.hosts}
    calls: dict[str, list[Call]] = {name: [] for name in addresses}
    for flow in matrix.flows:
        if flow.channel is not Channel.TLS or flow.port is None:
            continue
        served = [name for name in resolve(flow.destination, topology) if name in addresses]
        for caller in resolve(flow.source, topology):
            if caller in addresses:
                wanted = ENDS_IN_A_DATABASE.get(flow.id)
                calls[caller] += [(flow.id, addresses[name], flow.port, wanted) for name in served]
    return calls


def doors(topology: Topology) -> dict[str, dict[str, Any]]:
    """The database of each zone that keeps one, and every account a host tries there."""
    everyone = {"postgres"} | {
        account
        for database in DATABASES.values()
        for account in (database.owner, *database.accounts)
    }
    return {
        zone: {
            "address": str(topology.in_zone(Zone(zone))[0].address),
            "database": database.name,
            "accounts": sorted(everyone),
        }
        for zone, database in DATABASES.items()
    }


def stranger() -> tuple[str, str]:
    """A certificate no authority signed, with its key: what anyone can make."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "stranger")])
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(hours=1))
        .sign(key, hashes.SHA256())
    )
    return (
        certificate.public_bytes(serialization.Encoding.PEM).decode("ascii"),
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode("ascii"),
    )


def observe(
    inventory: Path,
    targets: dict[str, list[Target]],
    topology: Topology,
    matrix: FlowMatrix,
    out: Path,
    access: dict[str, Any],
    reidentification: ReidentificationTrial,
) -> tuple[dict[str, Observation], x509.Certificate, tuple[datetime, datetime]]:
    """What every machine reports, the root certificate the administrators hold, and when."""
    variables = out / "request.json"
    variables.write_text(
        json.dumps(
            {
                "targets": targets,
                "platform": [host.name for host in topology.hosts],
                "timeout": TIMEOUT_SECONDS,
                "tls": {"outside_tls12": OUTSIDE_TLS12, "groups": sorted({*GROUPS, WEAK_GROUP})},
                "stranger": stranger(),
                "sessions": tls_calls(topology, matrix),
                "doors": doors(topology),
                "marker": f"proof {uuid.uuid4().hex}",
                "refused": f"proof-{uuid.uuid4().hex}",
                "senders": [str(host.address) for host in topology.hosts],
                "wait": COLLECTION_SECONDS,
                "identity": {
                    "realm": REALM,
                    "settings": sorted(settings()),
                    "conforming": EXAMPLE_PASSWORD,
                    "passwords": PASSWORDS,
                    "common_passwords": sorted(common_passwords())[:5],
                    "failures": policy.FAILURES_BEFORE_CLOSING,
                    "code": {
                        "digits": policy.CODE_DIGITS,
                        "seconds": policy.CODE_SECONDS,
                        "digest": policy.CODE_DIGEST,
                    },
                    "identifying_groups": sorted(identifying_groups(platform_profiles())),
                    "research_groups": sorted(research_groups(platform_profiles())),
                    "privileged_groups": sorted(privileged_groups(platform_profiles())),
                    "administrator_password_days": policy.ADMINISTRATOR_PASSWORD_DAYS,
                    "identity_manager": "identity-manager",
                    "manager_roles": sorted(MANAGER_ROLES),
                    "storage": directory.PROVIDER_TYPE,
                    "copier": directory.MAPPER_TYPE,
                },
                "access": access,
                # What the trial left for the trace store to show, and where from.
                "team": {
                    "consulted": reidentification.consulted,
                    "exercised": reidentification.rights.exercised
                    if reidentification.rights is not None
                    else [],
                    "consulted_at": [str(topology.in_zone(Zone.NOMINATIVE)[0].address)],
                    "turned_away": reidentification.turned_away,
                    "turned_away_at": [str(topology.in_zone(Zone.INTAKE)[0].address)],
                },
                # Who asked for the trial's medical emergency: its message names them.
                "told_about": reidentification.emergency.asks
                if reidentification.emergency is not None
                else None,
                "out": str(out),
            }
        ),
        encoding="utf-8",
    )
    began = datetime.now(UTC)
    done = subprocess.run(  # noqa: S603 - a fixed tool, arguments passed as a list
        [
            str(Path(sys.executable).with_name("ansible-playbook")),
            "--inventory",
            str(inventory.resolve()),
            "--limit",
            ":".join(sorted(targets)),
            "--extra-vars",
            f"@{variables}",
            str(PLAYBOOK),
        ],
        cwd=DEPLOY,
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode != 0:
        pytest.fail(f"the site could not be observed:\n{done.stdout}\n{done.stderr}")
    ended = datetime.now(UTC)

    observations = {}
    for machine in targets:
        seen = json.loads((out / f"{machine}.json").read_text(encoding="utf-8"))
        observations[machine] = Observation(
            address=seen["address"],
            connections={
                (attempt["address"], attempt["port"]): attempt["outcome"]
                for attempt in seen["connections"]
            },
            table=seen["table"],
            ruleset_file=seen["ruleset_file"],
            loads_at_boot=seen["loads_at_boot"],
            listeners=tuple(seen["listeners"]),
            pki=seen["pki"],
            accounts=tuple(seen["accounts"]),
            traces=seen["traces"],
            authority=seen["authority"],
            secrets=seen["secrets"],
            identity=seen["identity"],
            administration=seen["administration"],
            databases=seen["databases"],
            intake=seen["intake"],
            team=seen["team"],
            officer=seen["officer"],
            mail=seen["mail"],
            vocabulary=seen["vocabulary"],
            completeness=seen["completeness"],
            workspace=seen["workspace"],
            projects=seen["projects"],
            backups=seen["backups"],
            rehearsal=seen["rehearsal"],
        )
    root = x509.load_pem_x509_certificate((out / "root_ca.crt").read_bytes())
    return observations, root, (began, ended)
