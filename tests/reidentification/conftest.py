"""The door of the restricted team, on a real database, with a provider that believes codes."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from httpx import Response
from psycopg import Connection, OperationalError
from starlette.testclient import TestClient

from eds.door import entrance
from eds.door.entrance import Walls
from eds.door.signin import NoAnswerError, Question, Sessions, SignInError, TurnedAwayError
from eds.intake.answers import Answers
from eds.nominative.correspondence import Correspondence, Newcomer
from eds.nominative.keys import Keys
from eds.reidentification import app
from eds.reidentification.address import OPENS
from eds.reidentification.app import Door
from tests.databases import Server

HOST = "reidentification.example.org"
PROVIDER = "https://identity.example.org"
HOSPITAL = "hopital-exemple"
TEAM = ("camille.exemple", "dominique.exemple")


@dataclass
class Provides:
    """The provider: a code is the name of who signs in, and the team is known."""

    team: tuple[str, ...] = TEAM

    def ask(self, question: Question) -> str:
        return f"{PROVIDER}/auth?state={question.state}"

    def answer(self, code: str, question: Question) -> tuple[str, str]:
        if code == "refused":
            raise SignInError("the provider refused the code (400)")
        if code == "silent":
            raise NoAnswerError("the provider does not answer: TimeoutError")
        if code not in self.team:
            raise TurnedAwayError(code, OPENS.profile, f"proof-of-{code}")
        return code, f"proof-of-{code}"

    def leave(self, proof: str) -> str:
        return f"{PROVIDER}/logout?id_token_hint={proof}"


def plain(answer: Response) -> str:
    """A page as one types it: French sets apostrophes and some spaces in its own way."""
    text = answer.text.replace("&nbsp;", " ").replace("\N{NO-BREAK SPACE}", " ")
    return text.replace("\N{RIGHT SINGLE QUOTATION MARK}", "'")


class Browser(TestClient):
    """One person's browser, which follows nothing by itself."""

    def __init__(self, walls: Walls) -> None:
        super().__init__(
            walls, base_url=f"https://{HOST}", follow_redirects=False, raise_server_exceptions=False
        )

    def sign_in(self, name: str) -> Browser:
        away = self.get("/entree")
        assert away.status_code == 303
        (state,) = parse_qs(urlsplit(away.headers["location"]).query)["state"]
        back = self.get("/retour", params={"state": state, "code": name})
        assert back.headers.get("location") == "/", back.text
        return self

    def token(self) -> str:
        found = re.search(r'name="jeton" value="([^"]+)"', self.get("/").text)
        assert found
        return found[1]

    def read(self, path: str) -> str:
        answer = self.get(path)
        assert answer.status_code == 200, (path, answer.status_code)
        return plain(answer)

    def submit(self, path: str, **form: str) -> tuple[int, str]:
        """Sends a form of the site's, and gives what came back: a page, or where it leads."""
        answer = self.post(path, data={"jeton": self.token()} | form)
        return answer.status_code, answer.headers.get("location") or plain(answer)


@dataclass
class House:
    """The site: its database, its door, and the time it is."""

    connect: Callable[[str | None], Connection]
    keys: Keys
    said: list[str]
    answers: Answers
    people: dict[str, str] = field(default_factory=dict)
    now: datetime = field(default_factory=lambda: datetime.now(UTC))
    down: bool = False
    provider: Provides = field(default_factory=Provides)

    def __post_init__(self) -> None:
        def team() -> Connection:
            if self.down:
                raise OperationalError("connection to server at 192.0.2.1 failed for IPP-1")
            return self.connect("eds_reidentification")

        self.door = Door(
            sessions=Sessions(self.provider, lambda: self.now),
            connect=team,
            keys=lambda: self.keys,
            answers=self.answers,
            numberings=(HOSPITAL, "recherche-passee"),
            copy_within=timedelta(days=8),
            clock=lambda: self.now,
            provider=PROVIDER,
            host=HOST,
        )
        self.walls = self.door.app()

    def browser(self, name: str | None = None) -> Browser:
        browser = Browser(self.walls)
        return browser.sign_in(name) if name else browser

    def later(self, after: timedelta) -> None:
        self.now += after


@pytest.fixture
def house(server: Server, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[House]:
    name = server.make("nominative")
    opened: list[Connection] = []

    def connect(role: str | None) -> Connection:
        opened.append(server.connect(name, role))
        return opened[-1]

    said: list[str] = []
    for tells in (app, entrance):
        monkeypatch.setattr(tells, "say", said.append)
    answers = Answers(tmp_path / "answers")
    answers.folder.mkdir()
    house = House(connect, Keys.draw(), said, answers)
    intake = connect("eds_pseudonymisation")
    filed = Correspondence(intake, house.keys)
    with intake.transaction():
        filed.begin()
        house.people = {
            number: str(pseudonym)
            for number, pseudonym in filed.people(
                HOSPITAL,
                [
                    Newcomer(
                        f"IPP-{n}",
                        {
                            "nom": f"Exemple-{n} <b>",
                            "prenom": "Alix",
                            "date_naissance": f"1960-01-0{n}",
                            "sexe": "f",
                            "ins": None,
                        },
                        date(2026, 1, 1),
                    )
                    for n in (1, 2, 3)
                ],
            ).items()
        }
    yield house
    for connection in opened:
        connection.close()
