"""What someone who exercises their rights asks for is done once two people saw it."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

import pytest
from psycopg import errors

from eds.nominative.correspondence import Correspondence, Word, withheld
from eds.nominative.keys import Keys
from eds.nominative.renewal import lend, renew
from eds.nominative.requests import (
    Claim,
    Named,
    Purpose,
    Reason,
    RequestError,
    ToDo,
    ask,
    carried_out,
    carry_out,
    close_requests,
    consult,
    decide,
    handed_over,
    looked_up,
    request,
    to_carry_out,
)
from tests.databases import ask as rows_of
from tests.databases import waits
from tests.nominative.asking import ASKS, DECIDES, RECEIVED
from tests.nominative.asking import claim as claim_for
from tests.nominative.conftest import Open
from tests.nominative.test_requests import HOSPITAL, THIRD, WRITES, Table, refused


@pytest.fixture
def table(nominative: Open, keys: Keys) -> Table:
    return Table(nominative, keys)


def claim(
    table: Table, what: Claim, *who: str, accepted: bool | None = True, seen: bool = True
) -> int:
    """A request of one of these patients, decided or not, and whom it names looked up."""
    people = [Named(HOSPITAL, one) for one in who or ("IPP1",)]
    number = claim_for(table.team, table.keys, people, what, "COURRIER-1")
    if accepted is not None:
        decide(table.team, DECIDES, number, accepted=accepted)
    if accepted and seen and what is not Claim.ACCESS:
        consult(table.team, table.keys, ASKS, number)
    return number


def opposed(table: Table) -> list[str]:
    filed = Correspondence(table.intake, table.keys)
    return sorted(filed.opposed(HOSPITAL, ["IPP1", "IPP2", "IPP3"]))


def test_a_request_says_what_someone_asks_for_and_when_it_came(table: Table) -> None:
    held = request(table.team, claim(table, Claim.ACCESS, accepted=None))
    assert (held.claim, held.received_on, held.exercise) == (Claim.ACCESS, RECEIVED, None)
    other = request(table.team, table.ask(table.first))
    assert (other.claim, other.received_on) == (None, None)


def test_it_says_so_for_their_rights_and_for_nothing_else(table: Table) -> None:
    person, today = [Named(HOSPITAL, "IPP1")], date.today()  # noqa: DTZ011 - a day is enough
    rights = Purpose.EXERCISE_OF_RIGHTS
    for purpose, what, received in (
        (rights, None, None),
        (rights, None, today),
        (rights, Claim.ACCESS, None),
        # A letter of next week.
        (rights, Claim.ACCESS, today + timedelta(days=7)),
        (Purpose.HEALTH_RISK, Claim.ACCESS, today),
    ):
        with pytest.raises(errors.CheckViolation):
            ask(
                table.team,
                table.keys,
                ASKS,
                purpose,
                "D-1",
                people=person if purpose is rights else (),
                pseudonyms=() if purpose is rights else [table.first],
                claim=what,
                received_on=received,
            )


def test_what_is_asked_for_is_done_once_accepted_by_who_recorded_it_and_once(table: Table) -> None:
    def carried(number: int, by: str = ASKS) -> Callable[[], object]:
        return lambda: carry_out(table.team, table.keys, by, number)

    waiting, said_no = (claim(table, Claim.ERASURE, accepted=one) for one in (None, False))
    refused(Reason.UNKNOWN, carried(99))
    for number in (waiting, said_no):
        refused(Reason.NOT_ACCEPTED, carried(number))
    accepted = claim(table, Claim.ERASURE)
    for other in (DECIDES, THIRD):
        refused(Reason.NOT_THEIRS, carried(accepted, by=other))
    about_a_risk = table.ask(table.first)
    table.decide(about_a_risk)
    refused(Reason.NOTHING_TO_DO, carried(about_a_risk))
    assert opposed(table) == []
    assert to_carry_out(table.intake) == ()
    carried(accepted)()
    refused(Reason.ALREADY_DONE, carried(accepted))
    late = claim(table, Claim.ERASURE, "IPP2")
    table.later(timedelta(days=7))
    refused(Reason.CLOSED, carried(late))
    assert opposed(table) == ["IPP1"]


@pytest.mark.parametrize("what", [one for one in Claim if one is not Claim.ACCESS])
def test_nobody_leaves_before_being_looked_up(table: Table, what: Claim) -> None:
    """A number typed wrong is someone else's, and only a name shows it."""
    number = claim(table, what, seen=False)
    assert not looked_up(table.team, number)
    refused(Reason.NOT_LOOKED_UP, lambda: carry_out(table.team, table.keys, ASKS, number))
    assert (opposed(table), withheld(table.intake), to_carry_out(table.intake)) == ([], (), ())
    # To have looked up someone else, for another request, is not enough.
    claim(table, what, "IPP2")
    refused(Reason.NOT_LOOKED_UP, lambda: carry_out(table.team, table.keys, ASKS, number))
    consult(table.team, table.keys, ASKS, number)
    assert looked_up(table.team, number)
    carry_out(table.team, table.keys, ASKS, number)
    assert request(table.team, number).exercise is not None


