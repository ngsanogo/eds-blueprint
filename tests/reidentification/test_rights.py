"""Someone exercises their rights: what the team does for them, and what they are handed."""

from __future__ import annotations

import base64
import hashlib
import re
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

import pytest

from eds.intake.dictionary import platform_dictionary
from eds.nominative.correspondence import withheld
from eds.nominative.requests import Claim, ToDo, carried_out, consult, to_carry_out
from eds.reidentification import app
from eds.reidentification.document import parts
from eds.warehouse.person import Copy, Held, Row, shown
from tests.databases import ask
from tests.reidentification.conftest import HOSPITAL, TEAM, House, plain

FIRST, SECOND = TEAM
MADE = datetime(2026, 12, 1, 8, 30, tzinfo=UTC)
TABLES = {table.id: table for table in platform_dictionary().reaching}
RIGHTS = {
    "motif": "exercise-of-rights",
    "reference": "COURRIER-12",
    "numerotation": HOSPITAL,
    "recue": "2026-11-30",
}


def recorded(house: House, objet: str, *people: str) -> str:
    status, where = house.browser(FIRST).submit(
        "/demandes", **RIGHTS, objet=objet, personnes="\n".join(people or ("IPP-1",))
    )
    assert status == 303, where
    return where


def accepted(house: House, objet: str, *people: str, seen: bool = True) -> str:
    """Accepted, and whom it names looked up when that has to come first."""
    where = recorded(house, objet, *people)
    house.browser(SECOND).submit(f"{where}/decision", decision="accepter")
    if seen and objet != "access":
        assert house.browser(FIRST).submit(f"{where}/ouverture")[0] == 200
    return where


def row(person: int, table: str, **values: str | int) -> Row:
    """One row of a copy, the fields that are not given left empty."""
    columns = [one.id for one in shown(TABLES[table])]
    assert set(values) <= set(columns)
    return Row(person, table, "dossier-patient", tuple(values.get(one) for one in columns))


def answer(house: House, rows: Sequence[Row] = (), **meanings: dict[str, str]) -> ToDo:
    """What the service of the intake zone does within the minute, with these rows."""
    intake = house.connect("eds_pseudonymisation")
    (asked,) = to_carry_out(intake)
    people = tuple(
        Held(one, {table: sum((r.person, r.table) == (n, table) for r in rows) for table in TABLES})
        for n, one in enumerate(asked.pseudonyms)
    )
    house.answers.write(asked.request, MADE, Copy(people, meanings, iter(rows)))
    carried_out(intake, asked.request)
    return asked


def opposed(house: House) -> int:
    return len(ask(house.connect(None), "select 1 from correspondence.opposition where opposes"))


def test_a_request_of_rights_says_what_is_asked_and_until_when_to_answer(house: House) -> None:
    for objet, label, due in (
        ("access", "Copie de ses données", "08/12/2026"),
        ("erasure", "Opposition et effacement", "30/12/2026"),
    ):
        page = house.browser(SECOND).read(recorded(house, objet))
        assert f"<dt>Objet</dt><dd>{label}</dd>" in page
        assert f"le 30/11/2026, réponse due le {due}" in page


def test_whoever_is_still_in_the_table_is_named_though_their_source_is_gone(house: House) -> None:
    """The catalogue forgets a source at once; its patients keep their rights while data stay."""
    house.door.numberings = ("recherche-passee",)
    first = house.browser(FIRST)
    page = first.read("/demandes/nouvelle?motif=exercise-of-rights")
    assert re.findall(r"<option(?: selected)?>([^<]+)<", page) == [HOSPITAL, "recherche-passee"]
    where = recorded(house, "access")
    assert HOSPITAL in house.browser(SECOND).read(where)
    status, page = first.submit(
        "/demandes", **(RIGHTS | {"numerotation": "ailleurs"}), objet="access", personnes="IPP-1"
    )
    assert status == 422


@pytest.mark.parametrize(
    ("received", "due"),
    [("2026-01-31", "28/02/2026"), ("2025-12-15", "15/01/2026"), ("2028-01-30", "29/02/2028")],
)
def test_an_answer_is_due_a_month_after(received: str, due: str) -> None:
    day = datetime.fromisoformat(received).date()
    for claim in Claim:
        if claim is not Claim.ACCESS:
            assert f"{app._due(claim, day, timedelta(days=8)):%d/%m/%Y}" == due
    # Sooner for a copy: the establishment says how many days.
    assert app._due(Claim.ACCESS, day, timedelta(days=8)) == day + timedelta(days=8)


