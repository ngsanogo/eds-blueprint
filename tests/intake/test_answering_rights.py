"""What people who exercise their rights asked for is done in the warehouse, and only that."""

from __future__ import annotations

import stat
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, NamedTuple

import psycopg
import pytest
from psycopg import Connection
from psycopg.sql import SQL, Identifier

from eds.intake import answers, rights
from eds.intake.answers import Answer, Answers
from eds.intake.dictionary import PATIENT, WHO
from eds.intake.rights import answer_rights
from eds.intake.service import Connect
from eds.intake.transit import Said, alone
from eds.nominative.correspondence import Pseudonym, leave
from eds.nominative.requests import (
    Claim,
    Exercise,
    Named,
    carry_out,
    close_requests,
    consult,
    decide,
    request,
)
from eds.warehouse.omop import LOCK
from eds.warehouse.person import Copy
from tests.databases import Server, ask
from tests.intake.deposits import Deposit
from tests.intake.test_retention import night
from tests.intake.test_service import NOW, Host, named
from tests.nominative.asking import ASKS, DECIDES, claim
from tests.warehouse.conftest import rebuild

HOSPITAL = "hopital-exemple"


class Held(NamedTuple):
    """How many rows the warehouse has of people, by table: what it keeps, and what studies read."""

    kept: dict[str, int]
    shown: dict[str, int]


class Office:
    """The restricted team at work, and the service that answers it."""

    def __init__(self, root: Path, server: Server) -> None:
        self.host = Host(root, server)
        self.host.send()
        self.host.load()
        self.answers = Answers(root / "answers")
        self.answers.folder.mkdir()
        self.team = server.connect(self.host.names["nominative"], "eds_reidentification")
        self.who = self.host.deposit.rows(PATIENT)[0][WHO]

    def asks(self, what: Claim, *who: str) -> int:
        """Recorded by one, accepted by another, looked up and carried out by the first."""
        people = [Named(HOSPITAL, one) for one in who or (self.who,)]
        number = claim(self.team, self.host.keys, people, what)
        decide(self.team, DECIDES, number, accepted=True)
        consult(self.team, self.host.keys, ASKS, number)
        carry_out(self.team, self.host.keys, ASKS, number)
        return number

    def run(self, connect: Connect | None = None, at: datetime = NOW) -> list[str]:
        return [said.text for said in self.said(connect, at)]

    def said(self, connect: Connect | None = None, at: datetime = NOW) -> list[Said]:
        dictionary = self.host.deposit.dictionary
        places = self.host.door.places
        return list(
            answer_rights(
                places, self.answers, dictionary, connect or self.host.connect, lambda: at
            )
        )

    def read(self, number: int) -> Answer:
        answer = self.answers.read(number)
        assert answer is not None
        return answer

    def exercise(self, number: int) -> Exercise:
        held = request(self.team, number).exercise
        assert held is not None
        return held

    def later(self, after: timedelta) -> None:
        with self.host.server.connect(self.host.names["nominative"]) as owner:
            owner.execute(
                "update correspondence.request set recorded_at = recorded_at - %(after)s, "
                "decided_at = decided_at - %(after)s, open_until = open_until - %(after)s",
                {"after": after},
            )

    def held(self, but: str | None = None) -> Held:
        """How many rows each table has, or would have without someone's."""
        with (
            self.host.server.connect(self.host.names["nominative"]) as nominative,
            self.host.server.connect(self.host.names["warehouse"]) as warehouse,
        ):
            mark = self.host.keys.mark("person", HOSPITAL, but) if but else b""
            found = ask(
                nominative, "select pseudonym from correspondence.person where mark = %s", mark
            )
            theirs = ask(
                warehouse,
                "select person_id from core.person where pseudonym = any(%s)",
                [pseudonym for (pseudonym,) in found],
            )
            people = [number for (number,) in theirs]
            return Held(
                *(
                    {
                        table: int(
                            warehouse.execute(
                                SQL("select count(*) from {} where {} <> all(%s)").format(
                                    Identifier(schema, table), Identifier(column)
                                ),
                                [people],
                            ).fetchall()[0][0]
                        )
                        for table, column in ask(
                            warehouse,
                            "select table_name::text, column_name::text "
                            "from information_schema.columns "
                            "where table_schema = %s and column_name = any(%s)",
                            schema,
                            ["patient_id", "person_id"],
                        )
                    }
                    for schema in ("core", "omop")
                )
            )

    def known(self, who: str) -> tuple[int, int]:
        """How many people of this number, or all those it left, each zone has."""
        with (
            self.host.server.connect(self.host.names["nominative"]) as nominative,
            self.host.server.connect(self.host.names["warehouse"]) as warehouse,
        ):
            mark = self.host.keys.mark("person", HOSPITAL, who)
            held = ask(nominative, "select 1 from correspondence.person where mark = %s", mark)
            return len(held), int(ask(warehouse, "select count(*) from core.person")[0][0])


