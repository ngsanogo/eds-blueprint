"""What the checks find in a sheet, and what it is written again as."""

from __future__ import annotations

import time
from typing import NamedTuple

import pytest
from psycopg import Connection

from eds.airlock.exports import Check, ExportError, Reason, submit
from eds.database import DATABASES, prepare
from tests.airlock.conftest import Open
from tests.databases import Server


class Screened(NamedTuple):
    refused_for: list[str]
    lines: int
    clean: str


def screen(owner: Connection, sheet: str, *counts: str) -> Screened:
    row = owner.execute(
        "select refused_for, lines, clean from airlock.screen(%s, %s::text[])", [sheet, [*counts]]
    ).fetchone()
    assert row is not None
    return Screened(*row)


@pytest.fixture
def owner(workspaces: Open) -> Connection:
    return workspaces(None)


TABLE = "annee;sexe;effectif\n2020;F;52\n2020;H;48\n2021;F;0\n2021;H;11\n"


def test_a_table_of_large_counts_passes(owner: Connection) -> None:
    assert screen(owner, TABLE, "effectif") == ([], 4, TABLE)


@pytest.mark.parametrize(
    "title",
    [
        "nom", "Nom", "NOM", " nom ", "prénom", "Prenom", "nom_naissance", "nom du patient",
        "NIR", "ipp", "IEP", "person_id", "personId", "id", "ID patient", "visit_occurrence_id",
        "person_source_value", "numéro de séjour", "e-mail", "Courriel", "téléphone", "adresse",
        "pseudonyme", "date_naissance", "birth_datetime", "given_name", "patient",
        "identifiant", "identifiant_patient", "patientid", "IDPATIENT", "patient_nom",
        "noms patients", "nom complet", "Nom usager", "nom de jeune fille", "nom du médecin",
        "n° patient", "Nº patient", "numéro de dossier", "NUMÉRO DE SÉJOUR", "NIP", "NDA",
        "matricule", "DDN", "né(e) le", "naissance", "date de décès", "death_date", "code patient",
        # As the files of a hospital's information department shorten them.
        "NUM_SEJ", "NUM_PAT", "no_patient", "NUMIPP", "NUMSEJ", "idt_patient", "USUBJID",
        "num_venue", "n° d'admission", "n° sécu", "NSS", "numéro d'inclusion", "patnum",
        "no dossier",
        "DATENAISSANCE", "DATE_NAIS", "date_naiss", "DT_NAISS", "date_dc", "jour du décès",
        "NOM_PAT", "NOMPRENOM", "nom de la mère", "initiales", "patient_source_value", "nompat",
    ],
)  # fmt: skip
def test_a_title_that_names_someone_is_refused(owner: Connection, title: str) -> None:
    for written in (title, f'"{title}"', f"\N{ZERO WIDTH NO-BREAK SPACE}{title}"):
        found = screen(owner, f"{written};effectif\nx;20\n", "effectif")
        assert found.refused_for == [Check.IDENTIFIER], written


@pytest.mark.parametrize(
    "title",
    [
        "annee", "sexe", "nb_patients", "nombre de personnes", "nom_medicament", "drug_name",
        "condition_concept_id", "concept_id", "année de naissance", "service", "numerateur",
        "identique", "moyenne", "patients", "number of stays", "naissances", "nombre de décès",
        "poids de naissance", "lieu de décès", "jours avant décès", "nom du service",
        "pseudo R2", "number of visits per patient", "nombre de patients par nom de médicament",
        "nom usuel du médicament", "nom complet du GHM", "vocabulary_id", "domain_id",
        "adressé par", "durée de séjour", "séjours", "n_patients", "type de séjour", "visites",
        "département", "classe d'âge", "diagnostic", "p-value", "IC95%", "écart-type", "DMS",
        "taux de décès à 30 jours", "numéro du trimestre", "mode d'admission", "source",
    ],
)  # fmt: skip
def test_a_title_that_names_nobody_passes(owner: Connection, title: str) -> None:
    assert screen(owner, f"{title};effectif\nx;20\n", "effectif").refused_for == []


