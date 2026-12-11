"""The establishment's directory as the source of people's accounts (ADR 17).

The identity provider asks the establishment's directory who a person is and
whether their password is right; it never writes there. What a person may do
on the platform is not the directory's to say: their entitlement profiles are
groups of the realm, given by identity managers after the governance's
validation, and no mapper turns a group of the directory into one of them.

A person of the directory is copied into the provider the first time they
sign in or an identity manager looks them up, so that their second factor and
their profiles have somewhere to live. Nobody else is copied: the provider
never imports the directory as a whole. Each time the provider looks a person
up, it asks the directory again; one the directory no longer knows is removed,
and their password, checked by the directory at every sign-in, opens nothing.

The provider reaches the directory over TLS only, on the flow `directory` of
the matrix, and checks its certificate against the root the site hands over
and its name strictly. The account it reads the directory with is the site's;
its password is read from the provider's vault, never from its database.
"""

from __future__ import annotations

import json
import re
from enum import StrEnum
from ipaddress import ip_address
from typing import Any
from urllib.parse import urlsplit

from pydantic import Field, ValidationError, field_validator

from eds.compliance.model import Model
from eds.network.topology import Topology
from eds.pki.policy import PROTOCOLS, TLS12_SUITES, TLS13_SUITES

# The variable of the site's inventory that declares the directory.
DECLARED = "eds_blueprint_directory"
# The external party, in the flow matrix, of the establishment's directory.
PARTY = "directory"

# The provider's component that reads the directory, by its name and kind.
NAME = "establishment-directory"
PROVIDER_ID = "ldap"
PROVIDER_TYPE = "org.keycloak.storage.UserStorageProvider"
MAPPER_TYPE = "org.keycloak.storage.ldap.mappers.LDAPStorageMapper"
# The bind password is read from the provider's vault under this key: the
# component holds a reference to it, never the password.
VAULT_KEY = "directory"

# How long the provider waits for the directory, in milliseconds: a directory
# that does not answer refuses a sign-in instead of holding it.
CONNECT_MS = 5_000
READ_MS = 10_000

# Mappers that copy what the directory says of a person (names, address,
# times) or whether Active Directory has closed their account. A mapper of any
# other kind could hand out a group or a role of the realm: deployment removes it.
ATTRIBUTE_MAPPERS = frozenset(
    {
        "user-attribute-ldap-mapper",
        "full-name-ldap-mapper",
        "msad-user-account-control-mapper",
        "kerberos-principal-attribute-mapper",
    }
)

# A distinguished name, loosely: `attribute=value` pairs separated by commas.
DISTINGUISHED_NAME = re.compile(r"^[A-Za-z][\w-]*=[^,]+(,\s*[A-Za-z][\w-]*=[^,]+)*$")


class Kind(StrEnum):
    """What the directory is, which says how it names people."""

    ACTIVE_DIRECTORY = "active-directory"
    OTHER = "ldap"


# Per kind: the provider's vendor, and the attributes that hold a person's
# account name, the first part of their entry's name, an identifier that never
# changes, and the classes of a person's entry.
_SCHEMA: dict[Kind, dict[str, str]] = {
    Kind.ACTIVE_DIRECTORY: {
        "vendor": "ad",
        "usernameLDAPAttribute": "sAMAccountName",
        "rdnLDAPAttribute": "cn",
        "uuidLDAPAttribute": "objectGUID",
        "userObjectClasses": "person, organizationalPerson, user",
    },
    Kind.OTHER: {
        "vendor": "other",
        "usernameLDAPAttribute": "uid",
        "rdnLDAPAttribute": "uid",
        "uuidLDAPAttribute": "entryUUID",
        "userObjectClasses": "inetOrgPerson, organizationalPerson",
    },
}


class DirectoryError(Exception):
    """The site's declaration of its directory cannot be used; `problems` says why."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("\n".join(problems))
        self.problems = problems


class Directory(Model):
    """The establishment's directory, as the site declares it."""

    kind: Kind
    # Each server, as `ldaps://name-or-address[:port]`: the provider tries them in turn.
    servers: tuple[str, ...] = Field(min_length=1)
    # Where people's entries are, searched with everything beneath.
    people: str
    # The account the provider reads the directory as: the site's, allowed to read only.
    reader: str
    # Which of those entries are people the platform may let in; every one when absent.
    only: str | None = None

    @field_validator("people", "reader")
    @classmethod
    def _is_a_name(cls, value: str) -> str:
        if not DISTINGUISHED_NAME.fullmatch(value):
            raise ValueError(f"`{value}` is not a distinguished name (attribute=value,…)")
        return value

    @field_validator("only")
    @classmethod
    def _is_a_filter(cls, value: str | None) -> str | None:
        if value is not None and not (
            value.startswith("(") and value.endswith(")") and value.count("(") == value.count(")")
        ):
            raise ValueError(f"`{value}` is not an LDAP filter in parentheses")
        return value


def _server_problems(server: str, topology: Topology) -> list[str]:
    """Why the provider could not reach a server over TLS on the declared flow; empty if it can."""
    parts = urlsplit(server)
    if parts.scheme != "ldaps" or not parts.hostname:
        return [f"`{server}` is not reached over TLS: write it `ldaps://name-or-address[:port]`"]
    if parts.path not in {"", "/"} or parts.query or parts.fragment or parts.username:
        return [f"`{server}` names more than a server and its port"]
    try:
        port = parts.port or 636
    except ValueError:
        return [f"`{server}` has no valid port"]
    party = topology.externals.get(PARTY)
    if party is None:  # the topology refuses a site without it; said again here
        return [f"external `{PARTY}` is not declared in `eds_blueprint_externals`"]
    problems = []
    if port != party.port:
        problems.append(
            f"`{server}` listens on {port}, and the flow `{PARTY}` goes to port {party.port}"
        )
    try:
        address = ip_address(parts.hostname)
    except ValueError:
        return problems  # a name: the site's resolvers say where it is
    if not any(address in network for network in party.networks):
        problems.append(f"`{server}` is outside the networks declared for `{PARTY}`")
    return problems


