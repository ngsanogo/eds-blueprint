"""A door as a host runs it: its TLS, what it bears of a caller, a certificate renewed beside it."""

from __future__ import annotations

import asyncio
import contextlib
import socket
import ssl
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar

import pytest
from jinja2 import Environment
from starlette.responses import PlainTextResponse, Response
from starlette.routing import Route

from eds.door import connections, entrance, serving
from eds.door.entrance import Asked, Entrance, pages
from eds.door.serving import Place
from eds.door.signin import Question, Sessions
from eds.door.texts import Told
from eds.pki.policy import GROUPS, OUTSIDE_TLS12, suite_conforms
from tests.door.certificates import Root

NAME = "door.example.org"


class Absent:
    """A provider that lets nobody in."""

    def ask(self, question: Question) -> str:
        return f"https://identity.example.org/?state={question.state}"

    def answer(self, code: str, question: Question) -> tuple[str, str]:
        raise AssertionError("nobody asked")

    def leave(self, proof: str) -> str:
        return "https://identity.example.org/"


@dataclass
class Plain(Entrance):
    """A door with one page, which cannot work."""

    name: ClassVar[str] = "Porte"

    @property
    def templates(self) -> Environment:
        return pages("eds.door")

    @property
    def sentences(self) -> Mapping[str, Told]:
        return {}

    def routes(self) -> list[Route]:
        return [Route("/", self.inside(lambda _: PlainTextResponse("in")))]

    def act(self, act: Callable[[Asked], Response], asked: Asked) -> Response:
        return act(asked)

    def can_work(self) -> bool:
        return False


def free_port() -> int:
    with socket.socket() as held:
        held.bind(("127.0.0.1", 0))
        return int(held.getsockname()[1])


@pytest.fixture
def root(tmp_path: Path) -> Root:
    return Root(tmp_path)


@pytest.fixture
def place(root: Root) -> Place:
    certificate, key = root.sign(NAME, "127.0.0.1")
    return Place(
        address="127.0.0.1",
        port=free_port(),
        url=f"https://{NAME}",
        issuer="https://identity.example.org/realms/platform",
        certificate=certificate,
        key=key,
        root=root.path,
    )


@pytest.fixture
def door() -> Plain:
    def clock() -> datetime:
        return datetime.now(UTC)

    return Plain(Sessions(Absent(), clock), clock, "https://identity.example.org", NAME)


@pytest.fixture
def served(place: Place, door: Plain, monkeypatch: pytest.MonkeyPatch) -> Iterator[Place]:
    """The real server, in a thread of this process."""
    monkeypatch.setattr(serving, "CERTIFICATE_SECONDS", 0.05)
    monkeypatch.setattr(connections, "REQUEST_SECONDS", 1)
    monkeypatch.setattr(connections, "CONNECTIONS_EACH", 5)
    loop = connections.Loop()
    task = loop.create_task(serving.serve(place, door))

    def run() -> None:
        with contextlib.suppress(asyncio.CancelledError):
            loop.run_until_complete(task)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    _within(lambda: _shown(place) is not None)
    yield place
    loop.call_soon_threadsafe(task.cancel)
    thread.join(10)
    assert not thread.is_alive()
    loop.close()


def _within(holds: Callable[[], bool], seconds: float = 10) -> None:
    until = time.monotonic() + seconds
    while True:
        with contextlib.suppress(OSError):
            if holds():
                return
        assert time.monotonic() < until, "it never came"
        time.sleep(0.05)


def _context(place: Place) -> ssl.SSLContext:
    context = ssl.create_default_context(cafile=str(place.root))
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context


def _joined(place: Place, context: ssl.SSLContext) -> ssl.SSLSocket:
    raw = socket.create_connection((place.address, place.port), 5)
    return context.wrap_socket(raw, server_hostname=NAME)


def _shown(place: Place) -> bytes | None:
    with _joined(place, _context(place)) as held:
        return held.getpeercert(binary_form=True)


def _get(place: Place, path: str, host: str = NAME) -> str:
    with _joined(place, _context(place)) as held:
        held.sendall(f"GET {path} HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n".encode())
        said = b""
        while part := held.recv(65536):
            said += part
    return said.decode()


def test_it_answers_over_tls_and_says_nothing_of_itself(served: Place) -> None:
    said = _get(served, "/")
    assert said.startswith("HTTP/1.1 303")
    assert "location: /entree" in said.lower()
    assert "uvicorn" not in said.lower()
    assert _get(served, "/etat/vivant").endswith("vivant\n")
    # It cannot work: it says so, and stands.
    assert _get(served, "/etat/pret").startswith("HTTP/1.1 503")
    assert _get(served, "/", host="elsewhere.example.org").startswith("HTTP/1.1 421")


def test_the_code_a_sign_in_brings_back_is_written_nowhere(
    served: Place, capfd: pytest.CaptureFixture[str]
) -> None:
    assert _get(served, "/retour?state=x&code=made-up-code").startswith("HTTP/1.1 400")
    said = "".join(capfd.readouterr())
    assert "nobody signed in" in said
    assert "made-up-code" not in said


def _is_closed(held: socket.socket, seconds: float) -> bool:
    """Whether the other side gives this connection up in time, whatever it says before."""
    held.settimeout(seconds)
    try:
        while held.recv(65536):
            pass
    except TimeoutError:
        return False
    except OSError:
        pass
    return True


