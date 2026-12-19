"""New OMOP tables are made beside those being read, which they then replace."""

from __future__ import annotations

import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from importlib import resources
from pathlib import Path
from typing import LiteralString

import pytest
from psycopg import Connection, errors

from eds.intake.criteria import Criteria, Criterion, Event
from eds.intake.dictionary import platform_dictionary
from eds.nominative.correspondence import Pseudonym
from eds.warehouse import apart
from eds.warehouse.apart import Apart, InTheWayError, hold
from eds.warehouse.loading import load
from eds.warehouse.omop import FILLED
from eds.warehouse.person import about
from eds.warehouse.retention import purge
from eds.warehouse.selection import select
from eds.warehouse.vocabulary import list_unmapped
from tests.databases import ask, waits
from tests.intake.deposits import Deposit
from tests.warehouse.conftest import Open, Pseudonymise, applying, rebuild
from tests.warehouse.vocabulary import add_concept

LOADS = "eds_loading"
READS = "eds_reading"
OWNS = "eds_warehouse_owner"

# All that a database says of the tables of a schema, but their rows and their numbers.
SAID = {
    "the schema": "select nspowner::regrole::text, nspacl::text, obj_description(oid) "
    "from pg_namespace where nspname = 'omop'",
    "what it holds": "select relname, relkind::text, relowner::regrole::text, "
    "(select array_agg(given::text order by given::text) from unnest(relacl) as given), "
    "reloptions::text, relrowsecurity, relpersistence::text, obj_description(oid) "
    "from pg_class where relnamespace = 'omop'::regnamespace order by 1",
    "columns": "select relname, attname, attnum, format_type(atttypid, atttypmod), attnotnull, "
    "attidentity::text, attgenerated::text, attstorage::text, attstattarget, attacl::text, "
    "pg_get_expr(adbin, adrelid), col_description(attrelid, attnum) "
    "from pg_attribute join pg_class on pg_class.oid = attrelid "
    "left join pg_attrdef on adrelid = attrelid and adnum = attnum "
    "where relnamespace = 'omop'::regnamespace and relkind = 'r' and attnum > 0 "
    "and not attisdropped order by 1, 3",
    "constraints": "select conrelid::regclass::text, conname, pg_get_constraintdef(oid), "
    "convalidated, obj_description(oid) "
    "from pg_constraint where connamespace = 'omop'::regnamespace order by 1, 2",
    "indexes": "select indexdef from pg_indexes where schemaname = 'omop' order by 1",
    "what runs or guards beside them": "select (select count(*) from pg_proc "
    "where pronamespace = 'omop'::regnamespace), (select count(*) from pg_statistic_ext)",
    "schemas": "select nspname from pg_namespace where nspname !~ '^pg_' order by 1",
}


def said(owner: Connection) -> dict[str, list[tuple[object, ...]]]:
    return {what: ask(owner, question) for what, question in SAID.items()}


@pytest.fixture
def loaded(deposit: Deposit, pseudonymised: Pseudonymise, warehouse: Open) -> Open:
    load(pseudonymised(deposit), warehouse(LOADS))
    return warehouse


def test_the_new_tables_are_all_that_the_former_were(loaded: Open) -> None:
    """Whatever a migration gives one, a right or an index, the next vocabulary keeps."""
    owner = loaded(OWNS)
    # And what a site's administrator gives them.
    owner.execute("grant select (person_id) on omop.death to eds_projects")
    owner.execute("alter table omop.measurement set (autovacuum_vacuum_scale_factor = 0.01)")
    before = said(owner)
    assert ("omop.person", "person_pkey", "PRIMARY KEY (person_id)", True, None) in (
        before["constraints"]
    )
    files = "select relname from pg_class where relname = 'person' and relfilenode = %s"
    (was,) = ask(owner, "select relfilenode from pg_class where oid = 'omop.person'::regclass")
    rebuild(owner)
    assert ask(owner, files, *was) == []
    assert said(owner) == before
    # And so do tables that all are new.
    with owner.transaction(), Apart(owner) as new:
        new.keep(*new.tables)
    assert said(owner) == before


def test_whoever_reads_meanwhile_reads_the_former_tables_and_does_not_wait(loaded: Open) -> None:
    owner, reader = loaded(OWNS), loaded(READS)
    reader.execute("set statement_timeout = '2s'")
    question = (
        "select count(*), (select count(*) from omop.concept), "
        "(select count(*) from omop.measurement) from omop.person"
    )
    before = ask(reader, question)
    with applying(owner):
        owner.execute("delete from omop.measurement")
        assert ask(reader, question) == before
    ((people, concepts, _),) = before
    assert ask(reader, question) == [(people, concepts, 0)]


