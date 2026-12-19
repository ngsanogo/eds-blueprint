"""The vocabulary a site obtained, and what it maps itself: applied whole, or not at all."""

from __future__ import annotations

import csv
import re
import time
import zipfile
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psycopg
import pytest
from psycopg import Connection

from eds.warehouse import apart
from eds.warehouse.apart import InTheWayError, hold
from eds.warehouse.loading import load
from eds.warehouse.omop import LOCK
from eds.warehouse.vocabulary import (
    BESIDE,
    FEWEST_PEOPLE,
    LOOKED_UP,
    SAYS,
    Applied,
    VocabularyError,
    apply,
    list_unmapped,
)
from tests.databases import Server, ask
from tests.intake.deposits import Deposit
from tests.warehouse.conftest import Pseudonymise
from tests.warehouse.vocabulary import CONCEPTS, FIRST, VERSION, Concept, Rows, athena
from tests.warehouse.vocabulary import write_archive as written

LOADS = "eds_loading"
# The number of the first concept a test adds.
ADDED = FIRST + len(CONCEPTS)
TRANSFORMS = Path(__file__).parents[2] / "src/eds/warehouse/transforms"


class Site:
    """A warehouse its site has loaded no vocabulary in, and the files the site gives."""

    def __init__(self, server: Server, folder: Path) -> None:
        self.name = server.make("warehouse")
        self.server = server
        self.folder = folder
        self.archive = folder / "athena.zip"
        self.unmapped = folder / "unmapped.csv"
        self.owner = server.connect(self.name, "eds_warehouse_owner")

    def give(self, rows: Rows | None = None) -> None:
        written(self.archive, rows or athena())

    def says(self, *lines: str, header: str = ",".join(SAYS)) -> Path:
        path = self.folder / "map.csv"
        path.write_text("\n".join([header, *lines]) + "\n", encoding="utf-8")
        return path

    def apply(self, site_map: Path | None = None) -> Applied | None:
        return apply(self.owner, self.archive, site_map, self.unmapped)

    def names(self) -> set[str]:
        return {str(name) for (name,) in ask(self.owner, "select concept_name from omop.concept")}

    def listed(self) -> list[dict[str, str]]:
        with self.unmapped.open(encoding="utf-8", newline="") as file:
            return list(csv.DictReader(file))

    def routes(self) -> set[int]:
        """What the route `orale` means in the rows of OMOP."""
        question = (
            "select distinct route_concept_id from omop.drug_exposure "
            "where route_source_value = 'orale'"
        )
        return {int(str(concept)) for (concept,) in ask(self.owner, question)}


@pytest.fixture
def site(server: Server, tmp_path: Path) -> Iterator[Site]:
    made = Site(server, tmp_path)
    yield made
    made.owner.close()


@pytest.fixture
def loaded(site: Site, deposit: Deposit, pseudonymised: Pseudonymise) -> Site:
    """The same, once a source has deposited patients."""
    with site.server.connect(site.name, LOADS) as loader:
        load(pseudonymised(deposit), loader)
    return site


def test_a_vocabulary_gives_a_meaning_to_what_is_already_there(loaded: Site) -> None:
    question = "select distinct gender_concept_id from omop.person"
    assert ask(loaded.owner, question) == [(0,)]
    loaded.give()
    applied = loaded.apply()
    assert applied is not None
    assert (applied.version, applied.concepts, applied.people) == (VERSION, len(CONCEPTS), 12)
    assert set(ask(loaded.owner, question)) == {(FIRST + 1,), (FIRST + 2,)}


def test_the_same_files_change_nothing(loaded: Site) -> None:
    loaded.give()
    assert loaded.apply() is not None
    before = ask(loaded.owner, "select xmin::text from omop.person")
    assert loaded.apply() is None
    assert ask(loaded.owner, "select xmin::text from omop.person") == before


def test_a_new_vocabulary_takes_the_place_of_the_one_before(site: Site) -> None:
    site.give()
    site.apply()
    newer = athena("v5.0 28-FEB-27", [("Route", "SNOMED", "r2", 'Said "by mouth"\\, once', "S")])
    newer["CONCEPT"] = [row for row in newer["CONCEPT"] if row[1] != "Hemoglobin"]
    site.give(newer)
    applied = site.apply()
    assert applied is not None
    assert applied.version == "v5.0 28-FEB-27"
    # Athena quotes nothing: what looks like a quote is part of a name.
    assert 'Said "by mouth"\\, once' in site.names()
    assert "Hemoglobin" not in site.names()


