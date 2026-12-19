#!/usr/bin/env python3
"""Selects, in the traces of a period, what a person must read, and writes it up.

Runs on the host that keeps the traces, with nothing but the standard library
(ADR 19). The store holds one directory per sending address and, inside, one
file per day of reception in UTC, of JSON lines (ADR 9). A period is made of
such days: each trace falls in exactly one period, whatever time its host
wrote on it, and a trace the transport kept twice counts once.

The program reads every line of the period, recognises the ones that say who
tried to get in where (the identity provider, SSH, sudo, the secrets store,
the authority), and selects:

- repeated failures, by account and by address, and every account the
  identity provider closed;
- sign-ins, connections and actions as root outside the site's working hours;
- days on which an account did far more than on its median day;
- gaps in the collection: a platform host silent for a day, traces that
  arrived late, lines it could not read, lines a host says it did not keep;
- what administrators did, for a person to read: actions as root, emergency
  certificates, changes made in the identity provider, the secrets store's
  use, the SSH certificates the authority delivered.

The report is French, for the reviewer; a JSON twin says the same. Nothing
from a trace reaches the report but fields the program picked, each written
so that it cannot be taken for the report's own text.
"""

from __future__ import annotations

import argparse
import base64
import bisect
import hashlib
import ipaddress
import json
import os
import re
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# Where the deployment writes what the review selects, and where it reads and writes.
SETTINGS = Path("/etc/eds-blueprint/trace-review.json")
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
EVERY = ("week", "month")
# The longest period a report may cover: no trace is kept a year.
LONGEST_PERIOD = 366
# The identifier the emergency authority writes in its certificates starts so
# (`eds.pki.emergency`), and sshd writes that identifier in its journal.
EMERGENCY_PREFIX = "emergency"
# The accounts sources deposit with start so (`eds.intake.transit`). They show a
# key; an administrator shows a certificate, whatever their name.
SOURCE_PREFIX = "source-"
# How many traces a selection quotes.
QUOTED = 5
# How long a value taken from a trace may be in the report.
LONGEST_VALUE = 120

# The doors a trace says someone tried.
PROVIDER = "provider"
CLIENT = "client"
SSH = "ssh"
DEPOSITS = "deposits"
ROOT = "root"
STORE = "store"
AUTHORITY = "authority"
# Who a person is, at the doors people use; and where they act. Sources deposit
# at night, by a program: no hour of theirs is out of the ordinary.
PEOPLE_DOORS = (PROVIDER, SSH, ROOT)
# The identity provider's doors: the only ones its identifiers name accounts at.
PROVIDER_DOORS = (PROVIDER, CLIENT)
COUNTED_DOORS = (PROVIDER, SSH, DEPOSITS, ROOT, STORE, AUTHORITY)

# An account or a target a trace does not name.
UNKNOWN = "?"

# What an event is.
ATTEMPT = "attempt"
CLOSING = "closing"
CHANGE = "change"


class SettingsError(ValueError):
    """The review's settings are missing, malformed, or out of bounds."""


class PeriodError(ValueError):
    """The days asked for are not a period the review can cover."""


@dataclass(frozen=True)
class Settings:
    # The trace store, and where reports are kept.
    store: Path
    reports: Path
    collector: str
    hosts: Mapping[str, str]
    zone: ZoneInfo
    working_days: frozenset[int]
    opens: time
    closes: time
    failures: int
    failures_within: timedelta
    volume_factor: float
    volume_least: int
    late: timedelta
    # The fingerprints of the emergency authority's keys, as sshd writes them.
    emergency: frozenset[str] = frozenset()

    def name_of(self, address: str) -> str:
        return self.hosts.get(address, address)

    def working(self, moment: datetime) -> bool:
        local = moment.astimezone(self.zone)
        return local.weekday() in self.working_days and self.opens <= local.time() < self.closes


def _bounded(section: Mapping[str, Any], key: str, low: float, high: float) -> Any:
    value = section.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        raise SettingsError(f"{key} must be a number from {low:g} to {high:g}, not {value!r}")
    return value


def _section(raw: Mapping[str, Any], key: str, keys: set[str]) -> Mapping[str, Any]:
    section = raw.get(key)
    if not isinstance(section, dict) or set(section) != keys:
        raise SettingsError(f"{key} must name exactly {', '.join(sorted(keys))}")
    return section


def _folder(raw: Mapping[str, Any], key: str) -> Path:
    value = raw[key]
    if not isinstance(value, str) or not Path(value).is_absolute():
        raise SettingsError(f"{key} is a folder's absolute path")
    return Path(value)


def _hour(value: object) -> time:
    if not isinstance(value, str) or not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", value):
        raise SettingsError(f"an hour is written HH:MM, not {value!r}")
    return time.fromisoformat(value)


def fingerprint(public_key: object) -> str:
    """The SHA-256 fingerprint sshd writes of an OpenSSH public key, which is checked."""
    parts = public_key.split() if isinstance(public_key, str) else []
    if len(parts) < 2 or parts[0] != "ssh-ed25519":
        raise SettingsError("an emergency authority is an OpenSSH ssh-ed25519 public key")
    try:
        blob = base64.b64decode(parts[1], validate=True)
    except ValueError as error:
        raise SettingsError("an emergency authority's key is not base64") from error
    if blob[:15] != b"\x00\x00\x00\x0bssh-ed25519" or len(blob) != 51:
        raise SettingsError("an emergency authority's key is not an Ed25519 key")
    return "SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip("=")


def settings_from(raw: object) -> Settings:
    """The settings a site wrote, checked whole: anything unexpected is refused."""
    expected = {
        "store",
        "reports",
        "collector",
        "hosts",
        "working_hours",
        "failures",
        "volumes",
        "late_minutes",
        "emergency_authorities",
    }
    if not isinstance(raw, dict) or set(raw) != expected:
        raise SettingsError(f"the settings name exactly {', '.join(sorted(expected))}")
    store, reports = _folder(raw, "store"), _folder(raw, "reports")
    hosts = raw["hosts"]
    if not isinstance(hosts, dict) or not hosts:
        raise SettingsError("hosts maps each platform host's address to its name")
    for address, name in hosts.items():
        try:
            ipaddress.ip_address(address)
        except ValueError as error:
            raise SettingsError(f"{address!r} is not an address") from error
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name):
            raise SettingsError(f"{name!r} is not a host's name")
    collector = raw["collector"]
    if collector not in hosts.values():
        raise SettingsError(f"the collector {collector!r} is not one of the hosts")
    hours = _section(raw, "working_hours", {"zone", "days", "from", "until"})
    try:
        zone = ZoneInfo(str(hours["zone"]))
    except (ZoneInfoNotFoundError, ValueError) as error:
        raise SettingsError(f"{hours['zone']!r} is not a time zone") from error
    days = hours["days"]
    if (
        not isinstance(days, list)
        or not days
        or len(set(days)) != len(days)
        or not set(days) <= set(DAYS)
    ):
        raise SettingsError(f"working days are some of {', '.join(DAYS)}, each once")
    opens, closes = _hour(hours["from"]), _hour(hours["until"])
    if not opens < closes:
        raise SettingsError("working hours end after they begin")
    failures = _section(raw, "failures", {"count", "within_minutes"})
    volumes = _section(raw, "volumes", {"factor", "least"})
    count = _bounded(failures, "count", 2, 50)
    within = _bounded(failures, "within_minutes", 1, 1440)
    least = _bounded(volumes, "least", 2, 100_000)
    late = _bounded(raw, "late_minutes", 1, 1440)
    for name, value in (("count", count), ("within_minutes", within), ("least", least)):
        if not isinstance(value, int):
            raise SettingsError(f"{name} is a whole number, not {value!r}")
    if not isinstance(late, int):
        raise SettingsError(f"late_minutes is a whole number, not {late!r}")
    authorities = raw["emergency_authorities"]
    if not isinstance(authorities, list) or not 1 <= len(authorities) <= 4:
        raise SettingsError("emergency_authorities lists the emergency authority's keys, 1 to 4")
    return Settings(
        store=store,
        reports=reports,
        collector=collector,
        hosts=dict(hosts),
        zone=zone,
        working_days=frozenset(DAYS.index(day) for day in days),
        opens=opens,
        closes=closes,
        failures=count,
        failures_within=timedelta(minutes=within),
        volume_factor=float(_bounded(volumes, "factor", 1.5, 100)),
        volume_least=least,
        late=timedelta(minutes=late),
        emergency=frozenset(fingerprint(key) for key in authorities),
    )


