"""A request that describes people is accepted once they are found, and names nobody else after."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from typing import Any

import pytest
from psycopg import errors
from psycopg.types.json import Jsonb

from eds.intake.criteria import Criteria, Event
from eds.nominative.correspondence import Pseudonym
from eds.nominative.requests import (
    DESCRIBES,
    MOST_PEOPLE,
    Claim,
    Named,
    Purpose,
    Reason,
    Request,
    Search,
    ask,
    carry_out,
    close_requests,
    consult,
    decide,
    found,
    named,
    request,
    requests,
    search_stopped,
    selected,
    to_select,
)
from tests.nominative.asking import ASKS, DECIDES, RECEIVED, claim
from tests.nominative.test_requests import HOSPITAL, THIRD, Table, refused, table

__all__ = ["table"]

CRITERIA = Criteria.model_validate({"having": [{"event": "diagnosis", "codes": ["E11"]}]})
CODES = {Event.DIAGNOSIS: {"E11": "A disease"}}


def describe(table: Table, purpose: Purpose = Purpose.STUDY_RECONTACT) -> int:
    return ask(table.team, table.keys, ASKS, purpose, "PROT-1", criteria=CRITERIA)


def find(table: Table, number: int, *whom: Pseudonym, people: int | None = None) -> None:
    """What the service of the intake zone says the warehouse answered."""
    selected(table.intake, number, len(whom) if people is None else people, whom, CODES)


def restrict(table: Table, who: str) -> None:
    number = claim(table.team, table.keys, [Named(HOSPITAL, who)], Claim.RESTRICTION)
    decide(table.team, DECIDES, number, accepted=True)
    consult(table.team, table.keys, ASKS, number)
    carry_out(table.team, table.keys, ASKS, number)


def test_people_are_described_found_accepted_then_opened(table: Table) -> None:
    number = describe(table)
    (asked,) = to_select(table.intake)
    assert asked == (number, CRITERIA)
    assert request(table.team, number).selection == (CRITERIA, None, None)
    find(table, number, table.second, table.first)
    assert to_select(table.intake) == ()
    assert found(table.team, DECIDES, number) == (2, CODES)
    table.decide(number)
    one = request(table.team, number)
    assert one.people == 2
    assert one.selection == (CRITERIA, Search.DONE, CODES)
    assert set(named(table.team, table.keys, number)) == {table.first, table.second}
    assert table.open(number) == ["IPP1", "IPP2"]
    assert table.register() == [(number, 2)]


def seen(table: Table, number: int) -> tuple[object, ...]:
    """All that the door can read of a request, for the person who recorded it."""
    return (
        request(table.team, number),
        found(table.team, ASKS, number),
        found(table.team, ASKS.upper(), number),
        named(table.team, table.keys, number),
        table.team.execute("select * from correspondence.subject").fetchall(),
    )


def test_whoever_wrote_the_criteria_learns_nothing_before_someone_accepts(table: Table) -> None:
    """Not even that there is nobody: narrow criteria would tell of one person."""
    number = describe(table)
    answers = []
    for people in ([], [table.first], [table.first, table.second], None):
        # The same request each time, answered otherwise.
        if people is None:
            find(table, number, people=MOST_PEOPLE + 1)
        else:
            find(table, number, *people)
        answers.append(seen(table, number))
        table.owner.execute("delete from correspondence.selection")
        table.owner.execute("update correspondence.request set search = null")
    assert len(answers) == 4
    assert all(one == answers[0] for one in answers)
    one = answers[0][0]
    assert isinstance(one, Request)
    assert (one.people, one.selection) == (None, (CRITERIA, Search.DONE, None))
    with pytest.raises(errors.InsufficientPrivilege):
        table.team.execute("select * from correspondence.selection")


@pytest.mark.parametrize("ends", ["refused", "lapsed"])
def test_what_was_found_is_forgotten_unless_it_is_accepted(table: Table, ends: str) -> None:
    number = describe(table)
    find(table, number, table.first)
    if ends == "refused":
        table.decide(number, accepted=False)
    else:
        table.later(timedelta(days=30))
        assert found(table.team, DECIDES, number) is None
        close_requests(table.intake)
    held = table.owner.execute("select * from correspondence.selection").fetchall()
    assert held == []
    one = request(table.team, number)
    assert (one.people, one.selection) == (None, (CRITERIA, Search.DONE, None))
    assert found(table.team, DECIDES, number) is None


def test_nobody_accepts_people_who_were_not_looked_for(table: Table) -> None:
    number, other = describe(table), describe(table)
    refused(Reason.NOT_SELECTED, lambda: table.decide(number))
    with pytest.raises(errors.CheckViolation):
        table.owner.execute(
            "update correspondence.request set decided_by = 'alex', decided_at = now(), "
            "accepted = true"
        )
    # What should not be looked for is refused without waiting, and is looked for no more.
    table.decide(number, accepted=False)
    assert [one.request for one in to_select(table.intake)] == [other]
    find(table, number, table.first)
    assert found(table.team, THIRD, number) is None
    assert named(table.team, table.keys, number) == ()


def test_the_people_are_settled_once(table: Table) -> None:
    number = describe(table)
    find(table, number, table.first)
    find(table, number, table.first, table.second)
    assert found(table.team, DECIDES, number) == (1, CODES)
    table.decide(number)
    find(table, number, table.second)
    assert table.open(number) == ["IPP1"]


@pytest.mark.parametrize("people", [0, MOST_PEOPLE + 1])
def test_nobody_or_too_many_people_can_only_be_refused(table: Table, people: int) -> None:
    number = describe(table)
    find(table, number, people=people)
    answer = found(table.team, DECIDES, number)
    assert answer is not None
    assert not answer.is_acceptable
    assert answer == (people, CODES)
    refused(Reason.NOT_SELECTED, lambda: table.decide(number))
    # Refused by the database, the request still waits for its decision.
    assert found(table.team, DECIDES, number) == answer
    table.decide(number, accepted=False)


def test_a_search_that_will_not_end_closes_the_request(table: Table) -> None:
    number, other = describe(table), describe(table)
    search_stopped(table.intake, number)
    assert [one.request for one in to_select(table.intake)] == [other]
    one = request(table.team, number)
    assert one.selection == (CRITERIA, Search.STOPPED, None)
    refused(Reason.CLOSED, lambda: table.decide(number))
    # It says nothing of one that was answered, or decided.
    find(table, other, table.first)
    search_stopped(table.intake, other)
    table.decide(other)
    search_stopped(table.intake, other)
    assert table.open(other) == ["IPP1"]


@pytest.mark.parametrize(
    "criteria", [{}, [], 5, {"having": []}, {"having": {}}, {"having": None}, {"without": [{}]}]
)
def test_a_request_that_describes_nobody_in_particular_is_refused(
    table: Table, criteria: object
) -> None:
    with pytest.raises(errors.CheckViolation):
        record(table, criteria)
    assert to_select(table.intake) == ()


def record(table: Table, criteria: object) -> None:
    table.team.execute(
        "select correspondence.ask(%s, 'study-recontact', 'D-1', null, null, %s, '{}', '{}', "
        "'{}', '{}', %s)",
        [ASKS, Jsonb(criteria), table.keys.mark("keys")],
    )


def test_criteria_that_cannot_be_read_do_not_hide_the_other_requests(table: Table) -> None:
    """The register outlives the way they are written."""
    record(table, {"having": [{"event": "allergy"}]})
    number = describe(table)
    assert [(one.request, one.criteria) for one in to_select(table.intake)] == [
        (number - 1, None),
        (number, CRITERIA),
    ]
    assert [one.selection for one in requests(table.team)] == [
        (CRITERIA, None, None),
        (None, None, None),
    ]


def test_a_code_of_a_kind_unknown_here_is_passed_over(table: Table) -> None:
    """Another version wrote it, and the register is read whole."""
    waiting, accepted = describe(table), describe(table)
    for number in (waiting, accepted):
        find(table, number, table.first)
    table.decide(accepted)
    more = Jsonb({"allergy": {"Z88": ""}})
    table.owner.execute("update correspondence.selection set codes = codes || %s", [more])
    table.owner.execute(
        "update correspondence.request set codes = codes || %s where codes is not null", [more]
    )
    assert found(table.team, DECIDES, waiting) == (1, CODES)
    held = request(table.team, accepted).selection
    assert held is not None
    assert held.codes == CODES


def test_whoever_is_unknown_here_or_wants_no_use_of_their_data_is_left_out(table: Table) -> None:
    """The warehouse may be a minute late."""
    restrict(table, "IPP1")
    number = describe(table)
    find(table, number, table.first, table.second, Pseudonym("0" * 32))
    assert found(table.team, DECIDES, number) == (1, CODES)
    table.decide(number)
    assert table.open(number) == ["IPP2"]


def oppose(table: Table, who: str) -> None:
    """They asked to leave, and the service that forgets them has not run yet."""
    number = claim(table.team, table.keys, [Named(HOSPITAL, who)], Claim.ERASURE)
    decide(table.team, DECIDES, number, accepted=True)
    consult(table.team, table.keys, ASKS, number)
    carry_out(table.team, table.keys, ASKS, number)


def test_whoever_objects_is_not_written_to_from_the_minute_they_said_it(table: Table) -> None:
    """A deposit being loaded may keep them in both zones for hours."""
    before = describe(table)
    find(table, before, table.first, table.second)
    table.decide(before)
    oppose(table, "IPP1")
    after = describe(table)
    find(table, after, table.first, table.second)
    assert found(table.team, DECIDES, after) == (1, CODES)
    assert table.open(before) == ["IPP2"]
    table.decide(after)
    assert table.open(after) == ["IPP2"]


def test_whoever_objects_is_in_no_list_the_warehouse_chose(table: Table) -> None:
    """Not even to be warned of a danger. A request that names them still says who they are,
    unless a study is to write to them.
    """
    chosen = describe(table, Purpose.HEALTH_RISK)
    find(table, chosen, table.first, table.second)
    both = [table.first, table.second]
    warned, studied = (
        ask(table.team, table.keys, ASKS, purpose, "D-1", pseudonyms=both)
        for purpose in (Purpose.HEALTH_RISK, Purpose.STUDY_RECONTACT)
    )
    for number in (chosen, warned, studied):
        table.decide(number)
    oppose(table, "IPP1")
    assert table.open(chosen) == table.open(studied) == ["IPP2"]
    assert table.open(warned) == ["IPP1", "IPP2"]


def test_a_list_that_leaves_as_a_file_is_told_apart(table: Table) -> None:
    """In the register, and in the server's log, which goes to the trace store."""
    number = describe(table)
    find(table, number, table.first)
    table.decide(number)
    logged: list[str | None] = []
    table.team.execute("set client_min_messages = log")
    table.team.add_notice_handler(lambda said: logged.append(said.message_primary))
    for as_file in (False, True):
        consult(table.team, table.keys, ASKS, number, as_file=as_file)
    about = f"by {ASKS}: request {number}, purpose study-recontact, reference PROT-1, people 1"
    assert logged == [f"identities consulted {about}", f"identities taken as a file {about}"]
    held = table.owner.execute(
        "select as_file, people from correspondence.consultation order by number"
    )
    assert held.fetchall() == [(False, 1), (True, 1)]


