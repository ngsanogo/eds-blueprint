"""The restricted team's door tried for real, from a workstation (ADR 30).

Three made-up people are made at the identity provider (`reidentify.yml`):
two hold the team's profile, the third another one. They sign in at the door from this
workstation as people do in a browser, each with a password and a code. One
of the team records requests, the other decides, and the first opens what was
accepted. Then the nominative zone's database is asked, as the door's own
account, for what the door never asks. The people are removed at the end; the
register keeps their requests, as it keeps everyone's.

Where the inventory names a machine that deposits made-up patients, one of
those is looked up and gets a copy of their data, and another, whom nobody
will need again, leaves. Elsewhere the request names a pseudonym drawn here,
which nobody has: no real person is looked up, copied or erased by the proofs.
Where it names the machine that gets the officer's mail, one request is a medical
emergency. Elsewhere none is: a real officer would be told of it.
"""

from __future__ import annotations

import html
import json
import os
import re
import secrets
import subprocess
import sys
import time
import urllib.parse
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from http import HTTPStatus
from pathlib import Path
from typing import Any

import pytest

from eds.database import DATABASES
from eds.identity.realm import REALM
from eds.intake.criteria import Comparison, Event
from eds.network.matrix import FlowMatrix, Zone
from eds.network.topology import Topology
from eds.nominative.correspondence import PSEUDONYM_BYTES
from eds.nominative.requests import Claim, Purpose
from eds.reidentification.address import OPENS
from tests.deployment.depositing import WEIGHT, DepositTrial
from tests.deployment.directory import CODE, SHAPE, https, port_of, rerouted, routes_of
from tests.deployment.observe import ASKED, FIELD, FORM, Answer, Caller, code_at, trusting

DEPLOY = Path(__file__).parents[2] / "deploy"
PLAYBOOK = Path(__file__).with_name("reidentify.yml")
# Where the officer's mail arrives, on a machine that plays the hospital's side.
OFFICERS_MAIL = "receives_the_officers_mail"
# The name a site gives the door, when it is not its host's.
NAME = "reidentification_name"
# What the one who is not of the team holds: a profile, and not the right one.
ANOTHER = "project-member"
# One of the made-up patients a deposit leaves in the warehouse (`depositing.py`).
PATIENT = "IPP0000002"
PAGES = 8
ANSIBLE_SECONDS = 180
TOKEN = re.compile(r'name="jeton" value="([^"]+)"')
NUMBERING = re.compile(r"<option(?: selected)?>([^<]+)</option>")
ROW = re.compile(r"<tr><td>([^<]+)</td>.*?<code>([0-9a-f]+)</code></td></tr>")
# In the copy someone is handed: whom it is about, and each row, which ends with its source.
ABOUT = re.compile(r"<h2>Patient ([^<]+)</h2>")
COPIED = re.compile(r"<td>([a-z0-9-]+)</td></tr>")
# What the door says once the warehouse has answered, and how long that may
# take: what does it looks every minute.
READY, DONE, ACCEPTS = "/copie", "<dt>Exécutée</dt>", 'value="accepter"'
TOLD = "<dt>Délégué à la protection des données</dt><dd>message remis au relais de messagerie le "
ANSWER_SECONDS = 150
# How many people a request is about, then each one's number under the names of the columns.
PEOPLE = re.compile(r"<h2>([0-9]+) personnes?</h2>")
LABEL = re.compile(r"<th[^>]*>([^<]+)</th>")
NUMBER = re.compile(r"<tr><td>([^<]+)</td>")
REQUEST = re.compile(r"/demandes/([0-9]+)$")
# How often a door whose provider does not answer is knocked at again, and after how long.
AGAIN, AGAIN_SECONDS = 2, 5


@dataclass(frozen=True)
class MadeUp:
    """A made-up person of the provider, and the profiles they hold."""

    name: str
    password: str
    seed: str


@dataclass(frozen=True)
class RightsTrial:
    """What became of who asked for their data, then to be used no more, and of who left."""

    # What the door answered, by what was tried of it.
    statuses: dict[str, int]
    # Whom the copy is about, and how many rows each source gave it.
    about: list[str]
    copied: dict[str, int]
    # Whether the door said that who asked to leave has left, and that who
    # asked to be used no more is not.
    left: bool
    restricted: bool
    # How many people a new request then finds under their number.
    found_again: int
    # What to find in the trace store: who had it done, for which request, and what.
    exercised: list[dict[str, Any]]


