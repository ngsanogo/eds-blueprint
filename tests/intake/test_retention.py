"""What was kept long enough is destroyed in both zones, and does not come back."""

from __future__ import annotations

import threading
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import pytest
from psycopg import Connection, errors
from psycopg.sql import SQL, Identifier

from eds.backup.save import LONGEST_DAYS
from eds.intake import service
from eds.intake.dictionary import PATIENT, STAY, WHO, platform_dictionary
from eds.intake.service import keep_to_retention, renew_keys
from eds.intake.sources import Catalogue, load_catalogue, years_before
from eds.intake.transit import BusyError, Said, alone
from eds.intake.values import Kind
from eds.nominative.correspondence import (
    REMEMBERED_DAYS,
    Forgotten,
    Pseudonym,
    forgotten,
    leave,
)
from eds.nominative.keys import Keys
from eds.nominative.renewal import lend
from eds.nominative.requests import Named, Purpose, decide, named
from eds.nominative.requests import ask as ask_for
from eds.warehouse.retention import Purged, Withdrawn, gone, purge
from tests.databases import Server, ask
from tests.intake.deposits import CHECKED, Deposit
from tests.intake.test_service import Host
from tests.intake.test_transit import SOURCE
from tests.intake.zones import Zones
from tests.nominative.asking import ASKS, DECIDES

COLLECTED = {table.id: table.collected for table in platform_dictionary().reaching}
TODAY = CHECKED.date()
# A day, or a moment, before anything the made-up deposit holds.
OLD = "2007-03-01T10:00"
LONG = {
    table.id: 10 if table.by_id[table.collected].kind is Kind.DATE else 16
    for table in platform_dictionary().reaching
}
# Numbers the databases give, different from one to the next.
GIVEN = ("row_id", "deposit_id", "patient_id", "sejour_id", "prescripteur_rpps")


def collected(deposit: Deposit, *tables: str) -> list[date]:
    """Every day something of the deposit, or of these tables of it, was collected on."""
    days = {
        date.fromisoformat(row[COLLECTED[table]][:10])
        for table in tables or COLLECTED
        for row in deposit.rows(table)
    }
    return sorted(days)


def in_years(day: date, years: int = 20) -> date:
    """The first day on which what was collected that day is kept no longer."""
    later = day.replace(year=day.year + years) + timedelta(days=1)
    assert years_before(later, years) > day
    return later


def purged(
    zones: Zones,
    today: date,
    until: date | None = None,
    source: str = "dossier-patient",
    withdrawn: Sequence[Withdrawn] = (),
) -> Purged:
    return purge(
        zones.loader,
        years_before(today, 20),
        today,
        {source: until},
        withdrawn,
        lambda left: leave(zones.intake, left),
    )


def said(zones: Zones) -> dict[str, Counter[str]]:
    """What each table of `core` a source fills says, whatever the numbers it was given."""
    core = zones.holds("core")
    return {
        table: Counter(
            str(sorted((name, value) for name, value in row.items() if name not in GIVEN))
            for row in core[table]
        )
        for table in COLLECTED
    }


def counted(zones: Zones) -> dict[str, int]:
    """How many rows each table of `omop` has about people and their care.

    The hospital's wards and the places of a list are no one's: they stay.
    """
    nobody = {"care_site", "location"}
    return {name: len(rows) for name, rows in zones.holds("omop").items() if name not in nobody}


def pseudonyms(zones: Zones) -> dict[str, tuple[set[Any], set[Any]]]:
    """Whom each zone knows: the nominative one, then the warehouse."""
    core = zones.holds("core")
    return {
        table: (
            {
                row[0]
                for row in zones.nominative.execute(
                    SQL("select pseudonym::text from {}").format(
                        Identifier("correspondence", table)
                    )
                )
            },
            {row["pseudonym"] for row in core[table]},
        )
        for table in ("person", "stay", "professional")
    }


