"""The trace review (ADR 19): what it selects, in lines worded as the installed programs do."""

from __future__ import annotations

import ast
import base64
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from eds.intake.transit import ACCOUNT
from eds.pki.emergency import EMERGENCY_PREFIX
from eds.traces import review as review_module
from eds.traces.review import (
    AUTHORITY,
    CHANGE,
    CLIENT,
    CLOSING,
    DEPOSITS,
    PROVIDER,
    QUOTED,
    ROOT,
    SSH,
    STORE,
    Event,
    Line,
    Period,
    PeriodError,
    Report,
    SettingsError,
    asked_period,
    due_periods,
    main,
    previous_period,
    recognise,
    render_json,
    render_markdown,
    review,
    settings_from,
    text,
    write_report,
)

ADM, SVC, NOM = "192.0.2.10", "192.0.2.11", "192.0.2.12"
WORKSTATION, ELSEWHERE = "198.51.100.7", "203.0.113.9"
# November 2026: the 2nd is a Monday, the 7th a Saturday.
NOVEMBER = Period(date(2026, 11, 1), date(2026, 11, 30))
MADE = datetime(2026, 12, 1, 6, 0, tzinfo=UTC)


def public_key(seed: int) -> str:
    """A made-up Ed25519 public key, as OpenSSH writes one."""
    blob = b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20" + bytes([seed] * 32)
    return f"ssh-ed25519 {base64.b64encode(blob).decode()} emergency"


def fingerprint_of(key: str) -> str:
    blob = base64.b64decode(key.split()[1])
    return "SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip("=")


EMERGENCY_KEY = public_key(7)


def raw_settings(**changed: Any) -> dict[str, Any]:
    raw: dict[str, Any] = {
        "store": "/var/log/example/traces",
        "reports": "/var/log/example/reviews",
        "collector": "svc",
        "hosts": {ADM: "adm", SVC: "svc", NOM: "nom"},
        "working_hours": {
            "zone": "Europe/Paris",
            "days": ["mon", "tue", "wed", "thu", "fri"],
            "from": "07:00",
            "until": "20:00",
        },
        "failures": {"count": 5, "within_minutes": 60},
        "volumes": {"factor": 3, "least": 20},
        "late_minutes": 60,
        "emergency_authorities": [EMERGENCY_KEY],
    }
    raw.update(changed)
    return raw


SETTINGS = settings_from(raw_settings())


def paris(day: int, hour: int, minute: int = 0, second: int = 0) -> datetime:
    """A moment of November 2026, in Paris (UTC+1 that month)."""
    return datetime(2026, 11, day, hour, minute, second, tzinfo=UTC) - timedelta(hours=1)


