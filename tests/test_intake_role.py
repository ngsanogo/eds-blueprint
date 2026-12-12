"""How the intake zone's host is set up: who comes in, and what each part may do."""

from __future__ import annotations

import configparser
import json
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape

from eds import host
from eds.database import DATABASES
from eds.intake.doors import GROUP, doors
from eds.intake.service import LONGEST_WAIT
from eds.intake.settings import Settings
from eds.network.matrix import platform_matrix

DEPLOY = Path(__file__).parents[1] / "deploy"
ROLE = DEPLOY / "roles" / "intake"


def read(path: Path) -> Any:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


DEFAULTS: dict[str, Any] = read(ROLE / "defaults" / "main.yml")
KNOWN: dict[str, Any] = {
    **{name: value for name, value in DEFAULTS.items() if "{{" not in str(value)},
    "intake_doors": doors(None, None),
    "software_product": "/opt/eds-blueprint/eds.pyz",
    "eds_blueprint_address": "192.0.2.12",
    "groups": {"nominative": ["nom", "other"], "warehouse": ["eds"]},
    "hostvars": {
        "nom": {"eds_blueprint_address": "192.0.2.12"},
        "eds": {"eds_blueprint_address": "192.0.2.13"},
    },
}


def written(name: str, **more: Any) -> str:
    environment = Environment(
        loader=FileSystemLoader(ROLE / "templates"),
        undefined=StrictUndefined,
        trim_blocks=True,
        autoescape=select_autoescape(),
    )
    environment.filters["to_nice_json"] = lambda held, **_: json.dumps(held)
    return environment.get_template(name).render(KNOWN | more)


def unit(name: str) -> dict[str, list[str]]:
    """A unit's settings, each with every value it is given."""
    held: dict[str, list[str]] = {}
    for line in written(f"{name}.j2").splitlines():
        if "=" in line and not line.startswith("#"):
            setting, _, value = line.partition("=")
            held.setdefault(setting, []).append(value)
    return held


def door() -> dict[str, str]:
    lines = written("deposits_sshd_config.j2").splitlines()
    pairs = (line.partition(" ") for line in lines if line and not line.startswith("#"))
    return {name: value for name, _, value in pairs}


def test_the_door_transfers_files_and_does_nothing_else() -> None:
    held = door()
    assert held["ForceCommand"].split()[0] == "internal-sftp"
    assert held["Subsystem"] == "sftp internal-sftp"
    assert held["DisableForwarding"] == "yes"
    assert held["PermitTTY"] == "no"
    assert held["ChrootDirectory"] == f"{KNOWN['intake_deposits']}/%u"
    # A source could leave a link where the platform reads.
    denied = held["ForceCommand"].partition("-P ")[2].split(",")
    assert {"symlink", "hardlink"} <= set(denied)


def test_the_door_lets_in_declared_sources_alone_each_with_its_key() -> None:
    held = door()
    assert held["AllowGroups"] == GROUP
    assert held["AuthenticationMethods"] == "publickey"
    assert held["AuthorizedKeysFile"] == f"{KNOWN['intake_door_keys']}/%u"
    for other in ("Password", "KbdInteractive", "Hostbased", "GSSAPI"):
        assert held[f"{other}Authentication"] == "no"
    source = {"keys": ["ssh-ed25519 AAAA", "ssh-rsa BBBB"]}
    assert written("authorized_keys.j2", item=source).splitlines() == [
        "restrict ssh-ed25519 AAAA",
        "restrict ssh-rsa BBBB",
    ]


def test_a_source_that_leaves_is_shut_out_and_keeps_its_account() -> None:
    """An account removed leaves its number, and what bears it, to the next one made."""
    shut_out = [
        next(name for name in task if name.startswith("ansible.builtin."))
        for task in read(ROLE / "tasks" / "leaving.yml")
        if task.get("loop") == "{{ intake_leaving }}"
    ]
    # Its group last: a deployment cut short before that finds it again.
    assert shut_out == [
        "ansible.builtin.file",
        "ansible.builtin.command",
        "ansible.builtin.user",
    ]
    for path in (ROLE / "tasks").glob("*.yml"):
        for task in read(path):
            assert task.get("ansible.builtin.user", {}).get("state") != "absent", path.name


