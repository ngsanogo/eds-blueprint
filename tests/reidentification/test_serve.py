"""The team's door as a host runs it: its settings, and how it reaches its database."""

from __future__ import annotations

import json
import socket
from pathlib import Path
from typing import Any

import psycopg
import pytest

from eds import host
from eds.intake.settings import SettingsError
from eds.nominative.keys import Keys
from eds.reidentification import serve
from eds.reidentification.app import Door
from eds.reidentification.settings import Settings, read_settings
from tests.door.certificates import Root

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
            "answers": root.folder / "answers",
            "copy_within_days": 8,
        }
    )


def test_it_is_served_once_it_has_its_keys(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings.keys.write_text(Keys.draw().written(), encoding="ascii")
    ran: list[tuple[Settings, type]] = []

    monkeypatch.setattr(serve, "run", lambda place, door: ran.append((place, type(door))))
    serve.serve(settings)
    assert ran == [(settings, Door)]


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
    # A server that is gone holds nobody at the door: nothing on its side can say so.
    probed = asked["keepalives_idle"] + asked["keepalives_interval"] * asked["keepalives_count"]
    assert probed == serve.SILENT_SECONDS
    assert asked["tcp_user_timeout"] == serve.SILENT_SECONDS * 1000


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
