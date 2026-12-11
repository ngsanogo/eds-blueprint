"""People of the establishment's directory signing in, tried from a workstation (ADR 17).

The site's team makes made-up people in its directory, on the machine the
inventory says keeps it (`keeps_the_directory`), and removes them
(`directory.yml`). Before the site is observed, they sign in at the identity
provider from this workstation as a person does in a browser: with the
password the directory holds, then with an authenticator they add the first
time. One is outside what the directory's filter lets in; one mistypes their
password until the provider closes the account; one is removed from the
directory once signed in, and tries again. The directory's log then says how
many times it was asked to check each one's password.

The workstation reaches the provider and the authority where people do; in
the lab, through the ports the lab publishes (`--via`).
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import time
import urllib.parse
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519

from eds.administration.administrators import CLIENT
from eds.identity import policy
from eds.identity.directory import DirectoryError, declared_directory
from eds.identity.realm import REALM
from eds.identity.report import DIRECTORY_ATTEMPTS
from eds.network.matrix import FlowMatrix, Zone
from eds.network.topology import Topology
from tests.deployment.observe import (
    ASKED,
    BETWEEN_FAILURES_SECONDS,
    FIELD,
    FORM,
    Answer,
    Caller,
    code_at,
    made_up_password,
    trusting,
)

DEPLOY = Path(__file__).parents[2] / "deploy"
PLAYBOOK = Path(__file__).with_name("directory.yml")
KEEPER = "keeps_the_directory"
# The one door of the provider today is the administrators' client: anyone
# the realm knows may sign in there; only the authority's own rule then
# decides who gets a certificate.
BACK = "http://127.0.0.1:47213/"
PAGES = 8
SEED = re.compile(r'<input[^>]*\bname="totpSecret"[^>]*\bvalue="([^"]+)"')
CODE: dict[str, Any] = {
    "digits": policy.CODE_DIGITS,
    "seconds": policy.CODE_SECONDS,
    "digest": policy.CODE_DIGEST,
}
# What the site's directory would take of a person: the provider's own shape.
SHAPE: dict[str, Any] = {"length": 16, "kinds": ["upper", "lower", "digit"]}
# Failures tried beyond those that close an account: they must not reach the directory.
BEYOND = 2
ANSIBLE_SECONDS = 180

type Route = tuple[str, int]

# Each try, under the name the dossier's report gives it a label by.
FIRST, ENROLLED, ALONE, WITH_CODE, OUTSIDE, CLOSED, REMOVED = DIRECTORY_ATTEMPTS


@dataclass(frozen=True)
class MadeUp:
    """A made-up person of the directory; `marked` when its filter lets them in."""

    name: str
    password: str
    marked: bool


@dataclass(frozen=True)
class Tried:
    """What the provider asked for next, and whether it opened a session."""

    asked: str
    opened: bool


@dataclass(frozen=True)
class DirectoryTrial:
    """What people of the directory met at the provider, and what reached the directory."""

    tries: dict[str, Tried]
    # How many times the directory was asked to check each one's password, by who they are.
    checked: dict[str, int]
    # The wrong passwords tried in a row, then the right one.
    failures: int
    # What the authority answered a person of the directory who asked for an SSH certificate.
    certificate: int | None
    # Who each made-up person was, by the part they played.
    names: dict[str, str]

    def reported(self) -> dict[str, Any]:
        """What the dossier's report says of it."""
        return {
            "tries": {what: vars(tried) for what, tried in self.tries.items()},
            "checked": self.checked,
            "failures": self.failures,
            "certificate": self.certificate,
        }


