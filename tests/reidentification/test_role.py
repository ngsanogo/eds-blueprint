"""How the door of the restricted team is set up on its host."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape

from eds import host
from eds.identity.realm import REALM, reidentification_client
from eds.network.matrix import Channel, Zone, platform_matrix
from eds.reidentification.settings import Settings

DEPLOY = Path(__file__).parents[2] / "deploy"
ROLES = DEPLOY / "roles"
ROLE = ROLES / "reidentification"


def read(path: Path) -> Any:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def render(role: Path, text: str, known: dict[str, Any]) -> str:
    """One of a role's templates, or an expression of its tasks."""
    environment = Environment(
        loader=FileSystemLoader([role / "templates", ROLES / "pki" / "templates"]),
        undefined=StrictUndefined,
        trim_blocks=True,
        autoescape=select_autoescape(),
    )
    environment.filters["to_nice_json"] = lambda held, **_: json.dumps(held)
    environment.filters["dirname"] = lambda held: str(Path(held).parent)
    environment.filters["dict2items"] = lambda held: [
        {"key": key, "value": value} for key, value in held.items()
    ]
    template = environment.get_template(text) if text.endswith(".j2") else None
    return (template or environment.from_string(text)).render(known)


def rendered(text: str, known: dict[str, Any]) -> str:
    return render(ROLE, text, known)


GIVEN = {
    "groups": {"intake": ["nom"], "nominative": ["nom"], "services": ["svc"]},
    "hostvars": {"nom": {"eds_blueprint_address": "192.0.2.12"}},
    "inventory_hostname": "nom",
    "eds_blueprint_address": "192.0.2.12",
    "software_product": "/opt/eds-blueprint/eds.pyz",
    "reidentification_doors": {"numberings": ["hopital-exemple"]},
    # Of the role beside it, whose service does in the warehouse what the team was asked.
    **{
        name: value
        for name, value in yaml.safe_load(
            (ROLES / "intake" / "defaults" / "main.yml").read_text(encoding="utf-8")
        ).items()
        if name in ("intake_account", "intake_answers", "intake_certificate", "intake_transit")
    },
}


def known(**set_by_the_site: Any) -> dict[str, Any]:
    """The role's variables, each made of those before it."""
    held = GIVEN | set_by_the_site
    for name, value in read(ROLE / "defaults" / "main.yml").items():
        if name not in held:
            held[name] = rendered(value, held) if isinstance(value, str) else value
    return held


def parsed(unit: str) -> dict[str, list[str]]:
    """A unit's settings, each with every value it is given."""
    held: dict[str, list[str]] = {}
    for line in unit.splitlines():
        if "=" in line and not line.startswith("#"):
            setting, _, value = line.partition("=")
            held.setdefault(setting, []).append(value)
    return held


def unit(name: str, **more: Any) -> dict[str, list[str]]:
    return parsed(rendered(name, known() | more))


def test_the_service_reads_the_settings_the_role_writes() -> None:
    settings = Settings.model_validate_json(rendered("settings.json.j2", known()))
    assert Path(known()["reidentification_settings"]) == host.REIDENTIFICATION
    assert settings.url == "https://nom"
    assert settings.issuer == f"https://svc/realms/{REALM}"
    assert settings.numberings == ("hopital-exemple",)
    assert settings.copy_within_days == 8
    flows = {flow.id: flow for flow in platform_matrix().flows}
    assert settings.port == flows["reidentification"].port
    assert settings.nominative.port == flows["identities"].port


def test_the_provider_sends_browsers_back_to_the_address_the_role_serves() -> None:
    identity = read(ROLES / "identity" / "defaults" / "main.yml")["identity_reidentification_url"]
    for site in ({}, {"reidentification_name": "qui-est-qui.example.org"}):
        url = rendered(identity, GIVEN | site)
        assert url == known(**site)["reidentification_url"]
        assert reidentification_client(url)["redirectUris"] == [f"{url}/retour"]


