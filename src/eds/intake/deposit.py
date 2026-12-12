"""Checks a deposit before anything is made of it.

A deposit is a folder: `manifest.json`, which says who sends what, and one
CSV file per table of its source. It is refused whole when its shape is not
the dictionary's: a source the site did not declare, a file or a column of
more, a file altered on its way. A row whose values are wrong is set aside,
and the deposit is refused once more of them are than its source is allowed.

Rows collected longer ago than the référentiel lets a warehouse keep them
are left out, and are nobody's fault: a deposit replayed later holds more of
them. An opposition is neither set aside nor left out: one that cannot be read
has the deposit refused, whatever its source is allowed.

What is reported names tables, fields, rules and line numbers, and never
quotes the deposit: a wrong value, a column or a file of more may be a
patient's name.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
from collections import defaultdict
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any, Literal, NamedTuple, TextIO

from pydantic import AwareDatetime, Field, StringConstraints, ValidationError

from eds.compliance.model import Model, Slug
from eds.intake.dictionary import OPPOSITION, DataField, Dictionary, Table
from eds.intake.sources import Catalogue, Source
from eds.intake.values import Kind, Value, ValueRefusedError, read_value

MANIFEST = "manifest.json"
FORMAT = "eds-blueprint-deposit"
VERSION = 1
# A manifest names a few tables: anything longer is not one.
LONGEST_MANIFEST = 64 * 1024
# The référentiel's limit (7.2): counted from the day the data was collected.
LONGEST_RETENTION_YEARS = 20
# No one alive today was born, and nothing was recorded, before that.
OLDEST = date(1880, 1, 1)
# The clocks of the source and of the platform may differ by so much.
CLOCKS = timedelta(minutes=10)
# How many line numbers the report gives of each kind of fault.
LINES_GIVEN = 10

# The day of the extraction and its number that day: nothing to hide a name in.
DepositId = Annotated[str, StringConstraints(pattern=r"^[0-9]{8}-[0-9]{1,4}$")]
Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Row = dict[str, Value | None]


class Rule(StrEnum):
    """What a deposit is refused for, or a row set aside for."""

    # The whole deposit.
    NOT_A_DEPOSIT = "not-a-deposit"
    MANIFEST = "manifest"
    OTHER_SOURCE = "other-source"
    OTHER_NAME = "other-name"
    UNDECLARED_SOURCE = "undeclared-source"
    EXPIRED_SOURCE = "expired-source"
    FUTURE_EXTRACTION = "future-extraction"
    UNDECLARED_FILE = "undeclared-file"
    TABLES = "tables"
    MISSING_FILE = "missing-file"
    ALTERED_FILE = "altered-file"
    NOT_TEXT = "not-text"
    SEPARATOR = "separator"
    UNKNOWN_FIELD = "unknown-field"
    MISSING_FIELD = "missing-field"
    REPEATED_FIELD = "repeated-field"
    ROW_COUNT = "row-count"
    TOO_MANY_FAULTS = "too-many-faults"
    # The whole deposit, on a site: before it is read, or once it was accepted.
    TOO_LARGE = "too-large"
    NEVER_COMPLETED = "never-completed"
    NOT_LOADED_IN_TIME = "not-loaded-in-time"
    LATER_ONE_LOADED = "later-one-loaded"
    NAME_ALREADY_LOADED = "name-already-loaded"
    # A row.
    ROW_SHAPE = "row-shape"
    MISSING_VALUE = "missing-value"
    WRONG_VALUE = "wrong-value"
    WRONG_UNIT = "wrong-unit"
    IMPLAUSIBLE_DATE = "implausible-date"
    AFTER_EXTRACTION = "after-extraction"
    OUT_OF_ORDER = "out-of-order"
    GIVEN_ALONE = "given-alone"
    REPEATED_KEY = "repeated-key"
    UNKNOWN_REFERENCE = "unknown-reference"
    OTHER_OWNER = "other-owner"


RULE_TEXTS = {
    Rule.NOT_A_DEPOSIT: "ce n'est pas un dossier lisible, ou il contient des liens ou des dossiers",
    Rule.MANIFEST: "le manifeste est absent, ou n'est pas écrit comme le format le demande",
    Rule.OTHER_SOURCE: "le manifeste annonce une autre source que celle dont le compte a déposé",
    Rule.OTHER_NAME: "le manifeste annonce un autre nom de dépôt que celui du dossier",
    Rule.UNDECLARED_SOURCE: "la source n'est pas au catalogue des sources",
    Rule.EXPIRED_SOURCE: "la durée de conservation des données de cette recherche est passée",
    Rule.FUTURE_EXTRACTION: "la date d'extraction est dans l'avenir",
    Rule.UNDECLARED_FILE: "fichiers que le format ne prévoit pas",
    Rule.TABLES: "les tables annoncées ne sont pas celles que le catalogue donne à cette source",
    Rule.MISSING_FILE: "le fichier de la table manque",
    Rule.ALTERED_FILE: "le fichier n'a pas l'empreinte annoncée : il a changé en chemin",
    Rule.NOT_TEXT: "le fichier n'est pas un CSV en UTF-8",
    Rule.SEPARATOR: "les valeurs ne sont pas séparées par des virgules",
    Rule.UNKNOWN_FIELD: "colonnes absentes du dictionnaire des données",
    Rule.MISSING_FIELD: "colonnes du dictionnaire des données qui manquent",
    Rule.REPEATED_FIELD: "colonnes répétées",
    Rule.ROW_COUNT: "le nombre de lignes n'est pas celui du manifeste",
    Rule.TOO_MANY_FAULTS: "plus de lignes fautives que la source n'en a le droit",
    Rule.TOO_LARGE: "le dépôt est plus volumineux que la plateforme ne l'accepte",
    Rule.NEVER_COMPLETED: "le manifeste, déposé en dernier, n'est pas arrivé dans la journée",
    Rule.NOT_LOADED_IN_TIME: "la plateforme n'a pas pu le charger dans la journée et l'a "
    "supprimé : il est à déposer de nouveau",
    Rule.LATER_ONE_LOADED: "un dépôt plus récent de cette source est déjà chargé",
    Rule.NAME_ALREADY_LOADED: "un autre dépôt de cette source, déjà chargé, porte ce nom",
    Rule.ROW_SHAPE: "la ligne n'a pas autant de valeurs que de colonnes",
    Rule.MISSING_VALUE: "valeur obligatoire absente",
    Rule.WRONG_VALUE: "valeur qui n'est pas écrite comme le dictionnaire le demande",
    Rule.WRONG_UNIT: "unité qui n'est pas une de celles de l'analyse",
    Rule.IMPLAUSIBLE_DATE: f"date antérieure au {OLDEST:%d/%m/%Y}",
    Rule.AFTER_EXTRACTION: "date postérieure à l'extraction",
    Rule.OUT_OF_ORDER: "valeur qui précède celle qu'elle doit suivre",
    Rule.GIVEN_ALONE: "valeur donnée sans celle qui l'accompagne, ou l'inverse",
    Rule.REPEATED_KEY: "identifiant donné à plusieurs lignes",
    Rule.UNKNOWN_REFERENCE: "renvoi à une ligne absente du dépôt, ou mise de côté",
    Rule.OTHER_OWNER: "séjour d'un autre patient",
}


class Sent(NamedTuple):
    """What a site knows of a deposit before reading it: whose account sent it, under what name."""

    source: str
    deposit: str


class DeclaredTable(Model):
    rows: int = Field(ge=0)
    sha256: Sha256


class Manifest(Model):
    format: Literal["eds-blueprint-deposit"]
    version: Literal[1]
    source: Slug
    deposit: DepositId
    extracted_at: AwareDatetime
    tables: dict[Slug, DeclaredTable]


class Refusal(Model):
    """One reason the whole deposit is refused."""

    rule: Rule
    table: str | None = None
    # What the rule is about, when it can be said without quoting the deposit.
    about: str | None = None


class Fault(Model):
    """Rows of a table set aside for the same reason."""

    table: str
    field: str | None
    rule: Rule
    rows: int
    # The first lines concerned, as a text editor numbers them.
    lines: tuple[int, ...]


class TableCount(Model):
    table: str
    rows: int
    faulty: int
    # Collected longer ago than a warehouse may keep them, or about such a stay or patient.
    past_retention: int

    @property
    def kept(self) -> int:
        return self.rows - self.faulty - self.past_retention


class Report(Model):
    source: str | None = None
    deposit: str | None = None
    extracted_at: datetime | None = None
    checked_at: datetime
    # Once the warehouse holds it.
    loaded_at: datetime | None = None
    refusals: tuple[Refusal, ...] = ()
    tables: tuple[TableCount, ...] = ()
    faults: tuple[Fault, ...] = ()
    # Patients of the deposit who oppose being in the warehouse: nothing of theirs went there.
    opposed: int = 0

    @property
    def accepted(self) -> bool:
        return not self.refusals


class RefusedDepositError(Exception):
    """The deposit was refused: nothing may be read of it."""


def years_before(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year - years)
    except ValueError:  # 29 February
        return day.replace(year=day.year - years, day=28)


def _descriptor(path: Path) -> int:
    """Opens the file itself, never what a link put in its place leads to."""
    return os.open(path, os.O_RDONLY | os.O_NOFOLLOW)


def _open(path: Path) -> TextIO:
    # A byte-order mark, which spreadsheets write, is not part of the first column's name.
    return os.fdopen(_descriptor(path), encoding="utf-8-sig", newline="")


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    read = dict(pairs)
    if len(read) != len(pairs):
        raise ValueError("a key is given twice")
    return read


def read_manifest(folder: Path) -> Manifest:
    """The deposit's manifest. Raises `ValueError` when it is not one, and says no more."""
    try:
        with _open(folder / MANIFEST) as file:
            text = file.read(LONGEST_MANIFEST + 1)
        if len(text) > LONGEST_MANIFEST:
            raise ValueError("too long")
        return Manifest.model_validate(json.loads(text, object_pairs_hook=_unique))
    except (OSError, ValidationError, ValueError, RecursionError):
        # Raised again without its cause, which quotes the manifest.
        raise ValueError("not a manifest") from None


