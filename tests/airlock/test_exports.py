"""Nothing leaves but what a member asked out and someone else accepted."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from hashlib import sha256

import psycopg
import pytest
from psycopg import Connection, errors

from eds.airlock.exports import (
    Asked,
    Check,
    ExportError,
    Reason,
    close_exports,
    decide,
    export,
    exports,
    read,
    submit,
    take,
)
from eds.projects import spaces
from tests.airlock.conftest import COLLEAGUE, MEMBER, PROJECT, SERVICE, VERIFIER, Open, account
from tests.databases import ask, waits

TABLE = "annee;n\n2020;12\n2021;15\n"
SMALL = "annee;n\n2020;3\n"


def ask_out(member: Connection, sheet: str = TABLE) -> Asked:
    return submit(member, "patients par annee.csv", "Essai", sheet, ["n"])


def test_a_passed_file_leaves_once_someone_else_accepted_it(
    member: Connection, service: Connection
) -> None:
    asked = ask_out(member)
    assert asked.refused_for == ()
    with pytest.raises(ExportError) as early:
        take(service, MEMBER, asked.number)
    assert early.value.reason is Reason.NOT_ACCEPTED
    assert read(service, VERIFIER, asked.number) == ("Essai", TABLE)
    decide(service, VERIFIER, asked.number, accepted=True)
    assert take(service, MEMBER, asked.number) == TABLE
    held = export(service, asked.number)
    assert (held.requested_by, held.decided_by, held.accepted) == (MEMBER, VERIFIER, True)
    assert held.digest == sha256(TABLE.encode()).digest()
    assert held.taken_at is not None


def test_an_identifier_an_individual_line_and_a_small_count_are_quarantined(
    member: Connection, service: Connection
) -> None:
    sheets = {
        "nom;n\nExemple;20\n": Check.IDENTIFIER,
        "libelle;n\n1850578006084;20\n": Check.IDENTIFIER,
        "annee;n\n2020;3\n": Check.SMALL_COUNT,
    }
    for sheet, check in sheets.items():
        asked = ask_out(member, sheet)
        assert asked.refused_for == (check,)
        assert export(service, asked.number).is_quarantined
    alone = submit(member, "a.csv", "Essai", "age;sexe\n45;F\n46;H\n", [])
    assert alone.refused_for == (Check.NO_COUNT,)
    assert export(service, alone.number).is_quarantined


def test_what_is_taken_is_what_was_checked(member: Connection, service: Connection) -> None:
    """Every export bears what the checks said, and its file is the one they read."""
    asked = ask_out(member, '"annee","n"\r\n"2020","12"\r\n')
    held = export(service, asked.number)
    assert held.refused_for == ()
    shown = read(service, VERIFIER, asked.number).sheet
    decide(service, VERIFIER, asked.number, accepted=True)
    taken = take(service, MEMBER, asked.number)
    assert taken == shown == "annee;n\n2020;12\n"
    assert sha256(taken.encode()).digest() == held.digest
    refused = ask_out(member, "nom,n\r\nExemple,3\r\n")
    assert export(service, refused.number).refused_for == (Check.IDENTIFIER, Check.SMALL_COUNT)
    assert read(service, VERIFIER, refused.number).sheet == "nom;n\nExemple;3\n"


@pytest.mark.parametrize("name", [MEMBER, MEMBER.upper(), COLLEAGUE])
def test_whoever_asked_does_not_decide(workspaces: Open, service: Connection, name: str) -> None:
    """Whatever their name is made of, and however the provider writes it."""
    asked = ask_out(workspaces(account(name.lower())))
    for accepted in (True, False):
        with pytest.raises(ExportError) as denied:
            decide(service, name, asked.number, accepted=accepted, comment="Vu")
        assert denied.value.reason is Reason.SAME_PERSON
    assert export(service, asked.number).accepted is None


def test_the_person_is_the_session_and_no_other(workspaces: Open, member: Connection) -> None:
    held = export(workspaces(SERVICE), ask_out(member).number)
    assert (held.project, held.requested_by) == (PROJECT, MEMBER)
    # With the account's rights but in somebody else's session.
    borrowed = workspaces(None)
    borrowed.execute(f'set role "{account(MEMBER)}"'.encode())
    with pytest.raises(ExportError) as denied:
        ask_out(borrowed)
    assert denied.value.reason is Reason.NOT_A_MEMBER


def test_what_the_checks_refused_waits_in_quarantine(
    member: Connection, service: Connection
) -> None:
    asked = ask_out(member, SMALL)
    assert asked.refused_for == (Check.SMALL_COUNT,)
    assert export(service, asked.number).is_quarantined
    # An ordinary acceptance does not let it out: somebody says why it may.
    # Nothing, however it is written.
    for comment in ("", " \n", "\u00a0", "\u200b", "\u2800", "\u3000", "\u3164", "..."):
        with pytest.raises(ExportError) as denied:
            decide(service, VERIFIER, asked.number, accepted=True, comment=comment)
        assert denied.value.reason is Reason.COMMENT_NEEDED
    with pytest.raises(ExportError) as denied:
        decide(service, MEMBER, asked.number, accepted=True, comment="Je réponds de ce fichier")
    assert denied.value.reason is Reason.SAME_PERSON
    with pytest.raises(ExportError) as denied:
        take(service, MEMBER, asked.number)
    assert denied.value.reason is Reason.NOT_ACCEPTED
    decide(service, VERIFIER, asked.number, accepted=True, comment="Des lits, pas des patients")
    held = export(service, asked.number)
    assert not held.is_quarantined
    assert held.refused_for == (Check.SMALL_COUNT,)
    assert held.comment == "Des lits, pas des patients"
    assert take(service, MEMBER, asked.number) == SMALL


def test_a_refusal_says_why_and_closes_the_file(member: Connection, service: Connection) -> None:
    asked = ask_out(member)
    with pytest.raises(ExportError) as denied:
        decide(service, VERIFIER, asked.number, accepted=False)
    assert denied.value.reason is Reason.COMMENT_NEEDED
    decide(service, VERIFIER, asked.number, accepted=False, comment="Deux lignes se recoupent")
    with pytest.raises(ExportError) as denied:
        take(service, MEMBER, asked.number)
    assert denied.value.reason is Reason.NOT_ACCEPTED
    with pytest.raises(ExportError) as denied:
        read(service, VERIFIER, asked.number)
    assert denied.value.reason is Reason.ALREADY_DECIDED


def test_a_file_is_read_by_who_decides_and_before_they_do(
    member: Connection, service: Connection
) -> None:
    """Reading it is no second way out: `take` is the only one."""
    asked = ask_out(member)
    for name in (MEMBER, MEMBER.upper()):
        with pytest.raises(ExportError) as denied:
            read(service, name, asked.number)
        assert denied.value.reason is Reason.SAME_PERSON
    assert read(service, VERIFIER, asked.number).sheet == TABLE
    decide(service, VERIFIER, asked.number, accepted=True)
    for name, reason in ((MEMBER, Reason.SAME_PERSON), (VERIFIER, Reason.ALREADY_DECIDED)):
        with pytest.raises(ExportError) as denied:
            read(service, name, asked.number)
        assert denied.value.reason is reason


def test_what_was_decided_stays_so(member: Connection, service: Connection) -> None:
    asked = ask_out(member)
    decide(service, VERIFIER, asked.number, accepted=True)
    with pytest.raises(ExportError) as denied:
        decide(service, COLLEAGUE, asked.number, accepted=False, comment="Trop tard")
    assert denied.value.reason is Reason.ALREADY_DECIDED


def test_two_people_who_decide_at_once_give_one_decision(
    workspaces: Open, member: Connection
) -> None:
    asked = ask_out(member)
    first, second = workspaces(SERVICE), workspaces(SERVICE)
    with ThreadPoolExecutor(1) as other:
        with first.transaction():
            decide(first, VERIFIER, asked.number, accepted=False, comment="Non")
            late = other.submit(decide, second, COLLEAGUE, asked.number, accepted=True)
            waits(workspaces(None))
        with pytest.raises(ExportError) as denied:
            late.result(timeout=10)
    assert denied.value.reason is Reason.ALREADY_DECIDED


def test_only_whoever_asked_takes_it(member: Connection, service: Connection) -> None:
    asked = ask_out(member)
    decide(service, VERIFIER, asked.number, accepted=True)
    for other in (COLLEAGUE, VERIFIER):
        with pytest.raises(ExportError) as denied:
            take(service, other, asked.number)
        assert denied.value.reason is Reason.NOT_THEIRS


def test_an_export_closes_and_its_file_goes(
    workspaces: Open, member: Connection, service: Connection
) -> None:
    lapsed, taken, open_one = (ask_out(member) for _ in range(3))
    decide(service, VERIFIER, taken.number, accepted=True)
    owner = workspaces(None)
    owner.execute(
        "update airlock.export set open_until = now() where number = any(%s)",
        [[lapsed.number, taken.number]],
    )
    for act in (
        lambda: decide(service, VERIFIER, lapsed.number, accepted=True),
        lambda: read(service, VERIFIER, lapsed.number),
    ):
        with pytest.raises(ExportError) as denied:
            act()
        assert denied.value.reason is Reason.CLOSED
    with pytest.raises(ExportError) as denied:
        take(service, MEMBER, taken.number)
    assert denied.value.reason is Reason.CLOSED
    assert close_exports(service) == 2
    assert ask(owner, "select export from airlock.file") == [(open_one.number,)]
    # The register keeps who asked, what for, and who decided.
    assert [one.number for one in exports(service)] == [
        open_one.number,
        taken.number,
        lapsed.number,
    ]


def test_an_export_waits_a_month_and_is_taken_within_a_week(
    member: Connection, service: Connection
) -> None:
    asked = ask_out(member)
    held = export(service, asked.number)
    assert round((held.open_until - held.requested_at) / timedelta(days=1), 3) == 30
    decide(service, VERIFIER, asked.number, accepted=True)
    held = export(service, asked.number)
    assert held.decided_at is not None
    assert round((held.open_until - held.decided_at) / timedelta(days=1), 3) == 7


def test_a_transaction_that_began_before_an_export_closed_takes_nothing_after(
    workspaces: Open, member: Connection, service: Connection
) -> None:
    asked = ask_out(member)
    decide(service, VERIFIER, asked.number, accepted=True)
    with service.transaction():
        service.execute("select now()")
        workspaces(None).execute("update airlock.export set open_until = clock_timestamp()")
        with pytest.raises(ExportError) as denied:
            take(service, MEMBER, asked.number)
    assert denied.value.reason is Reason.CLOSED


def test_the_register_keeps_when_a_file_was_first_taken(
    member: Connection, service: Connection
) -> None:
    asked = ask_out(member)
    decide(service, VERIFIER, asked.number, accepted=True)
    take(service, MEMBER, asked.number)
    first = export(service, asked.number).taken_at
    assert take(service, MEMBER, asked.number) == TABLE
    assert export(service, asked.number).taken_at == first


def test_the_register_itself_refuses_one_person_for_both(
    workspaces: Open, member: Connection
) -> None:
    asked = ask_out(member)
    with pytest.raises(errors.CheckViolation):
        workspaces(None).execute(
            "update airlock.export set accepted = true, decided_at = now(), "
            "decided_by = upper(requested_by) where number = %s",
            [asked.number],
        )


@pytest.mark.parametrize(
    "name",
    [
        "camille.exemple\u200b",
        "c\u0430mille.exemple",
        "\uff43amille.exemple",
        "camille exemple",
        "",
    ],
)
def test_a_name_that_only_looks_like_one_decides_nothing(
    member: Connection, service: Connection, name: str
) -> None:
    asked = ask_out(member)
    with pytest.raises(errors.CheckViolation):
        decide(service, name, asked.number, accepted=True)


def test_nobody_reads_decides_or_takes_for_want_of_a_name(
    member: Connection, service: Connection
) -> None:
    """A service that does not know who asks is answered like a stranger."""
    waiting, accepted = ask_out(member), ask_out(member)
    decide(service, VERIFIER, accepted.number, accepted=True)
    for statement, number, reason in (
        ("select airlock.read(null, %s)", waiting.number, Reason.SAME_PERSON),
        ("select airlock.decide(null, %s, true)", waiting.number, Reason.SAME_PERSON),
        ("select airlock.take(null, %s)", accepted.number, Reason.NOT_THEIRS),
    ):
        with pytest.raises(psycopg.Error) as denied:
            service.execute(statement, [number])
        assert denied.value.sqlstate == reason


@pytest.mark.parametrize(
    ("name", "note", "why"),
    [
        ("décès Exemple.csv", "Essai", "the file's name"),
        ("", "Essai", "the file's name"),
        # The register keeps it for ever.
        ("Exemple 1850578006084.csv", "Essai", "the file's name"),
        ("a.csv", " \n", "the note"),
        ("a.csv", "\u2800", "the note"),
        ("a.csv", "x" * 2001, "the note"),
    ],
)
def test_a_name_or_a_note_that_cannot_be_kept_is_said_so_and_nothing_is_repeated(
    member: Connection, name: str, note: str, why: str
) -> None:
    with pytest.raises(ExportError) as denied:
        submit(member, name, note, "Secret;n\nExemple;20\n", ["n"])
    assert denied.value.reason is Reason.UNFIT
    assert why in denied.value.detail
    assert "Exemple" not in str(denied.value) + denied.value.detail


def test_neither_is_a_decision_that_cannot_be_kept(member: Connection, service: Connection) -> None:
    asked = ask_out(member)
    with pytest.raises(ExportError) as denied:
        decide(service, VERIFIER, asked.number, accepted=False, comment="Exemple" * 300)
    assert denied.value.reason is Reason.UNFIT
    assert "Exemple" not in str(denied.value) + denied.value.detail
    assert export(service, asked.number).accepted is None


def test_the_journal_says_each_step_and_not_what_the_file_holds(
    member: Connection, service: Connection
) -> None:
    said: list[str] = []
    for session in (member, service):
        session.execute("set client_min_messages = log")
        session.add_notice_handler(lambda told: said.append(told.message_primary or ""))
    asked = submit(member, "confidentiel.csv", "Ma note", SMALL, ["n"])
    read(service, VERIFIER, asked.number)
    decide(service, VERIFIER, asked.number, accepted=True, comment="Mon motif")
    take(service, MEMBER, asked.number)
    number = asked.number
    assert said == [
        f"export asked for by {MEMBER}: number {number}, project {PROJECT}, lines 1, "
        "checks refused, quarantined: small-count",
        f"export {number} read by {VERIFIER}",
        f"export {number} accepted by {VERIFIER}, checks refused",
        f"export {number} of project {PROJECT} taken by {MEMBER}",
    ]


def test_an_export_that_does_not_exist_is_said_so(service: Connection) -> None:
    for act in (
        lambda: export(service, 7),
        lambda: decide(service, VERIFIER, 7, accepted=True),
        lambda: take(service, MEMBER, 7),
        lambda: read(service, VERIFIER, 7),
    ):
        with pytest.raises(ExportError) as denied:
            act()
        assert denied.value.reason is Reason.UNKNOWN


def test_somebody_who_left_the_project_asks_nothing_out(
    workspaces: Open, member: Connection
) -> None:
    """Their account is gone; one that was kept for what it owns opens nothing."""
    ask_out(member)
    owner, feeding = workspaces(None), workspaces("eds_extraction")
    owner.execute(f'create schema lent authorization "{account(MEMBER)}"'.encode())
    spaces.dismiss(feeding, PROJECT, MEMBER)
    with pytest.raises(errors.InsufficientPrivilege):
        ask_out(member)
    owner.execute("drop schema lent")
    owner.execute(f'drop role "{account(MEMBER)}"'.encode())
    with pytest.raises(errors.InvalidParameterValue, match="does not exist"):
        workspaces(account(MEMBER))


def test_whoever_works_on_two_projects_asks_for_the_one_they_are_in(
    workspaces: Open, member: Connection, service: Connection
) -> None:
    feeding = workspaces("eds_extraction")
    spaces.open_space(feeding, "neuro")
    spaces.admit(feeding, "neuro", MEMBER)
    other = workspaces(account(MEMBER, "neuro"))
    asked = [export(service, ask_out(session).number) for session in (member, other)]
    assert [one.project for one in asked] == ["cardio", "neuro"]
    assert {one.requested_by for one in asked} == {MEMBER}
    # One person still, whichever project they asked from.
    with pytest.raises(ExportError) as denied:
        decide(service, MEMBER, asked[1].number, accepted=True)
    assert denied.value.reason is Reason.SAME_PERSON


def test_what_a_project_asked_out_outlives_it(workspaces: Open, member: Connection) -> None:
    """Its workspace closes all the same, and what was accepted may still be taken."""
    asked = ask_out(member)
    feeding, service = workspaces("eds_extraction"), workspaces(SERVICE)
    for somebody in (MEMBER, COLLEAGUE):
        spaces.dismiss(feeding, PROJECT, somebody)
    spaces.close_space(feeding, PROJECT)
    assert spaces.held(feeding) == {}
    decide(service, VERIFIER, asked.number, accepted=True)
    assert take(service, MEMBER, asked.number) == TABLE


def test_a_member_does_not_bury_who_decides(
    workspaces: Open, member: Connection, service: Connection
) -> None:
    first = ask_out(member)
    for _ in range(19):
        ask_out(member)
    with pytest.raises(ExportError) as denied:
        ask_out(member)
    assert denied.value.reason is Reason.TOO_MANY_WAITING
    ask_out(workspaces(account(COLLEAGUE)))
    decide(service, VERIFIER, first.number, accepted=True)
    # Nor from two sessions at once, each of which would count without the other.
    with ThreadPoolExecutor(1) as other:
        with member.transaction():
            ask_out(member)
            late = other.submit(ask_out, workspaces(account(MEMBER)))
            waits(workspaces(None))
        with pytest.raises(ExportError) as denied:
            late.result(timeout=10)
    assert denied.value.reason is Reason.TOO_MANY_WAITING


def test_what_is_said_of_the_counts_is_bounded(member: Connection) -> None:
    with pytest.raises(ExportError) as denied:
        submit(member, "a.csv", "Essai", TABLE, ["n"] * 101)
    assert denied.value.reason is Reason.UNREADABLE


def test_a_session_set_otherwise_is_checked_alike(member: Connection) -> None:
    member.execute("set standard_conforming_strings = off")
    assert ask_out(member, SMALL).refused_for == (Check.SMALL_COUNT,)


def test_an_account_of_another_project_lends_no_way_in(workspaces: Open) -> None:
    """One that kept the project's rights without being let in it."""
    owner = workspaces(None)
    owner.execute('create role "eds_m_neuro/alex"')
    owner.execute('grant eds_p_cardio to "eds_m_neuro/alex"')
    feeding = workspaces("eds_extraction")
    spaces.open_space(feeding, "neuro")
    try:
        with pytest.raises(ExportError) as denied:
            ask_out(workspaces("eds_m_neuro/alex"))
        assert denied.value.reason is Reason.NOT_A_MEMBER
    finally:
        owner.execute('drop role "eds_m_neuro/alex"')


