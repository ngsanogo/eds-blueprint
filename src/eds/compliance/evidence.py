"""Evidence runs: the dated record of which proofs passed, on what.

A run is written by the pytest plugin at the end of a test session and read
back by the gate and the audit. It holds test outcomes and nothing else: no
output, no parameters, no data from the system under test.
"""

from __future__ import annotations

import subprocess
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Literal, Self

from pydantic import AwareDatetime, Field, ValidationError, model_validator

from eds.compliance.model import Export, Model, ProofScope, Text


class Outcome(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    SKIPPED = "skipped"


class EvidenceRun(Model):
    schema_version: Literal[1] = 1
    scope: ProofScope
    # What the proofs ran against: "ci", "lab", or a site's name.
    target: Text
    product_version: Text
    # The source revision, with a "-dirty" suffix when the tree had local changes.
    revision: str | None
    started_at: AwareDatetime
    finished_at: AwareDatetime
    # By test function id, as pytest names it; parametrisations are folded.
    outcomes: dict[str, Outcome]
    # What the proofs observed, written up as pieces for the dossier.
    reports: dict[Export, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _ends_after_it_starts(self) -> Self:
        if self.finished_at < self.started_at:
            raise ValueError("finished_at is before started_at")
        return self


class EvidenceError(Exception):
    """An evidence file could not be read as an evidence run."""


def write_run(run: EvidenceRun, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(run.model_dump_json(indent=2) + "\n", encoding="utf-8")


def read_run(path: Path) -> EvidenceRun:
    try:
        return EvidenceRun.model_validate_json(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise EvidenceError(f"{path}: {error.strerror}") from error
    except ValidationError as error:
        raise EvidenceError(
            f"{path}: not an evidence run ({error.error_count()} errors)"
        ) from error


def merge_outcomes(runs: list[EvidenceRun]) -> dict[str, tuple[Outcome, EvidenceRun]]:
    """Each test's outcome with the run it comes from; the most recent run wins."""
    merged: dict[str, tuple[Outcome, EvidenceRun]] = {}
    for run in sorted(runs, key=lambda run: run.finished_at):
        for test, outcome in run.outcomes.items():
            merged[test] = (outcome, run)
    return merged


def fold(outcomes: list[Outcome]) -> Outcome:
    """One outcome for a test function from those of its phases and parametrisations.

    Any failure fails it; it passes only when at least one call passed and
    nothing failed. A function that only ever skipped proves nothing.
    """
    if Outcome.FAILED in outcomes:
        return Outcome.FAILED
    if Outcome.PASSED in outcomes:
        return Outcome.PASSED
    return Outcome.SKIPPED


def source_revision(directory: Path) -> str | None:
    """The git revision of `directory`, or None outside a repository."""

    def git(*arguments: str) -> str | None:
        try:
            done = subprocess.run(  # noqa: S603
                ["git", "-C", str(directory), *arguments],  # noqa: S607
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        return done.stdout.strip() if done.returncode == 0 else None

    revision = git("rev-parse", "HEAD")
    if revision is None:
        return None
    status = git("status", "--porcelain")
    return f"{revision}-dirty" if status else revision


def now() -> datetime:
    return datetime.now().astimezone()
