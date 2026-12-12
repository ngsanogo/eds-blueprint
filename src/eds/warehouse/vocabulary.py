"""Loads the vocabulary a site obtained from OHDSI, and what the site maps itself.

A code means something in OMOP once a vocabulary says which concept it is.
OHDSI publishes one, on the site Athena, under licences each site accepts
for itself: the product brings none. The site gives the archive as it
downloaded it, and may add a file of its own, for the codes OHDSI maps to
nothing and for those it corrects.

Both are applied in one transaction, and the OMOP tables worked out again
for everyone with them: it is all done, or nothing changed.
"""

from __future__ import annotations

import csv
import hashlib
import io
import os
import zipfile
from collections.abc import Iterator
from pathlib import Path, PurePosixPath
from typing import IO, NamedTuple

from psycopg import Connection, Error, sql

from eds.warehouse.omop import LOCK, kinds_of_codes, meanings_for_everyone, rebuild

# The tables Athena gives, each in a file of its name.
TABLES = (
    "concept",
    "concept_ancestor",
    "concept_class",
    "concept_relationship",
    "concept_synonym",
    "domain",
    "drug_strength",
    "relationship",
    "vocabulary",
)
# The classifications a deposit's codes are looked up in (`transforms/2_concepts.sql`).
LOOKED_UP = ("ATC", "CCAM", "CIM10", "ICD10", "LOINC", "UCUM")
# What the site's own file says of a code, and what it may say beside.
SAYS = ("source_vocabulary_id", "source_code", "target_concept_id")
BESIDE = ("source_code_description", "rows")
LONGEST = {"source_vocabulary_id": 20, "source_code": 50, "source_code_description": 255}
# How many faults of that file are told at once.
FAULTS_TOLD = 10
# A code without a concept is listed when this many people bear it: the list is
# for whoever maps codes, who need not know that one person has a rare one.
FEWEST_PEOPLE = 11
PIECE = 1024 * 1024


class VocabularyError(Exception):
    """The archive or the site's file cannot be used. Quotes these alone, never a patient's row."""


class Kind(NamedTuple):
    """The codes of one kind the warehouse holds, and those nothing gives a meaning to."""

    name: str
    codes: int
    without: int
    rows: int
    rows_without: int


class Applied(NamedTuple):
    version: str
    concepts: int
    # The classifications it does not hold.
    absent: tuple[str, ...]
    people: int
    kinds: tuple[Kind, ...]


def _digest(file: Path) -> bytes:
    with file.open("rb") as held:
        return hashlib.file_digest(held, "sha256").digest()


def _one(connection: Connection, question: str) -> tuple[object, ...] | None:
    return connection.execute(question.encode()).fetchone()


def _members(archive: zipfile.ZipFile) -> dict[str, zipfile.ZipInfo]:
    """The file of each table, wherever the archive has it."""
    found: dict[str, zipfile.ZipInfo] = {}
    for member in archive.infolist():
        name = PurePosixPath(member.filename)
        table = name.stem.lower()
        if name.suffix.lower() == ".csv" and table in TABLES:
            if table in found:
                raise VocabularyError(f"the archive holds two files for `{table}`")
            found[table] = member
    missing = [table for table in TABLES if table not in found]
    if missing:
        raise VocabularyError(
            f"the archive is not one Athena gives: it has no file for {', '.join(missing)}"
        )
    return found


def _columns(connection: Connection, table: str) -> set[str]:
    rows = connection.execute(
        "select attname from pg_attribute where attrelid = to_regclass(%s) "
        "and attnum > 0 and not attisdropped",
        [f"omop.{table}"],
    ).fetchall()
    return {str(name) for (name,) in rows}


def _copy(connection: Connection, table: str, file: IO[bytes]) -> None:
    """One file, as Athena writes them: tabs between fields, and no character that quotes."""
    header = file.readline().decode("utf-8", errors="replace").strip().lower().split("\t")
    if set(header) != _columns(connection, table) or len(set(header)) != len(header):
        raise VocabularyError(f"the columns of `{table}` are not those of OMOP 5.4")
    copy = sql.SQL(
        "copy omop.{} ({}) from stdin (format csv, delimiter E'\\t', quote E'\\b', null '')"
    ).format(sql.Identifier(table), sql.SQL(", ").join(map(sql.Identifier, header)))
    try:
        with connection.cursor() as cursor, cursor.copy(copy) as rows:
            while piece := file.read(PIECE):
                rows.write(piece)
    except Error as error:
        told = error.diag.message_primary or type(error).__name__
        raise VocabularyError(f"`{table}`: {told} ({error.diag.context})") from error