@pytest.mark.parametrize("table", COLLECTED)
def test_what_was_collected_too_long_ago_is_destroyed(
    deposit: Deposit, zones: Zones, server: Server, table: str
) -> None:
    """With what refers to it, and nothing else: what the check would leave out that day.

    The oldest row of the deposit is one of this table, the others years later.
    """
    deposit.change(table, lambda rows: rows[0].update({COLLECTED[table]: OLD[: LONG[table]]}))
    zones.load(deposit)
    before = said(zones)
    last = date(2027, 3, 1)
    assert purged(zones, last).rows == {}
    assert said(zones) == before

    today = last + timedelta(days=1)
    done = purged(zones, today)
    other = Zones(server)
    other.load(deposit, datetime.combine(today, time(6), UTC))
    left = said(zones)
    assert left == said(other)
    assert counted(zones) == counted(other)
    other.close()
    assert done.kept_from == date(2007, 3, 2)
    assert done.rows == {
        name: lost.total() for name in COLLECTED if (lost := before[name] - left[name])
    }
    assert done.rows[table] == 1
    # Done again the same night, there is nothing left to destroy.
    assert purged(zones, today).rows == {}


@pytest.mark.parametrize("share", [0.1, 0.5, 0.9])
def test_as_the_years_go_by_the_warehouse_holds_what_the_check_would_let_in(
    deposit: Deposit, zones: Zones, server: Server, share: float
) -> None:
    zones.load(deposit)
    days = collected(deposit)
    today = in_years(days[int(share * (len(days) - 1))])
    assert purged(zones, today).rows
    other = Zones(server)
    other.load(deposit, datetime.combine(today, time(6), UTC))
    assert said(zones) == said(other)
    assert counted(zones) == counted(other)
    other.close()


def test_each_source_is_judged_apart(deposit: Deposit, zones: Zones, tmp_path: Path) -> None:
    """No one has checked for long who one of them speaks of: all it says of them goes.

    What names no stay too.
    """
    other = Deposit(tmp_path / "other")
    other.source.update(id="laboratoire")
    other.manifest(lambda held: held.update(source="laboratoire"))
    zones.load(other)
    expected = said(zones)
    deposit.change(PATIENT, lambda rows: [row.update(date_recueil="2007-03-01") for row in rows])
    for table in ("biologie", "mesure", "prescription", "administration"):
        deposit.change(table, lambda rows: [row.update(sejour_id="") for row in rows])
    zones.load(deposit)
    done = purged(zones, date(2027, 3, 2))
    assert done.rows == {table: len(deposit.rows(table)) for table in COLLECTED}
    assert (done.people, done.stays) == (0, 0)
    assert said(zones) == expected


@pytest.mark.parametrize("share", [0.5, 0.9, 1.0])
def test_nothing_past_its_retention_is_left_in_either_zone(
    deposit: Deposit, zones: Zones, share: float
) -> None:
    zones.load(deposit)
    days = collected(deposit)
    today = in_years(days[int(share * (len(days) - 1))])
    done = purged(zones, today)
    core = zones.holds("core")
    for table, column in COLLECTED.items():
        for row in core[table]:
            assert date.fromisoformat(row[column][:10]) >= done.kept_from, table
    for table, (nominative, warehouse) in pseudonyms(zones).items():
        assert nominative == warehouse, table
    if share == 1.0:
        assert not any(core[table] for table in (*COLLECTED, "person", "stay", "professional"))
        assert not ask(zones.nominative, "select from correspondence.person")


def test_who_has_nothing_left_is_forgotten_with_their_identity(
    deposit: Deposit, zones: Zones
) -> None:
    """One patient is past their retention; the others, verified since, are not."""
    old, *others = [row[WHO] for row in deposit.rows(PATIENT)]
    deposit.change(PATIENT, lambda rows: rows[0].update(date_recueil="2007-03-01"))
    zones.load(deposit)
    pseudonym = zones.known(old)
    assert pseudonym is not None
    done = purged(zones, date(2027, 3, 2))
    assert done.people == 1
    assert done.stays == sum(row[WHO] == old for row in deposit.rows(STAY)) > 0
    assert zones.known(old) is None
    assert zones.number(pseudonym) is None
    assert all(zones.known(other) is not None for other in others)
    assert pseudonym in gone(zones.loader)


def test_a_prescriber_goes_with_the_last_prescription_that_names_them(
    deposit: Deposit, zones: Zones
) -> None:
    zones.load(deposit)
    named = {row["prescripteur_rpps"] for row in deposit.rows("prescription")} - {""}
    assert len(zones.holds("core")["professional"]) == len(named) > 0
    # A correction of the source may leave a prescriber nothing was prescribed by.
    deposit.change("prescription", lambda rows: [row.update(prescripteur_rpps="") for row in rows])
    zones.load(deposit)
    assert purged(zones, TODAY).professionals == len(named)
    for table, (nominative, warehouse) in pseudonyms(zones).items():
        assert nominative == warehouse, table
    assert zones.holds("omop")["provider"] == zones.holds("core")["professional"] == []


