from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import yaml

from eds import host
from eds.backup import save
from eds.database import DATABASES
from eds.network.matrix import Channel, Zone, platform_matrix
from eds.warehouse.vocabulary import TABLES

DEPLOY = Path(__file__).parents[2] / "deploy"
ROLE = DEPLOY / "roles" / "backup"
SHA256 = re.compile(r"[0-9a-f]{64}")


def read(path: Path) -> Any:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def defaults(role: str = "backup") -> dict[str, Any]:
    read_defaults: dict[str, Any] = read(DEPLOY / "roles" / role / "defaults" / "main.yml")
    return read_defaults


def components() -> dict[str, dict[str, Any]]:
    return {component["id"]: component for component in defaults()["backup_components"]}


def resolved(value: str, settings: dict[str, Any]) -> str:
    """A role's setting with the role's own settings it names put in."""
    return re.sub(r"\{\{ (\w+) \}\}", lambda name: str(settings[name[1]]), value)


def tasks(listed: Any) -> Iterator[dict[str, Any]]:
    for task in listed or []:
        yield task
        for nested in ("block", "rescue", "always"):
            yield from tasks(task.get(nested))


def test_what_is_saved_is_where_each_component_keeps_it() -> None:
    saved = components()
    assert saved["secrets"]["sources"] == [defaults("secrets")["secrets_backup_dir"]]
    pki = defaults("pki")
    assert saved["authority"]["sources"] == [
        pki["pki_etc"],
        resolved(pki["pki_secrets"], pki),
        f"{pki['pki_state']}/provisioner.pub.json",
    ]
    traces = defaults("traces")
    assert saved["traces"]["sources"] == [traces["traces_store"], traces["traces_sessions_store"]]
    (dump,) = saved["identity"]["dumps"]
    assert dump["argv"][-1] == defaults("identity")["identity_database"]
    for id_, database in DATABASES.items():
        (dump,) = saved[id_]["dumps"]
        assert dump["argv"][-1] == database.name
    dumps = [dump for component in saved.values() for dump in component.get("dumps", [])]
    assert all("--format=custom" in dump["argv"] and dump["counted"] for dump in dumps)
    # Two hosts of one site never write the same file, nor two components of one host.
    assert len({dump["into"] for dump in dumps}) == len(dumps)


def test_the_vocabulary_is_saved_as_the_site_gave_it_and_not_as_rows() -> None:
    """What a restore lacks, the deployment applies again from the files saved beside."""
    saved = components()["warehouse"]
    vocabulary = defaults("vocabulary")
    assert saved["sources"] == [vocabulary["vocabulary_folder"]] == [str(host.VOCABULARY)]
    (dump,) = saved["dumps"]
    left_out = "--exclude-table-data="
    assert {word.removeprefix(left_out) for word in dump["argv"] if word.startswith(left_out)} == {
        # Without the first, the deployment would find nothing to apply.
        "core.vocabulary",
        "omop.source_to_concept_map",
        *(f"omop.{table}" for table in TABLES),
    }


def test_every_component_is_saved_where_it_runs() -> None:
    assert defaults()["backup_services"] == "{{ groups['services'] | first }}"
    zones = defaults("database")["database_zones"]
    for id_, component in components().items():
        assert component["host"] == (
            zones[id_]["host"] if id_ in zones else "{{ backup_services }}"
        )
    assert defaults("secrets")["secrets_host"] == defaults("pki")["pki_authority"]


def test_only_stores_written_to_while_saved_may_differ_from_what_was_saved() -> None:
    assert [id_ for id_, part in components().items() if part.get("written_while_saved")] == [
        "traces"
    ]


def test_the_role_installs_the_tool_the_product_proves() -> None:
    settings = defaults()
    source = settings["backup_tool_source"].replace("{{ playbook_dir }}", str(DEPLOY))
    assert Path(source).resolve() == Path(save.__file__).resolve()
    # The settings are where the tool reads them.
    assert resolved(settings["backup_settings"], settings) == str(save.SETTINGS)


