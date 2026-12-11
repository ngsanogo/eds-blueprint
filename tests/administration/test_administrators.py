from __future__ import annotations

import json
import re
from ipaddress import ip_network
from pathlib import Path
from typing import Any

import pytest

from eds.administration.administrators import (
    CLIENT,
    DECLARED,
    DEFAULT_HOURS,
    GROUP,
    HOURS,
    LONGEST_HOURS,
    PERMISSIONS,
    PROFILE,
    PROVISIONER,
    AdministrationError,
    administration,
    certificate_hours,
    certificate_template,
    read_administrators,
    sources,
)
from eds.cli import FOUND_PROBLEMS, OK, main
from eds.entitlements.profiles import platform_profiles
from eds.network.matrix import platform_matrix
from eds.network.topology import from_inventory
from tests.support import ADMINISTRATORS, inventory, inventory_file

SITE = inventory(variables={DECLARED: ADMINISTRATORS})
TOPOLOGY = from_inventory(SITE, platform_matrix())


def filled(template: str, user: str = "alice-martin") -> dict[str, Any]:
    """The certificate the authority would make from the template, for a token naming `user`."""
    rendered = template.replace("{{ toJson .Type }}", '"user"').replace(
        "{{ toJson .Token.preferred_username }}", json.dumps(user)
    )
    made: dict[str, Any] = json.loads(rendered)
    return made


def test_a_site_declares_its_administrators_by_the_name_they_sign_in_with() -> None:
    declared = read_administrators(ADMINISTRATORS)
    assert [administrator.name for administrator in declared] == ["alice-martin", "bruno-petit"]
    assert declared[0].email == "alice.martin@example.org"


@pytest.mark.parametrize(
    ("declared", "said"),
    [
        (None, "at least one administrator"),
        ([], "at least one administrator"),
        ([ADMINISTRATORS[0], ADMINISTRATORS[0]], "declared twice"),
        ([ADMINISTRATORS[0] | {"name": "root"}], "belongs to the system"),
        ([ADMINISTRATORS[0] | {"name": "keycloak"}], "belongs to the system"),
        ([ADMINISTRATORS[0] | {"name": "Alice"}], "is not an account name"),
        ([ADMINISTRATORS[0] | {"name": "alice_martin"}], "is not an account name"),
        ([ADMINISTRATORS[0] | {"name": "1alice"}], "is not an account name"),
        ([ADMINISTRATORS[0] | {"name": "a" * 33}], "is not an account name"),
        ([ADMINISTRATORS[0] | {"name": "alice-"}], "is not an account name"),
        ([ADMINISTRATORS[0] | {"email": "alice"}], "email"),
        ([{"name": "alice-martin"}], "given_name"),
        ([ADMINISTRATORS[0] | {"role": "root"}], "role"),
    ],
)
def test_a_declaration_nobody_could_use_is_refused(declared: object, said: str) -> None:
    with pytest.raises(AdministrationError, match=said):
        read_administrators(declared)


def test_every_problem_of_a_declaration_is_said() -> None:
    with pytest.raises(AdministrationError) as refused:
        read_administrators(
            [ADMINISTRATORS[0] | {"name": "root"}, ADMINISTRATORS[1] | {"name": "Bruno"}]
        )
    assert len(refused.value.problems) == 2


def test_a_certificate_lives_a_working_day_at_most() -> None:
    assert certificate_hours(None) == DEFAULT_HOURS == 8
    assert certificate_hours(1) == 1
    assert certificate_hours(LONGEST_HOURS) == LONGEST_HOURS == 12
    for refused in (0, LONGEST_HOURS + 1, 24, True, "8", 8.0):
        with pytest.raises(AdministrationError, match=HOURS):
            certificate_hours(refused)


def test_a_certificate_is_shown_from_the_administrators_workstations_or_the_bastion() -> None:
    allowed = {ip_network(source) for source in sources(TOPOLOGY)}
    assert allowed == {ip_network("192.0.2.1/32"), ip_network("192.0.2.10/32")}
    # Not from a server of any other zone, nor from people's workstations.
    for host in TOPOLOGY.hosts:
        if host.name != "adm":
            assert not any(host.address in network for network in allowed)
    assert not any(ip_network("198.51.100.0/24").overlaps(network) for network in allowed)


