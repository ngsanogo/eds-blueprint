"""The pages of the restricted team: who they answer, and what they let each do."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest

from eds.door import entrance
from eds.door.entrance import Walls
from eds.door.signin import SESSION_LASTS, SESSION_SLEEPS, SIGN_IN_WITHIN
from eds.nominative import requests
from eds.nominative.requests import Purpose
from eds.reidentification import app
from tests.databases import ask
from tests.reidentification.conftest import HOSPITAL, HOST, PROVIDER, TEAM, Browser, House, plain

FIRST, SECOND = TEAM
PAGES = ("/", "/demandes/nouvelle", "/demandes/nouvelle?motif=health-risk", "/demandes/1")
FORMS = ("/demandes", "/demandes/1/decision", "/demandes/1/ouverture")


def recorded(house: House, *people: str, by: str = FIRST) -> str:
    """A request recorded for these patients' pseudonyms; gives its page."""
    status, where = house.browser(by).submit(
        "/demandes",
        motif="health-risk",
        reference="PROT-2026/7",
        personnes="\n".join(house.people[one] for one in people),
    )
    assert (status, where[:10]) == (303, "/demandes/"), where
    return where


def accepted(house: House, *people: str) -> str:
    where = recorded(house, *people)
    assert house.browser(SECOND).submit(f"{where}/decision", decision="accepter") == (303, where)
    return where


def consulted(house: House) -> list[tuple[Any, ...]]:
    return ask(
        house.connect(None),
        "select request, people from correspondence.consultation order by number",
    )


def test_one_records_another_accepts_and_the_first_sees_who_it_is(house: House) -> None:
    first, second = house.browser(FIRST), house.browser(SECOND)
    where = recorded(house, "IPP-1", "IPP-2")
    # The first waits, and is offered neither to decide nor to open.
    page = first.read(where)
    assert "Une autre personne de l'équipe doit maintenant en décider" in page
    assert "/decision" not in page
    assert "/ouverture" not in page
    # The second finds it at once, with whom it is about, and decides.
    assert f'href="{where}"' in second.read("/").split("À décider")[1]
    page = second.read(where)
    assert house.people["IPP-1"] in page
    assert "PROT-2026/7" in page
    assert FIRST in page
    assert second.submit(f"{where}/decision", decision="accepter") == (303, where)
    # The first opens it.
    assert f"Acceptée par {SECOND}" not in (page := first.read(where))
    assert "Acceptée, ouverte jusqu'au" in page
    status, page = first.submit(f"{where}/ouverture")
    assert status == 200
    assert "2 personnes" in page
    # What an identity holds is shown as text, whatever it looks like.
    assert "Exemple-1 &lt;b&gt;" in page
    assert "<td>IPP-2</td><td>hopital-exemple</td>" in page
    # What it takes to write to them, as a person reads it, and nothing else of who they are.
    assert "<td>02/01/1960</td><td><code>" in page
    assert "Femme" not in page
    assert "Exemple-3" not in page
    assert consulted(house) == [(1, 2)]


def test_an_emergency_says_whether_the_officer_was_told(house: House) -> None:
    """The identity does not wait for it, and a message held back is not left for a log to say."""
    first = house.browser(FIRST)
    officer = "Délégué à la protection des données"
    assert "est prévenu" in first.read("/demandes/nouvelle").split("Urgence médicale")[1]
    status, where = first.submit(
        "/demandes",
        motif="medical-emergency",
        reference="URG-2026/3",
        personnes=house.people["IPP-1"],
    )
    assert status == 303
    assert officer not in first.read(where)
    house.browser(SECOND).submit(f"{where}/decision", decision="accepter")
    assert first.submit(f"{where}/ouverture")[0] == 200
    assert "un message part dans la minute" in first.read(where)
    house.later(timedelta(minutes=6))
    assert "pas encore prévenu" in first.read(where)
    with house.connect("eds_pseudonymisation") as service:
        requests.told(service, int(where.rpartition("/")[2]))
    page = first.read(where)
    # What the platform knows, and no more: the officer may not have read it.
    assert "message remis au relais de messagerie le" in page.split(officer)[1]
    assert "pas encore prévenu" not in page
    # Of another request, the officer is told nothing, and the page neither.
    assert officer not in first.read(accepted(house, "IPP-1"))