@pytest.fixture
def office(server: Server, tmp_path: Path) -> Office:
    return Office(tmp_path, server)


def test_someone_who_asks_for_their_data_has_a_copy_made(office: Office) -> None:
    number = office.asks(Claim.ACCESS)
    assert office.exercise(number).done_at is None
    (said,) = office.run()
    answer = office.read(number)
    rows = list(answer.rows)
    # How many rows there are would say how much care they had.
    assert said == f"request {number}: a copy about 1 people is ready"
    assert answer.made_at == NOW
    (held,) = answer.people
    assert sum(held.rows.values()) == len(rows) > 0
    (person,) = consult(office.team, office.host.keys, ASKS, number)
    assert held.pseudonym == person.pseudonym
    done = office.exercise(number)
    assert (done.people, done.done_at is not None) == (1, True)
    # The team's door reads it, and nobody else.
    mode = (office.answers.folder / f"{number}.jsonl").stat().st_mode
    assert stat.S_IMODE(mode) == 0o640
    # Done once: the next minute has nothing to say.
    assert office.run() == []


def test_a_copy_names_nobody(office: Office) -> None:
    """The service that makes it knows pseudonyms alone; the door knows who they are."""
    number = office.asks(Claim.ACCESS)
    office.run()
    written = (office.answers.folder / f"{number}.jsonl").read_text(encoding="utf-8")
    patient = office.host.deposit.rows(PATIENT)[0]
    for name in (WHO, "nom", "prenom", "ins", "date_naissance"):
        assert not patient[name] or f'"{patient[name]}"' not in written


