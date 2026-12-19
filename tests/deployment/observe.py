#!/usr/bin/env python3
"""What this machine can reach, what it has loaded and what it serves, as JSON.

Runs on the observed machine with nothing but the standard library, and changes
nothing there. A connection attempt ends in one of:

- `open`: something accepted the connection;
- `refused`: the other end answered that nothing listens there, so the packet
  went through;
- `filtered`: no answer at all, the packet was dropped on the way;
- `denied`: this machine refused to send it;
- `unreachable`: no route, or a router said so.

A TLS offer made to a listening port ends in `accepted`, `refused`, or
`not offered` when this machine's own TLS library would not send it. A host
that holds a certificate shows it with each offer, so that a service which
asks for one refuses an offer for what is offered, not for who offers it.

A TLS session opened with a service ends in `kept`, `ended` when the service
closed it, or `unanswered`. A database judges who comes in once they said
which account they want: the session goes that far, and no further.

Each host knocks at the database of every zone, with its own certificate, as
each account there is: what it is answered says who comes in, and from where.

A service may be restarting just as it is questioned (its certificate was
renewed, for one). It is then questioned again: a refusal counts only from a
service that was answering before and after, and a port is said to speak
neither TLS nor SSH only when something took the connection there.

A secret is looked for on the host's disks by its content, which never leaves
the host: only the names of the files that hold it are reported. The search
first has to find a file planted for it: a search that finds nothing proves
nothing unless it can find something.

Signing in is tried at the identity provider, on its own host, with two
made-up people who hold no entitlement: they are made for the trial, with a
client that asks for everything a client can, and removed when it ends. Their
passwords and the seed of their codes are drawn here and never leave the host.

Who may administer the host is read from sshd's own account of its settings
and from sudo's, account by account: nothing is tried here. The tries are made
before, from an administrator's workstation (`access.py`); the collector shows
what they left in the trace store and in the store of sessions.

A host that saves its state runs one backup more, once the line it just wrote
is in the trace store: what reached the storage since must not show that line,
which the trace store shows in the clear, and which the same backup shows once
restored. Before that run, a repository older than the month before is planted
on the storage with the host's own key: the run must delete it.
"""

from __future__ import annotations

import base64
import email
import email.policy
import errno
import grp
import gzip
import hashlib
import hmac
import html
import http.client
import http.cookiejar
import json
import os
import pwd
import re
import secrets
import socket
import ssl
import stat
import string
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import warnings
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, NamedTuple

TABLE = ["nft", "list", "table", "inet", "eds_blueprint"]
# The longest a backup run, or a question to the backup tool, is waited for.
BACKUP_SECONDS = 600
# Where a backup is restored for a look: on disk, not in memory.
REHEARSAL_PARENT = "/var/tmp"  # noqa: S108 - tempfile makes a directory of its own there
AT_BOOT = ["systemctl", "is-enabled", "nftables.service"]
RULESET_FILE = Path("/etc/nftables.conf")
LISTENERS = ["ss", "--no-header", "--listening", "--tcp", "--numeric"]
# The same, each socket with the service it belongs to.
LISTENING_SERVICES = [*LISTENERS, "--cgroup"]
MAIN_PROCESS = ["systemctl", "show", "--property=MainPID", "--value"]
FILESYSTEM_OF = ["findmnt", "--noheadings", "--output", "FSTYPE", "--target"]
# Filesystems the kernel makes up or keeps in memory: nothing there outlives a restart.
VOLATILE = (
    "autofs",
    "binfmt_misc",
    "bpf",
    "cgroup",
    "cgroup2",
    "configfs",
    "debugfs",
    "devpts",
    "devtmpfs",
    "efivarfs",
    "fusectl",
    "hugetlbfs",
    "mqueue",
    "nsfs",
    "proc",
    "pstore",
    "ramfs",
    "rpc_pipefs",
    "securityfs",
    "selinuxfs",
    "sysfs",
    "tmpfs",
    "tracefs",
)
# The shortest secret looked for on disk: a shorter one is found by chance.
SHORTEST_SECRET = 16
# How many of the files that hold a secret are named.
NAMED_FILES = 10
# A directory on disk in which a file is planted for the search to find.
ON_DISK = "/var/tmp"  # noqa: S108 - a file of its own, made there under a name nobody chose
ACCOUNTS = ["passwd", "--status", "--all"]
JOURNAL_OLDEST = ["journalctl", "--lines=+1", "--output=json", "--no-pager"]
JOURNAL_SETTINGS = ["systemd-analyze", "cat-config", "systemd/journald.conf"]
# How far back from its end a day of traces is searched for a line just written.
RECENT_BYTES = 8 * 1024 * 1024
ANY_ADDRESS = {"0.0.0.0": "127.0.0.1", "*": "127.0.0.1", "::": "::1"}  # noqa: S104 - read, not bound
# How many times in all a service that may be restarting is questioned, and how far apart.
ATTEMPTS = 3
PAUSE_SECONDS = 1.0
# How PostgreSQL names its protocol: it takes TLS at once from who says so (its version 17).
POSTGRESQL = "postgresql"
# The version of the protocol a client asks for, 3.0, and the answer that lets it in.
PROTOCOL_3 = 196608
LET_IN = struct.pack("!cII", b"R", 8, 0)
# The longest refusal read.
REFUSAL_BYTES = 4096
# Reasons OpenSSL gives when it is this machine that will not make the offer.
NOT_OFFERED = ("NO_PROTOCOLS_AVAILABLE", "NO_CIPHERS_AVAILABLE", "NO_SUITABLE_GROUPS")

# A request to administer the identity provider, signed as deployment signs it.
SIGNED = ["step", "crypto", "jwt", "sign", "--subtle"]
# How long the identity provider is given to answer: it hashes a password on purpose slowly.
PROVIDER_SECONDS = 20
# How long the hospital's mail relay may take to say whether it would take a message: it is
# asked ten things, and given up on when one of them takes it half a minute.
RELAY_SECONDS = 360
OK, CREATED, NO_CONTENT, BAD_REQUEST, UNAUTHORIZED = 200, 201, 204, 400, 401
# What a trial makes at the identity provider is named so, and nothing else is.
MADE_UP = re.compile(r"proof-[0-9a-f]{12}(-[a-z]+)?")
# Where the trial's client has a browser sent back: nowhere.
BACK = "https://proof.invalid/back"
FORM = re.compile(r'<form[^>]*\baction="([^"]+)"')
FIELD = re.compile(r'<input[^>]*\bname="([^"]+)"')
# What a form of the provider asks for, by a field only that form has.
ASKED = {
    "otp": "code",
    "totp": "enrolment",
    "password-new": "renewal",
    "password": "password",
}
REDIRECTS = 5
KINDS = {
    "upper": string.ascii_uppercase,
    "lower": string.ascii_lowercase,
    "digit": string.digits,
    "special": "-_.:+=",
}
CODE_DIGESTS = {
    "HmacSHA1": hashlib.sha1,
    "HmacSHA256": hashlib.sha256,
    "HmacSHA512": hashlib.sha512,
}
# Two failures less than a second apart close an account whatever their number:
# the provider takes them for a machine's.
BETWEEN_FAILURES_SECONDS = 1.2
DATABASE = [
    "runuser",
    "--user=postgres",
    "--",
    "psql",
    "--no-psqlrc",
    "--quiet",
    "--tuples-only",
    "--no-align",
    "--field-separator=|",
]
SIGNING_IN = "select rolname, rolpassword is not null from pg_authid where rolcanlogin order by 1;"
WAYS_IN = (
    "select type, array_to_string(database, ','), array_to_string(user_name, ','), "
    "coalesce(address, ''), coalesce(auth_method, error) "
    "from pg_hba_file_rules order by line_number;"
)
# Every account of the server but PostgreSQL's own groups, and who may act as another.
EVERY_ACCOUNT = (
    "select rolname, rolsuper, rolpassword is not null from pg_authid "
    "where rolname !~ '^pg_' order by 1;"
)
ACTING_AS = (
    "select member::regrole::text, roleid::regrole::text from pg_auth_members "
    "where member::regrole::text !~ '^pg_' order by 1, 2;"
)
HELD_DATABASES = "select datname from pg_database where not datistemplate order by 1;"
HELD_SCHEMAS = (
    "select nspname from pg_namespace where nspname !~ '^pg_' "
    "and nspname not in ('information_schema', 'public') order by 1;"
)
# Who may write in the tables of a database, the server's administrator aside.
WRITING = (
    "select distinct rolname, nspname from pg_roles cross join pg_class "
    "join pg_namespace on pg_namespace.oid = relnamespace "
    "where not rolsuper and rolname !~ '^pg_' and relkind in ('r', 'p') "
    "and nspname !~ '^pg_' and nspname <> 'information_schema' "
    "and has_table_privilege(pg_roles.oid, pg_class.oid, 'insert, update, delete, truncate') "
    "order by 1, 2;"
)
LINKS = (
    "select 'server', srvname from pg_foreign_server "
    "union all select 'subscription', subname from pg_subscription "
    "union all select 'extension', extname from pg_extension where extname <> 'plpgsql' "
    "order by 1, 2;"
)
WORKSPACES = r"select nspname::text from pg_namespace where nspname ~ '^s_[a-z0-9_]+$' order by 1"
TABLES_OF = (
    "select relname::text from pg_class "
    "where relnamespace = to_regnamespace(%s) and relkind = 'r' order by 1"
)
# Whoever may read that table, and neither administers the server, nor made it, nor only lends
# its members the right to.
READ_BY = (
    "select rolname::text from pg_roles where not rolsuper and rolname !~ '^(pg_|eds_p_)' "
    "and has_table_privilege(oid, to_regclass(%(table)s), 'select') and oid <> "
    "(select relowner from pg_class where oid = to_regclass(%(table)s)) order by 1"
)
# Of the people found in a workspace, those its project may no longer have and those who bear the
# warehouse's own pseudonym; and who left the warehouse since the project was last copied.
KNOWN_OF_A_PROJECT = (
    "with known as (select local_id, warehouse_id, left_at from project.person "
    "join project.project using (project_id) where slug = '{slug}' and closed_at is null) "
    "select (select count(*) from unnest(array[{numbers}]::integer[]) as here "
    "where not exists (select from known join omop.person on person_id = warehouse_id "
    "where local_id = here and left_at is null)), "
    "(select count(*) from core.person where pseudonym = any(array[{pseudonyms}]::bytea[])), "
    "(select count(*) from known "
    "where not exists (select from omop.person where person_id = warehouse_id));"
)
# Which vocabulary the OMOP tables were worked out with, and what it gives them.
APPLIED = "select encode(archive, 'hex'), coalesce(encode(map, 'hex'), '') from core.vocabulary;"
GIVEN_MEANING = (
    "select (select count(*) from omop.concept), "
    "(select count(*) from omop.source_to_concept_map), "
    "(select count(*) from omop.person "
    "where gender_concept_id = 0 and gender_source_value in ('h', 'f'));"
)
# Who has deposited what the warehouse holds.
SOURCES = "select distinct source from core.deposit"
# The pseudonyms the nominative zone has forgotten, and those the warehouse still holds.
FORGOTTEN = "select encode(pseudonym, 'hex') from correspondence.forgotten"
STILL_HELD = (
    "with gone as (select decode(given, 'hex') as pseudonym from unnest(%s::text[]) as given) "
    "select (select count(*) from core.person join gone using (pseudonym)) "
    "+ (select count(*) from core.stay join gone using (pseudonym))"
)
# The pseudonyms that have left the warehouse, and those the nominative zone still holds.
GONE = "select encode(pseudonym, 'hex') from core.gone"
STILL_KNOWN = (
    "with gone as (select decode(given, 'hex') as pseudonym from unnest(%s::text[]) as given) "
    "select (select count(*) from correspondence.person join gone using (pseudonym)) "
    "+ (select count(*) from correspondence.stay join gone using (pseudonym)) "
    "+ (select count(*) from correspondence.professional join gone using (pseudonym))"
)
# Those who had the use of their data restricted; how many of them the warehouse
# keeps, and how many it still shows to studies.
RESTRICTED = "select encode(given, 'hex') from correspondence.withheld() as given"
KEPT_AND_SHOWN = (
    "select count(*), count(shown.person_id) from core.person as kept "
    "left join omop.person as shown using (person_id) "
    "where encode(kept.pseudonym, 'hex') = any(%s::text[])"
)
# The last night's run, and the rows it should have destroyed.
LAST_PURGE = (
    "select extract(epoch from now() - purged_at)::float8, kept_from::text from core.purge "
    "order by purge_id desc limit 1"
)
PAST_RETENTION = """
select
    (select count(*) from core.patient where date_recueil < held.day)
    + (select count(*) from core.sejour where date_debut < held.day)
    + (select count(*) from core.passage where date_debut < held.day)
    + (select count(*) from core.diagnostic where date_recueil < held.day)
    + (select count(*) from core.acte where date_acte < held.day)
    + (select count(*) from core.biologie where date_prelevement < held.day)
    + (select count(*) from core.mesure where date_mesure < held.day)
    + (select count(*) from core.prescription where date_prescription < held.day)
    + (select count(*) from core.administration where date_debut < held.day)
    + (select count(*) from core.patient join core.deposit using (deposit_id)
        where deposit.kept_until < current_date - 2)
from (select %s::date as day) as held
"""
# How many times that is asked before it is told, and how far apart.
ASKED_AGAIN, APART_SECONDS = 3, 10.0
# How a machine mounts the files of another.
SHARED = ("9p", "ceph", "cifs", "fuse.glusterfs", "fuse.sshfs", "lustre", "nfs", "nfs4", "smb3")
# The service of the intake zone, and what is asked of systemd about it.
INTAKE_UNITS = (
    "eds-blueprint-deposits.service",
    "eds-blueprint-intake-take.service",
    "eds-blueprint-intake-take.timer",
    "eds-blueprint-intake-load.service",
    "eds-blueprint-intake-retention.service",
    "eds-blueprint-intake-retention.timer",
)
UNIT_STATE = [
    "systemctl",
    "show",
    "--property=ActiveState,UnitFileState,Result,User,CapabilityBoundingSet,PrivateNetwork",
]
STORED = (
    "select credential_data, secret_data from credential "
    "where type = 'password' and user_id = :'person';"
)
# What a source of people holds for the password it reads the directory with.
CREDENTIALS = (
    "select config.value from component_config config "
    "join component on component.id = config.component_id "
    "where component.provider_type = :'storage' and config.name = 'bindCredential';"
)
# A value the provider reads from its vault when it needs it, not the value itself.
VAULT_REFERENCE = re.compile(r"\$\{vault\.[A-Za-z0-9_.-]+\}")
SESSIONS = (
    "select ssl, coalesce(client_dn, '') from pg_stat_ssl join pg_stat_activity using (pid) "
    "where usename = :'account';"
)

