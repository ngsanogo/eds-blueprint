"""What seals the correspondence between identifiers and pseudonyms.

Two keys drawn apart, which the platform keeps in its secrets store and which
no database holds:

- one seals what the table keeps, with AES-256-GCM: an identifier or an
  identity reads only with it, and only in the row it was sealed for;
- the other finds a row again, with HMAC-SHA-256: the same identifier always
  gives the same mark, and nobody without the key can compute the marks of
  every possible identifier to find which one a row is about.

ANSSI's guide on cryptographic mechanisms (ANSSI-PG-083 v3.00, 2.1.2.1 and
2.1.3) names both as following its rules, as the project reads it, and
recommends against encryption that gives the same text twice: hence a mark
beside each sealed value, and not a sealed value one could search for.
"""

from __future__ import annotations

import hmac
import json
import secrets
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Self

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

KEY_BYTES = 32
# 96 bits drawn for each value. A key is fit for 2**32 of them (NIST SP
# 800-38D, 8.3): what did not change is not sealed again.
NONCE_BYTES = 12


class KeysError(Exception):
    """The keys cannot be used, or are not those of this table. Never quotes them."""


def _joined(parts: tuple[str | bytes, ...]) -> bytes:
    """The parts as one text that no other parts give."""
    encoded = [part.encode() if isinstance(part, str) else part for part in parts]
    return b"".join(len(part).to_bytes(4) + part for part in encoded)


@dataclass(frozen=True)
class Keys:
    sealing: bytes = field(repr=False)
    finding: bytes = field(repr=False)

    def __post_init__(self) -> None:
        if len(self.sealing) != KEY_BYTES or len(self.finding) != KEY_BYTES:
            raise KeysError(f"each key holds {KEY_BYTES} bytes")
        if hmac.compare_digest(self.sealing, self.finding):
            raise KeysError("the two keys are one")

    @classmethod
    def draw(cls) -> Self:
        return cls(secrets.token_bytes(KEY_BYTES), secrets.token_bytes(KEY_BYTES))

    @classmethod
    def read(cls, path: Path) -> Self:
        """The keys a file holds, as `written` writes them."""
        try:
            return cls._of(json.loads(path.read_text(encoding="ascii")))
        except OSError as error:
            raise KeysError(f"{path}: cannot be read: {error.strerror}") from None
        except (ValueError, KeyError, TypeError):
            # Raised again without its cause, which quotes the file.
            raise KeysError(f"{path}: does not hold the two keys") from None

    @classmethod
    def read_all(cls, text: str) -> tuple[Self, ...]:
        """Several pairs of keys, each as `written` writes it, in a list."""
        try:
            held = tuple(cls._of(one) for one in json.loads(text))
        except (ValueError, KeyError, TypeError):
            raise KeysError("what was given is not a list of pairs of keys") from None
        if not held:
            raise KeysError("no keys were given")
        return held

    @classmethod
    def _of(cls, held: Mapping[str, str]) -> Self:
        return cls(bytes.fromhex(held["sealing"]), bytes.fromhex(held["finding"]))

    def written(self) -> str:
        return json.dumps({"sealing": self.sealing.hex(), "finding": self.finding.hex()})

    def mark(self, *parts: str | bytes) -> bytes:
        """What finds a row again, without telling what it is about."""
        return hmac.digest(self.finding, _joined(parts), "sha256")

    def seal(self, value: str, *place: str | bytes) -> bytes:
        """The value, readable with the key alone and only as what `place` names."""
        nonce = secrets.token_bytes(NONCE_BYTES)
        return nonce + AESGCM(self.sealing).encrypt(nonce, value.encode(), _joined(place))

    def unseal(self, sealed: bytes, *place: str | bytes) -> str:
        nonce, text = sealed[:NONCE_BYTES], sealed[NONCE_BYTES:]
        try:
            return AESGCM(self.sealing).decrypt(nonce, text, _joined(place)).decode()
        except (InvalidTag, ValueError):
            raise KeysError("a sealed value was altered, or moved from its row") from None
