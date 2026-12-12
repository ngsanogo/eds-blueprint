"""How a database's tables are made, then changed, by numbered files."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from psycopg import Connection, errors

from eds.database import migrate, migrations
from tests.databases import Server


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
    return server.connect(server.make("madeup"))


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


def test_the_platforms_own_files_follow() -> None:
    assert [m.number for m in migrations("eds.nominative")] == [1]
