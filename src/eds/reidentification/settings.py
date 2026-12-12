"""What the deployment tells the door of the restricted team about its site."""

from __future__ import annotations

from pathlib import Path

from pydantic import Field

from eds.compliance.model import Model, Slug
from eds.intake.settings import Server, read
from eds.reidentification.address import URL


class Settings(Model):
    """`reidentification.json`, which the role `reidentification` writes."""

    # The address it listens on, and the one the team types: `https://` and a
    # name its certificate carries.
    address: str = Field(min_length=1)
    port: int = Field(ge=1, le=65535)
    url: str = Field(pattern=f"^{URL.pattern}$")
    # The realm people sign in to, as the provider names itself.
    issuer: str = Field(pattern=r"^https://[^/\s]+/realms/[a-z0-9-]+$")
    # The certificate of this service alone, and the root it trusts. They are
    # read again when they change.
    certificate: Path
    key: Path
    root: Path
    # The keys of the table of correspondence, in memory.
    keys: Path
    nominative: Server
    # Where the service of the intake zone leaves the copies people asked for.
    answers: Path
    # Whose patient numbers the table of correspondence knows: none before the
    # site declared its first source.
    numberings: tuple[Slug, ...]
    # How long the hospital gives itself to hand over a copy of someone's data:
    # the regulation never gives more than a month.
    copy_within_days: int = Field(ge=1, le=31)


def read_settings(path: Path) -> Settings:
    return read(path, Settings)
