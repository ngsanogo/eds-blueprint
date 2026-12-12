"""Someone describes people by what happened to them, and writes to those who were found."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from psycopg.types.json import Jsonb

from eds.intake.criteria import MOST_CRITERIA, Criteria, Criterion, Event
from eds.nominative.correspondence import Pseudonym
from eds.nominative.requests import (
    MOST_PEOPLE,
    request,
    search_stopped,
    selected,
    to_select,
)
from eds.reidentification import forms
from eds.reidentification.workbook import MEDIA_TYPE
from tests.databases import ask
from tests.reidentification.conftest import HOSPITAL, TEAM, House
from tests.reidentification.test_workbook import read

FIRST, SECOND = TEAM
FORM = {
    "par": "criteres",
    "motif": "study-recontact",
    "reference": "PROT-2026/7",
    "0-nature": "diagnosis",
    "0-sens": "avec",
    "0-codes": "e11.9, E14",
}


def described(house: House, **more: str) -> str:
    status, where = house.browser(FIRST).submit("/demandes", **(FORM | more))
    assert status == 303, where
    return where


def answer(
    house: House,
    *people: str,
    count: int | None = None,
    codes: dict[Event, dict[str, str]] | None = None,
) -> None:
    """What the service of the intake zone does within minutes."""
    intake = house.connect("eds_pseudonymisation")
    (asked,) = to_select(intake)
    found = [Pseudonym(house.people[one]) for one in people]
    selected(intake, asked.request, len(found) if count is None else count, found, codes or {})


def recorded(house: House, where: str) -> Criteria:
    held = request(house.connect("eds_reidentification"), int(where.rpartition("/")[2])).selection
    assert held is not None
    assert held.criteria is not None
    return held.criteria


def test_people_are_described_found_accepted_and_written_to(house: House) -> None:
    first, second = house.browser(FIRST), house.browser(SECOND)
    where = described(house)
    for browser in (first, second):
        page = browser.read(where)
        assert "L'entrepôt cherche les personnes concernées" in page
        assert f'content="15; url={where}?vue=1"' in page
        assert "Accepter" not in page
        assert ("Refuser" in page) is (browser is second)
    assert "Personnes recherchées" in second.read("/")
    answer(house, "IPP-1", "IPP-2", codes={Event.DIAGNOSIS: {"E119": "Diabète <b>"}})
    page = second.read(where)
    assert "http-equiv" not in page
    assert "<h2>2 personnes</h2>" in page
    named = "<code>E119</code> (Diabète &lt;b&gt;) ou <code>E14</code>"
    absent = re.compile(r"<code>E14</code>\s*<span class=\"absent\">\(absent de l'entrepôt\)")
    assert named in page
    assert absent.search(page)
    # What tells them apart is of no use to whoever decides.
    assert house.people["IPP-1"] not in page
    assert second.submit(f"{where}/decision", decision="accepter") == (303, where)
    page = first.read(where)
    assert "<h2>2 personnes</h2>" in page
    assert named in page
    assert absent.search(page)
    _, page = first.submit(f"{where}/ouverture")
    assert "<td>IPP-1</td><td>hopital-exemple</td>" in page
    assert "<td>01/01/1960</td></tr>" in page
    for kept_back in ("Femme", "Sexe", "INS", "Pseudonyme", house.people["IPP-1"]):
        assert kept_back not in page
    given = first.post(f"{where}/liste", data={"jeton": first.token()})
    assert given.headers["content-type"] == MEDIA_TYPE
    assert given.headers["content-disposition"] == (
        f'attachment; filename="demande-{where.rpartition("/")[2]}.xlsx"'
    )
    assert given.headers["cache-control"] == "no-store"
    _, rows = read(given.content)
    labels, *people = rows
    assert len(labels) == 5
    assert sorted(people) == [
        [f"IPP-{n}", HOSPITAL, f"Exemple-{n} <b>", "Alix", f"0{n}/01/1960"] for n in (1, 2)
    ]
    # Each time is written down, and the one that left as a file says so.
    assert ask(
        house.connect(None),
        "select people, as_file from correspondence.consultation order by number",
    ) == [(2, False), (2, True)]


def test_a_list_asked_for_by_pseudonyms_leaves_without_them(house: House) -> None:
    """The page says which is whose; a file that did would be the table of correspondence."""
    first, second = house.browser(FIRST), house.browser(SECOND)
    pseudonym = house.people["IPP-1"]
    _, where = first.submit(
        "/demandes", motif="study-recontact", reference="P-1", personnes=pseudonym
    )
    second.submit(f"{where}/decision", decision="accepter")
    assert pseudonym in first.submit(f"{where}/ouverture")[1]
    given = first.post(f"{where}/liste", data={"jeton": first.token()})
    _, (labels, *people) = read(given.content)
    assert "Pseudonyme" not in labels
    assert [one[0] for one in people] == ["IPP-1"]
    assert not any(pseudonym in cell for one in people for cell in one)


def shown(page: str, where: str) -> str:
    """What a page says, but for the number of the request and the time it was recorded."""
    number = where.rpartition("/")[2]
    told = re.sub(r"\d{2}/\d{2}/\d{4} à \d{2}:\d{2}", "", page)
    return re.sub(rf"((?<=/demandes/)|(?<=comme=)|(?<=n° )){number}\b", "", told)


def test_whoever_describes_people_is_told_nothing_before_someone_accepts(house: House) -> None:
    """Whatever the warehouse found: one person, nobody, or more than can be written to."""
    first, second = house.browser(FIRST), house.browser(SECOND)
    pages, homes = set(), set()
    for people, count in ((["IPP-1"], None), (["IPP-1", "IPP-2"], None), ([], 0), ([], 99_999)):
        where = described(house)
        answer(house, *people, count=count, codes={Event.DIAGNOSIS: {"E119": "Diabète"}})
        page = first.read(where)
        assert "Une autre personne de l'équipe doit maintenant en décider" in page
        assert "Elle seule voit combien" in page
        pages.add(shown(page, where))
        (line,) = re.findall(rf'<li><a href="{where}">.*?</li>', first.read("/"), re.DOTALL)
        homes.add(shown(line, where))
        # Nor once it was refused.
        second.submit(f"{where}/decision", decision="refuser")
        page = first.read(where)
        assert "Refusée" in page
        pages.add(shown(page, where))
    assert (len(pages), len(homes)) == (2, 1)
    assert all("Diabète" not in page and "absent" not in page for page in pages)


def test_a_list_is_for_who_may_open_the_request(house: House) -> None:
    where = described(house)
    answer(house, "IPP-1")
    first, second = house.browser(FIRST), house.browser(SECOND)
    assert first.submit(f"{where}/liste")[0] == 409
    second.submit(f"{where}/decision", decision="accepter")
    assert second.submit(f"{where}/liste")[0] == 409
    # Of someone who exercises their rights, or of an emergency, there is no list.
    status, other = first.submit(
        "/demandes",
        motif="medical-emergency",
        reference="D-1",
        personnes=house.people["IPP-1"],
    )
    assert status == 303
    second.submit(f"{other}/decision", decision="accepter")
    assert "/liste" not in first.submit(f"{other}/ouverture")[1]
    assert first.submit(f"{other}/liste") == (303, other)
    # Nobody was shown to them that time, and the register says nothing else.
    assert len(ask(house.connect(None), "select 1 from correspondence.consultation")) == 1


@pytest.mark.parametrize(
    ("count", "said"),
    [
        (0, "<h2>Personne</h2>"),
        (MOST_PEOPLE + 2345, "<h2>12 345 personnes</h2>"),
    ],
)
def test_criteria_that_find_nobody_or_too_many_are_refused_then_corrected(
    house: House, count: int, said: str
) -> None:
    where = described(
        house,
        **{
            "0-depuis": "2025-01-01",
            "1-nature": "result",
            "1-sens": "sans",
            "1-codes": "4548-4",
            "1-compare": ">=",
            "1-valeur": "7,5",
            "sexe": "f",
            "ne-depuis": "1950",
        },
    )
    answer(house, count=count)
    page = house.browser(SECOND).read(where).replace("\N{NARROW NO-BREAK SPACE}", " ")
    assert said in page
    assert "ne peut qu'être refusée" in page
    assert "Accepter" not in page
    # "Nobody" answers whoever described one person.
    assert "Si ces critères peuvent décrire une seule personne, ne la lui donnez pas" in page
    # Nobody is written to, whatever the browser sends.
    status, why = house.browser(SECOND).submit(f"{where}/decision", decision="accepter")
    assert (status, "elles sont trop nombreuses" in why) == (409, True)
    house.browser(SECOND).submit(f"{where}/decision", decision="refuser")
    assert f"refusée par {SECOND}" in house.browser(FIRST).read("/")
    page = house.browser(FIRST).read(where)
    again = re.search(r'href="([^"]+comme=\d+)"', page)
    assert again
    page = house.browser(FIRST).read(again[1].replace("&amp;", "&"))
    for typed in (
        'value="PROT-2026/7"',
        'value="E119 E14"',
        'value="2025-01-01"',
        '<option value="4548-4" selected>',
        'value="7,5"',
        '<option value="sans" selected>',
        '<option value="f" selected>',
        'value="1950"',
    ):
        assert typed in page, typed
    # It is recorded again as it was.
    lines, people = forms.as_typed(recorded(house, where))
    form = {f"{n}-{name}": said for n, one in enumerate(lines) for name, said in one.typed.items()}
    form |= {f"{n}-nature": one.event.value for n, one in enumerate(lines)} | people
    assert recorded(house, described(house, **form)) == recorded(house, where)


def test_what_was_typed_is_what_is_looked_for(house: House) -> None:
    where = described(
        house,
        **{
            "0-jusqua": "31/12/2025",
            "1-nature": "drug",
            "1-sens": "avec",
            "1-codes": "a10 A10BA02 A10",
            "2-nature": "act",
            "2-sens": "sans",
            "2-codes": "ABCD001;ABCD002",
            "3-nature": "result",
            "3-sens": "avec",
            "3-codes": "29463-7",
            "3-compare": "<=",
            "3-valeur": "60",
            "ne-jusqua": "1990",
        },
    )
    assert recorded(house, where) == Criteria(
        having=(
            Criterion(event=Event.DIAGNOSIS, codes=("E119", "E14"), until=date(2025, 12, 31)),
            Criterion(event=Event.DRUG, codes=("A10", "A10BA02")),
            Criterion.model_validate(
                {
                    "event": "result",
                    "codes": ["29463-7"],
                    "comparison": "<=",
                    "value": Decimal(60),
                }
            ),
        ),
        without=(Criterion(event=Event.ACT, codes=("ABCD001", "ABCD002")),),
        born_until=1990,
    )
    answer(house, "IPP-1")
    page = " ".join(re.sub(r"<[^>]+>", "", house.browser(SECOND).read(where)).split())
    for said in (
        "Diagnostic E119 (absent de l'entrepôt) ou E14 (absent de l'entrepôt), jusqu'au 31/12/2025",
        "Résultat Poids (absent de l'entrepôt), au plus 60 kg",
        "Sans acte ABCD001",
        "Année de naissance jusqu'en 1990",
    ):
        assert said in page, page


@pytest.mark.parametrize(
    ("typed", "field", "why"),
    [
        ({"0-codes": ""}, "0-codes", "Donnez au moins un code"),
        (
            {"0-codes": "E11 diabète"},
            "0-codes",
            "Ceci n'est pas un code : DIABÈTE. Un code s'écrit comme E11",
        ),
        # It is told as it was typed, and no longer than it takes to find it.
        ({"0-codes": f"<i>{'A' * 99}"}, "0-codes", f"un code : &lt;I&gt;{'A' * 17}. Un code"),
        ({"0-codes": " ".join(f"E{n}" for n in range(10, 61))}, "0-codes", "50 codes au plus"),
        ({"0-depuis": "hier"}, "0-depuis", "Donnez un jour"),
        (
            {"0-depuis": "2025-02-01", "0-jusqua": "2025-01-31"},
            "0-jusqua",
            "Cette date précède celle du début",
        ),
        ({"0-sens": "sans"}, "criteres", "Donnez au moins un critère que les personnes"),
        ({"0-nature": "result", "0-codes": ""}, "0-codes", "Choisissez une analyse"),
        ({"0-nature": "result", "0-codes": "1-8"}, "0-codes", "Choisissez une analyse"),
        (
            {"0-nature": "result", "0-codes": "4548-4", "0-compare": ">=", "0-valeur": "sept"},
            "0-valeur",
            "Donnez un nombre",
        ),
        (
            {"0-nature": "result", "0-codes": "4548-4", "0-compare": "=", "0-valeur": "7"},
            "0-compare",
            "Choisissez comment comparer",
        ),
        (
            {"0-nature": "result", "0-codes": "4548-4", "0-valeur": "7"},
            "0-compare",
            "Choisissez comment comparer",
        ),
        ({"sexe": "x"}, "sexe", "Choisissez dans la liste"),
        ({"ne-depuis": "50"}, "ne-depuis", "Donnez une année"),
        ({"ne-jusqua": "2999"}, "ne-jusqua", "Donnez une année"),
        (
            {"ne-depuis": "1980", "ne-jusqua": "1970"},
            "ne-jusqua",
            "Cette année précède la première",
        ),
        ({"reference": "lettre de Mme X"}, "reference", "Donnez la référence"),
        ({"0-nature": "allergy"}, "criteres", "Donnez au moins un critère"),
    ],
)
def test_what_is_mistyped_is_shown_beside_its_field(
    house: House, typed: dict[str, str], field: str, why: str
) -> None:
    status, page = house.browser(FIRST).submit("/demandes", **(FORM | typed))
    assert status == 422
    (said,) = re.findall(rf'<p class="probleme" id="{field}-probleme">([^<]+)</p>', page)
    assert why in said
    if field != "criteres":
        (tag,) = re.findall(rf'<[^>]* id="{field}"[^>]*>', page)
        assert 'aria-invalid="true"' in tag
        assert f"{field}-probleme" in described_by(tag)
    assert ask(house.connect(None), "select 1 from correspondence.request") == []


def described_by(tag: str) -> list[str]:
    return " ".join(re.findall(r'aria-describedby="([^"]+)"', tag)).split()


@pytest.mark.parametrize("by", ["study-recontact", "health-risk", "exercise-of-rights"])
@pytest.mark.parametrize("wrong", [False, True])
def test_whoever_hears_the_page_hears_each_help_with_its_field(
    house: House, by: str, wrong: bool
) -> None:
    first = house.browser(FIRST)
    page = (
        first.submit("/demandes", motif=by, reference="a b", recue="hier")[1]
        if wrong
        else first.read(f"/demandes/nouvelle?motif={by}")
    )
    said = re.findall(r'<p class="(?:aide|probleme)" id="([^"]+)"', page)
    assert "reference-aide" in said
    assert ("reference-probleme" in said) is wrong
    assert len(said) == len(set(said))
    heard = [one for tag in re.findall(r"<[^>]+>", page) for one in described_by(tag)]
    # Each text is tied once, and nothing points at a text the page does not hold.
    assert sorted(heard) == sorted(one for one in said if one != "criteres-probleme")


def lines(page: str) -> list[str]:
    return re.findall(r'name="\d+-nature" value="(\w+)"', page)


def test_criteria_are_added_and_taken_away_without_losing_the_others(house: House) -> None:
    first = house.browser(FIRST)
    page = first.read("/demandes/nouvelle?motif=study-recontact")
    assert lines(page) == ["diagnosis"]
    assert "Retirer ce critère" not in page
    status, page = first.submit("/demandes", **FORM, ajouter="drug")
    assert (status, lines(page)) == (200, ["diagnosis", "drug"])
    assert 'value="e11.9, E14"' in page
    assert 'value="PROT-2026/7"' in page
    assert re.findall(r'id="([\w-]+)"[^>]* autofocus', page) == ["1-codes"]
    held: dict[str, Any] = {"1-nature": "drug", "1-codes": "A10"}
    _, page = first.submit("/demandes", **FORM, **held, retirer="0")
    assert lines(page) == ["drug"]
    assert 'name="0-codes"' in page
    assert 'value="A10"' in page
    # Neither is a wish the page cannot read.
    for asked in ({"ajouter": "allergy"}, {"retirer": "9"}, {"retirer": "x"}):
        assert lines(first.submit("/demandes", **FORM, **asked)[1]) == ["diagnosis"]
    full = {f"{n}-nature": "act" for n in range(MOST_CRITERIA)}
    _, page = first.submit("/demandes", **(FORM | full), ajouter="act")
    assert len(lines(page)) == MOST_CRITERIA
    assert 'name="ajouter"' not in page
    assert ask(house.connect(None), "select 1 from correspondence.request") == []


def test_only_a_study_or_a_warning_is_offered_criteria(house: House) -> None:
    first = house.browser(FIRST)
    for purpose in ("study-recontact", "health-risk"):
        page = first.read(f"/demandes/nouvelle?motif={purpose}")
        assert 'name="par" value="criteres"' in page
        page = first.read(f"/demandes/nouvelle?motif={purpose}&par=pseudonymes")
        assert 'name="personnes"' in page
        assert 'name="par"' not in page
    for purpose in ("medical-emergency", "exercise-of-rights", "genetic-finding"):
        assert "criteres" not in first.read(f"/demandes/nouvelle?motif={purpose}")
        status, page = first.submit("/demandes", **(FORM | {"motif": purpose}))
        assert (status, "Désignez au moins une personne" in page) == (422, True)


def test_a_request_to_correct_that_is_not_there_is_said_so(house: House) -> None:
    first = house.browser(FIRST)
    new = "/demandes/nouvelle?motif=study-recontact&comme="
    assert first.get(f"{new}999").status_code == 404
    for typed in ("abc", "-1", "9" * 30, "<b>"):
        assert lines(first.read(new + typed)) == ["diagnosis"]
    # One that names people has no criteria to give.
    _, where = first.submit(
        "/demandes", motif="health-risk", reference="D-9", personnes=house.people["IPP-1"]
    )
    assert "D-9" not in first.read(new + where.rpartition("/")[2])


def test_a_search_that_was_stopped_is_said_and_recorded_again(house: House) -> None:
    where = described(house)
    search_stopped(house.connect("eds_pseudonymisation"), int(where.rpartition("/")[2]))
    for who in TEAM:
        page = house.browser(who).read(where)
        assert "la recherche était trop longue et a été arrêtée" in page
        assert "/decision" not in page
        assert "comme=" in page
        assert "close, recherche arrêtée" in house.browser(who).read("/")


def test_a_search_that_is_slow_is_not_said_to_have_failed(house: House) -> None:
    """It may last ten minutes, and wait for others before that."""
    where = described(house)
    page = house.browser(FIRST).read(f"{where}?vue=16")
    assert "http-equiv" not in page
    assert "Une recherche peut prendre plusieurs minutes" in page
    assert "plus que prévu" not in page


def test_criteria_another_version_wrote_do_not_take_the_pages_away(house: House) -> None:
    where = described(house)
    house.connect(None).execute(
        "update correspondence.request set criteria = %s",
        [Jsonb({"having": [{"event": "allergy"}]})],
    )
    first = house.browser(FIRST)
    assert "PROT-2026/7" in first.read("/")
    assert "ne se lisent plus ici" in first.read(where)
    like = f"/demandes/nouvelle?motif=study-recontact&comme={where.rpartition('/')[2]}"
    assert lines(first.read(like)) == ["diagnosis"]
    # Found before that version left: nobody accepts what they cannot read.
    answer(house, "IPP-1")
    page = house.browser(SECOND).read(where)
    assert "ne se lisent plus ici" in page
    assert 'value="refuser"' in page
    assert 'value="accepter"' not in page


def test_a_warning_says_whom_it_does_not_reach(house: House) -> None:
    said = "Cette liste n'est pas complète"
    first = house.browser(FIRST)
    assert said in first.read("/demandes/nouvelle?motif=health-risk")
    assert said not in first.read("/demandes/nouvelle?motif=study-recontact")


def test_someone_unknown_is_not_to_be_written_to_for_a_study(house: House) -> None:
    first, second = house.browser(FIRST), house.browser(SECOND)
    for purpose, said in (
        ("study-recontact", "n'est pas à contacter : l'entrepôt ne la connaît pas, ou"),
        ("health-risk", "n'est pas connue de l'entrepôt"),
    ):
        _, where = first.submit("/demandes", motif=purpose, reference="D-1", personnes="0" * 32)
        second.submit(f"{where}/decision", decision="accepter")
        assert said in first.submit(f"{where}/ouverture")[1]


def test_whoever_left_since_is_said_to_be_missing(house: House) -> None:
    where = described(house)
    answer(house, "IPP-1", "IPP-2")
    house.browser(SECOND).submit(f"{where}/decision", decision="accepter")
    house.connect(None).execute(
        "delete from correspondence.person where pseudonym = %s",
        [bytes.fromhex(house.people["IPP-1"])],
    )
    _, page = house.browser(FIRST).submit(f"{where}/ouverture")
    assert "1 personne de cette demande n'est plus à contacter" in page
