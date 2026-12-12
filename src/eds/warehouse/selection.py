"""Finds the people who meet medical criteria, for a request of the restricted team.

Whoever is found is in `omop.person`: what studies read. Someone who had the
use of their data restricted is not there, hence never found. What happened to
them is read in `core`, under the codes the sources gave: the criteria are
written with those, and OMOP's own codes depend on the vocabulary of the site.

The codes a table holds are read first, once: a criterion is then a few whole
codes to look for, and not hundreds of beginnings to try on each row.

Nobody who died is found: these requests end with a letter.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, NamedTuple

from psycopg import Connection
from psycopg.sql import SQL, Composable, Identifier

from eds.intake.criteria import KINDS, Comparison, Criteria, Criterion, Event
from eds.intake.dictionary import DataField, Dictionary, Table
from eds.nominative.correspondence import Pseudonym

# The vocabularies of OMOP that name the codes of each classification, the closest first.
# The analyses are named by the dictionary.
VOCABULARIES: Mapping[Event, Sequence[str]] = {
    Event.DIAGNOSIS: ("CIM10", "ICD10"),
    Event.ACT: ("CCAM",),
    Event.DRUG: ("ATC",),
}
# The way out of a stay that says someone died there, in the dictionary's list `mode-sortie`.
DIED = "9"
# What a laboratory writes beside a value it could not measure, that still answers.
BEYOND = {Comparison.AT_LEAST: [">", ">="], Comparison.AT_MOST: ["<", "<="]}
# How long one search may last, from its first statement to its last: the server ends the
# session then. Ten criteria took half a minute among 65 million rows about half a million
# people, on two processors and 3 GB of memory.
LONGEST = "10min"
# How long it waits for the vocabulary while another is being put in its place, which lasts
# longer than a search may.
VOCABULARY_WAIT = "5s"


class Found(NamedTuple):
    """Who meets the criteria."""

    people: int
    # Nobody when there are more than was asked for.
    pseudonyms: tuple[Pseudonym, ...]
    # The codes some row of the warehouse bears, with their name where the vocabulary has one.
    codes: dict[Event, dict[str, str]]


def _coded(dictionary: Dictionary, event: Event) -> list[tuple[Table, DataField]]:
    """The tables that say such an event, each with the field that holds its code."""
    return [
        (table, column)
        for table in dictionary.reaching
        for column in table.reaching
        if column.kind is KINDS[event]
    ]


# The codes that some row bears, by the table and the column that hold them.
type Borne = Mapping[tuple[str, str], Sequence[str]]


def _borne(connection: Connection, dictionary: Dictionary, criteria: Criteria) -> Borne:
    """The codes of everyone but those whose data are restricted: theirs are not told."""
    borne = {}
    events = [one.event for one in (*criteria.having, *criteria.without)]
    for event in dict.fromkeys(events):
        for table, column in _coded(dictionary, event):
            rows = connection.execute(
                SQL(
                    "select distinct {} from {} where patient_id not in "
                    "(select person_id from core.person join core.withheld using (pseudonym))"
                ).format(Identifier(column.id), Identifier("core", table.id))
            ).fetchall()
            borne[table.id, column.id] = [code for (code,) in rows]
    return borne


def _whose(
    dictionary: Dictionary, borne: Borne, criterion: Criterion
) -> tuple[Composable, list[Any]]:
    """The people it happened to."""
    asked: list[Any] = []
    parts = []
    for table, column in _coded(dictionary, criterion.event):
        meant = [code for code in borne[table.id, column.id] if code.startswith(criterion.codes)]
        conditions: list[Composable] = [SQL("{} = any(%s)").format(Identifier(column.id))]
        asked.append(meant)
        on = Identifier(table.collected)
        if criterion.since is not None:
            conditions.append(SQL("{} >= %s").format(on))
            asked.append(criterion.since)
        if criterion.until is not None:
            # The whole of that day, where the hour is known.
            conditions.append(SQL("{} < %s::date + 1").format(on))
            asked.append(criterion.until)
        if criterion.comparison is not None:
            conditions.append(SQL(f"valeur {criterion.comparison.value} %s"))
            asked.append(criterion.value)
            if "comparateur" in table.by_id:
                conditions.append(SQL("(comparateur is null or comparateur = any(%s))"))
                asked.append(BEYOND[criterion.comparison])
        parts.append(
            SQL("select patient_id from {} where {}").format(
                Identifier("core", table.id), SQL(" and ").join(conditions)
            )
        )
    return SQL("({})").format(SQL(" union all ").join(parts)), asked


def _query(
    dictionary: Dictionary, borne: Borne, criteria: Criteria
) -> tuple[Composable, list[Any]]:
    conditions: list[Composable] = [
        SQL("not exists (select from omop.death where death.person_id = person.person_id)"),
        SQL(
            "not exists (select from core.sejour "
            "where sejour.patient_id = person.person_id and sejour.mode_sortie = %s)"
        ),
    ]
    asked: list[Any] = [DIED]
    for condition, value in (
        ("gender_source_value = %s", criteria.sex),
        ("year_of_birth >= %s", criteria.born_from),
        ("year_of_birth <= %s", criteria.born_until),
    ):
        if value is not None:
            conditions.append(SQL(condition))
            asked.append(value)
    query: Composable = SQL("select person_id from omop.person where {}").format(
        SQL(" and ").join(conditions)
    )
    for criterion in criteria.having:
        whose, values = _whose(dictionary, borne, criterion)
        query = SQL("{} intersect {}").format(query, whose)
        asked += values
    for criterion in criteria.without:
        whose, values = _whose(dictionary, borne, criterion)
        query = SQL("{} except {}").format(query, whose)
        asked += values
    return query, asked


def _names(
    connection: Connection, dictionary: Dictionary, borne: Borne, criteria: Criteria
) -> dict[Event, dict[str, str]]:
    """The codes of the criteria that some row bears, with what the vocabulary calls them."""
    given: dict[Event, dict[str, None]] = {}
    for criterion in (*criteria.having, *criteria.without):
        given.setdefault(criterion.event, {}).update(dict.fromkeys(criterion.codes))
    found: dict[Event, dict[str, str]] = {}
    for event, codes in given.items():
        held = {
            code
            for table, column in _coded(dictionary, event)
            for code in borne[table.id, column.id]
        }
        here = [code for code in codes if any(one.startswith(code) for one in held)]
        # OMOP writes a point after the third character of a diagnosis.
        pointed = [
            f"{code[:3]}.{code[3:]}" if event is Event.DIAGNOSIS and code[3:] else code
            for code in here
        ]
        rows = connection.execute(
            "select code, coalesce(("
            "select concept_name from omop.concept "
            "join unnest(%s::text[]) with ordinality as close (vocabulary_id, rank) "
            "using (vocabulary_id) where concept_code = pointed "
            "order by rank, concept.invalid_reason nulls first, concept_id limit 1), '') "
            "from unnest(%s::text[], %s::text[]) as given (code, pointed)",
            [list(VOCABULARIES.get(event, ())), here, pointed],
        ).fetchall()
        found[event] = dict(rows)
    return found


def select(connection: Connection, dictionary: Dictionary, criteria: Criteria, most: int) -> Found:
    """Who meets these criteria now: `most` people at most, or only how many they are.

    The connection does not outlive a search that lasts too long. One that comes while the
    vocabulary is being replaced is refused at once, with `LockNotAvailable`.
    """
    with connection.transaction():
        # The codes, the people and their pseudonyms are those of one moment, whatever is
        # loaded meanwhile.
        connection.execute("set transaction isolation level repeatable read")
        connection.execute(SQL("set local transaction_timeout = {}").format(LONGEST))
        connection.execute(SQL("set local lock_timeout = {}").format(VOCABULARY_WAIT))
        connection.execute("lock table omop.concept in access share mode")
        connection.execute("set local lock_timeout to default")
        borne = _borne(connection, dictionary, criteria)
        query, asked = _query(dictionary, borne, criteria)
        connection.execute(
            SQL("create temp table selected on commit drop as {}").format(query), asked
        )
        row = connection.execute("select count(*) from selected").fetchone()
        people = int(row[0]) if row else 0
        pseudonyms: list[tuple[str]] = []
        if people <= most:
            pseudonyms = connection.execute(
                "select encode(pseudonym, 'hex') from core.person "
                "join selected using (person_id) order by pseudonym"
            ).fetchall()
        codes = _names(connection, dictionary, borne, criteria)
    return Found(people, tuple(Pseudonym(one) for (one,) in pseudonyms), codes)