def test_a_copy_is_an_answer_once_the_team_has_it(table: Table) -> None:
    number = claim(table, Claim.ACCESS)

    def answered(by: str = ASKS) -> datetime | None:
        handed_over(table.team, by, number)
        return request(table.team, number).answered_at

    assert answered() is None
    carry_out(table.team, table.keys, ASKS, number)
    assert answered(by=DECIDES) is None
    # The team may have it in hand before the service has said that it is made.
    first = answered()
    assert first is not None
    exercise = request(table.team, number).exercise
    assert exercise is not None
    assert exercise.done_at == first
    carried_out(table.intake, number)
    assert answered() == first
    assert request(table.team, number).exercise == exercise
    # Nothing is handed over of who leaves: they are answered once they have left.
    leaves = claim(table, Claim.ERASURE)
    carry_out(table.team, table.keys, ASKS, leaves)
    handed_over(table.team, ASKS, leaves)
    assert request(table.team, leaves).answered_at is None
    carried_out(table.intake, leaves)
    handed_over(table.team, ASKS, leaves)
    exercise = request(table.team, leaves).exercise
    assert exercise is not None
    assert exercise.handed_at is None
    assert request(table.team, leaves).answered_at == exercise.done_at is not None


def test_whoever_asks_to_leave_opposes_being_in_the_warehouse(table: Table) -> None:
    """Someone the table has never heard of too: no deposit will bring them in."""
    number = claim(table, Claim.ERASURE, "IPP1", "IPP3")
    carry_out(table.team, table.keys, ASKS, number)
    assert opposed(table) == ["IPP1", "IPP3"]
    held = rows_of(
        table.owner,
        "select numbering, mark, identifier, opposes, channel, said_on = current_date, source "
        "from correspondence.opposition order by number",
    )
    assert [
        (numbering, table.keys.unseal(sealed, "opposition", mark), *said)
        for numbering, mark, sealed, *said in held
    ] == [(HOSPITAL, one, True, "demande", True, f"request {number}") for one in ("IPP1", "IPP3")]
    exercise = request(table.team, number).exercise
    assert exercise is not None
    assert (exercise.people, exercise.done_at) == (1, None)


