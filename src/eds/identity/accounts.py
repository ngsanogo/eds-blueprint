"""How people's accounts are made and what they may hold.

An account is created by someone who holds the identity-manager profile, with
a temporary password that must be changed before a session opens. No account
belongs to a group that opens identities and to one that opens pseudonymised
(or aggregated) patient data: someone who needs both holds two accounts
([ADR 12](../../../docs/adr/0012-identity-provider.md)).

The list of commonly used passwords the provider refuses, and which profiles
have their passwords renewed on a schedule, live here with those rules.
"""

from __future__ import annotations

import os
import secrets
import string
from functools import cache
from importlib import resources
from pathlib import Path

from eds.entitlements.profiles import DataLevel, Profile, Profiles, platform_profiles
from eds.identity import policy

# The group of the realm that creates and closes people's accounts.
IDENTITY_MANAGER = "identity-manager"
# What Keycloak asks of a person who still holds a temporary password.
UPDATE_PASSWORD = "UPDATE_PASSWORD"  # noqa: S105 - Keycloak's required-action id
# Realm-management roles an identity manager needs to create accounts and give them a profile.
# `manage-users` already covers assigning group membership (there is no separate
# client role for that in Keycloak 26).
MANAGER_ROLES = frozenset(
    {
        "manage-users",
        "view-users",
        "query-users",
        "query-groups",
        "view-realm",
    }
)


class AccountConflictError(ValueError):
    """An account would open identities and pseudonymised data together."""


def opens_identities(profile: Profile) -> bool:
    return DataLevel.IDENTIFYING in profile.data


def opens_research_data(profile: Profile) -> bool:
    """Pseudonymised or aggregated patient data: what research teams work on."""
    return bool(profile.data & {DataLevel.PSEUDONYMISED, DataLevel.AGGREGATED})


def identifying_groups(profiles: Profiles) -> frozenset[str]:
    return frozenset(profile.id for profile in profiles.profiles if opens_identities(profile))


def research_groups(profiles: Profiles) -> frozenset[str]:
    return frozenset(profile.id for profile in profiles.profiles if opens_research_data(profile))


def privileged_groups(profiles: Profiles) -> frozenset[str]:
    """Profiles whose passwords are renewed on a schedule (administration accounts)."""
    return frozenset(
        profile.id
        for profile in profiles.profiles
        if profile.id == "administrator" or profile.id == IDENTITY_MANAGER
    )


def groups_conflict(held: frozenset[str], profiles: Profiles | None = None) -> bool:
    """Whether the groups open identities and research data together."""
    known = profiles or platform_profiles()
    return bool(held & identifying_groups(known) and held & research_groups(known))


def assert_exclusive(held: frozenset[str], profiles: Profiles | None = None) -> frozenset[str]:
    """Refuse a set of groups that would open identities with research data."""
    known = profiles or platform_profiles()
    if groups_conflict(held, known):
        raise AccountConflictError(
            "an account never holds a profile that opens identities with one that opens "
            "pseudonymised or aggregated data; someone who needs both holds two accounts"
        )
    return held


def temporary_password_actions() -> tuple[str, ...]:
    """Required actions of an account that still holds its first, temporary password."""
    return (UPDATE_PASSWORD,)


# A temporary password is read out or copied once: longer than the rule, of
# letters and digits that cannot be mistaken for one another.
TEMPORARY_PASSWORD_LENGTH = 20
_UNAMBIGUOUS = {
    "upper": "".join(c for c in string.ascii_uppercase if c not in "IO"),
    "lower": "".join(c for c in string.ascii_lowercase if c not in "l"),
    "digit": "".join(c for c in string.digits if c not in "01"),
}


def temporary_password() -> str:
    """A first password the provider's policy accepts, to be changed at the first sign-in."""
    while True:
        drawn = [secrets.choice(alphabet) for alphabet in _UNAMBIGUOUS.values()]
        everything = "".join(_UNAMBIGUOUS.values())
        drawn += [secrets.choice(everything) for _ in range(TEMPORARY_PASSWORD_LENGTH - 3)]
        secrets.SystemRandom().shuffle(drawn)
        password = "".join(drawn)
        if password.lower() not in common_passwords():
            return password


def hand_over(path: Path, password: str) -> None:
    """Writes a password to be handed over in a file only its owner reads, never on a screen.

    It is written beside its place first, then put there: a password half
    written is never read, and one written before is replaced whole.
    """
    pending = path.with_name(f".{path.name}.{os.getpid()}")
    descriptor = os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as written:
            written.write(f"{password}\n")
        pending.replace(path)
    except BaseException:
        pending.unlink(missing_ok=True)
        raise


@cache
def common_passwords() -> frozenset[str]:
    """Passwords the provider refuses for being commonly used, as the product ships them.

    Authored here: not taken from a third-party list. A site may extend the file
    the provider reads; the product's own entries stay the baseline every release
    proves against.
    """
    source = resources.files("eds.identity").joinpath(policy.COMMON_PASSWORDS_FILE)
    return frozenset(
        line.strip()
        for line in source.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    )


def needs_password_renewal(
    *,
    groups: frozenset[str],
    password_age_days: int | None,
    profiles: Profiles | None = None,
) -> bool:
    """Whether a person's password must be changed: privileged, and older than the schedule."""
    if password_age_days is None:
        return False
    return (
        bool(groups & privileged_groups(profiles or platform_profiles()))
        and password_age_days >= policy.ADMINISTRATOR_PASSWORD_DAYS
    )
