"""An administrator's way in, tried for real from their workstation (ADR 15).

The proofs run where an administrator works: this machine is one of the site's
administrators' workstations, and holds the key the inventory deploys with and
the certificate the authority signed for it when its owner signed in (`make
lab-sign-in` in the lab). Before the site is observed, they try the bastion and
every host behind it with that certificate, and with what must not open them;
they ask the bastion to lead elsewhere than to an SSH port; and they open a
session as root on every host, for the trace store and the store of sessions
to show.

Who the hosts are is not in question here: the tries take any host key on
first sight, in a known-hosts file of their own.
"""

from __future__ import annotations

import shlex
import shutil
import subprocess
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519
from cryptography.hazmat.primitives.serialization import ssh

from eds.network.matrix import Zone
from eds.network.topology import Topology

DEPLOY = Path(__file__).parents[2] / "deploy"
ACCEPTED = "accepted"
REFUSED = "refused"
SSH_SECONDS = 30
# An address no platform host has: the bastion must not lead there.
ELSEWHERE = "192.0.2.1"
# What the session prints is its line with the letters `a` to `f` in capitals:
# found in what the terminal showed, it was printed, not merely asked for.
SHOWN = str.maketrans("abcdef", "ABCDEF")


@dataclass(frozen=True)
class Tried:
    """How one try ended, and what the other end and ssh said."""

    outcome: str
    said: str
    output: str = ""


@dataclass(frozen=True)
class Certificate:
    """An administrator's certificate, as the servers log it when it is shown."""

    key_id: str
    serial: int

    @property
    def logged(self) -> str:
        return f"ID {self.key_id} (serial {self.serial})"

    def request(self) -> dict[str, Any]:
        # In pieces: the line the hosts look for is put together there, so
        # that only the servers' own lines hold it, not the request itself.
        return {"key_id": self.key_id, "serial": self.serial}


@dataclass(frozen=True)
class Access:
    administrator: str
    certificate: Certificate
    # With the certificate: the bastion, then each host behind it.
    bastion: Tried
    behind: dict[str, Tried]
    # What must not open the door, by what it is and where it was tried.
    refused: dict[str, Tried]
    # What the bastion offers to sign in with.
    methods: frozenset[str]
    # Where the bastion was asked to lead, other than an SSH port of the platform.
    hops: dict[str, Tried]
    # A session as root on each platform host: its marker, and how it went.
    marker: str
    sessions: dict[str, Tried]
    emergency: Certificate | None
    emergency_tried: Tried | None

    @property
    def line(self) -> str:
        """What the session as root prints, before it is put in capitals."""
        return session_line(self.marker)

    @property
    def shown(self) -> str:
        return self.line.translate(SHOWN)

    def request(self, topology: Topology) -> dict[str, Any]:
        """What the observed hosts are told to look for, in pieces (`Certificate.request`)."""
        bastion = topology.in_zone(Zone.ADMIN)[0]
        return {
            "administrator": self.administrator,
            "certificate": self.certificate.request(),
            "emergency": self.emergency.request() if self.emergency else None,
            "bastion": str(bastion.address),
            "senders": [str(host.address) for host in topology.hosts],
            "marker": self.marker,
        }


def session_line(marker: str) -> str:
    return f"session {marker}"


@dataclass(frozen=True)
class Door:
    """How this workstation reaches the bastion, as whom, with which key."""

    administrator: str
    key: Path
    reach: tuple[str, int]
    bastion: str
    hosts: dict[str, str]