def parse_settings(text: str) -> Settings:
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as error:
        raise SettingsError(f"the settings are not JSON (line {error.lineno})") from error
    return settings_from(raw)


def load_settings() -> Settings:
    try:
        text = SETTINGS.read_text(encoding="utf-8")
    except OSError as error:
        raise SettingsError(f"cannot read the settings at {SETTINGS}: {error.strerror}") from error
    return parse_settings(text)


@dataclass(frozen=True)
class Period:
    """Days of reception, in UTC, from `first` to `last` included."""

    first: date
    last: date

    def days(self) -> list[date]:
        return [self.first + timedelta(days=n) for n in range((self.last - self.first).days + 1)]


def previous_period(every: str, today: date) -> Period:
    """The last whole month, or week (Monday to Sunday), before `today`."""
    if every == "month":
        last = today.replace(day=1) - timedelta(days=1)
        return Period(last.replace(day=1), last)
    if every == "week":
        last = today - timedelta(days=today.weekday() + 1)
        return Period(last - timedelta(days=6), last)
    raise PeriodError(f"a report is written every {' or every '.join(EVERY)}, not every {every}")


def asked_period(first: date, last: date, today: date) -> Period:
    if last < first:
        raise PeriodError(f"the period ends ({last}) before it begins ({first})")
    if last > today:
        raise PeriodError(f"the period ends after today ({today}): nothing is received yet")
    if (last - first).days >= LONGEST_PERIOD:
        raise PeriodError(f"a report covers {LONGEST_PERIOD} days at most")
    return Period(first, last)


@dataclass(frozen=True, slots=True)
class Line:
    sender: str
    received: datetime
    time: datetime
    host: str
    program: str
    pid: str
    message: str
    # Which unit wrote it, as the host's journal establishes it; an older trace does not say.
    unit: str = ""


@dataclass
class Sender:
    """What the store held for one sending address over the period."""

    address: str
    first_day: date | None = None
    lines: Counter[date] = field(default_factory=Counter)
    copies: int = 0
    unreadable: int = 0
    late: int = 0
    latest: timedelta = timedelta(0)
    # What its journal did not keep, by the unit that wrote too much at once.
    dropped: Counter[str] = field(default_factory=Counter)


FIELDS = ("received", "time", "host", "program", "pid", "message")


def _day_of(entry: Path) -> date | None:
    if not entry.is_file() or entry.is_symlink() or entry.suffix != ".log":
        return None
    try:
        return date.fromisoformat(entry.stem)
    except ValueError:
        return None


def _moment(value: str) -> datetime:
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is None:
        raise ValueError("a trace's time names its offset")
    return moment


def _no_constant(name: str) -> None:
    raise ValueError(f"{name} is not a number a trace holds")


def _parsed(text: str) -> Any:
    """JSON as a trace holds it: no NaN or Infinity, no nesting deeper than Python goes."""
    try:
        return json.loads(text, parse_constant=_no_constant)
    except RecursionError as error:
        raise ValueError("nested too deep") from error


def _clean(value: str) -> str:
    """The text, a lone surrogate (which JSON may escape) made a replacement character."""
    return value.encode("utf-8", "surrogatepass").decode("utf-8", "replace")


# A trace whose host's time is further than this from its reception cannot be
# placed in any period: it is counted as unreadable, not read.
FURTHEST = timedelta(days=LONGEST_PERIOD)


class Reading:
    """The lines of a period, each once, with what was read of each sender."""

    def __init__(self, store: Path, period: Period, late: timedelta) -> None:
        self.store = store
        self.period = period
        self.late_after = late
        self.senders: dict[str, Sender] = {}
        self.programs: Counter[str] = Counter()

    def lines(self) -> Iterator[Line]:
        for directory in sorted(self.store.iterdir()):
            if not directory.is_dir() or directory.is_symlink():
                continue
            days = [day for day in map(_day_of, directory.iterdir()) if day is not None]
            sender = Sender(directory.name, first_day=min(days, default=None))
            self.senders[directory.name] = sender
            previous: set[bytes] = set()
            for day in self.period.days():
                current: set[bytes] = set()
                path = directory / f"{day}.log"
                if path.is_file() and not path.is_symlink():
                    yield from self._read(path, day, sender, previous, current)
                previous = current

    def _read(
        self, path: Path, day: date, sender: Sender, previous: set[bytes], current: set[bytes]
    ) -> Iterator[Line]:
        with path.open(encoding="utf-8", errors="replace") as file:
            for text in file:
                sender.lines[day] += 1
                try:
                    raw = _parsed(text)
                    values = [_clean(raw[name]) for name in FIELDS]
                    values.append(_clean(raw.get("unit") or ""))
                    received, written = _moment(values[0]), _moment(values[1])
                    if abs(received.date() - day) > timedelta(days=1):
                        raise ValueError("received on another day than the store says")
                    if abs(received - written) > FURTHEST:
                        raise ValueError("written too far from its reception")
                except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
                    sender.unreadable += 1
                    continue
                key = hashlib.blake2b("\x1f".join(values[1:]).encode(), digest_size=16).digest()
                if key in current or key in previous:
                    sender.copies += 1
                    continue
                current.add(key)
                delay = received - written
                if abs(delay) > self.late_after:
                    sender.late += 1
                    if abs(delay) > abs(sender.latest):
                        sender.latest = delay
                self.programs[values[3]] += 1
                yield Line(sender.address, received, written, *values[2:])


@dataclass(frozen=True, slots=True)
class Event:
    """What a trace says someone did: tried a door, was closed out, changed something.

    It keeps the fields the review uses, not the line: a period's failures are
    held until the end, their messages need not be.
    """

    sender: str
    time: datetime
    kind: str
    door: str
    ok: bool
    account: str | None
    source: str | None
    detail: str
    target: str | None = None
    emergency: bool = False
    # The identity provider's identifier of the account, and, when it closes
    # one, after how many failures.
    subject: str | None = None
    failures: str | None = None
    # The fingerprint of the authority that signed the SSH certificate shown.
    authority: str | None = None
    # What tells one connection apart from another on its host: sshd's process.
    connection: str | None = None