@dataclass(frozen=True)
class StudyTrial:
    """Whom a study described by medical criteria was given to write to."""

    # What the door answered, by what was tried of it.
    statuses: dict[str, int]
    # Whether whoever described them could read how many they are before anyone accepted.
    told: bool
    # How many people the second person accepted, and what is said of each once opened.
    people: int
    labels: list[str]
    # Their numbers, and those of whom the deposit says they meet the criteria.
    found: list[str]
    described: list[str]


@dataclass(frozen=True)
class EmergencyTrial:
    """A medical emergency, which the hospital's officer is told of."""

    request: int
    reference: str
    asks: str
    decides: str
    # What the door answered, by what was tried of it.
    statuses: dict[str, int]
    # How many people the door then showed, and how many it had to.
    found: int
    known: int
    # Whether the door came to say that the relay took the message to the officer.
    told: bool
    # What the message must not hold: whom the request names.
    kept_back: list[str]


@dataclass(frozen=True)
class ReidentificationTrial:
    """What the door let each person do, and what its database refused its own account."""

    # What each was asked for and where they ended, by what they tried.
    entries: dict[str, dict[str, Any]]
    # What the door answered, by what was tried of it.
    statuses: dict[str, int]
    # How many people the accepted request gave, and whether they were who it named.
    opened: int
    as_asked: bool
    # Whether a patient the proofs know was looked up.
    known: bool
    # How the database answered the door's account.
    direct: dict[str, str | int]
    # The consultations to find in the trace store: who, under which request, for what.
    consulted: list[dict[str, Any]]
    # Who was turned away, to find there too.
    turned_away: str
    # What the warehouse did for two patients the proofs deposited, where they do it.
    rights: RightsTrial | None
    # Whom a study then finds there.
    study: StudyTrial | None
    # What the officer was told of, where the inventory says their mail arrives in made-up hands.
    emergency: EmergencyTrial | None
    # What could not be removed at the end.
    left: list[str]


class Visitor:
    """One person at the door, in a browser of their own."""

    def __init__(self, door: str, provider: str, caller: Caller) -> None:
        self.door = door
        self.provider = provider
        self.caller = caller
        self.at = f"{door}/"
        self.page = Answer(0, "", "")

    def send(self, method: str, where: str, form: dict[str, str] | None = None) -> Answer:
        """One answer, which leads nowhere by itself."""
        self.at = urllib.parse.urljoin(self.at, where)
        self.page = self.caller.send(method, self.at, form=form)
        return self.page

    def visit(self, where: str = "/") -> Answer:
        self.at = f"{self.door}/"
        self.send("GET", where)
        return self.follow()

    def follow(self) -> Answer:
        """Goes where the answer leads, as long as it is the door or the provider."""
        for _ in range(PAGES):
            where = urllib.parse.urljoin(self.at, self.page.location)
            if not self.page.location or not where.startswith((f"{self.door}/", self.provider)):
                break
            self.send("GET", where)
        return self.page

    def fill(self, **fields: str) -> Answer:
        """Sends the form the provider shows."""
        form = FORM.search(self.page.body)
        if form is not None:
            self.send("POST", html.unescape(form[1]), fields)
        return self.follow()

    def submit(self, where: str, **fields: str) -> Answer:
        """Sends a form of the door, with what its last page was given."""
        token = TOKEN.search(self.page.body)
        given = {"jeton": token[1]} if token else {}
        self.at = f"{self.door}/"
        return self.send("POST", where, given | fields)

    def where(self) -> str:
        """Whose page this is, and what it asks for."""
        if not self.at.startswith(self.provider):
            return "the door"
        fields = set(FIELD.findall(self.page.body))
        return next((what for field, what in ASKED.items() if field in fields), "something else")

    def sign_in(self, person: MadeUp) -> dict[str, Any]:
        """Both factors, one after the other, and where each leads."""
        self.visit()
        first = self.where()
        self.fill(username=person.name, password=person.password)
        second = self.where()
        self.fill(otp=code_at(person.seed, CODE, time.time()))
        # The provider may have been taking a renewed certificate. It knows
        # them now; a door that refuses them says something else.
        for _ in range(AGAIN):
            if self.page.status != HTTPStatus.SERVICE_UNAVAILABLE:
                break
            time.sleep(AGAIN_SECONDS)
            self.visit()
        return {"asked": [first, second], "ends": self.where(), "status": self.page.status}


