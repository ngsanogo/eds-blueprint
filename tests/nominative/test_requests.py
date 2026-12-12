"""Nobody is looked up but for a request that one person recorded and another accepted."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from typing import Any

import pytest
from psycopg import Connection, errors

from eds.nominative.correspondence import Correspondence, Newcomer, Pseudonym
from eds.nominative.keys import Keys
from eds.nominative.requests import (
    Claim,
    Named,
    Purpose,
    Reason,
    Request,
    RequestError,
    ask,
    close_requests,
    consult,
    decide,
    named,
    requests,
)
from tests.databases import waits
from tests.nominative.asking import ASKS, DECIDES, RECEIVED, claim, look_up
from tests.nominative.conftest import Open

WRITES, READS = "eds_pseudonymisation", "eds_reidentification"
HOSPITAL = "hospital"
THIRD = "alex.exemple"
# The purposes that start from a pseudonym: every one but the exercise of rights.
FROM_PSEUDONYMS = [one for one in Purpose if one is not Purpose.EXERCISE_OF_RIGHTS]


class Table:
    """A table of correspondence with two people in it, and the team that looks them up."""

    def __init__(self, nominative: Open, keys: Keys) -> None:
        self.keys = keys
        self.nominative = nominative
        self.intake, self.team = self.writes(), nominative(READS)
        self.owner = nominative(None)
        filed = Correspondence(self.intake, keys)
        with self.intake.transaction():
            filed.begin()
            given = filed.people(
                HOSPITAL,
                [Newcomer(f"IPP{n}", {"nom": f"Exemple {n}"}, date(2026, 1, 1)) for n in (1, 2)],
            )
        self.first, self.second = given["IPP1"], given["IPP2"]

    def writes(self) -> Connection:
        """As the intake zone's service signs in: another connection each time."""
        return self.nominative(WRITES)

    def ask(self, *pseudonyms: Pseudonym, by: str = ASKS) -> int:
        return ask(self.team, self.keys, by, Purpose.HEALTH_RISK, "D-1", pseudonyms=pseudonyms)

    def decide(self, request: int, by: str = DECIDES, *, accepted: bool = True) -> None:
        decide(self.team, by, request, accepted=accepted)

    def open(self, request: int, by: str = ASKS) -> list[str]:
        return sorted(one.identifier for one in consult(self.team, self.keys, by, request))

    def later(self, after: timedelta) -> None:
        """Has every request recorded, and decided, that much earlier."""
        self.owner.execute(
            "update correspondence.request set recorded_at = recorded_at - %(after)s, "
            "decided_at = decided_at - %(after)s, open_until = open_until - %(after)s",
            {"after": after},
        )

    def register(self) -> list[tuple[Any, ...]]:
        return self.owner.execute(
            "select request, people from correspondence.consultation order by number"
        ).fetchall()


@pytest.fixture
def table(nominative: Open, keys: Keys) -> Table:
    return Table(nominative, keys)


def refused(reason: Reason, act: Callable[[], object]) -> None:
    with pytest.raises(RequestError) as error:
        act()
    assert error.value.reason is reason


def test_what_one_asked_and_another_accepted_opens_those_people_alone(table: Table) -> None:
    request = table.ask(table.first)
    table.decide(request)
    assert table.open(request) == ["IPP1"]
    assert table.open(request) == ["IPP1"]
    # Each time is written down.
    assert table.register() == [(request, 1), (request, 1)]


def test_nothing_opens_without_a_recorded_request(table: Table) -> None:
    table.decide(table.ask(table.first))
    refused(Reason.UNKNOWN, lambda: table.open(2))
    refused(Reason.UNKNOWN, lambda: table.decide(2))
    assert table.register() == []


def test_a_second_person_has_to_accept_it(table: Table) -> None:
    request = table.ask(table.first)
    refused(Reason.NOT_ACCEPTED, lambda: table.open(request))
    # Whatever the case their name is typed in: it is one account.
    for same in (ASKS, ASKS.upper()):
        refused(Reason.SAME_PERSON, lambda same=same: table.decide(request, by=same))  # type: ignore[misc]
    refused(Reason.NOT_ACCEPTED, lambda: table.open(request))
    table.decide(request)
    assert table.open(request) == ["IPP1"]


@pytest.mark.parametrize("purpose", FROM_PSEUDONYMS)
def test_no_purpose_does_without_the_second_person(table: Table, purpose: Purpose) -> None:
    """Not even an emergency."""
    request = ask(table.team, table.keys, ASKS, purpose, "D-1", pseudonyms=[table.first])
    refused(Reason.NOT_ACCEPTED, lambda: table.open(request))


