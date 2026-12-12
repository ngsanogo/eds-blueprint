"""What a value in a deposit may be, character by character.

A deposit's values are codes, dates, numbers and identifiers. There is no
kind for free text: whatever a hospital's system holds as text has no field
to go in, and a sentence typed in a coded field is not a value of it. Each
kind accepts one way of writing a thing, so that two sources cannot write
the same thing differently.

Nothing here quotes a value: a wrong one may be a patient's name in the
wrong column.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum


class Kind(StrEnum):
    """The closed list of what a field's value is."""

    IDENTIFIER = "identifier"  # a number the source gives a patient or a stay
    NAME = "name"  # a person's name; only the nominative zone receives one
    INS = "ins"
    RPPS = "rpps"
    FINESS = "finess"
    WARD = "ward"
    AREA = "area"
    DATE = "date"
    MOMENT = "moment"
    NUMBER = "number"
    CODE = "code"  # one of a list the dictionary declares
    ANALYSIS = "analysis"  # one of the analyses the dictionary declares
    UNIT = "unit"  # one of the units of that analysis
    CIM10 = "cim10"
    CCAM = "ccam"
    ATC = "atc"
    UCD = "ucd"


# How a value of each kind is written, for the people who write the extraction.
WRITTEN = {
    Kind.IDENTIFIER: "1 à 64 lettres sans accent, chiffres, points, tirets ou soulignés",
    Kind.NAME: "1 à 80 lettres, espaces, apostrophes, traits d'union ou points",
    Kind.INS: "15 caractères, clé comprise et vérifiée",
    Kind.RPPS: "11 chiffres, clé comprise et vérifiée",
    Kind.FINESS: "9 caractères",
    Kind.WARD: "1 à 20 lettres sans accent, chiffres, tirets ou soulignés",
    Kind.AREA: "5 caractères du code géographique du PMSI",
    Kind.DATE: "AAAA-MM-JJ",
    Kind.MOMENT: "AAAA-MM-JJTHH:MM ou AAAA-MM-JJTHH:MM:SS, à l'heure légale de l'établissement",
    Kind.NUMBER: "nombre positif ou nul, point décimal, 9 chiffres entiers et 6 décimales au plus",
    Kind.CODE: "un code de la liste",
    Kind.ANALYSIS: "un code LOINC de la liste des analyses",
    Kind.UNIT: "une unité UCUM de l'analyse",
    Kind.CIM10: "code CIM-10 de l'ATIH, en majuscules et sans point",
    Kind.CCAM: "4 lettres et 3 chiffres, avec ou sans extension documentaire (-99)",
    Kind.ATC: "code ATC, du deuxième au cinquième niveau",
    Kind.UCD: "code UCD de 7 ou 13 chiffres",
}

# `[0-9]` and not `\d`, which also matches digits of other scripts.
_SHAPES = {
    Kind.IDENTIFIER: r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}",
    # A typographic apostrophe is one too.
    Kind.NAME: r"[^\W\d_](?:[^\W\d_]|[ '\u2019.-]){0,79}",
    Kind.INS: r"[1-478][0-9]{4}(?:[0-9]{2}|2[AB])[0-9]{8}",
    Kind.RPPS: r"[0-9]{11}",
    Kind.FINESS: r"[0-9][0-9AB][0-9]{7}",
    Kind.WARD: r"[A-Za-z0-9][A-Za-z0-9_-]{0,19}",
    Kind.AREA: r"[0-9][0-9A-HJ][0-9C][0-9]{2}",
    Kind.DATE: r"[0-9]{4}-[0-9]{2}-[0-9]{2}",
    Kind.MOMENT: r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(?::[0-9]{2})?",
    Kind.NUMBER: r"[0-9]{1,9}(?:\.[0-9]{1,6})?",
    Kind.CIM10: r"[A-Z][0-9]{2}[0-9]{0,3}(?:\+[0-9]{1,2})?",
    Kind.CCAM: r"[A-Z]{4}[0-9]{3}(?:-[0-9]{2})?",
    Kind.ATC: r"[A-Z][0-9]{2}(?:[A-Z](?:[A-Z](?:[0-9]{2})?)?)?",
    Kind.UCD: r"[0-9]{7}|3400[0-9]{9}",
}
SHAPES = {kind: re.compile(shape) for kind, shape in _SHAPES.items()}

# Corsica's departments in a number the key is computed on.
CORSICA = {"2A": "19", "2B": "18"}

Value = str | date | datetime | Decimal


class ValueRefusedError(ValueError):
    """The text is not a value of the kind. Says nothing of the text itself."""


def mod10(digits: str) -> bool:
    """Whether the last digit is the key of the others, by the Luhn formula."""
    total = 0
    for position, digit in enumerate(reversed(digits)):
        doubled = int(digit) * (2 if position % 2 else 1)
        total += doubled - 9 if doubled > 9 else doubled
    return total % 10 == 0


def ins_key(number: str) -> str:
    """The two digits that check the thirteen characters of a NIR or an NIA."""
    digits = number[:5] + CORSICA.get(number[5:7], number[5:7]) + number[7:]
    return f"{97 - int(digits) % 97:02d}"


def _ins(text: str) -> str:
    if ins_key(text[:13]) != text[13:]:
        raise ValueRefusedError
    return text


def _rpps(text: str) -> str:
    if not mod10(text):
        raise ValueRefusedError
    return text


def _date(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError as error:
        raise ValueRefusedError from error


def _moment(text: str) -> datetime:
    try:
        # The establishment's legal time, as its systems and OMOP write it: no offset.
        return datetime.fromisoformat(text)
    except ValueError as error:
        raise ValueRefusedError from error


_READ: dict[Kind, Callable[[str], Value]] = {
    Kind.INS: _ins,
    Kind.RPPS: _rpps,
    Kind.DATE: _date,
    Kind.MOMENT: _moment,
    Kind.NUMBER: Decimal,
}


def read_value(kind: Kind, text: str) -> Value:
    """The value `text` writes, or a refusal.

    The kinds whose values the dictionary lists (`code`, `analysis`, `unit`)
    are checked against it, not here.
    """
    if not SHAPES[kind].fullmatch(text):
        raise ValueRefusedError
    read = _READ.get(kind)
    return read(text) if read else text
