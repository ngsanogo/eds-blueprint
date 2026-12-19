"""Each minute, a workspace is brought back to what its site declares."""

from __future__ import annotations

import secrets
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager, closing
from datetime import date, timedelta
from functools import partial
from itertools import count
from typing import Any, LiteralString
from uuid import uuid4

import psycopg
import pytest
from psycopg import Connection, connect
from psycopg.sql import SQL, Identifier, Literal

from eds.database import DATABASES, prepare
from eds.projects import spaces
from eds.projects.copying import _Copier
from eds.projects.keeping import _Keeper, keep
from tests.databases import ask, waits
from tests.projects.conftest import TODAY, Site, at, declare, project

LATER = TODAY + timedelta(days=1)
ENDED = date(2026, 5, 3)
REFUSED = {"reference": "AVIS-2", "given_on": date(2026, 4, 1), "favourable": False}


def _texts(site: Site, declared: object, today: date = TODAY) -> list[str]:
    said = site.keep(declared, today)  # type: ignore[arg-type]
    assert not [line for line in said if line.failed], said
    return [line.text for line in said]


def test_a_project_opens_with_its_members_and_says_so_once(site: Site) -> None:
    declared = declare(project(members=[{"id": "ada"}, {"id": "lea-b@example.org"}]))
    assert _texts(site, declared) == [
        "`cardio`: opened on the opinion AVIS-1, until 2027-06-01",
        "`cardio`: `ada` is let in",
        "`cardio`: `lea-b@example.org` is let in",
    ]
    assert _texts(site, declared) == []
    longer = declare(project(ends_on=date(2028, 1, 1), members=[{"id": "ada"}]))
    assert _texts(site, longer) == [
        "`cardio`: on the opinion AVIS-1, until 2028-01-01",
        "`cardio`: `lea-b@example.org` is no longer let in",
    ]


@pytest.mark.parametrize(
    "never", [project(opinion=REFUSED), project(ends_on=ENDED)], ids=["refused", "ended"]
)
def test_a_project_without_a_favourable_opinion_or_past_its_end_is_not_opened(
    site: Site, never: dict[str, object]
) -> None:
    site.person(1)
    site.run(declare(never))
    assert ask(site.owner, "select from project.project") == []
    assert spaces.held(site.administrator) == {}


@pytest.mark.parametrize(
    "over", [project(opinion=REFUSED), project(ends_on=ENDED)], ids=["refused", "ended"]
)
def test_a_project_that_is_over_leaves_nothing_behind(site: Site, over: dict[str, object]) -> None:
    """Neither its data, nor its accounts, nor who was who in it; that it was there stays."""
    site.person(1)
    site.stay(10, 1)
    site.run(declare(project(tables={"visit_occurrence": []}), project("neuro")))
    assert _texts(site, declare(over, project("neuro"))) == [
        "`cardio`: it is over",
        "`cardio`: `ada` is no longer let in",
        "`cardio`: its workspace is closed",
        "`cardio`: who was who in it is forgotten",
    ]
    assert spaces.held(site.administrator).keys() == {"neuro"}
    # Read from the server itself: an account left behind would not be found by its project.
    assert ask(
        site.administrator,
        "select rolname::text from pg_roles where rolname ~ '^eds_[pm]_' order by 1",
    ) == [("eds_m_neuro/ada",), ("eds_p_neuro",)]
    assert ask(
        site.administrator, "select nspname::text from pg_namespace where nspname ~ '^(s|n|gone)_'"
    ) == [("s_neuro",)]
    assert ask(
        site.owner,
        "select slug, closed_at is not null, (select count(*) from project.person "
        "where person.project_id = project.project_id), (select count(*) from project.visit "
        "where visit.project_id = project.project_id) from project.project order by slug",
    ) == [("cardio", True, 0, 0), ("neuro", False, 1, 0)]
    assert site.read("select count(*) from person", "neuro") == [(1,)]


def test_a_project_declared_again_after_its_end_is_another(site: Site) -> None:
    site.person(1)
    site.run(declare(project(cohort=True)))
    (_, before) = site.known()[1]
    site.run(declare(project(cohort=True, ends_on=ENDED)))
    site.run(declare(project(cohort=True, members=[{"id": "bea"}])))
    assert site.known()[1][1] != before
    # Who was a member of the first is nobody in the second.
    assert spaces.held(site.administrator)["cardio"].members == {"bea"}