def test_a_reference_names_nobody(house: House) -> None:
    """The officer's mail says it, and so do the register and the traces."""
    first, pseudonym = house.browser(FIRST), house.people["IPP-1"]
    for motif, reference, whom in (
        ("medical-emergency", pseudonym, pseudonym),
        ("medical-emergency", f"URG-{pseudonym.upper()}", house.people["IPP-2"]),
        ("exercise-of-rights", "IPP-1", "IPP-2 IPP-1"),
    ):
        status, page = first.submit("/demandes", motif=motif, reference=reference, personnes=whom)
        assert (status, "Une référence ne désigne personne" in page) == (422, True)
    assert ask(house.connect(None), "select 1 from correspondence.request") == []


def test_someone_exercising_their_rights_is_named_by_their_number(house: House) -> None:
    first, second = house.browser(FIRST), house.browser(SECOND)
    assert "Numéro du patient (IPP)" in first.read("/demandes/nouvelle?motif=exercise-of-rights")
    status, where = first.submit(
        "/demandes",
        motif="exercise-of-rights",
        reference="COURRIER-12",
        numerotation=HOSPITAL,
        personnes=" IPP-3 \n\n IPP-3\nIPP-UNKNOWN",
        objet="access",
        recue="2026-11-30",
    )
    assert status == 303
    page = second.read(where)
    assert "2 personnes" in page
    assert "IPP-UNKNOWN" in page
    second.submit(f"{where}/decision", decision="accepter")
    _, page = first.submit(f"{where}/ouverture")
    assert house.people["IPP-3"] in page
    assert "<td>03/01/1960</td><td>Femme</td>" in page
    assert "1 personne de cette demande n'est pas connue de l'entrepôt" in page


def test_nobody_gets_anything_before_signing_in(house: House) -> None:
    where = accepted(house, "IPP-1")
    stranger = house.browser()
    for path in PAGES:
        answer = stranger.get(path)
        assert (answer.status_code, answer.headers["location"]) == (303, "/entree"), path
    for path in (*FORMS, f"{where}/ouverture"):
        answer = stranger.post(path, data={"jeton": "", "decision": "accepter"})
        assert answer.status_code == 401, path
        assert "Votre session est terminée" in plain(answer)
    stranger.cookies.set(entrance.SESSION_COOKIE, "made-up")
    assert stranger.get("/").headers["location"] == "/entree"
    assert consulted(house) == []


def test_a_provider_that_does_not_answer_is_not_the_persons_fault(house: House) -> None:
    """They may try again at once, and the operator finds why."""
    one = house.browser()
    state = one.get("/entree").headers["location"].partition("state=")[2]
    told = one.get("/retour", params={"state": state, "code": "silent"})
    assert told.status_code == 503
    assert "Votre mot de passe et votre code ne sont pas en cause." in plain(told)
    assert 'href="/entree"' in told.text
    assert house.said == ["nobody signed in: the provider does not answer: TimeoutError"]


def test_who_lacks_the_profile_is_turned_away_and_it_is_written_down(house: House) -> None:
    browser = house.browser()
    state = browser.get("/entree").headers["location"].partition("state=")[2]
    answer = browser.get("/retour", params={"state": state, "code": "alex.exemple"})
    assert answer.status_code == 403
    assert "Votre compte n'est pas habilité" in plain(answer)
    # Trying again with that account would end here again: the way out closes it first.
    assert f'href="{PROVIDER}/logout?id_token_hint=proof-of-alex.exemple"' in answer.text
    assert entrance.SESSION_COOKIE not in browser.cookies
    assert browser.get("/").headers["location"] == "/entree"
    assert house.said == [
        "turned away: `alex.exemple` does not hold the profile `reidentification`"
    ]