@pytest.mark.parametrize(
    "value",
    [
        "camille@example.org", "écrire à camille@example.org", "0612345678", "06 12 34 56 78",
        "+33612345678", "1850578006084", "185057800608491", "2 85 05 2A 006 084 36",
        "0123456789abcdef0123456789ABCDEF", "01234567-89ab-cdef-0123-456789abcdef",
        "Tel 0612345678", "06\u00a012\u00a034\u00a056\u00a078", "+33 (0)6 12 34 56 78",
        "+33.6.12.34.56.78", "0033 6 12 34 56 78",
        "\uff10\uff16\uff11\uff12\uff13\uff14\uff15\uff16\uff17\uff18",
        "NIR 185057800608491", "1.85.05.78.006.084.91", "1-85-05-78-006-084", "185057800608491.0",
        "1\u00a085\u00a005\u00a078\u00a0006\u00a0084\u00a091", "camille\uff20example.org",
        "01234567 89abcdef 01234567 89abcdef",
        "0612345678,0123456789", "1850578006084,91", "00 33 6 12 34 56 78", "(06) 12 34 56 78",
        "1 850 578 006 084", "1.850.578.006.084", "185\u202f057\u202f800\u202f608\u202f491",
    ],
)  # fmt: skip
def test_a_value_that_points_to_someone_is_refused(owner: Connection, value: str) -> None:
    found = screen(owner, f"libelle;effectif\n{value};20\n", "effectif")
    assert Check.IDENTIFIER in found.refused_for


@pytest.mark.parametrize(
    "value",
    [
        "E11.9", "44054006", "2020-01", "12,5", "-3", "-", "< 5 ans", "-3,5 %", "+33", "-1.2E-05",
        "2020-01-02 10:11:12", "01/02/2020 10:11", "123456789012",
        # As many digits as a national number or a pseudonym, which is how R writes a share.
        "0.185057800608491", "1.85057800608491", "0.0612345678",
        "1.85057800608491 (0.185057800608491; 2.85057800608491)",
        # The code of a medicine, a list of codes, large numbers, an interval.
        "3400930000000", "01, 02, 03, 04, 05", "1 234 567", "1 234 567 (1 123 456 - 1 345 678)",
        "12 (3,4 %)", "45,2 ± 12,3", "0,85 [0,72 ; 0,98]", "p < 0,001", "2019-2020", "J30",
    ],
)  # fmt: skip
def test_a_value_that_points_to_nobody_passes(owner: Connection, value: str) -> None:
    sheet = f'libelle;effectif\n"{value}";20\n'
    assert screen(owner, sheet, "effectif").refused_for == []


def test_one_line_per_person_is_refused_whatever_its_titles(owner: Connection) -> None:
    """Nothing says how many people a line is about: it may be one."""
    people = "age;sexe;diagnostic\n45;F;E11\n46;H;I10\n"
    for sign in (";", ",", "\t"):
        assert screen(owner, people.replace(";", sign)).refused_for == [Check.NO_COUNT]


def test_a_count_of_what_happened_to_nobody_says_nothing_of_the_lines(owner: Connection) -> None:
    people = "age;sexe;diagnostic;deces\n45;F;E11;0\n46;H;I10;0\n"
    assert screen(owner, people, "deces").refused_for == [Check.NO_COUNT]


def test_the_checks_read_alike_whatever_language_the_server_was_installed_in(
    server: Server,
) -> None:
    wanted = DATABASES["workspaces"]._replace(name="test_of_another_language")
    server.make("workspaces")
    with server.connect("postgres") as owner:
        owner.execute(
            b"create database test_of_another_language owner eds_workspaces_owner "
            b"encoding 'UTF8' locale 'C' template template0"
        )
    prepare(server.connect, wanted)
    with server.connect(wanted.name) as owner:
        for title in ("PR\u00c9NOM", "NUM\u00c9RO DE S\u00c9JOUR"):
            found = screen(owner, f"{title};effectif\nx;20\n", "effectif")
            assert found.refused_for == [Check.IDENTIFIER], title
        # Elsewhere than in the language C, an accent is part of a word and has its capital.
        found = screen(owner, "age;effectif\nEXTR\u00caME;20\n", "effectif")
        assert found.refused_for == [Check.EXTREME]
        for sheet in ("B\u00e9n\u00b0 patient;n\nx;20\n", "lot;n\nqualit\u00e90612345678;20\n"):
            assert screen(owner, sheet, "n").refused_for == [], sheet


@pytest.mark.parametrize("count", ["1", "3", "10", "10.0", "10,00", '"10"', " 10 "])
def test_a_count_of_ten_or_fewer_is_refused(owner: Connection, count: str) -> None:
    found = screen(owner, f"annee;effectif\n2020;{count}\n2021;40\n", "effectif")
    assert found.refused_for == [Check.SMALL_COUNT]