def test_the_warehouse_is_asked_by_pseudonym_alone(
    office: Office, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Neither a copy nor leaving takes there a number, a name or a key."""
    asked: list[str] = []

    class Told(psycopg.Cursor[Any]):
        def execute(self, query: Any, params: Any = None, **options: Any) -> Any:
            asked.append(f"{query} {params}")
            return super().execute(query, params, **options)

    class ToldByParts(psycopg.ServerCursor[Any]):
        def execute(self, query: Any, params: Any = None, **options: Any) -> Any:
            asked.append(f"by parts: {query} {params}")
            return super().execute(query, params, **options)

    def told(zone: str) -> Connection:
        connection = office.host.connect(zone)
        if zone == "warehouse":
            connection.cursor_factory = Told
            connection.server_cursor_factory = ToldByParts
        return connection

    patients = office.host.deposit.rows(PATIENT)
    for what, patient in ((Claim.ACCESS, patients[0]), (Claim.ERASURE, patients[1])):
        number = claim(office.team, office.host.keys, [Named(HOSPITAL, patient[WHO])], what)
        decide(office.team, DECIDES, number, accepted=True)
        (person,) = consult(office.team, office.host.keys, ASKS, number)
        carry_out(office.team, office.host.keys, ASKS, number)
        asked.clear()
        assert len(office.run(told)) == 1
        # The rows of a copy are read by parts: what is asked then is seen too.
        assert any(one.startswith("by parts") for one in asked) is (what is Claim.ACCESS)
        said = " ".join(asked)
        assert person.pseudonym in said or repr(bytes.fromhex(person.pseudonym)) in said
        for name in (WHO, "nom", "ins"):
            assert not patient[name] or patient[name] not in said


def test_a_copy_goes_with_its_request(office: Office) -> None:
    number = office.asks(Claim.ACCESS)
    office.run()
    office.later(timedelta(days=7))
    assert office.run() == [f"request {number} is closed: the copy made for it is destroyed"]
    assert office.answers.requests() == frozenset()
    assert office.answers.read(number) is None
    assert office.run() == []


def test_a_copy_lost_with_the_hosts_memory_is_made_again(office: Office) -> None:
    number = office.asks(Claim.ACCESS)
    office.run()
    first = office.exercise(number)
    office.answers.drop(number)
    assert len(office.run()) == 1
    assert office.answers.requests() == {number}
    # It was answered the first time.
    assert office.exercise(number) == first


def test_someone_the_warehouse_does_not_know_is_told_so(office: Office) -> None:
    number = office.asks(Claim.ACCESS, "IPP-UNKNOWN")
    assert office.run() == [f"request {number}: a copy about 0 people is ready"]
    assert office.read(number).people == ()
    assert office.exercise(number).people == 0


def test_whoever_asks_to_leave_is_in_neither_zone_and_does_not_come_back(office: Office) -> None:
    _, everyone = office.known(office.who)
    others = office.held(but=office.who)
    number = office.asks(Claim.ERASURE)
    assert office.run() == [f"request {number}: whom it names is in the warehouse no more"]
    assert office.known(office.who) == (0, everyone - 1)
    done = office.exercise(number)
    assert (done.people, done.done_at is not None) == (1, True)
    assert office.run() == []
    # In no table of the warehouse, whether it keeps it or shows it.
    assert office.held() == others
    # Nothing of their stays is left beside them.
    with (
        office.host.server.connect(office.host.names["nominative"]) as nominative,
        office.host.server.connect(office.host.names["warehouse"]) as warehouse,
    ):
        ours = ask(nominative, "select pseudonym from correspondence.stay order by 1")
        assert ours == ask(warehouse, "select pseudonym from core.stay order by 1") != []
    # Their hospital goes on speaking of them.
    office.host.send(named(7), "20261130-7")
    office.host.load()
    assert office.known(office.who) == (0, everyone - 1)


def test_whoever_asks_to_be_used_no_more_is_kept_and_shown_to_nobody(office: Office) -> None:
    """In `core`, and in none of the tables that studies read, whatever is deposited after."""
    before = office.held()
    others = office.held(but=office.who)
    assert all(before.kept[table] >= others.kept[table] for table in before.kept)
    number = office.asks(Claim.RESTRICTION)
    assert office.run() == [
        f"request {number}: whom it names is kept in the warehouse, and shown to nobody"
    ]
    withheld = office.held()
    assert withheld.kept == before.kept
    assert withheld.shown == others.shown != before.shown
    assert office.exercise(number).done_at is not None
    assert office.run() == []
    # Their hospital goes on speaking of them, and the night goes by.
    office.host.send(named(7), "20261130-7")
    office.host.load()
    night(office.host)
    assert office.held() == withheld
    # They are still given a copy of all there is about them.
    office.run()
    copied = office.asks(Claim.ACCESS)
    office.run()
    assert sum(1 for _ in office.read(copied).rows) > 0
    lifted = office.asks(Claim.RESTRICTION_END)
    assert office.run() == [f"request {lifted}: whom it names is shown in the warehouse again"]
    assert office.held() == before


def test_whoever_is_restricted_before_any_deposit_is_shown_to_nobody(
    server: Server, tmp_path: Path
) -> None:
    """The word waits for them: they are withheld from the first deposit that names them."""
    office = Office(tmp_path, server)
    late = office.host.deposit.rows(PATIENT)[0] | {WHO: "IPP-LATE"}
    office.asks(Claim.RESTRICTION, "IPP-LATE")
    office.run()
    before = office.held()

    def joined(deposit: Deposit) -> None:
        named(7)(deposit)
        deposit.write(PATIENT, [*deposit.rows(PATIENT), late])

    office.host.send(joined, "20261130-7")
    office.host.load()
    after = office.held()
    assert after.kept["patient"] == before.kept["patient"] + 1
    assert after.shown == before.shown


@pytest.mark.parametrize("what", [Claim.RESTRICTION, Claim.RESTRICTION_END])
def test_whoever_left_is_not_shown_again_when_someone_else_is_answered(
    office: Office, what: Claim
) -> None:
    """Restricted, then gone from the first zone when the second stopped answering.

    The first zone no longer says they are restricted: that is not a reason
    to show them.
    """
    other = office.host.deposit.rows(PATIENT)[1][WHO]
    others = office.held(but=office.who)
    office.asks(Claim.RESTRICTION)
    office.run()
    with office.host.server.connect(office.host.names["nominative"]) as nominative:
        mark = office.host.keys.mark("person", HOSPITAL, office.who)
        ((pseudonym,),) = ask(
            nominative, "select pseudonym from correspondence.person where mark = %s", mark
        )
        assert leave(nominative, [Pseudonym(pseudonym.hex())]) == 1
    number = office.asks(what, other)
    (said,) = office.run()
    assert said.startswith(f"request {number}: ")
    held = office.held()
    assert held.kept == others.kept
    assert all(held.shown[table] <= others.shown[table] for table in held.shown)
    with office.host.server.connect(office.host.names["warehouse"]) as warehouse:
        listed = ask(warehouse, "select pseudonym from core.withheld")
    assert (pseudonym,) not in listed


@pytest.mark.parametrize("what", [Claim.ERASURE, Claim.RESTRICTION, Claim.RESTRICTION_END])
def test_a_register_brought_back_says_what_to_record_again(office: Office, what: Claim) -> None:
    """From a backup older than the request: the night fails until as many are recorded."""
    office.asks(Claim.ACCESS)
    office.asks(Claim.RESTRICTION)
    office.run()
    assert not any(said.failed for said in night(office.host))
    office.asks(what)
    office.run()
    with office.host.server.connect(office.host.names["nominative"]) as nominative:
        nominative.execute(
            "delete from correspondence.opposition "
            "where source = 'request ' || (select max(number) from correspondence.request)"
        )
        nominative.execute(
            "delete from correspondence.exercise "
            "where request = (select max(number) from correspondence.request)"
        )
    for _ in range(2):
        (told,) = [said for said in night(office.host) if said.failed]
        assert told.text.startswith("1 requests to leave the warehouse, or on the use")
        assert "Record again what was asked since that backup" in told.text
    office.asks(Claim.ACCESS)
    office.run()
    assert any(said.failed for said in night(office.host))
    office.asks(what)
    office.run()
    assert not any(said.failed for said in night(office.host))


def test_a_register_brought_back_shows_nobody_again(office: Office) -> None:
    """From a backup older than the request: they stay restricted all the same."""
    office.asks(Claim.RESTRICTION)
    office.run()
    withheld = office.held()
    with office.host.server.connect(office.host.names["nominative"]) as nominative:
        nominative.execute("truncate correspondence.opposition")
    night(office.host)
    assert office.held() == withheld
    office.host.send(named(7), "20261130-7")
    office.host.load()
    assert office.held().shown == withheld.shown
    # Recorded again, it can be lifted as any other.
    office.asks(Claim.RESTRICTION)
    office.run()
    before = office.held()
    office.asks(Claim.RESTRICTION_END)
    office.run()
    after = office.held()
    assert after.kept == before.kept
    assert after.shown["person"] == before.shown["person"] + 1


def test_a_warehouse_brought_back_withholds_again(office: Office) -> None:
    """From a backup older than the request: the night is told, and nobody has to ask."""
    before = office.held()
    office.asks(Claim.RESTRICTION)
    office.run()
    withheld = office.held()
    with office.host.server.connect(office.host.names["warehouse"]) as warehouse:
        warehouse.execute("truncate core.withheld")
        rebuild(warehouse)
    assert office.held() == before
    night(office.host)
    assert office.held() == withheld


def test_leaving_is_finished_by_the_next_run(office: Office) -> None:
    """Forgotten in one zone when the other stops answering: it is not said to be done."""
    _, everyone = office.known(office.who)
    number = office.asks(Claim.ERASURE)

    def halfway(zone: str) -> Connection:
        connection = office.host.connect(zone)
        if zone == "warehouse":
            connection.execute("set lock_timeout = '100ms'")
        return connection

    with office.host.server.connect(office.host.names["warehouse"]) as another:
        another.execute("select pg_advisory_lock(%s)", [LOCK])
        (said,) = office.said(halfway)
    assert said.failed
    assert said.text.startswith("people's rights are not answered: the database answered 55P03")
    assert office.exercise(number).done_at is None
    assert office.known(office.who) == (0, everyone)
    # Even once the request is closed, and no longer says whom it was about.
    office.later(timedelta(days=7))
    with office.host.connect("nominative") as nominative:
        close_requests(nominative)
    assert office.run() == [f"request {number}: whom it names is in the warehouse no more"]
    assert office.known(office.who) == (0, everyone - 1)


def test_nothing_is_done_while_a_deposit_is_loaded(
    office: Office, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(rights, "LONGEST_WAIT", timedelta(0))
    number = office.asks(Claim.ERASURE)
    reads = office.asks(Claim.ACCESS, office.host.deposit.rows(PATIENT)[1][WHO])
    with alone(office.host.door.places):
        waits, copied = office.said()
    assert waits == Said(
        "people's rights wait for the next run: another run is at work on what was deposited"
    )
    assert office.exercise(number).done_at is None
    # A copy changes nothing: neither it nor the deposit waits for the other.
    assert copied == Said(f"request {reads}: a copy about 1 people is ready")
    assert len(office.run()) == 1


def test_a_copy_is_whole_or_is_not_there(office: Office, monkeypatch: pytest.MonkeyPatch) -> None:
    number = office.asks(Claim.ACCESS)

    def full(*_: object, **__: object) -> None:
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as patched:
        patched.setattr(Path, "replace", full)
        (said,) = office.said()
    assert said == Said(f"request {number} is not answered: No space left on device", failed=True)
    assert office.answers.requests() == frozenset()
    assert office.exercise(number).done_at is None
    # Each try reads everything again: it is not tried every minute.
    assert office.run(at=NOW + timedelta(minutes=59)) == []
    assert len(office.run(at=NOW + timedelta(hours=1))) == 1
    assert [path.name for path in office.answers.folder.iterdir()] == [f"{number}.jsonl"]


def test_what_a_run_cut_short_left_is_destroyed(office: Office) -> None:
    """A machine that stops, or a run that is stopped, destroys nothing behind it."""
    number = office.asks(Claim.ACCESS)
    (office.answers.folder / f".{number}.new").write_text("half a copy", encoding="utf-8")
    (office.answers.folder / ".99.new").write_text("half of another", encoding="utf-8")
    office.answers.failed(number, NOW - timedelta(days=1))
    office.answers.failed(99, NOW)
    assert office.run(at=NOW - timedelta(hours=23, minutes=30)) == []
    assert [path.name for path in office.answers.folder.iterdir()] == [f".{number}.failed"]
    office.later(timedelta(days=7))
    assert office.run() == []
    assert list(office.answers.folder.iterdir()) == []


def test_copies_leave_room_for_what_else_is_in_memory(
    office: Office, monkeypatch: pytest.MonkeyPatch
) -> None:
    number = office.asks(Claim.ACCESS)
    with monkeypatch.context() as patched:
        patched.setattr(answers, "LEFT_FREE", 2**63)
        (said,) = office.said()
    assert said == Said(f"request {number} is not answered: No room left for a copy", failed=True)
    assert office.answers.requests() == frozenset()


def test_a_copy_that_was_made_and_not_written_down_is_written_down_after(office: Office) -> None:
    """It is there for the team, and the register would say that nobody was answered."""
    number, asked = office.asks(Claim.ACCESS), []

    def once(zone: str) -> Connection:
        asked.append(zone)
        if asked.count("nominative") > 1:
            raise psycopg.OperationalError("connection refused")
        return office.host.connect(zone)

    (said,) = office.said(once)
    assert said.failed
    made = office.answers.folder / f"{number}.jsonl"
    before = made.stat().st_ino
    assert office.exercise(number).done_at is None
    assert office.run() == [f"request {number}: a copy about 1 people is ready"]
    assert office.exercise(number).done_at is not None
    assert made.stat().st_ino == before
    assert office.run() == []


def test_a_database_that_does_not_answer_is_said_and_nothing_is_lost(office: Office) -> None:
    number = office.asks(Claim.ACCESS)

    def away(zone: str) -> Connection:
        raise psycopg.OperationalError("connection refused")

    (said,) = office.said(away)
    assert said == Said("people's rights are not answered: connection refused", failed=True)
    assert len(office.run()) == 1
    assert office.answers.requests() == {number}


def test_a_copy_too_large_for_the_hosts_memory_keeps_nobody_else_waiting(
    office: Office, monkeypatch: pytest.MonkeyPatch
) -> None:
    large, small = office.asks(Claim.ACCESS), office.asks(Claim.ACCESS)
    write = Answers.write

    def bounded(answers: Answers, request: int, made_at: datetime, copy: Copy) -> None:
        if request == large:
            raise OSError(27, "File too large")
        write(answers, request, made_at, copy)

    monkeypatch.setattr(Answers, "write", bounded)
    failed, done = office.said()
    assert failed == Said(f"request {large} is not answered: File too large", failed=True)
    assert done.text.startswith(f"request {small}: ")
    assert office.answers.requests() == {small}


def test_a_copy_another_version_wrote_is_made_again(office: Office) -> None:
    """Its columns may have changed places: a value would be read under another's name."""
    number = office.asks(Claim.ACCESS)
    office.run()
    path = office.answers.folder / f"{number}.jsonl"
    written = path.read_text(encoding="utf-8")
    path.write_text(written.replace('"sexe", ', "", 1), encoding="utf-8")
    assert office.answers.read(number) is None
    assert office.answers.people(number) is None
    assert len(office.run()) == 1
    assert path.read_text(encoding="utf-8") == written


def test_several_requests_are_answered_at_once(office: Office) -> None:
    other = office.host.deposit.rows(PATIENT)[1][WHO]
    leaves, reads = office.asks(Claim.ERASURE), office.asks(Claim.ACCESS, other)
    said = office.run()
    assert said[0] == f"request {leaves}: whom it names is in the warehouse no more"
    assert said[1].startswith(f"request {reads}: ")


def test_a_copy_about_who_left_goes_even_if_the_next_cannot_be_made(
    office: Office, monkeypatch: pytest.MonkeyPatch
) -> None:
    both = office.asks(Claim.ACCESS, office.who, office.host.deposit.rows(PATIENT)[1][WHO])
    office.run()
    office.asks(Claim.ERASURE)
    office.run()
    monkeypatch.setattr(answers, "LEFT_FREE", 2**63)
    (said,) = office.said()
    assert said.failed
    assert both not in office.answers.requests()


def test_whoever_leaves_is_taken_out_of_the_copies_already_made(office: Office) -> None:
    other = office.host.deposit.rows(PATIENT)[1][WHO]
    both = office.asks(Claim.ACCESS, office.who, other)
    office.run()
    assert len(office.read(both).people) == 2
    leaves = office.asks(Claim.ERASURE, other)
    assert office.run() == [f"request {leaves}: whom it names is in the warehouse no more"]
    (said,) = office.run()
    assert said.startswith(f"request {both}: ")
    (left,) = office.read(both).people
    (person,) = consult(office.team, office.host.keys, ASKS, both)
    assert left.pseudonym == person.pseudonym