class Browser:
    """One person at the provider's forms, in a browser of their own."""

    def __init__(self, provider: str, caller: Caller) -> None:
        self.provider = provider
        self.caller = caller
        self.endpoint = f"{provider}/realms/{REALM}/protocol/openid-connect"
        self.verifier = secrets.token_urlsafe(48)
        challenge = hashlib.sha256(self.verifier.encode()).digest()
        self.asking = f"{self.endpoint}/auth?" + urllib.parse.urlencode(
            {
                "client_id": CLIENT,
                "response_type": "code",
                "scope": "openid",
                "redirect_uri": BACK,
                "state": secrets.token_urlsafe(16),
                "nonce": secrets.token_urlsafe(16),
                "code_challenge": base64.urlsafe_b64encode(challenge).rstrip(b"=").decode(),
                "code_challenge_method": "S256",
            }
        )
        self.page = self.follow(caller.send("GET", self.asking))
        self.token: str | None = None

    def follow(self, page: Answer) -> Answer:
        for _ in range(PAGES):
            if not page.location.startswith(self.provider):
                break
            page = self.caller.send("GET", page.location)
        return page

    def fill(self, **fields: str) -> Browser:
        """Sends the form the provider shows, then goes where the provider leads."""
        form = FORM.search(self.page.body)
        if form is not None:
            self.page = self.follow(self.caller.send("POST", html.unescape(form[1]), form=fields))
        return self

    def seed(self) -> str | None:
        """The authenticator's seed the provider shows, when it asks to add one."""
        found = SEED.search(self.page.body)
        return html.unescape(found[1]) if found else None

    def tried(self, *, again: bool = False) -> Tried:
        """What the provider asks for now; with `again`, whether a next visit opens a session."""
        if self.page.location.startswith(BACK):
            self.token = self.token or self.exchange(self.page.location)
            return Tried("nothing", self.token is not None)
        fields = set(FIELD.findall(self.page.body))
        asked = next((what for field, what in ASKED.items() if field in fields), "something else")
        opened = False
        if again:
            visit = self.follow(self.caller.send("GET", self.asking))
            if visit.location.startswith(BACK):
                self.token = self.exchange(visit.location)
                opened = self.token is not None
        return Tried(asked, opened)

    def exchange(self, location: str) -> str | None:
        granted = urllib.parse.parse_qs(urllib.parse.urlsplit(location).query).get("code")
        if not granted:
            return None
        answer = self.caller.send(
            "POST",
            f"{self.endpoint}/token",
            form={
                "grant_type": "authorization_code",
                "client_id": CLIENT,
                "code": granted[0],
                "redirect_uri": BACK,
                "code_verifier": self.verifier,
            },
        ).json()
        return (
            str(answer["id_token"]) if isinstance(answer, dict) and "id_token" in answer else None
        )


@contextmanager
def rerouted(routes: dict[Route, Route]) -> Iterator[None]:
    """Connections to these addresses go to others, under the names the certificates hold."""
    connect = socket.create_connection

    def elsewhere(address: Route, *args: Any, **kwargs: Any) -> socket.socket:
        return connect(routes.get(address, address), *args, **kwargs)

    socket.create_connection = elsewhere  # type: ignore[assignment]
    try:
        yield
    finally:
        socket.create_connection = connect


def routes_of(given: list[str]) -> dict[Route, Route]:
    """`host:port=address:port`, as `--via` gives them."""
    routes = {}
    for route in given:
        named, _, published = route.partition("=")
        host, _, port = named.rpartition(":")
        address, _, published_port = published.rpartition(":")
        if not (host and port.isdigit() and address and published_port.isdigit()):
            pytest.fail(f"`--via {route}`: expected host:port=address:port", pytrace=False)
        routes[(host, int(port))] = (address, int(published_port))
    return routes