def test_backups_leave_by_the_flows_the_matrix_declares() -> None:
    flows = [flow for flow in platform_matrix().flows if flow.destination == "backup-storage"]
    # The zones that hold state, and no other.
    assert {flow.source for flow in flows} == {
        Zone.SERVICES,
        Zone.NOMINATIVE,
        Zone.WAREHOUSE,
        Zone.WORKSPACES,
    }
    assert {flow.channel for flow in flows} == {Channel.SSH}
    external = {external.id: external for external in platform_matrix().externals}
    assert external["backup-storage"].site_port
    assert "eds_blueprint_externals['backup-storage']" in defaults()["backup_storage_address"]


def test_kopia_is_one_checked_file_per_architecture() -> None:
    locked = read(DEPLOY / "roles" / "software" / "vars" / "main.yml")["software_lock"]["kopia"]
    assert locked["licence"] == "Apache-2.0"
    assert set(locked["files"]) == {"amd64", "arm64"}
    for architecture, file in locked["files"].items():
        assert SHA256.fullmatch(file["sha256"])
        assert f"v{locked['version']}/" in file["url"]
        assert architecture in file["url"]
    assert len({file["sha256"] for file in locked["files"].values()}) == len(locked["files"])


def test_what_opens_the_backups_never_reaches_the_journal() -> None:
    """A task that handles a key, a password or the store's token says nothing of it."""
    secret = re.compile(r"lookup\(|secrets_token|X-Vault-Token|storage-key|\.password")
    handling = []
    for role in ("backup", "secrets"):
        for file in sorted((DEPLOY / "roles" / role / "tasks").glob("*.yml")):
            for task in tasks(read(file)):
                if "block" in task or "ansible.builtin.assert" in task:
                    continue
                if secret.search(yaml.safe_dump(task)):
                    handling.append(task["name"])
                    assert task.get("no_log") is True, f"{file.name}: {task['name']}"
    # The search sees the tasks it is meant for.
    assert {
        "Make the password of this host's repositories",
        "Give the host its key to the storage and its repository password",
        "Read every secret from both stores",
        "Bring the store the shares that open it",
    } <= set(handling)


def test_the_nightly_run_is_bounded_confined_and_caught_up() -> None:
    unit = (ROLE / "templates" / "eds-blueprint-backup.service.j2").read_text(encoding="utf-8")
    assert re.search(r"^Type=oneshot$", unit, re.MULTILINE)
    assert re.search(r"^TimeoutStartSec=\S+$", unit, re.MULTILINE)
    assert re.search(r"^ProtectSystem=strict$", unit, re.MULTILINE)
    assert re.search(r"^NoNewPrivileges=true$", unit, re.MULTILINE)
    timer = (ROLE / "templates" / "eds-blueprint-backup.timer.j2").read_text(encoding="utf-8")
    assert re.search(r"^Persistent=true$", timer, re.MULTILINE)
    assert defaults()["backup_calendar"].endswith(" UTC")  # months are counted in UTC


def test_the_storage_is_reached_with_its_own_host_key_only() -> None:
    known = (ROLE / "templates" / "known_hosts.j2").read_text(encoding="utf-8")
    assert "backup_storage_host_key" in known
    checked = read(ROLE / "tasks" / "main.yml")[0]["ansible.builtin.assert"]["that"]
    assert "backup_storage_host_key.split() | length == 2" in checked


def test_a_restored_store_answers_on_a_socket_and_records_requests() -> None:
    secrets = DEPLOY / "roles" / "secrets" / "templates"
    configuration = (secrets / "rehearsal.hcl.j2").read_text(encoding="utf-8")
    assert re.findall(r'^listener "(\w+)"', configuration, re.MULTILINE) == ["unix"]
    assert re.search(r'socket_mode\s*=\s*"0600"', configuration)
    assert re.search(r'^audit "file"', configuration, re.MULTILINE)
    assert not re.search(r"^seal ", configuration, re.MULTILINE)


def test_hosts_are_saved_before_the_administrators_take_the_servers_over() -> None:
    """The first deployment of a server ends with its installation account shut out."""
    plays = [play.get("roles", []) for play in read(DEPLOY / "site.yml")]
    assert plays.index(["backup"]) < plays.index(["administration"])


def test_the_rehearsal_judges_what_it_restored() -> None:
    plays = read(DEPLOY / "rehearse.yml")
    (play,) = plays
    names = [task["name"] for task in play["tasks"]]
    assert names == ["Save now", "Restore apart and compare", "Check what the rehearsal found"]
