"""Copy one project's allowed tables into its workspace, under its own pseudonyms.

The database draws the pseudonyms and refuses a project that should not be
extracted. This module only carries the rows across, and never logs one.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from psycopg import Connection, Error, sql

# A foreign key, the table it points at, and the alias of that join. Outside
# the project, the column is left empty: the warehouse's number would join the
# two back together.
_LINKS = (
    ("visit_occurrence_id", "visit_occurrence", "fk_visit"),
    ("preceding_visit_occurrence_id", "visit_occurrence", "fk_preceding_visit"),
    ("provider_id", "provider", "fk_provider"),
    ("visit_detail_id", "visit_detail", "fk_visit_detail"),
    ("care_site_id", "care_site", "fk_care_site"),
    ("location_id", "location", "fk_location"),
    # Never in a project's list: the warehouse's own event number must not cross.
    ("measurement_event_id", "event", "fk_measurement_event"),
    ("observation_event_id", "event", "fk_observation_event"),
)
_BATCH = 1_000


class ProjectError(Exception):
    """The database refused the project. `code` is PJ001 to PJ004."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _raise(error: Error) -> None:
    text = error.diag.message_primary or ""
    if text.startswith("PJ"):
        raise ProjectError(text) from error
    raise error


@dataclass(frozen=True)
class _Relation:
    name: str
    key: str
    # False when the key is the person's (death): the person's alias is the row.
    own_alias: bool
    source: str | None


def _relations(connection: Connection) -> dict[str, _Relation]:
    rows = connection.execute(
        "select name, key_column, source_column from project.relation order by 1"
    ).fetchall()
    return {
        str(name): _Relation(str(name), str(key), str(name) != "death", source)
        for name, key, source in rows
    }


def record(
    connection: Connection,
    slug: str,
    *,
    title: str,
    opinion: str,
    opinion_on: date,
    favourable: bool,
    ends_on: date,
    cohort: bool,
    tables: Sequence[str],
    year_from: int | None = None,
    year_to: int | None = None,
    gender_concept_id: int | None = None,
) -> None:
    """Records a project. The database refuses one that cannot be extracted."""
    try:
        connection.execute(
            "select project.record(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            [
                slug,
                title,
                opinion,
                opinion_on,
                favourable,
                ends_on,
                cohort,
                year_from,
                year_to,
                gender_concept_id,
                list(tables),
            ],
        )
    except Error as error:
        _raise(error)


def admit(connection: Connection, slug: str, member: str, until: date) -> None:
    try:
        connection.execute("select project.admit(%s, %s, %s)", [slug, member, until])
    except Error as error:
        _raise(error)


def _schema(slug: str) -> str:
    return "s_" + slug.replace("-", "_")


def _role(member: str) -> str:
    return "eds_m_" + member.replace("-", "_")


def _columns(connection: Connection, table: str) -> list[tuple[str, str, bool]]:
    rows = connection.execute(
        "select a.attname, pg_catalog.format_type(a.atttypid, a.atttypmod), a.attnotnull "
        "from pg_attribute as a "
        "join pg_class as c on c.oid = a.attrelid "
        "join pg_namespace as n on n.oid = c.relnamespace "
        "where n.nspname = 'omop' and c.relname = %s and a.attnum > 0 and not a.attisdropped "
        "order by a.attnum",
        [table],
    ).fetchall()
    return [(str(name), str(kind), bool(required)) for name, kind, required in rows]


def _link(column: str) -> tuple[str, str] | None:
    for name, target, alias in _LINKS:
        if name == column:
            return target, alias
    return None


def _nulled(column: str, scope: set[str]) -> bool:
    linked = _link(column)
    return linked is not None and linked[0] not in scope