def door(listed: dict[str, Any], topology: Topology) -> Door:
    """The bastion and the administrator the inventory deploys as."""
    bastion = topology.in_zone(Zone.ADMIN)[0]
    held = listed.get("_meta", {}).get("hostvars", {}).get(bastion.name, {})
    reach = (held.get("ansible_host", bastion.name), held.get("ansible_port", 22))
    administrator = held.get("ansible_user")
    key = held.get("ansible_ssh_private_key_file")
    values = [reach[0], administrator, key]
    if not administrator or not key or any("{{" in str(value) for value in values):
        pytest.fail(
            f"the inventory must say plainly how {bastion.name} is reached, as whom and with "
            "which key (ansible_host, ansible_port, ansible_user, ansible_ssh_private_key_file)",
            pytrace=False,
        )
    return Door(
        administrator=str(administrator),
        key=(DEPLOY / str(key)).resolve(),
        reach=(str(reach[0]), int(reach[1])),
        bastion=bastion.name,
        hosts={host.name: str(host.address) for host in topology.hosts},
    )


def certificate_of(path: Path) -> tuple[ssh.SSHCertificate, Certificate]:
    try:
        held = ssh.load_ssh_public_identity(path.read_bytes())
    except (OSError, ValueError) as error:
        pytest.fail(f"no certificate to try at {path}: {error}", pytrace=False)
    if not isinstance(held, ssh.SSHCertificate):
        pytest.fail(f"{path} is a key, not a certificate", pytrace=False)
    return held, Certificate(key_id=held.key_id.decode(), serial=held.serial)


