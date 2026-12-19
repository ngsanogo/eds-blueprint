"""The workspaces, as the warehouse's host sees them: a schema and accounts for each project.

A copy is made beside the one being read, then takes its name. Nobody waits
for that, and whoever was reading goes on with the rows they began with.
"""

from __future__ import annotations

from collections.abc import Collection, Iterator
from contextlib import contextmanager
from typing import NamedTuple
from uuid import UUID, uuid4

from psycopg import Connection
from psycopg.errors import LockNotAvailable
from psycopg.sql import SQL, Identifier

from eds.database import DATABASES

_READERS, _MEMBERS = "eds_p_", "eds_m_"
_DATA = "s_"
_GONE = "gone_"
WAITS = "1min"
# How long what nobody can reach any more may make us wait for who is still reading it.
_LINGERS = "500ms"


def schema(project: str) -> str:
    return _DATA + project.replace("-", "_")


def made_beside(project: str) -> str:
    return "n_" + project.replace("-", "_")


def reader(project: str) -> str:
    return _READERS + project


class Space(NamedTuple):
    """What the workspaces' server holds of one project."""

    # Which copy of its data, when there is one that its members may read.
    copy: UUID | None
    # By the name they sign in with.
    members: frozenset[str]
    # Whether there is data under its name, whoever may read it.
    there: bool
    # Who else reads it, one way or another. Nothing here let them.
    others: frozenset[str] = frozenset()


NOTHING = Space(None, frozenset(), there=False)


@contextmanager
def turn(workspace: Connection) -> Iterator[None]:
    """Alone to change which data members reach, for as long as the transaction lasts.

    The lock is a table's that no member has any right to: an advisory lock is
    anybody's to take, and to keep.
    """
    with workspace.transaction():
        workspace.execute(SQL("set local lock_timeout = {}").format(WAITS))
        workspace.execute("lock table study.space in share row exclusive mode")
        yield


def held(workspace: Connection) -> dict[str, Space]:
    """Every project the server holds anything of, whoever put it there.

    Data its members may not read is no copy: a backup brings tables back, and
    neither accounts nor what they may read.
    """
    copies: dict[str, UUID] = dict(
        workspace.execute("select project, copy from study.space").fetchall()
    )
    there = {
        str(name).removeprefix(_DATA).replace("_", "-")
        for (name,) in workspace.execute(
            "select nspname from pg_namespace where nspname ^@ %s "
            "and pg_get_userbyid(nspowner) = %s",
            [_DATA, DATABASES["workspaces"].fed_by],
        ).fetchall()
    }
    readers = {
        str(name).removeprefix(_READERS): (
            reads,
            frozenset(map(str, let)),
            frozenset(map(str, all_)),
        )
        for name, reads, let, all_ in workspace.execute(
            "with reader as ("
            "select oid, rolname, to_regnamespace("
            "%(data)s || replace(substr(rolname, length(%(readers)s) + 1), '-', '_')) as data "
            "from pg_roles where rolname ^@ %(readers)s"
            ") select rolname, coalesce(has_schema_privilege(oid, data, 'usage'), false), array("
            "select account.rolname::text from pg_auth_members as lent "
            "join pg_roles as account on account.oid = lent.member "
            # Whoever made the role may lend it, and does not have its rights for that.
            "where lent.roleid = reader.oid and (inherit_option or set_option)"
            "), array("
            # By way of another account too, or by a right of their own.
            "select account.rolname::text from pg_roles as account "
            "where account.oid <> reader.oid and not rolsuper and rolname !~ '^pg_' "
            "and rolname <> %(feeds)s and (pg_has_role(account.oid, reader.oid, 'usage') "
            "or pg_has_role(account.oid, reader.oid, 'set') "
            "or coalesce(has_schema_privilege(account.oid, data, 'usage'), false))"
            ") from reader",
            {"data": _DATA, "readers": _READERS, "feeds": DATABASES["workspaces"].fed_by},
        ).fetchall()
    }
    # Brought back with its rights, and another owner: its members read it all the same.
    there |= {project for project, (reads, _, _) in readers.items() if reads}
    found = {}
    for project in sorted({*copies, *there, *readers}):
        reads, let, all_ = readers.get(project, (False, frozenset(), frozenset()))
        named = f"{_MEMBERS}{project}/"
        members = frozenset(one for one in let if one.startswith(named))
        found[project] = Space(
            copies.get(project) if reads and project in there else None,
            frozenset(one.removeprefix(named) for one in members),
            project in there,
            all_ - members,
        )
    return found


def open_space(workspace: Connection, project: str) -> None:
    workspace.execute("select study.open(%s)", [project])


def admit(workspace: Connection, project: str, member: str) -> None:
    workspace.execute("select study.admit(%s, %s)", [project, member])


