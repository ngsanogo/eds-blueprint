"""What each kind of value accepts, and what it refuses."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest

from eds.intake.values import SHAPES, Kind, Value, ValueRefusedError, ins_key, read_value

SENTENCE = "Patient vu ce jour, douleur à la marche."


@pytest.mark.parametrize(
    ("kind", "text", "value"),
    [
        (Kind.IDENTIFIER, "IPP-0001.a_2", "IPP-0001.a_2"),
        (Kind.NAME, "D'Aubépine-Saule", "D'Aubépine-Saule"),
        (Kind.NAME, "Le Névé", "Le Névé"),
        (Kind.INS, "190019900000160", "190019900000160"),
        (Kind.INS, "190012A00000186", "190012A00000186"),
        (Kind.RPPS, "99000000010", "99000000010"),
        (Kind.FINESS, "990000018", "990000018"),
        (Kind.FINESS, "2A0000018", "2A0000018"),
        (Kind.WARD, "USIC-2", "USIC-2"),
        (Kind.AREA, "99012", "99012"),
        (Kind.AREA, "2A004", "2A004"),
        (Kind.AREA, "13C01", "13C01"),
        (Kind.DATE, "2024-02-29", date(2024, 2, 29)),
        (Kind.MOMENT, "2026-11-03T07:05", datetime.fromisoformat("2026-11-03 07:05")),
        (Kind.MOMENT, "2026-11-03T07:05:09", datetime.fromisoformat("2026-11-03 07:05:09")),
        (Kind.NUMBER, "0.25", Decimal("0.25")),
        (Kind.CIM10, "I219", "I219"),
        (Kind.CIM10, "K703", "K703"),
        (Kind.CIM10, "S7210", "S7210"),
        (Kind.CIM10, "I21900", "I21900"),
        (Kind.CIM10, "F102+0", "F102+0"),
        (Kind.CCAM, "DEQP003", "DEQP003"),
        (Kind.CCAM, "DEQP003-01", "DEQP003-01"),
        (Kind.ATC, "B01AC06", "B01AC06"),
        (Kind.ATC, "B01", "B01"),
        (Kind.UCD, "9999999", "9999999"),
        (Kind.UCD, "3400999999999", "3400999999999"),
    ],
)
def test_a_value_written_as_asked_is_read(kind: Kind, text: str, value: Value) -> None:
    assert read_value(kind, text) == value


@pytest.mark.parametrize(
    ("kind", "text"),
    [
        (Kind.IDENTIFIER, "Jeanne Aubépine"),
        (Kind.IDENTIFIER, "-1"),
        (Kind.IDENTIFIER, "x" * 65),
        (Kind.NAME, "Aubépine 2"),
        (Kind.NAME, "x" * 81),
        (Kind.INS, "190019900000161"),  # another key
        (Kind.INS, "1900199000001"),  # no key
        (Kind.INS, "990019900000160"),  # no such sex
        (Kind.RPPS, "99000000011"),  # another key
        (Kind.FINESS, "99000001"),
        (Kind.AREA, "99I12"),
        (Kind.DATE, "2025-02-29"),
        (Kind.DATE, "29/02/2024"),
        (Kind.DATE, "20240229"),
        (Kind.MOMENT, "2026-11-03T24:30"),
        (Kind.MOMENT, "2026-11-03T07:05Z"),
        (Kind.MOMENT, "2026-11-03T07:05+01:00"),
        (Kind.MOMENT, "2026-11-03"),
        (Kind.NUMBER, "1,5"),
        (Kind.NUMBER, "-1"),
        (Kind.NUMBER, "1e9"),
        (Kind.NUMBER, "NaN"),
        (Kind.NUMBER, "<5"),
        (Kind.NUMBER, "٣"),  # a digit, but not one of ours
        (Kind.CIM10, "I21.9"),
        (Kind.CIM10, "i219"),
        (Kind.CCAM, "DEQP"),
        (Kind.ATC, "B01AC6"),
        (Kind.UCD, "99999"),
        (Kind.UCD, "1234567890123"),
    ],
)
def test_a_value_written_otherwise_is_refused(kind: Kind, text: str) -> None:
    with pytest.raises(ValueRefusedError):
        read_value(kind, text)


@pytest.mark.parametrize("kind", SHAPES)
def test_no_kind_takes_a_sentence(kind: Kind) -> None:
    with pytest.raises(ValueRefusedError):
        read_value(kind, SENTENCE)


@pytest.mark.parametrize("kind", SHAPES)
def test_no_kind_takes_a_line_break_or_nothing(kind: Kind) -> None:
    for text in ("", "\n", "1\n", "A\n"):
        with pytest.raises(ValueRefusedError):
            read_value(kind, text)


def test_a_refusal_never_quotes_the_value() -> None:
    with pytest.raises(ValueRefusedError) as refused:
        read_value(Kind.DATE, "2025-02-30")
    assert str(refused.value) == ""


def test_corsica_has_its_own_numbers_in_the_key() -> None:
    assert ins_key("190012A000001") != ins_key("190012B000001")
    assert ins_key("190012A000001") == ins_key("1900119000001")
