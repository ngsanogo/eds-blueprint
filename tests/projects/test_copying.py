"""A project receives only what it was allowed, under numbers the warehouse never used."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from time import sleep
from typing import Any, LiteralString
from uuid import UUID, uuid4

import psycopg
import pytest
from psycopg.sql import SQL, Composed

from eds.projects import spaces
from eds.projects.copying import _Copier, copy_due, last_night
from eds.projects.keeping import keep
from eds.projects.tables import given_tables
from eds.warehouse.apart import made_apart
from tests.databases import ask, waits
from tests.projects.conftest import NIGHT, TODAY, Site, at, declare, project

TOMORROW = at(TODAY + timedelta(days=1))
FULL = {
    "visit_occurrence": ["visit_start_datetime"],
    "measurement": ["value_as_number"],
    "observation_period": [],
}


def _people(site: Site, many: int) -> dict[int, str]:
    """People who each weigh something else, with one stay each."""
    pseudonyms = {}
    for number in range(1, many + 1):
        pseudonyms[number] = site.person(number)
        site.stay(1000 + number, number)
        site.weigh(5000 + number, number, 1000 + number, 40 + number)
    return pseudonyms


def test_a_copy_holds_the_people_and_the_columns_asked_for_and_no_other(site: Site) -> None:
    """The people of the scope, the days of the period, the columns named: the rest is empty."""
    site.person(1, born=1980)
    site.person(2, born=1960)
    site.person(3, born=1980, sex="h")
    for number in (1, 2, 3):
        site.stay(10 + number, number, date(2023, 12, 31))
        site.stay(20 + number, number)
        site.weigh(30 + number, number, 10 + number, 60, date(2023, 12, 31))
        site.weigh(40 + number, number, 10 + number, 70)
    site.owner.execute(
        "insert into omop.observation_period values (1, 1, '2019-01-01', '2026-01-01', 0)"
    )
    declared = declare(
        project(
            people={"born_from": 1975, "sex": "f"},
            period={"since": date(2024, 1, 1), "until": date(2024, 12, 31)},
            tables=FULL,
        )
    )
    site.run(declared)

    assert site.read(
        "select year_of_birth, location_id, care_site_id, gender_source_value from person"
    ) == [(1980, None, None, None)]
    assert site.read(
        "select visit_start_date, visit_start_datetime is null, care_site_id, visit_source_value, "
        "preceding_visit_occurrence_id from visit_occurrence"
    ) == [(date(2024, 3, 1), False, None, None, None)]
    # The stay it belongs to began before the project's period.
    assert site.read(
        "select value_as_number, measurement_datetime, measurement_source_value, provider_id, "
        "measurement_event_id, visit_occurrence_id from measurement"
    ) == [(70, None, None, None, None, None)]
    assert site.read(
        "select observation_period_start_date, observation_period_end_date from observation_period"
    ) == [(date(2024, 1, 1), date(2024, 12, 31))]
    tables = ask(
        site.administrator,
        "select relname::text from pg_class "
        "where relnamespace = 's_cardio'::regnamespace and relkind = 'r'",
    )
    assert {name for (name,) in tables} == {"person", *FULL}


def test_a_stay_comes_whole_and_nothing_names_a_table_not_asked_for(site: Site) -> None:
    site.person(1)
    site.stay(11, 1, date(2024, 12, 30))
    site.weigh(12, 1, 11, 70, date(2024, 12, 31))
    site.owner.execute("update omop.visit_occurrence set visit_end_date = '2025-01-09'")
    period = {"since": date(2024, 1, 1), "until": date(2024, 12, 31)}
    weights = {"measurement": ["value_as_number"]}
    site.run(declare(project(period=period, tables={"visit_occurrence": [], **weights})))
    assert site.read("select visit_end_date from visit_occurrence") == [(date(2025, 1, 9),)]
    ((stay,),) = site.read("select visit_occurrence_id from measurement")
    assert stay is not None
    site.run(declare(project(period=period, tables=weights)))
    assert site.read("select value_as_number, visit_occurrence_id from measurement") == [(70, None)]


def test_what_the_warehouse_destroys_is_not_in_the_next_copy(site: Site) -> None:
    site.person(1)
    site.stay(11, 1)
    site.weigh(12, 1, 11, 70)
    site.weigh(13, 1, 11, 71)
    declared = declare(project(tables={"measurement": ["value_as_number"]}))
    site.run(declared)
    site.owner.execute("delete from omop.measurement where measurement_id = 12")
    site.run(declared, TOMORROW)
    assert site.read("select value_as_number from measurement") == [(71,)]


def test_the_workspace_itself_refuses_a_column_that_was_not_asked_for(site: Site) -> None:
    site.person(1)
    site.run(declare(project()))
    with pytest.raises(psycopg.errors.CheckViolation):
        site.administrator.execute("update s_cardio.person set gender_source_value = 'f'")


def test_nothing_of_the_warehouses_numbers_crosses(site: Site) -> None:
    """Neither its pseudonyms, nor its numbers, nor the order of its rows."""
    theirs = _people(site, 40)
    site.run(declare(project(tables=FULL), project("neuro", tables=FULL, members=[{"id": "bea"}])))
    read = {
        slug: site.read("select * from person order by ctid", slug, member)
        for slug, member in (("cardio", "ada"), ("neuro", "bea"))
    }
    numbers = {slug: {who: seen for who, (seen, _) in site.known(slug).items()} for slug in read}
    pseudonyms = {slug: {seen for _, seen in site.known(slug).values()} for slug in read}
    for slug, rows in read.items():
        drawn = list(numbers[slug].values())
        # They are in the order of the numbers drawn, which is not the warehouse's.
        assert [row[0] for row in rows] == sorted(drawn) and drawn != sorted(drawn)
        assert len(set(drawn)) == 40
        assert len(pseudonyms[slug]) == 40 and not pseudonyms[slug] & set(theirs.values())
        values = {str(value) for row in rows for value in row}
        assert pseudonyms[slug] <= values and not values & set(theirs.values())
        stays = [
            number
            for (number,) in ask(
                site.owner,
                "select local_id from project.visit join project.project using (project_id) "
                "where slug = %s order by warehouse_id",
                slug,
            )
        ]
        assert stays != sorted(stays) and not {*stays} & {1000 + number for number in theirs}
    # Nothing in one project says who someone is in the other.
    assert not pseudonyms["cardio"] & pseudonyms["neuro"]
    ranks = [sorted(seen, key=seen.__getitem__) for seen in numbers.values()]
    assert ranks[0] != ranks[1]


def test_the_number_of_a_newcomer_does_not_say_when_they_came(site: Site) -> None:
    """Two cohorts that gain the same person the same night give them numbers without a link."""
    _people(site, 3)
    declared = declare(
        project(cohort=True, tables=FULL), project("neuro", cohort=True, tables=FULL)
    )
    site.run(declared)
    for night in range(1, 13):
        site.person(10 + night)
        site.stay(2000 + night, 10 + night)
        site.run(declared, at(TODAY + timedelta(days=night)))
    stays = {
        slug: [
            number
            for (number,) in ask(
                site.owner,
                "select local_id from project.visit join project.project using (project_id) "
                "where slug = %s order by warehouse_id",
                slug,
            )
        ]
        for slug in ("cardio", "neuro")
    }
    for drawn in (
        [number for number, _ in site.known("cardio").values()],
        [number for number, _ in site.known("neuro").values()],
        *stays.values(),
    ):
        assert len(set(drawn)) == 15
        assert drawn[3:] != sorted(drawn[3:]) and drawn[3:] != sorted(drawn[3:], reverse=True)
    assert not set(stays["cardio"]) & set(stays["neuro"])


def test_numbers_are_drawn_once_each_until_none_is_left(site: Site) -> None:
    drawn = ask(site.owner, "select project.drawn(nth, 4, 77) from generate_series(1, 256) as nth")
    assert sorted(number for (number,) in drawn) == list(range(1, 257))
    for nth in (0, 257):
        with pytest.raises(psycopg.errors.NumericValueOutOfRange):
            ask(site.owner, "select project.drawn(%s, 4, 77)", nth)


def test_events_that_are_alike_keep_an_order_that_is_the_projects(site: Site) -> None:
    """The same at each copy, and not the warehouse's."""
    site.person(1)
    site.stay(10, 1)
    for number in range(12):
        site.weigh(number + 1, 1, 10, number)
    declared = declare(project(tables=FULL), project("neuro", tables=FULL))
    question = "select value_as_number from measurement order by measurement_id"
    site.run(declared)
    first, other = site.read(question), site.read(question, "neuro")
    site.run(declared, TOMORROW)
    assert site.read(question) == first
    assert len({tuple(first), tuple(other), tuple(sorted(first))}) == 3