class Store:
    """A made-up trace store, filed as the collector files it."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def put(
        self,
        sender: str,
        written: datetime,
        program: str,
        message: str,
        *,
        received: datetime | None = None,
        host: str | None = None,
        pid: str = "100",
        unit: str | None = None,
    ) -> None:
        arrived = received or written + timedelta(milliseconds=5)
        folder = self.root / sender
        folder.mkdir(parents=True, exist_ok=True)
        line = {
            "received": arrived.astimezone(UTC).isoformat(),
            "sender": sender,
            "time": written.isoformat(),
            "host": host or {ADM: "adm", SVC: "svc", NOM: "nom"}.get(sender, "elsewhere"),
            "program": program,
            "pid": pid,
            "facility": "auth",
            "severity": "info",
            "message": message,
        } | ({} if unit is None else {"uid": "0", "unit": unit})
        with (folder / f"{arrived.astimezone(UTC).date()}.log").open("a", encoding="utf-8") as file:
            file.write(json.dumps(line) + "\n")

    def raw(self, sender: str, day: date, text: str) -> None:
        folder = self.root / sender
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / f"{day}.log").open("a", encoding="utf-8") as file:
            file.write(text + "\n")

    def every_day(self, *senders: str, period: Period = NOVEMBER) -> None:
        """A line from each sender on each day: hosts that never fell silent."""
        for sender in senders:
            for day in period.days():
                moment = datetime(day.year, day.month, day.day, 12, tzinfo=UTC)
                self.put(sender, moment, "systemd", "Started session cleanup.", pid=str(day.day))


@pytest.fixture
def store(tmp_path: Path) -> Store:
    made = Store(tmp_path / "traces")
    made.every_day(ADM, SVC, NOM)
    return made


def reviewed(store: Store, period: Period = NOVEMBER) -> Report:
    return review(store.root, SETTINGS, period, MADE)


# Lines as the installed versions write them (OpenSSH 10, sudo 1.9, Keycloak
# 26.8, OpenBao 2.7, step-ca 0.30), with made-up values.


def keycloak(level: str, fields: str) -> str:
    return f"2026-11-03 10:00:00,000 {level} [org.keycloak.events] (executor-thread-1) {fields}"


def signed_in(name: str, source: str = WORKSTATION) -> str:
    return keycloak(
        "DEBUG",
        f'type="LOGIN", realmId="r-1", realmName="eds-blueprint", clientId="eds-blueprint-ssh", '
        f'userId="u-{name}", sessionId="s-1", ipAddress="{source}", auth_method="openid-connect", '
        f'username="{name}"',
    )


def wrong_password(name: str, source: str = WORKSTATION) -> str:
    return keycloak(
        "WARN",
        f'type="LOGIN_ERROR", realmId="r-1", realmName="eds-blueprint", '
        f'clientId="eds-blueprint-ssh", userId="u-{name}", ipAddress="{source}", '
        f'error="invalid_user_credentials", auth_method="openid-connect", username="{name}"',
    )


def closed(name: str, source: str = WORKSTATION) -> str:
    return keycloak(
        "DEBUG",
        f'type="USER_DISABLED_BY_TEMPORARY_LOCKOUT", realmId="r-1", realmName="eds-blueprint", '
        f'clientId="null", userId="u-{name}", ipAddress="{source}", '
        f'reason="brute_force_attack detected", num_failures="5", not_before="2026-11-03T10:15:00"',
    )


def ssh_in(
    name: str,
    source: str = WORKSTATION,
    identifier: str | None = None,
    authority: str = "SHA256:bW9ja2VkY2E",
) -> str:
    certificate = identifier or name
    return (
        f"Accepted publickey for {name} from {source} port 51234 ssh2: ED25519-CERT "
        f"SHA256:bW9ja2Vka2V5 ID {certificate} (serial 1234) CA ED25519 {authority}"
    )


def ssh_refused(name: str, source: str = ELSEWHERE, port: int = 40000) -> str:
    return f"Connection closed by authenticating user {name} {source} port {port} [preauth]"


def as_root(name: str) -> str:
    return f"{name} : PWD=/home/{name} ; USER=root ; COMMAND=/usr/bin/systemctl status rsyslog"


def test_lines_worded_as_the_installed_programs_are_recognised() -> None:
    moment = paris(3, 10)

    def seen(program: str, message: str) -> tuple[Any, ...] | None:
        event = recognise(Line(ADM, moment, moment, "adm", program, "1", message))
        if event is None:
            return None
        return (event.kind, event.door, event.ok, event.account, event.source)

    assert seen("kc.sh", signed_in("jeanne.martin")) == (
        "attempt",
        PROVIDER,
        True,
        "jeanne.martin",
        WORKSTATION,
    )
    assert seen("kc.sh", wrong_password("jeanne.martin")) == (
        "attempt",
        PROVIDER,
        False,
        "jeanne.martin",
        WORKSTATION,
    )
    assert seen("kc.sh", closed("jeanne.martin")) == (
        CLOSING,
        PROVIDER,
        False,
        "u-jeanne.martin",
        WORKSTATION,
    )
    change = keycloak(
        "DEBUG",
        'operationType="CREATE", realmId="r-0", realmName="master", clientId="c-1", '
        'userId="u-manager", ipAddress="192.0.2.11", resourceType="GROUP_MEMBERSHIP", '
        'resourcePath="users/u-2/groups/g-1", username="paul.durand"',
    )
    assert seen("kc.sh", change) == (CHANGE, PROVIDER, True, "u-manager", "192.0.2.11")
    client_refused = keycloak(
        "WARN",
        'type="CLIENT_LOGIN_ERROR", realmId="r-0", realmName="master", '
        'clientId="eds-blueprint-deployment", userId="null", ipAddress="192.0.2.11", '
        'error="invalid_client_credentials"',
    )
    assert seen("kc.sh", client_refused) == (
        "attempt",
        CLIENT,
        False,
        "eds-blueprint-deployment",
        "192.0.2.11",
    )
    assert seen("sshd-session", ssh_in("jeanne.martin")) == (
        "attempt",
        SSH,
        True,
        "jeanne.martin",
        WORKSTATION,
    )
    assert seen("sshd-session", ssh_refused("jeanne.martin")) == (
        "attempt",
        SSH,
        False,
        "jeanne.martin",
        ELSEWHERE,
    )
    invalid = f"Connection closed by invalid user nobody {ELSEWHERE} port 33328 [preauth]"
    assert seen("sshd-session", invalid) == ("attempt", SSH, False, "nobody", ELSEWHERE)
    unauthenticated = f"Connection closed by {ELSEWHERE} port 33330 [preauth]"
    assert seen("sshd-session", unauthenticated) == ("attempt", SSH, False, None, ELSEWHERE)
    # A client offers its plain key before its certificate: not a refusal.
    offered = f"Failed publickey for jeanne.martin from {WORKSTATION} port 1 ssh2: ED25519 SHA256:x"
    assert seen("sshd-session", offered) is None
    assert seen("sudo", as_root("jeanne.martin")) == ("attempt", ROOT, True, "jeanne.martin", None)
    refused = (
        "jeanne.martin : 3 incorrect password attempts ; TTY=pts/0 ; PWD=/home/jeanne.martin ; "
        "USER=root ; COMMAND=/usr/bin/id"
    )
    assert seen("sudo", refused) == ("attempt", ROOT, False, "jeanne.martin", None)
    store_read = json.dumps(
        {
            "time": "2026-11-03T09:00:00Z",
            "type": "request",
            "auth": {"display_name": "root", "policies": ["root"]},
            "request": {"operation": "read", "path": "secret/data/authority"},
        }
    )
    assert seen("bao", store_read) == ("attempt", STORE, True, "root", None)
    assert seen("bao", store_read.replace('"request"', '"response"', 1)) is None
    signed = json.dumps(
        {
            "level": "info",
            "method": "POST",
            "path": "/1.0/ssh/sign",
            "status": 201,
            "principals": ["jeanne.martin"],
            "remote-address": WORKSTATION,
            "ott": "eyJtYWRlLXVwIjoidG9rZW4ifQ",
        }
    )
    assert seen("step-ca", signed) == ("attempt", AUTHORITY, True, "jeanne.martin", WORKSTATION)
    assert seen("step-ca", signed.replace("201", "401")) == (
        "attempt",
        AUTHORITY,
        False,
        "jeanne.martin",
        WORKSTATION,
    )
    assert seen("systemd", "Started session cleanup.") is None


def test_the_review_selects_the_abnormal_events_of_the_period(store: Store) -> None:
    """Repeated failures, access outside working hours and an unusual day are selected; the
    ordinary activity around them is not."""
    for day in range(2, 28):
        if date(2026, 11, day).weekday() < 5:
            store.put(SVC, paris(day, 9), "kc.sh", signed_in("jeanne.martin"))
            for minute in range(3):
                store.put(NOM, paris(day, 10, minute), "sudo", as_root("lucie.bernard"))
    store.put(SVC, paris(10, 14), "kc.sh", wrong_password("jeanne.martin"))  # one mistake
    for minute in range(6):
        store.put(SVC, paris(12, 3, minute), "kc.sh", wrong_password("paul.durand", ELSEWHERE))
    store.put(SVC, paris(14, 23, 30), "kc.sh", signed_in("jeanne.martin"))  # a Saturday night
    for minute in range(45):
        store.put(NOM, paris(19, 15, minute), "sudo", as_root("lucie.bernard"))
    found = reviewed(store)
    assert [burst.key for burst in found.by_account] == ["paul.durand"]
    assert [burst.key for burst in found.by_source] == [ELSEWHERE]
    assert [(tally.account, tally.day) for tally in found.outside_hours] == [
        ("jeanne.martin", date(2026, 11, 14))
    ]
    assert [(tally.account, tally.day) for tally in found.volumes] == [
        ("lucie.bernard", date(2026, 11, 19))
    ]
    assert found.counts() | {"changes": 0} == {
        "failures": 2,
        "hours": 1,
        "volumes": 1,
        "collection": 0,
        "emergencies": 0,
        "changes": 0,
    }


def test_repeated_failures_are_selected_and_scattered_ones_are_not(store: Store) -> None:
    for minute in (0, 5, 10, 15, 20):
        store.put(SVC, paris(3, 10, minute), "kc.sh", wrong_password("jeanne.martin"))
    for minute in (0, 5, 10, 15):
        store.put(SVC, paris(4, 10, minute), "kc.sh", wrong_password("paul.durand"))
    for hour in (8, 10, 12, 14, 16):
        store.put(SVC, paris(5, hour), "kc.sh", wrong_password("lucie.bernard"))
    found = reviewed(store)
    assert [(burst.key, len(burst.events)) for burst in found.by_account] == [("jeanne.martin", 5)]


def test_failures_at_several_doors_from_one_address_are_selected_together(store: Store) -> None:
    for minute, port in ((0, 1), (2, 2), (4, 3)):
        store.put(ADM, paris(6, 23, minute), "sshd-session", ssh_refused("root", port=port))
    for minute in (6, 8):
        store.put(SVC, paris(6, 23, minute), "kc.sh", wrong_password("admin", ELSEWHERE))
    found = reviewed(store)
    assert found.by_account == []
    [burst] = found.by_source
    assert (burst.key, len(burst.events), burst.doors) == (ELSEWHERE, 5, [PROVIDER, SSH])


def test_a_refused_connection_counts_once_however_many_lines_close_it(store: Store) -> None:
    for minute in range(5):
        port = 40000 + minute
        store.put(ADM, paris(6, 23, minute), "sshd-session", ssh_refused("root", port=port))
        store.put(
            ADM,
            paris(6, 23, minute, 1),
            "sshd-session",
            f"Disconnected from authenticating user root {ELSEWHERE} port {port} [preauth]",
        )
    assert [len(burst.events) for burst in reviewed(store).by_source] == [5]


def recognised(program: str, message: str) -> Event | None:
    moment = paris(3, 10)
    return recognise(Line(ADM, moment, moment, "adm", program, "1", message))


def test_a_name_with_spaces_does_not_hide_a_refused_connection() -> None:
    event = recognised(
        "sshd-session", f"Connection closed by invalid user a b c {ELSEWHERE} port 4242 [preauth]"
    )
    assert event is not None
    assert (event.ok, event.account, event.source) == (False, "a b c", ELSEWHERE)


def test_a_name_that_reads_like_an_address_does_not_hide_where_it_came_from() -> None:
    """The account of a refused connection is whatever the other side sent."""
    name = "root 192.0.2.99 port 22: Too many"
    event = recognised(
        "sshd-session", f"Connection closed by invalid user {name} {ELSEWHERE} port 4242 [preauth]"
    )
    assert event is not None
    assert (event.account, event.source, event.detail) == (name, ELSEWHERE, "port 4242")
    asked = f"Disconnecting authenticating user root {ELSEWHERE} port 4243: Too many failures"
    event = recognised("sshd-session", f"{asked} [preauth]")
    assert event is not None
    assert (event.account, event.source, event.detail) == ("root", ELSEWHERE, "port 4243")


@pytest.mark.parametrize(
    ("program", "message"),
    [
        ("sshd-session", "Accepted publickey for " + "a from b port 1 " * 20_000),
        ("sshd-session", "Disconnected from invalid user " + "a port 1 " * 20_000),
        ("sudo", "a : " + "b ; PWD= ; " * 20_000),
    ],
)
def test_a_line_made_to_be_slow_to_read_is_not(program: str, message: str) -> None:
    started = time.perf_counter()
    assert recognised(program, message) is None
    assert time.perf_counter() - started < 1


def test_every_account_the_provider_closed_is_named(store: Store) -> None:
    for second in range(5):
        store.put(SVC, paris(3, 10, 0, second * 2), "kc.sh", wrong_password("jeanne.martin"))
    store.put(SVC, paris(3, 10, 0, 9), "kc.sh", closed("jeanne.martin"))
    found = reviewed(store)
    assert [(event.account, event.failures) for event in found.closings] == [("jeanne.martin", "5")]
    assert "| jeanne.martin | 2026-11-03 10:00:09 |" in render_markdown(found)


def test_access_outside_working_hours_is_selected_and_within_is_not(store: Store) -> None:
    store.put(SVC, paris(3, 7), "kc.sh", signed_in("jeanne.martin"))  # Tuesday, opening
    store.put(SVC, paris(3, 19, 59), "kc.sh", signed_in("jeanne.martin"))
    store.put(SVC, paris(3, 6, 59), "kc.sh", signed_in("paul.durand"))  # before opening
    store.put(ADM, paris(3, 20), "sshd-session", ssh_in("lucie.bernard"))  # at closing
    store.put(NOM, paris(7, 11), "sudo", as_root("lucie.bernard"))  # Saturday
    found = reviewed(store)
    assert [(tally.account, tally.door, tally.day) for tally in found.outside_hours] == [
        ("lucie.bernard", SSH, date(2026, 11, 3)),
        ("paul.durand", PROVIDER, date(2026, 11, 3)),
        ("lucie.bernard", ROOT, date(2026, 11, 7)),
    ]


def source_in(name: str) -> str:
    return (
        f"Accepted publickey for {name} from {ELSEWHERE} port 51234 ssh2: "
        "ED25519 SHA256:bW9ja2Vka2V5"
    )


def test_a_source_that_deposits_at_night_is_not_out_of_hours(store: Store) -> None:
    """Every night's deposit would hide what a person must read. An administrator whose
    name starts like a source's shows a certificate, and is read as a person."""
    assert review_module.SOURCE_PREFIX == ACCOUNT
    store.put(NOM, paris(3, 2), "sshd-session", source_in("source-laboratory"))
    store.put(NOM, paris(3, 3), "sshd-session", ssh_in("source-person"))
    found = reviewed(store)
    assert [(tally.account, tally.door) for tally in found.outside_hours] == [
        ("source-person", SSH)
    ]