@dataclass
class _Seen:
    """What the tables already read let the following ones refer to."""

    # By table, each key with the key its row refers to: a stay, with its patient.
    owners: dict[str, dict[str, str | None]] = field(default_factory=dict)
    past_retention: dict[str, set[str]] = field(default_factory=dict)


class _Fault(Exception):  # noqa: N818 - never leaves this module
    def __init__(self, rule: Rule, field: str | None = None) -> None:
        self.rule = rule
        self.field = field


class _PastRetention(Exception):  # noqa: N818 - never leaves this module
    pass


class _UnusableTable(Exception):  # noqa: N818 - never leaves this module
    def __init__(self, *refusals: Refusal) -> None:
        self.refusals = refusals


def _day(value: Value) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    raise TypeError("only a date has a day")


class _TableReader:
    """Reads a table's rows, each value as the dictionary says it is written."""

    def __init__(self, dictionary: Dictionary, table: Table) -> None:
        self.table = table
        self.values = dictionary.values
        self.units = dictionary.units(table.id)
        self.analysis = next((f.id for f in table.fields if f.kind is Kind.ANALYSIS), "")

    def columns(self, header: list[str]) -> list[DataField]:
        """The fields a header names, in its order; refused unless they are the table's."""
        known = self.table.by_id
        if len(header) == 1 and any(mark in header[0] for mark in ";\t|"):
            raise _UnusableTable(Refusal(rule=Rule.SEPARATOR, table=self.table.id))
        refusals = []
        unknown = [str(place) for place, name in enumerate(header, 1) if name not in known]
        if unknown:
            about = "colonne " + ", ".join(unknown)
            refusals.append(Refusal(rule=Rule.UNKNOWN_FIELD, table=self.table.id, about=about))
        missing = [name for name in known if name not in header]
        if missing:
            about = ", ".join(missing)
            refusals.append(Refusal(rule=Rule.MISSING_FIELD, table=self.table.id, about=about))
        repeated = [name for name in known if header.count(name) > 1]
        if repeated:
            about = ", ".join(repeated)
            refusals.append(Refusal(rule=Rule.REPEATED_FIELD, table=self.table.id, about=about))
        if refusals:
            raise _UnusableTable(*refusals)
        return [known[name] for name in header]

    def row(self, columns: list[DataField], cells: list[str]) -> Row:
        if len(cells) != len(columns):
            raise _Fault(Rule.ROW_SHAPE)
        row: Row = {}
        for column, cell in zip(columns, cells, strict=True):
            if cell:
                row[column.id] = self._value(column, cell)
            elif column.required:
                raise _Fault(Rule.MISSING_VALUE, column.id)
            else:
                row[column.id] = None
        for column in columns:
            value = row[column.id]
            if column.kind is Kind.UNIT and value not in self.units[str(row[self.analysis])]:
                raise _Fault(Rule.WRONG_UNIT, column.id)
            if column.given_with is not None and (value is None) != (
                row[column.given_with] is None
            ):
                raise _Fault(Rule.GIVEN_ALONE, column.id)
            if column.after is not None and value is not None:
                first = row[column.after]
                # Both are of one kind, which the dictionary checks is ordered.
                if first is not None and value < first:  # type: ignore[operator]
                    raise _Fault(Rule.OUT_OF_ORDER, column.id)
        return row

    def _value(self, column: DataField, cell: str) -> Value:
        if column.list is not None:
            if cell not in self.values[column.list]:
                raise _Fault(Rule.WRONG_VALUE, column.id)
            return cell
        if column.kind is Kind.ANALYSIS:
            if cell not in self.units:
                raise _Fault(Rule.WRONG_VALUE, column.id)
            return cell
        if column.kind is Kind.UNIT:
            return cell
        try:
            return read_value(column.kind, cell)
        except ValueRefusedError:
            raise _Fault(Rule.WRONG_VALUE, column.id) from None