def test_a_project_left_out_of_the_file_is_shut_and_found_again_as_it_was(site: Site) -> None:
    """It may be a mistake, and the numbers of a cohort cannot be drawn again."""
    for number in (1, 2):
        site.person(number)
    declared = declare(project(cohort=True))
    site.run(declared)
    before = site.known()
    assert _texts(site, declare()) == [
        "`cardio`: no longer declared: the numbers drawn for it are kept to 2027-06-01",
        "`cardio`: `ada` is no longer let in",
        "`cardio`: its workspace is closed",
    ]
    assert spaces.held(site.administrator) == {}
    assert _texts(site, declare()) == []
    site.run(declared)
    assert site.known() == before
    assert site.read("select count(*) from person") == [(2,)]
    # They are kept until the last day that was declared for it, and no longer.
    site.keep(declare())
    assert "who was who in it is forgotten" in "".join(_texts(site, declare(), date(2027, 6, 2)))
    assert ask(site.owner, "select from project.person") == []


def test_leaving_the_file_does_not_let_a_project_gain_people(site: Site) -> None:
    site.person(1)
    declared = declare(project())
    site.run(declared)
    site.keep(declare())
    site.person(2)
    site.run(declared)
    assert set(site.known()) == {1}


def test_a_member_is_shut_out_the_day_after_theirs_or_once_off_the_list(site: Site) -> None:
    site.person(1)
    declared = declare(project(members=[{"id": "ada"}, {"id": "bea", "until": TODAY}]))
    site.run(declared)
    assert site.read("select count(*) from person", member="bea") == [(1,)]
    assert _texts(site, declared, LATER) == ["`cardio`: `bea` is no longer let in"]
    assert _texts(site, declare(project(members=[])), LATER) == [
        "`cardio`: `ada` is no longer let in"
    ]
    for member in ("ada", "bea"):
        with pytest.raises(psycopg.errors.InvalidParameterValue, match="does not exist"):
            site.read("select count(*) from person", member=member)


def _opens_sessions(site: Site, account: str = "eds_m_cardio/ada") -> Callable[[], Connection]:
    """Lets someone sign in as on a site, with sessions of their own rather than the server's."""
    password = secrets.token_urlsafe(16)
    site.administrator.execute(
        SQL("alter role {} login password {}").format(Identifier(account), Literal(password))
    )
    site.administrator.execute(
        SQL("grant connect, temporary on database {} to public").format(Identifier(site.names[1]))
    )
    return partial(
        connect,
        host=site.server.host,
        port=site.server.port,
        user=account,
        password=password,
        dbname=site.names[1],
        autocommit=True,
    )


def test_a_session_that_was_open_ends_with_its_members_right(site: Site) -> None:
    """Or what it had put aside would go on being read."""
    site.person(1)
    site.run(declare(project()))
    with _opens_sessions(site)() as session:
        session.execute("create temp table aside as select * from person")
        # What a member made of it does not keep them in.
        assert not [line for line in site.keep(declare(project(members=[]))) if line.failed]
        with pytest.raises(psycopg.OperationalError):
            session.execute("select * from aside")
    assert ask(site.administrator, "select from pg_roles where rolname ^@ 'eds_m_'") == []


