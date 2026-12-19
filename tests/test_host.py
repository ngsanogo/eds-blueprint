"""The code the hosts run, as one file, and the command it answers to."""

from __future__ import annotations

import io
import json
import os
import pwd
import subprocess
import sys
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest
import yaml

from eds import host
from eds.cli import main as cli
from eds.database import DATABASES, migrations
from eds.intake.answers import Answers
from eds.intake.dictionary import platform_dictionary
from eds.intake.example import example_catalogue
from eds.intake.transit import Said
from eds.nominative.correspondence import Correspondence
from eds.nominative.keys import Keys
from eds.reidentification import officer as sender
from tests.databases import Server
from tests.intake.test_transit import Door
from tests.warehouse.vocabulary import CONCEPTS, VERSION, athena, write_archive


@pytest.fixture
def local(server: Server, monkeypatch: pytest.MonkeyPatch) -> Server:
    """The tests' server, where a host finds its own."""
    made: list[dict[str, object]] = []

    def connect(**asked: object) -> psycopg.Connection:
        made.append(asked)
        assert asked["host"] == "/run/postgresql"
        assert asked["connect_timeout"] == host.CONNECT_SECONDS
        return server.connect(str(asked["dbname"]), options=str(asked.get("options", "")))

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
    assert {"eds/intake/dictionary.yaml", "eds/projects/tables.yaml"} <= set(held)
    shared = ("door/texts.yaml", "door/pages/base.html", "door/pages/style.css")
    team = ("reidentification/texts.yaml", "reidentification/pages/copy.css")
    assert {f"eds/{name}" for name in (*shared, *team)} <= set(held)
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


ROLES = Path(__file__).parents[1] / "deploy" / "roles"
# What Debian's packages are imported as.
IMPORTED_AS = {
    "python3-cryptography": "cryptography",
    "python3-jinja2": "jinja2",
    "python3-jwt": "jwt",
    "python3-psycopg": "psycopg",
    "python3-pydantic": "pydantic",
    "python3-starlette": "starlette",
    "python3-uvicorn": "uvicorn",
    "python3-yaml": "yaml",
}
# A host that has Python and these libraries alone.
BARE_HOST = """
import sys

class Absent:
    def find_spec(self, name, path=None, target=None):
        if name in {absent}:
            raise ModuleNotFoundError(f"this host has no {{name}}", name=name)

sys.meta_path.insert(0, Absent())
from eds.host import main
main({command})
"""


