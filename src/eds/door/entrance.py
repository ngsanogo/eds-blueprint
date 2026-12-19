"""What the pages of every door go through: who is in, what is refused, and how it is told.

Nothing answers before someone signed in with the profile the door opens to,
but the way in, the pages' style, and whether the service runs and can work,
for who operates it. What cannot be done is told in a sentence, with what to
do next. The journal is told who came in, who was turned away and what failed.
"""

from __future__ import annotations

import asyncio
import secrets
import time
import traceback
import urllib.parse
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from functools import cache
from importlib import resources
from typing import Any
from zoneinfo import ZoneInfo

from jinja2 import DictLoader, Environment, StrictUndefined
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect, Request
from starlette.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from starlette.routing import Route

from eds.door.address import BACK
from eds.door.connections import REQUEST_SECONDS
from eds.door.journal import say
from eds.door.signin import NoAnswerError, Session, Sessions, SignInError, TurnedAwayError
from eds.door.texts import Told, shared

# `__Host-`: the browser takes it from this host over TLS alone, and gives it to no other.
SESSION_COOKIE = "__Host-eds-session"
ENTRY_COOKIE = "__Host-eds-entry"
# A list of ten thousand people, and room to spare; a form full of criteria.
LONGEST_FORM = 1024 * 1024
MOST_FIELDS = 100
# Sooner, so that whoever sent a form too slowly is told so.
FORM_SECONDS = REQUEST_SECONDS - 2
# How long an answer about this service's health is good for: whoever asks
# more often costs the database nothing.
HEALTH_SECONDS = 10
# The largest number the register gives.
LARGEST = 2**63 - 1
PARIS = ZoneInfo("Europe/Paris")


class FormError(Exception):
    """What was typed cannot be taken; `problems` says why, by field."""

    def __init__(self, problems: Mapping[str, str]) -> None:
        super().__init__(", ".join(problems))
        self.problems = problems