def _event(
    line: Line,
    kind: str,
    door: str,
    ok: bool,
    account: str | None,
    source: str | None,
    detail: str,
    **more: Any,
) -> Event:
    return Event(line.sender, line.time, kind, door, ok, account, source, detail, **more)


# The identity provider writes its events through its launcher's standard output.
KEYCLOAK_PROGRAM = "kc.sh"
KEYCLOAK = re.compile(r"\[org\.keycloak\.events\] \([^)]*\) (.*)$")
PAIR = re.compile(r'(\w+)=(?:"((?:[^"\\]|\\.)*)"|([^,\s]*))')
SSH_ACCEPTED = re.compile(r"^Accepted (\S+) for (\S+) from (\S+) port (\d+) ssh2(?:: (.*))?$")
SSH_CERTIFICATE = re.compile(r" ID (.+) \(serial \d+\) CA \S+ (SHA256:[A-Za-z0-9+/]+)")
SSH_REFUSED = (
    "Connection closed by ",
    "Connection reset by ",
    "Disconnected from ",
    "Disconnecting ",
)
SSH_UNKNOWN = ("invalid user ", "authenticating user ")
SSH_TIMEOUT = re.compile(
    r"^Timeout before authentication for (?:connection from )?(\S+) port (\d+)"
)
SU_REFUSED = re.compile(r"^FAILED SU \(to (\S+)\) (\S+) on ")
SSH_SIGN = re.compile(r"/ssh/sign$")


def _fields(text: str) -> dict[str, str]:
    found = {}
    for match in PAIR.finditer(text):
        quoted, bare = match.group(2), match.group(3)
        found[match.group(1)] = quoted if quoted is not None else bare
    return found


def _known(value: str | None) -> str | None:
    return None if value in (None, "", "null") else value


def _ssh_refused(message: str) -> tuple[str | None, str, str] | None:
    """Who a refused connection was for, if it said, its address and its port.

    The account's name is whatever the other side sent: it may itself read
    like an address and a port, so the last ones of the line are believed.
    """
    began = next((start for start in SSH_REFUSED if message.startswith(start)), None)
    if began is None or not message.endswith(" [preauth]"):
        return None
    before, found, after = message.removeprefix(began).rpartition(" port ")
    port = after.removesuffix(" [preauth]").partition(":")[0]
    account, _, source = before.rpartition(" ")
    if not found or not port.isdecimal() or not source:
        return None
    for start in SSH_UNKNOWN:
        if account.startswith(start):
            return account.removeprefix(start), source, port
    return None, source, port


def _keycloak(line: Line, text: str) -> Event | None:
    found = _fields(text)
    subject = _known(found.get("userId"))
    account = _known(found.get("username")) or subject
    source = _known(found.get("ipAddress"))
    realm = found.get("realmName", "")
    kind = found.get("type")
    if kind == "LOGIN":
        return _event(line, ATTEMPT, PROVIDER, True, account, source, realm, subject=subject)
    if kind == "LOGIN_ERROR":
        error = found.get("error", "")
        return _event(line, ATTEMPT, PROVIDER, False, account, source, error, subject=subject)
    if kind in ("CLIENT_LOGIN", "CLIENT_LOGIN_ERROR"):
        client = account if kind == "CLIENT_LOGIN" else _known(found.get("clientId"))
        ok = kind == "CLIENT_LOGIN"
        detail = found.get("clientId", "") if ok else found.get("error", "")
        return _event(line, ATTEMPT, CLIENT, ok, client, source, detail, subject=subject)
    if kind is not None and "LOCKOUT" in kind:
        return _event(
            line,
            CLOSING,
            PROVIDER,
            False,
            account,
            source,
            realm,
            subject=subject,
            failures=found.get("num_failures"),
        )
    operation = found.get("operationType")
    if operation is not None:
        # The realm it names is the acting account's, not the one changed.
        what = f"{operation} {found.get('resourceType', '')}".strip()
        target = _known(found.get("username")) or _known(found.get("resourcePath"))
        return _event(line, CHANGE, PROVIDER, True, subject, source, what, target=target)
    return None


def _ssh_door(account: str | None) -> str:
    """Which of the two SSH servers an account is for: the sources' or the administrators'."""
    return DEPOSITS if (account or "").startswith(SOURCE_PREFIX) else SSH


def _ssh(line: Line) -> Event | None:
    message = line.message
    accepted = SSH_ACCEPTED.match(message)
    if accepted:
        method, account, source, _port, rest = accepted.groups()
        certificate = SSH_CERTIFICATE.search(rest or "")
        identifier, authority = certificate.groups() if certificate else (None, None)
        emergency = identifier is not None and identifier.split(" ")[0] == EMERGENCY_PREFIX
        return _event(
            line,
            ATTEMPT,
            _ssh_door(account) if certificate is None else SSH,
            True,
            account,
            source,
            identifier or method,
            emergency=emergency,
            authority=authority,
        )
    refused = _ssh_refused(message)
    if refused:
        account, source, port = refused
        return _event(
            line,
            ATTEMPT,
            _ssh_door(account),
            False,
            _known(account),
            source,
            f"port {port}",
            connection=f"{line.pid}:{source}:{port}",
        )
    timeout = SSH_TIMEOUT.match(message)
    if timeout:
        source, port = timeout.groups()
        return _event(
            line,
            ATTEMPT,
            SSH,
            False,
            None,
            source,
            f"port {port}",
            connection=f"{line.pid}:{source}:{port}",
        )
    return None


def _sudo(line: Line) -> Event | None:
    """What sudo writes: `account : [problem ; ][TTY=… ; ]PWD=… ; USER=… ; COMMAND=…`."""
    account, _, rest = line.message.partition(" : ")
    parts = rest.split(" ; ")
    named = [part for part in parts if part.startswith("USER=")]
    if not account or " " in account or not named:
        return None
    if parts[0].startswith(("TTY=", "PWD=")):
        user = named[0].removeprefix("USER=")
        return _event(line, ATTEMPT, ROOT, True, account, None, f"sudo, as {user}")
    return _event(line, ATTEMPT, ROOT, False, account, None, f"sudo: {parts[0]}")


def _su(line: Line) -> Event | None:
    refused = SU_REFUSED.match(line.message)
    if refused:
        return _event(line, ATTEMPT, ROOT, False, refused.group(2), None, f"su to {refused[1]}")
    return None


def _json(text: str) -> dict[str, Any] | None:
    if not text.startswith("{"):
        return None
    try:
        record = _parsed(text)
    except ValueError:
        return None
    return record if isinstance(record, dict) else None