class Team:
    """The made-up people, and the door's account, through Ansible."""

    def __init__(self, inventory: Path, scratch: Path) -> None:
        self.inventory = inventory
        self.scratch = scratch

    def run(self, action: str, asked: dict[str, Any]) -> Any:
        out = self.scratch / f"{action}-out.json"
        variables = self.scratch / f"{action}.json"
        variables.write_text(
            json.dumps(
                {
                    "action": action,
                    "asked": {"identity": {"realm": REALM}} | asked,
                    "out": str(out),
                }
            ),
            encoding="utf-8",
        )
        # The answer holds made-up passwords: this account alone reads it.
        os.close(os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600))
        try:
            done = subprocess.run(  # noqa: S603 - a fixed tool, arguments passed as a list
                [
                    str(Path(sys.executable).with_name("ansible-playbook")),
                    "--inventory",
                    str(self.inventory.resolve()),
                    "--extra-vars",
                    f"@{variables}",
                    str(PLAYBOOK),
                ],
                cwd=DEPLOY,
                capture_output=True,
                text=True,
                check=False,
                timeout=ANSIBLE_SECONDS,
            )
            if done.returncode != 0:
                pytest.fail(f"the door's trial could not {action}:\n{done.stdout}", pytrace=False)
            return json.loads(out.read_text(encoding="utf-8"))
        except subprocess.TimeoutExpired:
            pytest.fail(f"the door's trial did not {action} in {ANSIBLE_SECONDS} s", pytrace=False)
        finally:
            out.unlink(missing_ok=True)


def number_of(answer: Answer) -> int:
    """The number the door gave the request it just recorded."""
    found = REQUEST.search(answer.location)
    if found is None:
        pytest.fail(f"the door recorded no request: it answered {answer.status}", pytrace=False)
    return int(found[1])


def try_reidentification(
    inventory: Path,
    listed: dict[str, Any],
    topology: Topology,
    matrix: FlowMatrix,
    scratch: Path,
    root: Path,
    via: list[str],
    *,
    deposit: DepositTrial | None,
) -> ReidentificationTrial:
    """Every try, in the order the team works; the site is then observed.

    Where the proofs deposited patients, `deposit` says who they are.
    """
    intake, services = (topology.in_zone(zone)[0].name for zone in (Zone.INTAKE, Zone.SERVICES))
    hosts = listed.get("_meta", {}).get("hostvars", {})
    held = hosts.get(intake, {})
    alerts = any(OFFICERS_MAIL in one for one in hosts.values())
    door = https(held.get(NAME, intake), port_of(matrix, "reidentification"))
    provider = https(services, port_of(matrix, "identity"))
    context = trusting(str(root))
    run = f"proof-{secrets.token_hex(6)}"
    asks, decides, outside = (f"{run}-{part}" for part in ("asks", "decides", "outside"))
    team = Team(inventory, scratch)
    try:
        made = team.run(
            "make",
            {
                "shape": SHAPE,
                "code": CODE,
                "people": {asks: [OPENS.profile], decides: [OPENS.profile], outside: [ANOTHER]},
            },
        )
        if made["problem"]:
            pytest.fail(f"the door's trial has nobody: {made['problem']}", pytrace=False)
        people = {one["name"]: MadeUp(**one) for one in made["made"]}
        with rerouted(routes_of(via)):
            visitors = {
                name: Visitor(door, provider, Caller(context)) for name in (asks, decides, outside)
            }
            trial = _work(visitors, people, (asks, decides, outside), deposit, alerts=alerts)
        direct = team.run(
            "ask",
            {
                "asks": asks,
                "decides": decides,
                "accepted": trial["kept"],
                "refused": trial["refused"],
                "account": DATABASES["nominative"].asked_by,
            },
        )
    finally:
        left = team.run("remove", {})["left"]
    return ReidentificationTrial(
        entries=trial["entries"],
        statuses=trial["statuses"],
        opened=trial["opened"],
        as_asked=trial["as_asked"],
        known=deposit is not None,
        direct=direct,
        consulted=[
            {"member": asks, "request": trial[request], "purpose": purpose}
            for request, purpose in (("number", trial["purpose"]), ("kept", Purpose.HEALTH_RISK))
        ],
        turned_away=outside,
        rights=trial["rights"],
        study=trial["study"],
        emergency=trial["emergency"],
        left=left,
    )