def test_whoever_signs_in_while_they_are_shut_out_reads_nothing_and_is_put_out(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Their right has ended by the time their sessions do."""
    site.person(1)
    site.run(declare(project()))
    opens, remove, late = _opens_sessions(site), spaces.remove, []

    def meanwhile(workspace: Connection, slug: str, member: str) -> bool:
        late.append(opens())
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            late[0].execute("select * from s_cardio.person")
        return remove(workspace, slug, member)

    monkeypatch.setattr(spaces, "remove", meanwhile)
    _texts(site, declare(project(members=[])))
    with late[0] as session, pytest.raises(psycopg.OperationalError):
        session.execute("select 1")
    assert ask(site.administrator, "select from pg_roles where rolname ^@ 'eds_m_'") == []


def test_what_a_member_does_to_their_own_account_does_not_keep_them_in(site: Site) -> None:
    """In a transaction left open, it would keep anyone else from changing that account."""
    site.person(1)
    site.run(declare(project(), project("neuro", members=[{"id": "ada"}, {"id": "bea"}])))
    site.workspace.execute("set lock_timeout = '2s'")
    with closing(_opens_sessions(site)()) as session:
        session.execute("begin")
        session.execute("alter role current_user password 'another'")
        declared = declare(project(members=[]), project("neuro", members=[{"id": "ada"}]))
        assert _texts(site, declared) == [
            "`cardio`: `ada` is no longer let in",
            "`neuro`: `bea` is no longer let in",
        ]
    assert ask(
        site.administrator, "select rolname::text from pg_roles where rolname ^@ 'eds_m_'"
    ) == [("eds_m_neuro/ada",)]


def test_no_account_but_its_members_and_who_copies_reads_a_project(site: Site) -> None:
    """Not even the one that makes and removes the others."""
    site.run(declare(project(), project("neuro")))
    readers = (
        "select rolname::text from pg_roles where not rolsuper and rolname !~ '^pg_' "
        "and has_schema_privilege(oid, 's_cardio', 'usage') order by 1"
    )
    assert ask(site.administrator, readers) == [
        ("eds_extraction",), ("eds_m_cardio/ada",), ("eds_p_cardio",),
    ]  # fmt: skip
    # An account that could not be removed lends its rights to nobody once it is let in again.
    site.administrator.execute('create schema aside authorization "eds_m_cardio/ada"')
    site.keep(declare(project(members=[]), project("neuro")))
    site.keep(declare(project(), project("neuro")))
    assert len(ask(site.administrator, readers)) == 3
    site.administrator.execute("drop schema aside")


def test_a_member_takes_no_lock_that_others_need_nor_every_session(site: Site) -> None:
    site.run(declare(project()))
    for question in (
        "select pg_advisory_lock(8421001)",
        "select pg_try_advisory_lock_shared(1, 2)",
        "select pg_advisory_xact_lock(1)",
    ):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            site.read(question)
    opens, held = _opens_sessions(site), []
    try:
        with pytest.raises(psycopg.OperationalError, match="too many connections"):
            for _ in range(6):
                held.append(opens())
    finally:
        for session in held:
            session.close()
    assert len(held) == 5
    # The deployment still finds its way.
    assert prepare(site.server.connect, DATABASES["workspaces"]._replace(name=site.names[1])) == ()


def test_a_session_sees_one_project_whoever_opens_it(site: Site) -> None:
    """Someone who works on two has an account in each, and neither reads the other."""
    site.person(1)
    site.run(declare(project(), project("neuro")))
    for slug, other in (("cardio", "neuro"), ("neuro", "cardio")):
        assert site.read("select count(*) from person", slug) == [(1,)]
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            site.read(f"select count(*) from s_{other}.person", slug)  # noqa: S608 - two names above
        for question in (
            "insert into person (person_id) values (9)",
            "create table mine ()",
            "select * from study.space",
            "select study.admit('cardio', 'me')",
            f'set role "eds_m_{other}/ada"',
            f"set role eds_p_{other}",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                site.read(question, slug)


def test_what_a_member_asks_is_written_down_and_they_cannot_say_otherwise(site: Site) -> None:
    site.run(declare(project()))
    ((settings,),) = ask(
        site.administrator, "select rolconfig from pg_roles where rolname = 'eds_m_cardio/ada'"
    )
    assert "pgaudit.log=read, write" in settings
    # Without the library, the server knows no such setting: the right to it is what is seen.
    assert ask(
        site.administrator,
        "select has_parameter_privilege('eds_m_cardio/ada', 'pgaudit.log', 'set')",
    ) == [(False,)]


def test_whoever_leaves_the_warehouse_leaves_every_workspace(site: Site) -> None:
    """Forgotten or withheld, and with no copy made meanwhile."""
    for number in (1, 2, 3):
        site.person(number)
        site.stay(10 + number, number)
        site.weigh(20 + number, number, 10 + number, 60)
    tables: dict[str, list[str]] = {"visit_occurrence": [], "measurement": []}
    declared = declare(
        project(tables=tables, cohort=True), project("neuro", tables=tables), project("old")
    )
    site.run(declared)
    site.forget(1)
    site.withhold(2)
    assert _texts(site, declared) == [
        f"`{slug}`: 2 of its people are no longer in its workspace"
        for slug in ("cardio", "neuro", "old")
    ]
    for slug in ("cardio", "neuro"):
        for table in ("person", *tables):
            assert site.read(f"select person_id from {table}", slug) == [  # noqa: S608
                (site.known(slug)[3][0],)
            ]
    assert _texts(site, declared) == []


def test_what_cannot_be_done_for_one_project_is_still_done_for_the_others(site: Site) -> None:
    """And what is left undone gives nobody anything to read."""
    site.person(1)
    site.person(2)
    site.run(declare(project(), project("neuro")))
    for lent in ("eds_m_cardio/ada", "eds_p_cardio"):
        site.administrator.execute(
            SQL("create schema {} authorization {}").format(
                Identifier(f"lent to {lent}"), Identifier(lent)
            )
        )
    site.forget(1)
    declared = declare(project(ends_on=ENDED), project("neuro", members=[{"id": "bea"}]))
    for _ in range(2):
        said = site.keep(declared)
        assert [line for line in said if line.failed] == [
            ("`cardio`: not kept to what is declared: 2BP01", True)
        ]
    assert set(site.known("neuro")) == {1, 2} and site.known() == {}
    assert site.read("select count(*) from person", "neuro", "bea") == [(1,)]
    assert spaces.held(site.administrator)["cardio"] == spaces.NOTHING
    assert ask(
        site.administrator,
        "select rolcanlogin, pg_has_role(oid, 'eds_p_cardio', 'usage') from pg_roles "
        "where rolname = 'eds_m_cardio/ada'",
    ) == [(False, False)]
    for lent in ("eds_m_cardio/ada", "eds_p_cardio"):
        site.administrator.execute(SQL("drop schema {}").format(Identifier(f"lent to {lent}")))
    site.administrator.execute('drop role "eds_m_cardio/ada"')


@pytest.mark.parametrize("cohort", [True, False], ids=["cohort", "no cohort"])
def test_whoever_left_is_taken_out_even_when_a_copy_fails_after_choosing(
    site: Site, monkeypatch: pytest.MonkeyPatch, *, cohort: bool
) -> None:
    """Their number is not forgotten while a workspace may hold it, not even one brought back."""
    for number in (1, 2):
        site.person(number)
        site.stay(10 + number, number)
    declared = declare(project(cohort=cohort, tables={"visit_occurrence": []}))
    site.run(declared)
    gone, _ = site.known()[2]
    rows = [row for row in site.read("select * from person") if row[0] == gone]
    site.forget(2)

    def refused(copier: _Copier, _table: str, _until: date | None) -> tuple[int, list[str]]:
        copier.workspace.execute("select 1 / 0")
        raise AssertionError

    with monkeypatch.context() as patched:
        patched.setattr(_Copier, "_fill", refused)
        (said,) = site.copy(declared, at(LATER))
        assert said.failed
    assert _texts(site, declared) == ["`cardio`: 1 of its people are no longer in its workspace"]
    for table in ("person", "visit_occurrence"):
        assert (gone,) not in site.read(f"select person_id from {table}")  # noqa: S608 - named above
    # The workspaces' backup of that night still had them, in the same copy.
    site.workspace.cursor().executemany(
        SQL("insert into s_cardio.person values ({})").format(
            SQL(", ").join([SQL("%s")] * len(rows[0]))
        ),
        rows,
    )
    assert len(_texts(site, declared)) == 1
    assert (gone,) not in site.read("select person_id from person")
    # Once a copy without them has been given, nothing says who they were.
    site.run(declared, at(LATER))
    assert set(site.known()) == {1}


def test_whoever_leaves_during_a_long_copy_does_not_wait_for_its_end(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    for number in (1, 2):
        site.person(number)
    declared = declare(project(cohort=True))
    site.run(declared)
    gone, _ = site.known()[2]
    site.forget(2)
    fill, seen = _Copier._fill, []

    def slowly(copier: _Copier, table: str, until: date | None) -> tuple[int, list[str]]:
        with (
            site.server.connect(site.names[0], "eds_projects") as warehouse,
            site.server.connect(site.names[1], "eds_extraction") as workspace,
        ):
            assert not [one for one in keep(warehouse, workspace, declared, TODAY) if one.failed]
        seen.extend(site.read("select person_id from person"))
        return fill(copier, table, until)

    monkeypatch.setattr(_Copier, "_fill", slowly)
    site.copy(declared, at(LATER))
    assert seen and (gone,) not in seen


def test_whoever_left_a_project_that_is_no_cohort_does_not_come_back(site: Site) -> None:
    """Not even between two copies. What the committee allows anew is chosen anew."""
    site.person(1)
    site.person(2)
    declared = declare(project())
    site.run(declared)
    site.withhold(2)
    site.keep(declared)
    site.show(2)
    site.run(declared, at(LATER))
    assert site.read("select count(*) from person") == [(1,)]
    site.run(declare(project(people={"born_from": 1900})), at(LATER))
    assert site.read("select count(*) from person") == [(2,)]


def test_a_file_that_cannot_be_read_keeps_nobody_in(site: Site) -> None:
    """Whoever left goes, and a project past its last day ends; nothing else changes."""
    site.person(1)
    site.person(2)
    site.run(declare(project(ends_on=LATER), project("neuro")))
    site.forget(2)
    assert _texts(site, None) == [
        f"`{slug}`: 1 of its people are no longer in its workspace" for slug in ("cardio", "neuro")
    ]
    assert _texts(site, None) == []
    assert "`cardio`: it is over" in _texts(site, None, LATER + timedelta(days=1))
    assert spaces.held(site.administrator).keys() == {"neuro"}
    assert site.read("select count(*) from person", "neuro") == [(1,)]


def test_without_a_file_what_is_old_or_unknown_is_put_away_all_the_same(site: Site) -> None:
    """Nothing can be copied meanwhile, and nothing would say who must leave."""
    site.person(1)
    site.run(declare(project(), project("neuro"), project("stale")))
    site.administrator.execute(
        "update study.space set copy = gen_random_uuid() where project = 'neuro'"
    )
    # Its end was cut short between the two servers.
    site.owner.execute("update project.project set closed_at = now() where slug = 'cardio'")
    site.owner.execute(
        "update project.project set copied_at = copied_at - interval '8 days' where slug = 'stale'"
    )
    assert _texts(site, None) == [
        "`cardio`: `ada` is no longer let in",
        "`cardio`: its workspace is closed",
        "`neuro`: its data is not the last copy made, and is put away",
        "`stale`: its data is of 2026-04-26, and is put away",
        "`cardio`: who was who in it is forgotten",
    ]
    assert (
        ask(
            site.administrator,
            "select nspname::text from pg_namespace where nspname ~ '^(s|n|gone)_'",
        )
        == []
    )
    assert _texts(site, None) == []


def test_what_cannot_be_asked_keeps_nothing_else_from_being_done(site: Site) -> None:
    site.person(1)
    site.run(declare(project(), project("neuro")))
    site.warehouse.execute("set lock_timeout = '200ms'")
    with site.owner.transaction():
        site.owner.execute("lock table omop.person in access exclusive mode")
        said = site.keep(declare(project(ends_on=ENDED), project("neuro", members=[])))
    assert [line for line in said if line.failed] == [("not kept to what is declared: 55P03", True)]
    assert spaces.held(site.administrator).keys() == {"neuro"}
    assert spaces.held(site.administrator)["neuro"].members == frozenset()


@pytest.mark.parametrize(
    "added",
    [
        ("create table s_cardio.added (who integer references s_cardio.person)",),
        # Heard once the transaction ends, unless it is asked for before.
        (
            "create table s_cardio.added (who integer references s_cardio.person "
            "deferrable initially deferred)",
        ),
        (
            "create table s_cardio.added (who integer)",
            "create function s_cardio.no() returns trigger language plpgsql "
            "as $$ begin raise exception 'no' using errcode = '55000'; end $$",
            "create trigger no before delete on s_cardio.person "
            "for each row execute function s_cardio.no()",
        ),
        # A table like the copy's own, that does not say whose its rows are.
        (
            "create table s_cardio.added (who integer)",
            "alter table s_cardio.added owner to eds_extraction",
        ),
    ],
    ids=["refers to them", "refers to them at the end", "refuses", "does not say whose"],
)
def test_a_table_that_holds_who_left_takes_the_whole_data_away(
    site: Site, added: tuple[LiteralString, ...]
) -> None:
    """What an administrator added to it keeps them there: rather no data than theirs."""
    for number in (1, 2):
        site.person(number)
        site.stay(10 + number, number)
    declared = declare(project(tables={"visit_occurrence": []}))
    site.run(declared)
    for change in added:
        site.administrator.execute(change)
    site.administrator.execute("insert into s_cardio.added select person_id from s_cardio.person")
    site.forget(1)
    assert _texts(site, declared) == [
        "`cardio`: what was added to its data keeps who left in it, and it is put away"
    ]
    with pytest.raises(psycopg.errors.UndefinedTable):
        site.read("select from visit_occurrence")
    assert _texts(site, declared) == []
    site.run(declared)
    assert site.read("select count(*) from visit_occurrence") == [(1,)]


def test_whoever_an_administrator_let_in_is_told_of_each_minute(site: Site) -> None:
    """Were it a member of another project, one session would read both."""
    declared = declare(project(), project("neuro", members=[{"id": "bea"}]))
    site.run(declared)
    site.administrator.execute("create role visitor")
    for account in ("visitor", "eds_m_neuro/bea"):
        site.administrator.execute(SQL("grant eds_p_cardio to {}").format(Identifier(account)))
    try:
        for _ in range(2):
            assert site.keep(declared) == [
                (
                    "`cardio`: read by `eds_m_neuro/bea`, `visitor`, which an administrator let in",
                    True,
                )
            ]
        assert site.keep(None)[0].failed
        # A namesake is none of its members.
        assert spaces.held(site.administrator)["cardio"].members == {"ada"}
    finally:
        site.administrator.execute("drop role visitor")


@pytest.mark.parametrize(
    "let",
    [
        'grant "eds_m_cardio/ada" to "eds_m_neuro/bea"',
        'grant usage on schema s_cardio to "eds_m_neuro/bea"',
        'grant pg_read_all_data to "eds_m_neuro/bea"',
    ],
    ids=["by another account", "by a right of their own", "by a role that reads all"],
)
def test_so_is_whoever_reads_it_by_another_way(site: Site, let: LiteralString) -> None:
    declared = declare(project(), project("neuro", members=[{"id": "bea"}]))
    site.run(declared)
    site.administrator.execute(let)
    assert site.keep(declared) == [
        ("`cardio`: read by `eds_m_neuro/bea`, which an administrator let in", True)
    ]
    site.administrator.execute('drop owned by "eds_m_neuro/bea"')


@pytest.mark.parametrize("how", ["inherit true, set false", "inherit false, set true"])
def test_so_is_whoever_will_read_what_is_not_copied_yet(site: Site, how: LiteralString) -> None:
    declared = declare(project())
    site.keep(declared)
    site.administrator.execute("create role visitor")
    try:
        site.administrator.execute(SQL("grant eds_p_cardio to visitor with {}").format(SQL(how)))
        assert site.keep(declared) == [
            ("`cardio`: read by `visitor`, which an administrator let in", True)
        ]
    finally:
        site.administrator.execute("drop role visitor")


@pytest.mark.parametrize(
    "acting", [(), ("set role eds_p_cardio",)], ids=["theirs", "the project's"]
)
def test_what_a_member_says_of_what_they_will_make_does_not_keep_a_project_open(
    site: Site, acting: tuple[LiteralString, ...]
) -> None:
    """The server takes it for something the account owns, and keeps the account for it."""
    site.person(1)
    site.run(declare(project(), project("neuro")))
    with _opens_sessions(site)() as session:
        for asked in acting:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                session.execute(asked)
        session.rollback()
        session.execute("alter default privileges grant select on tables to public")
        session.commit()
        assert "`cardio`: its workspace is closed" in _texts(site, declare(project("neuro")))
    assert _texts(site, declare(project("neuro"))) == []
    assert spaces.held(site.administrator).keys() == {"neuro"}
    site.administrator.execute('drop owned by "eds_m_cardio/ada"')
    assert _texts(site, declare(project("neuro"))) == []
    assert ask(site.administrator, "select from pg_roles where rolname ^@ 'eds_m_cardio'") == []


def test_an_account_that_cannot_go_and_was_lent_its_rights_is_said_to_read_still(
    site: Site,
) -> None:
    site.run(declare(project()))
    site.administrator.execute('create schema aside authorization "eds_m_cardio/ada"')
    site.administrator.execute('grant eds_p_cardio to "eds_m_cardio/ada"')
    try:
        for _ in range(2):
            (said,) = site.keep(declare(project(members=[])))
            assert said == ("`cardio`: not kept to what is declared: 2BP01", True)
    finally:
        site.administrator.execute("drop schema aside")


def test_what_an_administrator_added_keeps_nobody_in(site: Site) -> None:
    """Neither an account that cannot be removed, nor a table that is not the copy's."""
    site.person(1)
    site.run(declare(project(members=[{"id": "ada"}, {"id": "bea"}])))
    for change in (
        'create role "eds_m_cardio/theirs" nologin',
        'grant eds_p_cardio to "eds_m_cardio/theirs"',
        "create table s_cardio.theirs (person_id integer)",
        'create role "eds_m_cardio/new" nologin',
    ):
        site.administrator.execute(change)
    try:
        site.forget(1)
        said = site.keep(declare(project(members=[{"id": "bea"}, {"id": "new"}])))
        # What an administrator made is theirs to undo, and the service says so each minute.
        assert [line.failed for line in said] == [False, False, True, True]
        assert spaces.held(site.administrator)["cardio"].members == {"bea", "theirs"}
        assert site.read("select count(*) from person", member="bea") == [(0,)]
        site.keep(declare(project(ends_on=ENDED)))
        assert site.known() == {}
        with pytest.raises(psycopg.errors.UndefinedTable):
            site.read("select count(*) from person", member="theirs")
    finally:
        for name in ("theirs", "new"):
            site.administrator.execute(
                SQL("drop role {}").format(Identifier(f"eds_m_cardio/{name}"))
            )


def test_no_member_can_keep_the_services_from_their_work(site: Site) -> None:
    """What they take turns with is a lock that members have no right to."""
    site.person(1)
    declared = declare(project())
    site.run(declared)
    held = ask(
        site.administrator,
        "select bool_or(has_any_column_privilege(account.oid, pg_class.oid, 'select')) "
        "from pg_roles as account cross join pg_class "
        "where rolname ^@ 'eds_' and rolname ~ '^eds_[pm]_' "
        "and relnamespace = 'study'::regnamespace and relkind = 'r'",
    )
    assert held == [(False,)]
    with site.workspace.transaction(), spaces.turn(site.workspace):
        taken = ask(
            site.administrator,
            "select locktype, relation::regclass::text from pg_locks "
            "where mode in ('ShareRowExclusiveLock', 'ExclusiveLock') and pid = any(%s) "
            "and locktype in ('advisory', 'relation')",
            [site.workspace.info.backend_pid],
        )
    assert taken == [("relation", "study.space")]


def test_who_copies_does_not_act_with_the_rights_of_who_makes_the_accounts(site: Site) -> None:
    """It may make temporary types, and the functions it calls name some of the same."""
    with site.server.connect(site.names[1], "eds_extraction") as calls:
        calls.execute("create domain pg_temp.text as pg_catalog.text check (false)")
        calls.execute("select study.open('cardio')")
        calls.execute("select study.admit('cardio', 'ada')")
    assert spaces.held(site.administrator)["cardio"].members == {"ada"}


def test_nothing_goes_from_one_project_to_another_as_a_large_object(site: Site) -> None:
    """Anyone's to make otherwise, they are in no schema, and outlive whoever made them."""
    site.run(declare(project()))
    for question in (
        "select lo_create(0)",
        "select lo_creat(-1)",
        "select lo_from_bytea(0, 'made-up')",
    ):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            site.read(question)


def test_an_account_whose_removal_was_cut_short_is_removed(site: Site) -> None:
    site.run(declare(project()))
    site.workspace.execute("select study.shut_out('cardio', 'ada')")
    site.keep(declare(project(members=[])))
    assert ask(site.administrator, "select from pg_roles where rolname ^@ 'eds_m_'") == []


def test_a_workspace_brought_back_from_a_backup_is_emptied_then_copied(site: Site) -> None:
    """It may hold people who have left since: what it has is not the last copy made."""
    site.person(1)
    declared = declare(project())
    site.run(declared)
    site.administrator.execute("update study.space set copy = %s", [uuid4()])
    assert _texts(site, declared) == [
        "`cardio`: its data is not the last copy made, and is put away"
    ]
    with pytest.raises(psycopg.errors.UndefinedTable):
        site.read("select count(*) from person")
    # Without waiting for the night, and with the same numbers.
    before = site.known()
    assert len(site.copy(declared)) == 1
    assert site.read("select count(*) from person") == [(1,)]
    assert site.known() == before


@pytest.mark.parametrize(
    "lost",
    ["drop schema s_cardio cascade", "revoke usage on schema s_cardio from eds_p_cardio"],
    ids=["tables", "rights"],
)
def test_a_workspace_that_lost_something_is_copied_again(site: Site, lost: LiteralString) -> None:
    """Its tables, or the right to read them, which a backup does not bring back."""
    site.person(1)
    declared = declare(project())
    site.run(declared)
    site.administrator.execute(lost)
    site.keep(declared)
    assert len(site.copy(declared, at())) == 1
    assert site.read("select count(*) from person") == [(1,)]


def test_data_brought_back_under_another_owner_is_told_of_each_minute(site: Site) -> None:
    """Its members read it, and this service cannot take anyone out of it."""
    site.person(1)
    declared = declare(project())
    site.run(declared)
    for change in (
        "alter schema s_cardio owner to postgres",
        "alter table s_cardio.person owner to postgres",
        "update study.space set copy = gen_random_uuid()",
    ):
        site.administrator.execute(change)
    for _ in range(2):
        assert site.keep(declared) == [("`cardio`: not kept to what is declared: 42501", True)]
    site.administrator.execute("drop schema s_cardio cascade")


def test_a_copy_given_since_is_not_put_away_for_the_age_of_the_one_before(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    site.person(1)
    declared = declare(project())
    site.run(declared)
    much_later = at(TODAY + timedelta(days=8))
    trust = _Keeper._trust

    def after_a_copy(keeper: _Keeper, *given: Any) -> Iterator[str]:
        with monkeypatch.context() as plain:
            plain.setattr(_Keeper, "_trust", trust)
            assert not [line for line in site.copy(declared, much_later) if line.failed]
        yield from trust(keeper, *given)

    monkeypatch.setattr(_Keeper, "_trust", after_a_copy)
    assert _texts(site, declared, much_later.date()) == []
    assert site.read("select count(*) from person") == [(1,)]


@pytest.mark.parametrize("known", [True, False], ids=["another copy", "no copy"])
def test_data_that_nobody_may_read_does_not_stay_on_the_server(site: Site, *, known: bool) -> None:
    """A backup brought it back without its rights, and people in it who are forgotten since."""
    site.person(1)
    declared = declare(project())
    site.run(declared)
    site.administrator.execute("revoke usage on schema s_cardio from eds_p_cardio")
    if not known:
        site.owner.execute("update project.project set copy = null, scope = null, copied_at = null")
    assert _texts(site, declared) == [
        "`cardio`: its data is not the last copy made, and is put away"
    ]
    assert (
        ask(
            site.administrator,
            "select nspname::text from pg_namespace where nspname ~ '^(s|n|gone)_'",
        )
        == []
    )


@pytest.mark.parametrize("over", [True, False], ids=["over", "old"])
def test_nothing_is_put_away_while_a_copy_is_being_given(
    site: Site, monkeypatch: pytest.MonkeyPatch, *, over: bool
) -> None:
    """Each waits for its turn, and no longer than it must; the next minute does it."""
    site.person(1)
    site.run(declare(project()))
    declared = declare(project(ends_on=ENDED) if over else project())
    today = TODAY if over else TODAY + timedelta(days=8)
    turn, turns = spaces.turn, count(1)
    monkeypatch.setattr(spaces, "WAITS", "200ms")
    with site.server.connect(site.names[1]) as copying:

        def then_copied(workspace: Connection) -> AbstractContextManager[None]:
            # The first is for looking at both servers.
            if next(turns) == 2:
                copying.execute("begin")
                copying.execute("lock table study.space in share row exclusive mode")
            return turn(workspace)

        with monkeypatch.context() as patched:
            patched.setattr(spaces, "turn", then_copied)
            said = site.keep(declared, today)
        assert [line.text for line in said if line.failed] == [
            "`cardio`: not kept to what is declared: 55P03"
        ] * (2 if over else 1)
        assert ask(site.owner, "select from project.project where copy is not null") == [()]
        copying.execute("rollback")
    assert _texts(site, declared, today) != []
    assert spaces.held(site.administrator).get("cardio", spaces.NOTHING).copy is None


def test_two_who_destroy_what_was_put_away_do_not_stumble_on_each_other(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    site.workspace.execute("create schema gone_made_up")
    monkeypatch.setattr(spaces, "_LINGERS", "10s")
    with (
        ThreadPoolExecutor(1) as other,
        site.server.connect(site.names[1], "eds_extraction") as first,
    ):
        with first.transaction():
            first.execute("drop schema gone_made_up")
            second = other.submit(spaces.sweep, site.workspace)
            waits(site.administrator)
        second.result(timeout=10)


def test_data_that_is_not_copied_any_more_is_put_away_after_a_week(site: Site) -> None:
    """What the warehouse corrected or destroyed since would stay there, as long as copies fail."""
    site.person(1)
    declared = declare(project())
    site.run(declared)
    assert _texts(site, declared, TODAY + timedelta(days=7)) == []
    late = TODAY + timedelta(days=8)
    assert _texts(site, declared, late) == ["`cardio`: its data is of 2026-05-04, and is put away"]
    with pytest.raises(psycopg.errors.UndefinedTable):
        site.read("select count(*) from person")
    assert _texts(site, declared, late) == []
    assert len(site.copy(declared, at(late))) == 1
    assert site.read("select count(*) from person") == [(1,)]


def test_a_space_the_warehouse_does_not_know_is_closed(site: Site) -> None:
    spaces.open_space(site.workspace, "unknown")
    spaces.admit(site.workspace, "unknown", "ada")
    assert _texts(site, declare()) == [
        "`unknown`: `ada` is no longer let in",
        "`unknown`: its workspace is closed",
    ]
    assert spaces.held(site.administrator) == {}
