"""The code the hosts run, as one file, and the command it answers to."""

from __future__ import annotations

import subprocess
import sys
import zipfile
from pathlib import Path

import psycopg
import pytest

from eds import host
from eds.cli import main as cli
from eds.database import DATABASES, migrations
from tests.databases import Server


@pytest.fixture
def local(server: Server, monkeypatch: pytest.MonkeyPatch) -> Server:
    """The tests' server, where a host finds its own."""
    made: list[dict[str, object]] = []

    def connect(**asked: object) -> psycopg.Connection:
        made.append(asked)
        assert asked["host"] == "/run/postgresql"
        assert asked["connect_timeout"] == host.CONNECT_SECONDS
        return server.connect(str(asked["dbname"]))

    monkeypatch.setattr(psycopg, "connect", connect)
    return server


def test_the_same_code_makes_the_same_file(tmp_path: Path) -> None:
    first, second = tmp_path / "first.pyz", tmp_path / "second.pyz"
    host.bundle(first)
    assert cli(["bundle", "--out", str(second)]) == 0
    assert first.read_bytes() == second.read_bytes()
    assert sorted(path.name for path in tmp_path.iterdir()) == ["first.pyz", "second.pyz"]


def test_the_file_holds_what_the_code_reads_and_nothing_compiled(tmp_path: Path) -> None:
    host.bundle(tmp_path / "eds.pyz")
    held = zipfile.ZipFile(tmp_path / "eds.pyz").namelist()
    for database in DATABASES.values():
        folder = database.package.replace(".", "/")
        for migration in migrations(database.package):
            assert f"{folder}/migrations/{migration.name}" in held
    assert "eds/intake/dictionary.yaml" in held
    assert not [name for name in held if "__pycache__" in name or name.endswith(".pyc")]


def test_the_file_runs_by_itself(tmp_path: Path) -> None:
    host.bundle(tmp_path / "eds.pyz")
    done = subprocess.run(  # noqa: S603 - this Python, and the file just made
        [
            sys.executable,
            "-I",
            "-c",
            "import runpy, sys; sys.argv = ['eds', 'prepare-database', '--help'];"
            f"runpy.run_path({str(tmp_path / 'eds.pyz')!r}, run_name='__main__')",
        ],
        capture_output=True,
        text=True,
        check=False,
        cwd=tmp_path,
        env={},  # a host has nothing of this machine's
    )
    assert done.returncode == 0, done.stderr
    assert "nominative" in done.stdout


def test_preparing_a_database_says_what_it_changed_once(
    local: Server, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setitem(DATABASES, "warehouse", DATABASES["warehouse"]._replace(name="on_a_host"))
    assert host.main(["prepare-database", "warehouse"]) == 0
    assert "database on_a_host\n" in capsys.readouterr().out
    assert host.main(["prepare-database", "warehouse"]) == 0
    assert capsys.readouterr().out == ""


def test_what_keeps_a_database_from_being_ready_is_said_in_one_line(
    local: Server, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setitem(DATABASES, "warehouse", DATABASES["warehouse"]._replace(name="newer"))
    assert host.main(["prepare-database", "warehouse"]) == 0
    with local.connect("newer") as owner:
        owner.execute("insert into eds_migration (number, name) values (99, '0099_newer.sql')")
    capsys.readouterr()
    assert host.main(["prepare-database", "warehouse"]) == host.CANNOT_RUN
    said = capsys.readouterr().err
    assert "it has `0099_newer.sql`" in said
    assert said.count("\n") == 1

    def unreachable(**_: object) -> psycopg.Connection:
        raise psycopg.OperationalError("no socket there")

    monkeypatch.setattr(psycopg, "connect", unreachable)
    assert host.main(["prepare-database", "nominative"]) == host.CANNOT_RUN
    assert capsys.readouterr().err == "`nominative`'s database is not ready: no socket there\n"