def test_the_home_page_says_which_answers_are_late(house: House) -> None:
    house.now = max(house.now, datetime(2026, 12, 12, 9, tzinfo=UTC))
    late = house.now.date() - timedelta(days=40)
    assert (
        house.browser(FIRST).submit(
            "/demandes",
            **(RIGHTS | {"recue": f"{late:%d/%m/%Y}"}),
            objet="access",
            personnes="IPP-1",
        )[0]
        == 303
    )
    page = house.browser(SECOND).read("/")
    assert "Copie de ses données" in page
    assert re.search(r'class="echeance tard">réponse due le \d\d/\d\d/\d{4}<', page)
    # Nothing is due to anyone in a request about a risk.
    house.browser(FIRST).submit(
        "/demandes", motif="health-risk", reference="D-2", personnes=house.people["IPP-2"]
    )
    assert house.browser(SECOND).read("/").count("réponse due") == 1
    # They are still waiting once the copy is made, and until someone has it to give them.
    first, where = house.browser(FIRST), "/demandes/1"
    house.browser(SECOND).submit(f"{where}/decision", decision="accepter")
    first.submit(f"{where}/execution")
    answer(house)
    assert 'class="echeance tard"' in first.read("/")
    assert first.submit(f"{where}/copie")[0] == 200
    page = first.read("/")
    assert "réponse due" not in page
    assert "copie téléchargée le" in page
    assert f"<dt>Copie téléchargée</dt><dd>par {FIRST}" in first.read(where)


@pytest.mark.parametrize(
    ("form", "why"),
    [
        ({"objet": ""}, "Choisissez ce que la personne demande"),
        ({"objet": "rectification"}, "Choisissez ce que la personne demande"),
        ({"recue": ""}, "Donnez le jour"),
        ({"recue": "hier"}, "Donnez le jour"),
        ({"recue": "2999-01-01"}, "Donnez le jour"),
        ({"personnes": "\n".join(f"IPP-{n}" for n in range(21))}, "20 personnes au plus"),
    ],
)
def test_what_is_mistyped_is_shown_again_with_why(
    house: House, form: dict[str, str], why: str
) -> None:
    typed = {**RIGHTS, "objet": "access", "personnes": "IPP-1"} | form
    status, page = house.browser(FIRST).submit("/demandes", **typed)
    assert status == 422
    assert why in page
    assert "COURRIER-12" in page
    assert ask(house.connect(None), "select 1 from correspondence.request") == []


def test_a_copy_is_asked_for_made_and_handed_over(house: House) -> None:
    first = house.browser(FIRST)
    where = accepted(house, "access", "IPP-1", "IPP-UNKNOWN")
    page = first.read(where)
    assert "Préparer la copie" in page
    assert "Télécharger" not in page
    assert first.submit(f"{where}/copie")[0] == 409
    assert first.submit(f"{where}/execution") == (303, where)
    page = first.read(where)
    assert "Copie en préparation" in page
    assert f'content="15; url={where}?vue=1"' in page
    assert "Préparer la copie" not in page
    answer(house, [row(0, "sejour", sejour_id=1, date_debut="2026-03-01T08:15:00")])
    page = first.read(where)
    assert "La copie est prête" in page
    assert "http-equiv" not in page
    assert "pour 1 personne connue de l'entrepôt" in page
    given = first.post(f"{where}/copie", data={"jeton": first.token()})
    assert given.status_code == 200
    number = where.rpartition("/")[2]
    assert given.headers["content-disposition"] == (
        f'attachment; filename="copie-demande-{number}.html"'
    )
    assert given.headers["cache-control"] == "no-store"
    said = plain(given)
    assert "reçue le 30/11/2026. Données au 01/12/2026 à 09:30" in said
    assert "1 personne de cette demande n'est pas connue de l'entrepôt" in said
    assert "Exemple-1 &lt;b&gt;" in said
    assert "<td>n° 1</td>" in said
    assert "<td>01/03/2026 08:15</td>" in said
    assert said.rstrip().endswith("</html>")


def test_each_copy_handed_over_is_in_the_register(house: House) -> None:
    where = accepted(house, "access")
    first = house.browser(FIRST)
    first.submit(f"{where}/execution")
    answer(house)
    for _ in range(2):
        first.submit(f"{where}/copie")
    consulted = ask(house.connect(None), "select request, people from correspondence.consultation")
    assert consulted == [(1, 1), (1, 1)]


def test_a_copy_is_for_who_recorded_the_request_while_it_is_open(house: House) -> None:
    where = accepted(house, "access")
    first, second = house.browser(FIRST), house.browser(SECOND)
    page = second.read(where)
    assert "/execution" not in page
    status, page = second.submit(f"{where}/execution")
    assert (status, "Seule la personne qui a enregistré" in page) == (409, True)
    first.submit(f"{where}/execution")
    answer(house)
    assert "/copie" not in second.read(where)
    status, page = second.submit(f"{where}/copie")
    assert (status, "Seule la personne qui a enregistré" in page) == (409, True)
    house.connect(None).execute(
        "update correspondence.request set recorded_at = recorded_at - interval '8 days', "
        "decided_at = decided_at - interval '8 days', open_until = open_until - interval '8 days'"
    )
    status, page = first.submit(f"{where}/copie")
    assert (status, "Cette demande est close" in page) == (409, True)


