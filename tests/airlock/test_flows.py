"""The workspaces zone has no way out except its backup."""

from __future__ import annotations

from eds.network.matrix import platform_matrix


def test_a_workspace_has_no_flow_out_but_its_backup() -> None:
    outbound = {flow.destination for flow in platform_matrix().flows if flow.source == "workspaces"}
    assert outbound == {"backup-storage"}
