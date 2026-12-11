"""Deployment proofs of people signing in with the establishment's directory (ADR 17)."""

from __future__ import annotations

from typing import Any

import pytest

from eds.identity import policy
from eds.identity.directory import ATTRIBUTE_MAPPERS, NAME
from tests.deployment.directory import (
    ALONE,
    CLOSED,
    ENROLLED,
    FIRST,
    OUTSIDE,
    REMOVED,
    WITH_CODE,
    Tried,
)
from tests.deployment.observing import Site

# Filesystems that live in memory: what is written there is gone when the host stops.
IN_MEMORY = {"tmpfs", "ramfs"}
SESSION = Tried("nothing", opened=True)
# How the realm must read the directory: never write there, check a person at each look-up.
READ = {
    "editMode": ["READ_ONLY"],
    "importEnabled": ["true"],
    "cachePolicy": ["NO_CACHE"],
    "removeInvalidUsersEnabled": ["true"],
    "syncRegistrations": ["false"],
    "startTls": ["false"],
    "useTruststoreSpi": ["always"],
}


def _none(problems: list[str]) -> None:
    """Every problem found on the site is reported, not only the first one."""
    if problems:
        pytest.fail("\n".join(problems), pytrace=False)


def _identity(site: Site) -> dict[str, dict[str, Any]]:
    return {
        host.name: seen
        for host in site.topology.hosts
        if (seen := site.observations[host.name].identity) is not None
    }


def _tried(site: Site, what: str) -> Tried | None:
    return site.directory.tries.get(what)


def test_a_person_of_the_directory_signs_in_only_with_a_second_factor(site: Site) -> None:
    """The directory checks the password; the second factor is the platform's.

    A made-up person of the directory signs in for the first time with the
    password the directory holds: the provider opens nothing and asks them to
    add an authenticator, then opens a session. The next time, the password
    alone opens nothing: the provider asks for a code.
    """
    expected = {
        FIRST: Tried("enrolment", opened=False),
        ENROLLED: SESSION,
        ALONE: Tried("code", opened=False),
        WITH_CODE: SESSION,
    }
    _none(
        [
            f"{what}: the provider answered {_tried(site, what)}, not {wanted}"
            for what, wanted in expected.items()
            if _tried(site, what) != wanted
        ]
    )


def test_only_people_the_directory_lets_in_may_sign_in(site: Site) -> None:
    """Whom the directory's filter leaves out, or who left the directory, is refused.

    A person of the directory outside its filter gives their right password,
    and so does a person removed from the directory after signing in: the
    provider opens no session for either, even when asked again. That the
    same door opens for a person the directory lets in is shown above.
    """
    problems = []
    if _tried(site, WITH_CODE) != SESSION:
        problems.append(
            "no person of the directory could sign in: the refusals below prove nothing"
        )
    for what in (OUTSIDE, REMOVED):
        tried = _tried(site, what)
        if tried is None or tried.opened or tried.asked != "password":
            problems.append(f"{what}: the provider answered {tried}, not a refusal")
    _none(problems)


def test_mistaken_passwords_reach_the_directory_a_bounded_number_of_times(site: Site) -> None:
    """The provider closes the account before the directory is asked too often.

    A person of the directory gives wrong passwords, more than close an
    account: the directory's log shows it was asked to check at most as many
    as close one, so that the platform cannot be used to try passwords
    against the establishment's accounts, nor to close them there. The right
    password then opens nothing. Whom the filter leaves out is never checked.
    """
    trial = site.directory
    checked = trial.checked
    problems = []
    if checked.get("directory", 0) < 1:
        problems.append(
            "the directory's log shows no check of a password, even for the person who signed "
            "in: what it shows of the others proves nothing"
        )
    if not 1 <= checked.get("mistaken", 0) <= policy.FAILURES_BEFORE_CLOSING:
        problems.append(
            f"{trial.failures} wrong passwords made the directory check "
            f"{checked.get('mistaken', 0)}, not between 1 and {policy.FAILURES_BEFORE_CLOSING}"
        )
    if checked.get("outside", 0) != 0:
        problems.append("the directory checked the password of a person its filter leaves out")
    closed = _tried(site, CLOSED)
    # Refused at the password: a code asked for would mean the password was taken.
    if closed is None or closed.opened or closed.asked != "password":
        problems.append(f"the right password after the wrong ones: {closed}, not a refusal")
    _none(problems)


