"""From a source's folder to the warehouse, as the intake zone's host does it."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg
import pytest
from psycopg import Connection

from eds.intake.deposit import Report, Rule
from eds.intake.service import Connect, connector, load_taken
from eds.intake.settings import Server as At
from eds.intake.settings import Servers
from eds.intake.sources import load_catalogue
from eds.intake.transit import Said, take
from eds.nominative.keys import Keys
from tests.databases import Server, ask
from tests.intake.deposits import Deposit
from tests.intake.test_transit import GIB, SOURCE, Door

NOW = datetime(2027, 3, 1, 6, tzinfo=UTC)


class Host:
    """The intake zone's host, and the two databases it signs in to."""

    def __init__(self, root: Path, server: Server) -> None:
        self.door = Door(root / "host")
        self.deposit = Deposit(root / "source")
        self.keys = Keys.draw()
        self.names = {zone: server.make(zone) for zone in ("nominative", "warehouse")}
        self.server = server

    def connect(self, zone: str) -> Connection:
        account = {"nominative": "eds_pseudonymisation", "warehouse": "eds_loading"}[zone]
        return self.server.connect(self.names[zone], account)

    def send(self, change: Callable[[Deposit], object] = lambda _: None, name: str = "") -> str:
        """The source writes its deposit, under its name or another, and it is taken."""
        change(self.deposit)
        name = name or self.deposit.folder.name
        shutil.copytree(self.deposit.folder, self.door.incoming / name)
        list(take(self.door.places, GIB, datetime.now(UTC) + timedelta(minutes=2)))
        return name

    def load(self, connect: Connect | None = None, keys: Keys | None = None) -> list[Said]:
        self.deposit.check()  # writes the catalogue, as the test changed it
        dictionary = self.deposit.dictionary
        catalogue = load_catalogue(self.deposit.out / "sources.yaml", dictionary)
        return list(
            load_taken(
                self.door.places,
                dictionary,
                catalogue,
                connect or self.connect,
                keys or self.keys,
                lambda: NOW,
            )
        )

    def answer(self, name: str) -> Report:
        return Report.model_validate_json((self.door.reports / f"{name}.json").read_bytes())

    def people(self) -> int:
        with self.server.connect(self.names["warehouse"]) as warehouse:
            return int(ask(warehouse, "select count(*) from omop.person")[0][0])


@pytest.fixture
def host(server: Server, tmp_path: Path) -> Host:
    return Host(tmp_path, server)


def named(number: int) -> Callable[[Deposit], object]:
    """Another extraction, later that day."""

    def change(deposit: Deposit) -> None:
        deposit.manifest(
            lambda said: said.update(
                deposit=f"20261130-{number}", extracted_at=f"2026-11-30T22:{number:02}:00Z"
            )
        )

    return change


def test_a_deposit_is_removed_from_transit_as_soon_as_it_is_processed(host: Host) -> None:
    """Loaded or refused, nothing of it stays where deposits pass, and its source is answered."""
    loaded = host.send()
    (said,) = host.load()
    assert said.text.startswith(f"`{loaded}` of `{SOURCE}`: loaded, ")
    assert host.people() == len(host.deposit.rows("patient"))
    assert host.answer(loaded).loaded_at == NOW
    refused = host.send(lambda one: (one.folder / "courrier.txt").write_bytes(b"1"))
    (said,) = host.load()
    assert said == Said(f"`{refused}` of `{SOURCE}`: refused (undeclared-file)")
    assert host.answer(refused).refusals[0].rule is Rule.UNDECLARED_FILE
    assert host.answer(refused).loaded_at is None
    places = host.door.places
    for folder in (host.door.incoming, places.taken, places.copying):
        assert list(folder.iterdir()) == []


def test_whoever_opposes_leaves_the_warehouse_and_their_source_is_told_how_many(
    host: Host,
) -> None:
    host.send()
    host.load()
    everyone = host.people()
    who = host.deposit.rows("patient")[0]["patient_id"]
    said_on = {"sens": "opposition", "canal": "guichet", "date_parole": "2026-11-30"}

    def oppose(deposit: Deposit) -> None:
        named(2)(deposit)
        deposit.write("opposition", [{"patient_id": who, **said_on}])

    name = host.send(oppose, "20261130-2")
    [said] = host.load()
    assert said.text.endswith(f"about {everyone - 1} people, 1 set aside who oppose it")
    assert host.people() == everyone - 1
    answer = host.answer(name)
    assert answer.loaded_at is not None
    assert answer.opposed == 1
    written = (host.door.reports / f"{name}.md").read_text(encoding="utf-8")
    assert "Patients écartés : 1, opposés à figurer dans l'entrepôt" in written
    assert who not in written


def test_whoever_opposes_leaves_the_warehouse_even_when_the_deposit_is_refused(
    host: Host,
) -> None:
    """An older deposit loads nothing, and what it says of an opposition is no less true."""
    host.send(named(5), "20261130-5")
    host.load()
    everyone = host.people()
    who = host.deposit.rows("patient")[0]["patient_id"]
    said_on = {"sens": "opposition", "canal": "guichet", "date_parole": "2026-11-30"}

    def oppose(deposit: Deposit) -> None:
        named(2)(deposit)
        deposit.write("opposition", [{"patient_id": who, **said_on}])

    name = host.send(oppose, "20261130-2")
    host.load()
    assert [refusal.rule for refusal in host.answer(name).refusals] == [Rule.LATER_ONE_LOADED]
    assert host.people() == everyone - 1