def test_whoever_asks_to_be_used_no_more_stays_and_is_withheld(table: Table) -> None:
    """Until they say otherwise, and the last thing they say counts, the same day too."""
    everyone = {"IPP1": table.first, "IPP2": table.second}
    for what, who, kept_back in (
        (Claim.RESTRICTION, "IPP1", ["IPP1"]),
        # The table has never heard of the second: nobody has their pseudonym yet.
        (Claim.RESTRICTION, "IPP3", ["IPP1"]),
        (Claim.RESTRICTION, "IPP2", ["IPP1", "IPP2"]),
        (Claim.RESTRICTION_END, "IPP1", ["IPP2"]),
        (Claim.RESTRICTION, "IPP1", ["IPP1", "IPP2"]),
        (Claim.ACCESS, "IPP1", ["IPP1", "IPP2"]),
        (Claim.RESTRICTION_END, "IPP2", ["IPP1"]),
    ):
        carry_out(table.team, table.keys, ASKS, claim(table, what, who))
        assert set(withheld(table.intake)) == {everyone[one] for one in kept_back}, (what, who)
    assert opposed(table) == []


def test_to_leave_and_to_be_used_no_more_are_two_things(table: Table) -> None:
    """To be used again is not to come back, and whoever comes back is still not used."""
    for what in (Claim.RESTRICTION, Claim.ERASURE, Claim.RESTRICTION_END):
        carry_out(table.team, table.keys, ASKS, claim(table, what))
        assert opposed(table) == ([] if what is Claim.RESTRICTION else ["IPP1"])


def test_a_source_says_nothing_of_the_use_of_someones_data(table: Table) -> None:
    """That someone no longer opposes being in the warehouse does not lift their restriction."""
    carry_out(table.team, table.keys, ASKS, claim(table, Claim.RESTRICTION))
    filed = Correspondence(table.intake, table.keys)
    filed.words(HOSPITAL, "dossier-patient", [Word("IPP1", False, "courrier", date.today())])  # noqa: DTZ011
    assert withheld(table.intake) == (table.first,)
    with pytest.raises(errors.InsufficientPrivilege):
        table.intake.execute(
            "insert into correspondence.opposition "
            "(numbering, mark, identifier, about, opposes, channel, said_on, source) "
            "values ('n', %s, 'i', 'use', false, 'demande', current_date, 'dossier-patient')",
            [table.keys.mark("person", HOSPITAL, "IPP1")],
        )


def test_whoever_asks_for_their_data_stays(table: Table) -> None:
    number = claim(table, Claim.ACCESS, "IPP2", "IPP3", "IPP1")
    carry_out(table.team, table.keys, ASKS, number)
    assert opposed(table) == []
    (asked,) = to_carry_out(table.intake)
    assert asked == ToDo(number, Claim.ACCESS, False, (table.second, table.first))


def test_the_zone_says_what_is_left_to_do_in_the_warehouse(table: Table) -> None:
    access, erasure = claim(table, Claim.ACCESS), claim(table, Claim.ERASURE, "IPP2")
    for number in (access, erasure):
        carry_out(table.team, table.keys, ASKS, number)
    asked = [
        (one.request, one.claim, one.done, len(one.pseudonyms))
        for one in to_carry_out(table.intake)
    ]
    assert asked == [(access, Claim.ACCESS, False, 1), (erasure, Claim.ERASURE, False, 0)]
    # A copy is asked for as long as the request is open; leaving, until it is done.
    table.later(timedelta(days=7))
    close_requests(table.intake)
    assert [one.request for one in to_carry_out(table.intake)] == [erasure]
    carried_out(table.intake, erasure)
    assert to_carry_out(table.intake) == ()


def test_it_is_done_the_first_time_the_warehouse_says_so(table: Table) -> None:
    number = claim(table, Claim.ACCESS)
    carry_out(table.team, table.keys, ASKS, number)
    carried_out(table.intake, number)
    first = request(table.team, number).exercise
    assert first is not None
    assert first.done_at is not None
    assert [one.done for one in to_carry_out(table.intake)] == [True]
    carried_out(table.intake, number)
    assert request(table.team, number).exercise == first


def test_of_two_who_have_it_done_at_once_the_first_is_heard(table: Table, nominative: Open) -> None:
    number = claim(table, Claim.ERASURE)
    other = nominative("eds_reidentification")
    with ThreadPoolExecutor(max_workers=1) as beside:
        with table.team.transaction():
            carry_out(table.team, table.keys, ASKS, number)
            second = beside.submit(carry_out, other, table.keys, ASKS, number)
            waits(table.owner)
        refused(Reason.ALREADY_DONE, second.result)


