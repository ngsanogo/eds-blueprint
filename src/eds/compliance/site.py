"""A site's declarations: what only the hospital can state about a point.

The platform establishes the technical part of a point by its proofs. The
rest (a committee exists, a notice was sent, a report was reviewed) is
declared here by a named person. A declaration is the site's word, recorded
and dated; the dossier presents it as such and never as verified.
"""

from __future__ import annotations

from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Self

import yaml
from pydantic import Field, ValidationError, model_validator

from eds.compliance.model import Model, PointId, PointType, Text
from eds.compliance.registry import Registry


class DeclaredAnswer(StrEnum):
    TRUE = "vrai"
    FALSE = "faux"
    NA = "n/a"


class Declaration(Model):
    answer: DeclaredAnswer
    justification: Text | None = None
    # Paths or references of the supporting documents, as the site files them.
    documents: tuple[Text, ...] = ()
    attested_by: Text | None = None
    attested_on: date | None = None

    @model_validator(mode="after")
    def _is_complete(self) -> Self:
        if self.answer is DeclaredAnswer.TRUE:
            if self.attested_by is None or self.attested_on is None:
                raise ValueError("a `vrai` declaration needs attested_by and attested_on")
        elif self.justification is None:
            raise ValueError(f"a `{self.answer.value}` declaration needs a justification")
        return self


class Site(Model):
    name: Text
    declarations: dict[PointId, Declaration] = Field(default_factory=dict)


class SiteError(Exception):
    """The site file is unusable; `problems` lists every reason found."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("\n".join(problems))
        self.problems = problems


def load_site(path: Path, registry: Registry) -> Site:
    """Read a site file and check it against the registry."""
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise SiteError([f"{path}: {error.strerror}"]) from error
    except yaml.YAMLError as error:
        raise SiteError([f"{path}: invalid YAML: {error}"]) from error
    try:
        site = Site.model_validate(data)
    except ValidationError as error:
        problems = []
        for item in error.errors():
            where = ".".join(str(part) for part in item["loc"])
            problems.append(f"{path}: {where}: {item['msg']}")
        raise SiteError(problems) from error

    problems = []
    known = {point.id: point for point in registry.points}
    for point_id, declaration in site.declarations.items():
        point = known.get(point_id)
        if point is None:
            problems.append(f"{path}: `{point_id}` is not a point of the registry")
        elif declaration.answer is DeclaredAnswer.NA and not point.allows_na:
            problems.append(f"{path}: `{point_id}` cannot be declared N/A")
        elif declaration.answer is DeclaredAnswer.TRUE and point.type is PointType.TECHNICAL:
            problems.append(
                f"{path}: `{point_id}` is technical: its proofs establish it, not a declaration"
            )
    if problems:
        raise SiteError(problems)
    return site
