"""Deployment proofs of how the platform's keys and passwords are kept (SEC-LOG-2)."""

from __future__ import annotations

from typing import Any

import pytest

from tests.deployment.observing import Site

RUNNING = {"enabled": "enabled", "active": "active"}
# Filesystems that live in memory: what is written there is gone when the host stops.
IN_MEMORY = {"tmpfs", "ramfs"}
# The fewest shares that may open the store: no one opens it alone.
FEWEST_SHARES = 2


def _none(problems: list[str]) -> None:
    """Every problem found on the site is reported, not only the first one."""
    if problems:
        pytest.fail("\n".join(problems), pytrace=False)


def _stores(site: Site) -> dict[str, dict[str, Any]]:
    """How each secrets store of the site stands, by host."""
    return {
        host.name: seen
        for host in site.topology.hosts
        if (seen := site.observations[host.name].secrets) is not None
    }


def _runs(service: dict[str, Any]) -> bool:
    return {name: service.get(name) for name in RUNNING} == RUNNING


def test_the_secrets_store_opens_only_with_the_administrators_shares(site: Site) -> None:
    """The store is sealed by a key split between people, and only its own host reaches it.

    It says so itself: its key was split into shares, several of which open
    it, and nothing else does. It listens on no network address; its socket
    and what it keeps on disk are closed to every account but its own.
    """
    problems = []
    stores = _stores(site)
    if len(stores) != 1:
        problems.append(f"the site has {len(stores)} secrets stores, not one")
    for host, store in stores.items():
        if not _runs(store["service"]):
            problems.append(f"{host}: the secrets store is not running, or not at boot")
        status = store["status"]
        if status is None:
            problems.append(f"{host}: the secrets store does not answer on its socket")
        elif not status["initialized"]:
            problems.append(f"{host}: the secrets store was never created: it holds nothing")
        else:
            if status["type"] != "shamir":
                problems.append(
                    f"{host}: the secrets store is opened by `{status['type']}`, "
                    "not by shares that people hold"
                )
            if status["t"] < FEWEST_SHARES:
                problems.append(f"{host}: {status['t']} share alone opens the secrets store")
            if status["sealed"]:
                problems.append(
                    f"{host}: the secrets store is sealed: the administrators have not "
                    "opened it since it started (`unlock.yml`)"
                )
        if store["network"] is None:
            problems.append(f"{host}: what the secrets store listens on could not be told")
        elif store["network"]:
            problems.append(
                f"{host}: the secrets store listens on the network ({', '.join(store['network'])})"
            )
        for kept, what in (("socket", "its socket"), ("state", "what it keeps on disk")):
            if store[kept] is None:
                problems.append(f"{host}: the secrets store lacks {what}")
            elif store[kept]["open_to_others"]:
                problems.append(f"{host}: the secrets store leaves {what} open to other accounts")
    _none(problems)


def test_the_password_of_the_authority_key_is_kept_in_memory_only(site: Site) -> None:
    """No disk of the authority's host holds the password that opens its key.

    The key is sealed by a password; the running authority reads it from a
    file kept in memory, which it alone can read, and no file on the host's
    disks contains it: the secrets store, sealed, is where it is kept.
    """
    problems = []
    authorities = {
        host.name: seen
        for host in site.topology.hosts
        if (seen := site.observations[host.name].authority) is not None
    }
    if len(authorities) != 1:
        problems.append(f"the site has {len(authorities)} issuing authorities, not one")
    for host, authority in authorities.items():
        if authority["key_sealed"] is not True:
            problems.append(f"{host}: the issuing authority's key is not sealed by a password")
        password = authority["password"]
        if password is None:
            problems.append(
                f"{host}: the authority was not given the password of its key: "
                "the secrets store is to be opened (`unlock.yml`)"
            )
            continue
        if authority["reads_password"] != password["path"]:
            problems.append(
                f"{host}: the running authority reads its password from "
                f"`{authority['reads_password']}`, not from `{password['path']}`"
            )
        if password["filesystem"] not in IN_MEMORY:
            problems.append(
                f"{host}: the password of the authority's key is kept on "
                f"`{password['filesystem']}`, not in memory"
            )
        if password["on_disk"] is None:
            problems.append(
                f"{host}: the password of the authority's key could not be looked for on disk: "
                "it is too short, or the search does not find a file planted for it"
            )
        elif password["on_disk"]:
            problems.append(
                f"{host}: the password of the authority's key is written on disk, in "
                + ", ".join(password["on_disk"])
            )
        if password["open_to_others"]:
            problems.append(f"{host}: other accounts can read the password of the authority's key")
    _none(problems)


def test_requests_to_the_secrets_store_are_traced(site: Site) -> None:
    """A request the store refused as the proofs began is in the collector's trace store.

    The store records every request, granted or refused, in its host's
    journal, which goes to the collector like any other trace. The proof asks
    for a secret without saying who asks, and looks for that request under the
    address of the store's host.
    """
    problems = []
    refusals = {
        host.name: seen["store"]["refusals"]
        for host in site.topology.hosts
        if (seen := site.observations[host.name].traces)
        and seen["store"] is not None
        and "refusals" in seen["store"]
    }
    if not refusals:
        problems.append("no trace store was found to look into")
    by_name = {host.name: host for host in site.topology.hosts}
    for collector, found in refusals.items():
        problems += [
            f"{collector}: the request the secrets store of {host} refused is not in the "
            f"trace store under {by_name[host].address}"
            for host in _stores(site)
            if str(by_name[host].address) not in found
        ]
    if not _stores(site):
        problems.append("the site has no secrets store")
    _none(problems)
