"""The keys of the table of correspondence are renewed, and nobody is lost."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Any

import pytest
from psycopg import Connection, errors

from eds.nominative import renewal
from eds.nominative.correspondence import Correspondence, Newcomer, Tally, Word
from eds.nominative.keys import Keys, KeysError
from eds.nominative.renewal import Renewed, lend, renew, sealed_with, take_back
from eds.nominative.requests import Named, Purpose, Reason, RequestError, consult, named
from eds.nominative.requests import ask as ask_for
from tests.databases import ask, waits
from tests.nominative.asking import ASKS, look_up
from tests.nominative.conftest import Open

WRITES, READS = "eds_pseudonymisation", "eds_reidentification"
HOSPITAL = "hospital"
PEOPLE = [
    Newcomer(f"IPP{n}", {"nom": f"Exemple {n}", "prenom": "Camille"}, date(2026, 1, n))
    for n in range(1, 8)
]
OPPOSED = Word("IPP-ELSEWHERE", True, "courrier", date(2026, 1, 1))
# What the table keeps under its keys, and what tells each row apart.
SEALED = {
    "person": ("pseudonym", "mark, identifier, identity, identity_mark"),
    "stay": ("pseudonym", "mark, identifier"),
    "professional": ("pseudonym", "mark, identifier"),
    "opposition": ("number", "mark, identifier"),
    "subject": ("number", "mark, identifier"),
}
# What each value was sealed as, when it is not an identifier of the table.
SEALED_AS = {"opposition": "opposition", "subject": "asked"}


def file(connection: Connection, keys: Keys) -> tuple[Any, Tally]:
    """One deposit, the same each time: who gets which pseudonym, and what it changed."""
    filed = Correspondence(connection, keys)
    with connection.transaction():
        filed.begin()
        filed.words(HOSPITAL, "dossier-patient", [OPPOSED])
        people = filed.people(HOSPITAL, PEOPLE)
        stays = filed.stays(HOSPITAL, [(f"IEP-{one}", of) for one, of in people.items()])
        professionals = filed.professionals(["10000000001", "10000000002"])
        opposed = filed.opposed(HOSPITAL, ["IPP1", OPPOSED.identifier])
    return (people, stays, professionals, opposed), filed.tally


def held(owner: Connection, table: str) -> dict[Any, tuple[Any, ...]]:
    """What is sealed in a table, by what names each row."""
    by, columns = SEALED[table]
    rows = owner.execute(f"select {by}, {columns} from correspondence.{table}").fetchall()  # noqa: S608
    return {row[0]: row[1:] for row in rows}


@pytest.fixture(params=[2, 5_000])
def batch(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Rows are read a few at a time: none is missed between two."""
    monkeypatch.setattr(renewal, "BATCH", request.param)


@pytest.mark.usefixtures("batch")
def test_new_keys_open_the_table_and_everyone_keeps_their_pseudonym(
    nominative: Open, keys: Keys
) -> None:
    owner, intake, team = nominative(None), nominative(WRITES), nominative(READS)
    given, _ = file(intake, keys)
    asked = [Named(HOSPITAL, "IPP3"), Named(HOSPITAL, "IPP-UNKNOWN")]
    request = ask_for(team, keys, ASKS, Purpose.EXERCISE_OF_RIGHTS, "D-1", people=asked)
    ask_for(team, keys, ASKS, Purpose.HEALTH_RISK, "D-2", pseudonyms=given[0].values())
    before = {table: held(owner, table) for table in SEALED}
    new = Keys.draw()
    lend(owner)
    assert renew(intake, keys, new) == Renewed(people=7, stays=7, professionals=2, words=1, asked=2)
    take_back(owner)
    # Every sealed value and every mark is another, and no row came or went.
    for table, rows in before.items():
        after = held(owner, table)
        assert after.keys() == rows.keys()
        for name, row in rows.items():
            assert not (set(row) & set(after[name])) - {None}, table
    # The same deposit finds everyone, and no identity looks changed.
    again, tally = file(intake, new)
    assert again == given
    assert tally == Tally(known_people=7, known_stays=7, known_professionals=2, opposed_people=1)
    found = look_up(team, new, Purpose.EXERCISE_OF_RIGHTS, people=[Named(HOSPITAL, "IPP3")])
    assert [(one.identifier, one.identity["nom"]) for one in found] == [("IPP3", "Exemple 3")]
    # A request recorded before still says whom it is about.
    assert list(named(team, new, request)) == asked
    assert ask(owner, "select renewed_by, people, words, asked from correspondence.renewal") == [
        (WRITES, 7, 1, 2)
    ]


def test_nobody_is_named_by_a_mark_the_table_no_longer_uses(nominative: Open, keys: Keys) -> None:
    """A request recorded during a renewal, or after it with the keys of before, is refused."""
    owner, intake, team = nominative(None), nominative(WRITES), nominative(READS)
    file(intake, keys)
    lend(owner)
    team.execute("set lock_timeout = '100ms'")
    asked = [Named(HOSPITAL, "IPP3")]
    with intake.transaction():
        renew(intake, keys, Keys.draw())
        with pytest.raises(errors.LockNotAvailable):
            ask_for(team, keys, ASKS, Purpose.EXERCISE_OF_RIGHTS, "D-1", people=asked)
    with pytest.raises(RequestError) as refused:
        ask_for(team, keys, ASKS, Purpose.EXERCISE_OF_RIGHTS, "D-1", people=asked)
    assert refused.value.reason is Reason.OTHER_KEYS


