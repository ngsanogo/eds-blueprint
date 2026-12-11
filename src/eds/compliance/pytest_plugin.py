"""Pytest plugin that records a test session as an evidence run.

Inactive unless ``--evidence-out`` is given::

    pytest --evidence-out=build/evidence/product.json
    pytest tests/deployment --evidence-out=... --evidence-scope=deployment --evidence-target=lab
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from eds import __version__
from eds.compliance.evidence import (
    EvidenceRun,
    Outcome,
    fold,
    now,
    source_revision,
    write_run,
)
from eds.compliance.model import Export, ProofScope

_OUTCOMES = {"passed": Outcome.PASSED, "failed": Outcome.FAILED, "skipped": Outcome.SKIPPED}
_REPORTS = pytest.StashKey[dict[Export, str]]()


@pytest.fixture(scope="session")
def evidence_reports(request: pytest.FixtureRequest) -> dict[Export, str]:
    """Where a proof leaves what it observed, written up as a piece for the dossier."""
    return request.config.stash.setdefault(_REPORTS, {})


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("eds-blueprint", "EDS Blueprint compliance evidence")
    group.addoption(
        "--evidence-out",
        type=Path,
        default=None,
        help="write the session's outcomes to this file as an evidence run",
    )
    group.addoption(
        "--evidence-scope",
        choices=[scope.value for scope in ProofScope],
        default=ProofScope.PRODUCT.value,
        help="what the tests ran against (default: product)",
    )
    group.addoption(
        "--evidence-target",
        default="ci",
        help="name of what the tests ran against, e.g. ci, lab, or a site (default: ci)",
    )


def pytest_configure(config: pytest.Config) -> None:
    out: Path | None = config.getoption("--evidence-out")
    if out is not None:
        recorder = EvidenceRecorder(
            out=out,
            scope=ProofScope(config.getoption("--evidence-scope")),
            target=config.getoption("--evidence-target"),
            root=config.rootpath,
        )
        config.pluginmanager.register(recorder, "eds-blueprint-evidence-recorder")


class EvidenceRecorder:
    def __init__(self, *, out: Path, scope: ProofScope, target: str, root: Path) -> None:
        self._out = out
        self._scope = scope
        self._target = target
        self._root = root
        self._started_at: datetime = now()
        self._outcomes: dict[str, list[Outcome]] = {}

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        # A passing setup or teardown says nothing; a failing one fails the test.
        if report.when != "call" and report.outcome == "passed":
            return
        function = report.nodeid.split("[", 1)[0]
        self._outcomes.setdefault(function, []).append(_OUTCOMES[report.outcome])

    def pytest_sessionfinish(self, session: pytest.Session) -> None:
        run = EvidenceRun(
            scope=self._scope,
            target=self._target,
            product_version=__version__,
            revision=source_revision(self._root),
            started_at=self._started_at,
            finished_at=now(),
            outcomes={test: fold(outcomes) for test, outcomes in sorted(self._outcomes.items())},
            reports=session.config.stash.get(_REPORTS, {}),
        )
        write_run(run, self._out)
