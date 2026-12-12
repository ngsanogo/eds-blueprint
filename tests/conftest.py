"""Shared options and fixtures."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest
import yaml

from tests.support import COMPONENTS, FRAMEWORK, RegistryWriter, mixed, organisational, technical

pytest_plugins = ["pytester", "tests.databases"]


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("deployment proofs")
    group.addoption(
        "--inventory",
        type=Path,
        help="Ansible inventory of the deployed site the deployment proofs observe",
    )
    group.addoption(
        "--internet-target",
        action="append",
        default=[],
        metavar="HOST:PORT",
        help="an Internet address no platform host may reach (repeatable)",
    )
    group.addoption(
        "--emergency-certificate",
        type=Path,
        help="an emergency certificate of the administrator's key, to try at the bastion",
    )
    group.addoption(
        "--root",
        type=Path,
        help="the root certificate of the site's authority, as its people's workstations hold it",
    )
    group.addoption(
        "--via",
        action="append",
        default=[],
        metavar="HOST:PORT=ADDRESS:PORT",
        help="where this workstation reaches a service of the site, when not at its own address",
    )


@pytest.fixture
def write_registry(tmp_path: Path) -> RegistryWriter:
    """Write a registry and return its root; defaults to one point of each type."""

    def write(
        points: list[dict[str, Any]] | None = None,
        *,
        framework: dict[str, Any] | None = None,
        components: dict[str, Any] | None = None,
    ) -> Path:
        root = tmp_path / "compliance"
        points_dir = root / "demo" / "points"
        if points_dir.exists():
            shutil.rmtree(points_dir)
        points_dir.mkdir(parents=True)
        selected = [organisational(), technical(), mixed()] if points is None else points
        if framework is None:
            # Only the sections in use, so that a test may write a single point.
            used = {point["section"] for point in selected}
            sections = [section for section in FRAMEWORK["sections"] if section["id"] in used]
            framework = FRAMEWORK | {"sections": sections or FRAMEWORK["sections"]}
        (root / "components.yaml").write_text(
            yaml.safe_dump(components or COMPONENTS, allow_unicode=True), encoding="utf-8"
        )
        (root / "demo" / "framework.yaml").write_text(
            yaml.safe_dump(framework, allow_unicode=True), encoding="utf-8"
        )
        for point in selected:
            (points_dir / f"{point['id']}.yaml").write_text(
                yaml.safe_dump(point, allow_unicode=True), encoding="utf-8"
            )
        return root

    return write