def test_a_sign_in_answers_the_browser_that_asked_and_once(house: House) -> None:
    one, other = house.browser(), house.browser()
    state = one.get("/entree").headers["location"].partition("state=")[2]
    back = {"state": state, "code": FIRST}
    # Another browser, led there by someone who wants it signed in as them.
    assert other.get("/retour", params=back).status_code == 400
    other.get("/entree")
    assert other.get("/retour", params=back).status_code == 400
    assert one.get("/retour", params=back).status_code == 303
    assert one.get("/retour", params=back).status_code == 400
    # Nor does it wait for ever.
    state = other.get("/entree").headers["location"].partition("state=")[2]
    house.later(SIGN_IN_WITHIN)
    assert other.get("/retour", params={"state": state, "code": FIRST}).status_code == 400
    # The provider may say no.
    state = other.get("/entree").headers["location"].partition("state=")[2]
    assert other.get("/retour", params={"state": state, "error": "x"}).status_code == 400
    state = other.get("/entree").headers["location"].partition("state=")[2]
    assert other.get("/retour", params={"state": state, "code": "refused"}).status_code == 400


def test_a_session_sleeps_and_ends(house: House) -> None:
    browser = house.browser(FIRST)
    house.later(SESSION_SLEEPS - timedelta(seconds=1))
    assert browser.get("/").status_code == 200
    house.later(SESSION_SLEEPS)
    assert browser.get("/").status_code == 303
    browser.sign_in(FIRST)
    for _ in range(int(SESSION_LASTS / timedelta(minutes=10)) - 1):
        house.later(timedelta(minutes=10))
        assert browser.get("/").status_code == 200
    # Used all along, it still ends: the provider is asked again.
    house.later(timedelta(minutes=10))
    assert browser.get("/").status_code == 303


def test_signing_out_ends_the_session_here_and_at_the_provider(house: House) -> None:
    browser = house.browser(FIRST)
    cookie = browser.cookies[entrance.SESSION_COOKIE]
    # A link of another site does not sign anyone out.
    assert browser.post("/sortie", data={"jeton": "x"}).headers["location"] == "/"
    assert browser.get("/").status_code == 200
    assert browser.submit("/sortie") == (303, f"{PROVIDER}/logout?id_token_hint=proof-of-{FIRST}")
    browser.cookies.set(entrance.SESSION_COOKIE, cookie)
    assert browser.get("/").status_code == 303


def test_a_form_of_another_site_does_nothing(house: House) -> None:
    where = recorded(house, "IPP-1")
    browser = house.browser(SECOND)
    other = house.browser(FIRST).token()
    for token in ("", "x", other):
        answer = browser.post(f"{where}/decision", data={"jeton": token, "decision": "accepter"})
        assert answer.status_code == 403
    assert "En attente d'une décision" in browser.read(where)


def test_what_the_database_refuses_is_said_in_a_sentence(house: House) -> None:
    first, second = house.browser(FIRST), house.browser(SECOND)
    where = recorded(house, "IPP-1")
    for browser, path, form, said in (
        (first, f"{where}/decision", {"decision": "accepter"}, "une autre personne doit en"),
        (first, f"{where}/ouverture", {}, "pas été acceptée"),
        (second, f"{where}/ouverture", {}, "Seule la personne qui a enregistré"),
        (second, "/demandes/99/decision", {"decision": "accepter"}, "existe pas"),
    ):
        status, page = browser.submit(path, **form)
        assert status == (404 if "99" in path else 409)
        assert said in page
    second.submit(f"{where}/decision", decision="refuser")
    status, page = second.submit(f"{where}/decision", decision="accepter")
    assert (status, "a déjà décidé" in page) == (409, True)
    assert "Refusée" in first.read(where)
    assert first.get("/demandes/99").status_code == 404
    assert consulted(house) == []


def test_a_decision_is_one_of_two(house: House) -> None:
    where = recorded(house, "IPP-1")
    second = house.browser(SECOND)
    assert second.submit(f"{where}/decision", decision="peut-être") == (303, where)
    assert second.submit(f"{where}/decision") == (303, where)
    assert "En attente d'une décision" in second.read(where)