def research(deposit: Deposit, until: date) -> Deposit:
    """The same patients, in a past research of the same hospital."""
    deposit.source.update(
        id="cohorte", nature="research", protocol="Protocole 0001", kept_until=until.isoformat()
    )
    deposit.manifest(lambda held: held.update(source="cohorte"))
    return deposit


def test_the_data_of_a_research_goes_when_its_time_is_up(
    deposit: Deposit, zones: Zones, tmp_path: Path
) -> None:
    """Whatever its age, and not what the care record says of the same people."""
    until = date(2027, 6, 30)
    zones.load(deposit)
    before = said(zones)
    cohort = research(Deposit(tmp_path / "cohort"), until)
    zones.load(cohort)
    assert purged(zones, until, until, "cohorte").rows == {}
    done = purged(zones, until + timedelta(days=1), until, "cohorte")
    assert done.rows == {table: len(cohort.rows(table)) for table in COLLECTED}
    assert (done.people, done.stays) == (0, 0)
    assert said(zones) == before


def test_a_research_taken_off_the_catalogue_is_not_kept_for_ever(
    deposit: Deposit, zones: Zones
) -> None:
    until = date(2027, 6, 30)
    zones.load(research(deposit, until))
    assert purged(zones, until + timedelta(days=1)).people == len(deposit.rows(PATIENT))
    assert ask(zones.warehouse, "select from core.patient") == []


def test_a_research_may_be_prolonged(deposit: Deposit, zones: Zones) -> None:
    until = date(2027, 6, 30)
    zones.load(research(deposit, until))
    later = until + timedelta(days=100)
    assert purged(zones, until + timedelta(days=1), later, "cohorte").rows == {}
    assert purged(zones, later + timedelta(days=1), later, "cohorte").rows != {}


def test_nothing_is_destroyed_when_the_other_zone_cannot_be_told(
    deposit: Deposit, zones: Zones
) -> None:
    zones.load(deposit)
    before = {name: zones.holds(name) for name in ("core", "omop")}

    def fails(_: Sequence[Pseudonym]) -> None:
        raise errors.AdminShutdown("the server is stopping")

    later = in_years(collected(deposit)[-1])
    with pytest.raises(errors.AdminShutdown):
        purge(zones.loader, years_before(later, 20), later, {}, (), fails)
    assert {name: zones.holds(name) for name in ("core", "omop")} == before


DECISION, DECIDED_ON = "Comité du 1er décembre 2026, point 4", date(2026, 12, 1)


def test_a_category_the_site_withdraws_is_destroyed_and_the_report_says_why(
    deposit: Deposit, zones: Zones, tmp_path: Path
) -> None:
    """What one source gave of it, whatever its age, and no row of another table or source."""
    other = Deposit(tmp_path / "other")
    other.source.update(id="laboratoire")
    other.manifest(lambda held: held.update(source="laboratoire"))
    zones.load(deposit)
    zones.load(other)
    before = said(zones)
    gives = {name: len(deposit.rows(name)) for name in ("mesure", "administration")}
    decided = Withdrawn("dossier-patient", tuple(gives), DECISION, DECIDED_ON)
    absent = Withdrawn("cohorte", ("mesure",), DECISION, DECIDED_ON)
    done = purged(zones, TODAY, withdrawn=[absent, decided])
    assert done.rows == gives
    assert done.withdrawn == (decided._replace(rows=gives),)
    left = said(zones)
    for table, rows in before.items():
        assert left[table].total() == rows.total() - gives.get(table, 0), table
    assert (done.people, done.stays) == (0, 0)
    (measured,) = {row["deposit_id"] for row in zones.holds("core")["mesure"]}
    assert ask(zones.warehouse, "select source from core.deposit where deposit_id = %s", measured)[
        0
    ] == ("laboratoire",)
    # The report names the decision, and no one.
    [report] = ask(zones.warehouse, "select removed, withdrawn from core.purge")
    assert report == (
        gives,
        [
            {
                "source": "dossier-patient",
                "decision": DECISION,
                "decided_on": "2026-12-01",
                "removed": gives,
            }
        ],
    )
    # The decision stays in the catalogue: the next night finds nothing more.
    assert purged(zones, TODAY, withdrawn=[absent, decided]).withdrawn == ()