def test_nobody_is_written_to_for_a_research_once_they_restricted_the_use_of_their_data(
    table: Table,
) -> None:
    """Even if they were accepted before. They are still warned of a danger."""
    study, risk = describe(table), describe(table, Purpose.HEALTH_RISK)
    typed = ask(
        table.team,
        table.keys,
        ASKS,
        Purpose.STUDY_RECONTACT,
        "PROT-1",
        pseudonyms=[table.first, table.second],
    )
    for number in (study, risk):
        find(table, number, table.first, table.second)
    for number in (study, risk, typed):
        table.decide(number)
        assert table.open(number) == ["IPP1", "IPP2"]
    restrict(table, "IPP1")
    assert table.open(study) == table.open(typed) == ["IPP2"]
    assert table.open(risk) == ["IPP1", "IPP2"]


@pytest.mark.parametrize("purpose", [one for one in Purpose if one not in DESCRIBES])
def test_only_a_study_or_a_warning_describes_people(table: Table, purpose: Purpose) -> None:
    rights = purpose is Purpose.EXERCISE_OF_RIGHTS
    with pytest.raises(errors.CheckViolation):
        ask(
            table.team,
            table.keys,
            ASKS,
            purpose,
            "D-1",
            criteria=CRITERIA,
            claim=Claim.ACCESS if rights else None,
            received_on=RECEIVED if rights else None,
        )