def test_a_source_that_fails_or_comes_in_too_often_is_selected(store: Store) -> None:
    for minute in range(5):
        refused = ssh_refused("source-laboratory", port=40000 + minute)
        store.put(NOM, paris(3, 2, minute), "sshd-session", refused, pid=str(200 + minute))
    for day in (4, 5, 6):
        store.put(NOM, paris(day, 2), "sshd-session", source_in("source-laboratory"))
    for minute in range(25):
        accepted = source_in("source-laboratory")
        store.put(NOM, paris(9, 2, minute), "sshd-session", accepted, pid=str(300 + minute))
    found = reviewed(store)
    assert [(burst.key, burst.doors) for burst in found.by_account] == [
        ("source-laboratory", [DEPOSITS])
    ]
    assert [(tally.account, tally.door, tally.count) for tally in found.volumes] == [
        ("source-laboratory", DEPOSITS, 25)
    ]
    assert "dépôt de fichiers" in render_markdown(found)


def test_working_hours_follow_the_site_time_zone_across_a_change_of_offset() -> None:
    # 05:30 UTC is 07:30 in Paris on the next to last Friday of October, 06:30 a week later.
    assert SETTINGS.working(datetime(2026, 10, 23, 5, 30, tzinfo=UTC))
    assert not SETTINGS.working(datetime(2026, 10, 30, 5, 30, tzinfo=UTC))
    assert SETTINGS.working(datetime(2026, 10, 30, 6, 30, tzinfo=UTC))


