"""The code the hosts run, as one file, and the command it answers to."""

from __future__ import annotations

import json
import os
import pwd
import subprocess
import sys
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import psycopg
import pytest
import yaml

from eds import host
from eds.cli import main as cli
from eds.database import DATABASES, migrations
from eds.intake.dictionary import platform_dictionary
from eds.intake.example import example_catalogue
from eds.intake.transit import Said
from eds.nominative.keys import Keys
from tests.databases import Server
from tests.intake.test_transit import Door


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


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """What the deployment writes for the intake zone's service, for the account of this test."""
    door = Door(tmp_path / "host")
    written = tmp_path / "intake.json"
    sources = tmp_path / "sources.yaml"
    sources.write_text(yaml.safe_dump(example_catalogue(platform_dictionary())), encoding="utf-8")
    written.write_text(
        json.dumps(
            {
                "deposits": str(door.places.deposits),
                "transit": str(door.places.transit),
                "account": pwd.getpwuid(os.getuid()).pw_name,
                "largest_gib": 1,
                "catalogue": str(sources),
                "databases": {
                    "nominative": {"host": "192.0.2.12", "port": 5432},
                    "warehouse": {"host": "192.0.2.13", "port": 5432},
                },
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(host, "INTAKE", written)
    monkeypatch.setenv(host.CREDENTIALS, str(tmp_path))
    (tmp_path / "keys.json").write_text(Keys.draw().written(), encoding="ascii")
    return written


def test_the_intake_zone_takes_then_loads(
    settings: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert host.main(["take-deposits"]) == 0
    assert host.main(["load-deposits"]) == 0
    assert capsys.readouterr() == ("", "")


def test_a_failure_of_the_platform_is_an_error_and_a_refusal_is_not(
    settings: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    said = [Said("one: refused (manifest)"), Said("two: not loaded", failed=True)]
    monkeypatch.setattr("eds.intake.service.load_taken", lambda *_: iter(said[:1]))
    assert host.main(["load-deposits"]) == 0
    monkeypatch.setattr("eds.intake.service.load_taken", lambda *_: iter(said))
    assert host.main(["load-deposits"]) == host.CANNOT_RUN
    written = capsys.readouterr()
    assert written.out == "one: refused (manifest)\n" * 2
    assert written.err == "two: not loaded\n"


def test_a_fault_of_the_program_never_quotes_what_it_was_reading(
    settings: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    read = "DUPONT Jeanne"

    def fails(*_: object) -> None:
        raise ValueError(read)

    monkeypatch.setattr("eds.intake.service.load_taken", fails)
    assert host.main(["load-deposits"]) == host.CANNOT_RUN
    said = capsys.readouterr().err
    assert "ValueError" in said
    assert "in _load_deposits" in said
    assert read not in said


@pytest.mark.parametrize(
    ("command", "change", "problem"),
    [
        ("take-deposits", lambda held: held.update(account="nobody-here"), "has no account"),
        ("take-deposits", lambda held: held.pop("transit"), "should be: transit"),
        ("load-deposits", lambda held: held["databases"].pop("warehouse"), "databases.warehouse"),
        ("load-deposits", lambda held: held.update(catalogue="/nowhere"), "/nowhere: cannot be"),
    ],
)
def test_settings_that_cannot_be_used_are_said_in_one_line(
    settings: Path,
    capsys: pytest.CaptureFixture[str],
    command: str,
    change: Callable[[dict[str, Any]], object],
    problem: str,
) -> None:
    held = json.loads(settings.read_text(encoding="utf-8"))
    change(held)
    settings.write_text(json.dumps(held), encoding="utf-8")
    assert host.main([command]) == host.CANNOT_RUN
    said = capsys.readouterr().err
    assert problem in said
    assert said.count("\n") == 1


def test_nothing_is_loaded_without_the_keys(
    settings: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (settings.parent / "keys.json").unlink()
    assert host.main(["load-deposits"]) == host.CANNOT_RUN
    assert "keys.json: cannot be read" in capsys.readouterr().err
    settings.unlink()
    assert host.main(["take-deposits"]) == host.CANNOT_RUN
    assert "cannot be read" in capsys.readouterr().err


def test_keys_drawn_for_a_new_table_are_two_and_new(capsys: pytest.CaptureFixture[str]) -> None:
    drawn = []
    for _ in range(2):
        assert host.main(["draw-keys"]) == 0
        drawn.append(json.loads(capsys.readouterr().out))
    assert [set(keys) for keys in drawn] == [{"sealing", "finding"}] * 2
    assert len({key for keys in drawn for key in keys.values()}) == 4
