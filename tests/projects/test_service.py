"""What the warehouse's host runs for projects: two commands, told where things are by one file."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import psycopg
import pytest
import yaml

from eds import host
from eds.cli import main as cli
from eds.database import DATABASES
from tests.databases import ask
from tests.projects.conftest import Site, project

LASTS = date(2199, 1, 1)


@pytest.fixture
def told(site: Site, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The site's file, where the services find it; each server is the tests' own."""
    asked: list[dict[str, Any]] = []

    def connect(**given: Any) -> psycopg.Connection:
        asked.append(given)
        here = given["host"] == host.SOCKET
        account = DATABASES["warehouse"].local[0] if here else DATABASES["workspaces"].fed_by
        assert given["user"] == account
        assert here or (given["host"], given["sslmode"]) == ("192.0.2.14", "verify-full")
        return site.server.connect(site.names[0 if here else 1], account)

    monkeypatch.setattr(psycopg, "connect", connect)
    monkeypatch.setenv(host.CREDENTIALS, str(tmp_path))
    written = tmp_path / "projects.json"
    written.write_text(
        json.dumps(
            {
                "projects": str(tmp_path / "projects.yaml"),
                "workspaces": {"host": "192.0.2.14", "port": 5432},
                "nightly": "01:00",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(host, "PROJECTS", written)
    return tmp_path / "projects.yaml"


def test_a_project_is_opened_then_copied_and_both_are_said(
    site: Site, told: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    site.person(1)
    told.write_text(yaml.safe_dump({"projects": [project(ends_on=LASTS)]}), encoding="utf-8")
    # Nothing is copied of a project that is not opened yet.
    assert host.main(["copy-projects"]) == 0
    assert capsys.readouterr() == ("", "")
    assert host.main(["keep-projects"]) == 0
    assert capsys.readouterr().out == (
        "`cardio`: opened on the opinion AVIS-1, until 2199-01-01\n`cardio`: `ada` is let in\n"
    )
    assert host.main(["copy-projects"]) == 0
    assert capsys.readouterr().out == "`cardio`: copied: 1 people, 0 rows about them\n"
    for command in ("keep-projects", "copy-projects"):
        assert host.main([command]) == 0
        assert capsys.readouterr() == ("", "")
    assert site.read("select count(*) from person") == [(1,)]


def test_a_file_that_cannot_be_used_changes_nothing_of_the_projects(
    site: Site, told: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Least of all does it close the projects it does not name. Nor does it keep anybody in."""
    site.person(1)
    site.person(2)
    told.write_text(yaml.safe_dump({"projects": [project(ends_on=LASTS)]}), encoding="utf-8")
    for command in ("keep-projects", "copy-projects"):
        assert host.main([command]) == 0
    capsys.readouterr()
    told.write_text("", encoding="utf-8")
    site.forget(1)
    for command in ("keep-projects", "copy-projects"):
        assert host.main([command]) == host.CANNOT_RUN
        assert capsys.readouterr().err.startswith(f"{told}: ")
    assert site.read("select count(*) from person") == [(1,)]
    told.unlink()
    assert host.main(["keep-projects"]) == host.CANNOT_RUN
    assert capsys.readouterr().err == f"{told}: cannot be read: No such file or directory\n"
    assert ask(site.owner, "select count(*) from project.project where closed_at is null") == [(1,)]


def test_a_server_that_does_not_answer_is_told_in_one_line(
    told: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def refused(**_: object) -> psycopg.Connection:
        raise psycopg.OperationalError("no server there\nand more")

    monkeypatch.setattr(psycopg, "connect", refused)
    assert host.main(["keep-projects"]) == host.CANNOT_RUN
    assert capsys.readouterr().err == (
        "the workspaces are as before: OperationalError (no server there)\n"
    )


def test_the_sites_file_is_checked_and_printed_for_its_committee(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    file = tmp_path / "projects.yaml"
    file.write_text(yaml.safe_dump({"projects": [project(ends_on=LASTS)]}), encoding="utf-8")
    assert cli(["projects", str(file)]) == 0
    assert "## A made-up study (`cardio`)" in capsys.readouterr().out
    file.write_text(yaml.safe_dump({"projects": [project(tables={"note": []})]}), encoding="utf-8")
    assert cli(["projects", str(file)]) == 2
    assert "no project is given a table `note`" in capsys.readouterr().err
    # The one the lab deploys is one a site could write.
    lab = Path(__file__).parents[2] / "deploy/inventories/lab/projects.yaml"
    assert cli(["projects", str(lab)]) == 0
