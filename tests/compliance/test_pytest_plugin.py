from __future__ import annotations

import pytest

from eds.compliance.evidence import Outcome, Target, read_run
from eds.compliance.model import Export, ProofScope

SESSION = """
import pytest

def test_passes():
    pass

def test_fails():
    assert False

@pytest.mark.skip(reason="not here")
def test_skips():
    pass

@pytest.mark.parametrize("value", [1, 2])
def test_one_case_fails(value):
    assert value == 1

@pytest.mark.parametrize("value", [1, 2])
def test_every_case_passes(value):
    assert value

@pytest.fixture
def broken():
    raise RuntimeError("setup failed")

def test_setup_fails(broken):
    pass

@pytest.fixture
def breaks_after():
    yield
    raise RuntimeError("teardown failed")

def test_teardown_fails(breaks_after):
    pass

@pytest.mark.xfail(reason="known gap", strict=True)
def test_known_gap():
    assert False

class TestGroup:
    def test_method(self):
        pass
"""


def test_a_session_is_recorded_as_an_evidence_run(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(test_session=SESSION)
    out = pytester.path / "build" / "evidence.json"

    pytester.runpytest(f"--evidence-out={out}", "--evidence-target=lab")

    run = read_run(out)
    assert run.target is Target.LAB
    assert run.scope is ProofScope.DEPLOYMENT
    assert run.started_at <= run.finished_at
    assert run.outcomes == {
        "test_session.py::TestGroup::test_method": Outcome.PASSED,
        "test_session.py::test_every_case_passes": Outcome.PASSED,
        "test_session.py::test_fails": Outcome.FAILED,
        # An expected failure proves nothing: it is not a pass.
        "test_session.py::test_known_gap": Outcome.SKIPPED,
        "test_session.py::test_one_case_fails": Outcome.FAILED,
        "test_session.py::test_passes": Outcome.PASSED,
        "test_session.py::test_setup_fails": Outcome.FAILED,
        "test_session.py::test_skips": Outcome.SKIPPED,
        "test_session.py::test_teardown_fails": Outcome.FAILED,
    }


def test_nothing_is_written_unless_asked(pytester: pytest.Pytester) -> None:
    pytester.makepyfile("def test_passes(): pass")
    result = pytester.runpytest()
    result.assert_outcomes(passed=1)
    assert not list(pytester.path.rglob("*.json"))


def test_defaults_describe_a_run_on_the_code(pytester: pytest.Pytester) -> None:
    pytester.makepyfile("def test_passes(): pass")
    out = pytester.path / "evidence.json"
    pytester.runpytest(f"--evidence-out={out}")
    run = read_run(out)
    assert (run.target, run.scope) == (Target.CODE, ProofScope.PRODUCT)


def test_a_run_on_a_site_says_so(pytester: pytest.Pytester) -> None:
    pytester.makepyfile("def test_passes(): pass")
    out = pytester.path / "evidence.json"
    pytester.runpytest(f"--evidence-out={out}", "--evidence-target=site")
    assert read_run(out).target is Target.SITE


def test_a_target_is_one_of_three_and_never_a_name(pytester: pytest.Pytester) -> None:
    pytester.makepyfile("def test_passes(): pass")
    out = pytester.path / "evidence.json"
    result = pytester.runpytest(f"--evidence-out={out}", "--evidence-target=hopital")
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*--evidence-target: invalid choice: 'hopital'*"])
    assert not out.exists()


def test_a_proof_leaves_what_it_observed_in_the_run(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(
        """
        from eds.compliance.model import Export

        def test_observes(evidence_reports):
            evidence_reports[Export.TLS_PARAMETERS] = "# Relevé"
        """
    )
    out = pytester.path / "evidence.json"
    pytester.runpytest(f"--evidence-out={out}")
    assert read_run(out).reports == {Export.TLS_PARAMETERS: "# Relevé"}