def test_each_table_can_be_withdrawn_by_itself(deposit: Deposit, zones: Zones) -> None:
    zones.load(deposit)
    for table in COLLECTED:
        if table not in (PATIENT, STAY):
            alone = Withdrawn("dossier-patient", (table,), DECISION, DECIDED_ON)
            done = purged(zones, TODAY, withdrawn=[alone])
            assert done.rows == {table: len(deposit.rows(table))}


def test_the_stays_a_site_withdraws_leave_the_patients(deposit: Deposit, zones: Zones) -> None:
    """With what was done during them, for the catalogue takes no less."""
    zones.load(deposit)
    (people,) = ask(zones.warehouse, "select count(*) from core.person")
    (stays,) = ask(zones.warehouse, "select count(*) from core.stay")
    everything = tuple(table for table in COLLECTED if table != PATIENT)
    done = purged(
        zones,
        TODAY,
        withdrawn=[Withdrawn("dossier-patient", everything, DECISION, DECIDED_ON)],
    )
    assert done.rows == {table: len(deposit.rows(table)) for table in everything}
    assert (done.people, done.stays) == (0, stays[0])
    assert ask(zones.warehouse, "select count(*) from omop.person") == [people]
    assert ask(zones.warehouse, "select count(*) from omop.visit_occurrence") == [(0,)]


def test_a_decision_is_given_the_rows_it_took_and_no_other(deposit: Deposit, zones: Zones) -> None:
    """What went the same night because it was too old is not in its report."""
    zones.load(deposit)
    decided = Withdrawn("dossier-patient", ("mesure",), DECISION, DECIDED_ON)
    done = purged(zones, in_years(collected(deposit, STAY)[0]), withdrawn=[decided])
    assert done.rows.keys() > {"mesure"}
    assert done.withdrawn == (decided._replace(rows={"mesure": len(deposit.rows("mesure"))}),)


def test_each_run_is_written_down_for_good(deposit: Deposit, zones: Zones) -> None:
    """The report of what was destroyed: numbers alone, which the service cannot change."""
    zones.load(deposit)
    today = in_years(collected(deposit)[-1])
    done = purged(zones, today)
    purged(zones, today)
    held = ask(
        zones.warehouse,
        "select kept_from, removed, people, stays, professionals from core.purge order by purge_id",
    )
    assert held[0] == (done.kept_from, done.rows, done.people, done.stays, done.professionals)
    assert held[1] == (done.kept_from, {}, 0, 0, 0)
    for change in ("update core.purge set people = 0", "delete from core.purge"):
        with pytest.raises(errors.InsufficientPrivilege):
            zones.loader.execute(change.encode())


def test_the_service_deletes_nobody_but_by_what_the_server_writes_down(
    deposit: Deposit, zones: Zones
) -> None:
    zones.load(deposit)
    for table in ("person", "stay", "professional", "forgotten"):
        with pytest.raises(errors.InsufficientPrivilege):
            zones.intake.execute(SQL("delete from {}").format(Identifier("correspondence", table)))
    with pytest.raises(errors.InsufficientPrivilege):
        zones.team.execute("select correspondence.leave('{}')")


def test_a_stay_that_goes_alone_is_remembered_in_both_zones(deposit: Deposit, zones: Zones) -> None:
    """Its patient stays: they came again since."""
    zones.load(deposit)
    days = collected(deposit, STAY)
    done = purged(zones, in_years(days[0]))
    assert (done.people, done.stays) == (0, 1)
    (stay,) = forgotten(zones.intake).stays
    assert forgotten(zones.intake) == Forgotten(people=(), stays=(stay,))
    assert stay in gone(zones.loader)


def test_the_server_writes_down_how_many_were_forgotten(deposit: Deposit, zones: Zones) -> None:
    """In its log, which goes to the trace collector: here, what it would say is asked for."""
    zones.load(deposit)
    heard: list[str] = []
    zones.nominative.execute("set client_min_messages = log")
    pseudonym = ask(zones.nominative, "select encode(pseudonym, 'hex') from correspondence.person")
    zones.nominative.add_notice_handler(lambda said: heard.append(str(said.message_primary)))
    assert leave(zones.nominative, [Pseudonym(pseudonym[0][0])]) == 1
    assert leave(zones.nominative, [Pseudonym(pseudonym[0][0])]) == 0
    assert heard == ["left the warehouse, told by postgres: people 1, stays 0, professionals 0"]


# What a backup brings back.


def test_who_left_is_remembered_longer_than_any_backup_is_kept() -> None:
    assert LONGEST_DAYS + 30 < REMEMBERED_DAYS