def _work(
    visitors: dict[str, Visitor],
    people: dict[str, MadeUp],
    parts: tuple[str, str, str],
    deposit: DepositTrial | None,
    *,
    alerts: bool,
) -> dict[str, Any]:
    deposited = deposit is not None
    asks, decides, outside = parts
    first, second, third = (visitors[name] for name in parts)
    statuses: dict[str, int] = {}
    stranger = Visitor(first.door, first.provider, Caller(first.caller.context))
    entries: dict[str, dict[str, Any]] = {}
    for what, where in (("the list", "/"), ("a request", "/demandes/1")):
        stranger.visit(where)
        entries[f"nobody, at {what}"] = {"ends": stranger.where()}

    def tried(who: str, visitor: Visitor) -> None:
        for what, where, form in (
            ("records", "/demandes", {"motif": Purpose.HEALTH_RISK}),
            ("decides", "/demandes/1/decision", {"decision": "accepter"}),
            ("opens", "/demandes/1/ouverture", {}),
        ):
            statuses[f"{who} {what}"] = visitor.submit(where, **form).status

    tried("nobody", stranger)
    entries["outside the team"] = third.sign_in(people[outside])
    again = third.visit()
    entries["outside the team, again"] = {"ends": third.where(), "status": again.status}
    tried("outside the team", third)
    entries["who asks"] = first.sign_in(people[asks])
    entries["who decides"] = second.sign_in(people[decides])

    drawn = secrets.token_hex(PSEUDONYM_BYTES)

    def record(
        purpose: Purpose, whom: str, claim: Claim = Claim.ACCESS, reference: str = ""
    ) -> int:
        page = first.visit(f"/demandes/nouvelle?motif={purpose}")
        numberings = [html.unescape(one) for one in NUMBERING.findall(page.body)]
        received = datetime.now(UTC).date().isoformat()
        given = (
            {"numerotation": numberings[0], "objet": claim, "recue": received} if numberings else {}
        )
        given["reference"] = reference or f"PREUVE-{secrets.token_hex(4)}"
        return number_of(first.submit("/demandes", motif=purpose, personnes=whom, **given))

    def decide(request: int, said: str) -> int:
        second.visit(f"/demandes/{request}")
        return second.submit(f"/demandes/{request}/decision", decision=said).status

    def opened(visitor: Visitor, request: int) -> Answer:
        visitor.visit(f"/demandes/{request}")
        return visitor.submit(f"/demandes/{request}/ouverture")

    purpose = Purpose.EXERCISE_OF_RIGHTS if deposited else Purpose.HEALTH_RISK
    number = record(purpose, PATIENT if deposited else drawn)
    statuses["opened before a decision"] = opened(first, number).status
    first.visit(f"/demandes/{number}")
    statuses["accepted by who asked"] = first.submit(
        f"/demandes/{number}/decision", decision="accepter"
    ).status
    statuses["accepted by another"] = decide(number, "accepter")
    statuses["opened by who accepted"] = opened(second, number).status
    page = opened(first, number)
    statuses["opened by who asked"] = page.status
    rows = ROW.findall(page.body)

    # One more, accepted and left unopened by the door; one that was refused.
    kept = record(Purpose.HEALTH_RISK, rows[0][1] if rows else drawn)
    decide(kept, "accepter")
    refused = record(Purpose.HEALTH_RISK, drawn)
    decide(refused, "refuser")
    statuses["opened after a refusal"] = opened(first, refused).status
    # Nobody's rights are behind that one: the warehouse is asked nothing of it.
    first.visit(f"/demandes/{kept}")
    statuses["carried out without a claim"] = first.submit(f"/demandes/{kept}/execution").status

    emergency = None
    if alerts:
        whom, reference = rows[0][1] if rows else drawn, f"PREUVE-{secrets.token_hex(4)}"
        urgent = record(Purpose.MEDICAL_EMERGENCY, whom, reference=reference)
        accepted = decide(urgent, "accepter")
        # At once: whoever waits for an identity does not wait for the mail.
        page = opened(first, urgent)
        emergency = EmergencyTrial(
            request=urgent,
            reference=reference,
            asks=asks,
            decides=decides,
            statuses={"accepted": accepted, "opened": page.status},
            found=len(ROW.findall(page.body)),
            known=1 if rows else 0,
            told=_shows(first, urgent, TOLD, time.monotonic() + ANSWER_SECONDS),
            kept_back=[whom, PATIENT],
        )

    rights = study = None
    if deposit is not None:
        leaving = deposit.leaving
        restricts = record(Purpose.EXERCISE_OF_RIGHTS, PATIENT, Claim.RESTRICTION)
        decide(restricts, "accepter")
        leaves = record(Purpose.EXERCISE_OF_RIGHTS, leaving, Claim.ERASURE)
        rights = _exercise(first, second, (number, restricts, leaves), asks)
        sought = record(Purpose.EXERCISE_OF_RIGHTS, leaving)
        decide(sought, "accepter")
        rights = replace(rights, found_again=len(ROW.findall(opened(first, sought).body)))
        study = _study(first, second, deposit)

    for visitor in (first, second):
        visitor.visit()
        visitor.submit("/sortie")
        visitor.follow()
    entries["who asked, once gone"] = {"ends": (first.visit(), first.where())[1]}
    return {
        "entries": entries,
        "statuses": statuses,
        "number": number,
        "purpose": purpose,
        "opened": len(rows),
        "as_asked": [who for who, _ in rows] == ([PATIENT] if deposited else []),
        "kept": kept,
        "refused": refused,
        "rights": rights,
        "study": study,
        "emergency": emergency,
    }


