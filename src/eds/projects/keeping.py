"""Keeps each workspace to what the site declares, minute after minute.

Nothing is copied here, so that nothing here waits for a copy: a project that
ended is closed, whoever is no longer a member is shut out, and whoever left
what studies read leaves every workspace. The register of the warehouse and
the workspaces' server are each compared with what the site declares, and
brought back to it: what one of them lost, or kept from before a backup was
brought back, is put right the same way.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import partial
from typing import NamedTuple
from uuid import UUID

from psycopg import Connection, Error

from eds.intake.transit import Said
from eds.projects import spaces
from eds.projects.declared import Project, Projects

# How old the data of a workspace may grow, when its copies fail: what was corrected or destroyed
# in the warehouse since is still there.
LASTS = timedelta(days=7)


class Opened(NamedTuple):
    """A project of the register that is not closed."""

    project_id: int
    slug: str
    title: str
    cohort: bool
    opinion: str
    opinion_on: date
    ends_on: date
    # The last copy of its data, if it is still good: what it is made of, and when it was made.
    copy: UUID | None
    scope: str | None
    copied_at: datetime | None
    # When its people were chosen, and by what.
    chosen_on: date | None
    chosen_for: str | None


def opened(warehouse: Connection) -> dict[str, Opened]:
    rows = warehouse.execute(
        "select project_id, slug, title, cohort, opinion, opinion_on, ends_on, copy, scope, "
        "copied_at, chosen_on, chosen_for from project.project where closed_at is null "
        "order by slug"
    ).fetchall()
    return {one.slug: one for one in map(Opened._make, rows)}


def what_failed(error: Error) -> str:
    """Why a database did not do it. Its message may quote a row: the state does not."""
    return error.sqlstate or type(error).__name__


# What a server says of the moment, and not of what it was asked: a connection that is lost, two
# who wait for each other, no room left, someone who stops it, a disk, a fault of its own.
_OF_THE_MOMENT = ("08", "40", "53", "57", "58", "XX", "55P03")


def _may_pass(error: Error) -> bool:
    return error.sqlstate is None or error.sqlstate.startswith(_OF_THE_MOMENT)


class _UndoneError(Exception):
    """What this service cannot do, and an administrator can."""


# What is done for one project on its own: it says what it changed, if anything.
Step = Callable[[], Iterator[str]]


@dataclass(frozen=True)
class _Keeper:
    """What there is to do, one step at a time: none waits for another to have been possible."""

    warehouse: Connection
    workspace: Connection
    # Nothing when the site's file cannot be read.
    declared: Projects | None
    today: date

    def departures(self) -> Iterator[tuple[str, Step]]:
        """Whoever is no longer in what studies read, whatever the reason, or of their project."""
        rows = self.warehouse.execute(
            "select slug, project_id, array_agg(local_id) from ("
            "select project_id, local_id from project.person where left_at is not null union all "
            "select project_id, local_id from project.person where left_at is null "
            "and not exists (select from omop.person where person_id = warehouse_id)"
            ") as gone join project.project using (project_id) where closed_at is null "
            "group by slug, project_id order by slug"
        ).fetchall()
        for slug, number, people in rows:
            yield slug, partial(self._take_out, slug, number, people)

    def _take_out(self, slug: str, number: int, people: list[int]) -> Iterator[str]:
        left = None
        with spaces.turn(self.workspace):
            try:
                with self.workspace.transaction():
                    left = spaces.take_out(self.workspace, spaces.schema(slug), people)
            except Error as error:
                if _may_pass(error):
                    raise
                # Something that was added to it holds them. Rather no data than theirs.
                spaces.empty(self.workspace, slug)
            # A project that is no cohort does not take them back, should they come back.
            self.warehouse.execute(
                "update project.person set left_at = now() from project.project "
                "where project.project_id = person.project_id and person.project_id = %s "
                "and local_id = any(%s) and left_at is null and not cohort",
                [number, people],
            )
        if left is None:
            yield "what was added to its data keeps who left in it, and it is put away"
        elif left:
            yield f"{left} of its people are no longer in its workspace"

    def declarations(self) -> Iterator[tuple[str, Step]]:
        """Each project as its site declares it: first what must end, then what may begin."""
        # Not while a copy changes both.
        with spaces.turn(self.workspace):
            register = opened(self.warehouse)
            held = spaces.held(self.workspace)
        wanted: Mapping[str, Project] = {}
        if self.declared is not None:
            wanted = self.declared.open(self.today)
            over = {*register, *held} - set(wanted)
        else:
            # What was last declared still says when a project ends. What the register does not
            # know is nobody's: nothing would say who must leave it.
            ended = {slug for slug, known in register.items() if known.ends_on < self.today}
            over = ended | (set(held) - set(register))
        for slug in sorted(over):
            yield from self._end(slug, register.get(slug), held.get(slug))
        if self.declared is None:
            for slug in sorted(set(register) - over):
                yield from self._check(slug, register[slug], held.get(slug, spaces.NOTHING))
        for slug, project in wanted.items():
            yield from self._let_in(project, register.get(slug), held.get(slug))

    def _end(
        self, slug: str, known: Opened | None, space: spaces.Space | None
    ) -> Iterator[tuple[str, Step]]:
        """First its data, which takes everything from whoever could read it."""
        yield slug, partial(self._put_away, slug, known, space)
        if space is not None:
            for member in sorted(space.members):
                yield slug, partial(self._dismiss, slug, member)
            yield slug, partial(self._close, slug)

    def _put_away(
        self, slug: str, known: Opened | None, space: spaces.Space | None
    ) -> Iterator[str]:
        declared = self.declared is not None and slug in self.declared.by_id
        # Left out of the file, perhaps by mistake: the numbers of a cohort cannot be drawn again.
        perhaps = known is not None and not declared and self.today <= known.ends_on
        with spaces.turn(self.workspace):
            if space is not None:
                spaces.empty(self.workspace, slug)
            if known is not None and (known.copy is not None or not perhaps):
                self._forget_copy(known, closed=not perhaps)
        if known is not None and not perhaps:
            yield "it is over"
        elif known is not None and known.copy is not None:
            yield f"no longer declared: the numbers drawn for it are kept to {known.ends_on}"

    def _forget_copy(self, known: Opened, *, closed: bool = False) -> None:
        self.warehouse.execute(
            "update project.project set copy = null, scope = null, copied_at = null, "
            "closed_at = case when %s then now() end where project_id = %s and closed_at is null",
            [closed, known.project_id],
        )

    def _dismiss(self, slug: str, member: str) -> Iterator[str]:
        if spaces.dismiss(self.workspace, slug, member):
            yield f"`{member}` is no longer let in"
        else:
            yield f"`{member}` is no longer let in: their account owns something, and is kept"

    def _close(self, slug: str) -> Iterator[str]:
        with spaces.turn(self.workspace):
            spaces.close_space(self.workspace, slug)
        yield "its workspace is closed"

    def _let_in(
        self, project: Project, known: Opened | None, space: spaces.Space | None
    ) -> Iterator[tuple[str, Step]]:
        """Has the register and the workspace say what is declared of a project that is open."""
        here = space if space is not None else spaces.NOTHING
        yield project.id, partial(self._record, project, known)
        if space is None:
            yield project.id, partial(self._open, project.id)
        yield from self._check(project.id, known, here)
        admitted = project.admitted(self.today)
        for member in sorted(here.members - admitted):
            yield project.id, partial(self._dismiss, project.id, member)
        for member in sorted(admitted - here.members):
            yield project.id, partial(self._admit, project.id, member)

    def _check(
        self, slug: str, known: Opened | None, here: spaces.Space
    ) -> Iterator[tuple[str, Step]]:
        yield slug, partial(self._trust, slug, known, here)
        if here.others:
            yield slug, partial(self._question, here.others)

    def _question(self, others: frozenset[str]) -> Iterator[str]:
        named = ", ".join(f"`{one}`" for one in sorted(others))
        raise _UndoneError(f"read by {named}, which an administrator let in")
        yield

    def _record(self, project: Project, known: Opened | None) -> Iterator[str]:
        opinion = project.opinion
        said = (project.title, project.cohort, opinion.reference, opinion.given_on, project.ends_on)
        if known is None:
            self.warehouse.execute(
                "insert into project.project (slug, title, cohort, opinion, opinion_on, ends_on) "
                "values (%s, %s, %s, %s, %s, %s)",
                [project.id, *said],
            )
            yield f"opened on the opinion {opinion.reference}, until {project.ends_on}"
        elif said != (known.title, known.cohort, known.opinion, known.opinion_on, known.ends_on):
            self.warehouse.execute(
                "update project.project set title = %s, cohort = %s, opinion = %s, "
                "opinion_on = %s, ends_on = %s where project_id = %s",
                [*said, known.project_id],
            )
            yield f"on the opinion {opinion.reference}, until {project.ends_on}"

    def _open(self, slug: str) -> Iterator[str]:
        spaces.open_space(self.workspace, slug)
        yield from ()

    def _trust(self, slug: str, known: Opened | None, here: spaces.Space) -> Iterator[str]:
        """Puts away data that is not the last copy made, or that no copy replaced for long."""
        copy = known.copy if known is not None else None
        copied_at = known.copied_at if known is not None else None
        old = copied_at is not None and self.today - copied_at.date() > LASTS
        # With no copy in the register, there is nothing here, not even what nobody may read.
        if here.copy == copy and not old and here.there == (copy is not None):
            return
        with spaces.turn(self.workspace):
            since = opened(self.warehouse).get(slug)
            if copy != (since.copy if since is not None else None):
                # Copied again meanwhile.
                return
            if here.there:
                spaces.empty(self.workspace, slug)
            if known is not None and copy is not None:
                self._forget_copy(known)
        if not here.there:
            return
        if here.copy != copy or copy is None:
            # Brought back from a backup, or left half-way.
            yield "its data is not the last copy made, and is put away"
        else:
            yield f"its data is of {copied_at:%Y-%m-%d}, and is put away"

    def _admit(self, slug: str, member: str) -> Iterator[str]:
        spaces.admit(self.workspace, slug, member)
        yield f"`{member}` is let in"

    def leftovers(self) -> Iterator[tuple[str, Step]]:
        """Who was who in what is over, and accounts whose removal was cut short."""
        rows = self.warehouse.execute(
            "select slug, project_id from project.project where closed_at is not null and ("
            "exists (select from project.person where person.project_id = project.project_id) "
            "or exists (select from project.visit where visit.project_id = project.project_id)"
            ") order by project_id"
        ).fetchall()
        for slug, number in rows:
            yield slug, partial(self._forget, number)
        for slug, member in spaces.left_over(self.workspace):
            yield slug, partial(self._remove, slug, member)

    def _forget(self, number: int) -> Iterator[str]:
        with self.warehouse.transaction():
            for table in (b"project.visit", b"project.person"):
                self.warehouse.execute(
                    b"delete from " + table + b" where project_id = %s", [number]
                )
        yield "who was who in it is forgotten"

    def _remove(self, slug: str, member: str) -> Iterator[str]:
        spaces.remove(self.workspace, slug, member)
        yield from ()


def keep(
    warehouse: Connection, workspace: Connection, declared: Projects | None, today: date
) -> Iterator[Said]:
    """Does all of it, and says what it changed. Who must leave comes first."""
    keeper = _Keeper(warehouse, workspace, declared, today)

    def failed(error: Error, of: str = "") -> Said:
        if warehouse.closed or workspace.closed:
            raise error
        return Said(f"{of}not kept to what is declared: {what_failed(error)}", True)

    for what in (keeper.departures, keeper.declarations, keeper.leftovers):
        try:
            steps = list(what())
        except Error as error:
            # What could not be asked keeps nothing else from being done.
            yield failed(error)
            continue
        for slug, step in steps:
            try:
                for line in step():
                    yield Said(f"`{slug}`: {line}")
            except _UndoneError as undone:
                yield Said(f"`{slug}`: {undone}", True)
            except Error as error:
                yield failed(error, f"`{slug}`: ")
    spaces.sweep(workspace)
