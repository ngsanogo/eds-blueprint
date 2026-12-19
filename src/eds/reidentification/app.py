"""The pages the restricted team works in.

Nothing answers before someone signed in with the team's profile, but the way
in, the page's style, and whether this service runs and reaches its database,
for who operates it. What a form says is checked here for the person's
sake, and again by the database, which holds the rules.

What cannot be done is told in a sentence, with what to do next. The journal
is told who came in, who was turned away and what failed; it never holds an
identity, a number or a pseudonym.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import re
import secrets
import sys
import time
import traceback
import urllib.parse
from calendar import monthrange
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from functools import cache
from importlib import resources
from typing import Any
from zoneinfo import ZoneInfo

import psycopg
from jinja2 import DictLoader, Environment, StrictUndefined
from psycopg import Connection
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect, Request
from starlette.responses import (
    HTMLResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from starlette.routing import Route

from eds.french import french
from eds.intake.answers import Answers
from eds.intake.criteria import MOST_CRITERIA, Criteria, Event
from eds.intake.dictionary import platform_dictionary
from eds.intake.values import SHAPES, Kind
from eds.nominative import requests as register
from eds.nominative.correspondence import Pseudonym, check_keys
from eds.nominative.keys import Keys, KeysError
from eds.nominative.requests import (
    DESCRIBES,
    MOST_PEOPLE,
    Claim,
    Named,
    Person,
    Purpose,
    Reason,
    RequestError,
)
from eds.reidentification import forms
from eds.reidentification.address import BACK
from eds.reidentification.document import identity_value, parts
from eds.reidentification.forms import FormError, Line
from eds.reidentification.signin import (
    NoAnswerError,
    Session,
    Sessions,
    SignInError,
    TurnedAwayError,
)
from eds.reidentification.texts import texts
from eds.reidentification.workbook import MEDIA_TYPE, workbook

# `__Host-`: the browser takes it from this host over TLS alone, and gives it to no other.
SESSION_COOKIE = "__Host-eds-session"
ENTRY_COOKIE = "__Host-eds-entry"
# A list of ten thousand pseudonyms, and room to spare; a form full of criteria.
LONGEST_FORM = 1024 * 1024
MOST_FIELDS = 100
# What it takes to write to someone, and to tell them from another: the rest of their identity
# stays where it is.
TO_WRITE_TO = ("nom", "prenom", "date_naissance")
# Someone who exercises their rights may have several numbers, and children.
MOST_NUMBERS = 20
# How long a caller may take to come in, to say each request whole, and to take what is answered.
REQUEST_SECONDS = 10
# Sooner, so that whoever sent a form too slowly is told so.
FORM_SECONDS = REQUEST_SECONDS - 2
PARIS = ZoneInfo("Europe/Paris")

REFERENCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,63}")
# The register, the traces and the officer's mail say the reference: the database refuses it too.
HOLDS_PSEUDONYM = re.compile(r"[0-9a-f]{32}", re.IGNORECASE)
PSEUDONYM = re.compile(r"[0-9a-f]{32}")
# A patient's number, as a deposit writes it.
NUMBER = SHAPES[Kind.IDENTIFIER]


# How long an answer about this service's health is good for: whoever asks
# more often costs the database nothing.
HEALTH_SECONDS = 10
# Whoever waits for the warehouse sees the page again by itself, for a few
# minutes: for ever, it would keep their session from ending.
LOOK_AGAIN_SECONDS = 15
LOOKS = 16
# The officer's message leaves within the minute. Later than this, something
# holds it back, and the page says whom to warn.
OFFICER_TOLD_WITHIN = timedelta(minutes=5)
# The largest number the register gives.
LARGEST = 2**63 - 1

type Connect = Callable[[], Connection]


def say(line: str) -> None:
    """One line of the journal."""
    sys.stdout.write(f"{line}\n")
    sys.stdout.flush()


def _due(claim: Claim, received_on: date, copy_within: timedelta) -> date:
    """The last day to answer someone who exercises their rights.

    A month later (GDPR, 12.3), and sooner for a copy of health data, as the
    establishment sets it.
    """
    if claim is Claim.ACCESS:
        return received_on + copy_within
    year, month = divmod(received_on.year * 12 + received_on.month, 12)
    return date(year, month + 1, min(received_on.day, monthrange(year, month + 1)[1]))


def _people(count: int | None) -> str:
    """How many people, set as French sets a number."""
    if count is None:
        return "Personnes recherchées"
    number = f"{count:,}".replace(",", "\N{NARROW NO-BREAK SPACE}")
    return f"{number} personne{'s' if count > 1 else ''}"


@cache
def _pages() -> Environment:
    folder = resources.files("eds.reidentification").joinpath("pages")
    held = {
        item.name: item.read_text(encoding="utf-8")
        for item in folder.iterdir()
        if item.name.endswith(".html")
    }
    pages = Environment(
        loader=DictLoader(held),
        autoescape=True,
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    pages.filters["moment"] = lambda at: f"{at.astimezone(PARIS):%d/%m/%Y à %H:%M}"
    pages.filters["day"] = lambda on: f"{on:%d/%m/%Y}"
    pages.filters["due"] = lambda asked, copy_within: _due(
        asked.claim, asked.received_on, copy_within
    )
    pages.filters["people"] = _people
    pages.filters["decimal"] = lambda number: f"{number:f}".replace(".", ",")
    return pages


@cache
def _style() -> bytes:
    return resources.files("eds.reidentification").joinpath("pages/style.css").read_bytes()


@cache
def _copy_style() -> tuple[str, str]:
    """The style a copy carries, and what tells it from any other: no other applies there."""
    style = resources.files("eds.reidentification").joinpath("pages/copy.css").read_bytes()
    return style.decode(), base64.b64encode(hashlib.sha256(style).digest()).decode()


@dataclass(frozen=True)
class Typed:
    """What the form of a new request says, once it can be taken."""

    reference: str
    pseudonyms: tuple[Pseudonym, ...] = ()
    people: tuple[Named, ...] = ()
    claim: Claim | None = None
    received_on: date | None = None
    criteria: Criteria | None = None


@dataclass(frozen=True)
class Asked:
    """One request of a browser, whose session is open."""

    session: Session
    number: int
    query: Mapping[str, str]
    form: Mapping[str, str]


@dataclass
class Door:
    """The pages, and what they are made from."""

    sessions: Sessions
    connect: Connect
    keys: Callable[[], Keys]
    # The copies of their data that people asked for, once they are made.
    answers: Answers
    # Whose numbers the sources of the catalogue bear; the table may know others.
    numberings: tuple[str, ...]
    # How long the hospital has to hand over a copy, from the day it was asked.
    copy_within: timedelta
    clock: Callable[[], datetime]
    # What the browser may be sent to besides this site: the provider.
    provider: str
    host: str
    routes: list[Route] = field(init=False)
    # Whether the database answered, until when that holds, and who may ask it.
    _works: bool = field(init=False, default=False)
    _asked_until: float = field(init=False, default=0.0)
    _asking: asyncio.Lock = field(init=False, default_factory=asyncio.Lock)

    def __post_init__(self) -> None:
        self.routes = [
            Route("/", self._inside(self.home)),
            Route("/demandes/nouvelle", self._inside(self.new)),
            Route("/demandes", self._inside(self.record), methods=["POST"]),
            Route("/demandes/{number:int}", self._inside(self.show)),
            Route("/demandes/{number:int}/decision", self._inside(self.decide), methods=["POST"]),
            Route("/demandes/{number:int}/ouverture", self._inside(self.open), methods=["POST"]),
            Route(
                "/demandes/{number:int}/execution", self._inside(self.carry_out), methods=["POST"]
            ),
            Route("/demandes/{number:int}/copie", self._inside(self.hand_over), methods=["POST"]),
            Route("/demandes/{number:int}/liste", self._inside(self.give_list), methods=["POST"]),
            Route("/entree", self.enter),
            Route(BACK, self.come_back),
            Route("/sortie", self.leave, methods=["POST"]),
            Route("/style.css", self.style),
            Route("/etat/vivant", self.alive),
            Route("/etat/pret", self.ready),
        ]

    # What every answer goes through.

    def app(self) -> Starlette:
        return Starlette(
            routes=self.routes,
            exception_handlers={404: self._lost, 405: self._lost, Exception: self._fault},
        )

    def _page(self, name: str, *, status: int = 200, **held: Any) -> HTMLResponse:
        session = held.pop("session", None)
        page = _pages().get_template(name)
        text = page.render(
            session=session,
            purposes=texts().purposes,
            claims=texts().claims,
            copy_within=self.copy_within,
            events=texts().events,
            **held,
        )
        return HTMLResponse(text, status_code=status)

    def _told(
        self,
        what: str,
        *,
        status: int,
        session: Session | None = None,
        again: str = "/",
        why: str = "",
    ) -> HTMLResponse:
        told = texts().told[what]
        return self._page(
            "told.html",
            status=status,
            session=session,
            title=told.title,
            text=told.text.format(why=why),
            action=told.action,
            again=again,
        )

    async def _lost(self, request: Request, _: Exception) -> Response:
        return self._told("lost", status=404)

    async def _fault(self, request: Request, _: Exception) -> Response:
        return self._told("fault", status=500)

    def _inside(self, act: Callable[[Asked], Response]) -> Callable[[Request], Awaitable[Response]]:
        """Has a page answer whoever signed in, and nobody else."""

        async def answer(request: Request) -> Response:
            session = self.sessions.find(request.cookies.get(SESSION_COOKIE, ""))
            if session is None:
                if request.method == "POST":
                    return self._told("ended", status=401, again="/entree")
                return RedirectResponse("/entree", status_code=303)
            form: Mapping[str, str] = {}
            if request.method == "POST":
                try:
                    form = await _form(request)
                except FormError:
                    return self._told("form-cut", status=400, session=session)
                if not _ours(form, session):
                    say(f"a form that is not ours was refused, for `{session.member}`")
                    return self._told("form-strange", status=403, session=session)
            number = request.path_params.get("number", 0)
            if number > LARGEST:
                return self._told("lost", status=404, session=session)
            asked = Asked(session, number, dict(request.query_params), form)
            return await run_in_threadpool(self._act, act, asked)

        return answer

    def _act(self, act: Callable[[Asked], Response], asked: Asked) -> Response:
        try:
            return act(asked)
        except RequestError as refused:
            unknown = refused.reason is Reason.UNKNOWN
            return self._told(
                "impossible",
                status=404 if unknown else 409,
                session=asked.session,
                again="/" if unknown or not asked.number else f"/demandes/{asked.number}",
                why=texts().refusals[refused.reason.name],
            )
        except psycopg.Error as error:
            say(f"the nominative database failed: {_failed(error)}")
        except KeysError as error:
            say(f"the table of correspondence does not open: {error}")
        again = f"/demandes/{asked.number}" if asked.number else "/"
        return self._told("unreachable", status=503, session=asked.session, again=again)

    # What an operator asks: is the service there, and can the team work.

    async def alive(self, request: Request) -> Response:
        return PlainTextResponse("vivant\n")

    async def ready(self, request: Request) -> Response:
        async with self._asking:
            if time.monotonic() >= self._asked_until:
                self._works = await run_in_threadpool(self._can_work)
                self._asked_until = time.monotonic() + HEALTH_SECONDS
        return PlainTextResponse(
            "pret\n" if self._works else "indisponible\n",
            status_code=200 if self._works else 503,
        )

    def _can_work(self) -> bool:
        try:
            with self.connect() as nominative:
                check_keys(nominative, self.keys())
        except psycopg.Error as error:
            say(f"not ready, the nominative database failed: {_failed(error)}")
        except KeysError as error:
            say(f"not ready, the table of correspondence does not open: {error}")
        else:
            return True
        return False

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
            answer: Response = self._told(
                "turned-away", status=403, again=self.sessions.provider.leave(turned.proof)
            )
        except NoAnswerError as error:
            say(f"nobody signed in: {error}")
            answer = self._told("no-provider", status=503, again="/entree")
        except SignInError as error:
            say(f"nobody signed in: {error}")
            answer = self._told("not-signed-in", status=400, again="/entree")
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

    # What the team does.

    def home(self, asked: Asked) -> Response:
        with self.connect() as nominative:
            every = register.requests(nominative)
        now, me = self.clock(), asked.session.member.lower()
        waiting = [one for one in every if one.accepted is None and one.is_open(now)]
        mine = [one for one in waiting if one.recorded_by.lower() == me]
        opened = [one for one in every if one.accepted and one.is_open(now)]
        return self._page(
            "home.html",
            session=asked.session,
            to_decide=[one for one in waiting if one not in mine],
            to_open=[one for one in opened if one.recorded_by.lower() == me],
            waiting=mine,
            others=[
                one
                for one in every
                if one not in waiting and not (one in opened and one.recorded_by.lower() == me)
            ],
            now=now,
            today=now.astimezone(PARIS).date(),
        )

    def new(self, asked: Asked) -> Response:
        try:
            purpose = Purpose(asked.query.get("motif", ""))
        except ValueError:
            return self._page("purpose.html", session=asked.session)
        if purpose not in DESCRIBES or asked.query.get("par") == "pseudonymes":
            return self._form(asked, purpose)
        held: list[Line] = [Line(Event.DIAGNOSIS)]
        typed: dict[str, str] = {}
        # The criteria of a request that was not accepted, to be corrected.
        like = asked.query.get("comme", "")
        if re.fullmatch(r"[0-9]{1,18}", like):
            with self.connect() as nominative:
                one = register.request(nominative, int(like))
            if one.selection is not None and one.selection.criteria is not None:
                held, typed = forms.as_typed(one.selection.criteria)
                typed["reference"] = one.reference
        return self._form(asked, purpose, typed=typed, lines=held)

    def _form(
        self,
        asked: Asked,
        purpose: Purpose,
        *,
        typed: Mapping[str, str] | None = None,
        lines: Sequence[Line] | None = None,
        problems: Mapping[str, str] | None = None,
        focus: int | None = None,
    ) -> Response:
        """The form of a new request, as it was typed; `lines` are its criteria, if it has any."""
        return self._page(
            "new.html",
            status=422 if problems else 200,
            session=asked.session,
            purpose=purpose,
            by_number=purpose is Purpose.EXERCISE_OF_RIGHTS,
            may_describe=purpose in DESCRIBES,
            numberings=self._numberings(purpose),
            typed=asked.form if typed is None else typed,
            lines=lines,
            most_lines=MOST_CRITERIA,
            analyses=platform_dictionary().analyses,
            today=self._today(),
            problems=problems or {},
            focus=focus,
        )

    def _numberings(self, purpose: Purpose) -> tuple[str, ...]:
        """Whose numbers someone may be named by: nobody is, but to exercise their rights."""
        if purpose is not Purpose.EXERCISE_OF_RIGHTS:
            return ()
        with self.connect() as nominative:
            return tuple(sorted({*self.numberings, *register.numberings(nominative)}))

    def record(self, asked: Asked) -> Response:
        try:
            purpose = Purpose(asked.form.get("motif", ""))
        except ValueError:
            return RedirectResponse("/demandes/nouvelle", status_code=303)
        lines = None
        if purpose in DESCRIBES and asked.form.get("par") == "criteres":
            lines = forms.edited(asked.form)
            if lines is not None:
                focus = len(lines) - 1 if "ajouter" in asked.form else None
                return self._form(asked, purpose, lines=lines, focus=focus)
            lines = forms.lines(asked.form)
        try:
            typed = self._typed(asked.form, purpose, lines)
        except FormError as error:
            return self._form(asked, purpose, lines=lines, problems=error.problems)
        with self.connect() as nominative:
            number = register.ask(
                nominative,
                self.keys(),
                asked.session.member,
                purpose,
                typed.reference,
                pseudonyms=typed.pseudonyms,
                people=typed.people,
                claim=typed.claim,
                received_on=typed.received_on,
                criteria=typed.criteria,
            )
        return RedirectResponse(f"/demandes/{number}", status_code=303)

    def _today(self) -> date:
        return self.clock().astimezone(PARIS).date()

    def _typed(
        self, form: Mapping[str, str], purpose: Purpose, described: Sequence[Line] | None
    ) -> Typed:
        said = texts().problems
        problems: dict[str, str] = {}
        rights = purpose is Purpose.EXERCISE_OF_RIGHTS
        reference = form.get("reference", "").strip()
        if not REFERENCE.fullmatch(reference):
            problems["reference"] = said["reference"]
        elif HOLDS_PSEUDONYM.search(reference) or reference in form.get("personnes", "").split():
            problems["reference"] = said["reference-names"]
        if described is not None:
            criteria = forms.criteria(form, described, self._today(), problems)
            if problems:
                raise FormError(problems)
            return Typed(reference, criteria=criteria)
        numbering = form.get("numerotation", "")
        claim = received_on = None
        if rights:
            if numbering not in self._numberings(purpose):
                problems["numerotation"] = said["numbering"]
            try:
                claim = Claim(form.get("objet", ""))
            except ValueError:
                problems["objet"] = said["claim"]
            received_on = forms.day(form.get("recue", ""))
            if received_on is None or received_on > self._today():
                problems["recue"] = said["received"]
        lines = list(dict.fromkeys(form.get("personnes", "").split()))
        if not rights:
            lines = list(dict.fromkeys(line.lower() for line in lines))
        shape, mistake, most = (
            (NUMBER, "not-numbers", MOST_NUMBERS)
            if rights
            else (PSEUDONYM, "not-pseudonyms", MOST_PEOPLE)
        )
        wrong = sum(not shape.fullmatch(one) for one in lines)
        if not lines:
            problems["personnes"] = said["nobody"]
        elif len(lines) > most:
            problems["personnes"] = said["too-many"].format(count=most)
        elif wrong:
            problems["personnes"] = said[mistake].format(count=wrong)
        if problems:
            raise FormError(problems)
        if rights:
            people = tuple(Named(numbering, line) for line in lines)
            return Typed(reference, people=people, claim=claim, received_on=received_on)
        return Typed(reference, pseudonyms=tuple(map(Pseudonym, lines)))

    def show(self, asked: Asked) -> Response:
        with self.connect() as nominative:
            one = register.request(nominative, asked.number)
            # Whom criteria found is a number to whoever decides, and nothing to whoever wrote them.
            named, found = (
                (register.named(nominative, self.keys(), asked.number), None)
                if one.selection is None
                else ((), register.found(nominative, asked.session.member, asked.number))
            )
            looked_up = register.looked_up(nominative, asked.number)
        mine = one.recorded_by.lower() == asked.session.member.lower()
        is_open = one.is_open(self.clock())
        can_open = is_open and bool(one.accepted) and mine
        if one.claim is Claim.ACCESS:
            # The register says when a copy was first made: it may be on its way again since.
            done = self.answers.people(one.number) is not None
        else:
            done = one.exercise is not None and one.exercise.done_at is not None
        is_undecided = is_open and one.accepted is None
        searches = is_undecided and one.selection is not None and one.selection.search is None
        waits = searches or (can_open and one.exercise is not None and not done)
        # The register refuses to go on before that; the copy of someone's data names them itself.
        must_look = one.claim not in (None, Claim.ACCESS) and not looked_up
        looked = asked.query.get("vue", "0")
        looks = int(looked) if re.fullmatch(r"[0-9]{1,3}", looked) else 0
        return self._page(
            "request.html",
            session=asked.session,
            request=one,
            named=named,
            by_number=one.purpose is Purpose.EXERCISE_OF_RIGHTS,
            is_open=is_open,
            mine=mine,
            # What should not be looked for is refused without waiting.
            can_decide=is_undecided and not mine,
            can_accept=one.selection is None
            # Nobody accepts criteria they cannot read.
            or (one.selection.criteria is not None and found is not None and found.is_acceptable),
            found=found,
            searches=searches,
            most=MOST_PEOPLE,
            analyses={one.code: one for one in platform_dictionary().analyses},
            can_open=can_open,
            must_look=must_look,
            done=done,
            waits=waits,
            untold=one.decided_at is not None
            and self.clock() - one.decided_at > OFFICER_TOLD_WITHIN,
            look_again=looks + 1 if waits and looks < LOOKS else 0,
            every=LOOK_AGAIN_SECONDS,
        )

    def decide(self, asked: Asked) -> Response:
        said = asked.form.get("decision", "")
        if said in ("accepter", "refuser"):
            with self.connect() as nominative:
                register.decide(
                    nominative, asked.session.member, asked.number, accepted=said == "accepter"
                )
        return RedirectResponse(f"/demandes/{asked.number}", status_code=303)

    def _opened(
        self, asked: Asked, *, as_file: bool = False
    ) -> tuple[register.Request, list[str], list[list[str]]]:
        """Who an accepted request is about: what is said of each, and for each."""
        with self.connect() as nominative:
            one = register.request(nominative, asked.number)
            found = register.consult(
                nominative, self.keys(), asked.session.member, asked.number, as_file=as_file
            )
        fields = [
            item
            for item in platform_dictionary().identity
            if one.purpose not in DESCRIBES or item.id in TO_WRITE_TO
        ]
        labels = ["Numéro du patient", "Établissement", *(french(item.label) for item in fields)]
        # Whoever asked by a pseudonym wants to know whose it is. Nobody else has a use for
        # it, and no file says it: that would be the table of correspondence, outside.
        by_pseudonym = one.selection is None and not as_file
        if by_pseudonym:
            labels.append("Pseudonyme")

        def said(person: Person) -> list[str]:
            identity = (identity_value(item, person.identity.get(item.id)) for item in fields)
            known = [person.identifier, person.numbering, *identity]
            return [*known, person.pseudonym] if by_pseudonym else known

        return one, labels, [said(person) for person in found]

    def open(self, asked: Asked) -> Response:
        one, labels, rows = self._opened(asked)
        return self._page(
            "opened.html",
            session=asked.session,
            request=one,
            rows=rows,
            labels=labels,
            missing=(one.people or 0) - len(rows),
            may_list=one.purpose in DESCRIBES,
        )

    def give_list(self, asked: Asked) -> Response:
        """The people to write to, for the tool that prints the letters."""
        with self.connect() as nominative:
            purpose = register.request(nominative, asked.number).purpose
        if purpose not in DESCRIBES:
            return RedirectResponse(f"/demandes/{asked.number}", status_code=303)
        one, labels, rows = self._opened(asked, as_file=True)
        name = f"demande-{one.number}.xlsx"
        return Response(
            workbook(f"Demande {one.number}", labels, rows),
            media_type=MEDIA_TYPE,
            headers={"content-disposition": f'attachment; filename="{name}"'},
        )

    def carry_out(self, asked: Asked) -> Response:
        with self.connect() as nominative:
            one = register.request(nominative, asked.number)
            # It cannot be undone: the page has them say so, or nothing is done.
            if one.claim is Claim.ERASURE and asked.form.get("definitif") != "oui":
                return RedirectResponse(f"/demandes/{asked.number}", status_code=303)
            register.carry_out(nominative, self.keys(), asked.session.member, asked.number)
        return RedirectResponse(f"/demandes/{asked.number}", status_code=303)

    def hand_over(self, asked: Asked) -> Response:
        """The copy of someone's data, with who they are: a file the browser keeps."""
        with self.connect() as nominative:
            one = register.request(nominative, asked.number)
            # Asked first: a copy is given to who may open the request, and each time is written.
            found = register.consult(nominative, self.keys(), asked.session.member, asked.number)
            answer = self.answers.read(asked.number)
            people = {person.pseudonym: person for person in found}
            # Someone who left since is in the copy for one minute more: it is being made again.
            ready = answer is not None and all(one.pseudonym in people for one in answer.people)
            if ready:
                register.handed_over(nominative, asked.session.member, asked.number)
        if answer is None or not ready:
            return self._told(
                "no-copy", status=409, session=asked.session, again=f"/demandes/{asked.number}"
            )
        page = _pages().get_template("copy.html")
        style, style_digest = _copy_style()
        text = page.generate(
            style=style,
            style_digest=style_digest,
            request=one,
            made_at=answer.made_at,
            parts=parts(answer, people),
            unknown=(one.people or 0) - len(answer.people),
            notice=texts().copy_notice,
        )
        name = f"copie-demande-{one.number}.html"
        return StreamingResponse(
            text,
            media_type="text/html",
            headers={"content-disposition": f'attachment; filename="{name}"'},
        )


def _ours(form: Mapping[str, str], session: Session) -> bool:
    """Whether a form is one this session was given, and not another site's."""
    return secrets.compare_digest(form.get("jeton", "").encode(), session.token.encode())


def _failed(error: psycopg.Error) -> str:
    # The message may quote a row: the code alone is told.
    return error.sqlstate or type(error).__name__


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
