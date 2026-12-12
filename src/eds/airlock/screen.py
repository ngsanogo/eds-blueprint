"""What an export is refused for, before anyone may let it out.

The checks name a reason. They do not establish that a file is anonymous.
"""

from __future__ import annotations

import csv
import io
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

# A column that names a person, a stay, or a way to write to them.
IDENTIFIERS = frozenset(
    {
        "nir",
        "nom",
        "prenom",
        "nom_naissance",
        "email",
        "mail",
        "telephone",
        "address",
        "adresse",
        "patient",
        "name",
        "given_name",
        "family_name",
        "date_naissance",
        "birth_date",
    }
)
# A column that is one row of one person or one stay, rather than an aggregate.
ROW_KEYS = frozenset(
    {
        "person_id",
        "patient_id",
        "ipp",
        "iep",
        "stay_id",
        "visit_occurrence_id",
        "pseudonym",
        "pseudo",
    }
)
COUNTS = frozenset({"effectif", "effectifs", "n", "count", "counts"})
# What a file may hold, and how many rows. Beyond that, it is refused whole.
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_NIR = re.compile(r"^\d{15}$")
LARGEST_BYTES = 1_000_000
LARGEST_ROWS = 100_000
THRESHOLD = 10
K = 10


class ScreenError(Exception):
    """The file cannot be read as a table. `code` is SIZE."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Report:
    """The outcome and the reasons, without a cell of the file."""

    outcome: str
    reasons: tuple[str, ...]
    rows: int
    classes_checked: bool

    def text(self) -> str:
        refused = ", ".join(self.reasons) if self.reasons else "aucun"
        classes = "oui" if self.classes_checked else "non"
        return (
            f"lignes: {self.rows}\n"
            f"résultat: {self.outcome}\n"
            f"refus: {refused}\n"
            f"classes: {classes}\n"
            "Ces contrôles ne suffisent pas à établir que le fichier est anonyme.\n"
        )


def _cell(row: Sequence[str], index: int) -> str:
    if index >= len(row):
        return ""
    return row[index].strip()


def _table(payload: str) -> list[list[str]]:
    """Rows of a simple table. A semicolon-separated sheet is not one column."""
    first = payload.splitlines()[0] if payload else ""
    delimiter = ";" if first.count(";") > first.count(",") else ","
    return list(csv.reader(io.StringIO(payload), delimiter=delimiter))


def _weight(row: Sequence[str], counted: Sequence[int]) -> int:
    if not counted:
        return 1
    total = 0
    for index in counted:
        text = _cell(row, index)
        if text.isdigit():
            total += int(text)
    return total


def screen(
    payload: str,
    *,
    threshold: int = THRESHOLD,
    k: int = K,
    quasi: Sequence[str] = (),
) -> Report:
    """Refuses an identifier, an individual line, a small count, or a small class."""
    if threshold < 2 or k < 2:
        raise ValueError("the threshold and k are at least 2")
    raw = payload.encode("utf-8")
    if len(raw) > LARGEST_BYTES:
        raise ScreenError("SIZE")
    rows = _table(payload)
    if len(rows) > LARGEST_ROWS + 1:
        raise ScreenError("SIZE")
    if not rows:
        return Report("pass", (), 0, False)
    header = [name.strip().casefold() for name in rows[0]]
    body = rows[1:]
    reasons: list[str] = []
    cells = [cell.strip() for row in rows for cell in row]
    if any(name in IDENTIFIERS for name in header) or any(
        _EMAIL.match(cell) or _NIR.match(cell) for cell in cells
    ):
        reasons.append("ID")
    if any(name in ROW_KEYS for name in header):
        reasons.append("ROW")
    counted = [index for index, name in enumerate(header) if name in COUNTS]
    if any(
        _cell(row, index).isdigit() and 0 < int(_cell(row, index)) < threshold
        for row in body
        for index in counted
    ):
        reasons.append("SMALL")
    classes_checked = False
    if quasi:
        classes_checked = True
        missing = [name for name in quasi if name.casefold() not in header]
        if missing:
            reasons.append("CLASS")
        else:
            indexes = [header.index(name.casefold()) for name in quasi]
            classes: Counter[tuple[str, ...]] = Counter()
            for row in body:
                classes[tuple(_cell(row, index) for index in indexes)] += _weight(row, counted)
            if any(0 < size < k for size in classes.values()):
                reasons.append("CLASS")
    outcome = "fail" if reasons else "pass"
    return Report(outcome, tuple(reasons), len(body), classes_checked)
