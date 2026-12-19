"""The French every door speaks is set as French is, and says what its pages ask for."""

from __future__ import annotations

import re
from pathlib import Path

from eds.door import entrance
from eds.door.texts import shared

FOLDER = Path(entrance.__file__).parent


def test_french_is_set_as_french_is() -> None:
    held = "".join(f"{one.title} {one.text} {one.action}" for one in shared().values()) + "".join(
        re.sub(r"{{.*?}}|{%.*?%}|<[^>]*>", "", path.read_text(encoding="utf-8"))
        for path in (FOLDER / "pages").glob("*.html")
    )
    assert "\N{RIGHT SINGLE QUOTATION MARK}" in held
    assert re.findall(r"\w'\w| [:;?!]", held) == []
