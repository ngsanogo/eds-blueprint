#!/usr/bin/env python3
"""Saves a host's state, encrypted, to the site's storage, and restores it.

Runs as root on a host of the platform, with nothing but the standard library,
Kopia and OpenSSH's SFTP client. Its settings, written by the deployment
(`deploy/roles/backup`), say what the host saves and where; the keys it uses
are files that root alone reads, and none of them is ever put on a command line.

A host saves into one repository per calendar month (UTC) on the site's
storage. The month's repository is made at the month's first run, under a key
of its own; the one before is kept for restores; older ones are deleted whole.
A restore can so go back at least a month, and nothing the host wrote stays on
the storage more than `LONGEST_DAYS` days.

    backup.py connect      reach this month's repository, making it if needed
    backup.py run          prepare, save, check, delete what is too old
    backup.py restore --source PATH --into DIR
    backup.py rehearse     restore every source apart, compare
    backup.py describe     the repositories and what they hold, in JSON
    backup.py unreadable --since TIME    reads a needle on standard input

Its settings are always read from `SETTINGS`, which the deployment writes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# What every repository is made with. As the project reads ANSSI's guide to
# cryptographic mechanisms (ANSSI-PG-083 v3.00, §2.1.2.1 and §2.1.3), AES-GCM
# and HMAC with SHA-256 are among its conforming examples; the guide does not
# cover a key derived from a password, so PBKDF2 does not rest on it.
ENCRYPTION = "AES256-GCM-HMAC-SHA256"
HASH = "HMAC-SHA256"
KEY_DERIVATION = "pbkdf2-sha256-600000"
# A repository takes a calendar month of runs and is deleted at the first run
# of the month after the next one: two months of 31 days at most, and that night.
LONGEST_DAYS = 63
# Where the deployment writes what a host saves, where, and with which keys.
SETTINGS = Path("/etc/eds-blueprint/backup/settings.json")
# Within its month a repository keeps every snapshot: what bounds it is its deletion.
KEPT_SNAPSHOTS = 1000
MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
# Blobs that hold what was saved, as opposed to the repository's own records.

type Runner = Callable[
    [Sequence[str], dict[str, str], bytes | None], subprocess.CompletedProcess[bytes]
]


class BackupError(Exception):
    """Something kept a backup or a restore from happening; the message says what."""


def run_command(
    argv: Sequence[str], env: dict[str, str], stdin: bytes | None
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(argv, env=env, input=stdin, capture_output=True, check=False)  # noqa: S603


@dataclass(frozen=True)
class Storage:
    host: str
    port: int
    account: str
    path: str


@dataclass(frozen=True)
class Dump:
    """A command whose output is what is saved of something that cannot be copied as it runs."""

    argv: tuple[str, ...]
    into: Path


@dataclass(frozen=True)
class Settings:
    kopia: str
    ssh: str
    sftp: str
    storage: Storage
    key: Path
    known_hosts: Path
    password: Path
    state: Path
    cache: Path
    rehearsal: Path
    verify_percent: int
    sources: tuple[Path, ...]
    dumps: tuple[Dump, ...]

    @classmethod
    def read(cls, file: Path) -> Settings:
        """The settings in `file`, which only the account running the tool may write.

        They name commands the tool runs, as root on a host: a file someone
        else could write would let them run anything.
        """
        try:
            written_by_another(file)
            data = json.loads(file.read_text(encoding="utf-8"))
            storage = data["storage"]
            settings = cls(
                kopia=str(data["kopia"]),
                ssh=str(data["ssh"]),
                sftp=str(data["sftp"]),
                storage=Storage(
                    host=str(storage["host"]),
                    port=int(storage["port"]),
                    account=str(storage["account"]),
                    path=str(storage["path"]).rstrip("/"),
                ),
                key=Path(data["key"]),
                known_hosts=Path(data["known_hosts"]),
                password=Path(data["password"]),
                state=Path(data["state"]),
                cache=Path(data["cache"]),
                rehearsal=Path(data["rehearsal"]),
                verify_percent=int(data["verify_percent"]),
                sources=tuple(Path(source) for source in data["sources"]),
                dumps=tuple(
                    Dump(argv=tuple(dump["argv"]), into=Path(dump["into"]))
                    for dump in data.get("dumps", [])
                ),
            )
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise BackupError(f"cannot read the settings in {file}: {error!r}") from error
        # Kopia splits the options it hands OpenSSH at each space.
        if any(" " in str(path) for path in (settings.key, settings.known_hosts)):
            raise BackupError(f"{file}: the key and known_hosts paths may not hold a space")
        if not 0 <= settings.verify_percent <= 100:
            raise BackupError(
                f"{file}: `verify_percent` is a percentage, not {settings.verify_percent}"
            )
        if not settings.sources:
            raise BackupError(f"{file}: no source to save")
        if not all(source.is_absolute() for source in settings.sources):
            raise BackupError(f"{file}: every source is an absolute path")
        if not settings.rehearsal.is_absolute():
            raise BackupError(f"{file}: the rehearsal directory is an absolute path")
        return settings


def written_by_another(path: Path) -> None:
    """Refuses a file or directory that an account but this one may write."""
    held = path.stat()
    if held.st_uid != os.geteuid() or held.st_mode & 0o022:
        raise BackupError(
            f"{path} may be written by another account than the one running this tool"
        )


def month_of(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m")


def month_before(month: str) -> str:
    year, number = (int(part) for part in month.split("-"))
    return f"{year - 1}-12" if number == 1 else f"{year}-{number - 1:02d}"


def expired(months: Sequence[str], current: str) -> list[str]:
    """The months older than the one before the current: their repositories go whole."""
    kept = month_before(current)
    return sorted(month for month in months if MONTH.match(month) and month < kept)


def moment(text: str) -> datetime:
    """A time as Kopia prints it, nanoseconds and all."""
    trimmed = re.sub(r"(\.\d{6})\d+", r"\1", text.strip()).replace("Z", "+00:00")
    found = datetime.fromisoformat(trimmed)
    return found if found.tzinfo else found.replace(tzinfo=UTC)


def _said(result: subprocess.CompletedProcess[bytes]) -> str:
    lines = [line.strip() for line in result.stderr.decode(errors="replace").splitlines()]
    return next((line for line in reversed(lines) if line), f"exit status {result.returncode}")


class Host:
    """A host's backups: its settings, its keys, and the commands that reach the storage."""

    def __init__(self, settings: Settings, runner: Runner = run_command) -> None:
        self.settings = settings
        self.runner = runner
        try:
            password = settings.password.read_text(encoding="utf-8").strip()
        except OSError as error:
            raise BackupError(f"cannot read the repository password: {error!r}") from error
        if not password:
            raise BackupError(f"{settings.password} is empty")
        self.env = {
            "KOPIA_PASSWORD": password,
            "KOPIA_CHECK_FOR_UPDATES": "false",
            "HOME": str(settings.state),
            "PATH": "/usr/sbin:/usr/bin:/sbin:/bin",
            "LC_ALL": "C.UTF-8",
        }

    # The storage, through SFTP: which months it holds, and deleting one.

    def _ssh_options(self) -> list[str]:
        """How OpenSSH reaches the storage: with the host's key, and its host key alone."""
        return [
            "-i",
            str(self.settings.key),
            "-o",
            "IdentitiesOnly=yes",
            "-o",
            f"UserKnownHostsFile={self.settings.known_hosts}",
            "-o",
            "GlobalKnownHostsFile=/dev/null",
            "-o",
            "StrictHostKeyChecking=yes",
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=30",
        ]

    def _sftp(self, commands: Sequence[str]) -> subprocess.CompletedProcess[bytes]:
        storage = self.settings.storage
        argv = [
            self.settings.sftp,
            "-b",
            "-",
            "-P",
            str(storage.port),
            *self._ssh_options(),
            f"{storage.account}@{storage.host}",
        ]
        return self.runner(argv, self.env, "".join(f"{line}\n" for line in commands).encode())

    def months(self) -> list[str]:
        """The months whose repositories are on the storage."""
        path = self.settings.storage.path
        listed = self._sftp([f"-mkdir {path}", f"ls -1 {path}"])
        if listed.returncode != 0:
            raise BackupError(f"cannot list {path} on the storage: {_said(listed)}")
        names = [
            line.strip().rstrip("/").rsplit("/", 1)[-1]
            for line in listed.stdout.decode(errors="replace").splitlines()
            if line.strip() and not line.startswith("sftp>")
        ]
        return sorted(name for name in names if MONTH.match(name))

    def delete(self, month: str) -> None:
        directory = f"{self.settings.storage.path}/{month}"
        deleted = self._sftp(
            [f"-rm {directory}/*", f"-rm {directory}/.shards", f"rmdir {directory}"]
        )
        if deleted.returncode != 0:
            raise BackupError(f"cannot delete the repository of {month}: {_said(deleted)}")
        self.config(month).unlink(missing_ok=True)
        shutil.rmtree(self.settings.cache / month, ignore_errors=True)

    # A month's repository, through Kopia.

    def config(self, month: str) -> Path:
        return self.settings.state / f"{month}.config"

    def kopia(self, month: str, *arguments: str) -> subprocess.CompletedProcess[bytes]:
        argv = [
            self.settings.kopia,
            *arguments,
            f"--config-file={self.config(month)}",
            "--disable-file-logging",
            "--disable-content-log",
        ]
        return self.runner(argv, self.env, None)

    def _storage_flags(self, month: str) -> list[str]:
        storage = self.settings.storage
        return [
            "sftp",
            f"--path={storage.path}/{month}",
            f"--host={storage.host}",
            f"--username={storage.account}",
            # OpenSSH, not Kopia's own client: in the project's trials with the
            # locked version, that client asked for a host key of the type the
            # server prefers rather than of the type it was given.
            "--external",
            f"--ssh-command={self.settings.ssh}",
            f"--ssh-args={' '.join(['-p', str(storage.port), *self._ssh_options()])}",
            "--flat",
            "--no-persist-credentials",
            f"--cache-directory={self.settings.cache / month}",
        ]

    def connect(self, month: str, *, make: bool) -> None:
        """Reach the month's repository; make it first if asked and it does not exist."""
        if self.config(month).is_file():
            return
        self.settings.state.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.settings.cache.mkdir(mode=0o700, parents=True, exist_ok=True)
        tried = []
        if make:
            path = self.settings.storage.path
            self._sftp([f"-mkdir {path}", f"-mkdir {path}/{month}"])
            made = self.kopia(
                month,
                "repository",
                "create",
                *self._storage_flags(month),
                f"--encryption={ENCRYPTION}",
                f"--block-hash={HASH}",
                f"--format-block-key-derivation-algorithm={KEY_DERIVATION}",
                f"--description={self.settings.storage.account} {month}",
            )
            if made.returncode == 0:
                self._keep_everything(month)
                return
            tried.append(_said(made))
            self.config(month).unlink(missing_ok=True)
        reached = self.kopia(month, "repository", "connect", *self._storage_flags(month))
        if reached.returncode == 0:
            return
        tried.append(_said(reached))
        self.config(month).unlink(missing_ok=True)
        storage = self.settings.storage
        raise BackupError(
            f"cannot reach the repository of {month} as `{storage.account}` on "
            f"{storage.host}:{storage.port}: {'; '.join(tried)}"
        )

    def _keep_everything(self, month: str) -> None:
        kept = self.kopia(
            month,
            "policy",
            "set",
            "--global",
            f"--keep-latest={KEPT_SNAPSHOTS}",
            "--keep-hourly=0",
            "--keep-daily=0",
            "--keep-weekly=0",
            "--keep-monthly=0",
            "--keep-annual=0",
            "--compression=none",
        )
        if kept.returncode != 0:
            raise BackupError(f"cannot set what the repository of {month} keeps: {_said(kept)}")

    def snapshots(self, month: str, source: Path) -> list[dict[str, Any]]:
        listed = self.kopia(month, "snapshot", "list", str(source), "--json")
        if listed.returncode != 0:
            raise BackupError(f"cannot list the snapshots of {source} in {month}: {_said(listed)}")
        found = json.loads(listed.stdout or b"[]")
        return sorted(found, key=lambda snapshot: moment(snapshot["startTime"]))


