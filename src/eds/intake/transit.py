"""Takes deposits from the folders their sources write in, and empties these.

A source can change a file for as long as it holds it open, wherever the file
is moved: a deposit is copied where its source cannot write, and what the
source wrote is removed. Nothing stays a day, whether it was loaded,
abandoned on its way or impossible to load.

A source chooses the names and the modes of what it writes. This runs with
the right to read and remove them whatever they are, so it opens plain files
alone, follows no link and interprets nothing it copies. It names nothing
that does not bear the name of a deposit: that name could be a patient's.
"""

from __future__ import annotations

import fcntl
import os
import re
import shutil
import stat
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import NamedTuple

from eds.intake.deposit import MANIFEST, Refusal, Report, Rule, Sent, render_report

# The account of a source on the host, and the folder it is confined to.
ACCOUNT = "source-"
# In that folder: what it writes, and what it is answered.
INCOMING = "incoming"
REPORTS = "reports"

# As `DepositId` writes it: the day of the extraction, and its number that day.
NAME = re.compile(r"[0-9]{8}-[0-9]{1,4}")
# A source writes its manifest last; a minute later, nothing is still on its way.
QUIET = timedelta(minutes=1)
# The limit is a day, and this runs every few minutes.
LONGEST_STAY = timedelta(hours=23)
# A deposit holds a manifest and a file for each of a few tables.
MOST_FILES = 50
# What a copy leaves free on the disk.
LEFT_FREE = 1024**3
PIECE = 1024**2
# How often a run that waits for another asks whether it has ended.
ASKED_EVERY_SECONDS = 1.0


class Said(NamedTuple):
    """One line for the host's journal, and whether what it tells is a failure of the host."""

    text: str
    failed: bool = False


@dataclass(frozen=True)
class Places:
    """Where deposits are on the host of the intake zone."""

    # A folder for each source's account, which is confined to it.
    deposits: Path
    # What was taken from them, which the loading's account alone reads.
    transit: Path
    # That account and its group.
    owner: int
    group: int

    @property
    def taken(self) -> Path:
        return self.transit / "taken"

    @property
    def copying(self) -> Path:
        return self.transit / "copying"

    def reports(self, source: str) -> Path:
        return self.deposits / f"{ACCOUNT}{source}" / REPORTS


class BusyError(Exception):
    """Another run of the service is at work on what was deposited."""


@contextmanager
def alone(places: Places, wait: timedelta = timedelta(0)) -> Iterator[None]:
    """Keeps every other run out of the two databases; waits that long at most for its turn.

    A deposit is filed in one zone, then loaded in the other: whoever was
    forgotten between the two would be loaded under a pseudonym nobody has.
    """
    held = os.open(places.transit, os.O_RDONLY | os.O_DIRECTORY)
    try:
        until = time.monotonic() + wait.total_seconds()
        while True:
            try:
                fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= until:
                    raise BusyError("another run is at work on what was deposited") from None
                time.sleep(ASKED_EVERY_SECONDS)
        yield
    finally:
        os.close(held)


class _Found(NamedTuple):
    """What an entry of a source's folder is, seen without opening any file."""

    folder: bool
    files: tuple[str, ...]
    size: int
    # A folder that holds nothing but plain files.
    plain: bool
    # When its oldest file came, and when anything in it last changed. The
    # source can write any other date of a file, but not this one.
    first: datetime
    last: datetime


def order(name: str) -> tuple[str, int]:
    """Deposits in the order of their days, and of their numbers within a day."""
    day, _, number = name.partition("-")
    return day, int(number) if number.isdecimal() else 0


def taken_as(sent: Sent) -> str:
    """The name of a deposit once taken. Neither part holds a dot."""
    return f"{sent.source}.{sent.deposit}"


def sent_as(name: str) -> Sent:
    source, _, deposit = name.partition(".")
    return Sent(source, deposit)


def _moment(seconds: float) -> datetime:
    return datetime.fromtimestamp(seconds, UTC)


@contextmanager
def _folder(path: Path | str, within: int | None = None) -> Iterator[int]:
    """The folder itself, never what a link in its place leads to."""
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=within)
    try:
        yield descriptor
    finally:
        os.close(descriptor)


def _look(incoming: int, name: str) -> _Found:
    own = os.stat(name, dir_fd=incoming, follow_symlinks=False)
    if not stat.S_ISDIR(own.st_mode):
        changed = _moment(own.st_ctime)
        return _Found(False, (), own.st_size, False, changed, changed)
    files: tuple[str, ...] = ()
    held: list[os.stat_result] = []
    plain = True
    for depth, (_, folders, names, folder) in enumerate(os.fwalk(name, dir_fd=incoming)):
        if depth == 0:
            files = tuple(sorted(names))
        plain = plain and not folders
        held += [os.stat(file, dir_fd=folder, follow_symlinks=False) for file in names]
    changes = [one.st_ctime for one in held]
    return _Found(
        folder=True,
        files=files,
        size=sum(one.st_size for one in held),
        plain=plain and all(stat.S_ISREG(one.st_mode) for one in held),
        first=_moment(min(changes, default=own.st_ctime)),
        last=_moment(max([own.st_ctime, *changes])),
    )