def test_a_day_far_above_an_accounts_median_is_selected(store: Store) -> None:
    for day in range(2, 28):
        for minute in range(4):
            store.put(NOM, paris(day, 10, minute), "sudo", as_root("lucie.bernard"))
    for minute in range(40):
        store.put(NOM, paris(17, 11, minute), "sudo", as_root("lucie.bernard"))
    for minute in range(19):
        store.put(SVC, paris(18, 11, minute), "kc.sh", signed_in("paul.durand"))
    # Busy every day, and busiest on one: not far above its median.
    for day in range(2, 28):
        for minute in range(30 if day == 12 else 21):
            store.put(ADM, paris(day, 9, minute), "sudo", as_root("marc.petit"))
    found = reviewed(store)
    assert [
        (tally.account, tally.door, tally.day, tally.count, tally.median) for tally in found.volumes
    ] == [("lucie.bernard", ROOT, date(2026, 11, 17), 44, 4)]


def test_a_day_is_set_against_the_accounts_other_days_of_activity(store: Store) -> None:
    """An account that works one day in three is not unusual each time it works; an account
    busy on a single day, or on one day far more than on its others, is."""
    for day in range(2, 30, 3):
        for minute in range(25):
            store.put(ADM, paris(day, 9, minute), "sudo", as_root("marc.petit"))
    for minute in range(30):
        store.put(NOM, paris(12, 9, minute), "sudo", as_root("anne.robert"))
    for day, times in ((5, 5), (19, 50)):
        for minute in range(times):
            store.put(SVC, paris(day, 9, minute), "kc.sh", signed_in("paul.durand"))
    found = reviewed(store)
    assert [(tally.account, tally.day, tally.count, tally.median) for tally in found.volumes] == [
        ("anne.robert", date(2026, 11, 12), 30, 0),
        ("paul.durand", date(2026, 11, 19), 50, 5),
    ]


def test_gaps_in_the_collection_are_selected(tmp_path: Path) -> None:
    store = Store(tmp_path / "traces")
    store.every_day(ADM, SVC)
    for day in (date(2026, 11, 3), date(2026, 11, 4)):
        for sender in (ADM,):
            for file in (store.root / sender).glob(f"{day}.log"):
                file.unlink()
    store.put(SVC, paris(10, 9), "kc.sh", signed_in("jeanne.martin"), received=paris(10, 11, 30))
    store.raw(SVC, date(2026, 11, 12), "not a trace")
    store.raw(SVC, date(2026, 11, 12), json.dumps({"time": "2026-11-12T10:00:00", "message": "x"}))
    store.put(ELSEWHERE, paris(13, 9), "systemd", "Started session cleanup.")
    found = reviewed(store)
    assert found.never == [NOM]
    assert found.silent == {ADM: [date(2026, 11, 3), date(2026, 11, 4)]}
    assert [(sender.address, sender.late, sender.latest) for sender in found.late] == [
        (SVC, 1, timedelta(hours=2, minutes=30))
    ]
    assert [(sender.address, sender.unreadable) for sender in found.unreadable] == [(SVC, 2)]
    assert [sender.address for sender in found.unknown] == [ELSEWHERE]
    written = render_markdown(found)
    assert "- adm (192.0.2.10) n'a rien envoyé le : 2026-11-03, 2026-11-04." in written
    assert "1 traces hors délai, au plus 2 h 30 de retard" in written


