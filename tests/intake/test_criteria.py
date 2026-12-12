"""What medical criteria may say."""

from __future__ import annotations

import re
from typing import Any

import pytest
from pydantic import ValidationError

from eds.intake.criteria import MOST_CODES, MOST_CRITERIA, Criteria, Criterion, Event, is_code
from eds.intake.dictionary import platform_dictionary

DIABETES: dict[str, Any] = {"event": "diagnosis", "codes": ["E11"]}


@pytest.mark.parametrize(
    ("event", "written", "not_written"),
    [
        (Event.DIAGNOSIS, ["E11", "E119", "E11900", "E11+1"], ["E1", "e11", "E11.9", "E11%", ""]),
        (Event.ACT, ["ABCD001", "ABCD001-01"], ["ABCD", "ABCD01", "abcd001"]),
        (Event.DRUG, ["A10", "A10B", "A10BA02"], ["A", "A1", "A10BA2"]),
        (Event.RESULT, ["4548-4", "14682-9"], ["4548", "HbA1c", "4548-44"]),
    ],
)
def test_a_code_is_written_as_its_classification_writes_it(
    event: Event, written: list[str], not_written: list[str]
) -> None:
    assert [code for code in written if not is_code(event, code)] == []
    assert [code for code in not_written if is_code(event, code)] == []


@pytest.mark.parametrize(
    "wrong",
    [
        {"codes": []},
        {"codes": ["A10BA02", "x"]},
        {"codes": ["E11"] * (MOST_CODES + 1)},
        {"since": "2026-02-01", "until": "2026-01-31"},
        {"comparison": ">=", "value": "7"},
        {"event": "result", "codes": ["4548-4"], "comparison": ">="},
        {"event": "result", "codes": ["4548-4"], "value": "7"},
        {"event": "result", "codes": ["4548-4"], "comparison": ">=", "value": "-1"},
        {"event": "allergy"},
        {"name": "Exemple"},
    ],
)
def test_a_criterion_that_does_not_hold_together_is_refused(wrong: dict[str, Any]) -> None:
    Criterion.model_validate(DIABETES)
    with pytest.raises(ValidationError):
        Criterion.model_validate(DIABETES | wrong)


@pytest.mark.parametrize(
    "wrong",
    [
        # Everyone who was not given something is nobody's list.
        {"having": [], "without": [DIABETES]},
        {"having": [DIABETES] * (MOST_CRITERIA + 1)},
        {"having": [DIABETES] * MOST_CRITERIA, "without": [DIABETES]},
        {"having": [DIABETES], "sex": "i"},
        {"having": [DIABETES], "born_from": 1980, "born_until": 1979},
        {"having": [DIABETES], "born_from": 80},
    ],
)
def test_criteria_say_what_happened_to_people_within_bounds(wrong: dict[str, Any]) -> None:
    Criteria.model_validate({"having": [DIABETES]})
    with pytest.raises(ValidationError):
        Criteria.model_validate(wrong)


def test_a_number_compares_every_result_of_an_analysis() -> None:
    """Criteria give no unit: whatever an analysis is given in, its numbers are of one scale."""
    for analysis in platform_dictionary().analyses:
        # In UCUM what braces hold is a remark, and counts for one.
        scales = {re.sub(r"/?\{[^}]*\}", "", unit) for unit in analysis.units}
        assert len(scales) == 1, analysis.code