def test_a_project_is_given_the_codes_it_asked_for_alone(site: Site) -> None:
    site.person(1)
    site.stay(10, 1)
    site.weigh(1, 1, 10, 70)
    site.weigh(2, 1, 10, 36, code="8310-5")
    weights = {"measurement": {"codes": ["29463-7"], "columns": ["value_as_number"]}}
    site.run(declare(project(tables=weights)))
    assert site.read("select value_as_number from measurement") == [(70,)]
    # Asking for others is another copy, at once.
    weights["measurement"]["codes"].append("8310-5")
    assert len(site.copy(declare(project(tables=weights)))) == 1
    assert site.read("select count(*) from measurement") == [(2,)]


def test_rows_still_tell_whose_they_are(site: Site) -> None:
    _people(site, 12)
    site.run(declare(project(tables=FULL)))
    rows = site.read(
        "select measurement.person_id, value_as_number, visit_occurrence.person_id "
        "from measurement join visit_occurrence using (visit_occurrence_id)"
    )
    known = {number: who for who, (number, _) in site.known().items()}
    assert {(known[person], float(kilos)) for person, kilos, _ in rows} == {
        (number, 40.0 + number) for number in range(1, 13)
    }
    assert all(person == of_the_stay for person, _, of_the_stay in rows)
    assert site.read("select count(distinct visit_occurrence_id) from visit_occurrence") == [(12,)]