type Configure = Callable[[ssl.SSLContext], None]
# A certificate and its key, by their paths: who makes an offer.
type Identity = tuple[str, str]


def settled[Answer](ask: Callable[[], Answer], sound: Callable[[Answer], bool]) -> Answer:
    """What a service answers once the answer is sound; failing that, what it answered last."""
    answer = ask()
    for _ in range(ATTEMPTS - 1):
        if sound(answer):
            break
        time.sleep(PAUSE_SECONDS)
        answer = ask()
    return answer


def attempt(address: str, port: int, timeout: float) -> str:
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as connection:
        connection.settimeout(timeout)
        try:
            connection.connect((address, port))
        except TimeoutError:
            return "filtered"
        except ConnectionRefusedError:
            return "refused"
        except PermissionError:
            return "denied"
        except OSError as error:
            if error.errno in (errno.EHOSTUNREACH, errno.ENETUNREACH):
                return "unreachable"
            raise
    return "open"


def output_of(command: list[str]) -> str | None:
    """The command's output, or None when it is absent or fails."""
    try:
        done = subprocess.run(  # noqa: S603 - fixed commands, listed above
            command, capture_output=True, text=True, check=False
        )
    except FileNotFoundError:
        return None
    return done.stdout if done.returncode == 0 else None


def accounts() -> list[dict[str, Any]]:
    """Every local account: its number, and the state of its password (`L` is locked)."""
    states = dict(line.split()[:2] for line in (output_of(ACCOUNTS) or "").splitlines())
    listed = []
    for line in Path("/etc/passwd").read_text().splitlines():
        name, _, number = line.split(":")[:3]
        listed.append({"name": name, "uid": int(number), "password": states.get(name)})
    return listed


def listening() -> list[tuple[str, int]]:
    """The TCP sockets listening beyond the loopback, by the address to reach them at."""
    found = set()
    for line in (output_of(LISTENERS) or "").splitlines():
        local, _, port = line.split()[3].rpartition(":")
        # An IPv4 address a service listens on through an IPv6 socket is that IPv4 address.
        address = local.strip("[]").partition("%")[0].removeprefix("::ffff:")
        if address.startswith("127.") or address == "::1":
            continue
        found.add((ANY_ADDRESS.get(address, address), int(port)))
    return sorted(found)


def unverified(
    configure: Configure | None, identity: Identity | None, speaking: str | None
) -> ssl.SSLContext:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    if configure is not None:
        configure(context)
    if identity is not None:
        context.load_cert_chain(*identity)
    if speaking is not None:
        context.set_alpn_protocols([speaking])
    return context


def shake(
    target: tuple[str, int],
    timeout: float,
    identity: Identity | None,
    configure: Configure | None = None,
    speaking: str | None = None,
) -> Any:
    """One TLS handshake: what was negotiated, or how the offer ended."""
    try:
        context = unverified(configure, identity, speaking)
    except (ssl.SSLError, ValueError, OSError) as error:
        return {"outcome": "not offered", "detail": str(error)}
    try:
        with (
            socket.create_connection(target, timeout=timeout) as raw,
            # Old protocols are offered on purpose, to show that the services refuse them.
            context.wrap_socket(raw) as secured,
        ):
            suite = secured.cipher()
            return {
                "outcome": "accepted",
                "protocol": secured.version(),
                "suite": suite[0] if suite else None,
                "chain": [
                    ssl.DER_cert_to_PEM_cert(certificate)
                    for certificate in secured.get_unverified_chain()
                ],
            }
    except ssl.SSLError as error:
        not_offered = any(reason in str(error) for reason in NOT_OFFERED)
        return {"outcome": "not offered" if not_offered else "refused", "detail": str(error)}
    except OSError as error:
        return {"outcome": "refused", "detail": str(error)}


def old_protocols(context: ssl.SSLContext) -> None:
    context.set_ciphers("ALL:@SECLEVEL=0")
    context.minimum_version = ssl.TLSVersion.TLSv1
    context.maximum_version = ssl.TLSVersion.TLSv1_1


def tls12(suites: str | None = None) -> Configure:
    def configure(context: ssl.SSLContext) -> None:
        context.maximum_version = ssl.TLSVersion.TLSv1_2
        if suites is not None:
            context.set_ciphers(suites)

    return configure


def group(name: str) -> Configure:
    return lambda context: context.set_ecdh_curve(name)


def greeting(target: tuple[str, int], timeout: float) -> str | None:
    """What the listener says first to a client that says nothing; None when none is there."""
    try:
        with socket.create_connection(target, timeout=timeout) as raw:
            try:
                return raw.recv(64).decode("ascii", errors="replace")
            except TimeoutError:
                return ""
    except OSError:
        return None


def questioned(
    target: tuple[str, int], timeout: float, probe: dict[str, Any], identity: Identity | None
) -> dict[str, Any]:
    """One questioning of a listening port: what it speaks and, for TLS, what it accepts."""
    seen: dict[str, Any] = {"address": target[0], "port": target[1]}
    speaking = None
    default = shake(target, timeout, identity)
    if default["outcome"] != "accepted":
        first = greeting(target, timeout)
        if first is not None and first.startswith("SSH-2.0"):
            return seen | {"speaks": "ssh", "said": first}
        speaking = POSTGRESQL
        default = shake(target, timeout, identity, speaking=speaking)
        if default["outcome"] != "accepted":
            return seen | {"speaks": "other", "said": first}

    def offered(configure: Configure | None) -> Any:
        return shake(target, timeout, identity, configure, speaking)

    offers = {
        "tls12": offered(tls12()),
        "old_protocols": offered(old_protocols),
        "outside_policy": offered(tls12(probe["outside_tls12"])),
        "groups": {name: offered(group(name))["outcome"] for name in probe["groups"]},
    }
    # Whether the service still answers as it first did: its refusals are its own.
    steady = offered(None)["outcome"] == "accepted"
    return seen | {"speaks": "tls", "default": default, "steady": steady} | offers


def answered_throughout(seen: dict[str, Any]) -> bool:
    """Whether the service was there for the whole of one questioning."""
    return bool(seen["steady"]) if seen["speaks"] == "tls" else seen["said"] is not None


def listener(
    target: tuple[str, int], timeout: float, probe: dict[str, Any], identity: Identity | None
) -> dict[str, Any]:
    """What a listening port speaks, and, for TLS, what it accepts."""
    return settled(lambda: questioned(target, timeout, probe, identity), answered_throughout)


def held_identity(pki: dict[str, Any] | None) -> Identity | None:
    """The certificate this host holds and its key, when it has both."""
    if pki is None:
        return None
    held = (pki["certificate"], pki["key"])
    return held if all(Path(file).is_file() for file in held) else None


def ask(context: ssl.SSLContext, authority: tuple[str, int], method: str, path: str) -> Any:
    """The status the authority answers with, or how the exchange failed."""
    connection = http.client.HTTPSConnection(*authority, context=context, timeout=5)
    try:
        connection.request(method, path, headers={"Content-Length": "0"})
        return {"status": connection.getresponse().status}
    except (ssl.SSLError, OSError) as error:
        return {"error": str(error)}
    finally:
        connection.close()


def trusting(root: str, certificate: str | None = None, key: str | None = None) -> ssl.SSLContext:
    """A client that checks a service against the site's root, with or without a certificate."""
    context = ssl.create_default_context(cafile=root)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    if certificate is not None:
        context.load_cert_chain(certificate, key)
    return context


def opening(wanted: dict[str, str]) -> bytes:
    """What a client of PostgreSQL says first: the account and the database it wants."""
    said = "".join(
        f"{name}\0{value}\0"
        for name, value in (("user", wanted["account"]), ("database", wanted["database"]))
    )
    body = struct.pack("!I", PROTOCOL_3) + said.encode() + b"\0"
    return struct.pack("!I", len(body) + 4) + body


def answered(secured: ssl.SSLSocket) -> dict[str, str]:
    """Whether a database let in who just said which account they want."""
    said = secured.recv(REFUSAL_BYTES)
    if said.startswith(LET_IN):
        return {"outcome": "kept"}
    if not said.startswith(b"E"):
        return {"outcome": "ended", "detail": "asks for something else" if said else "closed"}
    # Its fields, each a letter and a text: `C` is the kind of refusal, `M` its words.
    fields = {part[:1]: part[1:].decode(errors="replace") for part in said[5:].split(b"\0")}
    return {"outcome": "ended", "kind": fields.get(b"C", ""), "detail": fields.get(b"M", "")}


def session(
    context: ssl.SSLContext,
    target: tuple[str, int],
    timeout: float,
    wanted: dict[str, str] | None = None,
) -> dict[str, str]:
    """Whether a service keeps a TLS session with this caller.

    Under TLS 1.3 a service judges the caller's certificate once the caller's
    side of the handshake is over: its refusal comes as an alert on the first
    read. A service that keeps the session says nothing, or speaks first. A
    database is told which account of which database is `wanted`.

    A caller turned away says whether it was while the session opened, or once
    it believed it open.
    """
    if wanted is not None:
        context.set_alpn_protocols([POSTGRESQL])
    turned_away = "opening"
    try:
        with (
            socket.create_connection(target, timeout=timeout) as raw,
            context.wrap_socket(raw, server_hostname=target[0]) as secured,
        ):
            turned_away = "open"
            if wanted is not None:
                secured.sendall(opening(wanted))
                return answered(secured)
            try:
                said = secured.recv(1)
            except TimeoutError:
                return {"outcome": "kept"}
            return {"outcome": "kept"} if said else {"outcome": "ended", "detail": "closed"}
    except TimeoutError:
        return {"outcome": "unanswered", "detail": "no answer"}
    except (ssl.SSLError, OSError) as error:
        return {"outcome": "ended", "detail": str(error), "while": turned_away}