def test_what_a_host_did_not_keep_is_selected_by_its_unit(store: Store) -> None:
    """The host's own journal says it: the same words, under its name, from another say nothing."""
    unit = "postgresql@17-main.service"
    for minute, count in ((0, 1200), (1, 34)):
        said = f"Suppressed {count} messages from {unit}"
        at = paris(10, 9, minute)
        store.put(NOM, at, "systemd-journald", said, unit="systemd-journald.service")
        for other in ("session-4.scope", "", None):
            store.put(ADM, at, "systemd-journald", said, unit=other)
    found = reviewed(store)
    assert [(sender.address, dict(sender.dropped)) for sender in found.dropping] == [
        (NOM, {unit: 1234})
    ]
    assert found.counts()["collection"] == 1
    written = render_markdown(found)
    assert r"- nom : 1234 lignes de postgresql\@17-main.service perdues" in written
    assert json.loads(render_json(found))["collection"]["dropped"] == {NOM: {unit: 1234}}


def test_a_host_that_loses_the_lines_of_many_units_is_told_in_a_few(store: Store) -> None:
    for number in range(50):
        said = f"Suppressed {number + 1} messages from made-up-{number}.service"
        at = paris(10, 9, number)
        store.put(NOM, at, "systemd-journald", said, unit="systemd-journald.service")
    written = render_markdown(reviewed(store))
    assert written.count(" perdues, ") == QUOTED
    assert "50 lignes de made-up-49.service" in written
    assert f"- nom : et {50 - QUOTED} autres unités." in written


def test_a_host_is_not_silent_before_it_joins_nor_on_a_day_not_over(tmp_path: Path) -> None:
    store = Store(tmp_path / "traces")
    store.every_day(ADM, SVC, NOM, period=Period(date(2026, 11, 20), date(2026, 11, 30)))
    assert reviewed(store).silent == {}
    early = datetime(2026, 11, 30, 0, 5, tzinfo=UTC)
    (store.root / NOM / "2026-11-30.log").unlink()
    assert review(store.root, SETTINGS, NOVEMBER, early).silent == {}


def test_a_trace_kept_twice_counts_once(store: Store) -> None:
    for minute in range(5):
        moment = paris(3, 10, minute)
        store.put(SVC, moment, "kc.sh", wrong_password("jeanne.martin"), pid="7")
        # Sent again after the collector restarted, received the next day.
        store.put(
            SVC,
            moment,
            "kc.sh",
            wrong_password("jeanne.martin"),
            pid="7",
            received=datetime(2026, 11, 3, 23, 59, 59, tzinfo=UTC) + timedelta(seconds=minute + 1),
        )
    found = reviewed(store)
    assert [len(burst.events) for burst in found.by_account] == [5]
    assert {sender.address: sender.copies for sender in found.senders}[SVC] == 5


def test_an_emergency_certificate_is_always_selected(store: Store) -> None:
    identifier = f"{EMERGENCY_PREFIX} lucie.bernard 2026-11-03T09:00:00Z"
    store.put(ADM, paris(3, 10), "sshd-session", ssh_in("lucie.bernard", identifier=identifier))
    store.put(ADM, paris(3, 11), "sshd-session", ssh_in("lucie.bernard"))
    # Signed by the emergency authority, whatever the certificate calls itself.
    store.put(
        NOM,
        paris(4, 10),
        "sshd-session",
        ssh_in("paul.durand", authority=fingerprint_of(EMERGENCY_KEY)),
    )
    found = reviewed(store)
    assert [(event.account, event.detail) for event in found.emergencies] == [
        ("lucie.bernard", identifier),
        ("paul.durand", "paul.durand"),
    ]
    assert found.counts()["emergencies"] == 2


def test_what_administrators_did_is_counted_for_reading(store: Store) -> None:
    for minute in range(3):
        store.put(NOM, paris(3, 10, minute), "sudo", as_root("lucie.bernard"))
    store.put(
        SVC,
        paris(3, 10),
        "kc.sh",
        keycloak(
            "DEBUG",
            'operationType="CREATE", realmId="r-0", realmName="master", clientId="c-1", '
            'userId="u-manager", ipAddress="192.0.2.11", resourceType="GROUP_MEMBERSHIP", '
            'resourcePath="users/u-paul/groups/g-1", username="paul.durand"',
        ),
    )
    store.put(SVC, paris(3, 9), "kc.sh", signed_in("manager"))
    found = reviewed(store)
    assert found.root == [("lucie.bernard", "nom", date(2026, 11, 3), 3)]
    assert found.changes == [("manager", "CREATE GROUP_MEMBERSHIP", 1, ["paul.durand"])]
    assert "| manager | création de l'appartenance à un profil | 1 | paul.durand |" in (
        render_markdown(found)
    )


@pytest.mark.parametrize(("people", "more"), [(6, "(1 autre)"), (7, "(2 autres)")])
def test_a_long_list_of_what_was_changed_says_how_many_it_leaves_out(
    store: Store, people: int, more: str
) -> None:
    for person in range(people):
        store.put(
            SVC,
            paris(3, 10, person),
            "kc.sh",
            keycloak(
                "DEBUG",
                'operationType="DELETE", realmName="master", userId="u-manager", '
                f'resourceType="USER", resourcePath="users/u-{person}", username="p{person}"',
            ),
        )
    shown = render_markdown(reviewed(store))
    assert f"| p0, p1, p2, p3, p4, … {more} |" in shown