@pytest.mark.parametrize("gives_way", [False, True])
def test_who_reads_at_one_moment_finds_the_new_tables_full(
    loaded: Open, *, gives_way: bool
) -> None:
    """Their rows came after what a reader began before can see: `hold` comes first."""
    owner, reader = loaded(OWNS), loaded(READS)
    people = ask(reader, "select count(*) from omop.person")

    def read() -> list[tuple[object, ...]]:
        with reader.transaction():
            reader.execute("set transaction isolation level repeatable read")
            hold(reader, gives_way=gives_way)
            return ask(reader, "select count(*) from omop.person")

    with ThreadPoolExecutor(1) as beside:
        with owner.transaction():
            rebuild(owner)
            answer = beside.submit(read)
            waits(loaded(None))
        assert answer.result(timeout=20) == people


def test_a_reader_is_waited_for(loaded: Open, monkeypatch: pytest.MonkeyPatch) -> None:
    """Holding nobody up meanwhile, and not for ever."""
    monkeypatch.setattr(apart, "RESTS", 0.2)
    monkeypatch.setattr(apart, "TRIES", 3)
    owner, reader, other = loaded(OWNS), loaded(READS), loaded(READS)
    other.execute("set statement_timeout = '2s'")
    before = said(owner), ask(owner, "select xmin::text from omop.person")
    with reader.transaction():
        hold(reader)
        with ThreadPoolExecutor(1) as beside:
            refused = beside.submit(rebuild, owner)
            waits(loaded(None))
            assert ask(other, "select count(*) > 0 from omop.person") == [(True,)]
            with pytest.raises(InTheWayError, match="nothing is changed"):
                refused.result(timeout=30)
        assert ask(reader, "select count(*) > 0 from omop.concept") == [(True,)]
    assert (said(owner), ask(owner, "select xmin::text from omop.person")) == before
    rebuild(owner)
    assert said(owner) == before[0]