def _mapping(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _store(line: Line) -> Event | None:
    record = _json(line.message)
    if record is None or record.get("type") != "request":
        return None
    auth = _mapping(record.get("auth"))
    request = _mapping(record.get("request"))
    name = auth.get("display_name")
    account = name if isinstance(name, str) else None
    what = f"{request.get('operation', '?')} {request.get('path', '?')}"
    source = _known(str(request.get("remote_address") or ""))
    return _event(line, ATTEMPT, STORE, not record.get("error"), account, source, what)


def _joined(value: object) -> str:
    return ", ".join(map(str, value)) if isinstance(value, list) else str(value)


def _authority(line: Line) -> Event | None:
    record = _json(line.message)
    if record is None or "path" not in record or "status" not in record:
        return None
    try:
        status = int(record["status"])
    except (TypeError, ValueError):
        return None
    path, source = str(record["path"]), _known(str(record.get("remote-address", "")))
    if SSH_SIGN.search(path):
        account = next(
            (
                _joined(record[key])
                for key in ("key-id", "principals", "user-id")
                if record.get(key)
            ),
            None,
        )
        return _event(line, ATTEMPT, AUTHORITY, status < 400, account, source, f"{path} {status}")
    if status >= 400:
        return _event(line, ATTEMPT, AUTHORITY, False, None, source, f"{path} {status}")
    return None


# What a host's journal says when a unit writes faster than it is let, and the unit it says it in:
# anyone may write under its name.
JOURNAL = "systemd-journald.service"
DROPPED = re.compile(r"\s*Suppressed (\d{1,9}) messages from (\S+)")


def not_kept(line: Line) -> tuple[str, int] | None:
    """The unit whose lines the host's journal did not keep, and how many."""
    said = DROPPED.fullmatch(line.message) if line.unit == JOURNAL else None
    return (said[2], int(said[1])) if said else None


def recognise(line: Line) -> Event | None:
    """The event a line records, if it records one the review knows."""
    program = line.program
    # Only the provider's own lines: a name sent to another door could hold the marker.
    keycloak = KEYCLOAK.search(line.message) if program == KEYCLOAK_PROGRAM else None
    if keycloak:
        return _keycloak(line, keycloak.group(1))
    if program in ("sshd", "sshd-session", "sshd-auth"):
        return _ssh(line)
    if program == "sudo":
        return _sudo(line)
    if program == "su":
        return _su(line)
    if program == "bao":
        return _store(line)
    if program == "step-ca":
        return _authority(line)
    return None


@dataclass(frozen=True)
class Burst:
    """Failures close together, of one account or from one address."""

    key: str
    events: list[Event]

    @property
    def doors(self) -> list[str]:
        return sorted({event.door for event in self.events})


@dataclass(frozen=True)
class Tally:
    """How many times an account did one thing, on one day."""

    account: str
    door: str
    day: date
    count: int
    first: datetime
    last: datetime
    median: float = 0.0


@dataclass
class Report:
    period: Period
    made: datetime
    settings: Settings
    senders: list[Sender]
    programs: Counter[str]
    recognised: int
    by_account: list[Burst]
    by_source: list[Burst]
    closings: list[Event]
    outside_hours: list[Tally]
    volumes: list[Tally]
    silent: dict[str, list[date]]
    never: list[str]
    emergencies: list[Event]
    root: list[tuple[str, str, date, int]]
    certificates: list[tuple[str, date, int]]
    changes: list[tuple[str, str, int, list[str]]]
    store: list[tuple[str, str, int, int]]

    @property
    def unknown(self) -> list[Sender]:
        return [s for s in self.senders if s.address not in self.settings.hosts]

    @property
    def late(self) -> list[Sender]:
        return [s for s in self.senders if s.late]

    @property
    def unreadable(self) -> list[Sender]:
        return [s for s in self.senders if s.unreadable]

    @property
    def dropping(self) -> list[Sender]:
        return [s for s in self.senders if s.dropped]

    def counts(self) -> dict[str, int]:
        """How many selections each part of the report makes."""
        collection = (
            len(self.silent) + len(self.never) + len(self.late) + len(self.unreadable)
        ) + (len(self.dropping) + len(self.unknown))
        return {
            "failures": len(self.by_account) + len(self.by_source) + len(self.closings),
            "hours": len(self.outside_hours),
            "volumes": len(self.volumes),
            "collection": collection,
            "emergencies": len(self.emergencies),
            "changes": sum(count for _, _, count, _ in self.changes),
        }


def bursts(events: Iterable[Event], key: str, least: int, within: timedelta) -> list[Burst]:
    """Runs of at least `least` failures within `within` of each other, by `key`."""
    grouped: dict[str, list[Event]] = defaultdict(list)
    for event in events:
        value = getattr(event, key)
        if value is not None:
            grouped[value].append(event)
    found = []
    for value, group in sorted(grouped.items()):
        group.sort(key=lambda event: event.time)
        marked = [False] * len(group)
        left, marked_to = 0, -1
        for right, event in enumerate(group):
            while event.time - group[left].time > within:
                left += 1
            if right - left + 1 >= least:
                for index in range(max(left, marked_to + 1), right + 1):
                    marked[index] = True
                marked_to = right
        run: list[Event] = []
        for event, selected in zip(group, marked, strict=True):
            if not selected:
                continue
            if run and event.time - run[-1].time > within:
                found.append(Burst(value, run))
                run = []
            run.append(event)
        if run:
            found.append(Burst(value, run))
    return found


class Tallies:
    """How many times each account did each thing, each day, from first to last."""

    def __init__(self, zone: ZoneInfo) -> None:
        self.zone = zone
        self.held: dict[tuple[str, str, date], list[Any]] = {}

    def add(self, event: Event) -> None:
        if event.account is None:
            return
        day = event.time.astimezone(self.zone).date()
        held = self.held.get((event.account, event.door, day))
        if held is None:
            self.held[(event.account, event.door, day)] = [1, event.time, event.time]
        else:
            held[0] += 1
            held[1] = min(held[1], event.time)
            held[2] = max(held[2], event.time)

    def tallies(self) -> list[Tally]:
        return sorted(
            (Tally(account, door, day, *held) for (account, door, day), held in self.held.items()),
            key=lambda tally: (tally.day, tally.account, tally.door),
        )


def _median_of_others(counts: Sequence[int], count: int) -> float:
    """The median of the sorted `counts` once one `count` among them is set aside."""
    rest = len(counts) - 1
    if rest == 0:
        return 0.0
    left = bisect.bisect_left(counts, count)

    def kept(index: int) -> int:
        return counts[index] if index < left else counts[index + 1]

    middle = rest // 2
    return float(kept(middle)) if rest % 2 else (kept(middle - 1) + kept(middle)) / 2


def unusual_volumes(tallies: Iterable[Tally], settings: Settings) -> list[Tally]:
    """Days on which an account went through one door far more than on its other active days.

    A day is set against the median of the account's other days of activity
    in the period, not of every day: an account that works one day in three
    is not unusual on each of them; one busy on a single day is.
    """
    per_account: dict[tuple[str, str], list[Tally]] = defaultdict(list)
    for tally in tallies:
        per_account[(tally.account, tally.door)].append(tally)
    found = []
    for kept in per_account.values():
        counts = sorted(tally.count for tally in kept)
        for tally in kept:
            if tally.count < settings.volume_least:
                continue
            median = _median_of_others(counts, tally.count)
            if tally.count > settings.volume_factor * median:
                found.append(replace(tally, median=median))
    return sorted(found, key=lambda tally: (tally.day, tally.account, tally.door))


def _silent(
    reading: Reading, settings: Settings, today: date
) -> tuple[dict[str, list[date]], list[str]]:
    silent: dict[str, list[date]] = {}
    never = []
    for address in sorted(settings.hosts):
        sender = reading.senders.get(address)
        if sender is None or sender.first_day is None:
            never.append(address)
            continue
        days = [
            day
            for day in reading.period.days()
            if sender.first_day <= day < today and not sender.lines[day]
        ]
        if days:
            silent[address] = days
    return silent, never


# How far apart sshd's lines about one refused connection may be, and how many
# connections are held before those further back than that are let go.
CONNECTION_LINES = timedelta(minutes=10)
CONNECTIONS_HELD = 4096


class Selecting:
    """What the review keeps of each event it recognises, as it reads.

    Failures, closings and emergencies are kept whole, to be quoted; anything
    that succeeded is counted, so that a month of actions as root costs a
    counter, not a list.
    """

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.recognised = 0
        self.failed: list[Event] = []
        self.closings: list[Event] = []
        self.emergencies: list[Event] = []
        # Refused SSH connections lately seen, by host and connection: sshd may
        # write two lines as it closes one. Pruned as the reading goes on.
        self.refused_connections: dict[tuple[str, str], datetime] = {}
        self.counted = Tallies(settings.zone)
        self.outside = Tallies(settings.zone)
        self.root: Counter[tuple[str, str, date]] = Counter()
        self.certificates: Counter[tuple[str, date]] = Counter()
        self.store: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0, 0])
        self.changes: dict[tuple[str, str], Counter[str]] = defaultdict(Counter)
        # The identity provider names an account by an identifier, and by its
        # name only in some events: the names it gave, by identifier.
        self.names: dict[str, str] = {}

    def add(self, event: Event) -> None:
        self.recognised += 1
        if (
            event.door in PROVIDER_DOORS
            and event.subject
            and event.account not in (None, event.subject)
        ):
            self.names[event.subject] = event.account
        if event.kind == CLOSING:
            self.closings.append(event)
        elif event.kind == CHANGE:
            self.changes[(event.account or UNKNOWN, event.detail)][event.target or UNKNOWN] += 1
        elif event.door == STORE:
            self.store[(event.account or UNKNOWN, event.detail)][0 if event.ok else 1] += 1
            if not event.ok:
                self.failed.append(event)
        elif not event.ok:
            self._failed(event)
        else:
            self._succeeded(event)

    def _failed(self, event: Event) -> None:
        if event.connection is not None:
            connection = (event.sender, event.connection)
            seen = self.refused_connections.get(connection)
            if seen is not None and abs(event.time - seen) <= CONNECTION_LINES:
                return
            self.refused_connections[connection] = event.time
            if len(self.refused_connections) > CONNECTIONS_HELD:
                self.refused_connections = {
                    key: when
                    for key, when in self.refused_connections.items()
                    if abs(event.time - when) <= CONNECTION_LINES
                }
        self.failed.append(event)

    def _succeeded(self, event: Event) -> None:
        settings = self.settings
        day = event.time.astimezone(settings.zone).date()
        if event.door in COUNTED_DOORS:
            self.counted.add(event)
        if event.door in PEOPLE_DOORS and not settings.working(event.time):
            self.outside.add(event)
        if event.door == ROOT:
            self.root[(event.account or UNKNOWN, settings.name_of(event.sender), day)] += 1
        if event.door == AUTHORITY:
            self.certificates[(event.account or UNKNOWN, day)] += 1
        if event.door == SSH and (event.emergency or event.authority in settings.emergency):
            self.emergencies.append(event)

    def name(self, identifier: str) -> str:
        """The name the identity provider gave the account it identifies so, if it did."""
        return self.names.get(identifier, identifier)

    def named(self, event: Event) -> Event:
        """The provider's event, its account named when the period gave the name."""
        if event.door not in PROVIDER_DOORS or not event.account:
            return event
        return replace(event, account=self.name(event.account))

    def named_path(self, target: str) -> str:
        """A resource's path, with the name of the account it is about when the period gave it."""
        parts = target.split("/")
        if len(parts) >= 2 and parts[0] == "users" and parts[1] in self.names:
            parts[1] = self.names[parts[1]]
        return "/".join(parts)


