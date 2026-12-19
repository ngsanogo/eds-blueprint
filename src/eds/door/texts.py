"""What every door says the same way (`texts.yaml`), set as French is."""

from __future__ import annotations

from collections.abc import Mapping
from functools import cache
from importlib import resources

import yaml

from eds.compliance.model import Model
from eds.french import set_in_french


class Told(Model):
    """One page that says what cannot be done, and what to do next."""

    title: str
    text: str
    # What its one link says.
    action: str = "Revenir à l\N{RIGHT SINGLE QUOTATION MARK}accueil"


class _Shared(Model):
    told: dict[str, Told]


@cache
def shared() -> Mapping[str, Told]:
    read = resources.files("eds.door").joinpath("texts.yaml").read_text("utf-8")
    return _Shared.model_validate(set_in_french(yaml.safe_load(read))).told