def dismiss(workspace: Connection, project: str, member: str) -> bool:
    """Ends a member's right, then their sessions; returns whether their account is gone."""
    workspace.execute("select study.shut_out(%s, %s)", [project, member])
    return remove(workspace, project, member)


def remove(workspace: Connection, project: str, member: str) -> bool:
    """Ends the sessions of an account that has no right any more, then the account."""
    row = workspace.execute("select study.remove(%s, %s)", [project, member]).fetchone()
    return row == (True,)


def _tables(workspace: Connection, where: str) -> list[str]:
    """The tables a copy made in a schema, and not what an administrator added to it."""
    rows = workspace.execute(
        "select relname::text from pg_class join pg_roles on pg_roles.oid = relowner "
        "where relnamespace = to_regnamespace(%s) and relkind = 'r' and rolname = current_user",
        [where],
    ).fetchall()
    return [str(name) for (name,) in rows]


def _put_away(workspace: Connection, project: str) -> None:
    """Takes the project's data out of everyone's reach, whoever is reading it."""
    row = workspace.execute("select to_regnamespace(%s)", [schema(project)]).fetchone()
    if row is None or row[0] is None:
        return
    readers = Identifier(reader(project))
    tables = _tables(workspace, schema(project))
    away = _GONE + uuid4().hex
    workspace.execute(
        SQL("alter schema {} rename to {}").format(Identifier(schema(project)), Identifier(away))
    )
    workspace.execute(SQL("revoke all on schema {} from {}").format(Identifier(away), readers))
    for table in tables:
        workspace.execute(
            SQL("revoke all on table {} from {}").format(Identifier(away, table), readers)
        )


def empty(workspace: Connection, project: str) -> None:
    """Leaves the project without data, until it is copied again."""
    # Its readers' role may be gone, when a backup brought its data back alone.
    open_space(workspace, project)
    _put_away(workspace, project)
    workspace.execute("delete from study.space where project = %s", [project])


def close_space(workspace: Connection, project: str) -> None:
    """Leaves nothing at all of a project that has neither data nor members."""
    workspace.execute("select study.close(%s)", [project])


def publish(workspace: Connection, project: str, copy: UUID) -> None:
    """Puts the copy made beside in the place of the one its members read."""
    _put_away(workspace, project)
    new = Identifier(made_beside(project))
    readers = Identifier(reader(project))
    workspace.execute(SQL("grant usage on schema {} to {}").format(new, readers))
    workspace.execute(SQL("grant select on all tables in schema {} to {}").format(new, readers))
    workspace.execute(SQL("alter schema {} rename to {}").format(new, Identifier(schema(project))))
    workspace.execute(
        "insert into study.space (project, copy) values (%s, %s) "
        "on conflict (project) do update set copy = excluded.copy, made_at = now()",
        [project, copy],
    )


def take_out(workspace: Connection, where: str, people: Collection[int]) -> int:
    """Removes these people's rows from a schema; returns how many of them were there.

    Every table of a workspace says whose its rows are. What refers to them is
    heard now, and not once the transaction ends.
    """
    here = 0
    for table in _tables(workspace, where):
        left = workspace.execute(
            SQL("delete from {} where person_id = any(%s)").format(Identifier(where, table)),
            [list(people)],
        ).rowcount
        if table == "person":
            here = left
    workspace.execute("set constraints all immediate")
    return here


def left_over(workspace: Connection) -> list[tuple[str, str]]:
    """The accounts that read nothing any more, and whose removal was cut short."""
    rows = workspace.execute(
        "select split_part(substr(rolname, length(%(named)s) + 1), '/', 1), "
        "split_part(rolname, '/', 2) from pg_roles as account where rolname ^@ %(named)s "
        "and not exists (select from pg_auth_members "
        "join pg_roles as reader on reader.oid = roleid "
        "where member = account.oid and reader.rolname ^@ %(reads)s) "
        # One that an administrator made is not this service's to remove.
        "and pg_has_role("
        "(select nspowner from pg_namespace where nspname = 'study'), oid, 'member') "
        "order by 1, 2",
        {"named": _MEMBERS, "reads": _READERS},
    ).fetchall()
    return [(str(project), str(member)) for project, member in rows]


def sweep(workspace: Connection) -> None:
    """Destroys what was put away, unless someone still reads the rows they began with.

    The minute's pass and a copy that ends may both be at it.
    """
    rows = workspace.execute(
        "select nspname from pg_namespace join pg_roles on pg_roles.oid = nspowner "
        "where nspname ^@ %s and rolname = current_user order by 1",
        [_GONE],
    ).fetchall()
    for (name,) in rows:
        try:
            with workspace.transaction():
                workspace.execute(SQL("set local lock_timeout = {}").format(_LINGERS))
                workspace.execute(SQL("drop schema if exists {} cascade").format(Identifier(name)))
        except LockNotAvailable:
            continue