def unit_state(unit: str) -> dict[str, str]:
    """Whether a systemd unit starts at boot, runs now, and how its last run ended."""
    show = ["systemctl", "show", unit, "--property=Result", "--value"]
    return {
        "enabled": (output_of(["systemctl", "is-enabled", unit]) or "").strip(),
        "active": (output_of(["systemctl", "is-active", unit]) or "").strip(),
        "result": (output_of(show) or "").strip(),
    }


def certificate_state(pki: dict[str, Any], timeout: float) -> dict[str, Any]:
    """The host's certificate and its renewal; what services ask of a caller before serving it."""
    authority = (pki["authority"][0], int(pki["authority"][1]))
    held = Path(pki["certificate"])
    timer = unit_state(pki["timer"])
    state: dict[str, Any] = {
        # How old it is, is judged as of now, and not of when the proofs are read.
        "read_at": datetime.now(UTC).isoformat(),
        "certificate": held.read_text() if held.is_file() else None,
        "root": Path(pki["root"]).read_text() if Path(pki["root"]).is_file() else None,
        "timer_enabled": timer["enabled"],
        "timer_active": timer["active"],
        "last_renewal": unit_state(pki["service"])["result"],
    }
    if state["certificate"] is None or state["root"] is None:
        return state
    with tempfile.TemporaryDirectory() as scratch:
        stranger = Path(scratch, "stranger.crt"), Path(scratch, "stranger.key")
        for file, content in zip(stranger, pki["stranger"], strict=True):
            file.touch(mode=0o600)
            file.write_text(content)
        # The three callers a service may see: one without a certificate, one
        # with a certificate nobody signed, and this host with its own.
        callers: dict[str, Callable[[], ssl.SSLContext]] = {
            "without_certificate": lambda: trusting(pki["root"]),
            "with_a_stranger": lambda: trusting(pki["root"], str(stranger[0]), str(stranger[1])),
            "own_certificate": lambda: trusting(pki["root"], pki["certificate"], pki["key"]),
        }
        renew = ("POST", "/1.0/renew")
        # Its own certificate is tried on a request that changes nothing.
        requests = {"own_certificate": ("GET", "/health")}
        try:
            state["renewal"] = {
                caller: ask(context(), authority, *requests.get(caller, renew))
                for caller, context in callers.items()
            }

            def sessions(
                target: tuple[str, int], wanted: dict[str, str] | None
            ) -> dict[str, dict[str, str]]:
                """How the service treats each caller, once it keeps this host's own session."""
                return settled(
                    lambda: {
                        caller: session(context(), target, timeout, wanted)
                        for caller, context in callers.items()
                    },
                    lambda tried: tried["own_certificate"]["outcome"] == "kept",
                )

            state["sessions"] = [
                {"flow": flow, "address": address, "port": port} | sessions((address, port), wanted)
                for flow, address, port, wanted in pki["sessions"]
            ]
        except (ssl.SSLError, OSError) as error:
            state["renewal"] = {"error": str(error)}
    return state


def closed_to_others(path: Path) -> dict[str, Any] | None:
    """Who owns a file or a directory, and whether anyone else gets at it."""
    try:
        held = path.stat()
    except OSError:
        return None
    return {
        "owner": pwd.getpwuid(held.st_uid).pw_name,
        "open_to_others": bool(stat.S_IMODE(held.st_mode) & 0o077),
    }


def files_holding(content: Path) -> list[str]:
    """The files on this host's disks that hold the content of another, read by the search alone."""
    volatile = [word for kind in VOLATILE for word in ("-o", "-fstype", kind)][1:]
    search = ["-type", "f", "-exec", "grep", "-lF", "-f", str(content), "--", "{}", "+"]
    done = subprocess.run(  # noqa: S603 - fixed tools, on a file of this host
        ["find", "/", "(", *volatile, ")", "-prune", "-o", *search],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
    )
    return done.stdout.splitlines()


def kept_on_disk(secret: Path) -> list[str] | None:
    """The files on this host's disks that hold a secret.

    None when it cannot be looked for: it is too short, or the search does not
    find a file planted on disk for it.
    """
    if len(secret.read_bytes().strip()) < SHORTEST_SECRET:
        return None
    made_up = os.urandom(24).hex().encode()
    with (
        tempfile.NamedTemporaryFile(dir=ON_DISK) as planted,
        tempfile.NamedTemporaryFile(dir=secret.parent) as sought,
    ):
        for file in (planted, sought):
            file.write(made_up)
            file.flush()
        if files_holding(Path(sought.name)) != [planted.name]:
            return None
    return files_holding(secret)[:NAMED_FILES]


def command_line(service: str) -> list[str]:
    """The command a service is running as, or nothing when it is not running."""
    process = (output_of([*MAIN_PROCESS, service]) or "").strip()
    try:
        return Path("/proc", process, "cmdline").read_text().split("\0") if process != "0" else []
    except OSError:
        return []


def authority_state(pki: dict[str, Any]) -> dict[str, Any]:
    """How the issuing authority's key is sealed, and where the password that opens it is."""
    key, password = Path(pki["issuer_key"]), Path(pki["password"])
    command = command_line(pki["authority_service"])
    given = command.index("--password-file") + 1 if "--password-file" in command else None
    state: dict[str, Any] = {
        "service": unit_state(pki["authority_service"]),
        "key_sealed": "ENCRYPTED" in key.read_text() if key.is_file() else None,
        "reads_password": command[given] if given is not None and given < len(command) else None,
        "password": None,
    }
    if password.is_file():
        state["password"] = kept_in_memory(password)
    return state


def listening_as(service: str) -> list[str] | None:
    """The TCP addresses a service listens on; None when sockets cannot be told apart by service."""
    sockets = (output_of(LISTENING_SERVICES) or "").splitlines()
    if not sockets or not all("cgroup:" in listener for listener in sockets):
        return None
    return sorted(
        listener.split()[3] for listener in sockets if listener.rstrip().endswith(f"/{service}")
    )


class LocalConnection(http.client.HTTPConnection):
    """HTTP with a service of this host, over its socket."""

    def __init__(self, path: str, timeout: float) -> None:
        super().__init__("localhost", timeout=timeout)
        self.path = path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


def secrets_state(secrets: dict[str, Any], timeout: float) -> dict[str, Any]:
    """How the secrets store stands, who reaches it, and whether it listens on the network."""
    status = None
    connection = LocalConnection(secrets["socket"], timeout)
    try:
        connection.request("GET", "/v1/sys/seal-status")
        status = json.loads(connection.getresponse().read())
    except (OSError, http.client.HTTPException, ValueError):
        pass
    finally:
        connection.close()
    return {
        "service": unit_state(secrets["service"]),
        "status": status,
        "socket": closed_to_others(Path(secrets["socket"])),
        "state": closed_to_others(Path(secrets["state"])),
        "network": listening_as(secrets["service"]),
    }


def journal_state() -> dict[str, Any]:
    """How far back this host's own journal goes, and the settings it runs with."""
    first = (output_of(JOURNAL_OLDEST) or "").splitlines()
    oldest = int(json.loads(first[0])["__REALTIME_TIMESTAMP"]) // 1_000_000 if first else None
    settings = {}
    for line in (output_of(JOURNAL_SETTINGS) or "").splitlines():
        name, equals, value = line.partition("=")
        if equals and not name.startswith("#"):
            settings[name.strip()] = value.strip()  # a later file overrides an earlier one
    return {"oldest": oldest, "settings": settings}


def written(trace: bytes, marker: str) -> bool:
    """Whether a trace names the marker, whoever wrote it."""
    return marker.encode() in trace


def written_by(account: str, unit: str) -> Callable[[bytes, str], bool]:
    """Whether a trace says that this account wrote it, in this unit."""
    uid = str(pwd.getpwnam(account).pw_uid)

    def shows(trace: bytes, marker: str) -> bool:
        try:
            held = json.loads(trace)
            return (held["uid"], held["unit"], held["message"].strip()) == (uid, unit, marker)
        except (ValueError, KeyError, TypeError, AttributeError):
            return False

    return shows


def recorded(trace: bytes, marker: str) -> bool:
    """Whether a trace is the secrets store's own record of the request that names the marker.

    The marker alone would not do: the tool that made the request names it in the journal too.
    """
    try:
        held = json.loads(trace)
        record = json.loads(held["message"])
        return bool(
            held["unit"] == "openbao.service" and record["request"]["path"].endswith(marker)
        )
    except (ValueError, KeyError, TypeError, AttributeError):
        return False


def holds(day: Path, marker: str, shows: Callable[[bytes, str], bool]) -> bool:
    with day.open("rb") as traces:
        traces.seek(max(0, day.stat().st_size - RECENT_BYTES))
        return any(
            shows(trace, marker) for trace in traces.read().splitlines() if written(trace, marker)
        )


def marked(
    store: Path,
    marker: str,
    senders: list[str],
    wait: float,
    shows: Callable[[bytes, str], bool] = written,
) -> list[str]:
    """The senders whose latest day of traces shows what was just done under that marker."""
    deadline = time.monotonic() + wait
    while True:
        found = [
            sender
            for sender in senders
            if (days := sorted((store / sender).glob("*.log"))) and holds(days[-1], marker, shows)
        ]
        if len(found) == len(senders) or time.monotonic() > deadline:
            return found
        time.sleep(0.5)


def purge_trial(tool: str, days: int) -> dict[str, Any]:
    """What the installed purge, with the site's retention, keeps of a store made for the trial."""
    today = datetime.now(UTC).date()
    ages = [0, days - 2, days + 1, days + 400]
    with tempfile.TemporaryDirectory() as scratch:
        sender = Path(scratch, "192.0.2.1")
        sender.mkdir()
        # A host's sessions: a folder a day, a folder a session in it.
        host = Path(scratch, "host")
        for age in ages:
            (sender / f"{today - timedelta(days=age)}.log").touch()
            session = host / str(today - timedelta(days=age)) / "someone-000000-AbCdEf"
            session.mkdir(parents=True)
            (session / "log.json").write_text("{}", encoding="utf-8")
        done = subprocess.run(  # noqa: S603 - the site's own tool, on a directory of ours
            [sys.executable, tool, "--store", scratch, "--days", str(days)],
            capture_output=True,
            text=True,
            check=False,
        )
        kept = sorted((today - date.fromisoformat(day.stem)).days for day in sender.glob("*.log"))
        kept_sessions = sorted(
            (today - date.fromisoformat(day.name)).days for day in host.iterdir() if day.is_dir()
        )
    return {
        "status": done.returncode,
        "said": (done.stdout + done.stderr).strip(),
        "tried": ages,
        "kept": kept,
        "kept_sessions": kept_sessions,
    }


def purged_stores(unit: str) -> list[str]:
    """The stores the host's purge is set to drop old days from."""
    text = read_text(unit) or ""
    return sorted(re.findall(r"--store[ =](\S+)", text))


# How long the review's service, started once, is given to write the reports it owes.
REVIEW_SECONDS = 300


def _shown(unit: str, name: str) -> str:
    return (output_of(["systemctl", "show", unit, f"--property={name}", "--value"]) or "").strip()


def review_state(review: dict[str, Any]) -> dict[str, Any]:
    """When the traces' review runs, and what its service writes when started once (ADR 19)."""
    try:
        started: int | None = subprocess.run(  # noqa: S603 - a fixed command
            ["/usr/bin/systemctl", "start", review["service"]],
            capture_output=True,
            text=True,
            timeout=REVIEW_SECONDS,
            check=False,
        ).returncode
    except subprocess.TimeoutExpired:
        started = None
    store = Path(review["store"])
    entries = sorted(store.rglob("*")) if store.is_dir() else []
    return {
        "every": review["every"],
        "store": review["store"],
        "timer": unit_state(review["timer"]),
        "calendar": _shown(review["timer"], "TimersCalendar"),
        "persistent": _shown(review["timer"], "Persistent"),
        "started": started,
        "result": unit_state(review["service"])["result"],
        "reports": [str(path.relative_to(store)) for path in entries if path.is_file()],
        "open_to_others": [
            str(path.relative_to(store))
            for path in [store, *entries]
            if stat.S_IMODE(path.stat().st_mode) & 0o077 or path.stat().st_uid != 0
        ]
        if store.is_dir()
        else None,
    }