def prepare(dump: Dump, runner: Runner, env: dict[str, str]) -> None:
    """Writes what the dump's command prints, whole or not at all, for root alone."""
    dump.into.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=dump.into.parent, prefix=f".{dump.into.name}.")
    os.close(handle)
    written = Path(temporary)
    try:
        result = runner(dump.argv, env, None)
        if result.returncode != 0:
            raise BackupError(f"`{dump.argv[0]}` failed for {dump.into}: {_said(result)}")
        with written.open("wb") as out:
            out.write(result.stdout)
            out.flush()
            os.fsync(out.fileno())
        written.chmod(0o600)
        written.replace(dump.into)
    finally:
        written.unlink(missing_ok=True)


def save(host: Host, now: datetime) -> list[str]:
    """One night's run. Goes as far as it can and returns what failed."""
    settings = host.settings
    failed = []
    for dump in settings.dumps:
        try:
            prepare(dump, host.runner, host.env)
        except (BackupError, OSError) as error:
            failed.append(str(error))
    month = month_of(now)
    host.connect(month, make=True)
    for source in settings.sources:
        if not source.exists():
            failed.append(f"{source} does not exist: nothing saved of it")
            continue
        taken = host.kopia(month, "snapshot", "create", str(source))
        if taken.returncode != 0:
            failed.append(f"{source} was not saved: {_said(taken)}")
        else:
            print(f"{source}: saved in the repository of {month}")
    checked = host.kopia(
        month, "snapshot", "verify", f"--verify-files-percent={settings.verify_percent}"
    )
    if checked.returncode != 0:
        failed.append(f"reading back the repository of {month} failed: {_said(checked)}")
    else:
        print(f"{month}: {settings.verify_percent} % of the files read back and found intact")
    for old in expired(host.months(), month):
        try:
            host.delete(old)
            print(f"{old}: repository deleted, older than the month before")
        except BackupError as error:
            failed.append(str(error))
    return failed


