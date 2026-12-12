"""The table of correspondence, on the server it is written for."""

from __future__ import annotations

import secrets
from datetime import date
from typing import Any

import pytest
from psycopg import Connection, errors
from psycopg.sql import SQL, Identifier

from eds.nominative import correspondence
from eds.nominative.correspondence import (
    PSEUDONYM_BYTES,
    Correspondence,
    Newcomer,
    Person,
    Pseudonym,
    Purpose,
    Tally,
    consult,
)
from eds.nominative.keys import Keys, KeysError
from tests.nominative.conftest import Open

WRITES, READS = "eds_pseudonymisation", "eds_reidentification"
HOSPITAL = "hospital"
TABLES = ("sealed_with", "person", "stay", "professional", "consultation")


def someone(identifier: str = "IPP0000001", on: str = "2026-01-10", **identity: str) -> Newcomer:
    said = {"nom": "Exemple", "prenom": "Camille", "ins": None} | identity
    return Newcomer(identifier, said, date.fromisoformat(on))


def file(connection: Connection, keys: Keys, *people: Newcomer, numbering: str = HOSPITAL) -> Any:
    """Files people as one deposit would; gives their pseudonyms and what changed."""
    filed = Correspondence(connection, keys)
    with connection.transaction():
        filed.begin()
        given = filed.people(numbering, people)
    return given, filed.tally


def test_someone_keeps_the_pseudonym_they_were_first_given(nominative: Open, keys: Keys) -> None:
    intake = nominative(WRITES)
    first, tally = file(intake, keys, someone("IPP0000001"), someone("IPP0000002"))
    assert len(set(first.values())) == 2
    assert tally == Tally(new_people=2)
    again, tally = file(intake, keys, someone("IPP0000002"), someone("IPP0000003"))
    assert again["IPP0000002"] == first["IPP0000002"]
    assert again["IPP0000003"] not in first.values()
    assert tally == Tally(new_people=1, known_people=1)


def test_a_number_of_another_numbering_is_someone_else(nominative: Open, keys: Keys) -> None:
    intake = nominative(WRITES)
    here, _ = file(intake, keys, someone())
    there, tally = file(intake, keys, someone(), numbering="other-hospital")
    assert here["IPP0000001"] != there["IPP0000001"]
    assert tally.new_people == 1


def test_a_pseudonym_is_drawn_and_not_computed(
    nominative: Open, keys: Keys, monkeypatch: pytest.MonkeyPatch
) -> None:
    drawn: list[bytes] = []
    real = secrets.token_bytes

    def draw(size: int | None = None) -> bytes:
        drawn.append(real(size))
        return drawn[-1]

    # `secrets` reads the operating system's cryptographic generator.
    monkeypatch.setattr(secrets, "token_bytes", draw)
    given, _ = file(nominative(WRITES), keys, someone())
    assert bytes.fromhex(given["IPP0000001"]) in drawn
    assert len(bytes.fromhex(given["IPP0000001"])) == PSEUDONYM_BYTES
    assert PSEUDONYM_BYTES * 8 >= 128


def test_two_warehouses_give_the_same_person_different_pseudonyms(server: Any, keys: Keys) -> None:
    given = []
    for _ in range(2):
        with server.connect(server.make(correspondence.PACKAGE), WRITES) as intake:
            # With the same keys on purpose: nothing of them goes into a pseudonym either.
            given.append(file(intake, keys, someone())[0]["IPP0000001"])
    assert given[0] != given[1]


def test_an_identity_follows_the_source_and_never_goes_back(nominative: Open, keys: Keys) -> None:
    intake, team = nominative(WRITES), nominative(READS)

    def known() -> str | None:
        (person,) = consult(
            team, keys, Purpose.EXERCISE_OF_RIGHTS, "D-1", identifiers=[(HOSPITAL, "IPP0000001")]
        )
        return person.identity["nom"]

    file(intake, keys, someone(nom="Avant", on="2026-01-10"))
    _, tally = file(intake, keys, someone(nom="Apres", on="2026-02-10"))
    assert tally.changed_identities == 1
    assert known() == "Apres"
    # An older deposit, replayed.
    _, tally = file(intake, keys, someone(nom="Avant", on="2026-01-10"))
    assert tally.changed_identities == 0
    assert known() == "Apres"
    # What did not change is not written again.
    written = "select xmin::text from correspondence.person"
    owner = nominative(None)
    before = owner.execute(written).fetchone()
    _, tally = file(intake, keys, someone(nom="Apres", on="2026-03-10"))
    assert tally == Tally(known_people=1)
    assert owner.execute(written).fetchone() == before