class Keeper:
    """The machine that keeps the site's directory, as its team uses it."""

    def __init__(self, inventory: Path, name: str, entries: str, scratch: Path) -> None:
        self.inventory = inventory
        self.name = name
        self.entries = entries
        self.scratch = scratch

    def run(self, action: str, people: list[MadeUp], **more: Any) -> None:
        variables = self.scratch / f"{action}.json"
        # The made-up passwords stay in files only this account reads.
        with os.fdopen(
            os.open(variables, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w"
        ) as out:
            given = [vars(person) for person in people]
            json.dump({"action": action, "entries": self.entries, "people": given, **more}, out)
        try:
            done = subprocess.run(  # noqa: S603 - a fixed tool, arguments passed as a list
                [
                    str(Path(sys.executable).with_name("ansible-playbook")),
                    "--inventory",
                    str(self.inventory.resolve()),
                    "--limit",
                    self.name,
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
        except subprocess.TimeoutExpired:
            pytest.fail(f"{self.name} did not {action} in {ANSIBLE_SECONDS} s", pytrace=False)
        finally:
            variables.unlink(missing_ok=True)
        if done.returncode != 0:
            pytest.fail(
                f"{self.name} could not {action} the trial's people:\n{done.stdout}", pytrace=False
            )


def keeper_of(listed: dict[str, Any], topology: Topology) -> tuple[str, str]:
    """The machine that keeps the site's directory, and where people's entries are."""
    hostvars: dict[str, dict[str, Any]] = listed.get("_meta", {}).get("hostvars", {})
    keepers = sorted(name for name, held in hostvars.items() if held.get(KEEPER))
    if len(keepers) != 1:
        pytest.fail(
            f"the inventory names {len(keepers)} machines that keep the site's directory "
            f"(`{KEEPER}`), not one: the proofs make made-up people there",
            pytrace=False,
        )
    try:
        directory = declared_directory(listed, topology)
    except DirectoryError as error:
        pytest.fail("\n".join(error.problems), pytrace=False)
    return keepers[0], directory.people


def port_of(matrix: FlowMatrix, flow: str) -> int:
    port = next((held.port for held in matrix.flows if held.id == flow), None)
    if port is None:
        pytest.fail(f"the matrix has no flow `{flow}` with a port", pytrace=False)
    return port


def https(host: str, port: int) -> str:
    """A service's address as it writes it in the links it gives: no port when it is 443."""
    return f"https://{host}" if port == 443 else f"https://{host}:{port}"


def try_directory(
    inventory: Path,
    listed: dict[str, Any],
    topology: Topology,
    matrix: FlowMatrix,
    scratch: Path,
    root: Path,
    via: list[str],
) -> DirectoryTrial:
    """Every try, in the order people would make them; the site is then observed."""
    name, entries = keeper_of(listed, topology)
    keeper = Keeper(inventory, name, entries, scratch)
    services = topology.in_zone(Zone.SERVICES)[0].name
    provider = https(services, port_of(matrix, "identity"))
    authority = https(services, port_of(matrix, "administrator-certificates"))
    context = trusting(str(root))

    run = f"proof-{secrets.token_hex(6)}"
    people = {
        role: MadeUp(f"{run}-{role}", made_up_password(SHAPE), marked)
        for role, marked in (("directory", True), ("mistaken", True), ("outside", False))
    }
    signs_in, mistaken, outside = people["directory"], people["mistaken"], people["outside"]
    failures = policy.FAILURES_BEFORE_CLOSING + BEYOND
    since = int(time.time()) - 1
    tries: dict[str, Tried] = {}
    certificate = None
    keeper.run("add", list(people.values()))
    try:
        with rerouted(routes_of(via)):

            def browser() -> Browser:
                return Browser(provider, Caller(context))

            first = browser().fill(username=signs_in.name, password=signs_in.password)
            tries[FIRST] = first.tried()
            seed = first.seed()
            if seed is not None:
                now = time.time()
                first.fill(totpSecret=seed, totp=code_at(seed, CODE, now), userLabel="proof")
                tries[ENROLLED] = first.tried()
                later = browser().fill(username=signs_in.name, password=signs_in.password)
                tries[ALONE] = later.tried()
                # A code is taken once: the next period's, which the provider takes a period early.
                later.fill(otp=code_at(seed, CODE, now + CODE["seconds"]))
                tries[WITH_CODE] = later.tried()
                if later.token is not None:
                    certificate = ask_for_certificate(
                        Caller(context), authority, later.token, signs_in.name
                    )

            tries[OUTSIDE] = (
                browser().fill(username=outside.name, password=outside.password).tried(again=True)
            )

            for _ in range(failures):
                browser().fill(username=mistaken.name, password=made_up_password(SHAPE))
                time.sleep(BETWEEN_FAILURES_SECONDS)
            tries[CLOSED] = (
                browser().fill(username=mistaken.name, password=mistaken.password).tried(again=True)
            )

            keeper.run("remove", [signs_in])
            tries[REMOVED] = (
                browser().fill(username=signs_in.name, password=signs_in.password).tried(again=True)
            )
    finally:
        keeper.run("remove", list(people.values()))
    log = scratch / "directory.log"
    keeper.run("log", [], since=since, out=str(log))
    logged = log.read_text(encoding="utf-8").lower()
    checked = {
        role: logged.count(f'bind dn="uid={person.name},'.lower())
        for role, person in people.items()
    }
    return DirectoryTrial(
        tries=tries,
        checked=checked,
        failures=failures,
        certificate=certificate,
        names={role: person.name for role, person in people.items()},
    )


def ask_for_certificate(caller: Caller, authority: str, token: str, name: str) -> int:
    """What the authority answers a signed-in person asking it to sign an SSH key."""
    key = ed25519.Ed25519PrivateKey.generate().public_key()
    shown = key.public_bytes(serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH)
    return caller.send(
        "POST",
        f"{authority}/1.0/ssh/sign",
        body={
            "publicKey": shown.split()[1].decode(),
            "ott": token,
            "certType": "user",
            "principals": [name],
        },
    ).status