def test_a_name_in_a_trace_cannot_write_markup_into_the_report(store: Store) -> None:
    hostile = "<img src=x onerror=alert(1)>|[lien](http://x.invalid)`*"
    for second in range(5):
        store.put(
            ADM,
            paris(3, 10, 0, second),
            "sshd-session",
            ssh_refused(hostile, port=50000 + second),
        )
    written = render_markdown(reviewed(store))
    assert not re.search(r"(?<!\\)<img", written)
    assert not re.search(r"(?<!\\)\]\(http", written)
    assert "\\<img src=x onerror=alert(1)\\>\\|\\[lien\\](http\\://x.invalid)\\`\\*" in written
    assert text("a\nb\x1b[31m") == "a b \\[31m"
    # Nothing a viewer would make a link of, nor emphasis.
    assert text("https://reset.example/sso") == "https\\://reset.example/sso"
    assert text("WWW.reset.example") == "WWW\\.reset.example"
    assert text("lucie@reset.example") == "lucie\\@reset.example"
    assert text("_a_ ~~b~~") == "\\_a\\_ \\~\\~b\\~\\~"
    assert text("x" * 500).endswith("…")
    assert len(text("x" * 500)) == 120


def test_no_line_stops_the_review(store: Store, tmp_path: Path) -> None:
    """Whatever a host sent, the review writes its report and counts what it could not read."""
    moment = paris(3, 10)
    store.put(SVC, moment, "step-ca", '{"path":"/1.0/ssh/sign","status":Infinity}')
    store.put(SVC, moment, "step-ca", '{"path":"/1.0/ssh/sign","status":NaN}')
    store.put(SVC, moment, "step-ca", "[" * 100_000 + "]" * 100_000)
    store.put(
        SVC,
        moment,
        "bao",
        '{"type":"request","auth":{"display_name":"\\ud800"},"request":{"operation":"read",'
        '"path":"secret/x"},"error":"permission denied"}',
    )
    store.put(ADM, moment, "sshd-session", ssh_refused("\ud800").replace("\ud800", "\\ud800"))
    day = moment.date()
    line = {
        "received": moment.isoformat(),
        "sender": ADM,
        "time": moment.isoformat(),
        "host": "adm",
        "program": "sudo",
        "pid": "1",
        "facility": "auth",
        "severity": "info",
        "message": "x",
    }
    for changed in (
        {"time": "9999-12-31T23:30:00+00:00"},
        {"time": "0001-01-01T00:30:00+01:00"},
        {"received": "2026-11-20T10:00:00+00:00"},
        {"time": "2024-11-03T09:00:00+00:00"},
        {"message": "\\ud800 : PWD=/ ; USER=root ; COMMAND=/bin/true"},
    ):
        store.raw(ADM, day, json.dumps(line | changed).replace("\\\\ud800", "\\ud800"))
    store.raw(ADM, day, "[1, 2]")
    store.raw(ADM, day, "[" * 100_000 + "]" * 100_000)
    store.raw(ADM, day, '{"received": Infinity}')
    found = reviewed(store)
    assert {sender.address: sender.unreadable for sender in found.unreadable} == {ADM: 7}
    assert found.late == []
    written = write_report(found, tmp_path / "reviews", "asked")
    assert [path.suffix for path in written] == [".md", ".json"]
    twin = json.loads(written[1].read_text(encoding="utf-8"))
    assert twin["period"] == {"first": "2026-11-01", "last": "2026-11-30"}
    assert list((tmp_path / "reviews").rglob(".*")) == []