def read_directory(declared: object, topology: Topology) -> Directory:
    """The declared directory, checked: what it is, its servers on the declared flow, its names."""
    if not isinstance(declared, dict):
        raise DirectoryError(
            [
                f"`{DECLARED}` must describe the establishment's directory: its kind, its servers, "
                "where people's entries are and the account the platform reads it as"
            ]
        )
    try:
        directory = Directory.model_validate(declared)
    except ValidationError as error:
        raise DirectoryError(
            [
                f"`{DECLARED}`: {'.'.join(str(part) for part in item['loc']) or 'entry'}: "
                f"{item['msg']}"
                for item in error.errors()
            ]
        ) from error
    problems = [
        problem for server in directory.servers for problem in _server_problems(server, topology)
    ]
    if problems:
        raise DirectoryError(problems)
    return directory


def vault_file(realm: str, key: str = VAULT_KEY) -> str:
    """The file the provider's vault reads a secret from: `realm_key`, underscores doubled."""
    return f"{realm.replace('_', '__')}_{key.replace('_', '__')}"


def component(directory: Directory) -> dict[str, Any]:
    """The provider's representation of the component that reads the directory.

    Every value the provider keeps is a list of strings, as its API takes them.
    """
    settings: dict[str, str] = {
        **_SCHEMA[directory.kind],
        "enabled": "true",
        "priority": "0",
        "connectionUrl": " ".join(directory.servers),
        "usersDn": directory.people,
        "searchScope": "2",
        "customUserSearchFilter": directory.only or "",
        "authType": "simple",
        "bindDn": directory.reader,
        "bindCredential": "${vault." + VAULT_KEY + "}",
        "startTls": "false",
        "useTruststoreSpi": "always",
        "connectionTimeout": str(CONNECT_MS),
        "readTimeout": str(READ_MS),
        "connectionPooling": "true",
        "pagination": "true",
        # The provider never writes in the directory, nor checks there a password it was given.
        "editMode": "READ_ONLY",
        "syncRegistrations": "false",
        "validatePasswordPolicy": "false",
        "usePasswordModifyExtendedOp": "false",
        "trustEmail": "false",
        # People are copied one by one, as they come; never the whole directory.
        "importEnabled": "true",
        "fullSyncPeriod": "-1",
        "changedSyncPeriod": "-1",
        # The provider asks the directory each time it looks a person up, and
        # removes the copy of one the directory no longer knows.
        "cachePolicy": "NO_CACHE",
        "removeInvalidUsersEnabled": "true",
        "allowKerberosAuthentication": "false",
        "useKerberosForPasswordAuthentication": "false",
    }
    return {
        "name": NAME,
        "providerId": PROVIDER_ID,
        "providerType": PROVIDER_TYPE,
        "config": {name: [value] for name, value in settings.items()},
    }


def component_drift(wanted: dict[str, Any], held: dict[str, Any]) -> list[str]:
    """The settings of the held component that differ from the definition; empty if none.

    The bind password is compared as the reference the definition holds: the
    provider shows a component's secret as a mask, which is not a difference.
    """
    held_settings = held.get("config") or {}
    drift = [
        name
        for name, value in wanted["config"].items()
        if held_settings.get(name, [""]) != value
        and not (name == "bindCredential" and held_settings.get(name) == ["**********"])
    ]
    return [key for key in ("providerId", "providerType") if held.get(key) != wanted[key]] + drift


def client_suites() -> list[str]:
    """What the provider's Java machine offers a server it connects to: the policy's suites."""
    return sorted(TLS13_SUITES) + sorted(TLS12_SUITES)


def declared_directory(inventory: dict[str, Any], topology: Topology) -> Directory:
    """The directory the site's inventory declares, the same for every host, checked."""
    hostvars: dict[str, dict[str, Any]] = inventory.get("_meta", {}).get("hostvars", {})
    declared = [hostvars.get(host.name, {}).get(DECLARED) for host in topology.hosts]
    if any(value != declared[0] for value in declared):
        raise DirectoryError([f"every host must see the same `{DECLARED}`"])
    return read_directory(declared[0] if declared else None, topology)


def drift(inventory: dict[str, Any], topology: Topology, held: object) -> list[str]:
    """What the component the provider holds says otherwise than the site's declaration."""
    wanted = component(declared_directory(inventory, topology))
    return component_drift(wanted, held if isinstance(held, dict) else {})


def describe(inventory: dict[str, Any], topology: Topology, realm: str) -> dict[str, Any]:
    """What deployment needs to read the declared directory, and only it."""
    return {
        "component": component(declared_directory(inventory, topology)),
        "mapper_type": MAPPER_TYPE,
        "attribute_mappers": sorted(ATTRIBUTE_MAPPERS),
        "vault_key": VAULT_KEY,
        "vault_file": vault_file(realm),
        "protocols": sorted(PROTOCOLS, reverse=True),
        "suites": client_suites(),
    }


def render_directory(inventory: dict[str, Any], topology: Topology, realm: str) -> str:
    return json.dumps(describe(inventory, topology, realm), indent=2, sort_keys=True) + "\n"
