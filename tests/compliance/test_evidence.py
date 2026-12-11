from __future__ import annotations

import json
import subprocess
from datetime import timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from eds.compliance.evidence import (
    EvidenceError,
    EvidenceRun,
    Outcome,
    Target,
    fold,
    installation,
    merge_outcomes,
    read_run,
    source_revision,
    write_run,
)
from tests.support import STARTED, evidence_run

TEST = "tests/test_network.py::test_undeclared_flow_is_dropped"


def test_a_run_survives_a_round_trip_to_disk(tmp_path: Path) -> None:
    run = evidence_run({TEST: Outcome.PASSED})
    path = tmp_path / "evidence" / "product.json"
    write_run(run, path)
    assert read_run(path) == run


def test_a_run_cannot_end_before_it_starts() -> None:
    with pytest.raises(ValidationError, match="finished_at is before started_at"):
        evidence_run({}, finished_after=timedelta(minutes=-1))


def test_naive_timestamps_are_refused() -> None:
    data = evidence_run({}).model_dump() | {"started_at": STARTED.replace(tzinfo=None)}
    with pytest.raises(ValidationError, match="timezone"):
        EvidenceRun.model_validate(data)


def test_an_unreadable_file_is_an_evidence_error(tmp_path: Path) -> None:
    with pytest.raises(EvidenceError, match="No such file"):
        read_run(tmp_path / "absent.json")


def test_a_file_that_is_not_a_run_is_an_evidence_error(tmp_path: Path) -> None:
    path = tmp_path / "other.json"
    path.write_text('{"tests": 3}', encoding="utf-8")
    with pytest.raises(EvidenceError, match="not an evidence run"):
        read_run(path)


def test_a_run_written_before_targets_were_typed_is_refused(tmp_path: Path) -> None:
    # Its target was a free name: nothing in it tells the lab from a site.
    data = evidence_run({}).model_dump(mode="json") | {"schema_version": 1, "target": "lab"}
    path = tmp_path / "old.json"
    path.write_text(json.dumps(data | {"scope": "deployment"}), encoding="utf-8")
    with pytest.raises(EvidenceError, match="schema 1, where this version reads schema 2"):
        read_run(path)


def test_a_target_outside_the_three_is_refused() -> None:
    data = evidence_run({}).model_dump(mode="json") | {"target": "centre-hospitalier"}
    with pytest.raises(ValidationError, match="'code', 'lab' or 'site'"):
        EvidenceRun.model_validate(data)


def test_runs_say_which_installation_they_observed() -> None:
    code = evidence_run({})
    lab = evidence_run({}, target=Target.LAB)
    site = evidence_run({}, target=Target.SITE)
    assert installation([]) is installation([code]) is None
    assert installation([code, lab]) is Target.LAB
    assert installation([site, code]) is Target.SITE
    with pytest.raises(EvidenceError, match="the lab's results never stand in for a site's"):
        installation([code, lab, site])


def test_the_most_recent_run_wins() -> None:
    older = evidence_run({TEST: Outcome.FAILED}, finished_after=timedelta(minutes=1))
    newer = evidence_run({TEST: Outcome.PASSED}, finished_after=timedelta(minutes=9))
    assert merge_outcomes([newer, older])[TEST] == (Outcome.PASSED, newer)
    assert merge_outcomes([older, newer])[TEST] == (Outcome.PASSED, newer)


@pytest.mark.parametrize(
    ("outcomes", "expected"),
    [
        ([Outcome.PASSED], Outcome.PASSED),
        ([Outcome.PASSED, Outcome.FAILED], Outcome.FAILED),
        ([Outcome.PASSED, Outcome.SKIPPED], Outcome.PASSED),
        ([Outcome.SKIPPED], Outcome.SKIPPED),
        ([], Outcome.SKIPPED),
    ],
)
def test_fold(outcomes: list[Outcome], expected: Outcome) -> None:
    assert fold(outcomes) is expected


def git(directory: Path, *arguments: str) -> None:
    identity = ["-c", "user.name=Test", "-c", "user.email=test@example.org"]
    signing = ["-c", "commit.gpgsign=false"]
    subprocess.run(  # noqa: S603
        ["git", "-C", str(directory), *identity, *signing, *arguments],  # noqa: S607
        check=True,
        capture_output=True,
    )


def test_source_revision_marks_a_dirty_tree(tmp_path: Path) -> None:
    git(tmp_path, "init", "--quiet")
    (tmp_path / "file").write_text("one", encoding="utf-8")
    git(tmp_path, "add", "file")
    git(tmp_path, "commit", "--quiet", "--message", "first")

    clean = source_revision(tmp_path)
    assert clean is not None and len(clean) == 40

    (tmp_path / "file").write_text("two", encoding="utf-8")
    assert source_revision(tmp_path) == f"{clean}-dirty"


def test_source_revision_is_none_outside_a_repository(tmp_path: Path) -> None:
    assert source_revision(tmp_path) is None