def test_a_request_names_people_or_describes_them(table: Table) -> None:
    with pytest.raises(errors.CheckViolation):
        ask(
            table.team,
            table.keys,
            ASKS,
            Purpose.STUDY_RECONTACT,
            "D-1",
            pseudonyms=[table.first],
            criteria=CRITERIA,
        )


def test_whom_a_lapsed_request_describes_is_looked_for_no_more(table: Table) -> None:
    number = describe(table)
    table.later(timedelta(days=30))
    assert to_select(table.intake) == ()
    find(table, number, table.first)
    search_stopped(table.intake, number)
    one = request(table.team, number)
    assert one.selection == (CRITERIA, None, None)


@pytest.mark.parametrize(
    "act",
    [
        # The team does not say whom the warehouse found, nor the service who may be looked up.
        lambda table: selected(table.team, 1, 1, [table.first], CODES),
        lambda table: to_select(table.team),
        lambda table: search_stopped(table.team, 1),
        # Nor does the service read what it wrote.
        lambda table: found(table.intake, DECIDES, 1),
        lambda table: table.intake.execute("select * from correspondence.selection"),
        lambda table: ask(
            table.intake, table.keys, THIRD, Purpose.STUDY_RECONTACT, "D-1", criteria=CRITERIA
        ),
        lambda table: table.intake.execute("select * from correspondence.request"),
        lambda table: table.team.execute(
            "update correspondence.request set criteria = %s", [Jsonb({})]
        ),
    ],
)
def test_each_account_does_its_part(table: Table, act: Callable[[Table], Any]) -> None:
    describe(table)
    with pytest.raises(errors.InsufficientPrivilege):
        act(table)