def test_a_request_recorded_as_a_renewal_begins_is_renewed_too(
    nominative: Open, keys: Keys
) -> None:
    owner, intake, team = nominative(None), nominative(WRITES), nominative(READS)
    file(intake, keys)
    lend(owner)
    new = Keys.draw()
    asked = [Named(HOSPITAL, "IPP3")]
    with ThreadPoolExecutor(max_workers=1) as beside:
        with team.transaction():
            request = ask_for(team, keys, ASKS, Purpose.EXERCISE_OF_RIGHTS, "D-1", people=asked)
            renewal_beside = beside.submit(renew, intake, keys, new)
            waits(owner)
        assert renewal_beside.result().asked == 1
    assert list(named(team, new, request)) == asked


def test_the_keys_of_before_open_nothing_any_more(nominative: Open, keys: Keys) -> None:
    owner, intake, team = nominative(None), nominative(WRITES), nominative(READS)
    file(intake, keys)
    new = Keys.draw()
    lend(owner)
    renew(intake, keys, new)
    with pytest.raises(KeysError, match="not those"):
        file(intake, keys)
    with pytest.raises(KeysError, match="not those"):
        consult(team, keys, ASKS, 1)
    for table in SEALED:
        for mark, sealed, *_ in held(owner, table).values():
            with pytest.raises(KeysError):
                keys.unseal(sealed, SEALED_AS.get(table, "identifier"), mark)


def test_the_table_says_which_keys_it_is_under(nominative: Open, keys: Keys) -> None:
    """What takes up a renewal cut short, or a table that comes from a backup."""
    intake = nominative(WRITES)
    newest, other = Keys.draw(), Keys.draw()
    assert sealed_with(intake, [newest, keys]) == 0
    file(intake, keys)
    assert sealed_with(intake, [keys, other]) == 0
    assert sealed_with(intake, [newest, other, keys]) == 2
    with pytest.raises(KeysError, match="none of these keys"):
        sealed_with(intake, [newest, other])


def test_both_keys_have_to_be_those_of_the_table(nominative: Open, keys: Keys) -> None:
    """One of them finds the rows: it is not enough to read them."""
    intake = nominative(WRITES)
    file(intake, keys)
    with pytest.raises(KeysError, match="altered"):
        sealed_with(intake, [Keys(Keys.draw().sealing, keys.finding)])


def test_a_renewal_waits_for_a_deposit_being_filed(nominative: Open, keys: Keys) -> None:
    owner, intake, other = nominative(None), nominative(WRITES), nominative(WRITES)
    file(intake, keys)
    lend(owner)
    other.execute("set lock_timeout = '100ms'")
    new = Keys.draw()
    with intake.transaction():
        Correspondence(intake, keys).begin()
        with pytest.raises(errors.LockNotAvailable):
            renew(other, keys, new)
    assert renew(other, keys, new).people == len(PEOPLE)


def test_a_renewal_that_fails_leaves_the_table_as_it_was(nominative: Open, keys: Keys) -> None:
    """Here because a row was altered: it is found, and nothing is sealed over it."""
    owner, intake = nominative(None), nominative(WRITES)
    file(intake, keys)
    owner.execute("update correspondence.opposition set identifier = set_byte(identifier, 20, 0)")
    owner.execute("update correspondence.opposition set identifier = set_byte(identifier, 21, 0)")
    before = {table: held(owner, table) for table in SEALED}
    lend(owner)
    with pytest.raises(KeysError, match="altered"):
        renew(intake, keys, Keys.draw())
    assert {table: held(owner, table) for table in SEALED} == before
    assert sealed_with(intake, [keys]) == 0
    assert ask(owner, "select from correspondence.renewal") == []
    with pytest.raises(KeysError, match="none of these keys"):
        renew(intake, Keys.draw(), Keys.draw())


def test_who_pseudonymises_reads_identities_only_while_it_is_lent_the_right(
    nominative: Open, keys: Keys
) -> None:
    owner, intake = nominative(None), nominative(WRITES)
    file(intake, keys)
    reads = "select identity from correspondence.person"
    with pytest.raises(errors.InsufficientPrivilege):
        renew(intake, keys, Keys.draw())
    lend(owner)
    # Lent, it is still not held by default: it has to be taken, for one transaction.
    with pytest.raises(errors.InsufficientPrivilege):
        intake.execute(reads)
    new = Keys.draw()
    renew(intake, keys, new)
    with pytest.raises(errors.InsufficientPrivilege):
        intake.execute(reads)
    take_back(owner)
    with pytest.raises(errors.InsufficientPrivilege):
        intake.execute("set role eds_renewal")
    with pytest.raises(errors.InsufficientPrivilege):
        renew(intake, new, keys)
    # Taken back twice, as a run that failed halfway does, is no fault.
    take_back(owner)


@pytest.mark.parametrize(
    "act",
    [
        "delete from correspondence.person",
        "update correspondence.person set pseudonym = pseudonym",
        "update correspondence.stay set person = person",
        "update correspondence.opposition set opposes = false",
        "select from correspondence.consultation",
        "select from correspondence.request",
        "update correspondence.subject set request = request",
        "delete from correspondence.renewal",
        "update correspondence.renewal set people = 0",
    ],
)
def test_who_renews_the_keys_changes_nothing_else(nominative: Open, act: Any) -> None:
    with pytest.raises(errors.InsufficientPrivilege):
        nominative("eds_renewal").execute(act)