def _expression(column: str, relation: _Relation, scope: set[str]) -> sql.Composable:
    if _nulled(column, scope):
        return sql.SQL("null")
    if column == relation.key and relation.own_alias:
        return sql.SQL("own.local_id")
    if column == "person_id" or (not relation.own_alias and column == relation.key):
        return sql.SQL("people.local_id")
    if column == relation.source:
        return sql.SQL("own.source_value" if relation.own_alias else "people.source_value")
    linked = _link(column)
    if linked is not None:
        return sql.SQL("{}.local_id").format(sql.Identifier(linked[1]))
    return sql.SQL("t.{}").format(sql.Identifier(column))


def _query(
    relation: _Relation, columns: list[str], scope: set[str]
) -> tuple[sql.Composed, list[object]]:
    """The select and its parameters. The project id replaces the marker PROJECT."""
    chosen = sql.SQL(", ").join(_expression(column, relation, scope) for column in columns)
    person = sql.Identifier("person_id" if relation.own_alias else relation.key)
    parts = [
        sql.SQL(
            "join project.alias as people on people.project_id = %s "
            "and people.relation = 'person' and people.warehouse_id = t.{}"
        ).format(person)
    ]
    values: list[object] = ["PROJECT"]
    if relation.own_alias:
        parts.append(
            sql.SQL(
                "join project.alias as own on own.project_id = %s and own.relation = %s "
                "and own.warehouse_id = t.{}"
            ).format(sql.Identifier(relation.key))
        )
        values += ["PROJECT", relation.name]
    parts.append(sql.SQL("join omop.person as still on still.person_id = t.{}").format(person))
    present = set(columns)
    for column, target, alias in _LINKS:
        if column in present and target in scope and column != relation.key:
            parts.append(
                sql.SQL(
                    "left join project.alias as {} on {}.project_id = %s and {}.relation = %s "
                    "and {}.warehouse_id = t.{}"
                ).format(
                    sql.Identifier(alias),
                    sql.Identifier(alias),
                    sql.Identifier(alias),
                    sql.Identifier(alias),
                    sql.Identifier(column),
                )
            )
            values += ["PROJECT", target]
    statement = sql.SQL("select {} from omop.{} as t {}").format(
        chosen, sql.Identifier(relation.name), sql.SQL(" ").join(parts)
    )
    if not isinstance(statement, sql.Composed):
        raise RuntimeError("the query was not composed")
    return statement, values


def copy_project(warehouse: Connection, workspace: Connection, slug: str) -> None:
    """Settles the project's pseudonyms and replaces its rows from the OMOP tables.

    Someone who left those tables leaves the workspace on this copy. The lock is
    the one a reader takes before the tables are rebuilt, so that rebuild waits.
    """
    with warehouse.transaction():
        warehouse.execute("lock table omop.person in access share mode")
        _copy_project(warehouse, workspace, slug)