def test_what_looks_codes_up_is_as_fast_after_as_before(site: Site) -> None:
    question = "select indexdef from pg_indexes where schemaname = 'omop' order by 1"
    before = ask(site.owner, question)
    site.give()
    site.apply()
    assert ask(site.owner, question) == before
    counted = "select count(*) > 0 from pg_stats where schemaname = 'omop' and tablename = %s"
    for table in ("concept", "vocabulary"):
        assert site.owner.execute(counted, [table]).fetchone() == (True,), table


def test_what_the_site_maps_is_applied_without_the_archive_again(site: Site) -> None:
    """Millions of rows stay where they are when one line of the site's changes."""
    question = "select pg_relation_filenode('omop.concept')"
    site.give()
    site.apply()
    before = ask(site.owner, question)
    assert site.apply(site.says()) is not None
    assert ask(site.owner, question) == before


def test_a_deposit_being_loaded_is_waited_for(site: Site) -> None:
    """It reads the vocabulary: emptied under it, each would wait for the other."""
    site.give()
    waits = "select count(*) from pg_locks where locktype = 'advisory' and not granted"
    with (
        ThreadPoolExecutor(1) as beside,
        site.server.connect(site.name, LOADS) as loader,
    ):
        with loader.transaction():
            loader.execute("set local lock_timeout = '5s'")
            loader.execute("select pg_advisory_xact_lock(%s)", [LOCK])
            applied = beside.submit(site.apply)
            until = time.monotonic() + 20
            while ask(loader, waits) == [(0,)] and time.monotonic() < until:
                time.sleep(0.02)
            assert ask(loader, "select count(*) from omop.concept") == [(0,)]
        assert applied.result(timeout=60) is not None


def _without_a_file(rows: Rows, archive: Path) -> None:
    written(archive, rows)
    with zipfile.ZipFile(archive) as given:
        kept = {name: given.read(name) for name in given.namelist() if name != "DOMAIN.csv"}
    with zipfile.ZipFile(archive, "w") as again:
        for name, content in kept.items():
            again.writestr(name, content)


def _with_other_columns(rows: Rows, archive: Path) -> None:
    written(archive, rows)
    with zipfile.ZipFile(archive) as given:
        kept = {name: given.read(name) for name in given.namelist()}
    kept["DOMAIN.csv"] = kept["DOMAIN.csv"].replace(b"domain_name", b"name_of_domain")
    with zipfile.ZipFile(archive, "w") as again:
        for name, content in kept.items():
            again.writestr(name, content)


def _with_a_value_out_of_place(rows: Rows, archive: Path) -> None:
    rows["DOMAIN"].append(("Made up", "Made up", "not a number"))
    written(archive, rows)


def _cut_short(rows: Rows, archive: Path) -> None:
    written(archive, rows)
    archive.write_bytes(archive.read_bytes()[:-400])


def _altered(rows: Rows, archive: Path) -> None:
    written(archive, rows)
    content = bytearray(archive.read_bytes())
    content[200] ^= 0xFF
    archive.write_bytes(bytes(content))


def _with_two_files_for_a_table(rows: Rows, archive: Path) -> None:
    written(archive, rows)
    with zipfile.ZipFile(archive, "a") as given:
        given.writestr("before/DOMAIN.csv", given.read("DOMAIN.csv"))


def _locked(rows: Rows, archive: Path) -> None:
    """Says of every file that a password locks it, in the archive's directory."""
    written(archive, rows)
    entry = b"PK\x01\x02"
    content = archive.read_bytes()
    first = content.index(entry)
    directory = [entry + held for held in content[first:].split(entry)[1:]]
    marked = b"".join(held[:8] + bytes([held[8] | 1]) + held[9:] for held in directory)
    archive.write_bytes(content[:first] + marked)


def _without_a_version(rows: Rows, archive: Path) -> None:
    rows["VOCABULARY"] = [row for row in rows["VOCABULARY"] if row[0] != "None"]
    written(archive, rows)


def _with_an_empty_version(rows: Rows, archive: Path) -> None:
    rows["VOCABULARY"] = [
        tuple("" if value == "v5.0 28-FEB-27" else value for value in row)
        for row in rows["VOCABULARY"]
    ]
    written(archive, rows)