def brought_back(zones: Zones, rows: list[tuple[Any, ...]]) -> None:
    """Puts people back in the table of correspondence, as a backup would."""
    zones.nominative.execute("delete from correspondence.forgotten")
    with zones.nominative.cursor() as cursor:
        cursor.executemany(
            "insert into correspondence.person values (%s, %s, %s, %s, %s, %s, %s)", rows
        )


def test_a_table_of_correspondence_brought_back_forgets_again(
    deposit: Deposit, zones: Zones
) -> None:
    zones.load(deposit)
    held = ask(zones.nominative, "select * from correspondence.person")
    later = in_years(collected(deposit)[-1])
    purged(zones, later)
    remembered = forgotten(zones.intake)
    # With whom the stays went: the warehouse takes out a person's stays with them.
    assert len(remembered.people) == len(held)
    brought_back(zones, held)
    purged(zones, later)
    assert ask(zones.nominative, "select from correspondence.person") == []


def test_a_warehouse_brought_back_is_told_at_night_who_left(
    deposit: Deposit, tmp_path: Path, server: Server
) -> None:
    """Without waiting for a deposit."""
    host = Host(tmp_path, server)
    host.send()
    host.load()
    everyone = host.people()
    with host.connect("nominative") as intake:
        who = ask(
            host.server.connect(host.names["nominative"]),
            "select encode(pseudonym, 'hex') from correspondence.person limit 1",
        )
        assert leave(intake, [Pseudonym(who[0][0])]) == 1
    [line] = night(host)
    assert not line.failed
    assert host.people() == everyone - 1


# As the host does it.


def catalogue_of(host: Host) -> Catalogue:
    host.deposit.check()
    return load_catalogue(host.deposit.out / "sources.yaml", host.deposit.dictionary)


def night(host: Host, today: date = TODAY) -> list[Said]:
    places, dictionary = host.door.places, host.deposit.dictionary
    return list(keep_to_retention(places, dictionary, catalogue_of(host), host.connect, today))


