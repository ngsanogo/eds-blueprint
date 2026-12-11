"""How the identity provider reads the establishment's directory (ADR 17)."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest

from eds.cli import CANNOT_RUN, FOUND_PROBLEMS, OK, main
from eds.identity.directory import (
    ATTRIBUTE_MAPPERS,
    DECLARED,
    Directory,
    DirectoryError,
    Kind,
    client_suites,
    component,
    component_drift,
    describe,
    read_directory,
    vault_file,
)
from eds.identity.realm import REALM
from eds.network.matrix import platform_matrix
from eds.network.topology import Topology, from_inventory
from eds.pki.policy import TLS12_SUITES, TLS13_SUITES
from tests.support import DIRECTORY, inventory, inventory_file


def _topology() -> Topology:
    return from_inventory(inventory(variables={DECLARED: DIRECTORY}), platform_matrix())


def _settings(declared: dict[str, Any]) -> dict[str, str]:
    held = component(read_directory(declared, _topology()))["config"]
    assert all(isinstance(value, list) and len(value) == 1 for value in held.values())
    return {name: value[0] for name, value in held.items()}


def test_the_provider_reads_the_directory_and_never_writes_there() -> None:
    settings = _settings(DIRECTORY)
    assert settings["editMode"] == "READ_ONLY"
    assert settings["syncRegistrations"] == "false"
    assert settings["validatePasswordPolicy"] == "false"
    assert settings["usePasswordModifyExtendedOp"] == "false"
    # Over TLS, with the directory's certificate checked against the site's root.
    assert settings["connectionUrl"] == "ldaps://192.0.2.89 ldaps://directory.example.org:636"
    assert settings["startTls"] == "false"
    assert settings["useTruststoreSpi"] == "always"
    assert settings["authType"] == "simple"


def test_people_are_copied_one_by_one_and_checked_each_time() -> None:
    settings = _settings(DIRECTORY)
    assert settings["importEnabled"] == "true"  # a second factor and profiles live on the copy
    assert settings["fullSyncPeriod"] == settings["changedSyncPeriod"] == "-1"
    assert settings["cachePolicy"] == "NO_CACHE"
    assert settings["removeInvalidUsersEnabled"] == "true"
    assert settings["customUserSearchFilter"] == DIRECTORY["only"]
    # Waits on the directory are bounded.
    assert 0 < int(settings["connectionTimeout"]) <= int(settings["readTimeout"]) <= 30_000


def test_the_component_holds_a_reference_to_the_password_never_the_password() -> None:
    settings = _settings(DIRECTORY)
    assert settings["bindCredential"] == "${vault.directory}"
    assert settings["bindDn"] == DIRECTORY["reader"]
    assert vault_file(REALM) == "eds-blueprint_directory"
    # The provider's vault doubles the underscores of a realm or a key.
    assert vault_file("a_b", "c_d") == "a__b_c__d"


@pytest.mark.parametrize(
    ("kind", "username", "identifier"),
    [(Kind.ACTIVE_DIRECTORY, "sAMAccountName", "objectGUID"), (Kind.OTHER, "uid", "entryUUID")],
)
def test_each_kind_of_directory_names_people_its_own_way(
    kind: Kind, username: str, identifier: str
) -> None:
    settings = _settings(DIRECTORY | {"kind": kind.value})
    assert settings["usernameLDAPAttribute"] == username
    assert settings["uuidLDAPAttribute"] == identifier


def test_a_directory_without_a_filter_lets_every_entry_of_its_people_in() -> None:
    declared = {key: value for key, value in DIRECTORY.items() if key != "only"}
    assert _settings(declared)["customUserSearchFilter"] == ""


@pytest.mark.parametrize(
    ("change", "said"),
    [
        ({"servers": ["ldap://192.0.2.89"]}, "is not reached over TLS"),
        ({"servers": ["ldaps://192.0.2.89:389"]}, "the flow `directory` goes to port 636"),
        ({"servers": ["ldaps://198.51.100.7"]}, "outside the networks declared for `directory`"),
        ({"servers": ["ldaps://192.0.2.89/dc=example"]}, "names more than a server"),
        ({"servers": ["ldaps://192.0.2.89:70000"]}, "has no valid port"),
        ({"servers": []}, "servers"),
        ({"people": "people"}, "is not a distinguished name"),
        ({"reader": ""}, "is not a distinguished name"),
        ({"only": "employeeType=platform"}, "is not an LDAP filter"),
        ({"kind": "novell"}, "kind"),
    ],
)
def test_a_declaration_the_provider_could_not_use_is_refused(
    change: dict[str, Any], said: str
) -> None:
    with pytest.raises(DirectoryError) as refused:
        read_directory(DIRECTORY | change, _topology())
    assert any(said in problem for problem in refused.value.problems), refused.value.problems


def test_a_site_must_declare_its_directory() -> None:
    with pytest.raises(DirectoryError) as refused:
        read_directory(None, _topology())
    assert DECLARED in refused.value.problems[0]


def test_every_host_must_see_the_same_directory() -> None:
    site = inventory(variables={DECLARED: DIRECTORY})
    site["_meta"]["hostvars"]["eds"][DECLARED] = DIRECTORY | {"people": "OU=Other,DC=example"}
    with pytest.raises(DirectoryError, match="every host"):
        describe(site, _topology(), REALM)


def test_drift_is_what_differs_from_the_declaration() -> None:
    wanted = component(Directory.model_validate(DIRECTORY))
    assert component_drift(wanted, wanted) == []
    # The provider shows a component's secret as a mask: that is not a difference.
    masked = json.loads(json.dumps(wanted))
    masked["config"]["bindCredential"] = ["**********"]
    assert component_drift(wanted, masked) == []
    changed = json.loads(json.dumps(wanted))
    changed["config"]["editMode"] = ["WRITABLE"]
    changed["config"]["bindCredential"] = ["a password typed in"]
    del changed["config"]["importEnabled"]
    assert sorted(component_drift(wanted, changed)) == [
        "bindCredential",
        "editMode",
        "importEnabled",
    ]
    assert component_drift(wanted, {}) == ["providerId", "providerType", *wanted["config"]]


def test_no_mapper_kept_may_hand_out_a_group_or_a_role() -> None:
    """Deployment keeps the mappers named here and removes every other (`directory.yml`)."""
    handing_out = {
        "group-ldap-mapper",
        "role-ldap-mapper",
        "hardcoded-ldap-role-mapper",
        "hardcoded-ldap-group-mapper",
    }
    assert not handing_out & ATTRIBUTE_MAPPERS
    assert "user-attribute-ldap-mapper" in ATTRIBUTE_MAPPERS
    assert describe(inventory(variables={DECLARED: DIRECTORY}), _topology(), REALM)[
        "attribute_mappers"
    ] == sorted(ATTRIBUTE_MAPPERS)


def test_the_provider_offers_a_server_the_policys_suites_and_no_other() -> None:
    assert set(client_suites()) == TLS13_SUITES | set(TLS12_SUITES)


def test_the_commands_describe_the_directory_and_its_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    site = inventory_file(tmp_path, variables={DECLARED: DIRECTORY})
    assert main(["identity", "directory", "--inventory", str(site)]) == OK
    described = json.loads(capsys.readouterr().out)
    assert described["vault_file"] == "eds-blueprint_directory"
    assert described["component"]["config"]["bindDn"] == [DIRECTORY["reader"]]
    assert described["component"]["config"]["bindCredential"] == ["${vault.directory}"]

    held = described["component"] | {
        "config": described["component"]["config"] | {"enabled": ["false"]}
    }
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(held)))
    assert main(["identity", "directory-drift", "--inventory", str(site)]) == OK
    assert json.loads(capsys.readouterr().out) == ["enabled"]


def test_the_command_says_why_a_declaration_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    site = inventory_file(tmp_path, variables={DECLARED: DIRECTORY | {"servers": ["ldap://x"]}})
    assert main(["identity", "directory", "--inventory", str(site)]) == FOUND_PROBLEMS
    assert "is not reached over TLS" in capsys.readouterr().err


def test_the_drift_command_refuses_what_is_not_a_component(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    site = inventory_file(tmp_path, variables={DECLARED: DIRECTORY})
    monkeypatch.setattr("sys.stdin", io.StringIO("not json"))
    assert main(["identity", "directory-drift", "--inventory", str(site)]) == CANNOT_RUN
    assert "is not the provider's JSON representation" in capsys.readouterr().err