def test_nothing_tidies_the_former_tables_meanwhile(
    loaded: Open, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Autovacuum holds a large table for minutes, and gives way to who waits a second."""
    tidies = "lock table omop.measurement in share update exclusive mode nowait"
    owner, tidier = loaded(OWNS), loaded(OWNS)
    with applying(owner), pytest.raises(errors.LockNotAvailable), tidier.transaction():
        tidier.execute(tidies)
    monkeypatch.setattr(apart, "TIDIES", "100ms")
    with tidier.transaction():
        tidier.execute(tidies)
        with pytest.raises(InTheWayError, match="being tidied"):
            rebuild(owner)
    rebuild(owner)
    assert ask(owner, "show lock_timeout") == [("0",)]


def test_a_place_keeps_its_number_and_the_next_takes_another(loaded: Open) -> None:
    owner = loaded(None)
    places = "select care_site_id, care_site_source_value from omop.care_site order by 1"
    before = ask(owner, places)
    rebuild(owner)
    assert ask(owner, places) == before
    owner.execute("insert into omop.care_site (care_site_source_value) values ('another')")
    ((last, _), *_) = reversed(ask(owner, places))
    assert int(str(last)) > max(int(str(number)) for number, _ in before)


def test_what_is_not_known_there_stops_it_and_is_not_lost(loaded: Open) -> None:
    owner = loaded(None)
    owner.execute("create view public.counted as select count(*) as people from omop.person")
    before = ask(owner, "select people from public.counted")
    with pytest.raises(errors.DependentObjectsStillExist):
        rebuild(owner)
    assert ask(owner, "select people from public.counted") == before


@pytest.mark.parametrize(
    ("added", "what"),
    [
        (
            "create trigger said before update on omop.person "
            "for each row execute function suppress_redundant_updates_trigger()",
            "a trigger on person",
        ),
        ("create rule kept as on delete to omop.death do instead nothing", "a rule on death"),
        ("create policy few on omop.person using (true)", "a policy on person"),
        ("alter table omop.person enable row level security", "row security on person"),
        (
            "alter default privileges in schema omop grant select on tables to eds_reading",
            "default privileges",
        ),
    ],
)
def test_what_a_site_added_and_would_be_lost_stops_it(
    loaded: Open, added: LiteralString, what: str
) -> None:
    owner = loaded(None)
    owner.execute(added)
    before = ask(owner, "select xmin::text from omop.person")
    with pytest.raises(InTheWayError, match=f"was given {what}: it would be lost"):
        rebuild(owner)
    assert ask(owner, "select xmin::text from omop.person") == before


def test_a_table_the_product_does_not_fill_keeps_its_rows(loaded: Open) -> None:
    owner = loaded(None)
    owner.execute("insert into omop.cohort values (1, 1, '2024-01-01', '2024-02-01')")
    owner.execute(
        "insert into omop.metadata (metadata_id, metadata_concept_id, "
        "metadata_type_concept_id, name) values (1, 0, 0, 'made up')"
    )
    rebuild(owner)
    assert ask(owner, "select count(*), (select count(*) from omop.metadata) from omop.cohort") == [
        (1, 1)
    ]
    # What is worked out again is what the SQL of a deposit writes, and places it only adds to.
    written = resources.files("eds.warehouse").joinpath("transforms", "3_omop.sql").read_text()
    assert set(re.findall(r"insert into omop\.(\w+)", written)) == FILLED | {
        "location",
        "care_site",
    }


def test_the_new_tables_are_known_to_whoever_plans_a_query(loaded: Open) -> None:
    owner = loaded(OWNS)
    rebuild(owner)
    (found,) = ask(
        owner,
        "select array_agg(distinct tablename::text) from pg_stats where schemaname = 'omop'",
    )
    assert {"person", "provider", "care_site", "measurement"} <= set(found[0])


def _searched(connection: Connection, _: Path) -> object:
    criteria = Criteria(having=(Criterion(event=Event.RESULT, codes=("29463-7",)),))
    return select(connection, platform_dictionary(), criteria, 100).people


def _copied(connection: Connection, _: Path) -> object:
    everyone = connection.execute(
        "select encode(pseudonym, 'hex') from core.person order by 1"
    ).fetchall()
    with about(connection, platform_dictionary(), [Pseudonym(one) for (one,) in everyone]) as copy:
        return copy.meanings


def _listed(connection: Connection, folder: Path) -> object:
    return list_unmapped(connection, folder / "unmapped.csv")


@pytest.mark.parametrize(
    ("account", "reads"), [(LOADS, _searched), (LOADS, _copied), (OWNS, _listed)]
)
def test_each_of_the_products_readers_finds_the_new_tables_full(
    loaded: Open, tmp_path: Path, account: str, reads: Callable[[Connection, Path], object]
) -> None:
    """Whichever it is, it says first that it reads: the tables would be seen empty."""
    owner, reader = loaded(OWNS), loaded(account)
    ((code,),) = ask(owner, "select min(code_cim10) from core.diagnostic")
    add_concept(owner, "Condition", "CIM10", f"{code[:3]}.{code[3:]}".rstrip("."))
    before = reads(reader, tmp_path)
    assert before
    with ThreadPoolExecutor(1) as beside:
        with owner.transaction():
            # All of them new, the vocabulary too.
            with Apart(owner) as new:
                new.keep(*new.tables)
            answer = beside.submit(reads, reader, tmp_path)
            waits(loaded(None))
        assert answer.result(timeout=20) == before


def test_tables_that_are_not_filled_to_the_end_take_no_place(loaded: Open) -> None:
    """Whoever stops on the way leaves the former ones, full and where they were."""
    owner = loaded(OWNS)
    count = "select count(*), (select oid::int from pg_namespace where nspname = 'omop') from {}"
    before = ask(owner, count.format("omop.person"))
    assert before[0][0] > 0
    asked: list[str] = []
    with pytest.raises(ValueError, match="made up"), owner.transaction(), Apart(owner) as new:
        new._replace = lambda: asked.append("replaced")  # type: ignore[method-assign]
        new.keep("concept")
        raise ValueError("made up")
    assert ask(owner, count.format("omop.person")) == before
    assert asked == []
    assert ask(owner, "select count(*) from pg_namespace where nspname = 'omop_before'") == [(0,)]


def test_a_first_purge_ends_however_many_leave(warehouse: Open) -> None:
    """Its time grows as they do, not as their square: this took minutes before it was so."""
    owner, loader = warehouse(None), warehouse(LOADS)
    people = 60_000
    owner.execute(
        "insert into core.deposit (source, name, extracted_at) "
        "values ('dossier-patient', '20200101-1', '2020-01-01')"
    )
    for table in ("person", "stay"):
        owner.execute(
            f"insert into core.{table} (pseudonym) "  # noqa: S608 - two names written above
            "select decode(md5(%s || one), 'hex') from generate_series(1, %s) as one",
            [table, people],
        )
    owner.execute(
        "insert into core.patient (deposit_id, patient_id, date_naissance, sexe, date_recueil) "
        "select deposit_id, person_id, 1950, 'f', '2020-01-01' from core.deposit, core.person"
    )
    owner.execute(
        "insert into core.sejour (deposit_id, patient_id, sejour_id, finess, type_sejour, "
        "date_debut) select deposit_id, stay_id, stay_id, '990000001', 'consultation', "
        "'2020-01-01' from core.deposit, core.stay"
    )
    owner.execute("analyze core.person, core.stay, core.patient, core.sejour")
    loader.execute("set statement_timeout = '20s'")
    purged = purge(loader, date(2025, 1, 1), date(2026, 1, 1), {}, [], lambda _: None)
    assert (purged.people, purged.stays) == (people, people)
