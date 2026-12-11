from __future__ import annotations

import json
from pathlib import Path

import pytest

from eds.identity.renew import RenewError, Settings, due, password_age_days

DAY_MS = 24 * 60 * 60 * 1000


def test_settings_are_read_from_a_file_only_this_account_may_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = tmp_path / "deployment.key.json"
    ca = tmp_path / "root_ca.crt"
    key.write_text("{}", encoding="utf-8")
    ca.write_text("ca", encoding="utf-8")
    settings = tmp_path / "renew.json"
    settings.write_text(
        json.dumps(
            {
                "url": "https://idp.example.org",
                "realm": "eds-blueprint",
                "client": "eds-blueprint-deployment",
                "key": str(key),
                "ca": str(ca),
                "groups": ["administrator"],
                "days": 365,
            }
        ),
        encoding="utf-8",
    )
    settings.chmod(0o600)
    monkeypatch.setattr("eds.identity.renew.os.geteuid", lambda: settings.stat().st_uid)
    held = Settings.read(settings)
    assert held.url == "https://idp.example.org"
    assert held.groups == ("administrator",)
    assert held.days == 365


def test_settings_refuse_http_and_a_file_another_account_may_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = tmp_path / "key.json"
    ca = tmp_path / "ca.crt"
    key.write_text("{}", encoding="utf-8")
    ca.write_text("ca", encoding="utf-8")
    settings = tmp_path / "renew.json"
    payload = {
        "url": "http://idp.example.org",
        "realm": "eds-blueprint",
        "client": "eds-blueprint-deployment",
        "key": str(key),
        "ca": str(ca),
        "groups": ["administrator"],
        "days": 365,
    }
    settings.write_text(json.dumps(payload), encoding="utf-8")
    settings.chmod(0o600)
    monkeypatch.setattr("eds.identity.renew.os.geteuid", lambda: settings.stat().st_uid)
    with pytest.raises(RenewError, match="https"):
        Settings.read(settings)

    payload["url"] = "https://idp.example.org"
    settings.write_text(json.dumps(payload), encoding="utf-8")
    settings.chmod(0o620)
    with pytest.raises(RenewError, match="another account"):
        Settings.read(settings)


def test_password_age_is_measured_in_whole_days() -> None:
    now = 1_700_000_000_000
    assert password_age_days([], now) is None
    assert password_age_days([{"type": "otp", "createdDate": now}], now) is None
    assert password_age_days([{"type": "password", "createdDate": now}], now) == 0
    assert password_age_days([{"type": "password", "createdDate": now - 400 * DAY_MS}], now) == 400


def test_renewal_is_due_only_when_the_password_is_old_enough() -> None:
    now = 1_700_000_000_000
    members = [
        {"id": "a", "username": "admin"},
        {"id": "b", "username": "fresh"},
        {"id": "c", "username": "none"},
    ]
    credentials = {
        "a": [{"type": "password", "createdDate": now - 400 * DAY_MS}],
        "b": [{"type": "password", "createdDate": now - 10 * DAY_MS}],
        "c": [],
    }
    found = due(members, credentials, days=365, now_ms=now)
    assert [person["username"] for person in found] == ["admin"]
    assert found[0]["password_age_days"] == 400


def test_a_person_of_the_directory_is_never_asked_to_renew() -> None:
    """Their password is the directory's: the provider cannot change it, nor tell its age."""
    now = 1_700_000_000_000
    old = [{"type": "password", "createdDate": now - 400 * DAY_MS}]
    members = [
        {"id": "a", "username": "local"},
        {"id": "b", "username": "from-the-directory", "federationLink": "directory-id"},
    ]
    found = due(members, {"a": old, "b": old}, days=365, now_ms=now)
    assert [person["username"] for person in found] == ["local"]