@pytest.mark.parametrize(
    "count",
    ["0", "11", "11.0", "999999999999", "1 200", "1\u202f200", "12\u00a0345\u00a0678", "1e+05"],
)
def test_a_larger_count_or_none_at_all_passes(owner: Connection, count: str) -> None:
    sheet = f"annee;effectif\n2020;{count}\n2021;40\n"
    assert screen(owner, sheet, "effectif").refused_for == []


@pytest.mark.parametrize(
    "count", ["", "<11", "ns", "10.5", "-4", "1 20", "1,200", "1.5e+05", "9999999999999"]
)
def test_a_count_that_is_hidden_or_no_number_is_refused(owner: Connection, count: str) -> None:
    found = screen(owner, f"annee;effectif\n2020;{count}\n", "effectif")
    assert Check.UNREADABLE_COUNT in found.refused_for


def test_every_column_of_counts_is_checked(owner: Connection) -> None:
    sheet = "annee;total;deces\n2020;100;3\n"
    assert screen(owner, sheet, "total", "deces").refused_for == [Check.SMALL_COUNT]


@pytest.mark.parametrize(
    "title",
    [
        "age_min", "Maximum", "durée minimale", "maxSejour", "age mini", "p99", "plus âgé",
        "agemax", "étendue", "Médiane [min-max]", "durée min", "âge (min)", "dose maximale",
    ],
)  # fmt: skip
def test_the_youngest_or_the_longest_is_somebodys(owner: Connection, title: str) -> None:
    found = screen(owner, f"service;{title};effectif\na;12;20\n", "effectif")
    assert found.refused_for == [Check.EXTREME]


def test_so_is_a_column_that_is_said_to_count(owner: Connection) -> None:
    found = screen(owner, "service;age_max;n\na;97;20\n", "age_max", "n")
    assert found.refused_for == [Check.EXTREME]


@pytest.mark.parametrize(
    "title",
    [
        "durée (min)", "délai moyen (min)", "DFG (mL/min/1,73m²)", "IC95% min", "borne_max",
        "ci_95_max", "mini-mental", "albumine", "vitamine D", "durée en minutes", "administration",
    ],
)  # fmt: skip
def test_a_minute_or_the_bound_of_an_interval_is_nobodys(owner: Connection, title: str) -> None:
    for sheet in (f"{title};n\n12;20\n", f"mesure;n\n{title};20\n"):
        assert screen(owner, sheet, "n").refused_for == [], sheet


@pytest.mark.parametrize("value", ["30 min", "< 10 min", "mL/min", "10-20min", "Mini-Mental (MMS)"])
def test_neither_is_a_length_of_time(owner: Connection, value: str) -> None:
    assert screen(owner, f"mesure;n\n{value};20\n", "n").refused_for == []


@pytest.mark.parametrize(
    "value",
    [
        "min", "Max.", "MINI", "extrême", "p99", "Min - Max", "Median [Min, Max]",
        "Médiane [min-max]", "Âge maximum", "Étendue", "Range", "Maximum d'âge",
    ],
)  # fmt: skip
def test_so_is_a_line_that_says_it_is_one(owner: Connection, value: str) -> None:
    found = screen(owner, f"mesure;age;effectif\nmoyenne;45;200\n{value};97;200\n", "effectif")
    assert found.refused_for == [Check.EXTREME]


def test_a_text_longer_than_a_name_is_refused(owner: Connection) -> None:
    assert screen(owner, f"a;n\n{'x' * 255};20\n", "n").refused_for == []
    assert screen(owner, f"a;n\n{'x' * 256};20\n", "n").refused_for == [Check.LONG_TEXT]


@pytest.mark.parametrize(
    "value",
    [
        "=1+1",
        "@SUM(A1)",
        "+cmd",
        "-cmd|x",
        "+1+1",
        "-2+3+cmd|' /C calc'!A0",
        "\uff1d1+1",
        "\uff0b1",
        "-1 (A1)",
        "-1 (SUM(1;2))",
        "- cmd|x",
        "- A1+B2",
        "-2;=1+1",
        # Cut by a spreadsheet that expects commas.
        "x,=1+1,y",
        "x, @SUM(A1)",
        "x,-2+3+cmd|y",
        "x;\uff1d1+1",
    ],
)
def test_what_a_spreadsheet_would_run_is_refused(owner: Connection, value: str) -> None:
    found = screen(owner, f'a;n\n"{value}";20\n', "n")
    assert found.refused_for == [Check.FORMULA]


