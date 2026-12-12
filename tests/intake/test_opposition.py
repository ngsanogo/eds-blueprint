"""Whoever opposes being in the warehouse is not there, and does not come back."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from psycopg import errors
from psycopg.sql import SQL, Identifier

from eds.intake.dictionary import (
    CHANNEL,
    NO_LONGER,
    OPPOSES,
    OPPOSITION,
    PATIENT,
    SAID_ON,
    SAYS,
    STAY,
    WHO,
    platform_dictionary,
)
from eds.intake.pseudonymise import PseudonymisedDeposit, pseudonymise
from eds.nominative.correspondence import Purpose, consult, forgotten
from eds.nominative.keys import Keys
from eds.warehouse.loading import Loaded, forget, load
from tests.databases import Server, ask
from tests.intake.deposits import CHECKED, EXTRACTED, Deposit, Rows
from tests.warehouse.vocabulary import write_vocabulary

CHANNELS = sorted(platform_dictionary().values["canal-opposition"])
TODAY = EXTRACTED.date().isoformat()


def word(who: str, says: str = OPPOSES, on: str = TODAY, channel: str = "courrier") -> Rows:
    return [{WHO: who, SAYS: says, CHANNEL: channel, SAID_ON: on}]


class Zones:
    """The two databases, and what the service of the intake zone does with them."""

    def __init__(self, server: Server) -> None:
        self.keys = Keys.draw()
        names = {zone: server.make(zone) for zone in ("nominative", "warehouse")}
        self.intake = server.connect(names["nominative"], "eds_pseudonymisation")
        self.team = server.connect(names["nominative"], "eds_reidentification")
        self.nominative = server.connect(names["nominative"])
        self.loader = server.connect(names["warehouse"], "eds_loading")
        self.warehouse = server.connect(names["warehouse"])
        write_vocabulary(self.warehouse)

    def close(self) -> None:
        for one in (self.intake, self.team, self.nominative, self.loader, self.warehouse):
            one.close()

    def take_out(self, deposit: Deposit) -> PseudonymisedDeposit:
        return pseudonymise(deposit.check(CHECKED), self.intake, self.keys)

    def load(self, deposit: Deposit) -> Loaded:
        given = self.take_out(deposit)
        forget(forgotten(self.intake), self.loader)
        return load(given, self.loader)

    def known(self, who: str) -> str | None:
        """The pseudonym of a patient of the hospital, if they have one."""
        found = consult(
            self.team,
            self.keys,
            Purpose.EXERCISE_OF_RIGHTS,
            "D-1",
            identifiers=[("hopital-exemple", who)],
        )
        return found[0].pseudonym if found else None

    def holds(self, schema: str) -> dict[str, list[dict[str, Any]]]:
        """Every row of a schema of the warehouse, by table."""
        tables = ask(
            self.warehouse, "select tablename from pg_tables where schemaname = %s", schema
        )
        return {
            str(table): [
                row[0]
                for row in self.warehouse.execute(
                    SQL("select to_jsonb(held) from {} as held").format(Identifier(schema, table))
                ).fetchall()
            ]
            for (table,) in tables
        }

    def number(self, pseudonym: str) -> int | None:
        found = ask(
            self.warehouse,
            "select person_id from core.person where pseudonym = decode(%s, 'hex')",
            pseudonym,
        )
        return int(found[0][0]) if found else None


@pytest.fixture
def zones(server: Server) -> Iterator[Zones]:
    made = Zones(server)
    yield made
    made.close()


def rows_about(zones: Zones, person: int) -> dict[str, int]:
    """How many rows of each table name this person."""
    return {
        f"{schema}.{table}": sum(
            person in (row.get("person_id"), row.get("patient_id")) for row in rows
        )
        for schema in ("core", "omop")
        for table, rows in zones.holds(schema).items()
    }


@pytest.mark.parametrize("channel", CHANNELS)
def test_an_opposition_is_taken_by_any_channel_and_keeps_its_date(
    deposit: Deposit, zones: Zones, channel: str
) -> None:
    """From a patient no source has spoken of yet: they may oppose as soon as they are told."""
    deposit.write(OPPOSITION, word("IPP7654321", on="2026-11-02", channel=channel))
    zones.take_out(deposit)
    held = ask(
        zones.nominative,
        "select opposes, channel, said_on::text, source from correspondence.opposition",
    )
    assert held == [(True, channel, "2026-11-02", "dossier-patient")]
    # Said again in the next deposit, it is one word.
    zones.take_out(deposit)
    assert len(ask(zones.nominative, "select from correspondence.opposition")) == 1


def test_the_register_names_nobody(deposit: Deposit, zones: Zones) -> None:
    deposit.write(OPPOSITION, word("IPP7654321"))
    zones.take_out(deposit)
    held = str(ask(zones.nominative, "select to_jsonb(o)::text from correspondence.opposition o"))
    assert "7654321" not in held
    assert b"IPP7654321".hex() not in held


def test_someone_who_opposes_is_set_aside_at_every_load(deposit: Deposit, zones: Zones) -> None:
    """With each row about them or a stay of theirs; the others are loaded as they came."""
    opposed, *others = [row[WHO] for row in deposit.rows(PATIENT)]
    theirs = {row["sejour_id"] for row in deposit.rows(STAY) if row[WHO] == opposed}
    deposit.write(OPPOSITION, word(opposed))
    given = zones.take_out(deposit)
    assert (given.tally.opposed_people, given.tally.new_people) == (1, len(others))
    loaded = load(given, zones.loader)
    assert loaded.people == len(others)
    for table in deposit.dictionary.reaching:
        kept = [
            row
            for row in deposit.rows(table.id)
            if row.get(WHO) != opposed and row.get("sejour_id") not in theirs
        ]
        assert loaded.rows[table.id] == len(kept) < len(deposit.rows(table.id)), table.id
    # Neither their identity nor a pseudonym of theirs was filed.
    assert zones.known(opposed) is None
    assert all(zones.known(other) is not None for other in others)


def test_an_opposition_takes_out_of_the_warehouse_what_was_loaded(
    deposit: Deposit, zones: Zones
) -> None:
    zones.load(deposit)
    opposed = deposit.rows(PATIENT)[0][WHO]
    pseudonym = zones.known(opposed)
    assert pseudonym is not None
    person = zones.number(pseudonym)
    assert person is not None
    before = {name: zones.holds(name) for name in ("core", "omop")}
    about = rows_about(zones, person)
    assert about["core.biologie"] > 0
    assert about["omop.person"] == 1
    stays = {row["sejour_id"] for row in before["core"]["sejour"] if row["patient_id"] == person}

    deposit.write(OPPOSITION, word(opposed))
    zones.take_out(deposit)
    assert forget(forgotten(zones.intake), zones.loader) == 1

    assert set(rows_about(zones, person).values()) == {0}
    after = {name: zones.holds(name) for name in ("core", "omop")}
    assert not stays & {row["stay_id"] for row in after["core"]["stay"]}
    # Of everyone else, nothing is missing.
    for schema, tables in before.items():
        for table, rows in tables.items():
            gone = about[f"{schema}.{table}"] if table != "stay" else len(stays)
            assert len(after[schema][table]) == len(rows) - gone, f"{schema}.{table}"
    assert zones.known(opposed) is None
    # Told again, as it is at every load, the warehouse has nothing left to forget.
    assert forget(forgotten(zones.intake), zones.loader) == 0


def test_a_load_replayed_brings_nobody_back(deposit: Deposit, zones: Zones, tmp_path: Path) -> None:
    """The very deposit that spoke of them, as it was before they opposed."""
    before = Deposit(tmp_path / "before")
    everyone = zones.load(before).people
    opposed = before.rows(PATIENT)[0][WHO]
    deposit.write(OPPOSITION, word(opposed))
    zones.load(deposit)
    before.write(OPPOSITION, [])
    assert zones.load(before).people == everyone - 1
    assert zones.known(opposed) is None
    assert len(zones.holds("omop")["person"]) == everyone - 1


def test_the_last_word_counts_whatever_the_order_it_comes_in(
    deposit: Deposit, zones: Zones
) -> None:
    who = deposit.rows(PATIENT)[0][WHO]
    everyone = len(deposit.rows(PATIENT))

    def people(*words: Rows) -> int:
        deposit.write(OPPOSITION, [row for said in words for row in said])
        return zones.load(deposit).people

    assert people(word(who, on="2026-10-01")) == everyone - 1
    # An older word changes nothing, and the same day the opposition counts.
    assert people(word(who, NO_LONGER, on="2026-09-01")) == everyone - 1
    assert people(word(who, NO_LONGER, on="2026-10-01")) == everyone - 1
    assert people(word(who, NO_LONGER, on="2026-10-02")) == everyone
    # What was forgotten stays so: they are someone new.
    assert zones.known(who) not in {None, *forgotten(zones.intake).people}
    assert people(word(who, on="2026-10-03")) == everyone - 1


def test_a_word_said_to_one_source_holds_for_all_of_one_numbering(
    deposit: Deposit, zones: Zones
) -> None:
    who = deposit.rows(PATIENT)[0][WHO]
    deposit.source["id"] = "bureau-des-droits"
    deposit.manifest(lambda said: said.update(source="bureau-des-droits"))
    deposit.write(OPPOSITION, word(who))
    zones.take_out(deposit)
    deposit.write(OPPOSITION, [])
    deposit.source["id"] = "dossier-patient"
    deposit.manifest(lambda said: said.update(source="dossier-patient"))
    assert zones.take_out(deposit).tally.opposed_people == 1
    # The same number elsewhere is someone else's.
    deposit.source["numbering"] = "autre-hopital"
    assert zones.take_out(deposit).tally.opposed_people == 0


def test_a_stay_that_turns_out_to_be_theirs_leaves_whoever_had_it(
    deposit: Deposit, zones: Zones
) -> None:
    """The hospital had it under another patient's name, who stays in the warehouse."""
    zones.load(deposit)
    stay = deposit.rows("diagnostic")[0]["sejour_id"]
    was = next(row[WHO] for row in deposit.rows(STAY) if row["sejour_id"] == stay)
    now = next(row[WHO] for row in deposit.rows(PATIENT) if row[WHO] != was)
    held = zones.known(was)
    assert held is not None
    person = zones.number(held)
    assert person is not None
    before = rows_about(zones, person)

    def give(rows: Rows) -> None:
        for row in rows:
            if row["sejour_id"] == stay:
                row[WHO] = now

    for table in deposit.dictionary.reaching:
        if {WHO, "sejour_id"} <= set(table.by_id):
            deposit.change(table.id, give)
    deposit.write(OPPOSITION, word(now))
    given = zones.take_out(deposit)
    assert (given.tally.forgotten_people, given.tally.forgotten_stays) == (1, 1)
    # Even if nothing more is loaded: that deposit may be refused.
    forget(forgotten(zones.intake), zones.loader)
    after = rows_about(zones, person)
    assert after["core.sejour"] == before["core.sejour"] - 1
    assert after["omop.visit_occurrence"] == before["omop.visit_occurrence"] - 1
    assert after["core.diagnostic"] < before["core.diagnostic"]
    assert after["omop.person"] == 1