def restore(host: Host, source: Path, into: Path, now: datetime) -> dict[str, Any]:
    """Restores the latest snapshot of `source` into `into`, from this month or the one before."""
    month = month_of(now)
    for candidate in (month, month_before(month)):
        try:
            host.connect(candidate, make=False)
        except BackupError:
            continue
        found = host.snapshots(candidate, source)
        if not found:
            continue
        latest = found[-1]
        restored = host.kopia(candidate, "snapshot", "restore", latest["id"], str(into))
        if restored.returncode != 0:
            raise BackupError(f"cannot restore {source} from {candidate}: {_said(restored)}")
        return {"source": str(source), "month": candidate, "taken": latest["startTime"]}
    raise BackupError(f"no backup of {source} this month or the one before")


def _digest(file: Path, length: int | None = None) -> str:
    """The SHA-256 of a file's first `length` bytes, or of all of it."""
    found = hashlib.sha256()
    left = length
    with file.open("rb") as read:
        while left is None or left > 0:
            chunk = read.read(1 << 20 if left is None else min(1 << 20, left))
            if not chunk:
                break
            found.update(chunk)
            if left is not None:
                left -= len(chunk)
    return found.hexdigest()


def compare(live: Path, apart: Path) -> dict[str, Any]:
    """How what was restored apart stands against what is live.

    A file is the same, or has only grown since it was saved (a journal), or
    has changed, or is gone; a file live that the backup did not hold is new.
    """
    if apart.is_file():
        pairs = [(live, apart, apart.name)]
        newer: list[str] = []
    else:
        restored = sorted(file for file in apart.rglob("*") if file.is_file())
        pairs = [
            (live / file.relative_to(apart), file, str(file.relative_to(apart)))
            for file in restored
        ]
        held = {name for _, _, name in pairs}
        newer = sorted(
            str(file.relative_to(live))
            for file in live.rglob("*")
            if file.is_file() and str(file.relative_to(live)) not in held
        )
    report: dict[str, Any] = {"same": 0, "grown": 0, "changed": [], "gone": [], "new": newer}
    for now_live, saved, name in pairs:
        if not now_live.is_file():
            report["gone"].append(name)
            continue
        size = saved.stat().st_size
        if now_live.stat().st_size == size and _digest(now_live) == _digest(saved):
            report["same"] += 1
        elif now_live.stat().st_size > size and _digest(now_live, size) == _digest(saved):
            report["grown"] += 1
        else:
            report["changed"].append(name)
    return report