def test_the_team_comes_from_its_workstations_and_the_door_asks_the_provider() -> None:
    flows = {flow.id: flow for flow in platform_matrix().flows}
    ends = {
        "reidentification": ("workstations", str(Zone.INTAKE)),
        "reidentification-sign-in": (str(Zone.INTAKE), str(Zone.SERVICES)),
    }
    for id_, (source, destination) in ends.items():
        flow = flows[id_]
        assert (str(flow.source), str(flow.destination)) == (source, destination)
        assert flow.channel is Channel.TLS


def test_the_service_holds_one_privilege_and_writes_nowhere() -> None:
    for filtered in (True, False):
        held = unit(
            "eds-blueprint-reidentification.service.j2",
            eds_blueprint_confine_system_calls=filtered,
        )
        assert held["User"] == held["Group"] == ["eds-reidentification"]
        assert held["CapabilityBoundingSet"] == ["CAP_NET_BIND_SERVICE"]
        assert held["NoNewPrivileges"] == held["ProtectHome"] == held["PrivateTmp"] == ["true"]
        assert held["ProtectSystem"] == ["strict"]
        assert "ReadWritePaths" not in held
        assert ("MemoryDenyWriteExecute" in held) is filtered


def test_the_service_waits_for_its_keys_after_a_boot() -> None:
    held = unit("eds-blueprint-reidentification.service.j2")
    assert held["ConditionPathExists"] == [known()["reidentification_keys"]]
    assert known()["reidentification_keys"].startswith("/run/")


def test_what_passes_on_its_host_stays_out_of_its_reach() -> None:
    (hidden,) = unit("eds-blueprint-reidentification.service.j2")["InaccessiblePaths"]
    intake = read(ROLES / "intake" / "defaults" / "main.yml")
    for name in ("intake_deposits", "intake_transit"):
        assert any(intake[name].startswith(path.lstrip("-")) for path in hidden.split())


def test_copies_wait_in_memory_for_the_door_which_only_reads_them() -> None:
    folder = known()["intake_answers"]
    assert folder.startswith("/run/")
    settings = Settings.model_validate_json(rendered("settings.json.j2", known()))
    assert settings.answers == Path(folder)
    *_, line = rendered("eds-blueprint-rights.conf.j2", known()).splitlines()
    assert line.split() == ["d", folder, "2750", "eds-intake", "eds-reidentification", "-"]
    (hidden,) = unit("eds-blueprint-reidentification.service.j2")["InaccessiblePaths"]
    assert not any(folder.startswith(path.lstrip("-")) for path in hidden.split())


def test_rights_are_answered_without_the_keys_that_say_whose() -> None:
    held = unit("eds-blueprint-rights.service.j2", eds_blueprint_confine_system_calls=True)
    assert held["User"] == held["Group"] == ["eds-intake"]
    assert held["ExecStart"][0].endswith("eds.pyz answer-rights")
    assert {given.partition(":")[0] for given in held["LoadCredential"]} == {
        "host.crt",
        "host.key",
        "root_ca.crt",
    }
    assert held["ReadWritePaths"] == [f"{known()['intake_transit']} {known()['intake_answers']}"]
    assert held["CapabilityBoundingSet"] == [""]
    # The memory of the host is not theirs alone.
    assert held["LimitFSIZE"] == ["512M"]
    # Every minute, and the journal holds what it said alone.
    assert held["SyslogLevel"] == held["LogLevelMax"] == ["notice"]
    assert unit("eds-blueprint-rights.timer.j2")["OnCalendar"] == ["minutely"]


def test_people_are_looked_for_apart_from_what_answers_rights() -> None:
    """A search may last minutes: nobody's rights wait for it, and it opens no copy."""
    held = unit("eds-blueprint-selection.service.j2", eds_blueprint_confine_system_calls=True)
    rights = unit("eds-blueprint-rights.service.j2", eds_blueprint_confine_system_calls=True)
    assert held["ExecStart"][0].endswith("eds.pyz select-people")
    assert held["InaccessiblePaths"] == [
        f"-{known()['intake_transit']} -{known()['intake_answers']}"
    ]
    assert "ReadWritePaths" not in held
    # The rest is the same: the account, what it is handed, and what it may not do.
    apart = {"Description", "ExecStart", "ReadWritePaths", "InaccessiblePaths", "LimitFSIZE"}
    assert {name: said for name, said in held.items() if name not in apart} == {
        name: said for name, said in rights.items() if name not in apart
    }
    assert unit("eds-blueprint-selection.timer.j2")["OnCalendar"] == ["minutely"]
    (started,) = [
        task["loop"]
        for task in read(ROLE / "tasks" / "main.yml")
        if task["name"] == "Answer them from now on and after a boot"
    ]
    assert started == ["eds-blueprint-rights.timer", "eds-blueprint-selection.timer"]