@pytest.mark.parametrize(
    ("role", "command"),
    [
        ("database", ["prepare-database", "warehouse"]),
        ("vocabulary", ["load-vocabulary"]),
        ("vocabulary", ["list-unmapped"]),
        ("completeness", ["report-completeness"]),
        ("intake", ["draw-keys"]),
        ("intake", ["take-deposits"]),
        ("intake", ["load-deposits"]),
        ("intake", ["keep-to-retention"]),
        # With what the role `intake` installed on the same host.
        ("intake", ["tell-officer"]),
        ("reidentification", ["open-reidentification"]),
        ("workspaces", ["keep-projects"]),
        ("workspaces", ["copy-projects"]),
    ],
)
def test_a_role_installs_what_the_command_it_runs_needs(role: str, command: list[str]) -> None:
    """The product's code, and the libraries it imports: no more are on the host."""
    (installed,) = [
        task["vars"]["software_libraries"]
        for file in sorted((ROLES / role / "tasks").glob("*.yml"))
        for task in yaml.safe_load(file.read_text(encoding="utf-8"))
        if task.get("ansible.builtin.import_role") == {"name": "software", "tasks_from": "product"}
    ]
    absent = set(IMPORTED_AS.values()) - {IMPORTED_AS[library] for library in installed}
    done = subprocess.run(  # noqa: S603 - this Python, with a program written here
        [sys.executable, "-c", BARE_HOST.format(absent=absent, command=command)],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    # There is nothing to do here for most of them: they say so, and miss no library.
    assert "ModuleNotFoundError" not in done.stderr, done.stderr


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
                "answers": str(tmp_path / "answers"),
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


def test_the_night_runs_without_the_keys_of_identities(
    settings: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    (settings.parent / "keys.json").unlink()
    said = [Said("kept from 2006-12-01: no row destroyed")]
    monkeypatch.setattr("eds.intake.service.keep_to_retention", lambda *_: iter(said))
    assert host.main(["keep-to-retention"]) == 0
    assert capsys.readouterr() == ("kept from 2006-12-01: no row destroyed\n", "")


def test_requests_are_answered_without_the_keys_of_identities(
    settings: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    (settings.parent / "keys.json").unlink()
    given = []

    def answer(_: object, answers: Answers, *__: object) -> Iterator[Said]:
        given.append(answers.folder)
        yield Said("request 1: a copy about 1 people is ready")

    monkeypatch.setattr("eds.intake.rights.answer_rights", answer)
    assert host.main(["answer-rights"]) == 0
    assert capsys.readouterr() == ("request 1: a copy about 1 people is ready\n", "")
    assert given == [settings.parent / "answers"]
    looked = Said("request 2: whom it describes was looked for")
    monkeypatch.setattr("eds.intake.selection.select_people", lambda *_: iter([looked]))
    assert host.main(["select-people"]) == 0
    assert capsys.readouterr() == (f"{looked.text}\n", "")


@pytest.fixture
def officer(settings: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """What the deployment writes to say who the data-protection officer is."""
    written = settings.with_name("officer.json")
    held = {
        "relay": {"host": "relais.example.org", "port": 587},
        "encryption": "starttls",
        "root": None,
        "sender": "entrepot@example.org",
        "officer": "delegue@example.org",
    }
    written.write_text(json.dumps(held), encoding="utf-8")
    monkeypatch.setattr(host, "OFFICER", written)
    return written


def test_the_officer_is_written_to_without_the_keys_of_identities(
    officer: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    officer.with_name("keys.json").unlink()
    told = Said("request 3: the data-protection officer is told")
    held_back = Said("the data-protection officer is not told: no relay", failed=True)
    monkeypatch.setattr(sender, "tell_officer", lambda *_: iter([told, held_back]))
    # A unit that failed is what an operator sees.
    assert host.main(["tell-officer"]) == host.CANNOT_RUN
    assert capsys.readouterr() == (f"{told.text}\n", f"{held_back.text}\n")


def test_the_relay_is_asked_at_deployment_and_nothing_is_sent(
    officer: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[tuple[str, sender.Certificate]] = []
    monkeypatch.setattr(sender, "check", lambda mail, shown: asked.append((mail.relay.host, shown)))
    monkeypatch.setattr(sender, "tell_officer", lambda *_: pytest.fail("a message was sent"))
    assert host.main(["tell-officer", "--check"]) == 0
    # The host's own certificate is there for a relay that asks for one, as on any other day.
    held = officer.parent
    shown = sender.Certificate(held / "host.crt", held / "host.key")
    assert asked == [("relais.example.org", shown)]

    def refuses(*_: object) -> None:
        raise sender.MailError("the mail relay answered 554")

    monkeypatch.setattr(sender, "check", refuses)
    assert host.main(["tell-officer", "--check"]) == host.CANNOT_RUN
    assert capsys.readouterr().err == "the mail relay answered 554\n"
    officer.write_text("{}", encoding="utf-8")
    assert host.main(["tell-officer", "--check"]) == host.CANNOT_RUN
    assert "should be" in capsys.readouterr().err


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
        ("keep-to-retention", lambda held: held.update(account="nobody-here"), "has no account"),
        ("keep-to-retention", lambda held: held.update(catalogue="/nowhere"), "/nowhere: cannot"),
        ("answer-rights", lambda held: held.pop("answers"), "should be: answers"),
        ("select-people", lambda held: held["databases"].pop("nominative"), "databases.nominative"),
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


def test_the_warehouses_host_applies_what_the_site_gives(
    local: Server,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """Says what its codes mean, once; and what is wrong with a file, in one line."""
    monkeypatch.setitem(DATABASES, "warehouse", DATABASES["warehouse"]._replace(name="meaning"))
    monkeypatch.setattr(host, "VOCABULARY", tmp_path)
    assert host.main(["prepare-database", "warehouse"]) == 0
    capsys.readouterr()
    assert host.main(["load-vocabulary"]) == host.CANNOT_RUN
    assert capsys.readouterr().err == (
        f"the vocabulary is not applied: No such file or directory: {tmp_path}/athena.zip\n"
    )
    write_archive(tmp_path / "athena.zip", athena())
    assert host.main(["load-vocabulary"]) == 0
    said = capsys.readouterr().out
    assert said.startswith(f"vocabulary {VERSION}: {len(CONCEPTS)} concepts\n")
    assert "it holds no CCAM: its codes mean nothing yet\n" in said
    assert host.main(["load-vocabulary"]) == 0
    assert capsys.readouterr().out == ""
    (tmp_path / "unmapped.csv").unlink()
    assert host.main(["list-unmapped"]) == 0
    # Nobody is in this warehouse: no code to speak of, and a list all the same.
    assert capsys.readouterr().out == ""
    assert (tmp_path / "unmapped.csv").read_text(encoding="utf-8").count("\n") == 1
    (tmp_path / "map.csv").write_text("a;b\n", encoding="utf-8")
    assert host.main(["load-vocabulary"]) == host.CANNOT_RUN
    assert capsys.readouterr().err.startswith("the site's file has other columns than")


def test_the_warehouses_host_says_how_complete_it_is(
    local: Server,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """The journal names the tables that have gaps; a failure leaves the report before."""
    monkeypatch.setitem(DATABASES, "warehouse", DATABASES["warehouse"]._replace(name="complete"))
    monkeypatch.setattr(host, "COMPLETENESS", tmp_path)
    assert host.main(["prepare-database", "warehouse"]) == 0
    capsys.readouterr()
    with local.connect("complete") as owner:
        owner.execute(
            """
            with given as (
                insert into core.deposit (source, name, extracted_at)
                values ('dossier-patient', 'depot', '2026-04-10') returning deposit_id
            ), people as (
                insert into core.person (pseudonym)
                select decode(md5(n::text), 'hex') from generate_series(1, 90) as n
                returning person_id
            ), stays as (
                insert into core.stay (pseudonym)
                select decode(md5(n::text), 'hex') from generate_series(1, 90) as n
                returning stay_id
            )
            insert into core.sejour
                (deposit_id, patient_id, sejour_id, finess, type_sejour, date_debut)
            select deposit_id, person_id, stay_id, '000000000', 'MCO',
                case when stay_id <= 45 then date '2026-01-05' else date '2026-03-05' end
            from given, people join stays on stay_id = person_id
            """
        )
    assert host.main(["report-completeness"]) == 0
    assert capsys.readouterr().out == "dossier-patient, MCO: sejour, low months: 1\n"
    report = (tmp_path / "completeness.md").read_text(encoding="utf-8")
    assert "| `MCO` | `sejour` | 90 |  | 45 | 01/2026 | 02/2026 |" in report
    with local.connect("complete") as owner:
        owner.execute("drop table core.acte")
    assert host.main(["report-completeness"]) == host.CANNOT_RUN
    assert capsys.readouterr().err == "the report is the one before: UndefinedTable (42P01)\n"
    assert (tmp_path / "completeness.md").read_text(encoding="utf-8") == report


def test_a_fault_of_the_warehouse_is_told_without_the_row_it_quotes(
    local: Server,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    monkeypatch.setitem(DATABASES, "warehouse", DATABASES["warehouse"]._replace(name="broken"))
    monkeypatch.setattr(host, "VOCABULARY", tmp_path)
    assert host.main(["prepare-database", "warehouse"]) == 0
    with local.connect("broken") as owner:
        owner.execute("alter table core.vocabulary add check (version = 'other')")
    write_archive(tmp_path / "athena.zip", athena())
    capsys.readouterr()
    assert host.main(["load-vocabulary"]) == host.CANNOT_RUN
    assert capsys.readouterr().err == "the vocabulary is not applied: CheckViolation (23514)\n"
    with local.connect("broken") as owner:
        owner.execute("drop table core.diagnostic")
    assert host.main(["list-unmapped"]) == host.CANNOT_RUN
    assert capsys.readouterr().err == "the list is the one before: UndefinedTable (42P01)\n"


def test_the_keys_are_renewed_by_what_each_host_runs(
    local: Server,
    settings: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """One host lends the right, the other renews; each says in one line why it cannot."""
    name = DATABASES["nominative"]._replace(name="renewed")
    monkeypatch.setitem(DATABASES, "nominative", name)
    assert host.main(["prepare-database", "nominative"]) == 0
    held, new = Keys.draw(), Keys.draw()

    def given(*keys: Keys) -> None:
        text = json.dumps([json.loads(one.written()) for one in keys])
        monkeypatch.setattr("sys.stdin", io.StringIO(text))

    def connector(*_: object) -> Callable[[str], psycopg.Connection]:
        return lambda _: local.connect("renewed", "eds_pseudonymisation")

    monkeypatch.setattr("eds.intake.service.connector", connector)
    with local.connect("renewed", "eds_pseudonymisation") as intake, intake.transaction():
        filed = Correspondence(intake, held)
        filed.begin()
        filed.professionals(["10000000001"])
    capsys.readouterr()
    given(new, held)
    assert host.main(["renew-keys", "--check"]) == 0
    assert capsys.readouterr().out == "1\n"
    given(new, held)
    assert host.main(["renew-keys"]) == host.CANNOT_RUN
    assert capsys.readouterr().err == (
        "the keys are the ones before: the database answered 42501 (InsufficientPrivilege)\n"
    )
    assert host.main(["lend-renewal"]) == 0
    given(new, held)
    assert host.main(["renew-keys"]) == 0
    assert "under new keys: 0 people, 0 stays, 1 professionals" in capsys.readouterr().out
    # A deployment takes back what a run that was stopped left lent.
    assert host.main(["prepare-database", "nominative"]) == 0
    assert capsys.readouterr().out == "eds_pseudonymisation no longer acts as eds_renewal\n"
    given(new, held)
    assert host.main(["renew-keys"]) == 0
    assert "nothing to do" in capsys.readouterr().out
    assert host.main(["lend-renewal"]) == host.main(["end-renewal"]) == 0
    with local.connect("renewed") as owner:
        assert (
            owner.execute(
                "select from pg_auth_members where member = 'eds_pseudonymisation'::regrole"
            ).fetchall()
            == []
        )
    given(held)
    assert host.main(["renew-keys", "--check"]) == host.CANNOT_RUN
    assert "none of these keys" in capsys.readouterr().err


@pytest.mark.parametrize("text", ["", "{", "[]", "{}", '["a"]', '[{"sealing": "00"}]', "[1]"])
def test_keys_that_cannot_be_read_are_refused_without_being_quoted(
    settings: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], text: str
) -> None:
    assert settings.exists()
    monkeypatch.setattr("sys.stdin", io.StringIO(text))
    assert host.main(["renew-keys"]) == host.CANNOT_RUN
    said = capsys.readouterr().err
    assert said in (
        "what was given is not a list of pairs of keys\n",
        "no keys were given\n",
    )