@pytest.mark.parametrize(
    "value",
    [
        "-3", "+1.5e-05", "-12,5 %", "-0,35 [-0,52 ; -0,18]", "-1.2 (-2.3; 0.1)", "-5,2 (1,3)",
        "-0.35 (0.08)***", "-0.35**", "-1,2 ± 0,3", "-1 234", "+65 ans", "- dont femmes",
        "- moins de 5 ans",
        "0,35 [-0,52 ; -0,18]",
        "de -5 à +3 %, p = 0,02",
        "(-5 %, +3 %)",
    ],
)  # fmt: skip
def test_a_signed_number_with_what_goes_with_it_is_no_formula(
    owner: Connection, value: str
) -> None:
    assert screen(owner, f'a;n\n"{value}";20\n', "n").refused_for == []


def test_every_reason_is_told_at_once(owner: Connection) -> None:
    found = screen(owner, "nom;age_max;n\n=x;9;3\n;;\n", "n")
    assert found.refused_for == [
        Check.IDENTIFIER, Check.SMALL_COUNT, Check.UNREADABLE_COUNT, Check.EXTREME, Check.FORMULA
    ]  # fmt: skip


def test_a_cell_stays_one_whatever_separator_its_reader_expects(owner: Connection) -> None:
    given = 'a;b;n\n"x, 1, y";"u\tv";20\n'
    assert screen(owner, given, "n").clean == given


def test_what_leaves_is_written_again_from_the_cells_checked(owner: Connection) -> None:
    """Commas, quotation marks, a byte-order mark and other line ends: one way out."""
    given = (
        "\N{ZERO WIDTH NO-BREAK SPACE}"
        '"libellé","n"\r\n"un, ou ""deux""; trois",20\r\n  quatre ,30\r\ncinq; six,40\r\n\r\n'
    )
    assert screen(owner, given, "n").clean == (
        'libellé;n\n"un, ou ""deux""; trois";20\nquatre;30\n"cinq; six";40\n'
    )


@pytest.mark.parametrize(
    ("sheet", "why"),
    [
        ("", "titles and one line"),
        ("annee;n\n", "titles and one line"),
        ("a;n\nx\x07;20\n", "does not show"),
        ("a;n\nx\u0085=1+1;20\n", "does not show"),
        ("a;n\nx\u2028=1+1;20\n", "does not show"),
        ("n\u200bom;n\nx;20\n", "does not show"),
        ("no\u00adm;n\nx;20\n", "does not show"),
        ("a;n\n\u202e12;20\n", "does not show"),
        ("n\ufe0fom;n\nx;20\n", "does not show"),
        ("n\u3164om;n\nx;20\n", "does not show"),
        ("n\u2800om;n\nx;20\n", "does not show"),
        (f"{'x' * 256};n\nx;20\n", "a title has more than 255"),
        (f"a;n\n{'x' * 1_000_000};20\n", "titles and one line"),
        ('a;n\n"x;20\n', "line 2: a quotation mark"),
        ('a;n\nx;20\nx"y;20\n', "line 3: a quotation mark"),
        ("a;n\nx;20\ny\n", "line 3: it has not as many cells"),
        ("a;n\nx;20;7\n", "line 2: it has not as many cells"),
        ("a;n\n\nx;20\n", "line 2: it has not as many cells"),
        (";".join(f"c{n}" for n in range(101)) + "\n" + ";" * 100, "100 columns"),
        ("a;;n\n1;2;20\n", "no title, or the title of another"),
        ("a;a;n\n1;2;20\n", "no title, or the title of another"),
        ("a;total\n1;20\n", "no column has the title"),
    ],
)
def test_a_sheet_that_cannot_be_read_is_not_kept(
    owner: Connection, member: Connection, sheet: str, why: str
) -> None:
    with pytest.raises(ExportError) as refused:
        submit(member, "table.csv", "Une table", sheet, ["n"])
    assert refused.value.reason is Reason.UNREADABLE
    assert why in refused.value.detail
    assert owner.execute("select from airlock.export").fetchone() is None


def test_the_largest_sheet_is_checked_in_a_moment(owner: Connection) -> None:
    line = "un libellé de longueur ordinaire;E11.9;2020;F;1234\n"
    sheet = "a;b;c;d;n\n" + line * (990_000 // len(line.encode()))
    began = time.monotonic()
    found = screen(owner, sheet, "n")
    assert found.refused_for == []
    assert time.monotonic() - began < 20


def test_neither_does_one_cell_hold_the_server(owner: Connection) -> None:
    """Some letters are put in order in a time that grows with the square of their number."""
    began = time.monotonic()
    found = screen(owner, f"a;n\na{'\u0301\u0316' * 20_000};20\n", "n")
    assert found.refused_for == [Check.LONG_TEXT]
    assert time.monotonic() - began < 2
