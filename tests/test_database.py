"""How a database's tables are made, then changed, by numbered files."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from psycopg import Connection, errors

from eds.database import DATABASES, migrate, migrations, prepare
from tests.databases import Server, ask


@pytest.fixture
def package(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A made-up package of migrations, its first one written."""
    root = tmp_path / "madeup"
    (root / "migrations").mkdir(parents=True)
    (root / "__init__.py").write_text("", encoding="utf-8")
    (root / "migrations" / "0001_first.sql").write_text(
        "create table thing (id integer);", encoding="utf-8"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.delitem(sys.modules, "madeup", raising=False)
    return root / "migrations"


@pytest.fixture
def owner(server: Server, package: Path) -> Connection:
    connection = server.connect(server.empty())
    migrate(connection, "madeup")
    return connection


def test_each_file_is_applied_once(owner: Connection, package: Path) -> None:
    assert migrate(owner, "madeup") == ()
    (package / "0002_second.sql").write_text(
        "alter table thing add name text; insert into thing values (1, 'a');", encoding="utf-8"
    )
    assert migrate(owner, "madeup") == ("0002_second.sql",)
    assert migrate(owner, "madeup") == ()
    assert owner.execute("select * from thing").fetchall() == [(1, "a")]


def test_a_file_that_fails_leaves_nothing_of_what_came_with_it(
    owner: Connection, package: Path
) -> None:
    (package / "0002_second.sql").write_text("create table other ();", encoding="utf-8")
    (package / "0003_third.sql").write_text(
        "create table another (); select 1/0;", encoding="utf-8"
    )
    with pytest.raises(errors.DivisionByZero):
        migrate(owner, "madeup")
    held = owner.execute("select count(*) from eds_migration").fetchone()
    assert held == (1,)
    assert owner.execute("select to_regclass('other')").fetchone() == (None,)


def test_two_deployments_wait_for_each_other(
    server: Server, owner: Connection, package: Path
) -> None:
    (package / "0002_second.sql").write_text("create table other ();", encoding="utf-8")
    with server.connect(owner.info.dbname) as another, owner.transaction():
        migrate(owner, "madeup")
        another.execute("set lock_timeout = '100ms'")
        with pytest.raises(errors.LockNotAvailable) as waited:
            migrate(another, "madeup")
        # It waits for its turn, and not at a table it began to make.
        assert waited.value.diag.context is None


def test_a_database_of_another_version_is_left_alone(owner: Connection, package: Path) -> None:
    owner.execute("insert into eds_migration (number, name) values (2, '0002_newer.sql')")
    with pytest.raises(ValueError, match=r"another version: it has `0002_newer\.sql`"):
        migrate(owner, "madeup")
    owner.execute("delete from eds_migration where number = 2")
    (package / "0001_first.sql").rename(package / "0001_renamed.sql")
    with pytest.raises(ValueError, match=r"another version: it has `0001_first\.sql`"):
        migrate(owner, "madeup")


@pytest.mark.parametrize(
    ("name", "reason"),
    [("0003_gap.sql", "not numbered"), ("notes.txt", "not a migration's name")],
)
def test_files_that_do_not_follow_are_refused(package: Path, name: str, reason: str) -> None:
    (package / name).write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match=reason):
        migrations("madeup")


@pytest.mark.parametrize("zone", sorted(DATABASES))
def test_a_zones_database_is_made_once(server: Server, zone: str) -> None:
    wanted = DATABASES[zone]._replace(name=f"once_{zone}")
    made = prepare(server.connect, wanted)
    assert f"database once_{zone}" in made
    assert [name for name in made if name.endswith(".sql")] == [
        migration.name for migration in migrations(wanted.package)
    ]
    assert prepare(server.connect, wanted) == ()


