from __future__ import annotations

from ipaddress import ip_address, ip_network
from itertools import combinations
from typing import Any

import pytest

from eds.network.matrix import TOGETHER, Zone, platform_matrix
from eds.network.topology import TopologyError, from_inventory, resolve
from tests.support import EXTERNALS, SMALL_FORMAT, inventory

MATRIX = platform_matrix()


def problems_of(data: dict[str, Any]) -> list[str]:
    with pytest.raises(TopologyError) as raised:
        from_inventory(data, MATRIX)
    return raised.value.problems


def test_the_small_format_is_accepted() -> None:
    topology = from_inventory(inventory(), MATRIX)
    assert [host.name for host in topology.hosts] == ["adm", "eds", "esp", "nom", "svc"]
    assert topology.host("nom").zones == {Zone.INTAKE, Zone.NOMINATIVE}
    assert topology.host("eds").address == ip_address("192.0.2.13")
    assert [host.name for host in topology.in_zone(Zone.AIRLOCK)] == ["esp"]
    assert topology.externals["package-mirror"].port == 3142


def test_an_unknown_host_is_a_key_error() -> None:
    with pytest.raises(KeyError):
        from_inventory(inventory(), MATRIX).host("absent")


def test_hosts_outside_every_zone_are_not_part_of_the_platform() -> None:
    data = inventory()
    data["hospital"] = {"hosts": ["sih"]}
    data["_meta"]["hostvars"]["sih"] = {"ansible_host": "192.0.2.80"}
    assert "sih" not in [host.name for host in from_inventory(data, MATRIX).hosts]


@pytest.mark.parametrize(
    "pair", [pair for pair in combinations(Zone, 2) if frozenset(pair) not in TOGETHER]
)
def test_two_zones_do_not_share_a_host(pair: tuple[Zone, Zone]) -> None:
    hosts = SMALL_FORMAT | {"mix": ("192.0.2.20", [zone.value for zone in pair])}
    first, second = sorted(pair)
    said = f"`mix` carries `{first}` and `{second}`, which never share a host"
    assert said in problems_of(inventory(hosts))


def test_the_smallest_site_has_five_hosts() -> None:
    """Identities with what makes pseudonyms of them, a project with its way out, the rest alone."""
    assert len(from_inventory(inventory(), MATRIX).hosts) == 5
    # No two of them could be one.
    for one, other in combinations(SMALL_FORMAT, 2):
        (address, held), (_, more) = SMALL_FORMAT[one], SMALL_FORMAT[other]
        fewer = {name: host for name, host in SMALL_FORMAT.items() if name != other}
        assert problems_of(inventory(fewer | {one: (address, [*held, *more])}))


def test_every_zone_needs_a_host() -> None:
    hosts = {name: value for name, value in SMALL_FORMAT.items() if name != "eds"}
    assert "zone `warehouse` has no host" in problems_of(inventory(hosts))


def test_an_empty_inventory_is_refused() -> None:
    assert "no host belongs to a zone group" in problems_of({})


def test_addresses_are_required_valid_and_unique() -> None:
    missing = inventory()
    del missing["_meta"]["hostvars"]["eds"]["eds_blueprint_address"]
    assert "`eds` has no `eds_blueprint_address`" in problems_of(missing)

    invalid = inventory(SMALL_FORMAT | {"eds": ("eds.example", ["warehouse"])})
    assert "`eds`: `eds.example` is not an IP address" in problems_of(invalid)

    shared = inventory(SMALL_FORMAT | {"eds": ("192.0.2.10", ["warehouse"])})
    assert "`eds` and `adm` share the address 192.0.2.10" in problems_of(shared)


def test_externals_must_match_the_matrix() -> None:
    without_dns = {name: value for name, value in EXTERNALS.items() if name != "dns"}
    assert "external `dns` is not declared in `eds_blueprint_externals`" in problems_of(
        inventory(externals=without_dns)
    )

    extra = EXTERNALS | {"backdoor": {"networks": ["192.0.2.200"]}}
    assert "external `backdoor` is not a party of the flow matrix" in problems_of(
        inventory(externals=extra)
    )

    no_port = EXTERNALS | {"package-mirror": {"networks": ["192.0.2.80"]}}
    assert "external `package-mirror` needs a `port`" in problems_of(inventory(externals=no_port))

    fixed_port = EXTERNALS | {"dns": {"networks": ["192.0.2.53"], "port": 5353}}
    assert "external `dns`: the flow matrix fixes its port" in problems_of(
        inventory(externals=fixed_port)
    )

    invalid = EXTERNALS | {"dns": {"networks": []}}
    assert any(
        "external `dns`: networks" in problem
        for problem in problems_of(inventory(externals=invalid))
    )


def test_an_external_never_covers_a_platform_host() -> None:
    wide = EXTERNALS | {"admin-workstations": {"networks": ["192.0.2.0/27"]}}
    (problem,) = problems_of(inventory(externals=wide))
    assert problem == (
        "external `admin-workstations`: 192.0.2.0/27 contains platform host(s) "
        "adm, eds, esp, nom, svc"
    )


def test_hosts_must_agree_on_the_externals() -> None:
    data = inventory()
    data["_meta"]["hostvars"]["svc"]["eds_blueprint_externals"] = {}
    assert "`svc` sees a different `eds_blueprint_externals` than other hosts" in problems_of(data)


def test_parties_resolve_to_networks() -> None:
    topology = from_inventory(inventory(), MATRIX)
    assert resolve("admin", topology) == {"adm": ip_network("192.0.2.10")}
    assert set(resolve("platform", topology)) == set(SMALL_FORMAT)
    assert resolve("dns", topology) == {"dns:192.0.2.53/32": ip_network("192.0.2.53")}