@pytest.mark.parametrize(
    ("spoil", "told"),
    [
        (_without_a_file, "it has no file for domain"),
        (_with_other_columns, "the columns of `domain` are not those of OMOP"),
        (_with_a_value_out_of_place, "`domain`: invalid input syntax for type integer"),
        (_cut_short, "the archive cannot be read"),
        (_altered, "the archive cannot be read"),
        (_with_two_files_for_a_table, "holds two files for `domain`"),
        (_locked, "the archive cannot be read"),
        (_without_a_version, "does not say which version"),
        (_with_an_empty_version, "does not say which version"),
    ],
)
def test_an_archive_that_is_not_whole_changes_nothing(
    loaded: Site, spoil: Callable[[Rows, Path], None], told: str
) -> None:
    loaded.give()
    loaded.apply()
    held = loaded.names()
    spoil(athena("v5.0 28-FEB-27", [("Route", "SNOMED", "r2", "Newer", "S")]), loaded.archive)
    with pytest.raises(VocabularyError, match=re.escape(told)):
        loaded.apply()
    assert loaded.names() == held
    assert ask(loaded.owner, "select version from core.vocabulary") == [(VERSION,)]


def test_the_site_maps_what_the_vocabulary_does_not(loaded: Site) -> None:
    loaded.give()
    loaded.apply()
    assert loaded.routes() == {0}
    (oral,) = [FIRST + n for n, concept in enumerate(CONCEPTS) if concept[3] == "Oral"]
    applied = loaded.apply(loaded.says(f"eds:voie,orale,{oral}"))
    assert applied is not None
    assert loaded.routes() == {oral}
    # What it says no more is no longer meant.
    assert loaded.apply() is not None
    assert loaded.routes() == {0}


@pytest.mark.parametrize(
    ("line", "told"),
    [
        ("voie,orale,{oral}", "line 2: `voie` `orale` is of no kind the warehouse looks up"),
        ("eds:voie,orale,1", "has a concept the vocabulary does not hold (1)"),
        ("eds:voie,orale,{old}", "has a concept that is not a standard one"),
        ("eds:voie,orale,{gone}", "has a concept that is not a standard one, or no longer"),
        ("eds:voie,orale,{unit}", "has a concept of the domain Unit"),
        ("eds:voie,orale,{oral}\neds:voie,orale,{oral}", "line 3: `eds:voie` `orale` is said"),
        ("eds:voie,orale,oral", "line 2: `oral` is not a concept's number"),
        ("eds:voie,orale,9999999999", "line 2: `9999999999` is not a concept's number"),
        ("eds:voie,,{oral}", "line 2: a code is not usable"),
        ("eds:voie,orale", "line 2 has not as many fields"),
        (f"eds:voie,{'o' * 51},{{oral}}", "line 2: source_code is not usable"),
    ],
)
def test_what_the_site_says_wrongly_is_told_and_changes_nothing(
    site: Site, line: str, told: str
) -> None:
    old: Concept = ("Route", "SNOMED", "r0", "By mouth, of old", None)
    gone: Concept = ("Route", "SNOMED", "r1", "By mouth, withdrawn", "S")
    rows = athena(concepts=[old, gone])
    rows["CONCEPT"][-1] = (*rows["CONCEPT"][-1][:-1], "D")
    site.give(rows)
    site.apply()
    numbers = {name: FIRST + n for n, (*_, name, _) in enumerate([*CONCEPTS, old, gone])}
    given = line.format(
        oral=numbers["Oral"],
        old=numbers["By mouth, of old"],
        gone=numbers["By mouth, withdrawn"],
        unit=numbers["kilogram"],
    )
    with pytest.raises(VocabularyError, match=re.escape(told)):
        site.apply(site.says(*given.split("\n")))
    assert ask(site.owner, "select map from core.vocabulary") == [(None,)]


def test_a_file_of_other_columns_or_not_text_is_refused(site: Site) -> None:
    site.give()
    with pytest.raises(VocabularyError, match="has other columns than"):
        site.apply(site.says(header="source_code;target_concept_id"))
    path = site.says()
    path.write_bytes(b"\xe9\xff")
    with pytest.raises(VocabularyError, match="not comma-separated text in UTF-8"):
        site.apply(path)


def test_the_faults_of_a_file_are_told_together_and_not_all(site: Site) -> None:
    site.give()
    with pytest.raises(VocabularyError, match=r"line 11: .*; and 5 more$") as told:
        site.apply(site.says(*(f"eds:voie,v{number},1" for number in range(15))))
    assert "line 12" not in str(told.value)


