"""What the deployment tells the door of the restricted team about its site."""

from __future__ import annotations

from pathlib import Path

from pydantic import Field

from eds.compliance.model import Slug
from eds.door.serving import Place
from eds.intake.settings import Server, read


class Settings(Place):
    """`reidentification.json`, which the role `reidentification` writes."""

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