def test_what_was_decided_stays_decided(table: Table) -> None:
    said_no, said_yes = table.ask(table.first), table.ask(table.second)
    table.decide(said_no, accepted=False)
    table.decide(said_yes)
    for request in (said_no, said_yes):
        refused(Reason.ALREADY_DECIDED, lambda request=request: table.decide(request, by=THIRD))  # type: ignore[misc]
    refused(Reason.NOT_ACCEPTED, lambda: table.open(said_no))
    assert table.open(said_yes) == ["IPP2"]


def test_of_two_who_decide_at_once_the_first_is_heard(table: Table, nominative: Open) -> None:
    request = table.ask(table.first)
    other = nominative(READS)
    with ThreadPoolExecutor(max_workers=1) as beside:
        with table.team.transaction():
            table.decide(request, accepted=False)
            second = beside.submit(decide, other, THIRD, request, accepted=True)
            waits(table.owner)
        refused(Reason.ALREADY_DECIDED, second.result)
    assert [(one.decided_by, one.accepted) for one in requests(table.team)] == [(DECIDES, False)]


def test_the_register_itself_holds_no_request_accepted_by_who_asked(table: Table) -> None:
    """Whatever writes in it, the function that decides or a later version of it."""
    table.ask(table.first)
    with pytest.raises(errors.CheckViolation):
        table.owner.execute(
            "update correspondence.request set decided_by = upper(recorded_by), "
            "decided_at = now(), accepted = true"
        )


def test_only_who_recorded_it_opens_it(table: Table) -> None:
    request = table.ask(table.first)
    table.decide(request)
    for other in (DECIDES, THIRD):
        refused(Reason.NOT_THEIRS, lambda other=other: table.open(request, by=other))  # type: ignore[misc]
    assert table.register() == []
    assert table.open(request, by=ASKS.upper()) == ["IPP1"]


def test_an_accepted_request_is_open_for_a_week(table: Table) -> None:
    request = table.ask(table.first)
    table.decide(request)
    table.later(timedelta(days=6, hours=23))
    assert table.open(request) == ["IPP1"]
    table.later(timedelta(hours=1))
    refused(Reason.CLOSED, lambda: table.open(request))


def test_a_request_nobody_decided_lapses_after_a_month(table: Table) -> None:
    in_time, too_late = table.ask(table.first), table.ask(table.second)
    table.later(timedelta(days=29, hours=23))
    table.decide(in_time)
    table.later(timedelta(hours=1))
    refused(Reason.CLOSED, lambda: table.decide(too_late))


def test_someone_exercising_their_rights_is_found_by_who_they_are(table: Table) -> None:
    """From a number the hospital knows to a pseudonym; everything else goes the other way."""
    person = Named(HOSPITAL, "IPP2")
    (found,) = look_up(table.team, table.keys, Purpose.EXERCISE_OF_RIGHTS, people=[person])
    assert (found.pseudonym, found.identity) == (table.second, {"nom": "Exemple 2"})
    with pytest.raises(errors.CheckViolation):
        ask(
            table.team,
            table.keys,
            ASKS,
            Purpose.EXERCISE_OF_RIGHTS,
            "D-1",
            pseudonyms=[table.first],
            claim=Claim.ACCESS,
            received_on=RECEIVED,
        )
    for purpose in FROM_PSEUDONYMS:
        (found,) = look_up(table.team, table.keys, purpose, pseudonyms=[table.first])
        assert found.identifier == "IPP1"
        with pytest.raises(errors.CheckViolation):
            ask(table.team, table.keys, ASKS, purpose, "D-1", people=[person])


def test_the_second_person_sees_whom_it_is_about(table: Table) -> None:
    people = [Named(HOSPITAL, "IPP2"), Named("elsewhere", "IPP2")]
    # Named twice, they are one.
    by_number = claim(table.team, table.keys, [*people, people[0]])
    by_pseudonym = table.ask(table.second, table.first, table.second)
    assert list(named(table.team, table.keys, by_number)) == people
    assert list(named(table.team, table.keys, by_pseudonym)) == [table.second, table.first]
    assert [one.people for one in requests(table.team)] == [2, 2]