def _replace(connection: Connection, archive: Path) -> None:
    """Puts the archive's vocabulary in the place of the one held."""
    indexes = connection.execute(
        "select indexrelid::regclass::text, pg_get_indexdef(indexrelid) from pg_index "
        "where indrelid = any(%s::regclass[]) and not indisprimary order by 1",
        [[f"omop.{table}" for table in TABLES]],
    ).fetchall()
    # Made again once the rows are in: that is several times as fast.
    for name, _ in indexes:
        connection.execute(f"drop index {name}".encode())
    held = sql.SQL(", ").join(sql.Identifier("omop", table) for table in TABLES)
    connection.execute(sql.SQL("truncate {}").format(held))
    try:
        with zipfile.ZipFile(archive) as opened:
            for table, member in _members(opened).items():
                with opened.open(member) as file:
                    _copy(connection, table, file)
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError) as error:
        # Altered, locked by a password, or packed in a way Python does not read.
        raise VocabularyError(f"the archive cannot be read: {error}") from error
    connection.execute("set local maintenance_work_mem = '512MB'")
    for _, definition in indexes:
        connection.execute(str(definition).encode())
    connection.execute(sql.SQL("analyze {}").format(held))


def _version(connection: Connection) -> str:
    said = _one(
        connection,
        "select vocabulary_version from omop.vocabulary where vocabulary_id = 'None'",
    )
    if said is None or not said[0]:
        raise VocabularyError("the archive does not say which version of the vocabulary it is")
    return str(said[0])


def _said_by_the_site(file: Path) -> Iterator[tuple[int, str, str, str | None, int]]:
    """Each line of the site's file that gives a code a concept, with its number."""
    faults = []
    try:
        text = file.read_text(encoding="utf-8-sig")
        lines = csv.DictReader(io.StringIO(text, newline=""), strict=True)
        header = lines.fieldnames or []
        if not set(SAYS) <= set(header) <= {*SAYS, *BESIDE} or len(set(header)) != len(header):
            raise VocabularyError(
                f"the site's file has other columns than {', '.join(SAYS)}; "
                f"it may add {' and '.join(BESIDE)}, and separates them with commas"
            )
        for line in lines:
            if None in line or None in line.values():
                faults.append(f"line {lines.line_num} has not as many fields as the first")
                continue
            kind, code, concept = (line[name].strip() for name in SAYS)
            if not concept:
                # Listed without a concept, and not decided yet.
                continue
            long = [name for name, most in LONGEST.items() if len(line.get(name, "")) > most]
            if not kind or not code or long:
                faults.append(f"line {lines.line_num}: {', '.join(long) or 'a code'} is not usable")
            elif not (concept.isascii() and concept.isdigit() and int(concept) < 2**31):
                faults.append(f"line {lines.line_num}: `{concept[:20]}` is not a concept's number")
            else:
                about = line.get("source_code_description") or None
                yield lines.line_num, kind, code, about, int(concept)
    except (UnicodeDecodeError, csv.Error) as error:
        raise VocabularyError("the site's file is not comma-separated text in UTF-8") from error
    _refuse(faults)


def _refuse(faults: list[str]) -> None:
    if faults:
        more = len(faults) - FAULTS_TOLD
        told = faults[:FAULTS_TOLD] + ([f"and {more} more"] if more > 0 else [])
        raise VocabularyError("the site's file: " + "; ".join(told))


def _map(connection: Connection, file: Path | None) -> None:
    """Puts what the site says of codes in the place of what it said."""
    connection.execute("truncate omop.source_to_concept_map")
    if file is None:
        return
    said = list(_said_by_the_site(file))
    connection.execute(
        "create temp table said (line integer, kind text, code text, about text, "
        "concept_id integer) on commit drop"
    )
    with (
        connection.cursor() as cursor,
        cursor.copy("copy said (line, kind, code, about, concept_id) from stdin") as rows,
    ):
        for row in said:
            rows.write_row(row)
    kinds_of_codes(connection)
    faults = connection.execute(
        "select line, kind, code, concept_id, case "
        "when not exists (select from domain_of where domain_of.kind = said.kind) "
        "then 'is of no kind the warehouse looks up' "
        "when concept.concept_id is null then 'has a concept the vocabulary does not hold' "
        "when concept.standard_concept is distinct from 'S' or concept.invalid_reason is not null "
        "then 'has a concept that is not a standard one, or no longer' "
        "when not exists (select from domain_of where domain_of.kind = said.kind "
        "and domain_of.domain_id = concept.domain_id) "
        "then 'has a concept of the domain ' || concept.domain_id "
        "when count(*) over (partition by kind, code, said.concept_id) > 1 "
        "then 'is said twice' end as fault "
        "from said left join omop.concept using (concept_id) order by line"
    ).fetchall()
    _refuse(
        [
            f"line {line}: `{kind}` `{code}` {fault} ({concept})"
            for line, kind, code, concept, fault in faults
            if fault is not None
        ]
    )
    connection.execute(
        "insert into omop.source_to_concept_map (source_code, source_concept_id, "
        "source_vocabulary_id, source_code_description, target_concept_id, "
        "target_vocabulary_id, valid_start_date, valid_end_date) "
        "select code, 0, kind, about, concept_id, concept.vocabulary_id, "
        "'1970-01-01', '2099-12-31' from said join omop.concept using (concept_id)"
    )
    connection.execute("analyze omop.source_to_concept_map")
    # What follows writes its own.
    connection.execute("drop table domain_of")