def _copy_project(warehouse: Connection, workspace: Connection, slug: str) -> None:
    try:
        warehouse.execute("select project.settle(%s)", [slug])
    except Error as error:
        _raise(error)
    found = warehouse.execute(
        "select project_id from project.project where slug = %s", [slug]
    ).fetchone()
    if found is None:
        raise ProjectError("PJ003")
    project_id = int(found[0])
    scope = {
        str(name)
        for (name,) in warehouse.execute(
            "select table_name from project.scope where project_id = %s", [project_id]
        )
    }
    relations = _relations(warehouse)
    schema = _schema(slug)
    with workspace.transaction():
        workspace.execute("select study.open(%s)", [slug])
        _withdraw(warehouse, workspace, slug, schema)
        workspace.execute(
            "create temporary table project_present (person_id integer) on commit drop"
        )
        with warehouse.transaction(), warehouse.cursor(name="project_present") as present:
            present.itersize = _BATCH
            present.execute(
                "select alias.local_id from project.alias as alias "
                "join omop.person as person on person.person_id = alias.warehouse_id "
                "where alias.project_id = %s and alias.relation = 'person'",
                [project_id],
            )
            while batch := present.fetchmany(_BATCH):
                workspace.cursor().executemany("insert into project_present values (%s)", batch)
        for name in sorted(scope, key=lambda item: item != "person"):
            relation = relations[name]
            described = _columns(warehouse, name)
            checks = [
                str(text)
                for (text,) in warehouse.execute(
                    "select pg_get_constraintdef(oid) from pg_constraint "
                    "where conrelid = %s::regclass and contype = 'c'",
                    [f"omop.{name}"],
                )
            ]
            _create(workspace, schema, relation, described, scope, checks)
            workspace.execute(
                sql.SQL("delete from {}.{}").format(sql.Identifier(schema), sql.Identifier(name))
            )
            query, parameters = _query(relation, [column for column, _, _ in described], scope)
            parameters = [project_id if value == "PROJECT" else value for value in parameters]
            insert = sql.SQL("insert into {}.{} ({}) values ({})").format(
                sql.Identifier(schema),
                sql.Identifier(name),
                sql.SQL(", ").join(sql.Identifier(column) for column, _, _ in described),
                sql.SQL(", ").join(sql.Placeholder() for _ in described),
            )
            with warehouse.transaction(), warehouse.cursor(name=f"project_copy_{name}") as reading:
                reading.itersize = _BATCH
                reading.execute(query, parameters)
                with workspace.cursor() as writing:
                    while batch := reading.fetchmany(_BATCH):
                        writing.executemany(insert, batch)
        for member, until in warehouse.execute(
            "select member.member, member.until from project.member as member "
            "join project.project as project on project.project_id = member.project_id "
            "where project.slug = %s and member.until >= current_date "
            "and project.ends_on >= current_date and project.favourable",
            [slug],
        ):
            workspace.execute("select study.admit(%s, %s, %s)", [slug, member, until])
            workspace.execute(
                sql.SQL("grant select on all tables in schema {} to {}").format(
                    sql.Identifier(schema), sql.Identifier(_role(str(member)))
                )
            )
        workspace.execute("select study.trace_members()")


def _withdraw(warehouse: Connection, workspace: Connection, slug: str, schema: str) -> None:
    """Takes read access back from a member whose date, or the project's, has passed."""
    lapsed = warehouse.execute(
        "select member.member from project.member as member "
        "join project.project as project on project.project_id = member.project_id "
        "where project.slug = %s and (member.until < current_date "
        "or project.ends_on < current_date or not project.favourable)",
        [slug],
    ).fetchall()
    for (member,) in lapsed:
        role = _role(str(member))
        if workspace.execute("select 1 from pg_roles where rolname = %s", [role]).fetchone():
            workspace.execute(
                sql.SQL("revoke all on all tables in schema {} from {}").format(
                    sql.Identifier(schema), sql.Identifier(role)
                )
            )
            workspace.execute(
                sql.SQL("revoke usage on schema {} from {}").format(
                    sql.Identifier(schema), sql.Identifier(role)
                )
            )


def _create(
    workspace: Connection,
    schema: str,
    relation: _Relation,
    columns: list[tuple[str, str, bool]],
    scope: set[str],
    checks: list[str],
) -> None:
    definitions: list[sql.Composable] = [
        sql.SQL("{} {}{}").format(
            sql.Identifier(name),
            sql.SQL(kind),
            sql.SQL("") if _nulled(name, scope) or not required else sql.SQL(" not null"),
        )
        for name, kind, required in columns
    ]
    definitions += [sql.SQL(check) for check in checks]
    workspace.execute(
        sql.SQL("create table if not exists {}.{} ({}, primary key ({}))").format(
            sql.Identifier(schema),
            sql.Identifier(relation.name),
            sql.SQL(", ").join(definitions),
            sql.Identifier(relation.key),
        )
    )


def projects_to_copy(connection: Connection) -> list[str]:
    """The projects an extraction may refresh today."""
    return [
        str(slug)
        for (slug,) in connection.execute(
            "select slug from project.project "
            "where favourable and ends_on >= current_date order by slug"
        )
    ]