def test_it_reads_its_keys_and_cannot_change_them() -> None:
    (given,) = read(ROLE / "tasks" / "hand.yml")
    handed = given["vars"]["intake_keys_for"]
    assert (handed["mode"], handed["directory"]) == ("0440", "0750")
    assert handed["group"] == "{{ reidentification_account }}"
    # The service that loads deposits keeps its own: closed to this account.
    own = read(ROLES / "intake" / "defaults" / "main.yml")["intake_keys_for"]
    assert (own["group"], own["mode"], own["directory"]) == ("root", "0400", "0700")


def test_its_own_account_renews_its_certificate_and_touches_nothing_else() -> None:
    renewing = {
        "pki_renewed": "x",
        "pki_renewed_files": "/etc/eds-blueprint/reidentification/service",
        "pki_renew_after_percent": 15,
        "pki_authority_url": "https://192.0.2.11:8443",
        "pki_tls": "/etc/eds-blueprint/tls",
    }
    held = unit("certificate.service.j2", pki_renewed_account="eds-reidentification", **renewing)
    assert held["User"] == ["eds-reidentification"]
    assert held["ReadWritePaths"] == ["/etc/eds-blueprint/reidentification"]
    assert held["CapabilityBoundingSet"] == [""]
    # A host's own is renewed by root, which what follows it needs.
    assert "User" not in unit("certificate.service.j2", pki_renewed_account="root", **renewing)


def test_the_door_opens_once_its_host_has_what_it_needs() -> None:
    plays = read(DEPLOY / "site.yml")
    (play,) = [play for play in plays if "reidentification" in (play.get("roles") or [])]
    # The keys are drawn just before, by the service that loads deposits.
    assert play["roles"] == ["intake", "reidentification", "officer"]
    assert play["hosts"] == "intake[0]"
    for playbook in ("unlock.yml", "renew.yml"):
        *_, last = [
            (
                task["ansible.builtin.import_role"]["name"],
                task["ansible.builtin.import_role"]["tasks_from"],
            )
            for held in read(DEPLOY / playbook)
            for task in held["tasks"]
        ]
        assert last == ("reidentification", "keys"), playbook


def test_the_door_cannot_lead_root_to_another_file() -> None:
    """Root writes beside the certificate, and gives it: the folder is not the account's."""
    tasks = read(ROLES / "pki" / "tasks" / "service.yml")
    folder, given = (
        next(task["ansible.builtin.file"] for task in tasks if task["name"].startswith(name))
        for name in ("Create the directory", "Give the service")
    )
    assert (folder["owner"], folder["mode"]) == ("root", "0750")
    assert given["follow"] is False


def test_the_doors_certificate_bears_no_name_it_is_not_reached_by() -> None:
    (named,) = (
        task["vars"]["pki_service_names"]
        for task in read(ROLE / "tasks" / "main.yml")
        if "pki_service_names" in (task.get("vars") or {})
    )
    site = known(reidentification_name="qui-est-qui.example.org")
    listed = named.replace(" }}", " | join(' ') }}")
    assert rendered(listed, site) == "qui-est-qui.example.org 192.0.2.12"


def test_the_door_starts_again_with_the_certificate_a_deployment_gives_it() -> None:
    """The one it held had expired, and it looks for another once a minute only."""
    given = (ROLES / "pki" / "tasks" / "service.yml").read_text(encoding="utf-8")
    assert given.index("pki_service_enrolled: ") < given.index("when: pki_service_enrolled\n")
    (opened,) = (
        task["ansible.builtin.systemd_service"]
        for task in read(ROLE / "tasks" / "main.yml")
        if task["name"].startswith("Open the door")
    )
    assert "or pki_service_enrolled else 'started'" in " ".join(opened["state"].split())
