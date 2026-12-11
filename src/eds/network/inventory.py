"""Reading a site's Ansible inventory, the way Ansible itself reads it."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from eds.network.matrix import FlowMatrix, platform_matrix
from eds.network.topology import Topology, from_inventory

TOOL = "ansible-inventory"


class InventoryError(Exception):
    """The inventory could not be read at all."""


def _tool() -> str:
    beside_python = Path(sys.executable).parent / TOOL
    found = str(beside_python) if beside_python.is_file() else shutil.which(TOOL)
    if found is None:
        raise InventoryError(f"`{TOOL}` was not found: install the deployment tools (ansible-core)")
    return found


def read_inventory(source: Path) -> dict[str, Any]:
    """What `ansible-inventory --list` says of the inventory at `source`."""
    if not source.exists():
        raise InventoryError(f"no inventory at `{source}`")
    # A source Ansible cannot parse is an error, not an empty inventory.
    environment = os.environ | {
        "ANSIBLE_INVENTORY_UNPARSED_FAILED": "true",
        "ANSIBLE_INVENTORY_ANY_UNPARSED_IS_FAILED": "true",
    }
    result = subprocess.run(  # noqa: S603 - a fixed tool, arguments passed as a list
        [_tool(), "--inventory", str(source), "--list"],
        capture_output=True,
        text=True,
        check=False,
        env=environment,
    )
    if result.returncode != 0:
        raise InventoryError(f"`{TOOL}` refused `{source}`:\n{result.stderr.strip()}")
    listed: dict[str, Any] = json.loads(result.stdout)
    return listed


def read_topology(source: Path, matrix: FlowMatrix | None = None) -> Topology:
    """The checked topology of the site whose inventory is at `source`."""
    return from_inventory(read_inventory(source), matrix or platform_matrix())
