"""Evidence runs: the dated record of which proofs passed, on what.

A run is written by the pytest plugin at the end of a test session and read
back by the gate and the audit. It holds test outcomes and nothing else: no
output, no parameters, no data from the system under test.

A run says what it observed: the product's code, the container lab, or an
establishment's own installation. The lab's results never stand in for a
site's, so the difference is a typed field, not a name someone chose.

A run is unsigned: it is the word of whoever ran the proofs, recorded and
dated. The dossier presents it as such.
"""

from __future__ import annotations

import json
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


class Target(StrEnum):
    """What an evidence run observed."""

    CODE = "code"  # the product's code: its proofs hold for every site of that release
    LAB = "lab"  # the container lab: a demonstration, never an establishment
    SITE = "site"  # an establishment's own installation

    @property
    def scope(self) -> ProofScope:
        return ProofScope.PRODUCT if self is Target.CODE else ProofScope.DEPLOYMENT


SCHEMA_VERSION: Literal[2] = 2


class EvidenceRun(Model):
    schema_version: Literal[2] = SCHEMA_VERSION
    target: Target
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

    @property
    def scope(self) -> ProofScope:
        """The scope of the proofs this run can establish: its target decides."""
        return self.target.scope


class EvidenceError(Exception):
    """An evidence file could not be read as an evidence run, or runs cannot be read together."""


def write_run(run: EvidenceRun, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(run.model_dump_json(indent=2) + "\n", encoding="utf-8")


def read_run(path: Path) -> EvidenceRun:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as error:
        raise EvidenceError(f"{path}: {error.strerror}") from error
    try:
        return EvidenceRun.model_validate_json(text)
    except ValidationError as error:
        written_as = _schema_of(text)
        if written_as is not None and written_as != SCHEMA_VERSION:
            # An older run names its target freely: nothing tells a lab from a site in it.
            raise EvidenceError(
                f"{path}: an evidence run of schema {written_as}, where this version reads "
                f"schema {SCHEMA_VERSION}: run the proofs again"
            ) from error
        raise EvidenceError(
            f"{path}: not an evidence run ({error.error_count()} errors)"
        ) from error


def _schema_of(text: str) -> object:
    """The schema version a file claims, when it is JSON that claims one."""
    try:
        data = json.loads(text)
    except ValueError:
        return None
    return data.get("schema_version") if isinstance(data, dict) else None


def installation(runs: list[EvidenceRun]) -> Target | None:
    """The installation these runs observed: the lab, a site, or none.

    Runs from the lab and runs from a site are never read together: the most
    recent outcome wins, so the lab's could stand in for the site's.
    """
    observed = {run.target for run in runs if run.target is not Target.CODE}
    if len(observed) > 1:
        raise EvidenceError(
            "evidence from the lab and evidence from a site cannot be read together: "
            "the lab's results never stand in for a site's"
        )
    return next(iter(observed), None)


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