def _kinds(connection: Connection) -> tuple[Kind, ...]:
    """What was found of the codes the rows bear, once the tables are worked out again."""
    connection.execute(
        "create temp table borne on commit drop as "
        "select coded.kind, coded.value, count(*) as rows, "
        "count(distinct coded.person_id) as people, min(meaning.concept_id) = 0 as without "
        "from coded join meaning on meaning.kind = coded.kind and meaning.value = coded.value "
        "and meaning.rank = 0 group by coded.kind, coded.value"
    )
    rows = connection.execute(
        "select kind, count(*), count(*) filter (where without), "
        "sum(rows)::bigint, coalesce(sum(rows) filter (where without), 0)::bigint "
        "from borne group by kind order by kind"
    ).fetchall()
    return tuple(Kind(*row) for row in rows)


def _list_unmapped(connection: Connection, into: Path) -> None:
    """Writes the codes without a concept, the commonest first, as the site's file wants them."""
    rows = connection.execute(
        "select kind, value, rows from borne where without and people >= %s "
        "order by rows desc, kind, value",
        [FEWEST_PEOPLE],
    ).fetchall()
    written = into.with_name(f".{into.name}.new")
    written.unlink(missing_ok=True)
    with os.fdopen(
        os.open(written, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8"
    ) as file:
        lines = csv.writer(file, lineterminator="\n")
        lines.writerow((*SAYS, *BESIDE))
        lines.writerows((kind, code, "", "", count) for kind, code, count in rows)
    written.replace(into)


def apply(
    connection: Connection, archive: Path, site_map: Path | None, unmapped: Path
) -> Applied | None:
    """Applies the site's two files when either changed; returns None when none did.

    `connection` has the rights of the tables' owner. `unmapped` is written
    with the codes that have no concept.
    """
    given = (_digest(archive), _digest(site_map) if site_map else None)
    with connection.transaction():
        # No deposit is loaded meanwhile: it would be worked out with half a vocabulary.
        connection.execute("select pg_advisory_xact_lock(%s)", [LOCK])
        held = _one(connection, "select archive, map from core.vocabulary")
        if held == given:
            return None
        if held is None or held[0] != given[0]:
            _replace(connection, archive)
        version = _version(connection)
        _map(connection, site_map)
        people = rebuild(connection)
        kinds = _kinds(connection)
        _list_unmapped(connection, unmapped)
        connection.execute("delete from core.vocabulary")
        connection.execute(
            "insert into core.vocabulary (version, archive, map) values (%s, %s, %s)",
            [version, *given],
        )
        concepts = _one(connection, "select count(*) from omop.concept")
        has = connection.execute(
            "select vocabulary_id from omop.vocabulary where vocabulary_id = any(%s) "
            "and exists (select from omop.concept "
            "where concept.vocabulary_id = vocabulary.vocabulary_id)",
            [list(LOOKED_UP)],
        ).fetchall()
    absent = tuple(name for name in LOOKED_UP if (name,) not in has)
    return Applied(version, int(str(concepts[0])) if concepts else 0, absent, people, kinds)


def list_unmapped(connection: Connection, unmapped: Path) -> tuple[Kind, ...]:
    """Writes the list of the codes that have no concept, as the warehouse is now.

    The list `apply` leaves is that of the day the site gave its files:
    sources have since deposited codes it had never seen.
    """
    with connection.transaction():
        # One view of the warehouse from beginning to end: no deposit waits for it.
        connection.execute("set transaction isolation level repeatable read")
        meanings_for_everyone(connection)
        kinds = _kinds(connection)
        _list_unmapped(connection, unmapped)
    return kinds
