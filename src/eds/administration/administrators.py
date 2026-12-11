"""Who administers the platform's servers, and what lets them in.

An administrator is a person the site declares in its inventory, under the
name they sign in with at the identity provider. Each of them has an account
of that name on every server, and nobody else has one there.

Nobody holds a key that opens a server by itself. A person signs in at the
identity provider, with a password and a second factor; the platform's
authority then signs a short-lived SSH certificate for a key the person
holds, if and only if the provider says that person holds the
`administrator` profile. The certificate names that person and nobody else,
is accepted only from the administrators' workstations and from the bastion,
and opens a terminal and a hop through the bastion: nothing more.
"""

from __future__ import annotations

import json
import re
from typing import Any

from pydantic import Field, ValidationError

from eds.compliance.model import Model
from eds.network.matrix import Zone
from eds.network.topology import Topology, resolve

# The variable of the site's inventory that declares the administrators.
DECLARED = "eds_blueprint_administrators"
# The variable that may shorten how long an administrator's certificate lives.
HOURS = "eds_blueprint_administration_hours"
# The external party, in the flow matrix, of the administrators' workstations.
WORKSTATIONS = "admin-workstations"

# On every server: the group of the declared administrators' accounts.
GROUP = "eds-blueprint-administrators"
# At the identity provider: the entitlement profile that makes an administrator.
PROFILE = "administrator"
# At the authority: what signs administrators' certificates, and the provider's client it trusts.
PROVISIONER = "administrators"
CLIENT = "eds-blueprint-ssh"

# A certificate lasts a working day at most and, unless the site says less, eight hours.
DEFAULT_HOURS = 8
LONGEST_HOURS = 12
# The authority refuses to sign a certificate shorter than this.
SHORTEST_MINUTES = 5

# An account's name on the servers: what Debian's `adduser` accepts, kept to lower case.
ACCOUNT_NAME = re.compile(r"[a-z][a-z0-9-]{0,30}[a-z0-9]")
# Names of the system's own accounts and of the platform's services: never a person's.
RESERVED = frozenset(
    {
        "root",
        "daemon",
        "bin",
        "sys",
        "sync",
        "games",
        "man",
        "lp",
        "mail",
        "news",
        "uucp",
        "proxy",
        "www-data",
        "backup",
        "list",
        "irc",
        "nobody",
        "messagebus",
        "sshd",
        "polkitd",
        "postgres",
        "keycloak",
        "openbao",
        "step-ca",
        "eds-blueprint-sessions",
    }
)
# What a certificate lets its holder do, by the names OpenSSH gives those permissions.
PERMISSIONS = ("permit-port-forwarding", "permit-pty")


class AdministrationError(Exception):
    """The site's declaration of its administrators cannot be used; `problems` says why."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("\n".join(problems))
        self.problems = problems


class Administrator(Model):
    """A person who administers the servers, as the identity provider knows them."""

    name: str
    given_name: str = Field(min_length=1)
    family_name: str = Field(min_length=1)
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+$")


def read_administrators(declared: object) -> tuple[Administrator, ...]:
    """The declared administrators, checked: a name each, unique, and never a system's."""
    if not isinstance(declared, list) or not declared:
        raise AdministrationError(
            [f"`{DECLARED}` must list at least one administrator: nobody could get in otherwise"]
        )
    problems = []
    found: list[Administrator] = []
    for position, entry in enumerate(declared, start=1):
        try:
            administrator = Administrator.model_validate(entry)
        except ValidationError as error:
            for item in error.errors():
                where = ".".join(str(part) for part in item["loc"]) or "entry"
                problems.append(f"administrator {position}: {where}: {item['msg']}")
            continue
        name = administrator.name
        if not ACCOUNT_NAME.fullmatch(name):
            problems.append(
                f"administrator {position}: `{name}` is not an account name: two to 32 "
                "characters, lower-case letters, digits and hyphens, starting with a letter"
            )
        elif name in RESERVED:
            problems.append(f"administrator {position}: `{name}` belongs to the system")
        elif name in {other.name for other in found}:
            problems.append(f"administrator {position}: `{name}` is declared twice")
        found.append(administrator)
    if problems:
        raise AdministrationError(problems)
    return tuple(found)


def certificate_hours(value: object) -> int:
    """How long an administrator's certificate lives: a whole number of hours, up to twelve."""
    if value is None:
        return DEFAULT_HOURS
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= LONGEST_HOURS:
        raise AdministrationError(
            [f"`{HOURS}` must be a whole number of hours from 1 to {LONGEST_HOURS}, not {value!r}"]
        )
    return value


def _networks(party: str, topology: Topology) -> list[str]:
    return sorted({str(network) for network in resolve(party, topology).values()})


def sources(topology: Topology) -> tuple[str, ...]:
    """Where a certificate may be shown from: the administrators' workstations and the bastion."""
    return tuple(sorted({*_networks(WORKSTATIONS, topology), *_networks(Zone.ADMIN, topology)}))


def certificate_template(allowed_from: tuple[str, ...]) -> str:
    """The template the authority signs administrators' certificates with.

    It is the authority's (Go `text/template`), filled from the token the
    identity provider gave the person: the name they signed in with becomes
    both the certificate's identifier and its only principal. Whatever the
    request asked for is ignored.
    """
    if not allowed_from:
        raise AdministrationError(["a certificate must be shown from somewhere"])
    username = "{{ toJson .Token.preferred_username }}"
    return (
        json.dumps(
            {
                "type": "@type@",
                "keyId": "@username@",
                "principals": ["@username@"],
                "extensions": dict.fromkeys(PERMISSIONS, ""),
                "criticalOptions": {"source-address": ",".join(allowed_from)},
            },
            sort_keys=True,
        )
        .replace('"@type@"', "{{ toJson .Type }}")
        .replace('"@username@"', username)
    )


def _the_same_everywhere(hostvars: dict[str, dict[str, Any]], variable: str) -> object:
    values = [variables.get(variable) for variables in hostvars.values()]
    if any(value != values[0] for value in values):
        raise AdministrationError([f"every host must see the same `{variable}`"])
    return values[0] if values else None


def administration(inventory: dict[str, Any], topology: Topology) -> dict[str, Any]:
    """What deployment needs to let the declared administrators in, and no one else."""
    hostvars: dict[str, dict[str, Any]] = inventory.get("_meta", {}).get("hostvars", {})
    platform = {host.name: hostvars.get(host.name, {}) for host in topology.hosts}
    administrators = read_administrators(_the_same_everywhere(platform, DECLARED))
    hours = certificate_hours(_the_same_everywhere(platform, HOURS))
    allowed_from = sources(topology)
    return {
        "administrators": [administrator.model_dump() for administrator in administrators],
        "group": GROUP,
        "profile": PROFILE,
        "provisioner": PROVISIONER,
        "client": CLIENT,
        "lifetime": f"{hours}h",
        "shortest": f"{SHORTEST_MINUTES}m",
        "sources": list(allowed_from),
        # The bastion lets in who comes from a workstation; the servers, who comes through it.
        "workstations": _networks(WORKSTATIONS, topology),
        "bastions": _networks(Zone.ADMIN, topology),
        "template": certificate_template(allowed_from),
    }


def render_administration(inventory: dict[str, Any], topology: Topology) -> str:
    return json.dumps(administration(inventory, topology), indent=2, sort_keys=True) + "\n"