def test_a_cohort_keeps_its_numbers_and_gains_people(site: Site) -> None:
    _people(site, 3)
    declared = declare(project(cohort=True, tables=FULL))
    site.run(declared)
    before = site.known()
    stays = ask(site.owner, "select warehouse_id, local_id from project.visit order by 1")
    site.withhold(2)
    site.person(4)
    site.weigh(6001, 1, 1001, 99, TODAY)
    site.run(declared, TOMORROW)
    # Withheld, and not forgotten: gone from the workspace, and known if they come back.
    assert {row[0] for row in site.read("select person_id from person")} == {
        site.known()[number][0] for number in (1, 3, 4)
    }
    assert {who: site.known()[who] for who in before} == before
    assert site.read("select count(*) from measurement where value_as_number = 99") == [(1,)]
    assert ask(site.owner, "select warehouse_id, local_id from project.visit order by 1") == [
        one for one in stays if one[0] != 1002
    ]
    site.show(2)
    site.run(declared, TOMORROW + timedelta(days=1))
    assert (before[2][0],) in site.read("select person_id from person")


def test_a_project_that_is_no_cohort_gains_nobody_and_nothing_new(site: Site) -> None:
    _people(site, 3)
    declared = declare(project(tables=FULL))
    site.run(declared)
    before = site.known()
    site.person(4)
    site.withhold(2)
    site.weigh(6001, 1, 1001, 99, TODAY + timedelta(days=1))
    # What the warehouse corrects is corrected, and what it destroys is destroyed.
    site.owner.execute(
        "update omop.measurement set value_as_number = 50 where measurement_id = 5001"
    )
    site.owner.execute("delete from omop.measurement where measurement_id = 5003")
    site.run(declared, TOMORROW)
    assert site.read("select value_as_number from measurement") == [(50,)]
    assert site.known() == {who: before[who] for who in (1, 3)}
    site.show(2)
    site.run(declared, TOMORROW + timedelta(days=1))
    assert set(site.known()) == {1, 3}


