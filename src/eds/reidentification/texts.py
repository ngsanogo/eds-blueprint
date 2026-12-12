"""The French the door speaks (`texts.yaml`), set as French is."""

from __future__ import annotations

import re
from functools import cache
from importlib import resources

import yaml

from eds.compliance.model import Model
from eds.nominative.requests import Purpose

NARROW = re.compile(r" (?=[:;?!])")


class PurposeText(Model):
    label: str
    about: str


class Told(Model):
    title: str
    text: str
    # What its one link says.
    action: str = "Revenir à l\N{RIGHT SINGLE QUOTATION MARK}accueil"


class Texts(Model):
    purposes: dict[Purpose, PurposeText]
    refusals: dict[str, str]
    problems: dict[str, str]
    told: dict[str, Told]


def _set(read: object) -> object:
    """A typographic apostrophe, and a space that does not break before double punctuation."""
    if isinstance(read, dict):
        return {key: _set(value) for key, value in read.items()}
    if isinstance(read, str):
        return NARROW.sub(
            "\N{NO-BREAK SPACE}", read.replace("'", "\N{RIGHT SINGLE QUOTATION MARK}")
        )
    return read


@cache
def texts() -> Texts:
    read = resources.files("eds.reidentification").joinpath("texts.yaml").read_text("utf-8")
    return Texts.model_validate(_set(yaml.safe_load(read)))