class _TableChecker:
    """Checks a table's rows against the extraction, the retention and the tables before it."""

    def __init__(
        self, dictionary: Dictionary, table: Table, seen: _Seen, extracted_on: date, oldest: date
    ) -> None:
        self.table = table
        self.seen = seen
        self.extracted_on = extracted_on
        self.oldest = oldest
        self.references = [f for f in table.fields if f.refers is not None]
        # Where a row names both a stay and a patient: the stay must be that patient's.
        self.owners = [
            (reference, owner)
            for reference in self.references
            for owner in self.references
            if reference.refers is not None
            and owner.refers
            in {field.refers for field in dictionary.by_id[reference.refers].fields if field.refers}
        ]
        self.keys: dict[str, str | None] = {}
        self.set_aside: set[str] = set()
        self.past_retention: set[str] = set()
        if table.key is not None:
            seen.owners[table.id] = self.keys
            seen.past_retention[table.id] = self.past_retention

    def repeats(self, key: str) -> bool:
        return key in self.keys or key in self.past_retention or key in self.set_aside

    def check(self, row: Row) -> None:
        key = str(row[self.table.key]) if self.table.key is not None else None
        for column in self.table.fields:
            value = row[column.id]
            if value is None or column.kind not in (Kind.DATE, Kind.MOMENT):
                continue
            if _day(value) < OLDEST:
                raise _Fault(Rule.IMPLAUSIBLE_DATE, column.id)
            if _day(value) > self.extracted_on and not column.planned:
                raise _Fault(Rule.AFTER_EXTRACTION, column.id)
        collected = row[self.table.collected]
        expired = (
            collected is not None
            and _day(collected) < self.oldest
            # Never too old to be respected.
            and self.table.id != OPPOSITION
        )
        for reference in self.references:
            value = row[reference.id]
            if value is None or reference.refers is None:
                continue
            if value in self.seen.past_retention[reference.refers]:
                expired = True
            elif value not in self.seen.owners[reference.refers]:
                raise _Fault(Rule.UNKNOWN_REFERENCE, reference.id)
        if expired:
            if key is not None:
                self.past_retention.add(key)
            raise _PastRetention
        for reference, owner in self.owners:
            value = row[reference.id]
            if value is None or reference.refers is None:
                continue
            if self.seen.owners[reference.refers][str(value)] != row[owner.id]:
                raise _Fault(Rule.OTHER_OWNER, reference.id)
        if key is not None:
            owned_by = row[self.references[0].id] if self.references else None
            self.keys[key] = None if owned_by is None else str(owned_by)