@pytest.mark.parametrize(
    ("form", "said"),
    [
        ({"reference": ""}, "Donnez la référence"),
        ({"reference": "Mme Exemple"}, "Donnez la référence"),
        ({"personnes": " \n"}, "Désignez au moins une personne"),
        ({"personnes": "IPP-1\n" + "0" * 32}, "de a à f : 1."),
        ({"motif": "exercise-of-rights", "numerotation": "autre"}, "Choisissez"),
        (
            {"motif": "exercise-of-rights", "numerotation": HOSPITAL, "personnes": "é\nIPP-1"},
            "numéros de patient : 1.",
        ),
    ],
)
def test_what_is_mistyped_is_shown_again_with_why(
    house: House, form: dict[str, str], said: str
) -> None:
    browser = house.browser(FIRST)
    good = {"motif": "health-risk", "reference": "PROT-1", "personnes": "0" * 32}
    status, page = browser.submit("/demandes", **(good | form))
    assert status == 422
    assert said in page
    assert 'aria-invalid="true"' in page
    # Nothing typed is lost, and nothing was recorded.
    for value in (good | form).values():
        assert all(line in page for line in value.split())
    assert ask(house.connect(None), "select 1 from correspondence.request") == []


def test_a_list_has_a_length(house: House, monkeypatch: pytest.MonkeyPatch) -> None:
    browser = house.browser(FIRST)
    monkeypatch.setattr(app, "MOST_PEOPLE", 2)
    people = "\n".join(str(n) * 32 for n in range(3))
    form = {"motif": "health-risk", "reference": "PROT-1", "personnes": people}
    assert "2 personnes au plus" in browser.submit("/demandes", **form)[1]
    monkeypatch.setattr(entrance, "LONGEST_FORM", 50)
    assert browser.submit("/demandes", **form)[0] == 400


def test_a_request_without_a_purpose_begins_by_asking_it(house: House) -> None:
    browser = house.browser(FIRST)
    for path in ("/demandes/nouvelle", "/demandes/nouvelle?motif=curiosity"):
        page = browser.read(path)
        assert all(f"motif={purpose.value}" in page for purpose in Purpose)
    assert browser.submit("/demandes", motif="curiosity") == (303, "/demandes/nouvelle")


def test_every_answer_stays_out_of_caches_frames_and_scripts(house: House) -> None:
    browser = house.browser(FIRST)
    for answer in (
        browser.get("/"),
        browser.get("/style.css"),
        browser.get("/nowhere"),
        browser.put("/"),
        house.browser().get("/"),
        house.browser().get("/entree"),
    ):
        held = answer.headers
        assert held["cache-control"] == "no-store"
        assert "default-src 'none'" in held["content-security-policy"]
        assert "frame-ancestors 'none'" in held["content-security-policy"]
        assert "script" not in held["content-security-policy"]
        assert held["x-content-type-options"] == "nosniff"
        assert held["strict-transport-security"]
    assert "<script" not in browser.read("/")


def test_a_cookie_is_for_this_host_over_tls_alone(house: House) -> None:
    browser = house.browser()
    entered = browser.get("/entree")
    state = entered.headers["location"].partition("state=")[2]
    back = browser.get("/retour", params={"state": state, "code": FIRST})
    for set_cookie in (entered.headers["set-cookie"], back.headers.get_list("set-cookie")[0]):
        assert set_cookie.startswith("__Host-")
        held = set_cookie.lower()
        assert all(word in held for word in ("; secure", "; httponly", "; path=/", "samesite=lax"))
        assert "domain" not in held
    assert len({house.browser(FIRST).cookies[entrance.SESSION_COOKIE] for _ in range(3)}) == 3


def test_the_site_answers_to_its_own_name(house: House) -> None:
    for name in ("192.0.2.1", "elsewhere.example.org"):
        answer = house.browser(FIRST).get("/", headers={"host": name})
        assert answer.status_code == 421
    # A name has no case: browsers write it small, whatever the site did.
    walls = Walls(house.door.app(), HOST.upper(), PROVIDER)
    for name in (HOST, HOST.title()):
        assert Browser(walls).get("/", headers={"host": name}).status_code == 303