def _copy(incoming: int, name: str, files: tuple[str, ...], into: Path) -> None:
    with _folder(name, incoming) as folder:
        for file in files:
            # Should a pipe have taken the file's place, opening it does not wait.
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            with (
                os.fdopen(os.open(file, flags, dir_fd=folder), "rb") as given,
                (into / file).open("xb") as kept,
            ):
                # What it held when it was opened, and not what is still being added.
                left = os.fstat(given.fileno()).st_size
                while left > 0 and (piece := given.read(min(PIECE, left))):
                    kept.write(piece)
                    left -= len(piece)


def _take(places: Places, incoming: int, sent: Sent, found: _Found) -> None:
    name = taken_as(sent)
    copy = places.copying / name
    copy.mkdir(mode=0o700)
    _copy(incoming, sent.deposit, found.files, copy)
    for file in copy.iterdir():
        file.chmod(0o600)
        os.chown(file, places.owner, places.group)
    # A deposit taken bears the moment it came: its day is counted from there.
    # Once given away, the service has no right left to say so.
    os.utime(copy, (found.first.timestamp(),) * 2)
    os.chown(copy, places.owner, places.group)
    copy.rename(places.taken / name)


def write_report(places: Places, sent: Sent, report: Report) -> None:
    """Answers the source, beside what it deposits: for its programs, and for its people."""
    folder = places.reports(sent.source)
    texts = {"json": report.model_dump_json(indent=2) + "\n", "md": render_report(report)}
    for kind, text in texts.items():
        written = folder / f".{sent.deposit}.{kind}.new"
        written.unlink(missing_ok=True)
        with written.open("x", encoding="utf-8") as file:
            file.write(text)
        # The folder gives its group to its files: the source's.
        written.chmod(0o640)
        written.replace(folder / f"{sent.deposit}.{kind}")


def _refuse(places: Places, sent: Sent, rule: Rule, now: datetime) -> Said:
    report = Report(**sent._asdict(), checked_at=now, refusals=(Refusal(rule=rule),))
    write_report(places, sent, report)
    return Said(f"`{sent.deposit}` of `{sent.source}`: refused ({rule}), and removed")


def _handle(
    places: Places, incoming: int, sent: Sent, largest: int, now: datetime
) -> Iterator[Said]:
    """One entry of a source's folder: left for now, taken, or refused; then removed."""
    name = sent.deposit
    found = _look(incoming, name)
    overdue = now - found.first >= LONGEST_STAY
    if NAME.fullmatch(name) is None:
        if not overdue:
            return
        yield Said(f"something of `{sent.source}` that is not a deposit: removed")
    elif overdue:
        complete = MANIFEST in found.files
        rule = Rule.NOT_LOADED_IN_TIME if complete else Rule.NEVER_COMPLETED
        yield _refuse(places, sent, rule, now)
    elif MANIFEST not in found.files or now - found.last < QUIET:
        return
    elif not found.plain or len(found.files) > MOST_FILES:
        yield _refuse(places, sent, Rule.NOT_A_DEPOSIT, now)
    elif found.size > largest:
        yield _refuse(places, sent, Rule.TOO_LARGE, now)
    elif (places.taken / taken_as(sent)).exists():
        # The same name again, before the first was loaded: its turn comes after.
        return
    elif shutil.disk_usage(places.transit).free < found.size + LEFT_FREE:
        yield Said(f"`{name}` of `{sent.source}`: the disk has no room to take it", failed=True)
        return
    else:
        _take(places, incoming, sent, found)
        yield Said(f"`{name}` of `{sent.source}`: taken")
    if found.folder:
        shutil.rmtree(name, dir_fd=incoming)
    else:
        os.unlink(name, dir_fd=incoming)


def _drop_overdue(places: Places, now: datetime) -> Iterator[Said]:
    """What was taken and could not be loaded in its day goes too."""
    for folder in sorted(places.taken.iterdir()):
        if now - _moment(folder.stat().st_mtime) >= LONGEST_STAY:
            yield _refuse(places, sent_as(folder.name), Rule.NOT_LOADED_IN_TIME, now)
            shutil.rmtree(folder)


def take(places: Places, largest: int, now: datetime) -> Iterator[Said]:
    """Takes every deposit that is whole, and removes whatever stayed too long.

    `largest` is how many bytes a deposit may hold. To be run one at a time.
    """
    for folder in (places.copying, places.taken):
        folder.mkdir(mode=0o700, exist_ok=True)
        os.chown(folder, places.owner, places.group)
    for left in places.copying.iterdir():
        # A copy cut short: its deposit is still where its source wrote it.
        shutil.rmtree(left)
    yield from _drop_overdue(places, now)
    for confined in sorted(places.deposits.glob(f"{ACCOUNT}*")):
        source = confined.name.removeprefix(ACCOUNT)
        with _folder(confined / INCOMING) as incoming:
            with os.scandir(incoming) as entries:
                names = sorted((entry.name for entry in entries), key=order)
            for name in names:
                try:
                    yield from _handle(places, incoming, Sent(source, name), largest, now)
                except FileNotFoundError:
                    # Its source renamed or removed something of it meanwhile.
                    continue
                except OSError as error:
                    what = f"`{name}`" if NAME.fullmatch(name) else "something"
                    yield Said(f"{what} of `{source}`: {error.strerror}", failed=True)