@dataclass(frozen=True)
class CheckedDeposit:
    """A deposit once checked: what is said of it and, when accepted, its rows."""

    folder: Path
    dictionary: Dictionary
    report: Report
    # What the catalogue says of its source; None when it names none.
    source: Source | None
    # By table, the rows left out: the first one is 0.
    left_out: Mapping[str, frozenset[int]]

    def rows(self, table_id: str) -> Iterator[Row]:
        """The rows of a table the check kept, in the file's order."""
        if not self.report.accepted:
            raise RefusedDepositError("a refused deposit is not read")
        table = self.dictionary.by_id[table_id]
        left_out = self.left_out[table_id]
        reader = _TableReader(self.dictionary, table)
        with _open(self.folder / f"{table_id}.csv") as file:
            lines = csv.reader(file, strict=True)
            columns = reader.columns(next(lines))
            for index, cells in enumerate(lines):
                if index not in left_out:
                    yield reader.row(columns, cells)


def _unexpected_files(folder: Path, expected: set[str]) -> int:
    return sum(entry.name not in expected for entry in folder.iterdir())


def _refusals_of_manifest(
    folder: Path, manifest: Manifest, source: Source | None, checked_at: datetime
) -> list[Refusal]:
    """Why the deposit is refused before any table is read."""
    if source is None:
        return [Refusal(rule=Rule.UNDECLARED_SOURCE)]
    refusals = []
    if source.expired(checked_at.date()):
        refusals.append(Refusal(rule=Rule.EXPIRED_SOURCE))
    if manifest.extracted_at > checked_at + CLOCKS:
        refusals.append(Refusal(rule=Rule.FUTURE_EXTRACTION))
    if set(manifest.tables) != set(source.tables):
        refusals.append(Refusal(rule=Rule.TABLES, about=", ".join(source.tables)))
    unexpected = _unexpected_files(folder, {MANIFEST, *(f"{table}.csv" for table in source.tables)})
    if unexpected:
        refusals.append(Refusal(rule=Rule.UNDECLARED_FILE, about=str(unexpected)))
    return refusals