def test_the_door_is_the_one_of_the_flow_matrix() -> None:
    held = door()
    (flow,) = (flow for flow in platform_matrix().flows if flow.id == "deposits")
    assert int(held["Port"]) == flow.port != 22
    assert held["ListenAddress"] == "192.0.2.12"


def test_what_reads_the_sources_folders_has_no_network_and_no_key() -> None:
    held = unit("eds-blueprint-intake-take.service")
    assert held["ExecStart"][0].split()[-1] == "take-deposits"
    assert held["PrivateNetwork"] == ["true"]
    assert held["CapabilityBoundingSet"] == ["CAP_DAC_OVERRIDE CAP_CHOWN"]
    assert "LoadCredential" not in held
    # What was taken is loaded, whatever this run could not do.
    assert held["OnSuccess"] == held["OnFailure"] == ["eds-blueprint-intake-load.service"]


def test_what_loads_has_the_keys_and_no_other_right() -> None:
    held = unit("eds-blueprint-intake-load.service")
    assert held["ExecStart"][0].split()[-1] == "load-deposits"
    assert held["User"] == [KNOWN["intake_account"]] != ["root"]
    assert held["CapabilityBoundingSet"] == held["AmbientCapabilities"] == [""]
    credentials = dict(one.split(":", 1) for one in held["LoadCredential"])
    assert set(credentials) == {"host.crt", "host.key", "root_ca.crt", "keys.json"}
    assert credentials["keys.json"].startswith("/run/")


def test_what_destroys_at_night_is_given_no_key_and_writes_no_file() -> None:
    held = unit("eds-blueprint-intake-retention.service")
    assert held["ExecStart"][0].split()[-1] == "keep-to-retention"
    assert held["User"] == [KNOWN["intake_account"]]
    assert held["CapabilityBoundingSet"] == held["AmbientCapabilities"] == [""]
    credentials = {one.split(":", 1)[0] for one in held["LoadCredential"]}
    assert credentials == {"host.crt", "host.key", "root_ca.crt"}
    assert held["ProtectSystem"] == ["strict"]
    assert "ReadWritePaths" not in held
    # Longer than it may wait for a deposit being loaded, with time left to work.
    assert held["TimeoutStartSec"] == ["12h"]
    assert timedelta(hours=12) >= 4 * LONGEST_WAIT


def test_what_was_kept_long_enough_goes_before_the_nights_backups() -> None:
    """Saved first, it would stay in the backups for as long again."""
    timer = configparser.ConfigParser(strict=False)
    timer.read_string(written("eds-blueprint-intake-retention.timer.j2"))
    assert timer["Timer"]["Persistent"] == "true"
    night, saved = (
        str(held).split()[1]
        for held in (
            timer["Timer"]["OnCalendar"],
            read(DEPLOY / "roles" / "backup" / "defaults" / "main.yml")["backup_calendar"],
        )
    )
    assert night < saved


@pytest.mark.parametrize("name", ["take", "load"])
def test_both_write_among_deposits_alone(name: str) -> None:
    held = unit(f"eds-blueprint-intake-{name}.service")
    assert held["ProtectSystem"] == ["strict"]
    assert held["ReadWritePaths"] == [f"{KNOWN['intake_deposits']} {KNOWN['intake_transit']}"]
    assert held["NoNewPrivileges"] == held["ProtectHome"] == ["true"]
    assert held["TimeoutStartSec"]


def test_the_service_reads_the_settings_the_role_writes() -> None:
    settings = Settings.model_validate_json(written("settings.json.j2"))
    assert Path(KNOWN["intake_settings"]) == host.INTAKE
    assert settings.databases.nominative.host == "192.0.2.12"
    assert settings.databases.warehouse.host == "192.0.2.13"
    assert settings.account == KNOWN["intake_account"]
    (port,) = {flow.port for flow in platform_matrix().flows if flow.id == "warehouse-loading"}
    assert settings.databases.warehouse.port == port
    assert set(DATABASES) == set(type(settings.databases).model_fields)


