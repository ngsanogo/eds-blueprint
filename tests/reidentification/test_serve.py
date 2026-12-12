"""The door as a host runs it: its settings, its TLS, and a certificate renewed beside it."""

from __future__ import annotations

import asyncio
import contextlib
import json
import socket
import ssl
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest

from eds import host
from eds.intake.settings import SettingsError
from eds.nominative.keys import Keys
from eds.pki.policy import GROUPS, OUTSIDE_TLS12, suite_conforms
from eds.reidentification import serve
from eds.reidentification.settings import Settings, read_settings
from tests.reidentification.certificates import Root
from tests.reidentification.conftest import Provides

NAME = "reidentification.example.org"


def free_port() -> int:
    with socket.socket() as held:
        held.bind(("127.0.0.1", 0))
        return int(held.getsockname()[1])


@pytest.fixture
def root(tmp_path: Path) -> Root:
    return Root(tmp_path)


@pytest.fixture
def settings(root: Root) -> Settings:
    certificate, key = root.sign(NAME, "127.0.0.1")
    return Settings.model_validate(
        {
            "address": "127.0.0.1",
            "port": free_port(),
            "url": f"https://{NAME}",
            "issuer": "https://identity.example.org/realms/platform",
            "certificate": certificate,
            "key": key,
            "root": root.path,
            "keys": root.folder / "keys.json",
            "nominative": {"host": "127.0.0.1", "port": 9},
            "numberings": ["hopital-exemple"],
        }
    )


@pytest.fixture
def served(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Iterator[Settings]:
    """The real server, in a thread of this process."""
    monkeypatch.setattr(serve, "CERTIFICATE_SECONDS", 0.05)
    loop = asyncio.new_event_loop()
    opened = serve.door(settings, Keys.draw, Provides())
    task = loop.create_task(serve._serve(settings, opened))

    def run() -> None:
        with contextlib.suppress(asyncio.CancelledError):
            loop.run_until_complete(task)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    _within(lambda: _shown(settings) is not None)
    yield settings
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


def _context(settings: Settings) -> ssl.SSLContext:
    context = ssl.create_default_context(cafile=str(settings.root))
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context


def _joined(settings: Settings, context: ssl.SSLContext) -> ssl.SSLSocket:
    raw = socket.create_connection((settings.address, settings.port), 5)
    return context.wrap_socket(raw, server_hostname=NAME)


def _shown(settings: Settings) -> bytes | None:
    with _joined(settings, _context(settings)) as held:
        return held.getpeercert(binary_form=True)


def _get(settings: Settings, path: str, host: str = NAME) -> str:
    with _joined(settings, _context(settings)) as held:
        held.sendall(f"GET {path} HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n".encode())
        said = b""
        while part := held.recv(65536):
            said += part
    return said.decode()


def test_it_answers_over_tls_and_says_nothing_of_itself(served: Settings) -> None:
    said = _get(served, "/")
    assert said.startswith("HTTP/1.1 303")
    assert "location: /entree" in said.lower()
    assert "uvicorn" not in said.lower()
    assert _get(served, "/etat/vivant").endswith("vivant\n")
    # Nothing listens for the database here: the service says so, and stands.
    assert _get(served, "/etat/pret").startswith("HTTP/1.1 503")
    assert _get(served, "/", host="elsewhere.example.org").startswith("HTTP/1.1 421")


def test_the_code_a_sign_in_brings_back_is_written_nowhere(
    served: Settings, capfd: pytest.CaptureFixture[str]
) -> None:
    assert _get(served, "/retour?state=x&code=made-up-code").startswith("HTTP/1.1 400")
    said = "".join(capfd.readouterr())
    assert "nobody signed in" in said
    assert "made-up-code" not in said


def test_its_tls_keeps_to_the_policy(served: Settings) -> None:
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
    assert serve.CURVE in GROUPS


def test_a_renewed_certificate_is_taken_up_without_a_stop(served: Settings, root: Root) -> None:
    before = _shown(served)
    # Half of it is there for a moment: the one before goes on.
    other, _ = root.sign("other.example.org")
    for half in ("not yet", other.read_text()):
        served.certificate.write_text(half)
        time.sleep(0.3)
        assert _shown(served) == before
    root.sign(NAME, "127.0.0.1")
    _within(lambda: _shown(served) != before)


def test_it_signs_in_to_the_database_as_the_team_with_its_own_certificate(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    made: list[dict[str, Any]] = []
    monkeypatch.setattr(psycopg, "connect", lambda **asked: made.append(asked))
    serve.connector(settings)()
    (asked,) = made
    assert asked["user"] == "eds_reidentification"
    assert asked["sslmode"] == "verify-full"
    assert asked["sslcert"] == str(settings.certificate)
    assert asked["connect_timeout"] > 0
    assert "statement_timeout" in asked["options"]


def test_it_does_not_open_without_its_keys_or_its_settings(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    written = tmp_path / "reidentification.json"
    monkeypatch.setattr(host, "REIDENTIFICATION", written)
    for held in (None, "{}", settings.model_dump_json()):
        if held is not None:
            written.write_text(held)
        assert host.main(["open-reidentification"]) != 0
    assert "Traceback" not in capsys.readouterr().err


@pytest.mark.parametrize(
    "changed",
    [
        {"url": "http://reidentification.example.org"},
        {"url": "https://reidentification.example.org/"},
        {"issuer": "http://identity.example.org/realms/platform"},
        {"url": "https://reidentification.example.org/*"},
        {"numberings": ["Not A Slug"]},
        {"more": 1},
    ],
)
def test_settings_that_would_weaken_it_are_refused(
    settings: Settings, tmp_path: Path, changed: dict[str, Any]
) -> None:
    written = tmp_path / "settings.json"
    written.write_text(json.dumps(json.loads(settings.model_dump_json()) | changed))
    with pytest.raises(SettingsError):
        read_settings(written)