def review(store: Path, settings: Settings, period: Period, made: datetime) -> Report:
    """Read the store's lines of the period, and select."""
    reading = Reading(store, period, settings.late)
    selecting = Selecting(settings)
    for line in reading.lines():
        try:
            event = recognise(line)
            if event is not None:
                selecting.add(event)
            elif (missing := not_kept(line)) is not None:
                reading.senders[line.sender].dropped[missing[0]] += missing[1]
        except (ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError):
            # Whatever a line holds, the review goes on; the line is reported unreadable.
            reading.senders[line.sender].unreadable += 1
    silent, never = _silent(reading, settings, made.date())
    within = settings.failures_within
    failed = [selecting.named(event) for event in selecting.failed]
    return Report(
        period=period,
        made=made,
        settings=settings,
        # Every host the settings name, those that never sent included, then any other.
        senders=sorted(
            [*reading.senders.values()]
            + [Sender(address) for address in settings.hosts if address not in reading.senders],
            key=lambda sender: sender.address,
        ),
        programs=reading.programs,
        recognised=selecting.recognised,
        by_account=bursts(failed, "account", settings.failures, within),
        by_source=bursts(failed, "source", settings.failures, within),
        closings=sorted(
            (selecting.named(event) for event in selecting.closings),
            key=lambda event: event.time,
        ),
        outside_hours=selecting.outside.tallies(),
        volumes=unusual_volumes(selecting.counted.tallies(), settings),
        silent=silent,
        never=never,
        emergencies=selecting.emergencies,
        root=sorted((*key, count) for key, count in selecting.root.items()),
        certificates=sorted((*key, count) for key, count in selecting.certificates.items()),
        changes=sorted(
            (
                selecting.name(actor),
                what,
                sum(targets.values()),
                sorted({selecting.named_path(target) for target in targets}),
            )
            for (actor, what), targets in selecting.changes.items()
        ),
        store=sorted(
            (account, what, ok, refused)
            for (account, what), (ok, refused) in selecting.store.items()
        ),
    )


# The report, in French.

DOOR_LABELS = {
    PROVIDER: "fournisseur d'identité",
    CLIENT: "client du fournisseur d'identité",
    SSH: "SSH",
    DEPOSITS: "dépôt de fichiers",
    ROOT: "root",
    STORE: "coffre à secrets",
    AUTHORITY: "autorité de certification",
}
DAY_LABELS = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")
MONTH_LABELS = (
    "janvier",
    "février",
    "mars",
    "avril",
    "mai",
    "juin",
    "juillet",
    "août",
    "septembre",
    "octobre",
    "novembre",
    "décembre",
)
NONE = "Aucune sélection."
# Characters Markdown or HTML would read as markup.
# What Markdown, HTML or a viewer's link detection could read in a value:
# escaped, every character of it being ASCII punctuation Markdown lets escape.
MARKUP = re.compile(r"([\\`*_~\[\]<>|&:@])|(?<=www)(\.)", re.IGNORECASE)