class _Check:
    def __init__(
        self, folder: Path, dictionary: Dictionary, manifest: Manifest, checked_at: datetime
    ) -> None:
        self.folder = folder
        self.dictionary = dictionary
        self.manifest = manifest
        self.oldest = years_before(checked_at.date(), LONGEST_RETENTION_YEARS)
        self.seen = _Seen()
        self.faults: dict[tuple[str, str | None, Rule], list[int]] = defaultdict(list)
        self.counts: dict[tuple[str, str | None, Rule], int] = defaultdict(int)
        self.left_out: dict[str, frozenset[int]] = {}
        self.refusals: list[Refusal] = []

    def _fault(self, table: str, fault: _Fault, line: int) -> None:
        which = (table, fault.field, fault.rule)
        self.counts[which] += 1
        if len(self.faults[which]) < LINES_GIVEN:
            self.faults[which].append(line)

    def table(self, table: Table) -> TableCount:
        """Reads one table. Raises when its file cannot be one, whatever its rows."""
        path = self.folder / f"{table.id}.csv"
        declared = self.manifest.tables[table.id]
        try:
            with os.fdopen(_descriptor(path), "rb") as file:
                digest = hashlib.file_digest(file, "sha256").hexdigest()
        except OSError:
            raise _UnusableTable(Refusal(rule=Rule.MISSING_FILE, table=table.id)) from None
        if digest != declared.sha256:
            raise _UnusableTable(Refusal(rule=Rule.ALTERED_FILE, table=table.id))
        reader = _TableReader(self.dictionary, table)
        checker = _TableChecker(
            self.dictionary, table, self.seen, self.manifest.extracted_at.date(), self.oldest
        )
        left_out: set[int] = set()
        rows = faulty = 0
        repeated = False
        try:
            with _open(path) as file:
                lines = csv.reader(file, strict=True)
                columns = reader.columns(next(lines, []))
                key_at = next((n for n, f in enumerate(columns) if f.id == table.key), None)
                for index, cells in enumerate(lines):
                    rows += 1
                    key = cells[key_at] if key_at is not None and key_at < len(cells) else None
                    try:
                        if key and checker.repeats(key):
                            repeated = True
                            raise _Fault(Rule.REPEATED_KEY, table.key)
                        checker.check(reader.row(columns, cells))
                    except _Fault as fault:
                        faulty += 1
                        left_out.add(index)
                        if key and fault.rule is not Rule.REPEATED_KEY:
                            checker.set_aside.add(key)
                        self._fault(table.id, fault, lines.line_num)
                    except _PastRetention:
                        left_out.add(index)
        except (UnicodeDecodeError, csv.Error):
            raise _UnusableTable(Refusal(rule=Rule.NOT_TEXT, table=table.id)) from None
        if rows != declared.rows:
            about = f"{rows} au lieu de {declared.rows}"
            raise _UnusableTable(Refusal(rule=Rule.ROW_COUNT, table=table.id, about=about))
        if repeated:
            # Whatever the source is allowed: nothing says whose the rows that refer to it are.
            self.refusals.append(Refusal(rule=Rule.REPEATED_KEY, table=table.id))
        self.left_out[table.id] = frozenset(left_out)
        return TableCount(
            table=table.id, rows=rows, faulty=faulty, past_retention=len(left_out) - faulty
        )


