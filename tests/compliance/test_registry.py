from __future__ import annotations

from pathlib import Path

import pytest

from eds.compliance.registry import RegistryError, check_test_references, load_registry
from tests.support import (
    COMPONENTS,
    FRAMEWORK,
    RegistryWriter,
    mixed,
    organisational,
    planned,
    technical,
)


def problems_of(root: Path) -> list[str]:
    with pytest.raises(RegistryError) as raised:
        load_registry(root, "demo")
    return raised.value.problems


def test_points_come_back_in_checklist_order(write_registry: RegistryWriter) -> None:
    registry = load_registry(write_registry(), "demo")
    assert [point.id for point in registry.points] == ["1.1", "SEC-1", "SEC-2"]
    assert registry.point("SEC-1").component == "network"
    assert registry.framework.id == "demo"


def test_a_point_written_as_delivered_without_its_tests_is_reported(
    write_registry: RegistryWriter,
) -> None:
    overstated = planned(technical()) | {
        "state": "delivered",
        "response": "Une purge supprime toute donnée échue.",
    }
    problems = problems_of(write_registry([organisational(), overstated]))
    assert any(
        "SEC-1.yaml" in problem
        and "state is `delivered` but the proofs show `planned`: 0 of 1 proofs name a test"
        in problem
        for problem in problems
    )


def test_an_unknown_point_is_a_key_error(write_registry: RegistryWriter) -> None:
    registry = load_registry(write_registry(), "demo")
    with pytest.raises(KeyError):
        registry.point("nope")


def test_a_missing_framework_is_reported(write_registry: RegistryWriter) -> None:
    root = write_registry()
    with pytest.raises(RegistryError, match="no such framework directory"):
        load_registry(root, "absent")


def test_every_problem_is_reported_at_once(write_registry: RegistryWriter) -> None:
    root = write_registry(
        [
            organisational(),
            technical(component="unknown-component"),
            mixed(section="9"),
            technical("SEC-3", row=3),  # same row as the mixed point
        ]
    )
    problems = problems_of(root)
    assert "SEC-1: unknown component `unknown-component`" in problems
    assert "SEC-2: unknown section `9`" in problems
    assert "row 3 is used by 2 points" in problems
    assert "rows are not contiguous from 1: missing [4]" in problems


def test_file_name_must_match_the_point_id(write_registry: RegistryWriter) -> None:
    root = write_registry()
    points = root / "demo" / "points"
    (points / "SEC-1.yaml").rename(points / "SEC-9.yaml")
    assert any("does not match the point id `SEC-1`" in problem for problem in problems_of(root))


def test_invalid_point_is_reported_with_its_file_and_field(
    write_registry: RegistryWriter,
) -> None:
    root = write_registry([organisational(), technical(phase=12)])
    (problem,) = [problem for problem in problems_of(root) if "SEC-1.yaml" in problem]
    assert "phase" in problem


def test_invalid_yaml_is_reported(write_registry: RegistryWriter) -> None:
    root = write_registry()
    (root / "demo" / "points" / "SEC-1.yaml").write_text("id: [unclosed", encoding="utf-8")
    assert any("invalid YAML" in problem for problem in problems_of(root))


def test_rows_follow_the_order_of_sections(write_registry: RegistryWriter) -> None:
    root = write_registry([organisational(row=2), technical(row=1)])
    assert any("its section comes before" in problem for problem in problems_of(root))


def test_a_section_without_point_is_reported(write_registry: RegistryWriter) -> None:
    root = write_registry([organisational()], framework=FRAMEWORK)
    assert "section `2` has no point" in problems_of(root)


def test_an_empty_registry_is_reported(write_registry: RegistryWriter) -> None:
    root = write_registry([])
    assert any("no point found" in problem for problem in problems_of(root))


def test_components_file_must_hold_a_list(write_registry: RegistryWriter) -> None:
    root = write_registry()
    (root / "components.yaml").write_text("components: nope", encoding="utf-8")
    assert any("expected a `components` list" in problem for problem in problems_of(root))


def test_a_component_defined_twice_is_reported(write_registry: RegistryWriter) -> None:
    twice = {"components": COMPONENTS["components"] + COMPONENTS["components"][:1]}
    root = write_registry(components=twice)
    assert any("`document-kit` is defined twice" in problem for problem in problems_of(root))


def test_a_missing_components_file_is_reported(write_registry: RegistryWriter) -> None:
    root = write_registry()
    (root / "components.yaml").unlink()
    assert any("components.yaml" in problem for problem in problems_of(root))


def test_an_invalid_framework_is_reported(write_registry: RegistryWriter) -> None:
    root = write_registry()
    (root / "demo" / "framework.yaml").write_text("id: demo", encoding="utf-8")
    assert any("framework.yaml" in problem for problem in problems_of(root))


class TestTestReferences:
    def test_existing_functions_and_methods_are_accepted(
        self, write_registry: RegistryWriter, tmp_path: Path
    ) -> None:
        in_class = "tests/test_network.py::TestFlows::test_declared_flow_is_open"
        proofs = [
            technical()["proofs"][0],
            {
                "id": "declared-flow-open",
                "scope": "product",
                "claim": "Un flux déclaré est joignable.",
                "test": in_class,
            },
        ]
        root = write_registry([organisational(), technical(proofs=proofs)])
        (tmp_path / "tests").mkdir()
        (tmp_path / "tests" / "test_network.py").write_text(
            "def test_undeclared_flow_is_dropped(): ...\n"
            "class TestFlows:\n"
            "    def test_declared_flow_is_open(self): ...\n",
            encoding="utf-8",
        )
        assert check_test_references(load_registry(root, "demo"), tmp_path) == []

    def test_a_missing_file_is_reported(
        self, write_registry: RegistryWriter, tmp_path: Path
    ) -> None:
        registry = load_registry(write_registry([organisational(), technical()]), "demo")
        assert check_test_references(registry, tmp_path) == [
            "SEC-1/undeclared-flow-dropped: cannot read test file `tests/test_network.py`"
        ]

    def test_a_missing_function_is_reported(
        self, write_registry: RegistryWriter, tmp_path: Path
    ) -> None:
        registry = load_registry(write_registry([organisational(), technical()]), "demo")
        (tmp_path / "tests").mkdir()
        (tmp_path / "tests" / "test_network.py").write_text(
            "def test_renamed(): ...\n", encoding="utf-8"
        )
        (problem,) = check_test_references(registry, tmp_path)
        assert problem.endswith("::test_undeclared_flow_is_dropped` is not defined")

    def test_planned_proofs_are_not_checked(
        self, write_registry: RegistryWriter, tmp_path: Path
    ) -> None:
        root = write_registry([organisational(), planned(technical())])
        assert check_test_references(load_registry(root, "demo"), tmp_path) == []
