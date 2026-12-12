"""What leaves the intake zone for the warehouse, and what stays behind."""

from __future__ import annotations

import csv
import re
import secrets
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from typing import Any

import pytest
from psycopg import Connection

from eds.intake import pseudonymise as module
from eds.intake.deposit import RefusedDepositError, read_manifest
from eds.intake.dictionary import OPPOSITION, PATIENT, STAY, Reaches
from eds.intake.example import SOURCE
from eds.intake.pseudonymise import (
    Kept,
    PseudonymisedDeposit,
    UnknownIdentifierError,
    pseudonymise,
)
from eds.intake.values import Kind
from eds.nominative.correspondence import Pseudonym, Tally
from eds.nominative.keys import Keys
from eds.nominative.requests import Purpose
from tests.databases import Server
from tests.intake.deposits import Deposit, Rows
from tests.nominative.asking import look_up

PSEUDONYM = re.compile(r"[0-9a-f]{32}")
NUMBERING = "hopital-exemple"


@pytest.fixture
def keys() -> Keys:
    return Keys.draw()


@pytest.fixture
def intake(server: Server) -> Iterator[Connection]:
    with server.connect(server.make("nominative"), "eds_pseudonymisation") as connection:
        yield connection


def rows_of(given: PseudonymisedDeposit, table: str) -> list[dict[str, Kept]]:
    names = [column.id for column in given.dictionary.by_id[table].reaching]
    return [dict(zip(names, row, strict=True)) for row in given.rows(table)]


def everything(given: PseudonymisedDeposit) -> set[str]:
    """Every value that leaves for the warehouse, as it would be written."""
    return {str(value) for table in given.tables for row in given.rows(table.id) for value in row}


def test_nothing_that_names_someone_is_left(
    deposit: Deposit, intake: Connection, keys: Keys
) -> None:
    naming = set()
    for table in deposit.dictionary.tables:
        columns = [
            column.id
            for column in table.fields
            if column.reaches in (Reaches.NEVER, Reaches.PSEUDONYM, Reaches.YEAR)
        ]
        naming |= {row[column] for row in deposit.rows(table.id) for column in columns} - {""}
    # The example gives every one of these fields, or looking for them would prove nothing.
    people = deposit.rows(PATIENT)
    assert {"nom", "prenom", "date_naissance", "ins", "patient_id"} <= set(people[0])
    assert {row["ins"] for row in people} - {""} <= naming
    assert len(naming) > 5 * len(people)

    given = pseudonymise(deposit.check(), intake, keys)
    left = everything(given)
    assert len(left) > 100
    assert naming & left == set()
    # Nor is any of them inside a value.
    whole = "\n".join(left)
    assert [value for value in naming if len(value) > 4 and value in whole] == []


def test_every_row_kept_leaves_with_pseudonyms_that_still_link_it(
    deposit: Deposit, intake: Connection, keys: Keys
) -> None:
    given = pseudonymise(deposit.check(), intake, keys)
    assert [table.id for table in given.tables] == [t.id for t in deposit.dictionary.reaching]
    assert (given.source, given.deposit) == (SOURCE, deposit.folder.name)
    assert given.extracted_at == read_manifest(deposit.folder).extracted_at
    people = {row["patient_id"] for row in rows_of(given, PATIENT)}
    stays = {row["sejour_id"]: row["patient_id"] for row in rows_of(given, STAY)}
    assert len(people) == len(deposit.rows(PATIENT))
    assert len(stays) == len(deposit.rows(STAY))
    assert set(stays.values()) == people
    for table in given.tables:
        rows = rows_of(given, table.id)
        assert len(rows) == len(deposit.rows(table.id)) > 0
        for column in table.reaching:
            if column.reaches is Reaches.PSEUDONYM:
                held = {row[column.id] for row in rows} - {None}
                assert all(PSEUDONYM.fullmatch(str(value)) for value in held), column.id
                if column.kind is Kind.IDENTIFIER:
                    known = people if PATIENT in (column.refers, table.id) else set(stays)
                    known = people if column.refers == PATIENT else known
                    assert held <= known, column.id
        if {"patient_id", "sejour_id"} <= set(rows[0]):
            for row in rows:
                assert row["sejour_id"] is None or stays[row["sejour_id"]] == row["patient_id"]