def check_deposit(
    folder: Path,
    dictionary: Dictionary,
    catalogue: Catalogue,
    checked_at: datetime,
    sent: Sent | None = None,
) -> CheckedDeposit:
    """Checks a whole deposit; reads it only once nobody can change it any more.

    The folder must be out of its sender's reach: its rows are read again by
    whoever uses them, and must be those that were checked. `sent` is what the
    site knows of it already: a source speaks for itself and for no other.
    """

    source: Source | None = None
    before = {} if sent is None else sent._asdict()

    def refused(*refusals: Refusal, **known: Any) -> CheckedDeposit:
        report = Report(checked_at=checked_at, refusals=refusals, **known)
        return CheckedDeposit(folder, dictionary, report, source, {})

    try:
        plain = folder.is_dir() and not folder.is_symlink()
        if not plain or any(e.is_symlink() or not e.is_file() for e in folder.iterdir()):
            return refused(Refusal(rule=Rule.NOT_A_DEPOSIT), **before)
    except OSError:
        return refused(Refusal(rule=Rule.NOT_A_DEPOSIT), **before)
    try:
        manifest = read_manifest(folder)
    except ValueError:
        return refused(Refusal(rule=Rule.MANIFEST), **before)
    if sent is not None and manifest.source != sent.source:
        return refused(Refusal(rule=Rule.OTHER_SOURCE), **before)
    if sent is not None and manifest.deposit != sent.deposit:
        return refused(Refusal(rule=Rule.OTHER_NAME), **before)
    source = catalogue.source(manifest.source)
    known = {"deposit": manifest.deposit, "extracted_at": manifest.extracted_at}
    if source is not None:
        known["source"] = source.id
    refusals = _refusals_of_manifest(folder, manifest, source, checked_at)
    if refusals or source is None:
        return refused(*refusals, **known)

    check = _Check(folder, dictionary, manifest, checked_at)
    refusals = check.refusals
    counts = []
    # In the dictionary's order: a table refers to those before it.
    for table in dictionary.tables:
        if table.id not in source.tables:
            continue
        try:
            count = check.table(table)
        except _UnusableTable as unusable:
            refusals += unusable.refusals
            # What follows refers to this table's rows: its faults would be this one's.
            if table.key is not None:
                break
            continue
        counts.append(count)
        tolerated = 0 if table.id == OPPOSITION else source.tolerated_percent
        if count.faulty * 100 > tolerated * count.rows:
            about = f"{count.faulty} sur {count.rows}, {tolerated:g} % au plus"
            refusals.append(Refusal(rule=Rule.TOO_MANY_FAULTS, table=table.id, about=about))
    report = Report(
        checked_at=checked_at,
        refusals=tuple(refusals),
        tables=tuple(counts),
        faults=tuple(
            Fault(table=which[0], field=which[1], rule=which[2], rows=count, lines=tuple(lines))
            for which, count in check.counts.items()
            if (lines := check.faults[which])
        ),
        **known,
    )
    left_out = check.left_out if report.accepted else {}
    return CheckedDeposit(folder, dictionary, report, source, left_out)