@pytest.mark.parametrize(
    "said",
    [
        b"",
        b"GET / HTTP/1.1\r\nHost: ",
        b"POST /demandes HTTP/1.1\r\nHost: x\r\nContent-Length: 9\r\n\r\nmo",
        b"GET / HTTP/1.1\r\nHost: x\r\n\r\nGET / HTTP/1.1\r\nHost: ",
    ],
    ids=["nothing", "half a request", "half a form", "half a second request"],
)
def test_who_comes_in_and_does_not_say_what_they_want_is_given_up(
    served: Place, said: bytes
) -> None:
    with _joined(served, _context(served)) as held:
        held.sendall(said)
        # Word by word is not sooner.
        for _ in range(3):
            time.sleep(0.2)
            if said:
                held.sendall(said[-1:])
        assert _is_closed(held, 3)


def test_who_does_not_finish_coming_in_is_given_up(served: Place) -> None:
    with socket.create_connection((served.address, served.port), 5) as held:
        assert _is_closed(held, 3)


def test_a_request_is_given_the_time_it_takes_to_answer(served: Place) -> None:
    """The deadline is the caller's: a second one, on the same connection, has its own."""
    with _joined(served, _context(served)) as held:
        for _ in range(3):
            held.sendall(f"GET /etat/vivant HTTP/1.1\r\nHost: {NAME}\r\n\r\n".encode())
            said = b""
            while not said.endswith(b"vivant\n"):
                part = held.recv(65536)
                assert part, said
                said += part
            time.sleep(0.6)


def test_a_door_runs_with_these_bounds(
    place: Place, door: Plain, monkeypatch: pytest.MonkeyPatch
) -> None:
    ran: list[type] = []

    async def serves(*_: object) -> None:
        ran.append(type(asyncio.get_running_loop()))

    monkeypatch.setattr(serving, "serve", serves)
    serving.run(place, door)
    assert ran == [connections.Loop]


def test_one_address_does_not_keep_the_others_out(served: Place) -> None:
    """It holds its share and no more: what is left is for whoever calls from elsewhere."""
    context = _context(served)
    held = [_joined(served, context) for _ in range(connections.CONNECTIONS_EACH)]
    try:
        with contextlib.suppress(OSError), _joined(served, context) as more:
            assert _is_closed(more, 0.5)
        assert not any(_is_closed(one, 0.01) for one in held[:2])
    finally:
        for one in held:
            one.close()
    _within(lambda: _get(served, "/etat/vivant").endswith("vivant\n"))


def test_five_addresses_at_least_share_the_door_and_seconds_bound_each() -> None:
    """What a door runs with: the tests above shorten it."""
    assert connections.CONNECTIONS_EACH * 5 <= connections.CONNECTIONS
    assert 0 < entrance.FORM_SECONDS < connections.REQUEST_SECONDS <= 15


def test_an_address_over_its_share_is_written_down_once(
    served: Place, capfd: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(connections.Patience, "_told", None)
    context = _context(served)
    held = [_joined(served, context) for _ in range(connections.CONNECTIONS_EACH)]
    try:
        for _ in range(3):
            with contextlib.suppress(OSError), _joined(served, context) as more:
                assert _is_closed(more, 0.5)
    finally:
        for one in held:
            one.close()
    said = "".join(capfd.readouterr())
    assert said.count("holds 5 connections, and is given no more") == 1
    assert "`127.0.0.1`" in said


@pytest.mark.parametrize(
    ("address", "whose"),
    [
        ("192.0.2.7", "192.0.2.7"),
        ("::ffff:192.0.2.7", "192.0.2.7"),
        ("2001:db8:0:1::7", "2001:db8:0:1::/64"),
        ("2001:db8:0:1:ffff::8", "2001:db8:0:1::/64"),
    ],
)
def test_one_machine_has_one_share_whatever_addresses_it_takes(address: str, whose: str) -> None:
    assert connections._whose(SimpleNamespace(client=(address, 50000))) == whose


def test_who_does_not_take_their_answers_is_given_up(served: Place) -> None:
    with _joined(served, _context(served)) as held:
        held.settimeout(0.5)
        asked = f"GET /style.css HTTP/1.1\r\nHost: {NAME}\r\n\r\n".encode()
        with contextlib.suppress(TimeoutError, OSError):
            for _ in range(20_000):
                held.sendall(asked)
        # Nothing was read: what is left after the deadline is what had been sent before it.
        time.sleep(2)
        assert _is_closed(held, 3)


def test_its_tls_keeps_to_the_policy(served: Place) -> None:
    for version, name in ((ssl.TLSVersion.TLSv1_2, "TLSv1.2"), (ssl.TLSVersion.TLSv1_3, "TLSv1.3")):
        context = _context(served)
        context.minimum_version = context.maximum_version = version
        with _joined(served, context) as held:
            cipher = held.cipher()
            assert cipher
            assert suite_conforms(name, cipher[0])
    outside = _context(served)
    outside.maximum_version = ssl.TLSVersion.TLSv1_2
    outside.set_ciphers(OUTSIDE_TLS12)
    with pytest.raises(ssl.SSLError):
        _joined(served, outside)
    assert serving.CURVE in GROUPS


def test_a_renewed_certificate_is_taken_up_without_a_stop(served: Place, root: Root) -> None:
    before = _shown(served)
    # Half of it is there for a moment: the one before goes on.
    other, _ = root.sign("other.example.org")
    for half in ("not yet", other.read_text()):
        served.certificate.write_text(half)
        time.sleep(0.3)
        assert _shown(served) == before
    root.sign(NAME, "127.0.0.1")
    _within(lambda: _shown(served) != before)