def test_what_is_not_identifying_leaves_as_it_came(
    deposit: Deposit, intake: Connection, keys: Keys
) -> None:
    given = pseudonymise(deposit.check(), intake, keys)
    came = deposit.rows(PATIENT)
    for before, after in zip(came, rows_of(given, PATIENT), strict=True):
        assert set(after) == set(before) - {"nom", "prenom", "ins"}
        assert after["sexe"] == before["sexe"]
        assert after["date_naissance"] == int(before["date_naissance"][:4])
        assert after["code_geographique"] == (before["code_geographique"] or None)
        died = date.fromisoformat(before["date_deces"]) if before["date_deces"] else None
        assert after["date_deces"] == died
    checked = deposit.check()
    results = [row["valeur"] for row in checked.rows("biologie")]
    assert [row["valeur"] for row in rows_of(given, "biologie")] == results


def test_the_nominative_zone_keeps_who_they_are(
    deposit: Deposit, server: Server, keys: Keys
) -> None:
    name = server.make("nominative")
    with server.connect(name, "eds_pseudonymisation") as intake:
        given = pseudonymise(deposit.check(), intake, keys)
    came = {row["patient_id"]: row for row in deposit.rows(PATIENT)}
    pseudonyms = [Pseudonym(str(row["patient_id"])) for row in rows_of(given, PATIENT)]
    with server.connect(name, "eds_reidentification") as team:
        people = look_up(team, keys, Purpose.HEALTH_RISK, pseudonyms=pseudonyms)
    assert len(people) == len(came)
    for person in people:
        before = came[person.identifier]
        assert person.numbering == NUMBERING
        assert person.identity == {
            name: before[name] or None
            for name in ("nom", "prenom", "date_naissance", "sexe", "ins")
        }


def test_a_deposit_filed_again_changes_nothing(
    deposit: Deposit, intake: Connection, keys: Keys
) -> None:
    first = pseudonymise(deposit.check(), intake, keys)
    people, stays = len(deposit.rows(PATIENT)), len(deposit.rows(STAY))
    professionals = len({row["prescripteur_rpps"] for row in deposit.rows("prescription")})
    words = len(deposit.rows(OPPOSITION))
    assert first.tally == Tally(
        new_people=people, new_stays=stays, new_professionals=professionals, new_words=words
    )
    again = pseudonymise(deposit.check(), intake, keys)
    assert again.tally == Tally(
        known_people=people, known_stays=stays, known_professionals=professionals
    )
    for table in first.tables:
        assert list(again.rows(table.id)) == list(first.rows(table.id))


def test_a_professional_is_one_pseudonym_everywhere(
    deposit: Deposit, intake: Connection, keys: Keys
) -> None:
    given = pseudonymise(deposit.check(), intake, keys)
    by_number: dict[str, set[Kept]] = {}
    for before, after in zip(
        deposit.rows("prescription"), rows_of(given, "prescription"), strict=True
    ):
        by_number.setdefault(before["prescripteur_rpps"], set()).add(after["prescripteur_rpps"])
    assert len(by_number) > 1
    assert all(len(held) == 1 for held in by_number.values())
    assert len(set.union(*by_number.values())) == len(by_number)
    # A prescription whose prescriber is not given has none after either.
    deposit.change("prescription", lambda rows: rows[0].update(prescripteur_rpps=""))
    given = pseudonymise(deposit.check(), intake, keys)
    assert rows_of(given, "prescription")[0]["prescripteur_rpps"] is None


def test_a_source_already_pseudonymised_gets_new_pseudonyms(
    deposit: Deposit, intake: Connection, keys: Keys
) -> None:
    # A past research, whose patients already bear a pseudonym like ours.
    theirs = {row["patient_id"]: secrets.token_hex(16) for row in deposit.rows(PATIENT)}
    deposit.source.update(
        nature="research", protocol="Protocole 0001", kept_until="2030-06-30", numbering="cohorte"
    )

    def rename(rows: Rows) -> None:
        for row in rows:
            row["patient_id"] = theirs[row["patient_id"]]

    for table in deposit.dictionary.reaching:
        if "patient_id" in table.by_id:
            deposit.change(table.id, rename)
    given = pseudonymise(deposit.check(), intake, keys)
    assert len(rows_of(given, PATIENT)) == len(theirs)
    assert everything(given) & set(theirs.values()) == set()