def store_state(traces: dict[str, Any]) -> dict[str, Any]:
    """What the collector keeps, who may read it, and how it is purged."""
    store = Path(traces["store"])
    unit = Path(traces["purge_unit"])
    asked = re.search(r"--days[ =](\d+)", unit.read_text() if unit.is_file() else "")
    state: dict[str, Any] = {
        "days": None,
        "retention_days": int(asked[1]) if asked else None,
        "timer": unit_state(traces["purge_timer"]),
        "last_purge": unit_state(traces["purge_service"])["result"],
        "trial": purge_trial(traces["tool"], int(asked[1])) if asked else None,
        "review": review_state(traces["review"]),
    }
    if store.is_dir():
        held = store.stat()
        state |= {
            "marked": marked(store, traces["marker"], traces["senders"], traces["wait"]),
            # Written under chosen names (`observe.yml`): the journal says who wrote which.
            "told_apart": {
                line: marked(
                    store,
                    f"{traces['marker']}, {line}",
                    traces["senders"],
                    traces["wait"],
                    written_by(
                        "root" if line == "root" else "nobody",
                        f"eds-blueprint-proof-{line}.service",
                    ),
                )
                for line in ("root", "nobody", "forged", "spaced")
            },
            # What the restricted team's trial left: the database's own lines and the door's.
            "consulted": [
                marked(
                    store,
                    one["member"],
                    traces["consulted_at"],
                    traces["wait"],
                    said(
                        f"identities consulted by {one['member']}:",
                        f" request {one['request']}, purpose {one['purpose']},",
                    ),
                )
                for one in traces["consulted"]
            ],
            "exercised": [
                marked(
                    store,
                    one["member"],
                    traces["consulted_at"],
                    traces["wait"],
                    said(
                        f"rights exercised, told by {one['member']}:",
                        f" request {one['request']}, {one['claim']},",
                    ),
                )
                for one in traces["exercised"]
            ],
            "turned_away": marked(
                store,
                traces["turned_away"],
                traces["turned_away_at"],
                traces["wait"],
                said("turned away: ", f"`{traces['turned_away']}`"),
            ),
            # The secrets store's record of the request it was just made to refuse.
            "refusals": marked(
                store, traces["refused"], traces["refused_by"], traces["wait"], recorded
            ),
            "days": {
                sender.name: sorted(day.stem for day in sender.glob("*.log"))
                for sender in sorted(store.iterdir())
                if sender.is_dir()
            },
            "owner": held.st_uid,
            "open_to_others": bool(stat.S_IMODE(held.st_mode) & 0o077),
        }
    return state


def trace_state(traces: dict[str, Any]) -> dict[str, Any]:
    """Where this host's traces go; on the collector, what is kept of everyone's."""
    return {
        "service": settled(
            lambda: unit_state(traces["service"]), lambda state: state["active"] == "active"
        ),
        "journal": journal_state(),
        "store": store_state(traces) if traces["collector"] else None,
    }


class Answer(NamedTuple):
    """What the identity provider answered: a redirect is an answer, where it leads is not."""

    status: int
    body: str
    location: str

    def json(self) -> Any:
        try:
            return json.loads(self.body)
        except ValueError:
            return None


class Unfollowed(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_: Any, **__: Any) -> None:
        return None


class Caller:
    """One caller of the identity provider, with cookies of its own, as a browser has."""

    def __init__(self, context: ssl.SSLContext) -> None:
        self.context = context
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=context),
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
            Unfollowed,
        )

    def send(
        self,
        method: str,
        url: str,
        *,
        token: str | None = None,
        body: Any = None,
        form: dict[str, str] | None = None,
    ) -> Answer:
        headers = {} if token is None else {"Authorization": f"Bearer {token}"}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if form is not None:
            data = urllib.parse.urlencode(form).encode()
        asked = urllib.request.Request(  # noqa: S310 - the provider's own address, over TLS
            url, data=data, method=method, headers=headers
        )
        tried = 0
        while True:
            tried += 1
            try:
                return self._answer(asked)
            except urllib.error.URLError as error:
                # The provider cuts the connections that open just as it reads
                # its renewed certificate: nothing was asked yet.
                if tried == ATTEMPTS or not isinstance(error.reason, ssl.SSLEOFError):
                    raise
            time.sleep(PAUSE_SECONDS)

    def _answer(self, asked: urllib.request.Request) -> Answer:
        try:
            with self.opener.open(asked, timeout=PROVIDER_SECONDS) as answer:
                said, headers_back = answer.read(), answer.headers
                status = answer.status
        except urllib.error.HTTPError as error:
            said, headers_back, status = error.read(), error.headers, error.code
        return Answer(status, said.decode(errors="replace"), headers_back.get("Location", ""))


class Provider:
    """The identity provider, administered as deployment does: by a request its key signs."""

    def __init__(self, identity: dict[str, Any]) -> None:
        self.url: str = identity["url"]
        self.realm = f"{self.url}/realms/{identity['realm']}"
        self.admin = f"{self.url}/admin/realms/{identity['realm']}"
        self.master = f"{self.url}/admin/realms/master"
        self.tokens = f"{self.url}/realms/master/protocol/openid-connect/token"
        self.context = trusting(identity["root"])
        self.client: str = identity["client"]
        self.key: str = identity["key"]
        self.token: str | None = None

    def caller(self) -> Caller:
        return Caller(self.context)

    def opens(self, **shown: str) -> str | None:
        """The token the provider grants deployment's client for what it shows, if any."""
        form = {"grant_type": "client_credentials", "client_id": self.client, **shown}
        granted = self.caller().send("POST", self.tokens, form=form).json()
        return granted.get("access_token") if isinstance(granted, dict) else None

    def sign_in(self) -> bool:
        claims = [f"--iss={self.client}", f"--sub={self.client}", f"--aud={self.url}/realms/master"]
        once = [f"--exp={int(time.time()) + 60}", f"--jti={uuid.uuid4().hex}"]
        try:
            signed = subprocess.run(  # noqa: S603 - a fixed tool, with this host's own key
                [*SIGNED, f"--key={self.key}", *claims, *once],
                input="{}",
                capture_output=True,
                text=True,
                check=False,
            )
        except FileNotFoundError:
            return False
        if signed.returncode != 0:
            return False
        self.token = self.opens(
            client_assertion_type="urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
            client_assertion=signed.stdout.strip(),
        )
        return self.token is not None

    def administer(self, method: str, url: str, body: Any = None) -> Answer:
        answer = self.caller().send(method, url, token=self.token, body=body)
        if answer.status == UNAUTHORIZED and self.sign_in():  # a token lives a minute
            answer = self.caller().send(method, url, token=self.token, body=body)
        return answer

    def listed(self, url: str) -> list[dict[str, Any]]:
        found = self.administer("GET", url).json()
        return found if isinstance(found, list) else []

    def administration(self) -> dict[str, Any]:
        """Who can administer the provider, and what opens it besides deployment's key."""
        clients = self.listed(f"{self.master}/clients?max=1000")
        mine = next((client for client in clients if client["clientId"] == self.client), None)
        drawn = None
        if mine is not None:
            secret = self.administer("GET", f"{self.master}/clients/{mine['id']}/client-secret")
            drawn = (secret.json() or {}).get("value")
        return {
            "without_the_key": self.opens() is not None,
            # The provider draws a secret for every client: it must open nothing.
            "with_the_secret_drawn": None
            if not drawn
            else self.opens(client_secret=drawn) is not None,
            "people": sorted(
                person["username"]
                for person in self.listed(f"{self.master}/users?max=1000")
                if not person["username"].startswith("service-account-")
            ),
            "acting_alone": sorted(
                (client["clientId"], client.get("clientAuthenticatorType"))
                for client in clients
                if client.get("serviceAccountsEnabled")
            ),
        }

    def held(self, settings: list[str]) -> dict[str, Any]:
        """The realm's settings the site holds, among those named, and its groups."""
        realm = self.administer("GET", self.admin).json() or {}
        return {
            "settings": {name: realm.get(name) for name in settings},
            "groups": sorted(
                group["name"] for group in self.listed(f"{self.admin}/groups?max=1000")
            ),
        }

    def group_id(self, name: str) -> str | None:
        for group in self.listed(f"{self.admin}/groups?search={name}&exact=true&max=100"):
            if group.get("name") == name:
                return str(group["id"])
        return None

    def join(self, person: str, group: str) -> bool:
        group_id = self.group_id(group)
        if group_id is None:
            return False
        return self.administer("PUT", f"{self.admin}/users/{person}/groups/{group_id}").status in {
            NO_CONTENT,
            204,
        }

    def people_groups(self) -> list[dict[str, Any]]:
        """Every person of the realm and the groups they hold, service accounts left out."""
        found = []
        for person in self.listed(f"{self.admin}/users?max=1000"):
            name = person.get("username") or ""
            if name.startswith("service-account-"):
                continue
            groups = self.listed(f"{self.admin}/users/{person['id']}/groups?max=1000")
            found.append(
                {
                    "username": name,
                    "groups": sorted(group["name"] for group in groups),
                    "requiredActions": list(person.get("requiredActions") or []),
                }
            )
        return found

    def manager_roles(self, group: str) -> list[str] | None:
        """The realm-management roles held by a group, or None when that group is missing."""
        group_id = self.group_id(group)
        clients = self.listed(f"{self.admin}/clients?clientId=realm-management&max=1")
        if group_id is None or not clients:
            return None
        held = self.listed(
            f"{self.admin}/groups/{group_id}/role-mappings/clients/{clients[0]['id']}"
        )
        return sorted(role["name"] for role in held)

    def sources(self, storage: str, mapper: str) -> list[dict[str, Any]]:
        """Where the realm reads people from besides its own database, and what it copies."""
        found = []
        for source in self.listed(f"{self.admin}/components?type={urllib.parse.quote(storage)}"):
            copied = self.listed(
                f"{self.admin}/components?parent={source['id']}&type={urllib.parse.quote(mapper)}"
            )
            settings = source.get("config") or {}
            found.append(
                {
                    "name": source.get("name"),
                    "kind": source.get("providerId"),
                    "settings": {name: settings[name] for name in sorted(settings)},
                    "copiers": sorted(str(copier.get("providerId")) for copier in copied),
                }
            )
        return found

    def sweep(self) -> list[str]:
        """Removes what a trial made, this one or one cut short; names what could not be."""
        left = []
        for kind, name, search in (
            ("users", "username", "search=proof-"),
            ("clients", "clientId", "clientId=proof-&search=true"),
        ):
            answer = self.administer("GET", f"{self.admin}/{kind}?{search}&max=1000")
            found = answer.json()
            if answer.status != OK or not isinstance(found, list):
                # A search that failed is not an empty one: say so.
                left.append(f"the {kind} it made, which it could not list ({answer.status})")
                continue
            for made in found:
                if not MADE_UP.fullmatch(made[name]):
                    continue
                gone = self.administer("DELETE", f"{self.admin}/{kind}/{made['id']}")
                if gone.status != NO_CONTENT:
                    left.append(made[name])
        return left


def made_up_password(shape: dict[str, Any]) -> str:
    """A password of a given length, with at least one character of each kind named."""
    alphabets = [KINDS[kind] for kind in shape["kinds"]]
    drawn = [secrets.choice(alphabet) for alphabet in alphabets]
    drawn += [secrets.choice("".join(alphabets)) for _ in range(shape["length"] - len(drawn))]
    secrets.SystemRandom().shuffle(drawn)
    return "".join(drawn)


