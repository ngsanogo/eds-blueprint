"""How the host that writes to the data-protection officer is set up."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import pytest

from eds import host
from eds.cli import FOUND_PROBLEMS, OK, main
from eds.network.matrix import Channel, Zone, platform_matrix
from eds.reidentification.officer import Encryption, Mail
from tests.reidentification.certificates import Root
from tests.reidentification.test_role import GIVEN, ROLES, parsed, read, render

ROLE = ROLES / "officer"
SITE: dict[str, Any] = {
    "eds_blueprint_officer": {
        "address": "delegue@example.org",
        "sender": "entrepot@example.org",
        "relay": "relais.example.org",
        "encryption": "starttls",
    },
    "eds_blueprint_externals": {"mail-relay": {"networks": ["192.0.2.25"], "port": 587}},
}


def known(**more: Any) -> dict[str, Any]:
    held = GIVEN | SITE | more
    for name, value in read(ROLE / "defaults" / "main.yml").items():
        held[name] = render(ROLE, value, held) if isinstance(value, str) else value
    return held


def mail(**more: Any) -> Mail:
    return Mail.model_validate_json(render(ROLE, "officer.json.j2", known(**more)))


def test_the_service_reads_the_settings_the_role_writes() -> None:
    held = mail()
    assert Path(known()["officer_settings"]) == host.OFFICER
    assert (held.relay.host, held.relay.port) == ("relais.example.org", 587)
    assert held.encryption is Encryption.STARTTLS
    assert (held.sender, held.officer) == ("entrepot@example.org", "delegue@example.org")


def test_a_relay_is_trusted_by_the_root_the_site_names_or_by_debians() -> None:
    assert mail().root is None
    named = mail(officer_relay_root="/somewhere/root.pem")
    assert named.root == Path(known()["officer_trusted"])
    (copied, removed, *_) = read(ROLE / "tasks" / "main.yml")
    assert copied["when"] == "officer_relay_root is defined"
    assert removed["when"] == "officer_relay_root is not defined"
    assert removed["ansible.builtin.file"]["state"] == "absent"


def test_the_host_that_holds_the_requests_alone_reaches_the_relay() -> None:
    (flow,) = [one for one in platform_matrix().flows if str(one.destination) == "mail-relay"]
    assert str(flow.source) == str(Zone.INTAKE)
    assert flow.channel is Channel.TLS


def test_what_writes_to_the_officer_holds_no_key_and_writes_nowhere() -> None:
    for filtered in (True, False):
        held = parsed(
            render(
                ROLE,
                "eds-blueprint-officer.service.j2",
                known(eds_blueprint_confine_system_calls=filtered),
            )
        )
        assert held["User"] == held["Group"] == ["eds-intake"]
        assert held["ExecStart"][0].endswith("eds.pyz tell-officer")
        assert {given.partition(":")[0] for given in held["LoadCredential"]} == {
            "host.crt",
            "host.key",
            "root_ca.crt",
        }
        assert held["CapabilityBoundingSet"] == [""]
        assert held["ProtectSystem"] == ["strict"]
        assert "ReadWritePaths" not in held
        assert held["TimeoutStartSec"]
        assert ("MemoryDenyWriteExecute" in held) is filtered
    timer = parsed(render(ROLE, "eds-blueprint-officer.timer.j2", known()))
    assert timer["OnCalendar"] == ["minutely"]


def test_a_relay_that_would_refuse_the_officer_stops_the_deployment() -> None:
    """Asked before the timer starts, with what the role wrote, and nothing is sent."""
    names = [task["name"] for task in read(ROLE / "tasks" / "main.yml")]
    asked = next(task for task in read(ROLE / "tasks" / "main.yml") if "officer_asks" in str(task))
    assert asked["until"] == f"{asked['register']}.rc == 0"
    assert "failed_when" not in asked
    assert "ignore_errors" not in asked
    asks = [render(ROLE, one, known()) for one in known()["officer_asks"]]
    assert asks[-2:] == ["tell-officer", "--check"]
    # As the service does: its account, and the host's certificate for a relay that wants one.
    service = parsed(render(ROLE, "eds-blueprint-officer.service.j2", known()))
    handed = {one.split("=", 2)[2] for one in asks if "LoadCredential" in one}
    assert {one.partition(":")[0] for one in handed} == {"host.crt", "host.key"}
    assert handed <= set(service["LoadCredential"])
    assert f"--property=User={service['User'][0]}" in asks
    said, starts = (
        next(name for name in names if word in name) for word in ("whom to write", "from now on")
    )
    assert names.index(said) < names.index(asked["name"]) < names.index(starts)


@pytest.mark.parametrize("missing", ["address", "sender", "relay", "encryption"])
def test_a_site_says_who_its_officer_is_before_any_host_is_touched(missing: str) -> None:
    task, _ = read(ROLE / "tasks" / "check.yml")
    condition = "{{ " + task["ansible.builtin.assert"]["that"] + " }}"
    officer = SITE["eds_blueprint_officer"]
    assert render(ROLE, condition, known()) == "True"
    less = {name: value for name, value in officer.items() if name != missing}
    assert render(ROLE, condition, known(eds_blueprint_officer=less)) == "False"
    first, *_ = read(ROLES.parent / "site.yml")
    assert "officer" in [
        task.get("ansible.builtin.import_role", {}).get("name") for task in first["pre_tasks"]
    ]


def test_what_nothing_could_use_is_said_before_any_host_is_touched(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """Wrong, it would stop the deployment halfway, on the intake zone's host."""
    _, task = read(ROLE / "tasks" / "check.yml")
    assert task["delegate_to"] == "localhost"
    assert "officer.json.j2" in task["ansible.builtin.command"]["stdin"]

    def checked(*more: str, **wrong: str) -> int:
        held = known(eds_blueprint_officer=SITE["eds_blueprint_officer"] | wrong)
        monkeypatch.setattr("sys.stdin", io.StringIO(render(ROLE, "officer.json.j2", held)))
        return main(["reidentification", "officer", *more])

    assert checked() == OK
    for field, value, told in (
        ("address", "", "officer"),
        ("address", "delegue", "officer"),
        ("sender", "entrepôt@example.org", "sender"),
        ("encryption", "none", "encryption"),
        ("relay", "", "relay.host"),
        ("relay", "relais example", "relay.host"),
    ):
        assert checked(**{field: value}) == FOUND_PROBLEMS, (field, value)
        assert capsys.readouterr().err == f"not written as it should be: {told}\n"
    root = Root(tmp_path).path
    assert checked("--root", str(root)) == OK
    root.write_text("not a certificate", encoding="utf-8")
    for wrong in (root, tmp_path / "nowhere"):
        assert checked("--root", str(wrong)) == FOUND_PROBLEMS
        assert capsys.readouterr().err == f"{wrong}: holds no certificate that can be read\n"