def test_sources_of_one_numbering_speak_of_the_same_people(
    deposit: Deposit, intake: Connection, keys: Keys
) -> None:
    def people() -> set[Kept]:
        given = pseudonymise(deposit.check(), intake, keys)
        return {row["patient_id"] for row in rows_of(given, PATIENT)}

    def from_source(source: str, numbering: str) -> set[Kept]:
        deposit.source.update(id=source, numbering=numbering)
        deposit.manifest(lambda said: said.update(source=source))
        return people()

    records = from_source("dossier", "hopital")
    assert from_source("laboratoire", "hopital") == records
    assert from_source("clinique", "clinique") & records == set()


def test_a_refused_deposit_files_nobody(deposit: Deposit, intake: Connection, keys: Keys) -> None:
    deposit.manifest(lambda said: said.update(source="inconnue"))
    with pytest.raises(RefusedDepositError):
        pseudonymise(deposit.check(), intake, keys)
    deposit.manifest(lambda said: said.update(source=SOURCE))
    deposit.change(STAY, lambda rows: rows[0].update(date_debut="hier"))
    with pytest.raises(RefusedDepositError):
        pseudonymise(deposit.check(), intake, keys)
    held = intake.execute("select count(pseudonym) from correspondence.person").fetchone()
    assert held == (0,)


def test_a_deposit_refused_before_its_tables_are_read_gives_nothing(
    deposit: Deposit, intake: Connection, keys: Keys
) -> None:
    deposit.source.update(nature="research", protocol="Protocole 0001", kept_until="2026-11-30")
    checked = deposit.check()
    # Its source and its date are known, and no table was counted: nothing else would stop it.
    assert checked.source is not None
    assert checked.report.extracted_at is not None
    assert checked.report.tables == ()
    with pytest.raises(RefusedDepositError):
        pseudonymise(checked, intake, keys)


def test_a_failure_files_nobody_at_all(
    deposit: Deposit, intake: Connection, keys: Keys, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fails(*_: Any) -> None:
        raise RuntimeError("the program stops here")

    monkeypatch.setattr(module, "_professionals", fails)
    with pytest.raises(RuntimeError):
        pseudonymise(deposit.check(), intake, keys)
    held = intake.execute("select count(pseudonym) from correspondence.person").fetchone()
    assert held == (0,)


def test_rows_set_aside_by_the_check_are_neither_filed_nor_given(
    deposit: Deposit, intake: Connection, keys: Keys
) -> None:
    deposit.source["tolerated_percent"] = 5
    with deposit.file("mesure").open(encoding="utf-8", newline="") as file:
        came = len(list(csv.DictReader(file)))
    deposit.change("mesure", lambda rows: rows[0].update(valeur="beaucoup"))
    given = pseudonymise(deposit.check(), intake, keys)
    assert len(rows_of(given, "mesure")) == came - 1


def test_an_identifier_without_a_pseudonym_goes_nowhere_and_is_not_quoted(
    deposit: Deposit, intake: Connection, keys: Keys, monkeypatch: pytest.MonkeyPatch
) -> None:
    given = pseudonymise(deposit.check(), intake, keys)
    unknown = replace(given, _pseudonyms={PATIENT: {}, STAY: {}, module.PROFESSIONAL: {}})
    for table in given.tables:
        with pytest.raises(UnknownIdentifierError) as refused:
            next(unknown.rows(table.id))
        assert "IPP" not in str(refused.value)
        assert "IEP" not in str(refused.value)
        assert refused.value.__context__ is None
    # Nor is a stay filed whose patient was not.
    monkeypatch.setattr(module, "_people", lambda *_: {})
    with pytest.raises(UnknownIdentifierError, match=r"`sejour\.patient_id`"):
        pseudonymise(deposit.check(), intake, keys)


def test_batches_join_up(
    deposit: Deposit, intake: Connection, keys: Keys, monkeypatch: pytest.MonkeyPatch
) -> None:
    whole = pseudonymise(deposit.check(), intake, keys)
    monkeypatch.setattr(module, "BATCH", 2)
    parts = pseudonymise(deposit.check(), intake, keys)
    for table in whole.tables:
        assert list(parts.rows(table.id)) == list(whole.rows(table.id))


def test_what_is_shown_of_a_pseudonymised_deposit_names_nobody(
    deposit: Deposit, intake: Connection, keys: Keys
) -> None:
    shown = repr(pseudonymise(deposit.check(), intake, keys))
    for row in deposit.rows(PATIENT):
        assert row["patient_id"] not in shown
        assert row["nom"] not in shown
