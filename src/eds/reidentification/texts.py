"""The French the door speaks (`texts.yaml`), set as French is."""

from __future__ import annotations

from functools import cache
from importlib import resources

import yaml

from eds.compliance.model import Model
from eds.french import set_in_french
from eds.intake.criteria import Event
from eds.nominative.requests import Claim, Purpose


class PurposeText(Model):
    label: str
    about: str


class ClaimText(Model):
    label: str
    about: str
    # What to know before it is carried out, what the button says, and what is shown meanwhile.
    before: str
    action: str
    doing: str
    # What has to be ticked first, when nothing brings back what it does.
    final: str | None = None


class EventText(Model):
    label: str
    # The button that adds one, and how it reads in a request: it happened, or it did not.
    add: str
    having: str
    without: str
    codes: str = ""
    help: str = ""
    example: str = ""


class Told(Model):
    title: str
    text: str
    # What its one link says.
    action: str = "Revenir à l\N{RIGHT SINGLE QUOTATION MARK}accueil"


class OfficerText(Model):
    """What the data-protection officer is written of a medical emergency."""

    subject: str
    text: str


class Texts(Model):
    purposes: dict[Purpose, PurposeText]
    claims: dict[Claim, ClaimText]
    events: dict[Event, EventText]
    refusals: dict[str, str]
    problems: dict[str, str]
    told: dict[str, Told]
    # What the copy of their data says to the person it is about.
    copy_notice: tuple[str, ...]
    officer: OfficerText


@cache
def texts() -> Texts:
    read = resources.files("eds.reidentification").joinpath("texts.yaml").read_text("utf-8")
    return Texts.model_validate(set_in_french(yaml.safe_load(read)))
