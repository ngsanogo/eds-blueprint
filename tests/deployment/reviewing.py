"""The traces' review asked for, as an operator asks for it: `deploy/review.yml` (ADR 19).

It runs after the site was observed, so that the report covers what the
proofs did before it: the administrator's tries, people of the directory
signing in, the sign-in trial. The collector writes the report of yesterday
and today, as days of reception, then hands over every report it keeps.
"""

from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

DEPLOY = Path(__file__).parents[2] / "deploy"
PLAYBOOK = DEPLOY / "review.yml"
ANSIBLE_SECONDS = 300


@dataclass(frozen=True)
class Review:
    """The report asked for, and what the collector handed over with it."""

    first: date
    last: date
    # The report the reviewer reads, and its twin for programs.
    report: str
    twin: dict[str, Any]
    # Every report handed over, by its path under the store of reviews.
    handed: list[str]


def ask_review(inventory: Path, out: Path) -> Review:
    last = datetime.now(UTC).date()
    first = last - timedelta(days=1)
    asked = {
        "review_first": first.isoformat(),
        "review_last": last.isoformat(),
        "review_handover_dir": str(out),
    }
    try:
        done = subprocess.run(  # noqa: S603 - a fixed tool, arguments passed as a list
            [
                str(Path(sys.executable).with_name("ansible-playbook")),
                "--inventory",
                str(inventory.resolve()),
                "--extra-vars",
                json.dumps(asked),
                str(PLAYBOOK),
            ],
            cwd=DEPLOY,
            capture_output=True,
            text=True,
            check=False,
            timeout=ANSIBLE_SECONDS,
        )
    except subprocess.TimeoutExpired:
        pytest.fail(f"the review was not written in {ANSIBLE_SECONDS} s", pytrace=False)
    if done.returncode != 0:
        pytest.fail(f"the review could not be asked for:\n{done.stdout}\n{done.stderr}")
    stem = f"{first}_{last}"
    found = sorted(out.glob(f"asked/*/{stem}.json"))
    if not found:
        pytest.fail(f"no report of {stem} was handed over", pytrace=False)
    twin = found[-1]
    return Review(
        first=first,
        last=last,
        report=twin.with_suffix(".md").read_text(encoding="utf-8"),
        twin=json.loads(twin.read_text(encoding="utf-8")),
        handed=sorted(str(path.relative_to(out)) for path in out.rglob("*") if path.is_file()),
    )
