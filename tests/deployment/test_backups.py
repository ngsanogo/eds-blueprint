"""Deployment proofs of the platform's backups (SEC-LOG-3, 7.3)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from eds.backup.save import ENCRYPTION, HASH, KEY_DERIVATION, month_before, month_of
from eds.database import DATABASES
from tests.deployment.observing import Site

RUNNING = {"enabled": "enabled", "active": "active"}
# What the deployment gives a host to reach its backups: root's alone.
KEYS = ("key", "password", "known_hosts", "settings")
# What people sign in with, who is behind each pseudonym, and the warehouse.
KEPT_DATABASES = frozenset({"keycloak", *DATABASES})
# How every repository is made (ADR 16).
MADE = (ENCRYPTION, HASH, KEY_DERIVATION)


def _none(problems: list[str]) -> None:
    """Every problem found on the site is reported, not only the first one."""
    if problems:
        pytest.fail("\n".join(problems), pytrace=False)


def _saving(site: Site) -> dict[str, dict[str, Any]]:
    """How each host that saves its state does it, by host."""
    return {
        host.name: seen
        for host in site.topology.hosts
        if (seen := site.observations[host.name].backups) is not None
    }


def _recent_months() -> set[str]:
    """The months whose repositories a storage may hold: this one and the one before."""
    month = month_of(datetime.now(UTC))
    return {month, month_before(month)}


def test_backups_are_encrypted_on_the_host_before_they_leave_it(site: Site) -> None:
    """Each host that holds state saves it every night, encrypted, and the storage cannot read it.

    The repository says how it is made: AES-256 in GCM with keys derived by
    HMAC-SHA-256, contents named by HMAC-SHA-256, and its key sealed by a
    password through PBKDF2. A line the trace store shows in the clear, saved
    by one more run, is in none of the files that run sent to the storage,
    and is shown again once that backup is restored: the search could find it.
    """
    problems = []
    saving = _saving(site)
    if not saving:
        problems.append("no host of the site saves its state")
    for host, backups in saving.items():
        timer = {name: backups["timer"].get(name) for name in RUNNING}
        if timer != RUNNING:
            problems.append(f"{host}: the nightly backup is not set to run ({timer})")
        if not backups["ran"] or backups["run"]["result"] != "success":
            problems.append(
                f"{host}: a backup run failed ({backups['run']['result']}): {backups['said']}"
            )
        described = backups["described"]
        if "error" in described:
            problems.append(f"{host}: its repository cannot be described: {described['error']}")
            continue
        made = (described["encryption"], described["hash"], described["key_derivation"])
        if made != MADE:
            problems.append(f"{host}: the repository is made with {made}, not {MADE}")
        for source, taken in described["snapshots"].items():
            if not taken:
                problems.append(f"{host}: {source} is in no backup of {described['month']}")
        for name in KEYS:
            held = backups["files"][name]
            if held is None:
                problems.append(f"{host}: the backups' {name} is missing")
            elif held["owner"] != "root" or held["open_to_others"]:
                problems.append(f"{host}: the backups' {name} is not root's alone ({held})")
        if "clear_at_the_source" not in backups:
            continue
        stored = backups["stored"]
        if not backups["clear_at_the_source"]:
            problems.append(
                f"{host}: the line looked for is not in the trace store: nothing proven"
            )
        elif "error" in stored:
            problems.append(f"{host}: what reached the storage cannot be read: {stored['error']}")
        elif not stored["blobs"]:
            problems.append(f"{host}: the run sent nothing to the storage: nothing proven")
        elif stored["found"]:
            problems.append(
                f"{host}: a line of the trace store is readable in what reached the storage"
            )
        elif not backups["clear_once_restored"]:
            problems.append(
                f"{host}: the line is not in the backup once restored either: "
                f"the search proves nothing ({backups['restored']})"
            )
    _none(problems)


def test_a_restore_rehearsed_apart_finds_what_is_live(site: Site) -> None:
    """What a host saved restores apart from it, and holds what the host holds.

    Every source restores from this month's repository, or the month
    before's, and holds what is live: the same files, or files that only grew
    since. The secrets store restored opens with the administrators' shares
    and holds the same secrets. Every database of the platform restored
    counts as many rows as the live one: the identity provider's people, the
    table of correspondence, the warehouse.
    """
    problems = []
    months = _recent_months()
    loaded = set()
    for host, backups in _saving(site).items():
        rehearsal = site.observations[host].rehearsal
        if rehearsal is None:
            problems.append(f"{host}: no restore was rehearsed")
            continue
        restored = {done["source"]: done for done in rehearsal["sources"]}
        saved = set(backups["described"].get("snapshots", {}))
        if set(restored) != saved:
            problems.append(f"{host}: restored {sorted(restored)}, saved {sorted(saved)}")
        for source, done in restored.items():
            if done["month"] not in months:
                problems.append(f"{host}: {source} restored from {done['month']}")
            if not done["same"] + done["grown"]:
                problems.append(f"{host}: {source} restored empty")
            if done["gone"]:
                problems.append(f"{host}: {source} restored files no longer live: {done['gone']}")
            if done["changed"] and source not in rehearsal["written_while_saved"]:
                problems.append(f"{host}: {source} restored different: {done['changed']}")
        store = rehearsal["store"]
        if store:
            if not (store["opened"] and store["listed_alike"] and store["same"]):
                problems.append(f"{host}: the secrets store restored differs from the live one")
            if not int(store["secrets"]):
                problems.append(f"{host}: the secrets store restored holds nothing: nothing proven")
        database = rehearsal["database"]
        if database:
            loaded.add(database["name"])
            if not int(database["live"]):
                problems.append(f"{host}: `{database['name']}` holds nothing: nothing proven")
            if int(database["restored"]) != int(database["live"]):
                problems.append(
                    f"{host}: `{database['name']}` restored counts {database['restored']} rows, "
                    f"the live one {database['live']}"
                )
    rehearsed = [
        rehearsal
        for host in _saving(site)
        if (rehearsal := site.observations[host].rehearsal) is not None
    ]
    if not any(rehearsal["store"] for rehearsal in rehearsed):
        problems.append("no secrets store was restored and opened")
    problems += [
        f"the database `{name}` was not restored" for name in sorted(KEPT_DATABASES - loaded)
    ]
    _none(problems)


def test_the_storage_keeps_no_backup_older_than_the_month_before(site: Site) -> None:
    """A host's repositories on the storage are this month's and the month before's, no older.

    A repository of a month long gone, planted on the storage with the host's
    own key before a run, is gone after it: what the platform purges leaves
    its backups within two months.
    """
    problems = []
    months = _recent_months()
    for host, backups in _saving(site).items():
        planted = backups["planted"]
        if planted is None:
            problems.append(f"{host}: an old month could not be planted on the storage")
        held = set(backups["described"].get("months", []))
        if planted in held:
            problems.append(f"{host}: the month planted, {planted}, is still on the storage")
        if held - months:
            problems.append(f"{host}: the storage holds {sorted(held - months)}")
        if month_of(datetime.now(UTC)) not in held:
            problems.append(f"{host}: the storage holds nothing of this month")
    _none(problems)