def test_who_leaves_is_looked_up_first(house: House) -> None:
    """The page offers nothing else before, and the register refuses whoever does without it."""
    where = accepted(house, "erasure", seen=False)
    first = house.browser(FIRST)
    page = first.read(where)
    assert "la suite de la demande s'ouvre après" in page
    assert "/execution" not in page
    status, page = first.submit(f"{where}/execution", definitif="oui")
    assert (status, "Consultez d'abord les identités" in page) == (409, True)
    assert opposed(house) == 0
    assert first.submit(f"{where}/ouverture")[0] == 200
    page = first.read(where)
    assert "/execution" in page
    assert "s'ouvre après" not in page


def test_a_number_nobody_bears_is_to_be_compared_with_the_letter(house: House) -> None:
    """Mistyped, it is someone else's: no name is there to show it."""
    first, warning = house.browser(FIRST), "Rien ici ne montre de qui il s'agit"
    for people, seen in ((("IPP-1",), False), (("IPP-1", "IPP-UNKNOWN"), True)):
        where = accepted(house, "erasure", *people, seen=False)
        status, page = first.submit(f"{where}/ouverture")
        assert (status, warning in page) == (200, seen)


def test_the_team_is_told_to_answer_once_it_is_settled(house: House) -> None:
    """Done or refused, the person is still to be told, and within the month."""
    first, second = house.browser(FIRST), house.browser(SECOND)
    refused = recorded(house, "erasure")
    assert "Il reste" not in first.read(refused)
    second.submit(f"{refused}/decision", decision="refuser")
    assert "Il reste à répondre avant le 30/12/2026 : dites pourquoi" in first.read(refused)
    done = accepted(house, "restriction")
    first.submit(f"{done}/execution")
    assert "Il reste" not in first.read(done)
    carried_out(house.connect("eds_pseudonymisation"), int(done.rpartition("/")[2]))
    assert "Il reste à dire à la personne, avant le 30/12/2026, que c'est fait" in first.read(done)


def test_leaving_is_said_to_be_final_before_it_is_done(house: House) -> None:
    where = accepted(house, "erasure")
    first = house.browser(FIRST)
    page = first.read(where)
    assert "J'ai compris que cet effacement est définitif" in page
    assert "Copie" not in page
    # Without the box, as a program would send it: nothing is done.
    assert first.submit(f"{where}/execution") == (303, where)
    assert first.submit(f"{where}/execution", definitif="non") == (303, where)
    assert opposed(house) == 0
    assert first.submit(f"{where}/execution", definitif="oui") == (303, where)
    assert opposed(house) == 1
    assert "Effacement en cours" in first.read(where)
    intake = house.connect("eds_pseudonymisation")
    carried_out(intake, int(where.rpartition("/")[2]))
    page = first.read(where)
    assert "<dt>Exécutée</dt>" in page
    assert "/execution" not in page
    status, page = first.submit(f"{where}/execution", definitif="oui")
    assert (status, "Cette demande est déjà exécutée" in page) == (409, True)
    # There is nothing to hand over of who left.
    assert first.submit(f"{where}/copie")[0] == 409


def test_a_page_that_waits_stops_looking_after_a_while(house: House) -> None:
    where = accepted(house, "access")
    first = house.browser(FIRST)
    first.submit(f"{where}/execution")
    assert "?vue=16" in first.read(f"{where}?vue=15")
    for looked in ("16", "999"):
        page = first.read(f"{where}?vue={looked}")
        assert "http-equiv" not in page
        assert "Cela dure plus que prévu" in page
    # An address anyone may type.
    for typed in ("-1", "9" * 99, "\N{ARABIC-INDIC DIGIT ONE}", "<b>"):
        assert "?vue=1" in first.read(f"{where}?vue={typed}")


def test_the_use_of_someones_data_is_restricted_then_allowed_again(house: House) -> None:
    """Neither is for ever: there is no box to tick, and the page says what comes of it."""
    first = house.browser(FIRST)
    intake = house.connect("eds_pseudonymisation")
    for objet, button, meanwhile, kept_back in (
        ("restriction", "Limiter le traitement", "Limitation en cours", 1),
        ("restriction-end", "Lever la limitation", "Levée en cours", 0),
    ):
        where = accepted(house, objet)
        page = first.read(where)
        assert f"<button>{button}</button>" in page
        assert "definitif" not in page
        assert first.submit(f"{where}/execution") == (303, where)
        assert len(withheld(intake)) == kept_back
        assert meanwhile in first.read(where)
        carried_out(intake, int(where.rpartition("/")[2]))
        page = first.read(where)
        assert "<dt>Exécutée</dt>" in page
        assert "Télécharger" not in page
        assert first.submit(f"{where}/copie")[0] == 409