def rehearse(host: Host, now: datetime) -> list[dict[str, Any]]:
    """Restores every source apart and compares it with what is live.

    What is restored goes in the settings' rehearsal directory, which must not
    exist yet, in a directory that no other account writes: another account
    could otherwise have made it first, or put a link in its place.
    """
    into = host.settings.rehearsal
    try:
        written_by_another(into.parent)
        into.mkdir(mode=0o700)
    except FileExistsError as error:
        raise BackupError(
            f"{into} exists: a rehearsal restores into a directory of its own"
        ) from error
    except OSError as error:
        raise BackupError(f"cannot make {into}: {error}") from error
    done = []
    for index, source in enumerate(host.settings.sources):
        apart = into / str(index)
        restored = restore(host, source, apart, now)
        done.append(restored | {"apart": str(apart)} | compare(source, apart))
    return done


def describe(host: Host, now: datetime) -> dict[str, Any]:
    """What a proof needs: how this month's repository is made, what the storage and it hold."""
    month = month_of(now)
    host.connect(month, make=False)
    status = host.kopia(month, "repository", "status", "--json")
    blob = host.kopia(month, "blob", "show", "kopia.repository")
    if status.returncode != 0 or blob.returncode != 0:
        raise BackupError(f"cannot read the repository of {month}: {_said(status)}; {_said(blob)}")
    content = json.loads(status.stdout).get("contentFormat", {})
    return {
        "month": month,
        "months": host.months(),
        "encryption": content.get("encryption"),
        "hash": content.get("hash"),
        "key_derivation": json.loads(blob.stdout).get("keyAlgo"),
        "snapshots": {
            str(source): [snapshot["startTime"] for snapshot in host.snapshots(month, source)]
            for source in host.settings.sources
        },
    }