def test_a_stay_keeps_its_pseudonym_when_it_changes_hands(nominative: Open, keys: Keys) -> None:
    intake, owner = nominative(WRITES), nominative(None)
    people, _ = file(intake, keys, someone("IPP0000001"), someone("IPP0000002"))

    def stay_of(person: str) -> tuple[Pseudonym, Tally]:
        filed = Correspondence(intake, keys)
        with intake.transaction():
            filed.begin()
            return filed.stays(HOSPITAL, [("IEP1", people[person])])["IEP1"], filed.tally

    first, tally = stay_of("IPP0000001")
    assert tally == Tally(new_stays=1)
    assert stay_of("IPP0000001") == (first, Tally(known_stays=1))
    assert stay_of("IPP0000002") == (first, Tally(known_stays=1, moved_stays=1))
    held = owner.execute("select encode(person, 'hex') from correspondence.stay").fetchall()
    assert held == [(people["IPP0000002"],)]
    # Who is forgotten takes their stays along.
    owner.execute("delete from correspondence.person")
    assert owner.execute("select count(*) from correspondence.stay").fetchone() == (0,)


def test_the_table_leads_from_a_person_to_their_pseudonym_and_back(
    nominative: Open, keys: Keys
) -> None:
    given, _ = file(
        nominative(WRITES), keys, someone("IPP0000001", nom="Zoé d'Exemple"), someone("IPP0000002")
    )
    team = nominative(READS)
    expected = Person(
        given["IPP0000001"],
        HOSPITAL,
        "IPP0000001",
        {"nom": "Zoé d'Exemple", "prenom": "Camille", "ins": None},
    )
    by_number = consult(
        team, keys, Purpose.EXERCISE_OF_RIGHTS, "D-1", identifiers=[(HOSPITAL, "IPP0000001")]
    )
    assert by_number == (expected,)
    by_pseudonym = consult(
        team, keys, Purpose.MEDICAL_EMERGENCY, "D-2", pseudonyms=[given["IPP0000001"]]
    )
    assert by_pseudonym == (expected,)
    unknown = consult(
        team, keys, Purpose.HEALTH_RISK, "D-3", identifiers=[("other-hospital", "IPP0000001")]
    )
    assert unknown == ()


def test_identities_and_identifiers_are_sealed_in_the_table(nominative: Open, keys: Keys) -> None:
    intake, owner = nominative(WRITES), nominative(None)
    people, _ = file(intake, keys, someone("IPP7654321", nom="Introuvable", ins="199019900000183"))
    filed = Correspondence(intake, keys)
    with intake.transaction():
        filed.begin()
        filed.stays(HOSPITAL, [("IEP7654321", people["IPP7654321"])])
        filed.professionals(["10000000009"])

    def holding(looked_for: str) -> list[str]:
        """The tables that hold a text: in the clear, or as the bytes of it."""
        found = []
        for table in TABLES:
            rows = owner.execute(
                SQL("select row_to_json(held)::text from correspondence.{} as held").format(
                    Identifier(table)
                )
            ).fetchall()
            text = "\n".join(row[0] for row in rows)
            if looked_for in text or looked_for.encode().hex() in text:
                found.append(table)
        return found

    # The search finds what is there in the clear, or it would prove nothing.
    assert holding(HOSPITAL) == ["person", "stay"]
    assert holding(people["IPP7654321"]) == ["person", "stay"]
    for secret in (
        "IPP7654321",
        "IEP7654321",
        "10000000009",
        "Introuvable",
        "Camille",
        "199019900000183",
        keys.sealing.hex(),
        keys.finding.hex(),
    ):
        assert holding(secret) == [], secret
    # With the key, and only with it, the same rows tell who it is.
    stays = owner.execute("select mark, identifier from correspondence.stay").fetchall()
    assert [keys.unseal(sealed, "identifier", mark) for mark, sealed in stays] == ["IEP7654321"]


def test_other_keys_are_refused_before_anything_is_filed(nominative: Open, keys: Keys) -> None:
    intake = nominative(WRITES)
    file(intake, keys, someone())
    half = Keys(Keys.draw().sealing, keys.finding)
    for other, reason in ((Keys.draw(), "are not those"), (half, "altered, or moved")):
        with pytest.raises(KeysError, match=reason):
            file(intake, other, someone())
        with pytest.raises(KeysError, match=reason):
            consult(nominative(READS), other, Purpose.HEALTH_RISK, "D-1")
    _, tally = file(intake, keys, someone())
    assert tally == Tally(known_people=1)