def test_the_codes_without_a_concept_are_listed_for_the_site_to_map(
    site: Site, tmp_path: Path, pseudonymised: Pseudonymise
) -> None:
    """The commonest first; filled in, the list is a file the site can give."""
    with site.server.connect(site.name, LOADS) as loader:
        load(pseudonymised(Deposit(tmp_path / "more", patients=40)), loader)
    site.give()
    applied = site.apply()
    assert applied is not None
    listed = site.listed()
    assert [list(line) for line in listed[:1]] == [[*SAYS, *BESIDE]]
    counts = [int(line["rows"]) for line in listed]
    assert counts == sorted(counts, reverse=True)
    assert "29463-7" not in {line["source_code"] for line in listed}
    assert oct(site.unmapped.stat().st_mode & 0o777) == "0o600"
    (orale,) = [line for line in listed if line["source_code"] == "orale"]
    (oral,) = [FIRST + n for n, concept in enumerate(CONCEPTS) if concept[3] == "Oral"]
    orale["target_concept_id"] = str(oral)
    filled = site.says(
        *(",".join(line.values()) for line in listed), header=",".join([*SAYS, *BESIDE])
    )
    assert site.apply(filled) is not None
    assert site.routes() == {oral}
    assert "orale" not in {line["source_code"] for line in site.listed()}


def test_the_list_is_made_again_from_what_was_deposited_since(
    site: Site, tmp_path: Path, pseudonymised: Pseudonymise
) -> None:
    """A site gives its vocabulary first, and its sources deposit after."""
    site.give()
    site.apply()
    assert site.listed() == []
    with site.server.connect(site.name, LOADS) as loader:
        load(pseudonymised(Deposit(tmp_path / "more", patients=40)), loader)
        # A deposit being loaded neither waits for it nor shows in it.
        with loader.transaction():
            loader.execute("select pg_advisory_xact_lock(%s)", [LOCK])
            site.owner.execute("set lock_timeout = '2s'")
            kinds = list_unmapped(site.owner, site.unmapped)
    assert "orale" in {line["source_code"] for line in site.listed()}
    (routes,) = [kind for kind in kinds if kind.name == "eds:voie"]
    assert routes.without == routes.codes > 0
    # Nothing of the work is left, in the warehouse or in the session.
    assert list_unmapped(site.owner, site.unmapped) == kinds


def test_a_vocabulary_that_is_not_applied_leaves_the_list_there_was(
    loaded: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(apart, "RESTS", 0)
    monkeypatch.setattr(apart, "TRIES", 1)
    loaded.unmapped.write_text("as it was\n", encoding="utf-8")
    loaded.give()
    with loaded.server.connect(loaded.name) as reader, reader.transaction():
        hold(reader)
        with pytest.raises(InTheWayError):
            loaded.apply()
    assert loaded.unmapped.read_text(encoding="utf-8") == "as it was\n"
    assert loaded.apply() is not None
    assert loaded.unmapped.read_text(encoding="utf-8") != "as it was\n"


def test_a_code_few_people_bear_is_counted_and_not_listed(
    site: Site, deposit: Deposit, pseudonymised: Pseudonymise
) -> None:
    """Who maps codes need not learn that somebody has a rare disease."""

    def rare(rows: list[dict[str, str]]) -> None:
        for row in rows:
            row["code_cim10"] = "E112"
        rows[0]["code_cim10"] = "A809"

    deposit.change("diagnostic", rare)
    with site.server.connect(site.name, LOADS) as loader:
        load(pseudonymised(deposit), loader)
    site.give()
    applied = site.apply()
    assert applied is not None
    (diagnoses,) = [kind for kind in applied.kinds if kind.name == "CIM10"]
    assert (diagnoses.codes, diagnoses.without) == (2, 2)
    assert diagnoses.rows == diagnoses.rows_without
    people = ask(site.owner, "select count(distinct patient_id) from core.diagnostic")
    assert int(str(people[0][0])) >= FEWEST_PEOPLE
    codes = {line["source_code"] for line in site.listed()}
    assert "E112" in codes
    assert "A809" not in codes


def test_the_classifications_an_archive_lacks_are_told(site: Site) -> None:
    site.give()
    applied = site.apply()
    assert applied is not None
    assert applied.absent == ("ATC", "CCAM", "CIM10", "ICD10")


def test_the_classifications_told_are_those_codes_are_looked_up_in() -> None:
    text = (TRANSFORMS / "2_concepts.sql").read_text(encoding="utf-8")
    ways = re.findall(r"^        \('\w+', '(\w+)', ", text, re.MULTILINE)
    assert set(LOOKED_UP) == set(ways)


def test_who_loads_deposits_does_not_change_the_vocabulary(site: Site) -> None:
    site.give()
    site.apply()

    def refused(connection: Connection, statement: str) -> None:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            connection.execute(statement.encode())

    with site.server.connect(site.name, LOADS) as loader:
        for statement in ("delete from core.vocabulary", "truncate omop.concept"):
            refused(loader, statement)