def unreadable(host: Host, since: datetime, needle: bytes, now: datetime) -> dict[str, Any]:
    """Looks for `needle` in what this month's repository received since `since`, as stored."""
    if not needle:
        raise BackupError("nothing to look for")
    month = month_of(now)
    host.connect(month, make=False)
    listed = host.kopia(month, "blob", "list", "--json")
    if listed.returncode != 0:
        raise BackupError(f"cannot list what the repository of {month} holds: {_said(listed)}")
    blobs = [
        blob for blob in json.loads(listed.stdout or b"[]") if moment(blob["timestamp"]) >= since
    ]
    read = 0
    for blob in blobs:
        shown = host.kopia(month, "blob", "show", blob["id"])
        if shown.returncode != 0:
            raise BackupError(f"cannot read the blob {blob['id']}: {_said(shown)}")
        read += len(shown.stdout)
        if needle in shown.stdout:
            return {"blobs": len(blobs), "bytes": read, "found": True}
    return {"blobs": len(blobs), "bytes": read, "found": False}


def main(
    argv: Sequence[str] | None = None, runner: Runner = run_command, settings: Path = SETTINGS
) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("connect", help="reach this month's repository, making it if needed")
    commands.add_parser("run", help="prepare, save, check, and delete what is too old")
    restoring = commands.add_parser("restore", help="restore the latest snapshot of a source")
    restoring.add_argument("--source", type=Path, required=True)
    restoring.add_argument("--into", type=Path, required=True)
    commands.add_parser("rehearse", help="restore every source apart, and compare")
    commands.add_parser("describe", help="the repositories and what they hold, in JSON")
    searching = commands.add_parser("unreadable", help="look for standard input in what was stored")
    searching.add_argument("--since", type=moment, required=True)
    arguments = parser.parse_args(argv)
    now = datetime.now(UTC)
    try:
        host = Host(Settings.read(settings), runner)
        if arguments.command == "connect":
            host.connect(month_of(now), make=True)
            print(f"{month_of(now)}: the repository of the month is reached")
        elif arguments.command == "run":
            failed = save(host, now)
            for problem in failed:
                print(problem, file=sys.stderr)
            return 1 if failed else 0
        elif arguments.command == "restore":
            print(json.dumps(restore(host, arguments.source, arguments.into, now)))
        elif arguments.command == "rehearse":
            print(json.dumps(rehearse(host, now)))
        elif arguments.command == "describe":
            print(json.dumps(describe(host, now)))
        else:
            print(
                json.dumps(unreadable(host, arguments.since, sys.stdin.buffer.read().strip(), now))
            )
    except BackupError as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