def test_a_source_speaks_for_itself_and_under_the_name_it_gave(host: Host) -> None:
    other = host.send(lambda one: one.manifest(lambda said: said.update(source="laboratoire")))
    host.load()
    assert [refusal.rule for refusal in host.answer(other).refusals] == [Rule.OTHER_SOURCE]
    renamed = host.send(
        lambda one: one.manifest(lambda said: said.update(source=SOURCE)), name="20261130-7"
    )
    host.load()
    assert [refusal.rule for refusal in host.answer(renamed).refusals] == [Rule.OTHER_NAME]
    assert host.people() == 0


def test_a_source_the_site_no_longer_declares_loads_nothing(host: Host) -> None:
    name = host.send()
    host.deposit.source["id"] = "autre-source"
    host.load()
    assert [refusal.rule for refusal in host.answer(name).refusals] == [Rule.UNDECLARED_SOURCE]
    assert host.people() == 0


def test_deposits_are_loaded_in_their_order_and_an_old_one_is_refused(host: Host) -> None:
    for number in (10, 9):
        host.send(named(number), name=f"20261130-{number}")
    said = host.load()
    assert [line.text.split("`")[1] for line in said] == ["20261130-9", "20261130-10"]
    assert all("loaded" in line.text for line in said)
    late = host.send(named(8), name="20261130-8")
    host.load()
    assert [refusal.rule for refusal in host.answer(late).refusals] == [Rule.LATER_ONE_LOADED]
    again = host.send(
        lambda one: one.manifest(
            lambda said: said.update(deposit="20261130-9", extracted_at="2026-11-30T23:30:00Z")
        ),
        name="20261130-9",
    )
    host.load()
    assert [refusal.rule for refusal in host.answer(again).refusals] == [Rule.NAME_ALREADY_LOADED]


def test_a_database_that_fails_keeps_the_deposit_for_the_next_run(host: Host) -> None:
    """Nothing is refused for the platform's own fault, and nothing overtakes what waits."""
    asked = []

    def closed(zone: str) -> Connection:
        asked.append(zone)
        # It answers when it is first asked who left it, and not when all is ready to be loaded.
        if asked.count("warehouse") == 2:
            raise psycopg.OperationalError("connection refused\nmore of it")
        return host.connect(zone)

    for number in (1, 2):
        host.send(named(number), name=f"20261130-{number}")
    (said,) = host.load(connect=closed)
    assert said.failed
    assert said.text == (
        f"`20261130-1` of `{SOURCE}`: not loaded, will be tried again: connection refused"
    )
    assert asked == ["warehouse", "nominative", "warehouse"]
    assert list(host.door.reports.iterdir()) == []
    assert [line.failed for line in host.load()] == [False, False]
    assert host.door.taken == []


def test_a_source_that_cannot_be_answered_holds_up_itself_alone(host: Host) -> None:
    """Its deposit stays until it can be told; loaded again, it says what it said."""
    name = host.send()
    host.door.reports.chmod(0o500)
    (said,) = host.load()
    assert said == Said(
        f"`{name}` of `{SOURCE}`: not answered, will be tried again: Permission denied", True
    )
    assert host.door.taken == [f"{SOURCE}.{name}"]
    people = host.people()
    host.door.reports.chmod(0o700)
    assert [line.failed for line in host.load()] == [False]
    assert host.answer(name).loaded_at == NOW
    assert (host.people(), host.door.taken) == (people, [])


def test_what_a_database_refuses_is_told_without_its_words(host: Host) -> None:
    """A server that refuses a row quotes it: the journal gets its code alone."""
    host.send()
    with host.server.connect(host.names["warehouse"]) as owner:
        owner.execute("alter table core.patient add check (patient_id is null)")
    (said,) = host.load()
    assert said.failed
    assert said.text.endswith("the database answered 23514 (CheckViolation)")


def test_other_keys_load_nothing(host: Host) -> None:
    host.send(named(1), name="20261130-1")
    host.load()
    host.send(named(2), name="20261130-2")
    (said,) = host.load(keys=Keys.draw())
    assert said.failed
    assert "not those the table of correspondence was sealed with" in said.text
    assert host.door.taken == [f"{SOURCE}.20261130-2"]


def test_it_signs_in_with_the_hosts_certificate_and_checks_the_servers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[dict[str, object]] = []
    monkeypatch.setattr(psycopg, "connect", lambda **given: asked.append(given))
    servers = Servers(
        nominative=At(host="192.0.2.12", port=5432), warehouse=At(host="192.0.2.13", port=5433)
    )
    connect = connector(servers, tmp_path)
    connect("nominative")
    connect("warehouse")
    assert [(one["host"], one["port"], one["dbname"], one["user"]) for one in asked] == [
        ("192.0.2.12", 5432, "nominative", "eds_pseudonymisation"),
        ("192.0.2.13", 5433, "warehouse", "eds_loading"),
    ]
    for one in asked:
        assert one["sslmode"] == "verify-full"
        assert one["sslrootcert"] == str(tmp_path / "root_ca.crt")
        assert one["sslkey"] == str(tmp_path / "host.key")
        assert "password" not in one
        assert one["connect_timeout"]
