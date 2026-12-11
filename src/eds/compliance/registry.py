"""Loading and cross-checking the compliance registry.

Layout, under the registry root (``compliance/`` in the repository)::

    components.yaml              the components a point can be assigned to
    <framework>/framework.yaml   the check-list's identity and sections
    <framework>/points/<id>.yaml one file per check-list point

Loading reports every problem at once, so that a reviewer fixes a registry in
one pass instead of one error at a time.
"""

from __future__ import annotations

import ast
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from eds.compliance.model import Component, Framework, Model, Point

DEFAULT_FRAMEWORK = "cnil-eds"


class RegistryError(Exception):
    """The registry is unusable; `problems` lists every reason found."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("\n".join(problems))
        self.problems = problems


@dataclass(frozen=True)
class Registry:
    framework: Framework
    components: dict[str, Component]
    points: tuple[Point, ...]  # in check-list order

    def point(self, point_id: str) -> Point:
        for point in self.points:
            if point.id == point_id:
                return point
        raise KeyError(point_id)


def _read_yaml(path: Path, problems: list[str]) -> Any:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as error:
        problems.append(f"{path}: {error.strerror}")
    except yaml.YAMLError as error:
        problems.append(f"{path}: invalid YAML: {error}")
    return None


def _describe(error: ValidationError) -> list[str]:
    lines = []
    for item in error.errors():
        where = ".".join(str(part) for part in item["loc"])
        lines.append(f"{where}: {item['msg']}" if where else item["msg"])
    return lines


def _parse[M: Model](model: type[M], data: Any, path: Path, problems: list[str]) -> M | None:
    try:
        return model.model_validate(data)
    except ValidationError as error:
        problems.extend(f"{path}: {line}" for line in _describe(error))
        return None


def _load_components(path: Path, problems: list[str]) -> dict[str, Component]:
    data = _read_yaml(path, problems)
    if data is None:
        return {}
    entries = data.get("components") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        problems.append(f"{path}: expected a `components` list")
        return {}
    components: dict[str, Component] = {}
    for entry in entries:
        component = _parse(Component, entry, path, problems)
        if component is None:
            continue
        if component.id in components:
            problems.append(f"{path}: component `{component.id}` is defined twice")
        components[component.id] = component
    return components


def _load_points(directory: Path, problems: list[str]) -> list[Point]:
    points = []
    for path in sorted(directory.glob("*.yaml")):
        data = _read_yaml(path, problems)
        if data is None:
            continue
        point = _parse(Point, data, path, problems)
        if point is None:
            continue
        if point.id != path.stem:
            problems.append(f"{path}: file name does not match the point id `{point.id}`")
        points.append(point)
    return points


def _cross_check(
    framework: Framework,
    components: dict[str, Component],
    points: list[Point],
    problems: list[str],
) -> None:
    section_ids = {section.id for section in framework.sections}
    for point in points:
        if point.section not in section_ids:
            problems.append(f"{point.id}: unknown section `{point.section}`")
        if point.component not in components:
            problems.append(f"{point.id}: unknown component `{point.component}`")

    for row, count in sorted(Counter(point.row for point in points).items()):
        if count > 1:
            problems.append(f"row {row} is used by {count} points")
    rows = {point.row for point in points}
    missing = sorted(set(range(1, len(points) + 1)) - rows)
    if missing:
        problems.append(f"rows are not contiguous from 1: missing {missing}")

    # The check-list is read section by section: rows must follow that order.
    section_rank = {section.id: rank for rank, section in enumerate(framework.sections)}
    previous: Point | None = None
    for point in sorted(points, key=lambda point: point.row):
        rank = section_rank.get(point.section)
        if rank is None:
            continue
        if previous is not None and rank < section_rank[previous.section]:
            problems.append(
                f"{point.id}: row {point.row} comes after `{previous.id}` "
                "but its section comes before"
            )
        previous = point

    used_sections = {point.section for point in points}
    for section in framework.sections:
        if section.id not in used_sections:
            problems.append(f"section `{section.id}` has no point")


def load_registry(root: Path, framework: str = DEFAULT_FRAMEWORK) -> Registry:
    """Load the registry under `root`, or raise `RegistryError` with every problem."""
    problems: list[str] = []
    framework_dir = root / framework
    if not framework_dir.is_dir():
        raise RegistryError([f"{framework_dir}: no such framework directory"])

    components = _load_components(root / "components.yaml", problems)
    framework_path = framework_dir / "framework.yaml"
    framework_data = _read_yaml(framework_path, problems)
    loaded = (
        _parse(Framework, framework_data, framework_path, problems)
        if framework_data is not None
        else None
    )
    points = _load_points(framework_dir / "points", problems)
    if not points:
        problems.append(f"{framework_dir / 'points'}: no point found")

    if loaded is not None:
        _cross_check(loaded, components, points, problems)
    if problems or loaded is None:
        raise RegistryError(problems)
    return Registry(
        framework=loaded,
        components=components,
        points=tuple(sorted(points, key=lambda point: point.row)),
    )


def _defined_tests(path: Path) -> set[str]:
    """The test ids a test file defines: `function` and `Class::method`."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            found.add(node.name)
        elif isinstance(node, ast.ClassDef):
            for member in node.body:
                if isinstance(member, ast.FunctionDef | ast.AsyncFunctionDef):
                    found.add(f"{node.name}::{member.name}")
    return found


def check_test_references(registry: Registry, project_root: Path) -> list[str]:
    """Problems with the tests the registry names: a missing file or function."""
    problems = []
    defined: dict[Path, set[str] | None] = {}
    for point in registry.points:
        for proof in point.proofs:
            if proof.test is None:
                continue
            file_part, _, test_part = proof.test.partition("::")
            path = project_root / file_part
            if path not in defined:
                try:
                    defined[path] = _defined_tests(path)
                except (OSError, SyntaxError):
                    defined[path] = None
            tests = defined[path]
            if tests is None:
                problems.append(f"{point.id}/{proof.id}: cannot read test file `{file_part}`")
            elif test_part not in tests:
                problems.append(f"{point.id}/{proof.id}: `{proof.test}` is not defined")
    return problems