class Workstation:
    """ssh, as an administrator runs it, with nothing of this machine's own settings."""

    def __init__(self, way: Door, scratch: Path) -> None:
        self.door = way
        self.scratch = scratch
        self.known = scratch / "known_hosts"
        self.common = [
            "-F",
            "none",
            "-o",
            "BatchMode=yes",
            "-o",
            "IdentitiesOnly=yes",
            "-o",
            "IdentityAgent=none",
            "-o",
            f"UserKnownHostsFile={self.known}",
            "-o",
            "StrictHostKeyChecking=accept-new",
            "-o",
            f"ConnectTimeout={SSH_SECONDS // 3}",
        ]
        self.own = self.identity("certificate", way.key.with_name(f"{way.key.name}-cert.pub"))

    def identity(self, name: str, certificate: Path | bytes | None) -> list[str]:
        """The administrator's key, alone or with a certificate, in a folder of its own."""
        folder = self.scratch / name
        folder.mkdir(mode=0o700)
        key = folder / "key"
        shutil.copyfile(self.door.key, key)
        key.chmod(0o600)
        options = ["-i", str(key)]
        if certificate is not None:
            shown = folder / "key-cert.pub"
            held = certificate if isinstance(certificate, bytes) else certificate.read_bytes()
            shown.write_bytes(held)
            options += ["-o", f"CertificateFile={shown}"]
        return options

    def run(
        self,
        identity: list[str],
        *,
        user: str | None = None,
        host: str | None = None,
        command: list[str] | None = None,
        options: tuple[str, ...] = (),
        terminal: bool = False,
    ) -> Tried:
        """One ssh, to the bastion or, through it with the certificate, to a host behind it."""
        reach_host, reach_port = self.door.reach
        login = user or self.door.administrator
        argv = ["ssh", *self.common, *identity, *options]
        if terminal:
            argv.append("-tt")
        if host is None or host == self.door.bastion:
            argv += ["-p", str(reach_port), f"{login}@{reach_host}"]
        else:
            jump = [
                "ssh",
                *self.common,
                *self.own,
                "-W",
                "%h:%p",
                "-p",
                str(reach_port),
                f"{self.door.administrator}@{reach_host}",
            ]
            argv += ["-o", f"ProxyCommand={shlex.join(jump)}", f"{login}@{self.door.hosts[host]}"]
        if command is not None:
            # The server hands the command to the account's shell as one line.
            argv += ["--", shlex.join(command)]
        try:
            done = subprocess.run(  # noqa: S603 - ssh, with arguments of our own
                argv,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=SSH_SECONDS,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return Tried(REFUSED, f"no answer within {SSH_SECONDS} seconds")
        said = done.stderr.strip().splitlines()
        return Tried(
            ACCEPTED if done.returncode == 0 else REFUSED,
            said[-1] if said else "",
            done.stdout.replace("\r", ""),
        )


def stranger_certificate(public_key: bytes, administrator: str) -> bytes:
    """A certificate for the administrator's own key and name, from an authority no one trusts."""
    now = datetime.now(UTC)
    signed = (
        ssh.SSHCertificateBuilder()
        .public_key(ssh.load_ssh_public_key(public_key))  # type: ignore[arg-type]
        .serial(1)
        .type(ssh.SSHCertificateType.USER)
        .key_id(administrator.encode())
        .valid_principals([administrator.encode()])
        .valid_after(int((now - timedelta(minutes=5)).timestamp()))
        .valid_before(int((now + timedelta(hours=1)).timestamp()))
        .add_extension(b"permit-pty", b"")
        .sign(ed25519.Ed25519PrivateKey.generate())
    )
    return signed.public_bytes() + b"\n"


def public_key_of(private_key: Path) -> bytes:
    try:
        held = serialization.load_ssh_private_key(private_key.read_bytes(), password=None)
    except (OSError, ValueError, TypeError) as error:
        pytest.fail(f"the administrator's key at {private_key} cannot be read: {error}")
    return held.public_key().public_bytes(
        serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH
    )


def methods_offered(said: str) -> frozenset[str]:
    """The ways to sign in a server listed when it refused: `Permission denied (a,b).`"""
    if "(" not in said:
        return frozenset()
    return frozenset(said.rsplit("(", 1)[1].rstrip(").").split(","))


def try_access(
    listed: dict[str, Any], topology: Topology, scratch: Path, emergency: Path | None
) -> Access:
    """Every try, in the order a person would make them; the site is then observed."""
    way = door(listed, topology)
    workstation = Workstation(way, scratch)
    _, own = certificate_of(way.key.with_name(f"{way.key.name}-cert.pub"))
    behind = sorted(name for name in way.hosts if name != way.bastion)
    first = behind[0]

    stranger = workstation.identity(
        "stranger", stranger_certificate(public_key_of(way.key), way.administrator)
    )
    alone = workstation.identity("key alone", None)
    refused = {
        "the key alone, at the bastion": workstation.run(alone, command=["true"]),
        f"the key alone, at {first}": workstation.run(alone, host=first, command=["true"]),
        "a certificate from another authority, at the bastion": workstation.run(
            stranger, command=["true"]
        ),
        f"a certificate from another authority, at {first}": workstation.run(
            stranger, host=first, command=["true"]
        ),
        "the certificate, as root": workstation.run(workstation.own, user="root", command=["true"]),
    }
    password = workstation.run(
        [],
        command=["true"],
        options=(
            "-o",
            "PubkeyAuthentication=no",
            "-o",
            "PreferredAuthentications=password,keyboard-interactive",
        ),
    )
    refused["a password"] = password
    hops = {
        f"{first}, port 443": workstation.run(
            workstation.own, options=("-W", f"{way.hosts[first]}:443")
        ),
        f"{ELSEWHERE}, port 22": workstation.run(
            workstation.own, options=("-W", f"{ELSEWHERE}:22")
        ),
    }

    marker = uuid.uuid4().hex
    session = [
        "sudo",
        "--non-interactive",
        "--",
        "sh",
        "-c",
        f"echo '{session_line(marker)}' | tr a-f A-F",
    ]
    sessions = {
        name: workstation.run(workstation.own, host=name, command=session, terminal=True)
        for name in sorted(way.hosts)
    }

    emergency_certificate = emergency_tried = None
    if emergency is not None:
        _, emergency_certificate = certificate_of(emergency)
        emergency_tried = workstation.run(
            workstation.identity("emergency", emergency), command=["true"]
        )

    return Access(
        administrator=way.administrator,
        certificate=own,
        bastion=workstation.run(workstation.own, command=["true"]),
        behind={
            name: workstation.run(workstation.own, host=name, command=["true"]) for name in behind
        },
        refused=refused,
        methods=methods_offered(password.said),
        hops=hops,
        marker=marker,
        sessions=sessions,
        emergency=emergency_certificate,
        emergency_tried=emergency_tried,
    )
