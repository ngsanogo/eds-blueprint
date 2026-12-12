"""The catalogue of sources: which systems may feed the warehouse, and why.

A site writes it, and its steering committee validates it. A source is
either the record of people's care or a past research whose data may still be
kept, as the référentiel allows, and names the tables it deposits: nothing
comes in that the committee was not shown.
"""

from __future__ import annotations

from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Self

import yaml
from pydantic import Field, ValidationError, model_validator

from eds.compliance.model import Model, Slug, Text
from eds.intake.dictionary import Dictionary

# How many rows a source may be let get wrong, at most: past that, its
# extraction is at fault and not a few entries.
MOST_TOLERATED_PERCENT = 5


class Nature(StrEnum):
    CARE_RECORD = "care-record"
    RESEARCH = "research"


NATURE_LABELS = {
    Nature.CARE_RECORD: "Dossier de prise en charge",
    Nature.RESEARCH: "Recherche antérieure",
}


class Source(Model):
    id: Slug
    label: Text
    nature: Nature
    # Why the warehouse needs it: what the steering committee validates.
    justification: Text
    # Who gave its patients and stays their numbers. Two sources that name the
    # same numbering mean the same patient by the same number, and their data
    # meets in the warehouse; under two names, it never does.
    numbering: Slug
    tables: tuple[Slug, ...] = Field(min_length=1)
    # A research only: the protocol, and the last day its data may be kept.
    protocol: Text | None = None
    kept_until: date | None = None
    # The share of a table's rows that may be wrong, and set aside, before the
    # whole deposit is refused.
    tolerated_percent: float = Field(default=0, ge=0, le=MOST_TOLERATED_PERCENT)

    @model_validator(mode="after")
    def _a_research_says_until_when(self) -> Self:
        told = self.protocol is not None and self.kept_until is not None
        untold = self.protocol is None and self.kept_until is None
        if self.nature is Nature.RESEARCH and not told:
            raise ValueError(
                f"source `{self.id}`: a research names its `protocol` and the day its data is "
                "`kept_until`"
            )
        if self.nature is Nature.CARE_RECORD and not untold:
            raise ValueError(
                f"source `{self.id}`: only a research has a `protocol` and a `kept_until`"
            )
        if len(set(self.tables)) != len(self.tables):
            raise ValueError(f"source `{self.id}` names a table twice")
        return self

    def expired(self, today: date) -> bool:
        return self.kept_until is not None and today > self.kept_until


class Catalogue(Model):
    sources: tuple[Source, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _names_each_source_once(self) -> Self:
        ids = [source.id for source in self.sources]
        if len(ids) != len(set(ids)):
            raise ValueError("source ids must be unique")
        return self

    def source(self, source_id: str) -> Source | None:
        return next((source for source in self.sources if source.id == source_id), None)


class CatalogueError(Exception):
    """The catalogue of sources cannot be used."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("\n".join(problems))
        self.problems = problems


def load_catalogue(path: Path, dictionary: Dictionary) -> Catalogue:
    """The site's catalogue, checked against the tables the dictionary declares."""
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise CatalogueError([f"{path}: cannot be read: {error.strerror}"]) from error
    except (UnicodeDecodeError, yaml.YAMLError) as error:
        raise CatalogueError([f"{path}: is not YAML"]) from error
    try:
        catalogue = Catalogue.model_validate(raw)
    except ValidationError as error:
        raise CatalogueError(
            [
                f"{path}: {'.'.join(str(part) for part in problem['loc'])}: {problem['msg']}"
                for problem in error.errors()
            ]
        ) from error
    problems = []
    for source in catalogue.sources:
        for table in source.tables:
            if table not in dictionary.by_id:
                problems.append(f"{path}: source `{source.id}` names no table: `{table}`")
                continue
            needed = {field.refers for field in dictionary.by_id[table].fields if field.refers}
            problems += [
                f"{path}: source `{source.id}` deposits `{table}` without `{other}`, "
                "which it refers to"
                for other in sorted(needed - set(source.tables))
            ]
    if problems:
        raise CatalogueError(problems)
    return catalogue


def _cell(text: str) -> str:
    """A site's own words, kept inside one cell of a Markdown table."""
    return " ".join(text.split()).replace("\\", "\\\\").replace("|", "\\|")


def render_catalogue(catalogue: Catalogue) -> str:
    """The catalogue as Markdown, for the steering committee and the dossier."""
    lines = [
        "# Catalogue des sources",
        "",
        "Seules ces sources alimentent l'entrepôt : un dépôt d'une autre source est refusé, de "
        "même qu'un dépôt d'une recherche dont la durée de conservation est passée.",
        "",
        "Un même numéro désigne le même patient, ou le même séjour, dans toutes les sources d'une "
        "même numérotation, et dans elles seules.",
        "",
        "| Source | Nature | Justification | Numérotation | Tables déposées | Conservation "
        "| Lignes fautives tolérées |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for source in catalogue.sources:
        nature = NATURE_LABELS[source.nature]
        if source.protocol is not None:
            nature += f" : {_cell(source.protocol)}"
        kept = (
            "celle de l'entrepôt"
            if source.kept_until is None
            else f"jusqu'au {source.kept_until:%d/%m/%Y}"
        )
        tables = ", ".join(f"`{table}`" for table in source.tables)
        lines.append(
            f"| {_cell(source.label)} (`{source.id}`) | {nature} | {_cell(source.justification)} "
            f"| `{source.numbering}` | {tables} | {kept} | {source.tolerated_percent:g} % |"
        )
    lines.append("")
    return "\n".join(lines)