@pytest.mark.parametrize("zone", sorted(DATABASES))
def test_few_accounts_of_a_zone_sign_in_and_none_administers(server: Server, zone: str) -> None:
    wanted = DATABASES[zone]
    name = server.make(zone)
    accounts = [wanted.owner, *wanted.accounts]
    with server.connect(name) as owner:
        held = ask(
            owner,
            "select rolname from pg_authid where rolname = any(%s) and (rolsuper "
            "or rolcreatedb or rolreplication or rolbypassrls or rolpassword is not null)",
            accounts,
        )
        assert held == []
        # The workspaces' owner makes the accounts of each project. It administers nothing else.
        creators = ask(
            owner,
            "select rolname from pg_authid where rolname = any(%s) and rolcreaterole",
            accounts,
        )
        assert creators == ([(wanted.owner,)] if wanted.package == "eds.workspaces" else [])
        sign_in = "select rolname from pg_roles where rolname = any(%s) and rolcanlogin order by 1"
        assert ask(owner, sign_in, accounts) == sorted((name,) for name in wanted.logs_in)
        # What runs with its owner's rights runs with no administrator's.
        assert ask(
            owner,
            "select distinct relowner::regrole::text from pg_class "
            "where relkind = 'r' and relnamespace::regnamespace::text not in "
            "('pg_catalog', 'information_schema', 'public')",
        ) == [(wanted.owner,)]
        assert ask(owner, "select proname from pg_proc where prosecdef and proowner = 10") == []


def test_only_a_zones_accounts_connect_to_its_database(server: Server) -> None:
    names = {zone: server.make(zone) for zone in DATABASES}
    with server.connect("postgres") as owner:
        for zone, own in DATABASES.items():
            asked = (
                "select account from unnest(%s::text[]) as account "
                "where has_database_privilege(account, %s, 'connect') order by 1"
            )
            others = [
                account
                for other, database in DATABASES.items()
                if other != zone
                for account in (*database.accounts, database.owner)
            ]
            everyone = [*own.accounts, *others]
            assert ask(owner, asked, everyone, names[zone]) == [
                (account,) for account in sorted(own.accounts)
            ]


@pytest.mark.parametrize("zone", sorted(DATABASES))
def test_what_runs_with_its_owners_rights_looks_first_where_nobody_else_writes(
    server: Server, zone: str
) -> None:
    """An empty path, or none, would put the types of whoever calls before the server's."""
    with server.connect(server.make(zone)) as owner:
        assert not ask(
            owner,
            "select pg_proc.oid::regprocedure::text, proconfig from pg_proc "
            "join pg_namespace on pg_namespace.oid = pronamespace "
            "where nspname !~ '^(pg_|information_schema$)' "
            "and (prosecdef or proconfig::text ~ 'search_path') "
            "and 'search_path=pg_catalog, pg_temp' <> all (coalesce(proconfig, '{{}}')) "
            "and not exists (select from pg_depend where objid = pg_proc.oid and deptype = 'e')",
        )


def test_the_errors_of_who_brings_rows_in_are_not_written_by_the_server(server: Server) -> None:
    wanted = DATABASES["warehouse"]._replace(name="quiet")
    prepare(server.connect, wanted)
    settings = "select rolname, rolconfig from pg_roles where rolname = any(%s) order by 1"
    accounts = [wanted.owner, *wanted.accounts]
    with server.connect("postgres") as owner:
        # What another account is refused stays in the journal.
        expected = [
            (name, ["log_min_messages=log"] if name in wanted.logs_in else None)
            for name in sorted(accounts)
        ]
        assert ask(owner, settings, accounts) == expected
        owner.execute("alter role eds_loading set log_min_messages = warning")
        assert prepare(server.connect, wanted) == ("eds_loading's errors are its own",)
        assert ask(owner, settings, accounts) == expected


def test_an_account_that_should_not_sign_in_is_put_back(server: Server) -> None:
    wanted = DATABASES["warehouse"]._replace(name="put_back")
    prepare(server.connect, wanted)
    with server.connect("postgres") as owner:
        owner.execute("alter role eds_reading login")
    assert prepare(server.connect, wanted) == ("eds_reading no longer signs in",)
