"""What a deposit is accepted with, refused for, and what the report says of it."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path

import pytest

from eds.intake.deposit import (
    LINES_GIVEN,
    LONGEST_MANIFEST,
    MANIFEST,
    RULE_TEXTS,
    RefusedDepositError,
    Rule,
    read_manifest,
    render_report,
)
from eds.intake.dictionary import OPPOSITION, platform_dictionary
from eds.intake.sources import years_before
from tests.intake.deposits import CHECKED, EXTRACTED, Deposit

SENTENCE = "Patiente vue ce jour, se dit fatiguée."
ALL = [table.id for table in platform_dictionary().tables]


def test_a_deposit_written_as_asked_is_accepted_whole(deposit: Deposit) -> None:
    checked = deposit.check()
    assert checked.report.accepted
    assert checked.report.faults == ()
    for count in checked.report.tables:
        kept = list(checked.rows(count.table))
        assert len(kept) == count.kept == count.rows == len(deposit.rows(count.table)) > 0


def test_columns_may_come_in_any_order_and_after_a_mark(deposit: Deposit) -> None:
    fields = list(reversed(deposit.dictionary.by_id["acte"].by_id))
    before = list(deposit.check().rows("acte"))
    deposit.write("acte", deposit.rows("acte"), fields)
    # The mark a spreadsheet writes at the head of a file in UTF-8.
    deposit.file("acte").write_bytes(b"\xef\xbb\xbf" + deposit.file("acte").read_bytes())
    deposit.seal("acte", len(before))
    assert list(deposit.check().rows("acte")) == before


# The source.


def test_a_source_the_site_did_not_declare_is_refused(deposit: Deposit) -> None:
    deposit.manifest(lambda said: said.update(source="autre-source"))
    report = deposit.check().report
    assert [refusal.rule for refusal in report.refusals] == [Rule.UNDECLARED_SOURCE]
    # Nothing of the deposit was read, and the name it gave itself is not repeated.
    assert report.tables == ()
    assert "autre-source" not in render_report(report)


def test_a_research_past_its_time_is_refused(deposit: Deposit) -> None:
    last = CHECKED.date()
    deposit.source.update(nature="research", protocol="0001", kept_until=last)
    assert deposit.refused_for() == set()
    assert deposit.refused_for(CHECKED + timedelta(days=1)) == {Rule.EXPIRED_SOURCE}


def test_a_source_deposits_the_tables_it_declared_and_no_other(deposit: Deposit) -> None:
    deposit.source["tables"] = [table for table in ALL if table != "mesure"]
    assert deposit.refused_for() == {Rule.TABLES, Rule.UNDECLARED_FILE}
    deposit.file("mesure").unlink()
    deposit.manifest(lambda said: said["tables"].pop("mesure"))
    assert deposit.refused_for() == set()


# Its shape.


def test_a_field_the_dictionary_does_not_declare_is_refused(deposit: Deposit) -> None:
    rows = [row | {"commentaire": SENTENCE} for row in deposit.rows("sejour")]
    deposit.write("sejour", rows, [*deposit.dictionary.by_id["sejour"].by_id, "commentaire"])
    checked = deposit.check()
    [refusal] = checked.report.refusals
    # The place of the column, not its name, which could be anything.
    assert (refusal.rule, refusal.table, refusal.about) == (
        Rule.UNKNOWN_FIELD,
        "sejour",
        "colonne 9",
    )
    with pytest.raises(RefusedDepositError):
        next(checked.rows("patient"))


@pytest.mark.parametrize(
    "column", ["genotype", "resultat_genetique", "latitude", "longitude", "iris"]
)
def test_genetic_results_and_places_have_no_field_to_come_in(deposit: Deposit, column: str) -> None:
    for table in ("patient", "biologie"):
        assert column not in deposit.dictionary.by_id[table].by_id
        rows = [row | {column: "1"} for row in deposit.rows(table)]
        deposit.write(table, rows, [*deposit.dictionary.by_id[table].by_id, column])
        assert deposit.refused_for() == {Rule.UNKNOWN_FIELD}
        deposit.write(table, [{k: v for k, v in row.items() if k != column} for row in rows])


def test_a_genetic_test_has_no_code_to_come_in_under(deposit: Deposit) -> None:
    # A real LOINC code, for the sequence variants of a gene: not one of the dictionary's.
    deposit.change("biologie", lambda rows: rows[0].update(code_loinc="21636-6"))
    assert deposit.faults() == {("biologie", "code_loinc", Rule.WRONG_VALUE)}
    assert deposit.refused_for() == {Rule.TOO_MANY_FAULTS}


def test_text_is_refused_in_every_field(deposit: Deposit) -> None:
    for table in deposit.dictionary.tables:
        rows = deposit.rows(table.id)
        for name in table.by_id:
            deposit.write(table.id, [rows[0] | {name: SENTENCE}, *rows[1:]])
            checked = deposit.check()
            assert not checked.report.accepted, f"{table.id}.{name}"
            assert SENTENCE not in checked.report.model_dump_json()
            assert SENTENCE not in render_report(checked.report)
        deposit.write(table.id, rows)
    assert deposit.check().report.accepted


def test_a_document_is_refused(deposit: Deposit) -> None:
    (deposit.folder / "courrier-jeanne-aubepine.pdf").write_bytes(b"%PDF-1.7")
    report = deposit.check().report
    assert [(refusal.rule, refusal.about) for refusal in report.refusals] == [
        (Rule.UNDECLARED_FILE, "1")
    ]
    assert "aubepine" not in render_report(report)


def test_a_missing_or_repeated_column_is_refused(deposit: Deposit) -> None:
    rows, fields = deposit.rows("acte"), list(deposit.dictionary.by_id["acte"].by_id)
    deposit.write(
        "acte", [{k: v for k, v in r.items() if k != "date_acte"} for r in rows], fields[:2]
    )
    assert deposit.refused_for() == {Rule.MISSING_FIELD}
    deposit.write("acte", rows, [*fields, "date_acte"])
    assert deposit.refused_for() == {Rule.REPEATED_FIELD}
    deposit.file("acte").write_bytes(b"")
    deposit.seal("acte", 0)
    assert deposit.refused_for() == {Rule.MISSING_FIELD}


@pytest.mark.parametrize("mark", [";", "\t"])
def test_another_separator_is_called_by_its_name(deposit: Deposit, mark: str) -> None:
    """What a French spreadsheet writes by default."""
    path = deposit.file("acte")
    path.write_text(path.read_text(encoding="utf-8").replace(",", mark), encoding="utf-8")
    deposit.seal("acte", 1)
    assert deposit.refused_for() == {Rule.SEPARATOR}


def test_what_is_not_a_plain_folder_is_refused(deposit: Deposit, tmp_path: Path) -> None:
    elsewhere = tmp_path / "elsewhere.csv"
    shutil.move(deposit.file("acte"), elsewhere)
    deposit.file("acte").symlink_to(elsewhere)
    assert deposit.refused_for() == {Rule.NOT_A_DEPOSIT}
    deposit.file("acte").unlink()
    assert deposit.refused_for() == {Rule.MISSING_FILE}
    deposit.file("acte").mkdir()
    assert deposit.refused_for() == {Rule.NOT_A_DEPOSIT}
    shutil.rmtree(deposit.folder)
    assert deposit.refused_for() == {Rule.NOT_A_DEPOSIT}


def test_a_link_put_in_place_of_a_file_is_not_followed(deposit: Deposit, tmp_path: Path) -> None:
    """Were it put there after the folder was looked at."""
    read_manifest(deposit.folder)
    shutil.move(deposit.folder / MANIFEST, tmp_path / "elsewhere.json")
    (deposit.folder / MANIFEST).symlink_to(tmp_path / "elsewhere.json")
    with pytest.raises(ValueError, match="not a manifest"):
        read_manifest(deposit.folder)


# Its manifest.


@pytest.mark.parametrize(
    "change",
    [
        lambda said: said.update(format="other"),
        lambda said: said.update(version=2),
        lambda said: said.update(deposit="jeanne-aubepine"),
        lambda said: said.update(extracted_at="2026-11-30T22:00:00"),
        lambda said: said.update(author="Jeanne Aubépine"),
        lambda said: said.pop("source"),
        lambda said: said["tables"]["acte"].update(rows=-1),
    ],
)
def test_a_manifest_written_otherwise_is_refused(
    deposit: Deposit, change: Callable[[dict[str, object]], object]
) -> None:
    deposit.manifest(change)
    report = deposit.check().report
    assert [refusal.rule for refusal in report.refusals] == [Rule.MANIFEST]
    assert "ubépine" not in render_report(report)


@pytest.mark.parametrize(
    "content", [b"", b"{", b"\xff\xfe", b"[]", b"[" * 5000, b" " * (LONGEST_MANIFEST + 1)]
)
def test_what_is_not_a_manifest_is_refused(deposit: Deposit, content: bytes) -> None:
    (deposit.folder / MANIFEST).write_bytes(content)
    assert deposit.refused_for() == {Rule.MANIFEST}


def test_a_manifest_says_each_thing_once(deposit: Deposit) -> None:
    path = deposit.folder / MANIFEST
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("{", '{"source": "autre",', 1), encoding="utf-8")
    assert deposit.refused_for() == {Rule.MANIFEST}


def test_a_file_changed_on_its_way_is_refused(deposit: Deposit) -> None:
    with deposit.file("diagnostic").open("a", encoding="utf-8") as file:
        file.write("\n")
    assert deposit.refused_for() == {Rule.ALTERED_FILE}


def test_rows_lost_before_the_file_was_sealed_are_noticed(deposit: Deposit) -> None:
    rows = deposit.rows("acte")
    deposit.write("acte", rows[1:])
    deposit.seal("acte", len(rows))
    [refusal] = deposit.check().report.refusals
    assert refusal.rule is Rule.ROW_COUNT
    assert refusal.about == f"{len(rows) - 1} au lieu de {len(rows)}"


@pytest.mark.parametrize("content", [b"\xe9\xe8", b'"sejour_id', b'sejour_id,"a"b'])
def test_a_file_that_is_not_the_text_asked_for_is_refused(deposit: Deposit, content: bytes) -> None:
    deposit.file("acte").write_bytes(content)
    deposit.seal("acte", 0)
    assert deposit.refused_for() == {Rule.NOT_TEXT}


def test_an_extraction_of_tomorrow_is_refused(deposit: Deposit) -> None:
    assert deposit.refused_for(EXTRACTED - timedelta(minutes=9)) == set()
    assert deposit.refused_for(EXTRACTED - timedelta(minutes=11)) == {Rule.FUTURE_EXTRACTION}


# Its rows.


@pytest.mark.parametrize(
    ("table", "values", "field", "rule"),
    [
        ("patient", {"nom": ""}, "nom", Rule.MISSING_VALUE),
        ("patient", {"date_naissance": "1850-01-01"}, "date_naissance", Rule.IMPLAUSIBLE_DATE),
        ("patient", {"source_deces": "sih", "date_deces": ""}, "source_deces", Rule.GIVEN_ALONE),
        ("patient", {"date_recueil": "2026-12-01"}, "date_recueil", Rule.AFTER_EXTRACTION),
        ("sejour", {"date_fin": "2001-01-01T00:00"}, "date_fin", Rule.OUT_OF_ORDER),
        ("sejour", {"patient_id": "inconnu"}, "patient_id", Rule.UNKNOWN_REFERENCE),
        ("acte", {"sejour_id": "inconnu"}, "sejour_id", Rule.UNKNOWN_REFERENCE),
        ("biologie", {"unite": "g/L"}, "unite", Rule.WRONG_UNIT),
        ("biologie", {"comparateur": "~"}, "comparateur", Rule.WRONG_VALUE),
        ("biologie", {"borne_inf": "9", "borne_sup": "1"}, "borne_sup", Rule.OUT_OF_ORDER),
        ("administration", {"unite": ""}, "unite", Rule.GIVEN_ALONE),
        ("administration", {"quantite": ""}, "unite", Rule.GIVEN_ALONE),
    ],
)
def test_a_wrong_row_is_named_by_its_line_and_its_fault(
    deposit: Deposit, table: str, values: dict[str, str], field: str, rule: Rule
) -> None:
    deposit.change(table, lambda rows: rows[-1].update(values))
    report = deposit.check().report
    fault = next(fault for fault in report.faults if fault.table == table)
    # The header is the first line.
    assert (fault.field, fault.rule, fault.rows) == (field, rule, 1)
    assert fault.lines == (len(deposit.rows(table)) + 1,)
    assert Rule.TOO_MANY_FAULTS in deposit.refused_for()


def test_a_row_without_the_date_it_was_collected_on_is_refused(deposit: Deposit) -> None:
    for table in deposit.dictionary.tables:
        rows = deposit.rows(table.id)
        deposit.write(table.id, [rows[0] | {table.collected: ""}, *rows[1:]])
        report = deposit.check().report
        assert not report.accepted
        fault = next(fault for fault in report.faults if fault.table == table.id)
        assert (fault.field, fault.rule) == (table.collected, Rule.MISSING_VALUE)
        deposit.write(table.id, rows)


def test_a_row_cut_short_is_a_fault(deposit: Deposit) -> None:
    path = deposit.file("acte")
    path.write_text(path.read_text(encoding="utf-8") + "IEP00000001\n\n", encoding="utf-8")
    deposit.seal("acte", len(deposit.rows("acte")) + 1)
    assert deposit.faults() == {("acte", None, Rule.ROW_SHAPE)}


def test_a_treatment_may_be_planned_and_nothing_else(deposit: Deposit) -> None:
    deposit.change("prescription", lambda rows: rows[0].update(date_fin="2027-06-30"))
    assert deposit.check().report.accepted
    deposit.change("prescription", lambda rows: rows[0].update(date_prescription="2027-06-30"))
    assert ("prescription", "date_prescription", Rule.AFTER_EXTRACTION) in deposit.faults()


def test_a_stay_is_its_patients_alone(deposit: Deposit) -> None:
    others = {row["sejour_id"]: row["patient_id"] for row in deposit.rows("sejour")}

    def swap(rows: list[dict[str, str]]) -> None:
        rows[0]["patient_id"] = next(p for p in others.values() if p != rows[0]["patient_id"])

    deposit.change("mesure", swap)
    assert deposit.faults() == {("mesure", "sejour_id", Rule.OTHER_OWNER)}


def test_a_source_allowed_some_faults_has_those_rows_set_aside(tmp_path: Path) -> None:
    deposit = Deposit(tmp_path / "example", patients=60)
    deposit.source["tolerated_percent"] = 5
    [lost, *_] = deposit.rows("patient")
    deposit.change("patient", lambda rows: rows[0].update(nom=""))
    checked = deposit.check()
    assert checked.report.accepted
    # What refers to a row set aside is set aside with it.
    for table in checked.report.tables:
        if table.table == OPPOSITION:
            assert table.kept == table.rows
            continue
        kept = list(checked.rows(table.table))
        assert len(kept) == table.kept < table.rows
        assert lost["patient_id"] not in {row.get("patient_id") for row in kept}
    deposit.source["tolerated_percent"] = 1
    assert deposit.refused_for() == {Rule.TOO_MANY_FAULTS}


def test_an_opposition_that_cannot_be_read_is_never_set_aside(tmp_path: Path) -> None:
    """Whatever the source is allowed: nobody would know that someone opposed."""
    deposit = Deposit(tmp_path / "example")
    deposit.source["tolerated_percent"] = 5
    right = deposit.rows(OPPOSITION)[0]
    deposit.write(OPPOSITION, [right] * 99 + [right | {"date_parole": ""}])
    report = deposit.check().report
    assert [(refusal.rule, refusal.table) for refusal in report.refusals] == [
        (Rule.TOO_MANY_FAULTS, OPPOSITION)
    ]
    # Nor is it ever too old to count.
    deposit.write(OPPOSITION, [right | {"date_parole": "2001-01-01"}])
    checked = deposit.check()
    assert checked.report.accepted
    assert len(list(checked.rows(OPPOSITION))) == 1


@pytest.mark.parametrize("fault", [{}, {"nom": ""}])
def test_an_identifier_given_twice_is_refused_whatever_is_allowed(
    tmp_path: Path, fault: dict[str, str]
) -> None:
    """Nothing says which of two patients the rows that name them are about."""
    deposit = Deposit(tmp_path / "example", patients=60)
    deposit.source["tolerated_percent"] = 5
    deposit.change("patient", lambda rows: rows.append(rows[0] | {"nom": "Vallon"}))
    assert Rule.REPEATED_KEY in deposit.refused_for()
    deposit.change("patient", lambda rows: rows[0].update(fault))
    assert Rule.REPEATED_KEY in deposit.refused_for()


def test_what_was_collected_too_long_ago_is_left_out_and_is_no_fault(deposit: Deposit) -> None:
    old = deposit.rows("sejour")[0]["sejour_id"]
    limit = years_before(CHECKED.date(), 20)

    def collected_on(day: date) -> None:
        deposit.change(
            "sejour",
            lambda rows: rows[0].update(date_debut=f"{day}T10:00", date_fin=f"{day}T11:00"),
        )

    collected_on(limit)
    assert len(list(deposit.check().rows("sejour"))) == len(deposit.rows("sejour"))
    collected_on(limit - timedelta(days=1))
    checked = deposit.check()
    assert checked.report.accepted
    assert checked.report.faults == ()
    # What was done during that stay goes with it.
    for count in checked.report.tables:
        assert old not in {row.get("sejour_id") for row in checked.rows(count.table)}
    assert next(c for c in checked.report.tables if c.table == "sejour").past_retention == 1


def test_twenty_years_before_a_leap_day() -> None:
    assert years_before(date(2024, 2, 29), 20) == date(2004, 2, 29)
    assert years_before(date(2024, 2, 29), 1) == date(2023, 2, 28)


# What is said of it.


def test_the_report_gives_the_first_lines_of_a_fault_and_counts_the_rest(deposit: Deposit) -> None:
    def blur(rows: list[dict[str, str]]) -> None:
        for row in rows:
            row["valeur"] = "environ 12"

    deposit.change("biologie", blur)
    rows = len(deposit.rows("biologie"))
    report = deposit.check().report
    [fault] = report.faults
    assert fault.rows == rows > LINES_GIVEN
    assert fault.lines == tuple(range(2, 2 + LINES_GIVEN))
    shown = render_report(report)
    assert shown.startswith("# Dépôt refusé")
    assert f"| {rows} | 2, 3, 4, 5, 6, 7, 8, 9, 10, 11… |" in shown
    assert "environ" not in shown


def test_every_rule_is_explained() -> None:
    assert set(RULE_TEXTS) == set(Rule)
