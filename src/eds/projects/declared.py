"""The projects a site declares: who works on what, until when, and on whose opinion.

A site writes them in one file, beside its inventory, from the opinions of
its scientific and ethics committee. The file is the whole of it: a project
that is not in it has no workspace, and someone who is not among its members
reads nothing.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from datetime import date
from pathlib import Path
from typing import Annotated, Literal, Self

import yaml
from pydantic import Field, StringConstraints, ValidationError, model_validator

from eds.compliance.model import Model, Text
from eds.intake.criteria import MOST_CODES, Code, Year, is_code
from eds.projects.tables import PERSON, given_tables

# An account is named after its project and its member, and PostgreSQL keeps 63 characters.
LONGEST_PROJECT, LONGEST_MEMBER = 16, 40
ProjectId = Annotated[
    str, StringConstraints(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$", max_length=LONGEST_PROJECT)
]
# As the identity provider knows them.
MemberId = Annotated[
    str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9._@-]*$", max_length=LONGEST_MEMBER)
]
SEXES = {"f": "femmes", "h": "hommes"}


class Opinion(Model):
    """What the committee answered, and where that is written down."""

    reference: Text
    given_on: date
    favourable: bool


class People(Model):
    """Whom the project is about."""

    born_from: Year | None = None
    born_until: Year | None = None
    sex: Literal["f", "h"] | None = None

    @model_validator(mode="after")
    def _in_order(self) -> Self:
        if self.born_from and self.born_until and self.born_from > self.born_until:
            raise ValueError("the last year of birth comes before the first")
        return self


class Period(Model):
    """The days the project is about."""

    since: date | None = None
    until: date | None = None

    @model_validator(mode="after")
    def _in_order(self) -> Self:
        if self.since and self.until and self.since > self.until:
            raise ValueError("it ends before it begins")
        return self


class Member(Model):
    id: MemberId
    # The project's last day, unless theirs comes first.
    until: date | None = None


class Asked(Model):
    """What a project asks for of one table."""

    # Besides those that come with it.
    columns: tuple[str, ...] = ()
    # The rows of these codes alone. A code stands for all that begin with it.
    codes: tuple[Code, ...] = Field(default=(), max_length=MOST_CODES)


class Project(Model):
    id: ProjectId
    title: Text
    opinion: Opinion
    ends_on: date
    # Followed over time: it may gain people, and their data goes on coming in.
    cohort: bool = False
    people: People = People()
    period: Period = Period()
    # The table of people always comes.
    tables: Mapping[str, Asked] = Field(min_length=1)
    members: tuple[Member, ...] = ()

    @model_validator(mode="after")
    def _holds_together(self) -> Self:
        if self.ends_on < self.opinion.given_on:
            raise ValueError("it ends before its opinion was given")
        names = [member.id for member in self.members]
        if len(set(names)) != len(names):
            raise ValueError("a member is named twice")
        late = [one.id for one in self.members if one.until and one.until > self.ends_on]
        if late:
            raise ValueError(f"`{late[0]}` would stay after it ends")
        known = given_tables()
        for table, asked in self.tables.items():
            columns = asked.columns
            if table not in known:
                raise ValueError(f"no project is given a table `{table}`")
            for column in columns:
                if column in known[table].given or column == known[table].key:
                    raise ValueError(f"`{table}.{column}` comes with the table: do not name it")
                if column not in known[table].asked:
                    raise ValueError(f"no project is given a column `{table}.{column}`")
            if len(set(columns)) != len(columns):
                raise ValueError(f"`{table}` names a column twice")
            coded = known[table].coded
            if asked.codes and coded is None:
                raise ValueError(f"the rows of `{table}` bear no code")
            for code in asked.codes:
                if coded and not is_code(coded.event, code):
                    raise ValueError(f"`{code}` is no code of a {coded.event} (`{table}`)")
        return self

    def open(self, today: date) -> bool:
        return self.opinion.favourable and today <= self.ends_on

    def admitted(self, today: date) -> frozenset[str]:
        """Who may read its workspace that day."""
        if not self.open(today):
            return frozenset()
        return frozenset(one.id for one in self.members if one.until is None or today <= one.until)

    def asked(self) -> dict[str, Asked]:
        """What it asks for, by table, people first."""
        return {PERSON: Asked(), **self.tables}

    def whom(self) -> str:
        """What its people and their days were chosen by."""
        said = self.model_dump(mode="json", include={"cohort", "people", "period"})
        return json.dumps(said, sort_keys=True)

    def scope(self) -> str:
        """What its copy depends on: two that say the same need no other copy."""
        tables = {
            table: [sorted(asked.columns), sorted(asked.codes)]
            for table, asked in self.asked().items()
        }
        return json.dumps([self.whom(), tables], sort_keys=True)


class Projects(Model):
    projects: tuple[Project, ...] = ()

    @model_validator(mode="after")
    def _names_each_once(self) -> Self:
        ids = [project.id for project in self.projects]
        if len(ids) != len(set(ids)):
            raise ValueError("project ids must be unique")
        return self

    def open(self, today: date) -> dict[str, Project]:
        return {project.id: project for project in self.projects if project.open(today)}

    @property
    def by_id(self) -> dict[str, Project]:
        return {project.id: project for project in self.projects}


class ProjectsError(Exception):
    """The site's file of projects cannot be used."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("\n".join(problems))
        self.problems = problems


