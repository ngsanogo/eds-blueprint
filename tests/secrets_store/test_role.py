from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

DEPLOY = Path(__file__).parents[2] / "deploy"
ROLE = DEPLOY / "roles" / "secrets"
PKI = DEPLOY / "roles" / "pki"
SHA256 = re.compile(r"[0-9a-f]{64}")
# Where a systemd host keeps what must not outlive a restart.
IN_MEMORY = "/run/"


def read(path: Path) -> Any:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_the_store_is_one_checked_file_per_architecture() -> None:
    locked = read(DEPLOY / "roles" / "software" / "vars" / "main.yml")["software_lock"]["openbao"]
    assert set(locked["files"]) == {"amd64", "arm64"}
    for architecture, file in locked["files"].items():
        assert SHA256.fullmatch(file["sha256"])
        assert locked["version"] in file["url"]
        assert architecture in file["url"]
    checksums = {file["sha256"] for file in locked["files"].values()}
    assert len(checksums) == len(locked["files"])


def test_the_store_answers_on_a_socket_of_its_host_and_records_requests() -> None:
    configuration = (ROLE / "templates" / "openbao.hcl.j2").read_text(encoding="utf-8")
    assert re.findall(r'^listener "(\w+)"', configuration, re.MULTILINE) == ["unix"]
    assert re.search(r'socket_mode\s*=\s*"0600"', configuration)
    assert re.search(r'^audit "file"', configuration, re.MULTILINE)
    assert not re.search(r"^seal ", configuration, re.MULTILINE)  # opened by people, not by a key


def test_the_confined_store_cannot_open_a_network_socket() -> None:
    unit = (ROLE / "templates" / "openbao.service.j2").read_text(encoding="utf-8")
    families = re.search(r"^RestrictAddressFamilies=(.*)$", unit, re.MULTILINE)
    assert families
    assert not {"AF_INET", "AF_INET6"} & set(families[1].split())
    assert re.search(r"^User=openbao$", unit, re.MULTILINE)
    assert re.search(r"^CapabilityBoundingSet=$", unit, re.MULTILINE)


def test_the_store_opens_with_several_shares() -> None:
    settings = read(ROLE / "defaults" / "main.yml")
    assert 2 <= settings["secrets_key_threshold"] <= settings["secrets_key_shares"]
    checked = read(ROLE / "tasks" / "main.yml")[0]["ansible.builtin.assert"]["that"]
    assert "secrets_key_threshold | int >= 2" in checked


def test_the_store_runs_before_the_authority_that_needs_it() -> None:
    plays = read(DEPLOY / "site.yml")
    order = [
        "store" if "secrets" in play.get("roles", []) else "authority"
        for play in plays
        if "secrets" in play.get("roles", [])
        or "'tasks_from': 'authority'" in str(play.get("tasks", ""))
    ]
    assert order == ["store", "authority"]


def test_the_authority_reads_its_password_from_memory() -> None:
    settings = read(PKI / "defaults" / "main.yml")
    assert settings["pki_password"].startswith(IN_MEMORY)
    unit = (PKI / "templates" / "step-ca.service.j2").read_text(encoding="utf-8")
    assert "--password-file {{ pki_password }}" in unit
    assert "ConditionPathExists={{ pki_password }}" in unit
    # No task of the role leaves a password beside the keys it opens.
    for tasks in sorted((PKI / "tasks").glob("*.yml")):
        text = tasks.read_text(encoding="utf-8")
        assert "--password-file={{ pki_secrets }}" not in text, tasks.name


def test_what_the_store_is_asked_with_its_token_stays_out_of_the_journal() -> None:
    """A task's arguments are written in the host's journal, hence in the trace store."""
    for path in sorted((ROLE / "tasks").glob("*.yml")):
        pending = list(read(path) or [])
        while pending:
            task = pending.pop(0)
            pending += task.get("block", []) + task.get("rescue", []) + task.get("always", [])
            if "X-Vault-Token" in str(task) and not {"block", "rescue", "always"} & set(task):
                assert task.get("no_log") is True, f"{path.name}: {task['name']}"


def test_a_secret_the_site_changes_is_never_written_over_blindly() -> None:
    """A new version names the version it follows: two deployments never both write."""
    read_version, written = read(ROLE / "tasks" / "replace.yml")
    assert "/metadata/" in read_version["ansible.builtin.uri"]["url"]
    follows = written["ansible.builtin.uri"]["body"]["options"]["cas"]
    assert "secrets_versions.json.data.current_version" in follows
    assert written["ansible.builtin.uri"].get("status_code", 200) == 200