@pytest.fixture
def host(server: Server, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Host:
    # A lock never given back fails a test, and does not hold it for hours.
    monkeypatch.setattr(service, "LONGEST_WAIT", timedelta(seconds=10))
    return Host(tmp_path, server)


def test_who_comes_back_to_the_hospital_gets_another_pseudonym(host: Host) -> None:
    """Even when the table of correspondence, brought back, still had the first one."""
    host.send()
    host.load()
    nominative = host.server.connect(host.names["nominative"])
    held = ask(nominative, "select * from correspondence.person")
    stays = ask(nominative, "select * from correspondence.stay")
    night(host, in_years(collected(host.deposit)[-1]))
    assert host.people() == 0
    nominative.execute("delete from correspondence.forgotten")
    with nominative.cursor() as cursor:
        cursor.executemany(
            "insert into correspondence.person values (%s, %s, %s, %s, %s, %s, %s)", held
        )
        cursor.executemany("insert into correspondence.stay values (%s, %s, %s, %s, %s)", stays)
    # They are known again, and the source speaks of them again.
    host.send()
    [line] = host.load()
    assert not line.failed
    assert host.people() == len(held)
    now = ask(nominative, "select pseudonym from correspondence.person")
    assert not {row[0] for row in now} & {row[0] for row in held}
    night(host)
    assert host.people() == len(held)


def test_the_night_says_what_it_destroyed_in_numbers(host: Host) -> None:
    host.send()
    host.load()
    [line] = night(host)
    assert line == Said(
        "kept from 2006-12-01: no row destroyed; nothing is left of 0 people, 0 stays, "
        "0 professionals"
    )
    [line] = night(host, in_years(collected(host.deposit)[-1]))
    assert f"{len(host.deposit.rows(PATIENT))} of patient, " in line.text
    assert f"nothing is left of {len(host.deposit.rows(PATIENT))} people" in line.text


def test_the_night_forgets_whom_closed_requests_named(host: Host) -> None:
    """One refused, one accepted and open for a week: the second still says whom it is about."""
    host.send()
    host.load()
    with host.server.connect(host.names["nominative"], "eds_reidentification") as team:
        people = [Named("hopital-exemple", f"IPP-{n}") for n in range(3)]
        for accepted in (False, True):
            request = ask_for(
                team, host.keys, ASKS, Purpose.EXERCISE_OF_RIGHTS, "D-1", people=people
            )
            decide(team, DECIDES, request, accepted=accepted)
        closed, _ = night(host)
        assert closed == Said("requests that are closed named 3 people: forgotten")
        assert [len(named(team, host.keys, number)) for number in (1, 2)] == [0, 3]
    [line] = night(host)
    assert not line.failed


def test_a_site_may_keep_its_data_for_less_than_twenty_years(host: Host) -> None:
    """The check and the night follow the same catalogue."""
    name = host.send()
    host.load()
    days = collected(host.deposit)
    host.deposit.catalogue["retention_years"] = 2
    today = in_years(days[len(days) // 2], 2)
    [line] = night(host, today)
    assert line.text.startswith(f"kept from {years_before(today, 2)}: ")
    assert "of sejour" in line.text
    assert host.answer(name).retention_years == 20
    checked = host.deposit.check(datetime.combine(today, time(6), UTC)).report
    assert checked.retention_years == 2
    assert sum(count.past_retention for count in checked.tables) > 0


def test_a_source_the_site_withdraws_leaves_nothing(host: Host) -> None:
    """Nor the people no other source speaks of; the journal says how much, and since when."""
    host.send()
    host.load()
    everyone = host.people()
    host.deposit.source["id"] = "autre"
    host.deposit.catalogue["withdrawn"] = [
        {"source": SOURCE, "decision": DECISION, "decided_on": DECIDED_ON}
    ]
    why, total = night(host)
    assert why.text.startswith(f"`{SOURCE}`, withdrawn on 2026-12-01: ")
    assert f"{everyone} of patient" in why.text
    assert f"nothing is left of {everyone} people" in total.text
    assert host.people() == 0


def test_a_database_that_fails_is_said_and_destroys_nothing(host: Host) -> None:
    host.send()
    host.load()

    def closed(zone: str) -> Connection:
        connection = host.connect(zone)
        if zone == "nominative":
            connection.execute("set statement_timeout = '1ms'")
        return connection

    later = in_years(collected(host.deposit)[-1])
    places, catalogue = host.door.places, catalogue_of(host)
    people = host.people()
    with host.server.connect(host.names["nominative"]) as owner, owner.transaction():
        owner.execute("lock table correspondence.person in access exclusive mode")
        [line] = keep_to_retention(places, host.deposit.dictionary, catalogue, closed, later)
    assert line.failed
    assert line.text.startswith("nothing is destroyed tonight: the database answered 57014")
    assert host.people() == people


def test_the_keys_are_renewed_between_two_deposits(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whoever loads, or works at night, is waited for; then the new keys alone load."""
    host.send()
    host.load()
    with host.server.connect(host.names["nominative"]) as owner:
        lend(owner)
    new = Keys.draw()
    monkeypatch.setattr("eds.intake.service.LONGEST_WAIT", timedelta(0))
    with alone(host.door.places), pytest.raises(BusyError):
        renew_keys(host.door.places, host.connect, [new, host.keys])
    said = renew_keys(host.door.places, host.connect, [new, host.keys])
    assert f"{host.people()} people" in said.text
    everyone = host.people()
    host.send()
    [line] = host.load()
    assert line.failed
    assert "not those the table of correspondence was sealed with" in line.text
    [line] = host.load(keys=new)
    assert not line.failed
    assert host.people() == everyone


def test_deposits_wait_while_the_night_is_at_work(host: Host) -> None:
    name = host.send()
    with alone(host.door.places):
        [line] = host.load()
    assert line == Said(
        "deposits wait for the next run: another run is at work on what was deposited"
    )
    assert host.door.taken == [f"dossier-patient.{name}"]
    assert [line.failed for line in host.load()] == [False]


def test_the_night_waits_for_a_deposit_being_loaded(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("eds.intake.transit.ASKED_EVERY_SECONDS", 0.01)
    loading, loaded = threading.Event(), threading.Event()

    def load() -> None:
        with alone(host.door.places):
            loading.set()
            loaded.wait(10)

    at_work = threading.Thread(target=load)
    at_work.start()
    assert loading.wait(10)
    monkeypatch.setattr(service, "LONGEST_WAIT", timedelta(0))
    [line] = night(host)
    assert line.failed
    assert line.text == (
        "nothing is destroyed tonight: another run is at work on what was deposited"
    )
    monkeypatch.setattr(service, "LONGEST_WAIT", timedelta(seconds=10))
    threading.Timer(0.2, loaded.set).start()
    [line] = night(host)
    assert not line.failed
    at_work.join()
