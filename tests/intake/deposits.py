"""Made-up deposits for the tests, and the ways a source can get one wrong."""

from __future__ import annotations

import csv
import hashlib
import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from eds.intake.deposit import MANIFEST, CheckedDeposit, Rule, check_deposit
from eds.intake.dictionary import Dictionary, platform_dictionary
from eds.intake.example import SOURCES, example_catalogue, write_example
from eds.intake.sources import load_catalogue

EXTRACTED = datetime(2026, 11, 30, 22, tzinfo=UTC)
CHECKED = datetime(2026, 12, 1, 6, tzinfo=UTC)
Rows = list[dict[str, str]]


class Deposit:
    """A made-up deposit on disk, that a test alters and seals again."""

    def __init__(self, out: Path, *, patients: int = 6, seed: int = 1) -> None:
        self.out = out
        self.dictionary: Dictionary = platform_dictionary()
        self.folder = write_example(
            out, self.dictionary, patients=patients, seed=seed, extracted_at=EXTRACTED
        )
        self.catalogue: dict[str, Any] = example_catalogue(self.dictionary)

    @property
    def source(self) -> dict[str, Any]:
        """What the catalogue says of the deposit's source, for a test to change."""
        declared: dict[str, Any] = self.catalogue["sources"][0]
        return declared

    def file(self, table: str) -> Path:
        return self.folder / f"{table}.csv"

    def rows(self, table: str) -> Rows:
        with self.file(table).open(encoding="utf-8", newline="") as file:
            return list(csv.DictReader(file))

    def write(self, table: str, rows: Rows, fields: list[str] | None = None) -> None:
        with self.file(table).open("w", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, fields or list(self.dictionary.by_id[table].by_id))
            writer.writeheader()
            writer.writerows(rows)
        self.seal(table, len(rows))

    def change(self, table: str, change: Callable[[Rows], object]) -> None:
        rows = self.rows(table)
        change(rows)
        self.write(table, rows)

    def seal(self, table: str, rows: int) -> None:
        """Declares the file as it now is, as a source that made it so would."""
        digest = hashlib.sha256(self.file(table).read_bytes()).hexdigest()
        self.manifest(lambda said: said["tables"].update({table: {"rows": rows, "sha256": digest}}))

    def manifest(self, change: Callable[[dict[str, Any]], object]) -> None:
        path = self.folder / MANIFEST
        said = json.loads(path.read_text(encoding="utf-8"))
        change(said)
        path.write_text(json.dumps(said), encoding="utf-8")

    def check(self, at: datetime = CHECKED) -> CheckedDeposit:
        sources = self.out / SOURCES
        sources.write_text(yaml.safe_dump(self.catalogue), encoding="utf-8")
        return check_deposit(
            self.folder, self.dictionary, load_catalogue(sources, self.dictionary), at
        )

    def refused_for(self, at: datetime = CHECKED) -> set[Rule]:
        return {refusal.rule for refusal in self.check(at).report.refusals}

    def faults(self) -> set[tuple[str, str | None, Rule]]:
        return {(f.table, f.field, f.rule) for f in self.check().report.faults}