def _exercise(
    first: Visitor, second: Visitor, requests: tuple[int, int, int], member: str
) -> RightsTrial:
    """Has a copy made under the first request, its use restricted, and someone else leave."""
    reads, restricts, leaves = requests
    statuses: dict[str, int] = {}

    def tried(what: str, visitor: Visitor, request: int, act: str, **form: str) -> Answer:
        visitor.visit(f"/demandes/{request}")
        page = visitor.submit(f"/demandes/{request}/{act}", **form)
        statuses[what] = page.status
        return page

    tried("leaves before a decision", first, leaves, "execution", definitif="oui")
    second.visit(f"/demandes/{leaves}")
    second.submit(f"/demandes/{leaves}/decision", decision="accepter")
    tried("leaves by who accepted", second, leaves, "execution", definitif="oui")
    tried("leaves before being looked up", first, leaves, "execution", definitif="oui")
    tried("is looked up, and leaves after", first, leaves, "ouverture")
    tried("is looked up, and restricted after", first, restricts, "ouverture")
    tried("a copy before it is asked for", first, reads, "copie")
    tried("a copy is asked for", first, reads, "execution")
    tried("is used no more", first, restricts, "execution")
    tried("leaves", first, leaves, "execution", definitif="oui")
    tried("leaves twice", first, leaves, "execution", definitif="oui")
    until = time.monotonic() + ANSWER_SECONDS
    _shows(first, reads, READY, until)
    left = _shows(first, leaves, DONE, until)
    restricted = _shows(first, restricts, DONE, until)
    tried("a copy by who accepted", second, reads, "copie")
    copy = tried("a copy", first, reads, "copie").body
    sources = COPIED.findall(copy)
    return RightsTrial(
        statuses=statuses,
        about=ABOUT.findall(copy),
        copied={source: sources.count(source) for source in sorted(set(sources))},
        left=left,
        restricted=restricted,
        found_again=-1,
        exercised=[
            {"member": member, "request": request, "claim": claim}
            for request, claim in (
                (reads, Claim.ACCESS),
                (restricts, Claim.RESTRICTION),
                (leaves, Claim.ERASURE),
            )
        ],
    )


def _study(first: Visitor, second: Visitor, deposit: DepositTrial) -> StudyTrial:
    """Looks for whoever weighs as much as the patient whose data are used no more, and opens it."""
    least = deposit.weights[PATIENT]
    statuses: dict[str, int] = {}
    first.visit(f"/demandes/nouvelle?motif={Purpose.STUDY_RECONTACT}")
    request = number_of(
        first.submit(
            "/demandes",
            **{
                "par": "criteres",
                "motif": Purpose.STUDY_RECONTACT,
                "reference": f"PREUVE-{secrets.token_hex(4)}",
                "0-nature": Event.RESULT,
                "0-sens": "avec",
                "0-codes": WEIGHT,
                "0-compare": Comparison.AT_LEAST,
                "0-valeur": str(least),
            },
        )
    )
    until = time.monotonic() + ANSWER_SECONDS
    _shows(second, request, ACCEPTS, until)
    people = PEOPLE.search(second.page.body)
    told = PEOPLE.search(first.visit(f"/demandes/{request}").body) is not None
    for what, visitor, act, form in (
        ("accepted once they are found", second, "decision", {"decision": "accepter"}),
        ("the list, by who accepted", second, "liste", {}),
        ("the list", first, "liste", {}),
        ("opened", first, "ouverture", {}),
    ):
        visitor.visit(f"/demandes/{request}")
        statuses[what] = visitor.submit(f"/demandes/{request}/{act}", **form).status
    return StudyTrial(
        statuses=statuses,
        told=told,
        people=int(people[1]) if people else 0,
        labels=[html.unescape(one) for one in LABEL.findall(first.page.body)],
        found=NUMBER.findall(first.page.body),
        described=sorted(
            who
            for who, weight in deposit.weights.items()
            if weight >= least and who not in (PATIENT, deposit.leaving)
        ),
    )


def _shows(visitor: Visitor, request: int, what: str, until: float) -> bool:
    """Whether the page of a request comes to say something, in time."""
    while what not in visitor.visit(f"/demandes/{request}").body:
        if time.monotonic() > until:
            return False
        time.sleep(5)
    return True