def test_a_database_that_fails_is_told_without_a_word_of_it(house: House) -> None:
    browser = house.browser(FIRST)
    house.down = True
    answer = browser.get("/")
    assert answer.status_code == 503
    assert "La base nominative ne répond pas" in plain(answer)
    assert "Réessayez" in plain(answer)
    assert "IPP-1" not in answer.text + "".join(house.said)
    assert house.said[-1] == "the nominative database failed: OperationalError"
    house.down = False
    house.keys = type(house.keys).draw()
    where = "/demandes"
    status, page = browser.submit(
        where, motif="health-risk", reference="PROT-1", personnes="0" * 32
    )
    assert (status, "clés viennent" in page) == (409, True)


def test_a_fault_of_the_program_shows_nothing_of_what_was_typed(
    house: House, monkeypatch: pytest.MonkeyPatch
) -> None:
    browser = house.browser(FIRST)

    typed = "IPP-1"

    def fails(*_: object, **__: object) -> None:
        raise ZeroDivisionError(typed)

    monkeypatch.setattr(requests, "requests", fails)
    answer = browser.get("/")
    assert answer.status_code == 500
    assert "Une erreur est survenue" in plain(answer)
    assert answer.headers["cache-control"] == "no-store"
    assert "ZeroDivisionError" in house.said[-1]
    assert typed not in answer.text + "".join(house.said)


def test_the_journal_names_the_team_and_no_patient(house: House) -> None:
    where = accepted(house, "IPP-1")
    house.browser(FIRST).submit(f"{where}/ouverture")
    said = "\n".join(house.said)
    assert f"signed in: `{FIRST}`" in said
    for secret in (house.people["IPP-1"], "IPP-1", "Exemple", "Alix", "PROT-2026/7"):
        assert secret not in said


def test_the_home_page_puts_each_request_where_it_waits(house: House) -> None:
    to_decide, to_open = recorded(house, "IPP-1", by=SECOND), accepted(house, "IPP-2")
    mine, said_no = recorded(house, "IPP-3"), recorded(house, "IPP-1")
    house.browser(SECOND).submit(f"{said_no}/decision", decision="refuser")
    page = house.browser(FIRST).read("/")
    parts = page.split("<h2>")[1:]
    assert [part.partition("</h2>")[0] for part in parts] == [
        "À décider",
        "Acceptées, à ouvrir",
        "Les vôtres, en attente d'une autre personne",
        "Les autres",
    ]
    for part, where in zip(parts, (to_decide, to_open, mine, said_no), strict=True):
        assert part.count("<li>") == 1
        assert f'href="{where}"' in part
    page = house.browser(SECOND).read("/")
    assert page.split("À décider")[1].split("<h2>")[0].count("<li>") == 1


def test_an_operator_learns_whether_the_team_can_work(
    house: House, monkeypatch: pytest.MonkeyPatch
) -> None:
    browser = house.browser()
    assert browser.read("/etat/pret") == "pret\n"
    house.down = True
    # What was just found holds a moment: asking again costs the database nothing.
    assert browser.read("/etat/pret") == "pret\n"
    monkeypatch.setattr(entrance, "HEALTH_SECONDS", 0)
    house.door._asked_until = 0
    answer = browser.get("/etat/pret")
    assert (answer.status_code, answer.text) == (503, "indisponible\n")
    assert house.said == ["not ready, the nominative database failed: OperationalError"]
    # The service itself is there all along.
    assert browser.read("/etat/vivant") == "vivant\n"
    house.down = False
    house.keys = type(house.keys).draw()
    assert browser.get("/etat/pret").status_code == 503
    assert "not ready, the table of correspondence does not open" in house.said[-1]


def test_a_number_no_request_can_have_is_not_found(house: House) -> None:
    browser = house.browser(FIRST)
    for number in (0, 99, 2**63, 10**30):
        assert browser.get(f"/demandes/{number}").status_code == 404
        # The database has no such function for a number larger than its own.
        assert browser.submit(f"/demandes/{number}/decision", decision="refuser")[0] == 404
