"""What a project may be given of the warehouse: a closed list of tables and columns."""

from __future__ import annotations

from collections.abc import Mapping
from functools import cache
from importlib import resources

import yaml
from pydantic import TypeAdapter

from eds.compliance.model import Model
from eds.intake.criteria import Event

PERSON, VISIT, PERIOD = "person", "visit_occurrence", "observation_period"


class Coded(Model):
    """Which column holds a row's code, and what the code is of."""

    column: str
    event: Event


class Given(Model):
    """One table, and which of its columns a project is given (`tables.yaml`)."""

    key: str
    dated: str | None = None
    coded: Coded | None = None
    given: tuple[str, ...]
    asked: tuple[str, ...] = ()
    withheld: tuple[str, ...] = ()


@cache
def given_tables() -> Mapping[str, Given]:
    written = resources.files(__package__).joinpath("tables.yaml").read_text(encoding="utf-8")
    return TypeAdapter(dict[str, Given]).validate_python(yaml.safe_load(written))
