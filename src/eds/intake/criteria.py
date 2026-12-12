"""Medical criteria: whom a request is about when nobody can name them.

A study looks for people to take part, a health authority for those who were
given a drug: what is known of them is what happened to them. The criteria
say it in the data dictionary's terms, codes and days, as a person reads
them back. They name nobody, and are kept with the request.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import Field, StringConstraints, model_validator

from eds.compliance.model import Model
from eds.intake.values import SHAPES, Kind

MOST_CRITERIA = 10
MOST_CODES = 50
# Nobody alive was born before.
EARLIEST_BIRTH = 1890


class Event(StrEnum):
    """What happened to someone, by the classification that says it."""

    DIAGNOSIS = "diagnosis"
    ACT = "act"
    DRUG = "drug"
    RESULT = "result"


# The kind of the dictionary's field that holds each one's code.
KINDS = {
    Event.DIAGNOSIS: Kind.CIM10,
    Event.ACT: Kind.CCAM,
    Event.DRUG: Kind.ATC,
    Event.RESULT: Kind.ANALYSIS,
}
LOINC = r"[0-9]{1,7}-[0-9]"


class Comparison(StrEnum):
    AT_LEAST = ">="
    AT_MOST = "<="


Code = Annotated[str, StringConstraints(max_length=16)]
Year = Annotated[int, Field(ge=EARLIEST_BIRTH, le=2200)]


class Criterion(Model):
    """One thing that happened: any of these codes, between these days."""

    event: Event
    # A code stands for all that begin with it: `E11` for `E110` to `E119`.
    codes: tuple[Code, ...] = Field(min_length=1, max_length=MOST_CODES)
    since: date | None = None
    until: date | None = None
    # What a result is compared with, in the unit the dictionary gives its analysis.
    comparison: Comparison | None = None
    value: Decimal | None = Field(default=None, ge=0, max_digits=15, decimal_places=6)

    @model_validator(mode="after")
    def _holds_together(self) -> Self:
        if not all(is_code(self.event, code) for code in self.codes):
            raise ValueError(f"a code is not one of the classification of a {self.event}")
        if self.since and self.until and self.since > self.until:
            raise ValueError("it ends before it begins")
        if (self.comparison is None) != (self.value is None):
            raise ValueError("a comparison goes with a value")
        if self.value is not None and self.event is not Event.RESULT:
            raise ValueError("a result alone has a value")
        return self


class Criteria(Model):
    """All that happened to the people looked for, and nothing that did not."""

    having: tuple[Criterion, ...] = Field(min_length=1)
    without: tuple[Criterion, ...] = ()
    sex: Literal["f", "h"] | None = None
    born_from: Year | None = None
    born_until: Year | None = None

    @model_validator(mode="after")
    def _holds_together(self) -> Self:
        if len(self.having) + len(self.without) > MOST_CRITERIA:
            raise ValueError(f"there are more than {MOST_CRITERIA} criteria")
        if self.born_from and self.born_until and self.born_from > self.born_until:
            raise ValueError("the last year of birth comes before the first")
        return self


def is_code(event: Event, text: str) -> bool:
    """Whether a code, or the beginning of one that means something, is written as it should be."""
    kind = KINDS[event]
    if kind is Kind.ANALYSIS:
        return re.fullmatch(LOINC, text) is not None
    return SHAPES[kind].fullmatch(text) is not None