def test_a_certificate_names_the_person_who_signed_in_and_nobody_else() -> None:
    certificate = filled(certificate_template(sources(TOPOLOGY)))
    assert certificate["type"] == "user"
    assert certificate["keyId"] == "alice-martin"
    assert certificate["principals"] == ["alice-martin"]
    # Whatever the request asks: the template takes nothing from it.
    assert ".Insecure" not in certificate_template(sources(TOPOLOGY))


def test_a_certificate_opens_a_terminal_and_a_hop_and_nothing_else() -> None:
    certificate = filled(certificate_template(sources(TOPOLOGY)))
    assert (
        set(certificate["extensions"])
        == set(PERMISSIONS)
        == {
            "permit-pty",
            "permit-port-forwarding",
        }
    )
    assert "permit-agent-forwarding" not in certificate["extensions"]
    assert "permit-X11-forwarding" not in certificate["extensions"]
    assert "permit-user-rc" not in certificate["extensions"]
    assert certificate["criticalOptions"] == {"source-address": "192.0.2.1/32,192.0.2.10/32"}


def test_what_the_token_says_is_quoted_before_it_reaches_the_certificate() -> None:
    actions = re.findall(r"{{(.*?)}}", certificate_template(sources(TOPOLOGY)))
    assert actions
    # A name holding quotes stays a name: every value goes through `toJson`.
    assert all(action.strip().startswith("toJson ") for action in actions)


def test_a_certificate_must_be_shown_from_somewhere() -> None:
    with pytest.raises(AdministrationError):
        certificate_template(())


def test_deployment_gets_everything_from_one_definition() -> None:
    access = administration(SITE, TOPOLOGY)
    assert [entry["name"] for entry in access["administrators"]] == ["alice-martin", "bruno-petit"]
    assert (access["group"], access["profile"]) == (GROUP, PROFILE)
    assert (access["provisioner"], access["client"]) == (PROVISIONER, CLIENT)
    assert (access["lifetime"], access["shortest"]) == ("8h", "5m")
    assert access["sources"] == ["192.0.2.1/32", "192.0.2.10/32"]
    assert (access["workstations"], access["bastions"]) == (["192.0.2.1/32"], ["192.0.2.10/32"])
    assert filled(access["template"])["principals"] == ["alice-martin"]


def test_the_administrator_profile_is_a_profile_of_the_platform() -> None:
    assert PROFILE in {profile.id for profile in platform_profiles().profiles}


def test_a_site_whose_hosts_disagree_on_who_administers_them_is_refused() -> None:
    site = inventory(variables={DECLARED: ADMINISTRATORS})
    site["_meta"]["hostvars"]["eds"][DECLARED] = ADMINISTRATORS[:1]
    with pytest.raises(AdministrationError, match=f"the same `{DECLARED}`"):
        administration(site, TOPOLOGY)


def test_a_site_may_shorten_a_certificate_s_life() -> None:
    site = inventory(variables={DECLARED: ADMINISTRATORS, HOURS: 4})
    assert administration(site, TOPOLOGY)["lifetime"] == "4h"


def test_the_command_prints_what_deployment_reads(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    site = inventory_file(tmp_path, variables={DECLARED: ADMINISTRATORS})
    assert main(["administration", "access", "--inventory", str(site)]) == OK
    printed = json.loads(capsys.readouterr().out)
    assert printed["sources"] == ["192.0.2.1/32", "192.0.2.10/32"]
    assert [entry["name"] for entry in printed["administrators"]] == [
        "alice-martin",
        "bruno-petit",
    ]


def test_the_command_says_why_a_site_cannot_be_administered(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    site = inventory_file(tmp_path)
    assert main(["administration", "access", "--inventory", str(site)]) == FOUND_PROBLEMS
    assert "at least one administrator" in capsys.readouterr().err