def pages(package: str) -> Environment:
    """A door's own pages, in the frame they all share."""
    held = {
        item.name: item.read_text(encoding="utf-8")
        for folder in (resources.files("eds.door"), resources.files(package))
        for item in folder.joinpath("pages").iterdir()
        if item.name.endswith(".html")
    }
    made = Environment(
        loader=DictLoader(held),
        autoescape=True,
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    made.filters["moment"] = lambda at: f"{at.astimezone(PARIS):%d/%m/%Y à %H:%M}"
    made.filters["day"] = lambda on: f"{on:%d/%m/%Y}"
    return made


@cache
def _style() -> bytes:
    return resources.files("eds.door").joinpath("pages/style.css").read_bytes()


@dataclass(frozen=True)
class Asked:
    """One request of a browser, whose session is open."""

    session: Session
    number: int
    query: Mapping[str, str]
    form: Mapping[str, str]


@dataclass
class Entrance(ABC):
    """The way in and out of a door, and what its pages are made from.

    A door gives its name, its templates and its sentences, and says what its
    pages do (`pages`), what it does when they fail (`act`) and whether it can
    work at all (`can_work`).
    """

    sessions: Sessions
    clock: Callable[[], datetime]
    # What the browser may be sent to besides this site: the provider.
    provider: str
    host: str
    # Whether it can work, until when that holds, and who may ask it.
    _works: bool = field(init=False, default=False)
    _asked_until: float = field(init=False, default=0.0)
    _asking: asyncio.Lock = field(init=False, default_factory=asyncio.Lock)

    @property
    @abstractmethod
    def name(self) -> str:
        """What the door is called, at the top of its pages."""

    @property
    @abstractmethod
    def templates(self) -> Environment: ...

    @property
    @abstractmethod
    def sentences(self) -> Mapping[str, Told]:
        """What it tells in its own words, instead of those every door shares."""

    @abstractmethod
    def routes(self) -> list[Route]:
        """Its own pages."""

    @abstractmethod
    def act(self, act: Callable[[Asked], Response], asked: Asked) -> Response:
        """Has a page answer, and tells what its own failures mean."""

    @abstractmethod
    def can_work(self) -> bool: ...

    # What every answer goes through.

    def app(self) -> Walls:
        ways = [
            Route("/entree", self.enter),
            Route(BACK, self.come_back),
            Route("/sortie", self.leave, methods=["POST"]),
            Route("/style.css", self.style),
            Route("/etat/vivant", self.alive),
            Route("/etat/pret", self.ready),
        ]
        inner = Starlette(
            routes=[*self.routes(), *ways],
            exception_handlers={404: self._lost, 405: self._lost, Exception: self._fault},
        )
        return Walls(inner, self.host, self.provider)

    def page(self, name: str, *, status: int = 200, **held: Any) -> HTMLResponse:
        page = self.templates.get_template(name)
        text = page.render({"session": None, "door": self.name} | held)
        return HTMLResponse(text, status_code=status)

    def told(
        self,
        what: str,
        *,
        status: int,
        session: Session | None = None,
        again: str = "/",
        why: str = "",
    ) -> HTMLResponse:
        told = self.sentences.get(what) or shared()[what]
        return self.page(
            "told.html",
            status=status,
            session=session,
            title=told.title,
            text=told.text.format(why=why),
            action=told.action,
            again=again,
        )

    async def _lost(self, request: Request, _: Exception) -> Response:
        return self.told("lost", status=404)

    async def _fault(self, request: Request, _: Exception) -> Response:
        return self.told("fault", status=500)

    def inside(self, act: Callable[[Asked], Response]) -> Callable[[Request], Awaitable[Response]]:
        """Has a page answer whoever signed in, and nobody else."""

        async def answer(request: Request) -> Response:
            session = self.sessions.find(request.cookies.get(SESSION_COOKIE, ""))
            if session is None:
                if request.method == "POST":
                    return self.told("ended", status=401, again="/entree")
                return RedirectResponse("/entree", status_code=303)
            form: Mapping[str, str] = {}
            if request.method == "POST":
                try:
                    form = await _form(request)
                except FormError:
                    return self.told("form-cut", status=400, session=session)
                if not _ours(form, session):
                    say(f"a form that is not ours was refused, for `{session.member}`")
                    return self.told("form-strange", status=403, session=session)
            number = request.path_params.get("number", 0)
            if number > LARGEST:
                return self.told("lost", status=404, session=session)
            asked = Asked(session, number, dict(request.query_params), form)
            return await run_in_threadpool(self.act, act, asked)

        return answer

    # What an operator asks: is the service there, and can people work.

    async def alive(self, request: Request) -> Response:
        return PlainTextResponse("vivant\n")

    async def ready(self, request: Request) -> Response:
        async with self._asking:
            if time.monotonic() >= self._asked_until:
                self._works = await run_in_threadpool(self.can_work)
                self._asked_until = time.monotonic() + HEALTH_SECONDS
        return PlainTextResponse(
            "pret\n" if self._works else "indisponible\n",
            status_code=200 if self._works else 503,
        )

    # The way in and out.

    async def enter(self, request: Request) -> Response:
        kept, where = self.sessions.begin()
        answer = RedirectResponse(where, status_code=303)
        _keep(answer, ENTRY_COOKIE, kept)
        return answer

    async def come_back(self, request: Request) -> Response:
        kept = request.cookies.get(ENTRY_COOKIE, "")
        state, code = (request.query_params.get(name, "") for name in ("state", "code"))
        try:
            name, session = await run_in_threadpool(self.sessions.finish, kept, state, code)
        except TurnedAwayError as turned:
            say(f"turned away: {turned}")
            answer: Response = self.told(
                "turned-away", status=403, again=self.sessions.provider.leave(turned.proof)
            )
        except NoAnswerError as error:
            say(f"nobody signed in: {error}")
            answer = self.told("no-provider", status=503, again="/entree")
        except SignInError as error:
            say(f"nobody signed in: {error}")
            answer = self.told("not-signed-in", status=400, again="/entree")
        else:
            say(f"signed in: `{session.member}`")
            answer = RedirectResponse("/", status_code=303)
            _keep(answer, SESSION_COOKIE, name)
        _drop(answer, ENTRY_COOKIE)
        return answer

    async def leave(self, request: Request) -> Response:
        name = request.cookies.get(SESSION_COOKIE, "")
        session = self.sessions.find(name)
        if session is None:
            return RedirectResponse("/entree", status_code=303)
        try:
            form = await _form(request)
        except FormError:
            form = {}
        if not _ours(form, session):
            return RedirectResponse("/", status_code=303)
        self.sessions.close(name)
        say(f"signed out: `{session.member}`")
        answer = RedirectResponse(self.sessions.provider.leave(session.proof), status_code=303)
        _drop(answer, SESSION_COOKIE)
        return answer

    async def style(self, request: Request) -> Response:
        return Response(_style(), media_type="text/css")


def _ours(form: Mapping[str, str], session: Session) -> bool:
    """Whether a form is one this session was given, and not another site's."""
    return secrets.compare_digest(form.get("jeton", "").encode(), session.token.encode())


def _keep(answer: Response, name: str, value: str) -> None:
    # `lax`: the browser gives it when the provider sends it back here, and with no
    # form of another site.
    answer.set_cookie(name, value, path="/", secure=True, httponly=True, samesite="lax")


def _drop(answer: Response, name: str) -> None:
    answer.delete_cookie(name, path="/", secure=True, httponly=True, samesite="lax")


async def _form(request: Request) -> dict[str, str]:
    """What a form says, each field once; it is read whole, within bounds."""
    body = bytearray()
    try:
        async with asyncio.timeout(FORM_SECONDS):
            async for part in request.stream():
                body += part
                if len(body) > LONGEST_FORM:
                    raise FormError({"": "too long"})
        read = urllib.parse.parse_qsl(
            body.decode("ascii"),
            keep_blank_values=True,
            errors="strict",
            max_num_fields=MOST_FIELDS,
        )
    except (TimeoutError, ClientDisconnect, ValueError):
        raise FormError({"": "not a form"}) from None
    return dict(read)


type Messages = Callable[[], Awaitable[Any]]
type Sends = Callable[[Any], Awaitable[None]]


class Walls:
    """What every answer carries, and the one name this site answers to."""

    def __init__(self, app: Any, host: str, provider: str) -> None:
        self.app = app
        # As browsers write it, whatever the case the site gave it in.
        self.host = host.lower().encode()
        self.added: tuple[tuple[bytes, bytes], ...] = (
            (
                b"content-security-policy",
                # A form may lead to the provider: signing out does.
                f"default-src 'none'; style-src 'self'; form-action 'self' {provider}; "
                "base-uri 'none'; frame-ancestors 'none'".encode(),
            ),
            (b"strict-transport-security", b"max-age=31536000"),
            (b"x-content-type-options", b"nosniff"),
            (b"referrer-policy", b"same-origin"),
            (b"cross-origin-opener-policy", b"same-origin"),
            # Nothing stays on the workstation, a page with identities least of all.
            (b"cache-control", b"no-store"),
        )

    async def __call__(self, scope: Any, receive: Messages, send: Sends) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with(message: Any) -> None:
            if message["type"] == "http.response.start":
                message["headers"] = [*message.get("headers", []), *self.added]
            await send(message)

        named = [value.lower() for name, value in scope["headers"] if name == b"host"]
        if named != [self.host]:
            answer = Response("Ce service ne porte pas ce nom.", 421, media_type="text/plain")
            await answer(scope, receive, send_with)
            return
        try:
            await self.app(scope, receive, send_with)
        except Exception as error:
            # The browser was told. Its message may quote what was typed, and goes to the
            # journal: only where it came from does.
            places = "".join(traceback.format_tb(error.__traceback__))
            say(f"stopped by a fault of the program: {type(error).__name__}\n{places}")