@pytest.mark.parametrize(
    "statement",
    [
        "select from airlock.export",
        "select from airlock.file",
        "select airlock.read('camille.exemple', 1)",
        "select airlock.decide('alex.exemple', 1, true)",
        "select airlock.take('camille.exemple', 1)",
        "select airlock.close_exports()",
        "select airlock.screen('n\n20', '{n}')",
        "select from airlock.requester",
        "update airlock.export set accepted = true",
        "select from study.space",
    ],
)
def test_a_member_reaches_nothing_but_the_way_in(member: Connection, statement: str) -> None:
    ask_out(member)
    with pytest.raises(errors.InsufficientPrivilege):
        member.execute(statement.encode())


@pytest.mark.parametrize(
    "statement",
    [
        "select from airlock.file",
        "update airlock.export set accepted = true",
        "delete from airlock.export",
        "insert into airlock.file values (1, 'a', 'b')",
        "select airlock.submit('a.csv', 'a', 'n\n20', '{n}')",
        "select from study.space",
    ],
)
def test_the_service_changes_nothing_but_by_the_rules(service: Connection, statement: str) -> None:
    with pytest.raises(errors.InsufficientPrivilege):
        service.execute(statement.encode())


def test_the_account_of_the_service_signs_in_from_nowhere_yet(workspaces: Open) -> None:
    owner = workspaces(None)
    assert ask(owner, "select rolcanlogin from pg_roles where rolname = 'eds_airlock'") == [
        (False,)
    ]