def test_someone_whose_year_is_corrected_leaves_a_project_about_others(site: Site) -> None:
    _people(site, 2)
    declared = declare(project(people={"born_from": 1975}))
    site.run(declared)
    site.owner.execute("update omop.person set year_of_birth = 1950 where person_id = 1")
    site.run(declared, TOMORROW)
    assert site.read("select year_of_birth from person") == [(1980,)]


def test_the_number_of_someone_who_left_is_never_given_again(site: Site) -> None:
    _people(site, 3)
    declared = declare(project(cohort=True))
    site.run(declared)
    before = {number for number, _ in site.known().values()}
    for number in (1, 2, 3):
        site.forget(number)
    site.person(9)
    site.run(declared, TOMORROW)
    assert set(site.known()) == {9}
    assert site.known()[9][0] not in before
    assert ask(site.owner, "select people from project.project") == [(4,)]


def test_a_copy_is_made_again_after_the_night_or_for_another_scope(site: Site) -> None:
    _people(site, 2)
    first = declare(project())
    site.run(first)
    assert site.copy(first) == []
    assert site.copy(first, at(TODAY, hour=23)) == []
    (said,) = site.copy(first, TOMORROW)
    assert said.text == "`cardio`: copied: 2 people, 0 rows about them"
    site.person(3)
    more = declare(project(tables={"person": ["gender_source_value"]}))
    assert len(site.copy(more, TOMORROW)) == 1
    # Another column is not another choice of people.
    assert site.read("select gender_source_value from person") == [("f",), ("f",)]
    wider = declare(project(people={"born_from": 1900}))
    assert len(site.copy(wider, TOMORROW)) == 1
    assert site.read("select count(*) from person") == [(3,)]


def test_the_night_passes_at_the_hour_the_site_says() -> None:
    assert last_night(at(hour=12), NIGHT) == at(hour=1).replace(minute=30)
    assert last_night(at(hour=1), NIGHT) == at(TODAY - timedelta(days=1), 1).replace(minute=30)


def test_whoever_is_reading_goes_on_and_then_finds_the_new_copy(site: Site) -> None:
    """Nobody waits for a copy, and no table is ever found empty."""
    _people(site, 3)
    declared = declare(project(tables=FULL))
    site.run(declared)
    question = "select count(*) from s_cardio.measurement"
    with site.server.connect(site.names[1]) as reader, reader.transaction():
        reader.execute("set transaction isolation level repeatable read")
        assert ask(reader, question) == [(3,)]
        reader.execute("declare going cursor for select * from s_cardio.measurement")
        site.owner.execute("delete from omop.measurement where measurement_id = 5003")
        site.run(declared, TOMORROW)
        assert len(reader.execute("fetch all from going").fetchall()) == 3
        assert ask(reader, question) == [(2,)]
    # What they were reading is destroyed once they are done.
    gone = "select nspname::text from pg_namespace where nspname ^@ 'gone_'"
    assert len(ask(site.administrator, gone)) == 1
    site.keep(declared)
    assert ask(site.administrator, gone) == []