def test_deposits_are_looked_for_often_enough_for_the_limit_to_hold() -> None:
    timer = configparser.ConfigParser(strict=False)
    timer.read_string(written("eds-blueprint-intake-take.timer.j2"))
    assert timer["Timer"]["OnCalendar"] == "*:0/5"


def test_keys_are_filed_before_the_secrets_store_is_saved() -> None:
    roles = [(play.get("roles") or [""])[0] for play in read(DEPLOY / "site.yml")]
    assert roles.index("database") < roles.index("intake") < roles.index("backup")


def test_no_task_shows_the_keys() -> None:
    """What a task is given, or answers, ends in the host's journal unless it says not to."""

    def tasks(held: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [
            one
            for task in held
            for one in (task, *tasks(task.get("block", [])), *tasks(task.get("always", [])))
        ]

    shown = []
    for name in ("draw.yml", "keys.yml", "renew.yml", "seal.yml"):
        for task in tasks(read(ROLE / "tasks" / name)):
            if "ansible.builtin.command" not in task:
                continue
            handled = json.dumps(task)
            if ("draw-keys" in handled or "stdin" in handled) and task.get("no_log") is not True:
                shown.append(task["name"])
    assert shown == []


def test_keys_are_renewed_in_an_order_that_loses_nothing() -> None:
    """Filed, copied, saved, and only then used; a step that fails stops those that follow."""
    plays = read(DEPLOY / "renew.yml")
    steps = [
        tuple(task["ansible.builtin.import_role"].values())
        for play in plays
        for task in play["tasks"]
    ]
    assert steps == [
        ("intake", "renew"),
        # The backup takes the copy of the store made by the first, not the store.
        ("secrets", "save"),
        ("backup", "now"),
        ("intake", "seal"),
        ("reidentification", "keys"),
    ]
    assert [play["hosts"] for play in plays] == ["intake[0]", "services[0]", "intake[0]"]
    assert all(play["any_errors_fatal"] is True for play in plays)


def test_new_keys_are_drawn_only_when_the_last_ones_are_in_use() -> None:
    tasks = read(ROLE / "tasks" / "renew.yml")
    (draw,) = [task for task in tasks if "draw-keys" in str(task)]
    assert draw["when"] == "intake_under.stdout | int == 0"
    # Nothing is sealed there: what is filed is in no backup yet.
    assert not [task for task in tasks if "lend-renewal" in str(task)]


def test_the_right_to_read_identities_is_taken_back_whatever_happens() -> None:
    tasks = read(ROLE / "tasks" / "seal.yml")
    names = [task["name"] for task in tasks]
    (seal,) = [task for task in tasks if "always" in task]
    assert "lend-renewal" in str(seal["block"][0])
    assert "end-renewal" in str(seal["always"])
    # The service has the new keys once the table is under them, and not before.
    (given,) = [task for task in tasks if task.get("ansible.builtin.import_tasks") == "keys.yml"]
    assert names.index(seal["name"]) < names.index(given["name"])


def test_a_backup_begun_before_is_not_taken_for_the_one_asked() -> None:
    """Starting a service that runs only waits for it: it may have passed what changed."""
    wait, save = read(DEPLOY / "roles" / "backup" / "tasks" / "now.yml")
    assert "inactive" in wait["until"]
    assert wait["retries"] * wait["delay"] >= 3600
    assert save["ansible.builtin.systemd_service"] == {
        "name": "eds-blueprint-backup.service",
        "state": "started",
    }


def test_what_renews_the_keys_runs_as_the_service_and_names_no_key() -> None:
    run = DEFAULTS["intake_renewing"]
    assert "--property=User={{ intake_account }}" in run
    assert not [word for word in run if "keys.json" in word or "intake_keys" in word]
    assert run[-1] == "renew-keys"


def test_the_keys_are_given_back_when_the_store_is_opened() -> None:
    given = [
        task["ansible.builtin.import_role"]
        for play in read(DEPLOY / "unlock.yml")
        for task in play["tasks"]
    ]
    assert {"name": "intake", "tasks_from": "keys"} in given
    assert {"name": "reidentification", "tasks_from": "keys"} in given
    assert given[0]["name"] == "secrets"