def test_a_copy_lost_with_the_hosts_memory_is_said_to_be_on_its_way(house: House) -> None:
    """The register says it was made once: the page says what is there."""
    where = accepted(house, "access")
    first = house.browser(FIRST)
    first.submit(f"{where}/execution")
    asked = answer(house)
    assert "La copie est prête" in first.read(where)
    house.answers.drop(asked.request)
    page = first.read(where)
    assert "Copie en préparation" in page
    assert "La copie est prête" not in page
    answer(house)
    assert "La copie est prête" in first.read(where)


def test_a_copy_about_someone_who_left_since_waits_to_be_made_again(house: House) -> None:
    where = accepted(house, "access", "IPP-1", "IPP-2")
    first = house.browser(FIRST)
    first.submit(f"{where}/execution")
    answer(house)
    house.connect(None).execute(
        "delete from correspondence.person where pseudonym = %s",
        [bytes.fromhex(house.people["IPP-1"])],
    )
    status, page = first.submit(f"{where}/copie")
    assert (status, "La copie n'est pas prête" in page) == (409, True)
    # Nobody was answered: the request stays late until they are.
    ((handed_at,),) = ask(house.connect(None), "select handed_at from correspondence.exercise")
    assert handed_at is None


def test_the_document_is_whole_in_french_and_runs_nothing(house: House) -> None:
    where = accepted(house, "access", "IPP-1", "IPP-2")
    first = house.browser(FIRST)
    first.submit(f"{where}/execution")
    answer(
        house,
        [
            row(0, "patient", date_naissance=1960, sexe="f", date_recueil="2026-01-02"),
            row(0, "diagnostic", sejour_id=1, code_cim10="E119", date_recueil="2026-03-02"),
            row(0, "diagnostic", sejour_id=2, code_cim10="Z999", date_recueil="2026-03-03"),
            row(
                0,
                "biologie",
                code_loinc="14682-9",
                comparateur="<",
                valeur="12.5",
                unite="umol/L",
                date_prelevement="2026-03-02T07:05:00",
            ),
            row(0, "prescription", code_atc="A10BA02", prescripteur_rpps=3),
            row(1, "acte", code_ccam="ABCD001", date_acte="2026-04-01T10:00:00"),
        ],
        CIM10={"E119": "Diabète <script>"},
    )
    given = first.post(f"{where}/copie", data={"jeton": first.token()})
    # Its words come from the dictionary too, where apostrophes are a keyboard's.
    body = given.text.partition("<body>")[2]
    assert (
        "Date du recueil ou de la dernière vérification de l\N{RIGHT SINGLE QUOTATION MARK}" in body
    )
    assert "'" not in body
    page = plain(given)
    one, two = page.split('<section class="personne">')[1:]
    for cell in (
        "1960",
        "Femme",
        "02/01/2026",
        "Diabète &lt;script&gt; (E119)",
        "Z999",
        "Créatinine (14682-9)",
        "12,5",
        "02/03/2026 07:05",
        "n° 3",
        "dossier-patient",
    ):
        assert f"<td>{cell}</td>" in one, cell
        assert f"<td>{cell}</td>" not in two or cell == "dossier-patient", cell
    assert "Date de naissance (année seule)" in one
    assert '<th scope="col">Prescripteur</th>' in one
    assert "RPPS" not in page
    assert "<td>ABCD001</td>" in two
    assert "<dt>Diagnostic</dt><dd>2</dd>" in one
    assert "<dt>Diagnostic</dt><dd>rien</dd>" in two
    assert "<script" not in page
    # The style it carries is the only one that applies, and it is told by its digest.
    (style,) = re.findall(r"<style>(.*?)</style>", given.text, re.DOTALL)
    assert "break-before: page" in style
    digest = base64.b64encode(hashlib.sha256(style.encode()).digest()).decode()
    assert f"content=\"default-src 'none'; style-src 'sha256-{digest}'\"" in given.text
    assert "style=" not in given.text
    assert not re.findall(r'(?:src|href)="', page)


def test_a_long_life_is_never_whole_in_memory(house: House) -> None:
    """The document is made row by row, as the copy is read."""
    where = accepted(house, "access")
    house.browser(FIRST).submit(f"{where}/execution")
    asked = answer(house, [row(0, "mesure", valeur=str(n)) for n in range(1000)])
    held = house.answers.read(asked.request)
    assert held is not None
    (person,) = consult(house.connect("eds_reidentification"), house.keys, FIRST, asked.request)
    table = next(next(parts(held, {person.pseudonym: person})).tables)
    assert "0" in next(table.rows)
    # The second row is still to be read.
    assert "1" in next(held.rows).values