def test_whoever_leaves_while_a_copy_is_made_is_not_in_it(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    _people(site, 3)
    declared = declare(project(tables=FULL))
    site.keep(declared)
    fill = _Copier._fill

    def slowly(copier: _Copier, table: str, until: date | None) -> tuple[int, list[str]]:
        rows = fill(copier, table, until)
        if table == "measurement":
            site.forget(2)
        return rows

    monkeypatch.setattr(_Copier, "_fill", slowly)
    site.copy(declared)
    assert site.read("select count(*) from person") == [(2,)]
    assert site.read("select count(*) from measurement") == [(2,)]


def test_a_project_closed_while_it_is_copied_stays_closed(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    _people(site, 2)
    declared = declare(project())
    site.keep(declared)
    fill = _Copier._fill

    def slowly(copier: _Copier, table: str, until: date | None) -> tuple[int, list[str]]:
        rows = fill(copier, table, until)
        with (
            site.server.connect(site.names[0], "eds_projects") as warehouse,
            site.server.connect(site.names[1], "eds_extraction") as workspace,
        ):
            ended = declare(project(ends_on=date(2026, 2, 1)))
            assert list(keep(warehouse, workspace, ended, TODAY))
        return rows

    monkeypatch.setattr(_Copier, "_fill", slowly)
    (said,) = site.copy(declared)
    assert said.text == "`cardio`: changed while it was copied, and will be copied again"
    assert spaces.held(site.administrator) == {}
    assert ask(
        site.administrator, "select to_regnamespace('s_cardio'), to_regnamespace('n_cardio')"
    ) == [(None, None)]


def test_a_copy_that_fails_leaves_the_one_before_and_the_other_projects(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    _people(site, 2)
    declared = declare(project(), project("neuro"))
    site.run(declared)
    fill = _Copier._fill

    def refused(copier: _Copier, table: str, until: date | None) -> tuple[int, list[str]]:
        if copier.project.id == "cardio":
            copier.workspace.execute("select 1 / 0")
        return fill(copier, table, until)

    monkeypatch.setattr(_Copier, "_fill", refused)
    one, other = site.copy(declared, TOMORROW)
    assert one == ("`cardio`: not copied, its data is as before: 22012", True)
    assert not other.failed
    assert site.read("select count(*) from person") == [(2,)]
    monkeypatch.undo()
    # It is tried again without waiting for the next night.
    assert len(site.copy(declared, TOMORROW)) == 1


def test_a_copy_gives_way_to_new_tables_then_is_made_again(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It may read for an hour; who makes OMOP anew would otherwise wait, and give up."""
    site.person(1)
    declared = declare(project(), project("neuro"))
    site.run(declared)
    site.person(2)
    rows = _Copier._rows

    def slow(copier: _Copier, *asked: Any) -> tuple[Composed, list[str]]:
        question, empty = rows(copier, *asked)
        return SQL(
            "with slow as materialized (select pg_sleep(60)) select held.* from slow, ({}) as held"
        ).format(question), empty

    monkeypatch.setattr(_Copier, "_rows", slow)
    with ThreadPoolExecutor(1) as beside:
        copying = beside.submit(site.copy, declared, TOMORROW)
        for _ in range(200):
            if ask(site.owner, "select from pg_stat_activity where wait_event = 'PgSleep'"):
                break
            sleep(0.05)
        with site.owner.transaction():
            site.owner.execute("set local role eds_warehouse_owner")
            with made_apart(site.owner) as new:
                new.keep(*new.tables)
            # It may stop the copy, and nothing else more than it did.
            assert ask(site.owner, "select current_user::text") == [("eds_warehouse_owner",)]
        # Nor does the next project take its place.
        assert copying.result(timeout=20) == [
            ("`cardio`: its copy gives way to new OMOP tables, and will be made again", False)
        ]
    monkeypatch.undo()
    assert site.read("select count(*) from person") == [(1,)]
    assert len(site.copy(declared, TOMORROW)) == 2
    assert site.read("select count(*) from person") == [(1,)]


def test_the_accounts_that_load_and_read_do_not_learn_who_is_who(site: Site) -> None:
    site.person(1)
    site.run(declare(project()))
    for account in ("eds_loading", "eds_reading"):
        with (
            site.server.connect(site.names[0], account) as other,
            pytest.raises(psycopg.errors.InsufficientPrivilege),
        ):
            other.execute("select from project.person")
    # And nobody chooses a pseudonym: the server draws them all.
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        site.warehouse.execute(
            "insert into project.person (project_id, warehouse_id, local_id, pseudonym) "
            "values (1, 5, 5, %s)",
            [uuid4().bytes],
        )


def _columns(site: Site) -> Iterator[tuple[str, str, bool]]:
    for table in given_tables():
        for name, needed in ask(
            site.owner,
            "select attname::text, attnotnull from pg_attribute "
            "where attrelid = %s::regclass and attnum > 0",
            f"omop.{table}",
        ):
            yield table, name, needed


def test_every_column_of_a_table_is_given_asked_for_or_withheld(site: Site) -> None:
    found: dict[str, set[str]] = {}
    for table, name, needed in _columns(site):
        found.setdefault(table, set()).add(name)
        held = given_tables()[table]
        if needed:
            assert name in {held.key, *held.given, "visit_source_value"}, (table, name)
    for table, held in given_tables().items():
        said = [*({held.key} - set(held.given)), *held.given, *held.asked, *held.withheld]
        assert sorted(said) == sorted(found[table]), table
        # What `take_out` relies on.
        assert "person_id" in said


def test_a_project_that_ends_while_it_is_numbered_leaves_nobody_known(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    _people(site, 3)
    site.keep(declare(project()))
    number_people = _Copier._number_people

    def slowly(copier: _Copier) -> int:
        added = number_people(copier)
        with (
            site.server.connect(site.names[0], "eds_projects") as warehouse,
            site.server.connect(site.names[1], "eds_extraction") as workspace,
        ):
            over = declare(project(ends_on=date(2026, 5, 3)))
            assert not [one for one in keep(warehouse, workspace, over, TODAY) if one.failed]
        return added

    monkeypatch.setattr(_Copier, "_number_people", slowly)
    (said,) = site.copy(declare(project()))
    assert said == ("`cardio`: changed while it was copied, and will be copied again", False)
    assert ask(site.owner, "select from project.person") == []


def test_a_copy_that_follows_a_file_that_changed_is_not_given(site: Site) -> None:
    """The one that allows less is deployed while a copy that began before it goes on."""
    _people(site, 3)
    wide, narrow = project(tables=FULL), project(tables={"visit_occurrence": []})
    site.keep(declare(wide))
    files = iter([declare(wide), declare(narrow)])
    (said,) = copy_due(site.warehouse, site.workspace, lambda: next(files), at(), NIGHT)
    assert said == ("`cardio`: changed while it was copied, and will be copied again", False)
    with pytest.raises(psycopg.errors.UndefinedTable):
        site.read("select count(*) from measurement")


def _meanwhile(
    monkeypatch: pytest.MonkeyPatch, happens: Callable[[], object]
) -> pytest.MonkeyPatch:
    """Has something happen once the rows of a copy were read, and before it is given."""
    finish = _Copier._finish
    done: list[str] = []

    def after(copier: _Copier, table: str, filled: list[str]) -> None:
        if not done:
            done.append(table)
            happens()
        finish(copier, table, filled)

    monkeypatch.setattr(_Copier, "_finish", after)
    return monkeypatch


def test_whoever_left_while_a_copy_was_made_is_not_in_it_even_if_they_are_back(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Their number is forgotten with this copy: nothing would then say which rows are theirs."""
    _people(site, 2)
    declared = declare(project())
    site.run(declared)

    def leaves_and_returns() -> None:
        site.withhold(2)
        with (
            site.server.connect(site.names[0], "eds_projects") as warehouse,
            site.server.connect(site.names[1], "eds_extraction") as workspace,
        ):
            assert not [one for one in keep(warehouse, workspace, declared, TODAY) if one.failed]
        site.show(2)

    _meanwhile(monkeypatch, leaves_and_returns)
    site.run(declared, TOMORROW)
    assert set(site.known()) == {1}
    assert site.read("select count(*) from person") == [(1,)]


def test_a_copy_does_not_take_the_place_of_one_that_began_after_it(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It would bring back people whose number is forgotten since."""
    _people(site, 2)
    declared = declare(project(cohort=True))
    site.run(declared)
    later = TOMORROW

    def another() -> None:
        site.forget(2)
        with (
            site.server.connect(site.names[0], "eds_projects") as warehouse,
            site.server.connect(site.names[1], "eds_extraction") as workspace,
        ):
            monkeypatch.setattr(spaces, "made_beside", lambda project: f"n_other_{project}")
            (said,) = copy_due(warehouse, workspace, lambda: declared, later, NIGHT)
            assert said.text.startswith("`cardio`: copied")
        monkeypatch.setattr(spaces, "made_beside", lambda project: f"n_{project}")

    _meanwhile(monkeypatch, another)
    (said,) = site.copy(declared, later)
    assert said.text == "`cardio`: changed while it was copied, and will be copied again"
    assert site.read("select count(*) from person") == [(1,)]


def test_a_pass_between_the_two_halves_of_giving_a_copy_waits_for_the_second(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The register names the new copy already, and the workspace still holds the other."""
    _people(site, 1)
    declared = declare(project())
    site.run(declared)
    still, beside = _Copier._still_open, []
    with (
        ThreadPoolExecutor(1) as other,
        site.server.connect(site.names[0], "eds_projects") as warehouse,
        site.server.connect(site.names[1], "eds_extraction") as workspace,
    ):

        def halfway(copier: _Copier, change: LiteralString, values: list[object]) -> None:
            still(copier, change, values)
            if "copied_at" in change:
                copier.warehouse.execute("commit")
                copier.warehouse.execute("begin")
                beside.append(
                    other.submit(lambda: list(keep(warehouse, workspace, declared, TODAY)))
                )
                waits(site.administrator)

        monkeypatch.setattr(_Copier, "_still_open", halfway)
        (said,) = site.copy(declared, TOMORROW)
        assert not said.failed
        assert beside[0].result(timeout=10) == []
    assert site.read("select count(*) from person") == [(1,)]


def test_whoever_left_is_chosen_again_with_everyone_when_the_committee_allows_anew(
    site: Site,
) -> None:
    """Though no copy has replaced the one they were in."""
    _people(site, 2)
    site.run(declare(project()))
    site.withhold(2)
    site.keep(declare(project()))
    site.show(2)
    site.run(declare(project(people={"born_from": 1900})))
    assert site.read("select count(*) from person") == [(2,)]


def test_a_file_that_goes_back_to_what_it_said_loses_nobody(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The copy for the other scope failed once it had said who was out of it."""
    site.person(1, born=1950)
    site.person(2, born=1990)
    site.run(declare(project()))

    def refused(copier: _Copier) -> int:
        copier.warehouse.execute("select 1 / 0")
        raise AssertionError

    narrow = declare(project(people={"born_from": 1980}))
    site.keep(narrow)
    with monkeypatch.context() as patched:
        patched.setattr(_Copier, "_number_people", refused)
        (said,) = site.copy(narrow)
        assert said.failed
    # Who is out of the narrower one may have been taken out by then. No night is waited for.
    site.run(declare(project()))
    assert site.read("select count(*) from person") == [(2,)]


def test_whoever_leaves_as_a_copy_is_given_is_taken_out_of_that_one(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Were they taken out of the one before it, their number would be forgotten with it."""
    _people(site, 2)
    declared = declare(project())
    site.run(declared)
    publish, beside = spaces.publish, []
    with (
        ThreadPoolExecutor(1) as other,
        site.server.connect(site.names[0], "eds_projects") as warehouse,
        site.server.connect(site.names[1], "eds_extraction") as workspace,
    ):

        def as_they_leave(giving: psycopg.Connection, slug: str, copy: UUID) -> None:
            site.withhold(2)
            beside.append(other.submit(lambda: list(keep(warehouse, workspace, declared, TODAY))))
            waits(site.administrator)
            publish(giving, slug, copy)

        monkeypatch.setattr(spaces, "publish", as_they_leave)
        (said,) = site.copy(declared, TOMORROW)
        assert not said.failed
        assert [line.text for line in beside[0].result(timeout=10)] == [
            "`cardio`: 1 of its people are no longer in its workspace"
        ]
    assert site.read("select count(*) from person") == [(1,)]