OPERATIONS = {
    "CREATE": "création",
    "UPDATE": "modification",
    "DELETE": "suppression",
    "ACTION": "action",
}
RESOURCES = {
    "USER": "d'un compte",
    "GROUP": "d'un profil",
    "GROUP_MEMBERSHIP": "de l'appartenance à un profil",
    "CLIENT": "d'un client",
    "CLIENT_SCOPE": "d'une portée de client",
    "REALM": "du domaine",
    "REALM_ROLE_MAPPING": "d'un rôle du domaine",
    "CLIENT_ROLE_MAPPING": "d'un rôle de client",
    "COMPONENT": "d'un composant",
    "USER_FEDERATION_PROVIDER": "d'une source de comptes",
    "AUTH_FLOW": "d'un parcours de connexion",
    "REQUIRED_ACTION": "d'une action demandée",
}


def _change(what: str) -> str:
    """A change made in the identity provider, in words; its own codes when it has no words."""
    operation, _, resource = what.partition(" ")
    if operation in OPERATIONS and resource in RESOURCES:
        return f"{OPERATIONS[operation]} {RESOURCES[resource]}"
    return text(what)


def _who(value: str | None) -> str:
    return "inconnu" if value in (None, UNKNOWN) else text(value)


def text(value: object) -> str:
    """A value taken from a trace, made inert for Markdown and HTML, on one line, bounded."""
    plain = "".join(
        character if character.isprintable() else " " for character in str(value)
    ).strip()
    if len(plain) > LONGEST_VALUE:
        plain = plain[: LONGEST_VALUE - 1] + "…"
    return MARKUP.sub(lambda found: "\\" + found.group(0), plain) if plain else "—"


def _day(day: date) -> str:
    first = "1er" if day.day == 1 else str(day.day)
    return f"{first} {MONTH_LABELS[day.month - 1]} {day.year}"


def _period(period: Period) -> str:
    if period.first == period.last:
        return f"du {_day(period.first)}"
    return f"du {_day(period.first)} au {_day(period.last)}"


def _others(count: int) -> str:
    return f"{count} {'autre' if count == 1 else 'autres'}"


def _when(moment: datetime, zone: ZoneInfo) -> str:
    return moment.astimezone(zone).strftime("%Y-%m-%d %H:%M:%S")


def _table(head: Sequence[str], rows: Iterable[tuple[str, ...]]) -> list[str]:
    return [
        "| " + " | ".join(head) + " |",
        "| " + " | ".join("---" for _ in head) + " |",
        *("| " + " | ".join(row) + " |" for row in rows),
    ]


def _quoted(events: Sequence[Event], settings: Settings) -> list[str]:
    lines = ["", "Premières traces :", ""]
    for event in events[:QUOTED]:
        who = text(event.account) if event.account else "compte inconnu"
        where = f" depuis {text(event.source)}" if event.source else ""
        lines.append(
            f"- {_when(event.time, settings.zone)}, {text(settings.name_of(event.sender))},"
            f" {DOOR_LABELS[event.door]} : {who}{where} ({text(event.detail)})"
        )
    if len(events) > QUOTED:
        others = len(events) - QUOTED
        lines.append(f"- … et {_others(others)}.")
    return lines


def _bursts(title: str, found: list[Burst], settings: Settings) -> list[str]:
    lines = [f"### {title}", ""]
    if not found:
        return [*lines, NONE, ""]
    for burst in found:
        first, last = burst.events[0].time, burst.events[-1].time
        doors = ", ".join(DOOR_LABELS[door] for door in burst.doors)
        lines += [
            f"**{text(burst.key)}** : {len(burst.events)} échecs du "
            f"{_when(first, settings.zone)} au {_when(last, settings.zone)} ({doors}).",
            *_quoted(burst.events, settings),
            "",
        ]
    return lines


