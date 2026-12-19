"""Copies to a workspace what its project is given, under the numbers drawn for it.

A copy is whole and of one moment: every row the project may have now, as the
warehouse knows it now, in tables made beside those its members read. Nothing
in it says which row of the warehouse a row was, not even their order.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import LiteralString
from uuid import uuid4

from psycopg import Connection, Error
from psycopg.errors import QueryCanceled
from psycopg.sql import SQL, Composable, Composed, Identifier, Literal

from eds.database import what_failed
from eds.intake.transit import Said
from eds.projects import spaces
from eds.projects.declared import Project, Projects
from eds.projects.keeping import Opened, opened
from eds.projects.tables import PERIOD, PERSON, VISIT, Given, given_tables
from eds.warehouse.apart import hold

# The columns that name a stay: empty unless the project is given its stays.
_STAYS = {"visit_occurrence_id": "visit", "preceding_visit_occurrence_id": "before"}


class _ChangedError(Exception):
    """The project is no longer what it was when its copy began: that copy is not given."""


def last_night(now: datetime, at: time) -> datetime:
    """When copies were last to be made again: the last time it was that hour."""
    today = datetime.combine(now.date(), at, now.tzinfo)
    return today if today <= now else today - timedelta(days=1)


def is_due(project: Project, known: Opened, since: datetime) -> bool:
    return (
        known.copied_at is None
        or known.copied_at < since
        or known.scope != project.scope()
        # A copy for another scope failed, once it had said who was out of it.
        or known.chosen_for != project.whom()
    )


@dataclass(frozen=True)
class _Copier:
    warehouse: Connection
    workspace: Connection
    project: Project
    # The site's file, as it is when it is asked for: a copy may take an hour.
    declared: Callable[[], Projects]
    known: Opened
    # When it begins: what the warehouse learns after is for the next.
    now: datetime

    @property
    def _number(self) -> int:
        return self.known.project_id

    def _about(self) -> Composable:
        """Whom the project is about, among the people of `omop.person`."""
        people = self.project.people
        conditions: list[Composable] = [SQL("true")]
        for condition, value in (
            (SQL("person.gender_source_value = {}"), people.sex),
            (SQL("person.year_of_birth >= {}"), people.born_from),
            (SQL("person.year_of_birth <= {}"), people.born_until),
        ):
            if value is not None:
                conditions.append(condition.format(Literal(value)))
        return SQL(" and ").join(conditions)

    def _within(self, column: str, until: date | None) -> Composable:
        """That a row is of the project's period."""
        named = Identifier("held", column)
        conditions: list[Composable] = [SQL("true")]
        if self.project.period.since is not None:
            conditions.append(SQL("{} >= {}").format(named, Literal(self.project.period.since)))
        if until is not None:
            conditions.append(SQL("{} <= {}").format(named, Literal(until)))
        return SQL(" and ").join(conditions)

    def _choose(self) -> date:
        """Draws the numbers that are missing; returns the day its people were last chosen."""
        whom = self.project.whom()
        chosen_on = self.known.chosen_on
        anew = chosen_on is None or self.known.chosen_for != whom
        self._mark_who_left(anew=anew)
        with self.warehouse.transaction():
            hold(self.warehouse, gives_way=True)
            people = visits = 0
            if chosen_on is None or anew or self.project.cohort:
                chosen_on = self.now.date()
                people = self._number_people()
            if VISIT in self.project.tables:
                visits = self._number_visits(self._until(chosen_on))
            # Last: whoever keeps the register up to date waits for this row until the end.
            self._still_open(
                "update project.project set people = people + %s, visits = visits + %s, "
                "chosen_on = %s, chosen_for = %s where project_id = %s and closed_at is null",
                [people, visits, chosen_on, whom, self._number],
            )
        return chosen_on

    def _mark_who_left(self, *, anew: bool) -> None:
        """Says who is of the project no longer. Their number stays until the copy they were in
        is replaced: until then, each minute, it is by that number that they are taken out."""
        present = SQL(
            "select from omop.person where person.person_id = warehouse_id and {}"
        ).format(self._about())
        still: Composable = present
        if self.project.cohort:
            # Not forgotten for good. Who is only withheld comes back to a cohort as they were.
            still = SQL("select from core.person where person.person_id = warehouse_id")
        with self.warehouse.transaction():
            hold(self.warehouse, gives_way=True)
            self.warehouse.execute(
                SQL(
                    "update project.person set left_at = now() "
                    "where project_id = %s and left_at is null and not exists ({})"
                ).format(still),
                [self._number],
            )
            if anew:
                # Until they are chosen, nobody is: were the file to say again what it said
                # before, whoever was marked for this would be forgotten for good.
                self.warehouse.execute(
                    "update project.project set chosen_on = null, chosen_for = null "
                    "where project_id = %s",
                    [self._number],
                )
                self.warehouse.execute(
                    SQL(
                        "update project.person set left_at = null "
                        "where project_id = %s and left_at is not null and exists ({})"
                    ).format(present),
                    [self._number],
                )

    def _still_open(self, change: LiteralString, values: list[object]) -> None:
        """Changes the register, unless the project ended meanwhile."""
        if self.warehouse.execute(change, values).rowcount != 1:
            raise _ChangedError

    def _until(self, chosen_on: date) -> date | None:
        """The last day of what is copied: a project that is no cohort is given nothing new."""
        until = self.project.period.until
        if self.project.cohort:
            return until
        return chosen_on if until is None else min(until, chosen_on)

    def _number_people(self) -> int:
        # In an order that is drawn too: that of the warehouse would be the same everywhere.
        added = self.warehouse.execute(
            SQL(
                "insert into project.person (project_id, warehouse_id, local_id) "
                "select project_id, person_id, "
                "project.drawn(people + row_number() over (order by gen_random_uuid()), 15, key) "
                "from ("
                "select person_id from omop.person where {} "
                "except select warehouse_id from project.person where project_id = %(project)s"
                ") as new, project.project where project_id = %(project)s"
            ).format(self._about()),
            {"project": self._number},
        ).rowcount
        self.warehouse.execute("analyze project.person")
        return added

    def _number_visits(self, until: date | None) -> int:
        theirs = SQL(
            "select visit_occurrence_id from omop.visit_occurrence as held "
            "join project.person on project_id = %(project)s and warehouse_id = held.person_id "
            "and left_at is null where {}"
        ).format(self._within("visit_start_date", until))
        values = {"project": self._number}
        self.warehouse.execute(
            SQL(
                "delete from project.visit where project_id = %(project)s "
                "and warehouse_id in (select warehouse_id from project.visit "
                "where project_id = %(project)s except {})"
            ).format(theirs),
            values,
        )
        added = self.warehouse.execute(
            SQL(
                "insert into project.visit (project_id, warehouse_id, local_id) "
                "select project_id, visit_occurrence_id, "
                "project.drawn(visits + row_number() over (order by gen_random_uuid()), 25, key) "
                "from ("
                "{} except select warehouse_id from project.visit where project_id = %(project)s"
                ") as new, project.project where project_id = %(project)s"
            ).format(theirs),
            values,
        ).rowcount
        self.warehouse.execute("analyze project.visit")
        return added

    def _columns(self, table: str) -> list[tuple[str, str]]:
        rows = self.warehouse.execute(
            "select attname::text, format_type(atttypid, atttypmod) from pg_attribute "
            "where attrelid = %s::regclass and attnum > 0 and not attisdropped order by attnum",
            [f"omop.{table}"],
        ).fetchall()
        return [(str(name), str(kind)) for name, kind in rows]

    def _value(self, table: str, held: Given, column: str, until: date | None) -> Composable | None:
        """What a column is given, or nothing when it is left empty."""
        if column == "person_id":
            return SQL("who.local_id")
        if column in _STAYS:
            if VISIT not in self.project.tables:
                return None
            return SQL("{}.local_id").format(Identifier(_STAYS[column]))
        if column == held.key:
            # A period is its person's, one each. Anything else is numbered as it is sorted.
            return (
                SQL("who.local_id") if table == PERIOD else SQL("row_number() over (order by {})")
            ).format(self._order(table, held))
        if (table, column) == (PERSON, "person_source_value"):
            return SQL("encode(who.pseudonym, 'hex')")
        if column not in held.given and column not in self.project.asked()[table].columns:
            return None
        value: Composable = Identifier("held", column)
        if table == PERIOD and column == "observation_period_start_date":
            return SQL("greatest({}, {})").format(value, Literal(self.project.period.since))
        if table == PERIOD and column == "observation_period_end_date":
            return SQL("least({}, {})").format(value, Literal(until))
        return value

    def _order(self, table: str, held: Given) -> Composable:
        """By what the workspace itself holds: the warehouse's own order would tell two
        projects which of their people are the same."""
        if table == VISIT:
            return SQL("visit.local_id")
        if held.dated is None or held.key == "person_id":
            return SQL("who.local_id")
        concept = next(name for name in held.given if name.endswith("_concept_id"))
        # Two that are alike so far stay in an order of their own, the same at each copy. The key is
        # read where it is used: a statement that fails is written whole in the server's journal.
        return SQL(
            "who.local_id, {}, {}, hashint8extended({}, "
            "(select key from project.project where project_id = {}))"
        ).format(
            Identifier("held", held.dated),
            Identifier("held", concept),
            Identifier("held", held.key),
            Literal(self._number),
        )

    def _rows(
        self, table: str, columns: list[tuple[str, str]], until: date | None
    ) -> tuple[Composed, list[str]]:
        """The question that gives a table's rows, and the columns it leaves empty."""
        held = given_tables()[table]
        chosen: list[Composable] = []
        empty = []
        for name, kind in columns:
            value = self._value(table, held, name, until)
            if value is None:
                empty.append(name)
            chosen.append(SQL("({})::{}").format(value or SQL("null"), SQL(kind)))
        conditions = []
        if held.dated is not None:
            conditions.append(self._within(held.dated, until))
        codes = self.project.asked()[table].codes
        if held.coded is not None and codes:
            conditions.append(
                SQL("{} ^@ any ({})").format(
                    Identifier("held", held.coded.column), Literal([*codes])
                )
            )
        if table == PERIOD:
            # What is left of it once brought down to the project's own.
            if self.project.period.since is not None:
                conditions.append(
                    SQL("held.observation_period_end_date >= {}").format(
                        Literal(self.project.period.since)
                    )
                )
            if until is not None:
                conditions.append(
                    SQL("held.observation_period_start_date <= {}").format(Literal(until))
                )
        joins: list[Composable] = []
        if VISIT in self.project.tables:
            joined = [
                (name, alias)
                for name, alias in _STAYS.items()
                if name in {one for one, _ in columns}
            ]
            joins = [
                # A stay out of the project's period is nowhere in its workspace.
                SQL(
                    "{how} join project.visit as {alias} "
                    "on {alias}.project_id = {project} and {alias}.warehouse_id = held.{name}"
                ).format(
                    how=SQL("" if (table, alias) == (VISIT, "visit") else "left"),
                    alias=Identifier(alias),
                    project=Literal(self._number),
                    name=Identifier(name),
                )
                for name, alias in joined
            ]
        question = SQL(
            "with who as (select warehouse_id, local_id, pseudonym from project.person as known "
            "join omop.person on person.person_id = warehouse_id "
            "where project_id = {project} and left_at is null and {about}) "
            "select {chosen} from {table} as held "
            "join who on who.warehouse_id = held.person_id {joins} "
            "where {conditions} order by {order}"
        ).format(
            project=Literal(self._number),
            about=self._about(),
            chosen=SQL(", ").join(chosen),
            table=Identifier("omop", table),
            joins=SQL(" ").join(joins),
            conditions=SQL(" and ").join(conditions or [SQL("true")]),
            order=self._order(table, held),
        )
        return question, empty

    def _fill(self, table: str, until: date | None) -> tuple[int, list[str]]:
        """Makes one table of the workspace; returns how many rows it has, and its columns that
        hold something."""
        columns = self._columns(table)
        question, empty = self._rows(table, columns, until)
        made = Identifier(spaces.made_beside(self.project.id), table)
        self.workspace.execute(
            SQL("create table {} ({})").format(
                made,
                SQL(", ").join(
                    SQL("{} {}").format(Identifier(name), SQL(kind)) for name, kind in columns
                ),
            )
        )
        if empty:
            self.workspace.execute(
                SQL("alter table {} add constraint not_given check (num_nonnulls({}) = 0)").format(
                    made, SQL(", ").join(map(Identifier, empty))
                )
            )
        # Frozen: whoever began reading before finds these rows too, and not an empty table.
        with (
            self.warehouse.cursor().copy(
                SQL("copy ({}) to stdout (format binary)").format(question)
            ) as out,
            self.workspace.cursor() as writing,
        ):
            with writing.copy(
                SQL("copy {} from stdin (format binary, freeze)").format(made)
            ) as into:
                for block in out:
                    into.write(block)
            rows = writing.rowcount
        return rows, [name for name, _ in columns if name not in empty]

    def _finish(self, table: str, filled: list[str]) -> None:
        """Gives a table its key, and an index on whose each row is, and of which stay."""
        made = Identifier(spaces.made_beside(self.project.id), table)
        key = given_tables()[table].key
        self.workspace.execute(
            SQL("alter table {} add primary key ({})").format(made, Identifier(key))
        )
        for name in ("person_id", "visit_occurrence_id"):
            if name in filled and name != key:
                self.workspace.execute(
                    SQL("create index on {} ({})").format(made, Identifier(name))
                )
        self.workspace.execute(SQL("analyze {}").format(made))

    def copy(self) -> str:
        """Makes the copy and gives it to the project's members; says what it holds."""
        chosen_on = self._choose()
        until = self._until(chosen_on)
        copy = uuid4()
        beside = spaces.made_beside(self.project.id)
        rows, filled = {}, {}
        with self.workspace.transaction():
            self.workspace.execute(SQL("create schema {}").format(Identifier(beside)))
            with self.warehouse.transaction():
                self.warehouse.execute("set transaction isolation level repeatable read, read only")
                hold(self.warehouse, gives_way=True)
                for table in self.project.asked():
                    rows[table], filled[table] = self._fill(table, until)
            # The warehouse is not kept waiting for what is done here alone.
            for table, columns in filled.items():
                self._finish(table, columns)
            with spaces.turn(self.workspace):
                self._still_wanted()
                # Whoever left while it was made.
                if left := self._left():
                    spaces.take_out(self.workspace, beside, left)
                spaces.publish(self.workspace, self.project.id, copy)
                # Within the turn: nobody compares the two before both have changed.
                with self.warehouse.transaction():
                    self._still_open(
                        "update project.project set copy = %s, scope = %s, copied_at = %s "
                        "where project_id = %s and closed_at is null",
                        [copy, self.project.scope(), self.now, self._number],
                    )
                    self.warehouse.execute(
                        "delete from project.person where project_id = %s and left_at is not null",
                        [self._number],
                    )
        spaces.sweep(self.workspace)
        return f"copied: {rows.pop(PERSON)} people, {sum(rows.values())} rows about them"

    def _still_wanted(self) -> None:
        now = opened(self.warehouse).get(self.project.id)
        if now is None or (now.project_id, now.copy) != (self._number, self.known.copy):
            raise _ChangedError
        asked = self.declared().open(self.now.date()).get(self.project.id)
        if asked is None or asked.scope() != self.project.scope():
            raise _ChangedError

    def _left(self) -> list[int]:
        rows = self.warehouse.execute(
            "select local_id from project.person where project_id = %s and (left_at is not null "
            "or not exists (select from omop.person where person_id = warehouse_id))",
            [self._number],
        ).fetchall()
        return [number for (number,) in rows]


def copy_due(
    warehouse: Connection,
    workspace: Connection,
    declared: Callable[[], Projects],
    now: datetime,
    nightly: time,
) -> Iterator[Said]:
    """Copies each project that has no copy, asks for something else, or had its last one before
    the night."""
    for slug, project in declared().open(now.date()).items():
        # Asked again for each: the one before may have taken an hour.
        known = opened(warehouse).get(slug)
        # What declares it there did not run yet.
        if known is None or not is_due(project, known, last_night(now, nightly)):
            continue
        try:
            copier = _Copier(warehouse, workspace, project, declared, known, now)
            yield Said(f"`{slug}`: {copier.copy()}")
        except _ChangedError:
            yield Said(f"`{slug}`: changed while it was copied, and will be copied again")
        except QueryCanceled:
            # Who makes OMOP anew asks for it (`apart.py`), and must not find the next one here.
            yield Said(f"`{slug}`: its copy gives way to new OMOP tables, and will be made again")
            return
        except Error as error:
            if warehouse.closed or workspace.closed:
                raise
            yield Said(f"`{slug}`: not copied, its data is as before: {what_failed(error)}", True)