def test_the_register_says_who_asked_why_and_who_accepted(table: Table) -> None:
    accepted, waiting = table.ask(table.first), table.ask(table.first, table.second)
    table.decide(accepted)
    last, first = requests(table.team)
    assert (last.number, last.people, last.decided_by, last.accepted) == (waiting, 2, None, None)
    assert last.open_until - last.recorded_at == timedelta(days=30)
    assert first.decided_at is not None
    assert first == Request(
        accepted,
        Purpose.HEALTH_RISK,
        "D-1",
        None,
        None,
        1,
        ASKS,
        first.recorded_at,
        DECIDES,
        first.decided_at,
        True,
        first.decided_at + timedelta(days=7),
        None,
        None,
        None,
    )


def test_someone_unknown_is_missing_from_the_answer_and_it_is_written_down(table: Table) -> None:
    request = table.ask(table.first, Pseudonym("0" * 32))
    nobody = claim(table.team, table.keys, [Named(HOSPITAL, "IPP-UNKNOWN")])
    for one in (request, nobody):
        table.decide(one)
    assert table.open(request) == ["IPP1"]
    assert table.open(nobody) == []
    assert table.register() == [(request, 1), (nobody, 0)]


def test_a_request_needs_a_purpose_of_the_referentiel_a_reference_and_someone(
    table: Table,
) -> None:
    """Whoever speaks to the database itself is refused too."""
    asks = (
        "select correspondence.ask(%s, %s, %s, null, null, null, array[%s]::bytea[], '{}', '{}', "
        "'{}', "
        "(select mark from correspondence.sealed_with))"
    )
    someone = bytes.fromhex(table.first)
    for member, purpose, reference, person in (
        (ASKS, "curiosity", "D-1", someone),
        (ASKS, "", "D-1", someone),
        (ASKS, None, "D-1", someone),
        (ASKS, "health-risk", "", someone),
        (ASKS, "health-risk", None, someone),
        (ASKS, "health-risk", "no request,\nreally", someone),
        ("", "health-risk", "D-1", someone),
        (None, "health-risk", "D-1", someone),
        ("camille\nrequest 1 accepted", "health-risk", "D-1", someone),
        (ASKS, "health-risk", "D-1", b"too short"),
    ):
        with pytest.raises(errors.IntegrityError):
            table.team.execute(asks, [member, purpose, reference, person])
    with pytest.raises(errors.CheckViolation):
        table.ask()
    assert requests(table.team) == ()
    table.team.execute(asks, [ASKS, "health-risk", "D-1", someone])
    assert len(requests(table.team)) == 1


def test_nobody_can_be_asked_for_before_a_first_deposit(nominative: Open, keys: Keys) -> None:
    team = nominative(READS)
    with pytest.raises(RequestError) as error:
        ask(team, keys, ASKS, Purpose.HEALTH_RISK, "D-1", pseudonyms=[Pseudonym("0" * 32)])
    assert error.value.reason is Reason.OTHER_KEYS


def test_whom_a_closed_request_named_is_forgotten(table: Table) -> None:
    waiting, accepted, said_no = (table.ask(table.first) for _ in range(3))
    table.decide(accepted)
    table.decide(said_no, accepted=False)
    assert close_requests(table.intake) == 1
    assert named(table.team, table.keys, said_no) == ()
    for request in (waiting, accepted):
        assert named(table.team, table.keys, request) == (table.first,)
    table.later(timedelta(days=7))
    assert close_requests(table.intake) == 1
    assert named(table.team, table.keys, waiting) == (table.first,)
    table.later(timedelta(days=23))
    assert close_requests(table.intake) == 1
    assert close_requests(table.intake) == 0
    # The requests stay.
    assert [one.number for one in requests(table.team)] == [said_no, accepted, waiting]


def test_what_a_caller_undoes_is_still_in_the_servers_log(table: Table) -> None:
    logged: list[tuple[str | None, str | None]] = []

    def listen(connection: Connection) -> None:
        # What the server logs, as it logs it: it shows this session a copy.
        connection.execute("set client_min_messages = log")
        connection.add_notice_handler(
            lambda said: logged.append((said.severity, said.message_primary))
        )

    listen(table.team)
    with table.team.transaction(force_rollback=True):
        request = table.ask(table.first)
        table.decide(request)
        table.open(request)
        other = table.ask(table.first)
        table.decide(other, accepted=False)
    about = "purpose health-risk, reference D-1, people 1"
    assert logged == [
        ("LOG", f"identities asked for by {ASKS}: request {request}, {about}"),
        ("LOG", f"request {request} accepted by {DECIDES}"),
        ("LOG", f"identities consulted by {ASKS}: request {request}, {about}"),
        ("LOG", f"identities asked for by {ASKS}: request {other}, {about}"),
        ("LOG", f"request {other} refused by {DECIDES}"),
    ]
    assert requests(table.team) == ()
    assert table.register() == []