def load_projects(path: Path, today: date) -> Projects:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise ProjectsError([f"{path}: cannot be read: {error.strerror}"]) from error
    except (UnicodeDecodeError, yaml.YAMLError) as error:
        raise ProjectsError([f"{path}: is not YAML"]) from error
    try:
        declared = Projects.model_validate(raw)
    except ValidationError as error:
        raise ProjectsError(
            [
                f"{path}: {'.'.join(str(part) for part in problem['loc'])}: {problem['msg']}"
                for problem in error.errors()
            ]
        ) from error
    early = [one.id for one in declared.projects if one.opinion.given_on > today]
    if early:
        raise ProjectsError([f"{path}: the opinion on `{one}` is yet to be given" for one in early])
    return declared


def _cell(text: str) -> str:
    """A site's own words, kept inside one cell of a Markdown table."""
    return " ".join(text.split()).replace("\\", "\\\\").replace("|", "\\|")


def _typeset(text: str) -> str:
    """As French is printed."""
    return text.replace("'", "\N{RIGHT SINGLE QUOTATION MARK}").replace(" :", "\N{NO-BREAK SPACE}:")


def _about(project: Project) -> Iterator[str]:
    people, period = project.people, project.period
    yield SEXES[people.sex] if people.sex else "femmes et hommes"
    if people.born_from:
        yield f"naissance à partir de {people.born_from}"
    if people.born_until:
        yield f"naissance jusqu'en {people.born_until}"
    if period.since:
        yield f"données à partir du {period.since:%d/%m/%Y}"
    if period.until:
        yield f"données jusqu'au {period.until:%d/%m/%Y}"


def render_projects(declared: Projects, today: date) -> str:
    """The projects as Markdown, for the committee that gives its opinion on them."""
    lines = [
        "# Projets",
        "",
        "Un projet n'a d'espace de travail que sur avis favorable, et jusqu'à sa fin. Ses membres "
        "y lisent ces données et aucune autre, sous des pseudonymes tirés pour lui seul.",
        "",
        "Une ligne est de la période demandée par le jour où elle commence. La fin d'un séjour "
        "ou d'un traitement vient avec lui, même si elle est postérieure.",
    ]
    for project in declared.projects:
        opinion = project.opinion
        if not opinion.favourable:
            state = "non ouvert : avis défavorable"
        elif project.open(today):
            state = f"ouvert jusqu'au {project.ends_on:%d/%m/%Y}"
        else:
            state = f"terminé le {project.ends_on:%d/%m/%Y}"
        members = ", ".join(
            f"`{one.id}`" + (f" (jusqu'au {one.until:%d/%m/%Y})" if one.until else "")
            for one in project.members
        )
        lines += [
            "",
            f"## {_cell(project.title)} (`{project.id}`)",
            "",
            f"- État : {state}",
            f"- Avis : {_cell(opinion.reference)}, {opinion.given_on:%d/%m/%Y}, "
            f"{'favorable' if opinion.favourable else 'défavorable'}",
            f"- Suivi de cohorte : {'oui' if project.cohort else 'non'}",
            f"- Périmètre : {', '.join(_about(project))}",
            f"- Membres : {members or 'aucun'}",
            "",
            "| Table | Colonnes toujours remises | Colonnes demandées | Lignes |",
            "| --- | --- | --- | --- |",
        ]
        for table, wanted in project.asked().items():
            held = given_tables()[table]
            always = ", ".join(f"`{column}`" for column in dict.fromkeys((held.key, *held.given)))
            asked = ", ".join(f"`{column}`" for column in wanted.columns) or "aucune"
            codes = ", ".join(f"`{code}`" for code in wanted.codes)
            rows = f"celles dont le code commence par {codes}" if codes else "toutes"
            lines.append(f"| `{table}` | {always} | {asked} | {rows} |")
    if not declared.projects:
        lines += ["", "Aucun projet n'est déclaré."]
    lines.append("")
    return _typeset("\n".join(lines))