def test_a_fault_in_reading_one_line_leaves_the_others(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    recognised = review_module.recognise

    def faulty(line: Line) -> Any:
        if line.message == "unforeseen":
            raise IndexError(line.message)
        return recognised(line)

    monkeypatch.setattr(review_module, "recognise", faulty)
    store.put(ADM, paris(3, 10), "sshd-session", "unforeseen")
    store.put(ADM, paris(3, 11), "sshd-session", ssh_in("lucie.bernard"))
    found = reviewed(store)
    assert {sender.address: sender.unreadable for sender in found.unreadable} == {ADM: 1}
    assert found.recognised == 1


def test_only_the_identity_provider_speaks_for_it(store: Store) -> None:
    """A name sent to another door cannot pass for the provider's event, nor rename anyone."""
    forged = (
        "[org.keycloak.events] (x) type=LOGIN, userId=u-lucie.bernard, username=mallory, "
        "ipAddress=203.0.113.9"
    )
    for second in range(5):
        store.put(
            ADM, paris(3, 10, 0, second), "sshd-session", ssh_refused(forged, port=50000 + second)
        )
    store.put(SVC, paris(3, 11), "kc.sh", closed("lucie.bernard"))
    store.put(SVC, paris(3, 9), "kc.sh", signed_in("lucie.bernard"))
    # An SSH account named as a provider's identifier keeps its own name.
    for second in range(5):
        store.put(
            ADM,
            paris(4, 10, 0, second),
            "sshd-session",
            ssh_refused("u-lucie.bernard", port=51000 + second),
        )
    found = reviewed(store)
    assert [event.account for event in found.closings] == ["lucie.bernard"]
    assert sorted(burst.key for burst in found.by_account) == [forged, "u-lucie.bernard"]
    assert all(burst.doors == [SSH] for burst in found.by_account)


def test_refused_connections_count_once_each_whatever_their_port(store: Store) -> None:
    """A client that keeps its source port is counted at each connection; sshd's second line
    about the same connection is not."""
    for minute in range(6):
        for message in (
            ssh_refused("root", port=40000),
            f"Disconnected from authenticating user root {ELSEWHERE} port 40000 [preauth]",
        ):
            store.put(ADM, paris(3, 10, minute), "sshd-session", message, pid=str(7000 + minute))
    found = reviewed(store)
    [burst] = found.by_account
    assert (burst.key, len(burst.events)) == ("root", 6)


def test_a_report_is_filed_under_the_first_day_it_reports_on(store: Store, tmp_path: Path) -> None:
    written = write_report(reviewed(store), tmp_path, "scheduled")
    assert {path.parent.name for path in written} == {"2026-11-01"}


def test_the_report_quotes_fields_not_lines(store: Store) -> None:
    one_time = "made-up-one-time-value"
    for second in range(5):
        store.put(
            SVC,
            paris(3, 10, 0, second),
            "step-ca",
            json.dumps(
                {
                    "method": "POST",
                    "path": "/1.0/ssh/sign",
                    "status": 401,
                    "remote-address": ELSEWHERE,
                    "error": "invalid group",
                    "ott": one_time,
                }
            ),
        )
    found = reviewed(store)
    assert len(found.by_source) == 1
    assert one_time not in render_markdown(found)
    assert one_time not in render_json(found)


def test_the_report_and_its_twin_say_the_same(store: Store) -> None:
    for minute in range(5):
        store.put(SVC, paris(3, 10, minute), "kc.sh", wrong_password("jeanne.martin"))
    found = reviewed(store)
    twin = json.loads(render_json(found))
    assert twin["selected"] == found.counts()
    assert twin["period"] == {"first": "2026-11-01", "last": "2026-11-30"}
    assert twin["failures"]["by_account"][0]["key"] == "jeanne.martin"
    written = render_markdown(found)
    assert written.startswith("# Contrôle des traces du 1er novembre 2026 au 30 novembre 2026\n")
    assert written.rstrip().endswith("Signature :")
    # By account, and from the workstation they came from.
    assert "| Échecs répétés | 2 |" in written


@pytest.mark.parametrize(
    "changed",
    [
        {"surplus": 1},
        {"hosts": {}},
        {"hosts": {"not-an-address": "adm"}},
        {"hosts": {ADM: "adm; rm -rf"}},
        {"collector": "elsewhere"},
        {
            "working_hours": {
                "zone": "Mars/Olympus",
                "days": ["mon"],
                "from": "07:00",
                "until": "20:00",
            }
        },
        {"working_hours": {"zone": "Europe/Paris", "days": [], "from": "07:00", "until": "20:00"}},
        {
            "working_hours": {
                "zone": "Europe/Paris",
                "days": ["lun"],
                "from": "07:00",
                "until": "20:00",
            }
        },
        {
            "working_hours": {
                "zone": "Europe/Paris",
                "days": ["mon"],
                "from": "7h",
                "until": "20:00",
            }
        },
        {
            "working_hours": {
                "zone": "Europe/Paris",
                "days": ["mon"],
                "from": "20:00",
                "until": "07:00",
            }
        },
        {"failures": {"count": 1, "within_minutes": 60}},
        {"failures": {"count": 5, "within_minutes": 0}},
        {"failures": {"count": 5.5, "within_minutes": 60}},
        {"failures": {"count": True, "within_minutes": 60}},
        {"volumes": {"factor": 1, "least": 20}},
        {"volumes": {"factor": 3}},
        {"late_minutes": 0},
        {"store": "traces"},
        {"reports": None},
        {"late_minutes": "60"},
        {"emergency_authorities": []},
        {"emergency_authorities": EMERGENCY_KEY},
        {"emergency_authorities": ["ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABAQ== x"]},
        {"emergency_authorities": ["ssh-ed25519 not-base64!"]},
        {"emergency_authorities": [EMERGENCY_KEY.replace("AAAAC3", "AAAAC4")]},
    ],
)
def test_settings_out_of_bounds_are_refused(changed: dict[str, Any]) -> None:
    with pytest.raises(SettingsError):
        settings_from(raw_settings(**changed))


def test_settings_within_bounds_are_taken() -> None:
    taken = settings_from(raw_settings(failures={"count": 10, "within_minutes": 1440}))
    assert (taken.failures, taken.failures_within) == (10, timedelta(days=1))
    assert taken.name_of(NOM) == "nom"
    assert taken.name_of(ELSEWHERE) == ELSEWHERE
    assert taken.emergency == {fingerprint_of(EMERGENCY_KEY)}


def test_a_scheduled_report_covers_the_whole_period_before_it() -> None:
    assert previous_period("month", date(2026, 12, 1)) == NOVEMBER
    assert previous_period("month", date(2027, 1, 31)) == Period(
        date(2026, 12, 1), date(2026, 12, 31)
    )
    assert previous_period("week", date(2026, 12, 7)) == Period(
        date(2026, 11, 30), date(2026, 12, 6)
    )
    assert previous_period("week", date(2026, 12, 13)) == Period(
        date(2026, 11, 30), date(2026, 12, 6)
    )
    # Reports written one after the other leave no day between them.
    today, last = date(2026, 1, 1), None
    while today < date(2027, 1, 1):
        period = previous_period("week", today)
        assert last is None or period.first in (last.first, last.last + timedelta(days=1))
        last, today = period, today + timedelta(days=1)
    with pytest.raises(PeriodError):
        previous_period("quarter", date(2026, 12, 1))


def test_a_collector_back_after_a_long_stop_writes_every_report_it_owes() -> None:
    december = Period(date(2026, 12, 1), date(2026, 12, 31))
    january = Period(date(2027, 1, 1), date(2027, 1, 31))
    # The first report of a site, then the one owed after it, then none.
    assert due_periods("month", date(2027, 2, 1), None) == [january]
    assert due_periods("month", date(2027, 2, 3), date(2026, 12, 31)) == [january]
    assert due_periods("month", date(2027, 2, 3), date(2027, 1, 31)) == []
    # Down from the end of November to February: December and January both.
    assert due_periods("month", date(2027, 2, 9), date(2026, 11, 30)) == [december, january]
    # Weeks after months: the first week overlaps what was reported, none is missed.
    weeks = due_periods("week", date(2026, 12, 14), date(2026, 11, 30))
    assert weeks == [
        Period(date(2026, 11, 30), date(2026, 12, 6)),
        Period(date(2026, 12, 7), date(2026, 12, 13)),
    ]
    # Never more than the traces may hold.
    assert len(due_periods("month", date(2027, 2, 1), date(2020, 1, 31))) == 12


def test_a_report_asked_for_covers_days_received_up_to_today() -> None:
    today = date(2026, 12, 11)
    assert asked_period(date(2026, 12, 11), today, today) == Period(today, today)
    with pytest.raises(PeriodError, match="before it begins"):
        asked_period(date(2026, 12, 2), date(2026, 12, 1), today)
    with pytest.raises(PeriodError, match="after today"):
        asked_period(date(2026, 12, 1), date(2026, 12, 12), today)
    with pytest.raises(PeriodError, match="366 days at most"):
        asked_period(date(2025, 12, 10), today, today)


@pytest.fixture
def site(store: Store, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Path]:
    """Writes the settings where the command reads them; returns where it keeps its reports."""
    reports = tmp_path / "reviews"
    written = tmp_path / "review.json"
    monkeypatch.setattr(review_module, "SETTINGS", written)

    def write(**changed: Any) -> Path:
        raw = raw_settings(**{"store": str(store.root), "reports": str(reports), **changed})
        written.write_text(json.dumps(raw), encoding="utf-8")
        return reports

    return write


def test_the_command_files_the_report_for_its_owner_alone(site: Callable[..., Path]) -> None:
    reports = site()
    assert main(["--first", "2026-11-01", "--last", "2026-11-30"]) == 0
    # Under the first day it reports on: the purge drops it with the oldest trace it quotes.
    [folder] = (reports / "asked").iterdir()
    assert folder.name == "2026-11-01"
    assert sorted(path.name for path in folder.iterdir()) == [
        "2026-11-01_2026-11-30.json",
        "2026-11-01_2026-11-30.md",
    ]
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert {stat.S_IMODE(path.stat().st_mode) for path in folder.iterdir()} == {0o600}
    # The schedule files its own, once.
    assert main(["--every", "month"]) == 0
    [scheduled] = (reports / "scheduled").iterdir()
    assert len(list(scheduled.glob("*.md"))) == 1
    before = {path: path.stat().st_mtime_ns for path in scheduled.iterdir()}
    assert main(["--every", "month"]) == 0
    assert {path: path.stat().st_mtime_ns for path in scheduled.iterdir()} == before


def test_the_command_refuses_what_it_cannot_do(
    site: Callable[..., Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--every", "week"]) == 2
    assert "cannot read the settings" in capsys.readouterr().err
    reports = site(late_minutes=0)
    assert main(["--every", "month"]) == 2
    assert "late_minutes" in capsys.readouterr().err
    site(store=str(tmp_path / "absent"))
    assert main(["--every", "week"]) == 2
    assert "no trace store" in capsys.readouterr().err
    site()
    assert main(["--first", "2026-11-02", "--last", "2026-11-01"]) == 2
    with pytest.raises(SystemExit):
        main(["--first", "2026-11-02"])
    assert not reports.exists()


def test_reports_stay_their_owners_whoever_files_them(tmp_path: Path, store: Store) -> None:
    """An operator's run goes through a mask that opens folders to others: not these."""
    reports = tmp_path / "reviews"
    reports.mkdir(mode=0o755)
    (reports / "asked").mkdir(mode=0o755)
    report = review(store.root, SETTINGS, NOVEMBER, MADE)
    previous = os.umask(0o022)
    try:
        written = write_report(report, reports, "asked")
    finally:
        os.umask(previous)
    folders = [reports, reports / "asked", written[0].parent]
    assert [stat.S_IMODE(folder.stat().st_mode) for folder in folders] == [0o700] * 3
    assert {stat.S_IMODE(path.stat().st_mode) for path in written} == {0o600}


def test_a_period_without_traces_says_so(tmp_path: Path) -> None:
    store = Store(tmp_path / "traces")
    store.put(ADM, datetime(2026, 12, 3, 9, tzinfo=UTC), "sshd-session", "Server listening")
    silent = render_markdown(review(store.root, SETTINGS, NOVEMBER, MADE))
    assert (
        "**Aucune trace reçue pendant cette période : le collecteur en reçoit depuis le "
        "3 décembre 2026.**" in silent
    )
    assert "| adm | 192.0.2.10 | 3 décembre 2026 | 0 | 0 | 0 |" in silent
    assert "| nom | 192.0.2.12 | jamais | 0 | 0 | 0 |" in silent
    store.put(ADM, paris(4, 9), "sshd-session", "Server listening")
    assert "Aucune trace reçue" not in render_markdown(review(store.root, SETTINGS, NOVEMBER, MADE))


def test_the_settings_are_checked_before_they_are_kept() -> None:
    """As a host checks them: the script it was given reads them on its standard input."""

    def check(settings: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603 - this interpreter, on the product's own file
            [sys.executable, review_module.__file__, "--check"],
            input=settings,
            capture_output=True,
            text=True,
            check=False,
        )

    taken = check(json.dumps(raw_settings()))
    assert (taken.returncode, taken.stderr) == (0, "")
    assert "the traces of 3 hosts are reviewed on svc" in taken.stdout
    refused = check(json.dumps(raw_settings(late_minutes=2000)))
    assert (refused.returncode, refused.stdout) == (2, "")
    assert "late_minutes" in refused.stderr
    assert "not JSON" in check("{").stderr


def test_the_review_runs_on_a_host_with_the_standard_library_alone() -> None:
    source = Path(review_module.__file__).read_text(encoding="utf-8")
    imported = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported <= set(sys.stdlib_module_names) | {"__future__"}
