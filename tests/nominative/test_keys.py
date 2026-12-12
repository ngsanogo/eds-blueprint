"""What seals the correspondence."""

from __future__ import annotations

from pathlib import Path

import pytest

from eds.nominative.keys import KEY_BYTES, Keys, KeysError

KEYS = Keys(b"s" * KEY_BYTES, b"f" * KEY_BYTES)


def test_a_sealed_value_reads_with_its_key_and_in_its_row_alone() -> None:
    sealed = KEYS.seal("IPP0000001", "identifier", b"row 1")
    assert b"IPP0000001" not in sealed
    assert KEYS.unseal(sealed, "identifier", b"row 1") == "IPP0000001"
    for keys, place in (
        (KEYS, ("identifier", b"row 2")),
        (KEYS, ("identity", b"row 1")),
        (KEYS, ("identifierrow 1",)),
        (Keys(b"t" * KEY_BYTES, b"f" * KEY_BYTES), ("identifier", b"row 1")),
    ):
        with pytest.raises(KeysError, match="altered, or moved"):
            keys.unseal(sealed, *place)
    for altered in (sealed[:-1], sealed[:-1] + bytes([sealed[-1] ^ 1]), b""):
        with pytest.raises(KeysError, match="altered, or moved"):
            KEYS.unseal(altered, "identifier", b"row 1")


def test_the_same_value_is_never_sealed_the_same_way_twice() -> None:
    assert len({KEYS.seal("IPP0000001", "identifier") for _ in range(100)}) == 100


def test_a_mark_is_found_again_with_its_key_alone() -> None:
    mark = KEYS.mark("person", "hospital", "IPP0000001")
    assert mark == KEYS.mark("person", "hospital", "IPP0000001")
    assert mark != Keys(b"s" * KEY_BYTES, b"g" * KEY_BYTES).mark("person", "hospital", "IPP0000001")
    # What is marked is told apart from what it would read as once put end to end.
    assert mark != KEYS.mark("person", "hospitalIPP", "0000001")
    assert mark != KEYS.mark("stay", "hospital", "IPP0000001")


def test_keys_are_written_then_read_and_never_shown(tmp_path: Path) -> None:
    drawn = Keys.draw()
    assert drawn != Keys.draw()
    path = tmp_path / "keys"
    path.write_text(drawn.written(), encoding="ascii")
    assert Keys.read(path) == drawn
    for shown in (repr(drawn), str(drawn)):
        assert drawn.sealing.hex() not in shown
        assert str(drawn.sealing) not in shown
        assert str(drawn.finding) not in shown


@pytest.mark.parametrize(
    "held",
    [
        "",
        "[]",
        "{}",
        '{"sealing": "73", "finding": "66"}',
        '{"sealing": "zz", "finding": "zz"}',
        f'{{"sealing": "{"73" * KEY_BYTES}", "finding": "{"73" * KEY_BYTES}"}}',
    ],
)
def test_what_does_not_hold_two_keys_is_refused_without_being_quoted(
    tmp_path: Path, held: str
) -> None:
    path = tmp_path / "keys"
    path.write_text(held, encoding="ascii")
    with pytest.raises(KeysError) as refused:
        Keys.read(path)
    assert "7373" not in str(refused.value)
    with pytest.raises(KeysError, match="cannot be read"):
        Keys.read(tmp_path / "absent")
