"""The French of the door: complete, and set as French is."""

from __future__ import annotations

import re
from pathlib import Path

from eds.nominative.requests import Claim, Purpose, Reason
from eds.reidentification import app
from eds.reidentification.texts import texts

PAGES = Path(app.__file__).parent / "pages"


def test_every_purpose_and_every_refusal_has_its_words() -> None:
    assert set(texts().purposes) == set(Purpose)
    assert set(texts().claims) == set(Claim)
    assert set(texts().refusals) == {reason.name for reason in Reason}


def test_french_is_set_as_french_is() -> None:
    held = texts().model_dump_json() + "".join(
        re.sub(r"{{.*?}}|{%.*?%}|<[^>]*>", "", path.read_text(encoding="utf-8"))
        for path in PAGES.glob("*.html")
    )
    assert "\N{RIGHT SINGLE QUOTATION MARK}" in held
    assert "\N{NO-BREAK SPACE}:" in held
    assert re.findall(r"\w'\w| [:;?!]", held) == []
