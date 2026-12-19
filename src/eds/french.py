"""Setting French as French is set: apostrophes, and spaces before double punctuation."""

from __future__ import annotations

import re

NARROW = re.compile(r" (?=[:;?!])")


def french(text: str) -> str:
    """Set with typographic apostrophes, and spaces that do not break before double punctuation."""
    return NARROW.sub("\N{NO-BREAK SPACE}", text.replace("'", "\N{RIGHT SINGLE QUOTATION MARK}"))


def set_in_french(read: object) -> object:
    """Every text of what a YAML file held, set the same way."""
    if isinstance(read, dict):
        return {key: set_in_french(value) for key, value in read.items()}
    if isinstance(read, list):
        return [set_in_french(value) for value in read]
    if isinstance(read, str):
        return french(read)
    return read