def code_at(seed: str, shape: dict[str, Any], moment: float) -> str:
    """The code an authenticator application shows at a moment (RFC 6238)."""
    counter = struct.pack(">Q", int(moment // shape["seconds"]))
    digest = hmac.new(seed.encode(), counter, CODE_DIGESTS[shape["digest"]]).digest()
    start = digest[-1] & 0x0F
    number = struct.unpack(">I", digest[start : start + 4])[0] & 0x7FFFFFFF
    return str(number % 10 ** shape["digits"]).zfill(shape["digits"])


def another_code(seed: str, shape: dict[str, Any]) -> str:
    """A code the provider cannot take for the right one, a period early or late included."""
    now = time.time()
    near = {code_at(seed, shape, now + drift * shape["seconds"]) for drift in (-1, 0, 1)}
    return next(
        wrong for number in range(4) if (wrong := str(number).zfill(shape["digits"])) not in near
    )


class Attempt:
    """One person at the provider's sign-in forms, in a browser of their own."""

    def __init__(self, provider: Provider, client: str) -> None:
        self.provider = provider
        self.caller = provider.caller()
        self.client = client
        self.verifier = secrets.token_urlsafe(48)
        challenge = hashlib.sha256(self.verifier.encode()).digest()
        self.asking = f"{provider.realm}/protocol/openid-connect/auth?" + urllib.parse.urlencode(
            {
                "client_id": client,
                "response_type": "code",
                "scope": "openid",
                "redirect_uri": BACK,
                "state": "proof",
                "code_challenge": base64.urlsafe_b64encode(challenge).rstrip(b"=").decode(),
                "code_challenge_method": "S256",
            }
        )
        self.page = self.caller.send("GET", self.asking)

    def fill(self, **fields: str) -> Attempt:
        """Sends the form the provider shows, then goes where the provider itself leads."""
        form = FORM.search(self.page.body)
        if form is not None:
            self.page = self.caller.send("POST", html.unescape(form[1]), form=fields)
        for _ in range(REDIRECTS):
            if not self.page.location.startswith(self.provider.url):
                break
            self.page = self.caller.send("GET", self.page.location)
        return self

    def token_for(self, location: str) -> bool:
        """Whether the provider sent this browser back with what a token is granted for."""
        granted = urllib.parse.parse_qs(urllib.parse.urlsplit(location).query).get("code")
        if not location.startswith(BACK) or not granted:
            return False
        answer = self.caller.send(
            "POST",
            f"{self.provider.realm}/protocol/openid-connect/token",
            form={
                "grant_type": "authorization_code",
                "client_id": self.client,
                "code": granted[0],
                "redirect_uri": BACK,
                "code_verifier": self.verifier,
            },
        )
        return "access_token" in (answer.json() or {})

    def outcome(self) -> dict[str, Any]:
        """What the provider asks next, and whether a session is open for this browser.

        A session is open when a token is granted: at once, or on asking again
        with the cookies this browser holds, as it would on its next visit.
        """
        fields = set(FIELD.findall(self.page.body))
        asked = next((what for field, what in ASKED.items() if field in fields), "something else")
        if self.page.location.startswith(BACK):
            asked = "nothing"
        opened = self.token_for(self.page.location)
        if not opened:
            opened = self.token_for(self.caller.send("GET", self.asking).location)
        return {"asked": asked, "opened": opened}


def password_grant(
    provider: Provider, client: str, name: str, password: str, code: str | None
) -> dict[str, Any]:
    """Whether the provider exchanges a password, with or without a code, for a token."""
    form = {"grant_type": "password", "client_id": client, "username": name, "password": password}
    answer = provider.caller().send(
        "POST",
        f"{provider.realm}/protocol/openid-connect/token",
        form=form if code is None else form | {"totp": code},
    )
    return {"status": answer.status, "token": "access_token" in (answer.json() or {})}


def stored_password(identity: dict[str, Any], person: str, password: str) -> dict[str, Any] | None:
    """How the provider keeps a person's password: by what function, with how long a salt.

    Read in its database, on this host: the password and what is kept of it stay here.
    """
    done = subprocess.run(  # noqa: S603 - a fixed question, asked as the database's own account
        [*DATABASE, f"--dbname={identity['database']}", f"--set=person={person}"],
        input=STORED,
        capture_output=True,
        text=True,
        check=False,
    )
    kept = done.stdout.strip()
    try:
        described, secret = (json.loads(part) for part in kept.split("|"))
        salt = base64.b64decode(secret["salt"])
    except (ValueError, KeyError, TypeError):
        return None
    return {
        "function": described.get("algorithm"),
        "salt_bits": len(salt) * 8,
        "in_clear": password in kept,
    }


def said(*words: str) -> Callable[[bytes, str], bool]:
    """Whether a trace is a line of the journal that holds every one of these words."""

    def shows(trace: bytes, _: str) -> bool:
        try:
            message = json.loads(trace)["message"]
        except (ValueError, KeyError, TypeError):
            return False
        return isinstance(message, str) and all(word in message for word in words)

    return shows


def made_up_person(
    name: str, password: str, seed: str | None, shape: dict[str, Any]
) -> dict[str, Any]:
    """Someone as the provider takes them: with a password and, given a seed, an authenticator."""
    credentials: list[dict[str, Any]] = [
        {"type": "password", "value": password, "temporary": False}
    ]
    if seed is not None:
        held = {
            "subType": "totp",
            "digits": shape["digits"],
            "period": shape["seconds"],
            "algorithm": shape["digest"],
        }
        credentials.append(
            {
                "type": "otp",
                "userLabel": "proof",
                "secretData": json.dumps({"value": seed}),
                "credentialData": json.dumps(held),
            }
        )
    return {
        "username": name,
        "enabled": True,
        "firstName": "Proof",
        "lastName": "Person",
        "email": f"{name}@example.org",
        "emailVerified": True,
        "credentials": credentials,
    }


def drawn_seed() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def keep_people(asked: dict[str, Any]) -> dict[str, Any]:
    """Makes the people of a trial, with the profiles each is to hold; or removes them.

    Their passwords and seeds are drawn here and returned: they are made up,
    and gone with the people.
    """
    kept: dict[str, Any] = {"made": [], "left": [], "problem": None}
    provider = Provider(asked["identity"])
    if not provider.sign_in():
        return kept | {"problem": "the identity provider does not let deployment in"}
    kept["left"] = provider.sweep()
    for name, profiles in asked.get("people", {}).items():
        password, seed = made_up_password(asked["shape"]), drawn_seed()
        person = made_up_person(name, password, seed, asked["code"])
        answer = provider.administer("POST", f"{provider.admin}/users", person)
        if answer.status != CREATED:
            return kept | {"problem": f"`{name}` was not made: {answer.status}"}
        known = answer.location.rsplit("/", 1)[1]
        if not all(provider.join(known, profile) for profile in profiles):
            return kept | {"problem": f"`{name}` could not be given {profiles}"}
        kept["made"].append({"name": name, "password": password, "seed": seed})
    return kept


def sign_in_trial(
    provider: Provider, identity: dict[str, Any], traces: dict[str, Any] | None
) -> dict[str, Any]:
    """What the provider does with two made-up people, who are gone when the trial ends.

    One has a password and an authenticator application; the other, a password
    alone. Both sign in through a client made for the trial, which asks for
    everything a client can: the forms, and a token for a password.
    """
    run = f"proof-{secrets.token_hex(6)}"
    enrolled, bare = f"{run}-enrolled", f"{run}-bare"
    password = made_up_password(identity["conforming"])
    seed = drawn_seed()
    shape = identity["code"]
    tried: dict[str, Any] = {"swept": provider.sweep()}
    try:
        client = {
            "clientId": run,
            "publicClient": True,
            "standardFlowEnabled": True,
            "directAccessGrantsEnabled": True,
            "redirectUris": [BACK],
            "attributes": {"pkce.code.challenge.method": "S256"},
        }
        made = {"client": provider.administer("POST", f"{provider.admin}/clients", client)}
        for name in (enrolled, bare):
            person = made_up_person(name, password, seed if name == enrolled else None, shape)
            made[name] = provider.administer("POST", f"{provider.admin}/users", person)
        tried["made"] = all(answer.status == CREATED for answer in made.values())
        if not tried["made"]:
            tried["refused"] = {what: answer.status for what, answer in made.items()}
            return tried
        person_of = {name: made[name].location.rsplit("/", 1)[1] for name in (enrolled, bare)}

        def signing_in(name: str) -> Attempt:
            return Attempt(provider, run).fill(username=name, password=password)

        tried["stored"] = stored_password(identity, person_of[bare], password)
        tried["password_alone"] = signing_in(enrolled).outcome()
        tried["wrong_code"] = signing_in(enrolled).fill(otp=another_code(seed, shape)).outcome()
        # A code is taken once. The client hands over this period's; the forms get the
        # next one's, which the provider takes a period early.
        now = time.time()
        tried["password_grant"] = password_grant(
            provider, run, enrolled, password, code_at(seed, shape, now)
        )
        ahead = code_at(seed, shape, now + shape["seconds"])
        tried["right_code"] = signing_in(enrolled).fill(otp=ahead).outcome()
        tried["without_second_factor"] = signing_in(bare).outcome()
        tried["grant_without_second_factor"] = password_grant(provider, run, bare, password, None)

        mistaken = Attempt(provider, run)
        closed = []
        watched = f"{provider.admin}/attack-detection/brute-force/users/{person_of[bare]}"
        for _ in range(identity["failures"]):
            mistaken.fill(username=bare, password=made_up_password(identity["conforming"]))
            time.sleep(BETWEEN_FAILURES_SECONDS)
            closed.append(bool((provider.administer("GET", watched).json() or {}).get("disabled")))
        tried["closing"] = {"closed": closed, "then": signing_in(bare).outcome()}

        renewed = f"{provider.admin}/users/{person_of[bare]}/reset-password"
        tried["passwords"] = []
        for candidate in identity["passwords"]:
            new = {"type": "password", "value": made_up_password(candidate), "temporary": False}
            status = provider.administer("PUT", renewed, new).status
            taken = {NO_CONTENT: True, BAD_REQUEST: False}.get(status)
            tried["passwords"].append({"shape": candidate, "taken": taken})

        # Commonly used passwords that meet the length rules must still be refused.
        tried["common_passwords"] = []
        for common in identity["common_passwords"]:
            status = provider.administer(
                "PUT",
                renewed,
                {"type": "password", "value": common, "temporary": False},
            ).status
            tried["common_passwords"].append(
                {"password": common, "taken": {NO_CONTENT: True, BAD_REQUEST: False}.get(status)}
            )

        # A temporary password must be changed before a session opens.
        temporary = f"{run}-temporary"
        temp_seed = base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")
        held = {
            "subType": "totp",
            "digits": shape["digits"],
            "period": shape["seconds"],
            "algorithm": shape["digest"],
        }
        temp_person = {
            "username": temporary,
            "enabled": True,
            "firstName": "Proof",
            "lastName": "Temporary",
            "email": f"{temporary}@example.org",
            "emailVerified": True,
            "requiredActions": ["UPDATE_PASSWORD"],
            "credentials": [
                {"type": "password", "value": password, "temporary": True},
                {
                    "type": "otp",
                    "userLabel": "proof",
                    "secretData": json.dumps({"value": temp_seed}),
                    "credentialData": json.dumps(held),
                },
            ],
        }
        made_temp = provider.administer("POST", f"{provider.admin}/users", temp_person)
        if made_temp.status == CREATED:
            person_of[temporary] = made_temp.location.rsplit("/", 1)[1]
            now = time.time()
            tried["temporary_password"] = (
                Attempt(provider, run)
                .fill(username=temporary, password=password)
                .fill(otp=code_at(temp_seed, shape, now))
                .outcome()
            )
        else:
            tried["temporary_password"] = {
                "asked": None,
                "opened": False,
                "refused": made_temp.status,
            }

        # Privileged password renewal: age a password past the schedule, run the tool.
        privileged = f"{run}-privileged"
        made_priv = provider.administer(
            "POST",
            f"{provider.admin}/users",
            {
                "username": privileged,
                "enabled": True,
                "firstName": "Proof",
                "lastName": "Privileged",
                "email": f"{privileged}@example.org",
                "emailVerified": True,
                "credentials": [{"type": "password", "value": password, "temporary": False}],
            },
        )
        tried["renewal"] = {"made": made_priv.status == CREATED}
        if made_priv.status == CREATED:
            person_of[privileged] = made_priv.location.rsplit("/", 1)[1]
            group = identity["privileged_groups"][0]
            tried["renewal"]["joined"] = provider.join(person_of[privileged], group)
            aged = age_password(
                identity, person_of[privileged], identity["administrator_password_days"]
            )
            tried["renewal"]["aged"] = aged
            before = provider.administer("GET", f"{provider.admin}/users/{person_of[privileged]}")
            tried["renewal"]["before"] = list((before.json() or {}).get("requiredActions") or [])
            renewed_run = run_renewal(identity)
            tried["renewal"]["ran"] = renewed_run
            after = provider.administer("GET", f"{provider.admin}/users/{person_of[privileged]}")
            tried["renewal"]["after"] = list((after.json() or {}).get("requiredActions") or [])
    finally:
        tried["left_behind"] = provider.sweep()

    if traces is not None and traces["collector"]:
        # The provider names a person by the identifier it gave them: a refusal carries no name.
        known = person_of[enrolled]
        kept = {
            "sign_in": ('type="LOGIN"', f'userId="{known}"'),
            "refusal": ('type="LOGIN_ERROR"', f'userId="{known}"'),
            "administration": ('operationType="CREATE"', f'resourcePath="users/{known}"'),
        }
        tried["traced"] = {
            what: bool(
                marked(
                    Path(traces["store"]),
                    known,
                    [identity["address"]],
                    traces["wait"],
                    said(*words),
                )
            )
            for what, words in kept.items()
        }
    return tried


def age_password(identity: dict[str, Any], person: str, days: int) -> bool:
    """Moves a person's password credential back by `days`, in the provider's database."""
    age_ms = days * 24 * 60 * 60 * 1000
    question = (
        "update credential set created_date = "
        "(extract(epoch from now()) * 1000)::bigint - :'age_ms'::bigint "
        "where type = 'password' and user_id = :'person';"
    )
    done = subprocess.run(  # noqa: S603 - fixed question, bound values only
        [
            *DATABASE,
            f"--dbname={identity['database']}",
            f"--set=person={person}",
            f"--set=age_ms={age_ms}",
        ],
        input=question,
        capture_output=True,
        text=True,
        check=False,
    )
    return done.returncode == 0


def run_renewal(identity: dict[str, Any]) -> dict[str, Any]:
    """Runs the installed renewal once, as the daily timer does."""
    wrapper = identity.get("renew_wrapper")
    if not wrapper or not Path(wrapper).is_file():
        return {"ran": False, "reason": "missing"}
    done = subprocess.run(  # noqa: S603 - the wrapper deployment installed
        [wrapper], capture_output=True, text=True, check=False
    )
    return {
        "ran": True,
        "status": done.returncode,
        "stdout": done.stdout.strip(),
        "stderr": done.stderr.strip(),
    }


def database_answers(question: str, *options: str) -> list[list[str]] | None:
    """The rows this host's database server answers with; None when it does not."""
    done = subprocess.run(  # noqa: S603 - fixed questions, asked as the database's own account
        [*DATABASE, *options],
        input=question,
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode != 0:
        return None
    return [line.split("|") for line in done.stdout.splitlines() if line]


def ways_in() -> list[dict[str, str]] | None:
    """Every way into this host's database server, as the server reads it."""
    ways = database_answers(WAYS_IN)
    if ways is None:
        return None
    named = ("type", "database", "account", "address", "method")
    return [dict(zip(named, way, strict=True)) for way in ways]


def kept_database() -> dict[str, Any]:
    """What this host's database server holds, and who it knows."""
    return {
        "databases": {
            name: [schema for (schema,) in database_answers(HELD_SCHEMAS, f"--dbname={name}") or []]
            for (name,) in database_answers(HELD_DATABASES) or []
        },
        "accounts": [
            {"name": name, "superuser": rules == "t", "password": has == "t"}
            for name, rules, has in database_answers(EVERY_ACCOUNT) or []
        ],
        "acting_as": database_answers(ACTING_AS),
        "writing": {
            name: database_answers(WRITING, f"--dbname={name}") or []
            for (name,) in database_answers(HELD_DATABASES) or []
        },
        # What would let this database reach another, or be fed by it.
        "links": {
            name: database_answers(LINKS, f"--dbname={name}")
            for (name,) in database_answers(HELD_DATABASES) or []
        },
        "ways_in": ways_in(),
        "shared": shared_folders(),
    }


def shared_folders() -> list[str]:
    """Where this host mounts what another machine holds."""
    mounts = [line.split(" ") for line in Path("/proc/self/mounts").read_text().splitlines()]
    return sorted(
        f"{where} ({kind})"
        for held, where, kind, *_ in mounts
        if kind in SHARED or held.startswith("//") or ":/" in held
    )


def databases_state(
    databases: dict[str, Any], pki: dict[str, Any] | None, timeout: float
) -> dict[str, Any]:
    """What this host keeps of the zones' databases, and what each answers when it knocks."""
    # The host's own certificate, then that of a service which has one apart.
    shown: dict[str, tuple[str, str]] = {}
    if pki is not None and held_identity(pki) is not None:
        shown["host"] = (pki["certificate"], pki["key"])
    team = databases["team"]
    if team["host"]:
        shown["team"] = (team["certificate"], team["key"])
    doors = []
    for zone, door in databases["doors"].items():
        target = (door["address"], int(databases["port"]))
        reached = attempt(*target, timeout)
        for account in door["accounts"]:
            asked = {"zone": zone, "account": account}
            if reached != "open" or pki is None:
                doors.append(asked | {"shown": "nothing", "outcome": reached})
                continue
            wanted = {"account": account, "database": door["database"]}
            for whose, (certificate, key) in shown.items():
                context = trusting(pki["root"], certificate, key)
                answer = session(context, target, timeout, wanted)
                doors.append(asked | {"shown": whose} | answer)
    return {"kept": kept_database() if databases["kept"] else None, "doors": doors}


def access_lists(path: Path) -> list[str]:
    """The lists that open a file to more accounts than its mode says."""
    if sys.platform != "linux":
        raise NotImplementedError("a host of the platform runs Linux")
    return [name for name in os.listxattr(path) if name.startswith("system.posix_acl")]


def own_address(towards: str) -> str:
    """The address this machine's packets bear on their way to another. Sends none."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as out:
        out.connect((towards, 9))
        address: str = out.getsockname()[0]
    return address


def held_as(path: Path) -> dict[str, Any] | None:
    """Who a folder belongs to and who else it is open to, by its mode and by any list beside it."""
    try:
        held = path.stat(follow_symlinks=False)
        lists = access_lists(path)
    except OSError:
        return None
    return {
        "owner": pwd.getpwuid(held.st_uid).pw_name,
        "group": grp.getgrgid(held.st_gid).gr_name,
        "mode": oct(stat.S_IMODE(held.st_mode)),
        "lists": lists,
    }


def in_transit(folders: list[Path]) -> dict[str, Any]:
    """How many files deposits left where they pass, and the age of the oldest, in hours."""
    changes = [
        path.stat(follow_symlinks=False).st_ctime
        for folder in folders
        for path in folder.rglob("*")
        if not path.is_dir()
    ]
    return {
        "files": len(changes),
        "oldest": (time.time() - min(changes, default=time.time())) / 3600,
    }


def door_settings(settings: str) -> dict[str, str]:
    """What the sources' SSH server runs with, as sshd itself reads its settings."""
    said = output_of(["sshd", "-T", "-f", settings]) or ""
    return dict(line.split(" ", 1) for line in said.splitlines() if " " in line)


def beside(account: str) -> list[str]:
    """Whoever else the group of an account holds, as their first group or as one more."""
    try:
        group = grp.getgrnam(account)
    except KeyError:
        return []
    first = {one.pw_name for one in pwd.getpwall() if one.pw_gid == group.gr_gid}
    return sorted((first | set(group.gr_mem)) - {account})


def team_state(team: dict[str, Any]) -> dict[str, Any]:
    """How the restricted team's door runs, with which certificate and which keys."""
    held = Path(team["certificate"])
    return {
        "service": unit_state(team["service"]),
        "timer": unit_state(team["timer"]),
        "last_renewal": unit_state(team["renewal"])["result"],
        "read_at": datetime.now(UTC).isoformat(),
        "certificate": held.read_text() if held.is_file() else None,
        "key": held_as(Path(team["key"])),
        "folder": held_as(Path(team["key"]).parent),
        "keys": kept_in_memory(Path(team["keys"])) if Path(team["keys"]).is_file() else None,
        "keys_held": held_as(Path(team["keys"])),
        # Where the copies people asked for wait, and what answers the team from the warehouse.
        "answers": kept_folder(Path(team["answers"])),
        "answering": {
            name: {
                "service": unit_properties(f"{name}.service"),
                "timer": unit_state(f"{name}.timer"),
            }
            for name in team["answering"]
        },
        "account": team["account"],
        "holds": sorted(
            group.gr_name for group in grp.getgrall() if team["account"] in group.gr_mem
        ),
        "beside": beside(team["account"]),
    }


def officer_state(officer: dict[str, Any]) -> dict[str, Any]:
    """How the data-protection officer is written to, and whether the relay would take it now."""
    asked = subprocess.run(  # noqa: S603 - the role's own command, as a list
        officer["asks"], capture_output=True, text=True, check=False, timeout=RELAY_SECONDS
    )
    return {
        "service": unit_properties(officer["service"]),
        "timer": unit_state(officer["timer"]),
        "settings": held_as(Path(officer["settings"])),
        "account": officer["account"],
        "asked": {"code": asked.returncode, "said": asked.stderr.strip()},
    }


def mail_state(mail: dict[str, Any]) -> list[dict[str, Any]]:
    """The messages that name someone, where the hospital keeps its officer's mail."""
    found = []
    for path in sorted(Path(mail["folder"]).glob("new/*")):
        message = email.message_from_bytes(path.read_bytes(), policy=email.policy.default)
        body = message.get_body(("plain",))
        text = body.get_content() if body is not None else ""
        if mail["about"] and mail["about"] in text:
            headers = ("From", "To", "Subject", "Message-ID")
            found.append({name: str(message[name]) for name in headers} | {"text": text})
    return found


def kept_folder(folder: Path) -> dict[str, Any]:
    """Where a folder of this host lives, and who it and what it holds are open to."""
    return {
        "filesystem": (output_of([*FILESYSTEM_OF, str(folder)]) or "").strip(),
        "folder": held_as(folder),
        "files": [held_as(path) for path in sorted(folder.glob("*"))] if folder.is_dir() else [],
    }


def unit_properties(name: str) -> dict[str, str]:
    """What systemd says of a unit."""
    said = (output_of([*UNIT_STATE, name]) or "").splitlines()
    return dict(line.split("=", 1) for line in said if "=" in line)


def zones_agree(intake: dict[str, Any]) -> dict[str, Any]:
    """Whom a zone has forgotten and the other holds, who is shown and should not be, what is old.

    Asked as the service asks: no other host comes to both databases. What a
    deposit has just had forgotten may be on its way out: asked again a few
    times before it is told.
    """
    # Only the hosts that load deposits have it.
    import psycopg

    databases = json.loads(Path(intake["configured"]).read_text(encoding="utf-8"))["databases"]
    certificate = Path(intake["certificate"])

    def ask(zone: str, account: str, question: str, *given: Any) -> list[tuple[Any, ...]]:
        with psycopg.connect(
            **databases[zone],
            dbname=zone,
            user=account,
            sslmode="verify-full",
            sslrootcert=str(certificate / "root_ca.crt"),
            sslcert=str(certificate / "host.crt"),
            sslkey=str(certificate / "host.key"),
            connect_timeout=10,
        ) as connection:
            return connection.execute(question.encode(), given).fetchall()

    forgotten = [row[0] for row in ask("nominative", "eds_pseudonymisation", FORGOTTEN)]
    held = 0
    for _ in range(ASKED_AGAIN):
        ((held,),) = ask("warehouse", "eds_loading", STILL_HELD, forgotten)
        if not held:
            break
        time.sleep(APART_SECONDS)
    gone = [row[0] for row in ask("warehouse", "eds_loading", GONE)]
    ((known,),) = ask("nominative", "eds_pseudonymisation", STILL_KNOWN, gone)
    restricted = [row[0] for row in ask("nominative", "eds_pseudonymisation", RESTRICTED)]
    ((kept, shown),) = ask("warehouse", "eds_loading", KEPT_AND_SHOWN, restricted)
    last = ask("warehouse", "eds_loading", LAST_PURGE)
    purged_ago, kept_from = last[0] if last else (None, None)
    ((overdue,),) = (
        ask("warehouse", "eds_loading", PAST_RETENTION, kept_from) if last else ((None,),)
    )
    return {
        "forgotten": len(forgotten),
        "held": held,
        "gone": len(gone),
        "known": known,
        "restricted": {"people": len(restricted), "kept": kept, "shown": shown},
        "purged_seconds_ago": purged_ago,
        "kept_from": kept_from,
        "overdue": overdue,
    }


def intake_state(intake: dict[str, Any]) -> dict[str, Any]:
    """Where deposits pass, who gets at them, and what the service that loads them runs with."""
    deposits, transit = Path(intake["deposits"]), Path(intake["transit"])
    door = intake["door"]
    confined = sorted(deposits.glob("source-*"))
    settings = door_settings(intake["settings"])
    units = {name: unit_properties(name) for name in INTAKE_UNITS}
    return {
        "transit": in_transit([*(folder / door["incoming"] for folder in confined), transit]),
        "folders": {str(path): held_as(path) for path in (*deposits.parents, deposits, transit)},
        "sources": {
            folder.name: {
                "confined": held_as(folder),
                "incoming": held_as(folder / door["incoming"]),
                "reports": held_as(folder / door["reports"]),
            }
            for folder in confined
        },
        "declared": sorted(source["account"] for source in door["sources"]),
        "let_in": members(door["group"]),
        "with_keys": sorted(
            path.name for path in Path(settings["authorizedkeysfile"]).parent.iterdir()
        )
        if "authorizedkeysfile" in settings
        else None,
        "settings": settings,
        "units": units,
        "keys": kept_in_memory(Path(intake["keys"])),
        "certificate": closed_to_others(Path(intake["certificate"], "host.key")),
        "zones": zones_agree(intake),
    }


def digest_of(file: Path) -> str:
    """A file's SHA-256; nothing when there is no such file."""
    if not file.is_file():
        return ""
    with file.open("rb") as held:
        return hashlib.file_digest(held, "sha256").hexdigest()


def vocabulary_state(vocabulary: dict[str, Any]) -> dict[str, Any]:
    """The site's files this host keeps, those the warehouse was worked out with, and the result."""
    folder = Path(vocabulary["folder"])
    applied = database_answers(APPLIED, "--dbname=warehouse")
    counted = database_answers(GIVEN_MEANING, "--dbname=warehouse") or [["0", "0", "0"]]
    concepts, said, without_sex = map(int, counted[0])
    return {
        "kept": {"archive": digest_of(folder / "athena.zip"), "map": digest_of(folder / "map.csv")},
        "applied": dict(zip(("archive", "map"), applied[0], strict=True)) if applied else None,
        "mapped": vocabulary["mapped"],
        "concepts": concepts,
        "said": said,
        "without_sex": without_sex,
        "list": unit_properties("eds-blueprint-unmapped.timer"),
        "listed": (folder / "unmapped.csv").is_file(),
    }


def completeness_state(completeness: dict[str, Any]) -> dict[str, Any]:
    """The report made now, and whoever else might read it."""
    folder = Path(completeness["folder"])
    made = {path.name: path.stat().st_mtime for path in folder.glob("completeness.*")}
    output_of(["systemctl", "start", "eds-blueprint-completeness.service"])
    files = {path.name: path.stat() for path in folder.glob("completeness.*")}
    return {
        "timer": unit_properties("eds-blueprint-completeness.timer"),
        "service": unit_properties("eds-blueprint-completeness.service"),
        "made": sorted(name for name, seen in files.items() if seen.st_mtime > made.get(name, 0)),
        "open": sorted(name for name, seen in files.items() if seen.st_mode & 0o077),
        "sources": [
            line.split("`")[1]
            for line in (folder / "completeness.md").read_text(encoding="utf-8").splitlines()
            if line.startswith("## Source `")
        ]
        if "completeness.md" in files
        else [],
        "deposited": sorted(
            source for (source,) in database_answers(SOURCES, "--dbname=warehouse") or []
        ),
    }


def database_state(identity: dict[str, Any]) -> dict[str, Any]:
    """Who signs in to the provider's database, by what, and how the provider reaches it."""
    accounts = database_answers(SIGNING_IN)
    sessions = database_answers(SESSIONS, f"--set=account={identity['account']}")
    listens = database_answers("show listen_addresses;")
    return {
        "accounts": accounts and [{"name": name, "password": has == "t"} for name, has in accounts],
        "ways_in": ways_in(),
        "sessions": sessions
        and [{"tls": tls == "t", "certificate": shown} for tls, shown in sessions],
        "listens": listens and sorted(address.strip() for address in listens[0][0].split(",")),
    }


def conflicts(
    people: list[dict[str, Any]], identifying: set[str], research: set[str]
) -> list[dict[str, Any]]:
    """Accounts that hold both an identifying profile and a research-data profile."""
    found = []
    for person in people:
        held = set(person["groups"])
        if held & identifying and held & research:
            found.append(person)
    return found


def credentials_held(identity: dict[str, Any]) -> list[bool] | None:
    """For each source of people, whether its password is a reference to the vault.

    Read in the provider's database, where a password typed in would sit and be
    saved with every backup of it; only whether it is a reference is reported.
    """
    done = subprocess.run(  # noqa: S603 - a fixed question, asked as the database's own account
        [*DATABASE, f"--dbname={identity['database']}", f"--set=storage={identity['storage']}"],
        input=CREDENTIALS,
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode != 0:
        return None
    return [bool(VAULT_REFERENCE.fullmatch(held)) for held in done.stdout.splitlines() if held]


def kept_in_memory(secret: Path) -> dict[str, Any]:
    """Where a secret file of this host lives, and whether a copy is on a disk."""
    return {
        "path": str(secret),
        "filesystem": (output_of([*FILESYSTEM_OF, str(secret)]) or "").strip(),
        "on_disk": kept_on_disk(secret),
    } | (closed_to_others(secret) or {})


def identity_state(identity: dict[str, Any], traces: dict[str, Any] | None) -> dict[str, Any]:
    """How the identity provider stands, who administers it, and how people sign in."""
    passwords = Path(identity["passwords_file"])
    vault = Path(identity["directory_vault"])
    state: dict[str, Any] = {
        "service": unit_state(identity["service"]),
        "key": closed_to_others(Path(identity["key"])),
        "database": database_state(identity),
        "passwords_file": {
            "path": str(passwords),
            "present": passwords.is_file(),
            "text": passwords.read_text(encoding="utf-8") if passwords.is_file() else None,
        },
        "renewal": {
            "tool": Path(identity["renew_tool"]).is_file(),
            "wrapper": Path(identity["renew_wrapper"]).is_file(),
            "timer": unit_state(identity["renew_timer"]),
            "days": identity["renew_days"],
            "groups": identity["renew_groups"],
        },
        "administered": False,
        "vault": {
            "folder": closed_to_others(vault),
            "held": [kept_in_memory(held) for held in sorted(vault.glob("*"))]
            if vault.is_dir()
            else [],
        },
    }
    provider = Provider(identity)
    try:
        if provider.sign_in():
            people = provider.people_groups()
            state |= {
                "administered": True,
                "administration": provider.administration(),
                "realm": provider.held(identity["settings"]),
                "manager_roles": provider.manager_roles(identity["identity_manager"]),
                "accounts": people,
                "conflicting_accounts": conflicts(
                    people,
                    set(identity["identifying_groups"]),
                    set(identity["research_groups"]),
                ),
                "trial": sign_in_trial(provider, identity, traces),
                "sources": provider.sources(identity["storage"], identity["copier"]),
                "credentials": credentials_held(identity),
            }
            # The trial may have left nothing; re-read accounts after it swept.
            people = provider.people_groups()
            state["accounts"] = people
            state["conflicting_accounts"] = conflicts(
                people,
                set(identity["identifying_groups"]),
                set(identity["research_groups"]),
            )
    except OSError as error:
        state["error"] = str(error)
    return state


# What sshd decides of an administrator coming in from elsewhere, among all it says.
DOOR_SETTINGS = (
    "allowusers",
    "allowgroups",
    "permitrootlogin",
    "authenticationmethods",
    "pubkeyauthentication",
    "trustedusercakeys",
    "authorizedkeysfile",
    "authorizedprincipalsfile",
    "passwordauthentication",
    "kbdinteractiveauthentication",
    "hostbasedauthentication",
    "gssapiauthentication",
    "permitemptypasswords",
    "loglevel",
    "allowagentforwarding",
    "x11forwarding",
    "permittunnel",
    "allowstreamlocalforwarding",
    "gatewayports",
    "permituserenvironment",
    "permituserrc",
    "allowtcpforwarding",
    "permitopen",
    "disableforwarding",
)
# Where the door is asked about: a documentation address, no host of the platform's.
SOMEWHERE = "192.0.2.1"
# What `sudo --list` says of an account it lets run a command as another one.
MAY_RUN = "may run the following commands"
GZIP_MAGIC = b"\x1f\x8b"
# How old a recorded session may be to be one the proofs just opened.
RECENT_SECONDS = 3600
# What the proofs' session as root prints, and how: its line, letters `a` to `f` in capitals.
SESSION_LINE = "session {marker}"
SHOWN = str.maketrans("abcdef", "ABCDEF")


def logged(certificate: dict[str, Any]) -> str:
    """How sshd names a certificate it let in. Put together here, so that the
    proofs' own request, which sudo logs, does not hold it."""
    return f"ID {certificate['key_id']} (serial {certificate['serial']})"


def door_state(administrator: str) -> dict[str, str] | None:
    """The settings sshd runs with for an administrator who comes in from elsewhere."""
    said = output_of(
        ["sshd", "-T", "-C", f"user={administrator},host=workstation,addr={SOMEWHERE}"]
    )
    if said is None:
        return None
    settings: dict[str, str] = {}
    for line in said.splitlines():
        name, _, value = line.partition(" ")
        if name in DOOR_SETTINGS:
            # A setting of several values may come a line each.
            settings[name] = (
                f"{settings[name]} {value.strip()}" if name in settings else value.strip()
            )
    return settings


def fingerprint(line: str) -> str | None:
    """The SHA-256 fingerprint ssh shows of a public key written as one OpenSSH line."""
    fields = line.split()
    if len(fields) < 2:
        return None
    try:
        blob = base64.b64decode(fields[1], validate=True)
    except ValueError:
        return None
    return "SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip("=")


def fingerprints(text: str | None) -> list[str] | None:
    """The fingerprints of the keys a file of OpenSSH public keys holds, one a line."""
    if text is None:
        return None
    return sorted(
        found
        for line in text.splitlines()
        if line.strip() and not line.startswith("#") and (found := fingerprint(line))
    )


def read_text(path: str) -> str | None:
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError:
        return None


def may_act_as_another() -> list[str]:
    """The accounts sudo lets run a command as another account, root left aside."""
    allowed = []
    for entry in pwd.getpwall():
        if entry.pw_name == "root":
            continue
        listed = subprocess.run(  # noqa: S603 - sudo, asked about an account of this host
            ["/usr/bin/sudo", "--list", f"--other-user={entry.pw_name}", "--non-interactive"],
            capture_output=True,
            text=True,
            check=False,
            env=os.environ | {"LC_ALL": "C"},
        )
        if MAY_RUN in listed.stdout:
            allowed.append(entry.pw_name)
    return sorted(allowed)


def members(group: str) -> list[str] | None:
    try:
        return sorted(grp.getgrnam(group).gr_mem)
    except KeyError:
        return None


def recorded_sessions(store: Path, access: dict[str, Any], wait: float) -> dict[str, Any]:
    """The sessions the store holds of the proofs' command, by the host that sent them."""
    line = SESSION_LINE.format(marker=access["marker"])
    deadline = time.monotonic() + wait
    while True:
        found = {}
        for log in store.glob("*/*/*/log.json"):
            try:
                if log.stat().st_mtime < time.time() - RECENT_SECONDS:
                    continue
                record = json.loads(log.read_text(encoding="utf-8"))
                shown = log.with_name("ttyout").read_bytes()
            except (OSError, ValueError):
                continue
            if line not in " ".join(record.get("runargv") or []):
                continue
            if shown.startswith(GZIP_MAGIC):
                shown = gzip.decompress(shown)
            found[record.get("submithost", "")] = {
                "by": record.get("submituser"),
                "as": record.get("runuser"),
                "shown": line.translate(SHOWN).encode() in shown,
                "open_to_others": bool(stat.S_IMODE(log.parent.stat().st_mode) & 0o077),
            }
        if len(found) >= len(access["senders"]) or time.monotonic() > deadline:
            return found
        time.sleep(0.5)


def sessions_store_state(
    sessions: dict[str, Any], traces: dict[str, Any], access: dict[str, Any]
) -> dict[str, Any]:
    """On the collector: the store of sessions, and what the administrator's tries left."""
    store = Path(sessions["store"])
    held = store.stat() if store.is_dir() else None
    traces_store = Path(traces["store"])
    wait = float(traces["wait"])
    return {
        "path": str(store),
        "service": unit_state(sessions["service"]),
        "owner": held.st_uid if held else None,
        "open_to_others": bool(held and stat.S_IMODE(held.st_mode) & 0o077),
        "recorded": recorded_sessions(store, access, wait) if held else {},
        # The servers' own words, in the trace store: who came in with which
        # certificate, and the command sudo ran for them.
        "certificate": marked(traces_store, logged(access["certificate"]), access["senders"], wait),
        "emergency": marked(traces_store, logged(access["emergency"]), [access["bastion"]], wait)
        if access["emergency"]
        else None,
        "commands": marked(
            traces_store, SESSION_LINE.format(marker=access["marker"]), access["senders"], wait
        ),
    }


def administration_state(administration: dict[str, Any], traces: dict[str, Any]) -> dict[str, Any]:
    """Who may get in and act as root on this host; on the collector, what their sessions left."""
    access = administration["access"]
    sessions = traces["sessions"]
    return {
        "declared": sorted(administration["administrators"]),
        "door": door_state(access["administrator"]),
        "trusted": fingerprints(read_text(administration["trusted"])),
        "emergency_key": fingerprints(administration["emergency_key"]),
        "authority_key": fingerprints(read_text(administration["authority_key"]))
        if administration["authority"]
        else None,
        "may_act_as_another": may_act_as_another(),
        "group": members(administration["group"]),
        "held": unit_state(sessions["held_service"]),
        "held_store": sessions["held_store"],
        "purged": purged_stores(traces["purge_unit"]),
        "store": sessions_store_state(sessions, traces, access) if traces["collector"] else None,
    }


def backup_tool(backups: dict[str, Any], *arguments: str, stdin: str | None = None) -> Any:
    """What the host's backup tool answers, read as JSON; None when it fails."""
    done = subprocess.run(  # noqa: S603 - the site's own tool, with its own settings
        [sys.executable, backups["tool"], *arguments],
        input=stdin,
        capture_output=True,
        text=True,
        timeout=BACKUP_SECONDS,
        check=False,
    )
    return json.loads(done.stdout) if done.returncode == 0 else {"error": done.stderr.strip()}


def plant_old_month(settings: dict[str, Any], month: str) -> bool:
    """Puts on the storage, with the host's key, a repository of a month long gone."""
    storage = settings["storage"]
    with tempfile.NamedTemporaryFile("w", suffix=".f") as planted:
        planted.write("planted by the proofs\n")
        planted.flush()
        batch = [
            f"-mkdir {storage['path']}",
            f"-mkdir {storage['path']}/{month}",
            f"put {planted.name} {storage['path']}/{month}/kopia.repository.f",
        ]
        done = subprocess.run(  # noqa: S603 - OpenSSH's client, the host's own key and storage
            [
                settings["sftp"],
                "-b",
                "-",
                "-P",
                str(storage["port"]),
                "-i",
                settings["key"],
                "-o",
                "IdentitiesOnly=yes",
                "-o",
                f"UserKnownHostsFile={settings['known_hosts']}",
                "-o",
                "StrictHostKeyChecking=yes",
                "-o",
                "BatchMode=yes",
                f"{storage['account']}@{storage['host']}",
            ],
            input="\n".join(batch) + "\n",
            capture_output=True,
            text=True,
            timeout=BACKUP_SECONDS,
            check=False,
        )
    return done.returncode == 0


def backup_state(backups: dict[str, Any], traces: dict[str, Any] | None) -> dict[str, Any]:
    """How this host saves; what one more run did, and what reached the storage."""
    settings_file = Path(backups["settings"])
    settings = json.loads(settings_file.read_text(encoding="utf-8"))
    today = datetime.now(UTC).date().replace(day=1)
    old = (today - timedelta(days=100)).strftime("%Y-%m")
    planted = plant_old_month(settings, old)
    started = datetime.now(UTC) - timedelta(seconds=1)
    ran = subprocess.run(  # noqa: S603 - a fixed unit of the platform
        ["systemctl", "start", backups["service"]],  # noqa: S607
        capture_output=True,
        text=True,
        timeout=BACKUP_SECONDS,
        check=False,
    )
    state: dict[str, Any] = {
        "timer": unit_state(backups["timer"]),
        "ran": ran.returncode == 0,
        "run": unit_state(backups["service"]),
        "said": output_of(
            [
                "journalctl",
                "--unit",
                backups["service"],
                "--since",
                started.strftime("%Y-%m-%d %H:%M:%S UTC"),
                "--output",
                "cat",
            ]
        ),
        "described": backup_tool(backups, "describe"),
        "planted": old if planted else None,
        "files": {
            name: closed_to_others(Path(settings[name]))
            for name in ("key", "password", "known_hosts")
        }
        | {"settings": closed_to_others(settings_file)},
    }
    if traces is not None and traces["collector"] and Path(traces["store"]).is_dir():
        store, marker = Path(traces["store"]), traces["marker"]
        state["clear_at_the_source"] = shows_latest(store, marker)
        state["stored"] = backup_tool(
            backups, "unreadable", "--since", started.isoformat(), stdin=marker
        )
        # The search through what was stored must be one that could succeed:
        # once decrypted, the same backup shows the line.
        with tempfile.TemporaryDirectory(dir=REHEARSAL_PARENT) as scratch:
            into = Path(scratch, "traces")
            restored = backup_tool(backups, "restore", "--source", str(store), "--into", str(into))
            state["restored"] = restored
            state["clear_once_restored"] = "error" not in restored and shows_latest(into, marker)
    return state


def shows_latest(store: Path, marker: str) -> bool:
    """Whether a sender's latest day of traces, in a store, names the marker."""
    latest = [
        days[-1]
        for sender in store.iterdir()
        if sender.is_dir() and (days := sorted(sender.glob("*.log")))
    ]
    return any(holds(day, marker, written) for day in latest)


def runs(described: dict[str, Any] | None, service: str) -> bool:
    """Whether this host is the one that runs a service of the platform."""
    return described is not None and bool(described[service])


def projects_state(workspaces: dict[str, Any]) -> dict[str, Any]:
    """What each project's workspace holds and who reads it, beside what the warehouse knows.

    Nobody is named, nor numbered: only how many are where they should not be.
    """
    # Only the host that copies projects has it.
    import psycopg

    told = json.loads(Path(workspaces["settings"]).read_text(encoding="utf-8"))
    certificate = Path(workspaces["certificate"])
    # As its timer does every minute.
    keeping = output_of(["systemctl", "start", f"{workspaces['units'][0]}.service"])
    found = {}
    with psycopg.connect(
        **told["workspaces"],
        dbname="workspaces",
        user="eds_extraction",
        sslmode="verify-full",
        sslrootcert=str(certificate / "root_ca.crt"),
        sslcert=str(certificate / "host.crt"),
        sslkey=str(certificate / "host.key"),
        connect_timeout=10,
        autocommit=True,
    ) as connection:
        for (schema,) in connection.execute(WORKSPACES).fetchall():
            people = connection.execute(
                f"select person_id, person_source_value from {schema}.person".encode()  # noqa: S608
            ).fetchall()
            numbers = ", ".join(str(int(number)) for number, _ in people)
            pseudonyms = ", ".join(f"'\\x{bytes.fromhex(one).hex()}'" for _, one in people)
            slug = schema.removeprefix("s_").replace("_", "-")
            counted = database_answers(
                KNOWN_OF_A_PROJECT.format(slug=slug, numbers=numbers, pseudonyms=pseudonyms),
                "--dbname=warehouse",
            )
            if not counted:
                raise RuntimeError(f"the warehouse does not say who is in `{slug}`")
            strangers, shared, left = map(int, counted[0])
            found[slug] = {
                "people": len(people),
                "strangers": strangers,
                "shared": shared,
                "left": left,
                "tables": [name for (name,) in connection.execute(TABLES_OF, [schema]).fetchall()],
                "read_by": [
                    name
                    for (name,) in connection.execute(
                        READ_BY, {"table": f"{schema}.person"}
                    ).fetchall()
                ],
            }
    return {
        "kept": keeping is not None,
        "units": {
            f"{name}.{kind}": unit_properties(f"{name}.{kind}")
            for name in workspaces["units"]
            for kind in ("service", "timer")
        },
        "declared": Path(told["projects"]).read_text(encoding="utf-8"),
        "workspaces": found,
    }


def workspace_state() -> dict[str, str]:
    """What this host runs for a project, and whether its database audits queries."""

    def run(argv: list[str]) -> str:
        done = subprocess.run(  # noqa: S603 - a fixed command, arguments passed as a list
            argv, capture_output=True, text=True, timeout=60, check=False
        )
        return done.stdout.strip() if done.returncode == 0 else ""

    return {
        "python": run(["python3", "-c", "print(1)"]),
        "r": run(["Rscript", "-e", "cat(1)"]),
        "libraries": run(
            [
                "runuser",
                "--user=postgres",
                "--",
                "psql",
                "--no-psqlrc",
                "--tuples-only",
                "--no-align",
                "--command=show shared_preload_libraries",
            ]
        ),
    }


def main() -> None:
    warnings.simplefilter("ignore", DeprecationWarning)  # offering old protocols is the point
    request = json.loads(sys.argv[1])
    if "people" in request:
        json.dump(keep_people(request["people"]), sys.stdout)
        return
    timeout: float = request["timeout"]
    identity = held_identity(request["pki"])
    targets: list[tuple[str, int]] = [(address, port) for address, port in request["targets"]]
    with ThreadPoolExecutor(max_workers=64) as pool:
        outcomes = pool.map(lambda target: attempt(target[0], target[1], timeout), targets)
        connections = [
            {"address": address, "port": port, "outcome": outcome}
            for (address, port), outcome in zip(targets, outcomes, strict=True)
        ]
    observation = {
        "address": own_address(targets[0][0]),
        "connections": connections,
        "table": output_of(TABLE),
        "ruleset_file": RULESET_FILE.read_text() if RULESET_FILE.is_file() else None,
        "loads_at_boot": (output_of(AT_BOOT) or "").strip() == "enabled",
        "listeners": [
            listener(target, timeout, request["tls"], identity) for target in listening()
        ],
        "pki": certificate_state(request["pki"], timeout) if request["pki"] else None,
        "authority": authority_state(request["pki"])
        if runs(request["pki"], "runs_authority")
        else None,
        "secrets": secrets_state(request["secrets"], timeout)
        if runs(request["secrets"], "host")
        else None,
        "traces": trace_state(request["traces"]) if request["traces"] else None,
        "identity": identity_state(request["identity"], request["traces"])
        if runs(request["identity"], "host")
        else None,
        "administration": administration_state(request["administration"], request["traces"])
        if request["administration"]
        else None,
        "databases": databases_state(request["databases"], request["pki"], timeout)
        if request["databases"]
        else None,
        "intake": intake_state(request["intake"]) if runs(request["intake"], "host") else None,
        "team": team_state(request["team"]) if runs(request["team"], "host") else None,
        "officer": officer_state(request["officer"]) if runs(request["officer"], "host") else None,
        "mail": mail_state(request["mail"]) if request["mail"] else None,
        "vocabulary": vocabulary_state(request["vocabulary"])
        if runs(request["vocabulary"], "host")
        else None,
        "completeness": completeness_state(request["completeness"])
        if runs(request["completeness"], "host")
        else None,
        "workspace": workspace_state() if runs(request["workspace"], "host") else None,
        "projects": projects_state(request["workspace"])
        if runs(request["workspace"], "source")
        else None,
        # Last: the run it makes saves what the observation left in the trace store.
        "backups": backup_state(request["backups"], request["traces"])
        if runs(request["backups"], "saves")
        else None,
        "accounts": accounts(),
    }
    json.dump(observation, sys.stdout)


if __name__ == "__main__":
    main()