def test_a_person_of_the_directory_gets_no_administrators_certificate(site: Site) -> None:
    """Signed in, a person of the directory still cannot have an SSH key signed."""
    certificate = site.directory.certificate
    if certificate is None:
        pytest.fail("no person of the directory signed in: nothing was asked of the authority")
    assert certificate != 201, "the authority signed an SSH key for a person of the directory"


def test_the_realm_reads_the_directory_as_declared_and_hands_out_no_profile(site: Site) -> None:
    """One source of people, read-only, whose copies hold names and never a group or role.

    The realm reads people from the establishment's directory and nowhere else;
    it never writes there, and checks a person there at each look-up. What it
    copies from an entry are attributes: what a person may do is given on the
    platform, never by the directory. The password it reads the directory with
    is held in its database as a reference to its vault, not as the password.
    """
    problems = []
    for host, identity in _identity(site).items():
        sources = identity.get("sources")
        if sources is None:
            problems.append(f"{host}: the provider's sources of people could not be read")
            continue
        if [source["name"] for source in sources] != [NAME]:
            problems.append(f"{host}: the realm reads people from {sources}, not from `{NAME}`")
            continue
        source = sources[0]
        settings = source["settings"]
        problems += [
            f"{host}: `{name}` is {settings.get(name)}, not {wanted}"
            for name, wanted in READ.items()
            if settings.get(name) != wanted
        ]
        if not settings.get("connectionUrl", [""])[0].startswith("ldaps://"):
            problems.append(f"{host}: the directory is not reached over TLS")
        if not source["copiers"]:
            problems.append(f"{host}: the realm copies nothing from the directory: no name")
        problems += [
            f"{host}: the realm copies `{copier}` from the directory"
            for copier in source["copiers"]
            if copier not in ATTRIBUTE_MAPPERS
        ]
        if identity.get("credentials") != [True]:
            problems.append(
                f"{host}: the realm's database holds {identity.get('credentials')} for the "
                "reader's password, not one reference to the vault"
            )
    _none(problems)


def test_the_directory_password_is_kept_in_memory_only(site: Site) -> None:
    """The password the provider reads the directory with is on no disk of its host.

    The secrets store keeps it; the provider is handed it in a file in memory
    that its account alone reads, and no file on the host's disks holds it.
    """
    problems = []
    for host, identity in _identity(site).items():
        vault = identity["vault"]
        held = vault["held"]
        if (vault["folder"] or {}).get("open_to_others") is not False:
            problems.append(f"{host}: the provider's vault is open to other accounts, or missing")
        if len(held) != 1:
            problems.append(
                f"{host}: the provider's vault holds {len(held)} files, not the directory's "
                "password alone: is the secrets store open (`unlock.yml`)?"
            )
        for kept in held:
            if kept["filesystem"] not in IN_MEMORY:
                problems.append(f"{host}: `{kept['path']}` is on `{kept['filesystem']}`")
            if kept["on_disk"] is None:
                problems.append(
                    f"{host}: the directory's password could not be looked for on disk: it is "
                    "too short, or the search does not find a file planted for it"
                )
            elif kept["on_disk"]:
                problems.append(
                    f"{host}: the directory's password is written on disk, in "
                    + ", ".join(kept["on_disk"])
                )
            if kept.get("open_to_others") is not False or kept.get("owner") != "keycloak":
                problems.append(f"{host}: `{kept['path']}` is not the provider's alone")
    _none(problems)