def test_a_warehouse_brought_back_from_before_forgets_again(
    deposit: Deposit, zones: Zones, server: Server
) -> None:
    zones.load(deposit)
    opposed = deposit.rows(PATIENT)[0][WHO]
    deposit.write(OPPOSITION, word(opposed))
    given = zones.take_out(deposit)
    # The warehouse still is as the backup has it: nothing has told it yet.
    everyone = len(zones.holds("omop")["person"])
    assert given.tally.forgotten_people == 1
    # The run after: the register had already done its part.
    given = zones.take_out(deposit)
    assert given.tally.forgotten_people == 0
    forget(forgotten(zones.intake), zones.loader)
    assert len(zones.holds("omop")["person"]) == everyone - 1


def test_who_pseudonymises_forgets_nobody_who_does_not_oppose(
    deposit: Deposit, zones: Zones
) -> None:
    zones.load(deposit)
    everyone = len(deposit.rows(PATIENT))
    stays = len(deposit.rows(STAY))
    mark = zones.keys.mark
    row = deposit.rows(STAY)[0]
    zones.intake.execute("select correspondence.forget_opposed()")
    zones.intake.execute(
        "select correspondence.forget_stays_of_opposed(array[%s::bytea], array[%s::bytea])",
        [
            mark("stay", "hopital-exemple", row["sejour_id"]),
            mark("person", "hopital-exemple", row[WHO]),
        ],
    )
    counts = ask(
        zones.nominative,
        "select (select count(*) from correspondence.person), "
        "(select count(*) from correspondence.stay), "
        "(select count(*) from correspondence.forgotten)",
    )
    assert counts == [(everyone, stays, 0)]


@pytest.mark.parametrize(
    "statement",
    [
        "select identifier from correspondence.opposition",
        "delete from correspondence.opposition",
        "update correspondence.opposition set opposes = false",
        "insert into correspondence.forgotten (pseudonym, was) values ('', 'person')",
        "delete from correspondence.forgotten",
    ],
)
def test_what_was_said_and_forgotten_is_not_taken_back(zones: Zones, statement: str) -> None:
    for connection in (zones.intake, zones.team):
        with pytest.raises(errors.InsufficientPrivilege):
            connection.execute(statement.encode())