def test_nobody_opposes_who_was_not_in_the_request(table: Table) -> None:
    """Whoever speaks to the database itself is refused too."""
    number = claim(table, Claim.ERASURE)
    marks = {one: table.keys.mark("person", HOSPITAL, one) for one in ("IPP1", "IPP2")}
    call = "select correspondence.carry_out(%s, %s, %s::bytea[], %s::bytea[], %s)"
    sealed_under = table.keys.mark("keys")
    for given in ([], [marks["IPP2"]], [marks["IPP1"], marks["IPP2"], marks["IPP1"]]):
        with pytest.raises(errors.IntegrityError):
            table.team.execute(call, [ASKS, number, given, [b"x"] * len(given), sealed_under])
    assert opposed(table) == []
    table.team.execute(
        call, [ASKS, number, [marks["IPP1"], marks["IPP2"]], [b"x"] * 2, sealed_under]
    )
    assert opposed(table) == ["IPP1"]


def test_an_opposition_is_never_sealed_with_keys_being_put_away(
    table: Table, nominative: Open
) -> None:
    """Had in hand when a renewal began, it would be under keys nobody has any more."""
    number = claim(table, Claim.ERASURE)
    lend(table.owner)
    new, other = Keys.draw(), nominative("eds_reidentification")
    with ThreadPoolExecutor(max_workers=1) as beside:
        with table.intake.transaction():
            renew(table.intake, table.keys, new)
            late = beside.submit(carry_out, other, table.keys, ASKS, number)
            waits(table.owner)
        refused(Reason.OTHER_KEYS, late.result)
    table.keys = new
    assert opposed(table) == []
    carry_out(table.team, new, ASKS, number)
    assert opposed(table) == ["IPP1"]


def test_each_account_does_its_part_and_not_the_others(table: Table) -> None:
    number = claim(table, Claim.ERASURE)
    with pytest.raises(errors.InsufficientPrivilege):
        carry_out(table.intake, table.keys, ASKS, number)
    for act in (
        lambda: to_carry_out(table.team),
        lambda: carried_out(table.team, number),
        lambda: withheld(table.team),
        lambda: handed_over(table.intake, ASKS, number),
        lambda: looked_up(table.intake, number),
        lambda: rows_of(table.team, "select 1 from correspondence.opposition"),
    ):
        with pytest.raises(errors.InsufficientPrivilege):
            act()


def test_the_servers_log_says_whose_rights_were_exercised_without_naming_them(
    table: Table,
) -> None:
    logged: list[str | None] = []
    for connection in (table.team, table.intake):
        connection.execute("set client_min_messages = log")
        connection.add_notice_handler(lambda said: logged.append(said.message_primary))
    number = claim(table, Claim.ERASURE, "IPP1", "IPP3")
    carry_out(table.team, table.keys, ASKS, number)
    carried_out(table.intake, number)
    carried_out(table.intake, number)
    assert logged == [
        f"identities asked for by {ASKS}: request {number}, purpose exercise-of-rights (erasure), "
        "reference COURRIER-1, people 2",
        f"request {number} accepted by {DECIDES}",
        f"identities consulted by {ASKS}: request {number}, purpose exercise-of-rights, "
        "reference COURRIER-1, people 1",
        f"rights exercised, told by {ASKS}: request {number}, erasure, reference COURRIER-1, "
        "people 1",
        f"rights exercised: request {number} is carried out",
    ]


def test_before_a_first_deposit_there_is_nobody_to_answer(nominative: Open, keys: Keys) -> None:
    with pytest.raises(RequestError) as error:
        carry_out(nominative("eds_reidentification"), keys, ASKS, 1)
    assert error.value.reason is Reason.OTHER_KEYS
    assert to_carry_out(nominative(WRITES)) == ()