def _when(moment: datetime) -> str:
    return f"{moment.astimezone(UTC):%d/%m/%Y à %H:%M} UTC"


def render_report(report: Report) -> str:
    """The report in French, for the team that writes the source's extraction."""
    title = "Dépôt accepté" if report.accepted else "Dépôt refusé"
    if report.loaded_at is not None:
        title = "Dépôt chargé dans l'entrepôt"
    lines = [f"# {title}", ""]
    if report.source is not None:
        lines.append(f"- Source : `{report.source}`")
    if report.deposit is not None:
        lines.append(f"- Dépôt : `{report.deposit}`")
    if report.extracted_at is not None:
        lines.append(f"- Extraction : {_when(report.extracted_at)}")
    lines.append(f"- Contrôle : {_when(report.checked_at)}")
    if report.loaded_at is not None:
        lines.append(f"- Chargement : {_when(report.loaded_at)}")
    if report.opposed:
        lines.append(
            f"- Patients écartés : {report.opposed}, opposés à figurer dans l'entrepôt ; aucune de "
            "leurs lignes n'y est entrée"
        )
    if report.refusals:
        lines += ["", "## Motifs du refus", ""]
        for refusal in report.refusals:
            where = f"`{refusal.table}.csv` : " if refusal.table else ""
            about = f" ({refusal.about})" if refusal.about else ""
            lines.append(f"- {where}{RULE_TEXTS[refusal.rule]}{about}")
    if report.tables:
        lines += [
            "",
            "## Lignes lues",
            "",
            "| Table | Lues | Retenues | Fautives | Hors conservation |",
            "| --- | ---: | ---: | ---: | ---: |",
        ]
        lines += [
            f"| `{c.table}` | {c.rows} | {c.kept} | {c.faulty} | {c.past_retention} |"
            for c in report.tables
        ]
        lines += [
            "",
            f"Une ligne collectée depuis plus de {LONGEST_RETENTION_YEARS} ans, ou rattachée à un "
            "séjour ou un patient qui l'est, n'entre pas dans l'entrepôt ; ce n'est pas une faute "
            "de la source.",
        ]
    if report.faults:
        lines += [
            "",
            "## Lignes fautives",
            "",
            "Aucune valeur n'est citée : elle pourrait être le nom d'un patient.",
            "",
            "| Table | Champ | Faute | Lignes | Premières lignes |",
            "| --- | --- | --- | ---: | --- |",
        ]
        for fault in report.faults:
            where = f"`{fault.field}`" if fault.field else "la ligne"
            first = ", ".join(str(line) for line in fault.lines)
            if fault.rows > len(fault.lines):
                first += "…"
            lines.append(
                f"| `{fault.table}` | {where} | {RULE_TEXTS[fault.rule]} | {fault.rows} | {first} |"
            )
    lines.append("")
    return "\n".join(lines)