def _part_failures(report: Report) -> list[str]:
    settings = report.settings
    minutes = int(settings.failures_within.total_seconds() // 60)
    lines = [
        "## 1. Échecs répétés",
        "",
        f"Règle : au moins {settings.failures} échecs en {minutes} minutes pour un même compte, ou "
        "depuis une même adresse, quelle que soit la porte ; et chaque compte que le fournisseur "
        "d'identité a fermé.",
        "",
        *_bursts("Par compte", report.by_account, settings),
        *_bursts("Par adresse", report.by_source, settings),
        "### Comptes fermés par le fournisseur d'identité",
        "",
    ]
    if not report.closings:
        return [*lines, NONE, ""]
    rows = [
        (
            text(event.account),
            _when(event.time, settings.zone),
            text(event.source),
            text(event.failures or "—"),
        )
        for event in report.closings
    ]
    return [*lines, *_table(("Compte", "Fermé le", "Dernier essai depuis", "Échecs"), rows), ""]


def _working_hours(settings: Settings) -> str:
    days = sorted(settings.working_days)
    if days == list(range(days[0], days[-1] + 1)) and len(days) > 1:
        named = f"du {DAY_LABELS[days[0]]} au {DAY_LABELS[days[-1]]}"
    else:
        named = ", ".join(DAY_LABELS[day] for day in days)
    return f"{named}, de {settings.opens:%H:%M} à {settings.closes:%H:%M} ({settings.zone.key})"


def _part_hours(report: Report) -> list[str]:
    settings = report.settings
    lines = [
        "## 2. Hors des heures de travail",
        "",
        "Règle : toute connexion au fournisseur d'identité, toute connexion SSH d'administration "
        f"et toute action en root en dehors des heures de travail : {_working_hours(settings)}.",
        "",
    ]
    if not report.outside_hours:
        return [*lines, NONE, ""]
    rows = [
        (
            text(tally.account),
            DOOR_LABELS[tally.door],
            tally.day.isoformat(),
            str(tally.count),
            _when(tally.first, settings.zone)[11:],
            _when(tally.last, settings.zone)[11:],
        )
        for tally in report.outside_hours
    ]
    return [*lines, *_table(("Compte", "Porte", "Jour", "Fois", "Première", "Dernière"), rows), ""]


def _decimal(number: float) -> str:
    return f"{number:g}".replace(".", ",")


def _part_volumes(report: Report) -> list[str]:
    settings = report.settings
    lines = [
        "## 3. Volumes inhabituels",
        "",
        f"Règle : un jour où un compte est passé au moins {settings.volume_least} fois par une "
        f"même porte, et plus de {_decimal(settings.volume_factor)} fois autant que lors de ses "
        "autres jours d'activité de la période (leur médiane).",
        "",
    ]
    if not report.volumes:
        return [*lines, NONE, ""]
    rows = [
        (
            text(tally.account),
            DOOR_LABELS[tally.door],
            tally.day.isoformat(),
            str(tally.count),
            _decimal(tally.median),
        )
        for tally in report.volumes
    ]
    headers = ("Compte", "Porte", "Jour", "Fois", "Ses autres jours (médiane)")
    return [*lines, *_table(headers, rows), ""]


def _delay(delay: timedelta) -> str:
    minutes = int(abs(delay).total_seconds() // 60)
    hours, minutes = divmod(minutes, 60)
    spent = f"{hours} h {minutes:02d}" if hours else f"{minutes} min"
    return f"{spent} de retard" if delay > timedelta(0) else f"{spent} d'avance"


def _part_collection(report: Report) -> list[str]:
    settings = report.settings
    minutes = int(settings.late.total_seconds() // 60)
    lines = [
        "## 4. Collecte des traces",
        "",
        "Règle : un hôte de la plateforme qui n'a rien envoyé un jour de la période, depuis "
        f"qu'il envoie ; des traces reçues plus de {minutes} minutes avant ou après l'heure que "
        "leur hôte y a écrite ; des lignes illisibles ; des lignes que le journal d'un hôte dit "
        "n'avoir pas gardées ; un expéditeur que les réglages ne nomment pas.",
        "",
    ]
    if not report.counts()["collection"]:
        return [*lines, NONE, ""]
    for address in report.never:
        lines.append(f"- {text(settings.name_of(address))} ({address}) n'a jamais rien envoyé.")
    for address, days in report.silent.items():
        named = ", ".join(day.isoformat() for day in days)
        lines.append(
            f"- {text(settings.name_of(address))} ({address}) n'a rien envoyé le : {named}."
        )
    for sender in report.late:
        lines.append(
            f"- {text(settings.name_of(sender.address))} : {sender.late} traces hors délai, "
            f"au plus {_delay(sender.latest)}."
        )
    for sender in report.unreadable:
        lines.append(
            f"- {text(settings.name_of(sender.address))} : {sender.unreadable} lignes illisibles."
        )
    for sender in report.dropping:
        for unit, count in sender.dropped.most_common(QUOTED):
            lines.append(
                f"- {text(settings.name_of(sender.address))} : {count} lignes de {text(unit)} "
                "perdues, écrites trop vite pour le journal de l'hôte."
            )
        if (others := len(sender.dropped) - QUOTED) > 0:
            lines.append(f"- {text(settings.name_of(sender.address))} : et {others} autres unités.")
    for sender in report.unknown:
        lines.append(
            f"- {text(sender.address)} n'est pas un hôte des réglages : "
            f"{sum(sender.lines.values())} lignes reçues."
        )
    return [*lines, ""]


def _part_administration(report: Report) -> list[str]:
    settings = report.settings
    lines = [
        "## 5. Actions d'administration à relire",
        "",
        "Ces listes ne sont pas des anomalies : elles disent ce que les comptes privilégiés ont "
        "fait, pour qu'une personne le relise.",
        "",
        "### Connexions avec un certificat d'urgence",
        "",
    ]
    if report.emergencies:
        emergency_rows = [
            (
                _when(event.time, settings.zone),
                text(settings.name_of(event.sender)),
                text(event.account),
                text(event.source),
                text(event.detail),
            )
            for event in report.emergencies
        ]
        lines += [*_table(("Quand", "Hôte", "Compte", "Depuis", "Certificat"), emergency_rows), ""]
    else:
        lines += ["Aucune.", ""]
    lines += ["### Actions en root", ""]
    if report.root:
        root_rows = [
            (text(account), text(host), day.isoformat(), str(count))
            for account, host, day, count in report.root
        ]
        lines += [*_table(("Compte", "Hôte", "Jour", "Actions"), root_rows), ""]
    else:
        lines += ["Aucune.", ""]
    lines += ["### Certificats SSH délivrés par l'autorité", ""]
    if report.certificates:
        certificate_rows = [
            (text(account), day.isoformat(), str(count))
            for account, day, count in report.certificates
        ]
        lines += [*_table(("Certificat", "Jour", "Délivrés"), certificate_rows), ""]
    else:
        lines += ["Aucun.", ""]
    lines += ["### Changements faits dans le fournisseur d'identité", ""]
    if report.changes:
        change_rows = [
            (
                _who(actor),
                _change(what),
                str(count),
                ", ".join(text(target) for target in targets[:QUOTED])
                + (f", … ({_others(len(targets) - QUOTED)})" if len(targets) > QUOTED else ""),
            )
            for actor, what, count, targets in report.changes
        ]
        lines += [*_table(("Fait par", "Changement", "Fois", "Sur"), change_rows), ""]
    else:
        lines += ["Aucun.", ""]
    lines += ["### Usage du coffre à secrets", ""]
    if report.store:
        store_rows = [
            (_who(account), text(what), str(ok), str(refused))
            for account, what, ok, refused in report.store
        ]
        lines += [*_table(("Jeton", "Demande", "Servies", "Refusées"), store_rows), ""]
    else:
        lines += ["Aucun.", ""]
    return lines


def _part_read(report: Report) -> list[str]:
    settings = report.settings
    rows = [
        (
            text(settings.name_of(sender.address)),
            text(sender.address),
            _day(sender.first_day) if sender.first_day else "jamais",
            str(sum(1 for count in sender.lines.values() if count)),
            str(sum(sender.lines.values())),
            str(sender.copies),
        )
        for sender in report.senders
    ]
    programs = ", ".join(
        f"{text(program)} ({count})" for program, count in report.programs.most_common(12)
    )
    total = sum(report.programs.values())
    return [
        "## Ce qui a été lu",
        "",
        f"Les traces que le collecteur a reçues {_period(report.period)}"
        f"{'' if report.period.first == report.period.last else ' inclus'}, jours comptés en UTC à "
        "son horloge. Les heures de ce "
        f"rapport sont données dans le fuseau {settings.zone.key}.",
        "",
        *_table(
            ("Hôte", "Adresse", "Envoie depuis", "Jours reçus", "Lignes", "Copies écartées"), rows
        ),
        "",
        f"{total} traces lues une fois chacune ; {report.recognised} reconnues comme un accès, un "
        "échec ou un changement.",
        "",
        f"Programmes les plus présents : {programs or 'aucun'}.",
        "",
    ]


def _nothing_received(report: Report) -> list[str]:
    """A period without a single trace says so: its empty selections prove nothing."""
    if sum(report.programs.values()) or report.unreadable or report.unknown:
        return []
    started = [sender.first_day for sender in report.senders if sender.first_day]
    since = (
        f" : le collecteur en reçoit depuis le {_day(min(started))}"
        if started and min(started) > report.period.last
        else ""
    )
    return [
        f"**Aucune trace reçue pendant cette période{since}.** Les sélections vides ci-dessous ne "
        "disent donc pas que tout était normal.",
        "",
    ]


def render_markdown(report: Report) -> str:
    counts = report.counts()
    summary = [
        ("Échecs répétés", str(counts["failures"])),
        ("Hors des heures de travail", str(counts["hours"])),
        ("Volumes inhabituels", str(counts["volumes"])),
        ("Collecte des traces", str(counts["collection"])),
        ("Connexions avec un certificat d'urgence", str(counts["emergencies"])),
        ("Changements faits dans le fournisseur d'identité", str(counts["changes"])),
    ]
    made = report.made.astimezone(report.settings.zone)
    lines = [
        f"# Contrôle des traces {_period(report.period)}",
        "",
        f"Rapport écrit le {_day(made.date())} à {made:%H:%M} par le contrôle périodique des "
        f"traces, sur le collecteur {text(report.settings.collector)}. Un programme a sélectionné "
        "ce qui suit ; un contrôleur des traces (profil « Contrôleur des traces ») le relit et "
        "signe la dernière partie.",
        "",
        "## En bref",
        "",
        *_table(("Contrôle", "Sélections"), summary),
        "",
        *_nothing_received(report),
        *_part_failures(report),
        *_part_hours(report),
        *_part_volumes(report),
        *_part_collection(report),
        *_part_administration(report),
        *_part_read(report),
        "## Relecture",
        "",
        "Relu par :",
        "",
        "Le :",
        "",
        "Observations et suites données :",
        "",
        "Signature :",
        "",
    ]
    return "\n".join(lines)


def _event_json(event: Event, settings: Settings) -> dict[str, Any]:
    return {
        "time": event.time.isoformat(),
        "host": settings.name_of(event.sender),
        "door": event.door,
        "ok": event.ok,
        "account": event.account,
        "source": event.source,
        "detail": event.detail,
    }


def _tally(tally: Tally) -> dict[str, Any]:
    return {
        "account": tally.account,
        "door": tally.door,
        "day": tally.day.isoformat(),
        "count": tally.count,
        "first": tally.first.isoformat(),
        "last": tally.last.isoformat(),
        "median": tally.median,
    }


def render_json(report: Report) -> str:
    settings = report.settings

    def burst(found: Burst) -> dict[str, Any]:
        return {
            "key": found.key,
            "count": len(found.events),
            "doors": found.doors,
            "first": found.events[0].time.isoformat(),
            "last": found.events[-1].time.isoformat(),
            "quoted": [_event_json(event, settings) for event in found.events[:QUOTED]],
        }

    document = {
        "period": {
            "first": report.period.first.isoformat(),
            "last": report.period.last.isoformat(),
        },
        "made": report.made.isoformat(),
        "collector": settings.collector,
        "selected": report.counts(),
        "failures": {
            "by_account": [burst(found) for found in report.by_account],
            "by_source": [burst(found) for found in report.by_source],
            "closed": [_event_json(event, settings) for event in report.closings],
        },
        "outside_hours": [_tally(tally) for tally in report.outside_hours],
        "volumes": [_tally(tally) for tally in report.volumes],
        "collection": {
            "never": report.never,
            "silent": {
                address: [day.isoformat() for day in days]
                for address, days in report.silent.items()
            },
            "late": {sender.address: sender.late for sender in report.late},
            "unreadable": {sender.address: sender.unreadable for sender in report.unreadable},
            "dropped": {sender.address: dict(sender.dropped) for sender in report.dropping},
            "unknown": [sender.address for sender in report.unknown],
        },
        "administration": {
            "emergencies": [_event_json(event, settings) for event in report.emergencies],
            "root": [
                {"account": account, "host": host, "day": day.isoformat(), "count": count}
                for account, host, day, count in report.root
            ],
            "certificates": [
                {"certificate": account, "day": day.isoformat(), "count": count}
                for account, day, count in report.certificates
            ],
            "changes": [
                {"by": actor, "change": what, "count": count, "on": targets}
                for actor, what, count, targets in report.changes
            ],
            "store": [
                {"token": account, "request": what, "served": ok, "refused": refused}
                for account, what, ok, refused in report.store
            ],
        },
        "read": {
            sender.address: {
                "days": sum(1 for count in sender.lines.values() if count),
                "lines": sum(sender.lines.values()),
                "copies": sender.copies,
            }
            for sender in report.senders
        },
        "programs": dict(report.programs.most_common()),
        "recognised": report.recognised,
    }
    return json.dumps(document, ensure_ascii=True, indent=2, sort_keys=True) + "\n"


def _write(path: Path, content: str) -> None:
    """Write `content` whole, readable by its owner alone, or leave what was there."""
    partial = path.with_name(f".{path.name}.partial")
    descriptor = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as file:
            file.write(content)
        partial.replace(path)
    finally:
        partial.unlink(missing_ok=True)


# Where reports are filed, under the store of reviews: those the schedule
# wrote, and those an operator asked for. Each holds a folder per day of
# writing, which the purge drops after the traces' retention.
SCHEDULED = "scheduled"
ASKED = "asked"
REPORT_NAME = re.compile(r"^(\d{4}-\d{2}-\d{2})_(\d{4}-\d{2}-\d{2})\.json$")


def write_report(report: Report, reports: Path, kind: str) -> list[Path]:
    """File the report among those of its kind: `<kind>/<first day>/<first>_<last>`.

    Under the first day of its period, so that the purge drops it no later
    than the oldest trace it quotes.
    """
    folder = reports / kind / report.period.first.isoformat()
    # Every level its owner's alone, whatever the mask of who runs it.
    for level in (reports, folder.parent, folder):
        level.mkdir(mode=0o700, exist_ok=True)
        level.chmod(0o700)
    stem = f"{report.period.first}_{report.period.last}"
    written = []
    for suffix, content in ((".md", render_markdown(report)), (".json", render_json(report))):
        path = folder / f"{stem}{suffix}"
        _write(path, content)
        written.append(path)
    return written


def last_reported(reports: Path) -> date | None:
    """The last day of reception the schedule has reported on, if it has."""
    found = [
        date.fromisoformat(match.group(2))
        for path in (reports / SCHEDULED).glob("*/*.json")
        if (match := REPORT_NAME.match(path.name))
    ]
    return max(found, default=None)


def due_periods(every: str, today: date, reported: date | None) -> list[Period]:
    """The periods the schedule owes a report on, oldest first.

    The last whole period, and every one before it that ends after the last day
    already reported, so that a collector that was down misses none: no day
    falls between two reports. None when that period is reported already.
    """
    due: list[Period] = []
    period = previous_period(every, today)
    while reported is None or period.last > reported:
        if (today - period.first).days > LONGEST_PERIOD:
            break
        due.insert(0, period)
        if reported is None:
            break
        period = previous_period(every, period.first)
    return due


def _day_argument(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"{value!r} is not a day (YYYY-MM-DD)") from error


def _arguments(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument(
        "--check", action="store_true", help="check the settings given on standard input, and stop"
    )
    which.add_argument("--every", choices=EVERY, help="report on every whole week or month due")
    which.add_argument("--first", type=_day_argument, help="first day of reception to report on")
    parser.add_argument("--last", type=_day_argument, help="last day, with --first")
    arguments = parser.parse_args(argv)
    if (arguments.first is None) != (arguments.last is None):
        parser.error("--first and --last go together")
    return arguments


def main(argv: Sequence[str] | None = None) -> int:
    arguments = _arguments(argv)
    os.umask(0o077)
    made = datetime.now(UTC)
    try:
        settings = parse_settings(sys.stdin.read()) if arguments.check else load_settings()
        if arguments.check:
            print(
                f"the traces of {len(settings.hosts)} hosts are reviewed on {settings.collector}; "
                f"working hours {settings.opens:%H:%M} to {settings.closes:%H:%M}, "
                f"{settings.zone.key}"
            )
            return 0
        if arguments.every:
            periods = due_periods(arguments.every, made.date(), last_reported(settings.reports))
            kind = SCHEDULED
        else:
            periods = [asked_period(arguments.first, arguments.last, made.date())]
            kind = ASKED
    except (SettingsError, PeriodError) as error:
        print(error, file=sys.stderr)
        return 2
    if not settings.store.is_dir():
        print(f"no trace store at {settings.store}", file=sys.stderr)
        return 2
    if not periods:
        reported = last_reported(settings.reports)
        print(f"nothing due: the traces received up to {reported} are reported")
    for period in periods:
        report = review(settings.store, settings, period, made)
        written = write_report(report, settings.reports, kind)
        selected = sum(report.counts().values())
        print(
            f"traces received {period.first} to {period.last}: {selected} selected, "
            f"report written to {written[0]}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
