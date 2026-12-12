"""Reads what the forms say, and tells what is wrong with it, field by field.

Medical criteria are typed line by line, on a page without a script: to add
a line or take one away, the form is sent and comes back as it was typed.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

from eds.intake.criteria import (
    EARLIEST_BIRTH,
    MOST_CODES,
    MOST_CRITERIA,
    Comparison,
    Criteria,
    Criterion,
    Event,
    is_code,
)
from eds.intake.dictionary import platform_dictionary
from eds.intake.values import SHAPES, Kind
from eds.reidentification.texts import texts

SEPARATORS = re.compile(r"[\s,;]+")
WITHOUT = "sans"
LONGEST_SHOWN = 20


class FormError(Exception):
    """What was typed cannot be taken; `problems` says why, by field."""

    def __init__(self, problems: Mapping[str, str]) -> None:
        super().__init__(", ".join(problems))
        self.problems = problems


@dataclass(frozen=True)
class Line:
    """One criterion as it was typed, right or wrong."""

    event: Event
    typed: Mapping[str, str] = field(default_factory=dict)


def day(typed: str) -> date | None:
    """A day as a browser sends it, or as someone types it."""
    for form in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(typed.strip(), form).date()  # noqa: DTZ007 - a day has no hour
        except ValueError:
            continue
    return None


def lines(form: Mapping[str, str]) -> list[Line]:
    """The criteria of a form: the fields of the first begin with `0-`."""
    found = []
    for place in range(MOST_CRITERIA):
        try:
            event = Event(form.get(f"{place}-nature", ""))
        except ValueError:
            continue
        start = f"{place}-"
        typed = {name[len(start) :]: said for name, said in form.items() if name.startswith(start)}
        found.append(Line(event, typed))
    return found


def edited(form: Mapping[str, str]) -> list[Line] | None:
    """The criteria with the line that was asked for, or without the one taken away."""
    held = lines(form)
    if "ajouter" in form:
        try:
            added = Event(form["ajouter"])
        except ValueError:
            return held
        return [*held, Line(added)][:MOST_CRITERIA]
    if "retirer" in form:
        return [line for place, line in enumerate(held) if form["retirer"] != str(place)]
    return None


def as_typed(criteria: Criteria) -> tuple[list[Line], dict[str, str]]:
    """Criteria already recorded, as someone would type them again."""
    found = []
    for sense, some in (("avec", criteria.having), (WITHOUT, criteria.without)):
        for one in some:
            typed = {
                "sens": sense,
                "codes": " ".join(one.codes),
                "depuis": one.since.isoformat() if one.since else "",
                "jusqua": one.until.isoformat() if one.until else "",
                "compare": one.comparison.value if one.comparison else "",
                "valeur": f"{one.value:f}".replace(".", ",") if one.value is not None else "",
            }
            found.append(Line(one.event, typed))
    people = {
        "sexe": criteria.sex or "",
        "ne-depuis": str(criteria.born_from or ""),
        "ne-jusqua": str(criteria.born_until or ""),
    }
    return found, people


def _codes(line: Line) -> tuple[list[str], str | None]:
    said = texts().problems
    typed = line.typed.get("codes", "").upper()
    if line.event is not Event.RESULT:
        # A diagnosis is often written with the point deposits leave out.
        typed = typed.replace(".", "")
    codes = [one for one in dict.fromkeys(SEPARATORS.split(typed)) if one]
    if line.event is Event.RESULT:
        known = {analysis.code for analysis in platform_dictionary().analyses}
        return codes, None if len(codes) == 1 and codes[0] in known else said["analysis"]
    if not codes:
        return codes, said["no-code"]
    if len(codes) > MOST_CODES:
        return codes, said["too-many-codes"].format(count=MOST_CODES)
    for one in codes:
        if not is_code(line.event, one):
            example = texts().events[line.event].example
            return codes, said["not-codes"].format(code=one[:LONGEST_SHOWN], example=example)
    return codes, None


def _criterion(line: Line, place: int, problems: dict[str, str]) -> Criterion | None:
    said, typed, before = texts().problems, line.typed, len(problems)
    codes, problem = _codes(line)
    if problem:
        problems[f"{place}-codes"] = problem
    days: dict[str, date | None] = {}
    for name in ("depuis", "jusqua"):
        days[name] = day(typed.get(name, ""))
        if typed.get(name, "").strip() and days[name] is None:
            problems[f"{place}-{name}"] = said["day"]
    since, until = days["depuis"], days["jusqua"]
    if since and until and since > until:
        problems[f"{place}-jusqua"] = said["days-crossed"]
    comparison = value = None
    if line.event is Event.RESULT and typed.get("compare", ""):
        number = typed.get("valeur", "").strip().replace(",", ".")
        try:
            comparison = Comparison(typed["compare"])
        except ValueError:
            problems[f"{place}-compare"] = said["comparison"]
        if SHAPES[Kind.NUMBER].fullmatch(number):
            value = Decimal(number)
        else:
            problems[f"{place}-valeur"] = said["number"]
    elif line.event is Event.RESULT and typed.get("valeur", "").strip():
        problems[f"{place}-compare"] = said["comparison"]
    if len(problems) > before:
        return None
    return Criterion(
        event=line.event,
        codes=tuple(codes),
        since=since,
        until=until,
        comparison=comparison,
        value=value,
    )


def _year(form: Mapping[str, str], name: str, today: date, problems: dict[str, str]) -> int | None:
    typed = form.get(name, "").strip()
    if not typed:
        return None
    if re.fullmatch(r"[0-9]{4}", typed) and EARLIEST_BIRTH <= int(typed) <= today.year:
        return int(typed)
    problems[name] = texts().problems["year"].format(first=EARLIEST_BIRTH, last=today.year)
    return None


def criteria(
    form: Mapping[str, str], typed: Sequence[Line], today: date, problems: dict[str, str]
) -> Criteria | None:
    """The criteria that were typed; what is wrong with them goes to `problems`."""
    said, before = texts().problems, len(problems)
    read = [_criterion(line, place, problems) for place, line in enumerate(typed)]
    senses = [line.typed.get("sens", "") for line in typed]
    if all(sense == WITHOUT for sense in senses):
        problems["criteres"] = said["no-criterion"]
    sex = form.get("sexe", "")
    if sex not in ("", "f", "h"):
        problems["sexe"] = said["sex"]
    born_from, born_until = (
        _year(form, name, today, problems) for name in ("ne-depuis", "ne-jusqua")
    )
    if born_from and born_until and born_from > born_until:
        problems["ne-jusqua"] = said["years-crossed"]
    if len(problems) > before:
        return None
    held = [(sense, one) for sense, one in zip(senses, read, strict=True) if one is not None]
    return Criteria.model_validate(
        {
            "having": tuple(one for sense, one in held if sense != WITHOUT),
            "without": tuple(one for sense, one in held if sense == WITHOUT),
            "sex": sex or None,
            "born_from": born_from,
            "born_until": born_until,
        }
    )
