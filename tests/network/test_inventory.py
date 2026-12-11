from __future__ import annotations

import sys
from pathlib import Path

import pytest

from eds.network.inventory import InventoryError, read_inventory, read_topology
from eds.network.matrix import Zone, platform_matrix
from eds.network.topology import from_inventory
from tests.support import inventory, inventory_file

LAB = Path(__file__).parents[2] / "deploy" / "inventories" / "lab"


def test_an_inventory_is_read_the_way_ansible_reads_it(tmp_path: Path) -> None:
    read = read_topology(inventory_file(tmp_path))
    assert read == from_inventory(inventory(), platform_matrix())


def test_the_lab_inventory_is_the_smallest_format() -> None:
    lab = read_topology(LAB)
    assert {host.name: sorted(zone.value for zone in host.zones) for host in lab.hosts} == {
        "adm": ["admin"],
        "svc": ["services"],
        "nom": ["intake", "nominative"],
        "eds": ["warehouse"],
        "esp": ["airlock", "workspaces"],
    }
    assert [host.name for host in lab.in_zone(Zone.ADMIN)] == ["adm"]
    # Machines beside the platform are in the inventory without being part of it.
    assert "site" in read_inventory(LAB)["witnesses"]["hosts"]


def test_a_missing_inventory_is_refused(tmp_path: Path) -> None:
    with pytest.raises(InventoryError, match="no inventory at"):
        read_inventory(tmp_path / "absent")


def test_an_inventory_ansible_cannot_parse_is_refused(tmp_path: Path) -> None:
    broken = tmp_path / "hosts.yml"
    broken.write_text("all: [unclosed", encoding="utf-8")
    with pytest.raises(InventoryError, match="`ansible-inventory` refused"):
        read_inventory(broken)


def test_the_deployment_tools_are_required(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "executable", str(tmp_path / "python"))
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(InventoryError, match="`ansible-inventory` was not found"):
        read_inventory(inventory_file(tmp_path))


def test_the_tool_is_found_on_the_path_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    beside_python = str(Path(sys.executable).parent)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "python"))
    monkeypatch.setenv("PATH", beside_python, prepend=":")
    assert read_inventory(inventory_file(tmp_path))["warehouse"]["hosts"] == ["eds"]