def test_no_identity_is_read_without_a_purpose_of_the_referentiel(
    nominative: Open, keys: Keys
) -> None:
    given, _ = file(nominative(WRITES), keys, someone("IPP0000001"), someone("IPP0000002"))
    team, owner = nominative(READS), nominative(None)
    asked = "select * from correspondence.consult(%s, %s, %s::bytea[], '{}'::bytea[])"
    everyone = [bytes.fromhex(pseudonym) for pseudonym in given.values()]
    for purpose, request in (
        ("curiosity", "D-1"),
        ("", "D-1"),
        (None, "D-1"),
        ("health-risk", ""),
        ("health-risk", None),
        ("health-risk", "no request,\nreally"),
    ):
        with pytest.raises(errors.IntegrityError):
            team.execute(asked, [purpose, request, everyone])
    register = "select purpose, request, people, asked_by from correspondence.consultation"
    assert owner.execute(register).fetchall() == []
    # Each purpose the code knows is one the database takes, and is written down.
    for number, purpose in enumerate(Purpose):
        assert len(consult(team, keys, purpose, f"D-{number}", pseudonyms=given.values())) == 2
    assert owner.execute(f"{register} order by number").fetchall() == [
        (purpose.value, f"D-{number}", 2, READS) for number, purpose in enumerate(Purpose)
    ]


def test_each_account_can_do_its_part_and_no_more(nominative: Open, keys: Keys) -> None:
    given, _ = file(nominative(WRITES), keys, someone())
    consult(nominative(READS), keys, Purpose.HEALTH_RISK, "D-1", pseudonyms=given.values())
    intake, team = nominative(WRITES), nominative(READS)
    refused: list[tuple[Connection, str]] = [
        # Who files identities does not read them back, nor who asked for them.
        (intake, "select identity from correspondence.person"),
        (intake, "select identifier from correspondence.person"),
        (intake, "select identifier from correspondence.stay"),
        (intake, "select identifier from correspondence.professional"),
        (intake, "select * from correspondence.consultation"),
        (intake, "select * from correspondence.consult('health-risk', 'D-1', '{}', '{}')"),
        (intake, "update correspondence.person set pseudonym = pseudonym"),
        (intake, "delete from correspondence.person"),
        (intake, "delete from correspondence.sealed_with"),
        # Who re-identifies goes through the register, and neither changes it nor the table.
        (team, "select * from correspondence.person"),
        (team, "select pseudonym from correspondence.stay"),
        (team, "select * from correspondence.consultation"),
        (team, "delete from correspondence.consultation"),
        (team, "insert into correspondence.sealed_with (mark, sealed) values ('', '')"),
        (team, "update correspondence.person set verified_on = now()"),
        # Neither makes anything of its own there.
        (intake, "create table correspondence.copy (held text)"),
        (team, "create table correspondence.copy (held text)"),
    ]
    for connection, statement in refused:
        with pytest.raises(errors.InsufficientPrivilege):
            connection.execute(statement.encode())


def test_a_table_nobody_was_filed_in_knows_nobody(nominative: Open, keys: Keys) -> None:
    team, owner = nominative(READS), nominative(None)
    assert consult(team, keys, Purpose.HEALTH_RISK, "D-1", pseudonyms=[Pseudonym("0" * 32)]) == ()
    # Asked all the same, and so written down.
    assert owner.execute("select people from correspondence.consultation").fetchall() == [(0,)]


def test_deposits_are_filed_one_at_a_time(nominative: Open, keys: Keys) -> None:
    first, second = nominative(WRITES), nominative(WRITES)
    file(first, keys, someone("IPP0000009"))  # so that the keys are written down already
    second.execute("set lock_timeout = '100ms'")
    with first.transaction():
        Correspondence(first, keys).begin()
        with pytest.raises(errors.LockNotAvailable):
            file(second, keys, someone())
    assert file(second, keys, someone())[1] == Tally(new_people=1)


def test_a_consultation_undone_by_its_caller_is_still_in_the_servers_log(
    nominative: Open, keys: Keys
) -> None:
    given, _ = file(nominative(WRITES), keys, someone())
    team, owner = nominative(READS), nominative(None)
    logged: list[tuple[str | None, str | None]] = []
    # What the server logs, as it logs it: it shows this session a copy.
    team.execute("set client_min_messages = log")
    team.add_notice_handler(lambda said: logged.append((said.severity, said.message_primary)))
    with team.transaction(force_rollback=True):
        consult(team, keys, Purpose.HEALTH_RISK, "D-9", pseudonyms=given.values())
    assert logged == [
        ("LOG", f"identities consulted by {READS}: purpose health-risk, request D-9, people 1")
    ]
    assert owner.execute("select count(*) from correspondence.consultation").fetchone() == (0,)
