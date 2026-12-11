"""Builders shared by the tests: registry data, evidence runs, site inventories."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import yaml

from eds.compliance.evidence import EvidenceRun, Outcome
from eds.compliance.model import ProofScope

FRAMEWORK: dict[str, Any] = {
    "id": "demo",
    "title": "Référentiel de démonstration",
    "publisher": "Autorité d'exemple",
    "version": "2021",
    "checklist_url": "https://example.org/check-list.pdf",
    "reference_url": "https://example.org/referentiel.pdf",
    "sections": [
        {"id": "1", "title": "Gouvernance"},
        {"id": "2", "title": "Sécurité"},
    ],
}
COMPONENTS: dict[str, Any] = {
    "components": [
        {"id": "document-kit", "label": "Kit documentaire", "phase": 6},
        {"id": "network", "label": "Filtrage réseau", "phase": 1},
    ]
}


def technical(point_id: str = "SEC-1", row: int = 2, **overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": point_id,
        "row": row,
        "section": "2",
        "title": "Filtrage des flux",
        "criterion": "Seuls les flux déclarés sont ouverts.",
        "checklist_page": 14,
        "allows_na": False,
        "type": "technical",
        "component": "network",
        "phase": 1,
        "response": "Chaque hôte applique un pare-feu en refus par défaut.",
        "proofs": [
            {
                "id": "undeclared-flow-dropped",
                "scope": "product",
                "claim": "Un flux non déclaré est rejeté.",
                "test": "tests/test_network.py::test_undeclared_flow_is_dropped",
            }
        ],
    }
    return data | overrides


def organisational(point_id: str = "1.1", row: int = 1, **overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": point_id,
        "row": row,
        "section": "1",
        "title": "Gouvernance",
        "criterion": "Une gouvernance encadre l'entrepôt.",
        "checklist_page": 4,
        "allows_na": False,
        "type": "organisational",
        "component": "document-kit",
        "phase": 6,
        "response": "L'établissement fournit la décision instituant la gouvernance.",
        "evidence": [{"kind": "site-document", "description": "Décision de gouvernance"}],
    }
    return data | overrides


def mixed(point_id: str = "SEC-2", row: int = 3, **overrides: Any) -> dict[str, Any]:
    data = technical(point_id, row) | {
        "type": "mixed",
        "evidence": [{"kind": "site-attestation", "description": "Relecture signée"}],
    }
    return data | overrides


type RegistryWriter = Callable[..., Path]

STARTED = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)


def evidence_run(
    outcomes: dict[str, Outcome],
    *,
    scope: ProofScope = ProofScope.PRODUCT,
    finished_after: timedelta = timedelta(minutes=5),
) -> EvidenceRun:
    return EvidenceRun(
        scope=scope,
        target="ci" if scope is ProofScope.PRODUCT else "lab",
        product_version="0.1.0",
        revision="0123abc",
        started_at=STARTED,
        finished_at=STARTED + finished_after,
        outcomes=outcomes,
    )


EXTERNALS: dict[str, Any] = {
    "admin-workstations": {"networks": ["192.0.2.1"]},
    "backup-storage": {"networks": ["192.0.2.22"], "port": 22},
    "directory": {"networks": ["192.0.2.89"], "port": 636},
    "dns": {"networks": ["192.0.2.53"]},
    "ntp": {"networks": ["192.0.2.123"]},
    "package-mirror": {"networks": ["192.0.2.80"], "port": 3142},
    "workstations": {"networks": ["198.51.100.0/24"]},
}
# The smallest format: five hosts for seven zones.
SMALL_FORMAT: dict[str, tuple[str, list[str]]] = {
    "adm": ("192.0.2.10", ["admin"]),
    "svc": ("192.0.2.11", ["services"]),
    "nom": ("192.0.2.12", ["intake", "nominative"]),
    "eds": ("192.0.2.13", ["warehouse"]),
    "esp": ("192.0.2.14", ["workspaces", "airlock"]),
}


# The administrators a site declares, made up.
ADMINISTRATORS: list[dict[str, str]] = [
    {
        "name": "alice-martin",
        "given_name": "Alice",
        "family_name": "Martin",
        "email": "alice.martin@example.org",
    },
    {
        "name": "bruno-petit",
        "given_name": "Bruno",
        "family_name": "Petit",
        "email": "bruno.petit@example.org",
    },
]


# The establishment's directory a site declares, made up.
DIRECTORY: dict[str, Any] = {
    "kind": "active-directory",
    "servers": ["ldaps://192.0.2.89", "ldaps://directory.example.org:636"],
    "people": "OU=People,DC=example,DC=org",
    "reader": "CN=platform-reader,OU=Services,DC=example,DC=org",
    "only": "(memberOf=CN=platform-users,OU=Groups,DC=example,DC=org)",
}


def inventory(
    hosts: dict[str, tuple[str, list[str]]] | None = None,
    externals: dict[str, Any] | None = None,
    variables: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """What `ansible-inventory --list` prints for a site."""
    hosts = SMALL_FORMAT if hosts is None else hosts
    shared = EXTERNALS if externals is None else externals
    data: dict[str, Any] = {
        "_meta": {
            "hostvars": {
                name: {
                    "eds_blueprint_address": address,
                    "eds_blueprint_externals": shared,
                    **(variables or {}),
                }
                for name, (address, _) in hosts.items()
            }
        }
    }
    for name, (_, zones) in hosts.items():
        for zone in zones:
            data.setdefault(zone, {"hosts": []})["hosts"].append(name)
    return data


def inventory_file(
    directory: Path,
    hosts: dict[str, tuple[str, list[str]]] | None = None,
    variables: dict[str, Any] | None = None,
) -> Path:
    """The same site as `inventory()`, as the YAML file a site would write."""
    hosts = SMALL_FORMAT if hosts is None else hosts
    children: dict[str, Any] = {}
    for name, (address, zones) in hosts.items():
        for zone in zones:
            children.setdefault(zone, {"hosts": {}})["hosts"][name] = {
                "eds_blueprint_address": address
            }
    path = directory / "hosts.yml"
    path.write_text(
        yaml.safe_dump(
            {
                "all": {
                    "vars": {"eds_blueprint_externals": EXTERNALS, **(variables or {})},
                    "children": children,
                }
            }
        ),
        encoding="utf-8",
    )
    return path
