"""Says, month by month, how complete what each source deposited is.

A warehouse that lacks a laboratory's results for three months looks like a
hospital that prescribed no analysis. Nothing in the rows tells: it shows
only against the months around. For each source, each type of stay and each
table, the report gives the share of the stays that have at least one row,
since when it is at its usual level, and the months it falls below half of it.

It judges what came, not whether it is right, and gives numbers alone: no row
is in it, and a number below eleven is not written.
"""

from __future__ import annotations

import csv
import io
import os
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import date
from itertools import groupby
from pathlib import Path
from statistics import median
from typing import LiteralString, NamedTuple

from psycopg import Connection
from psycopg.sql import SQL, Identifier

# What is looked for during a stay, in the dictionary's order.
DURING_A_STAY = (
    "passage",
    "diagnostic",
    "acte",
    "biologie",
    "mesure",
    "prescription",
    "administration",
)
STAY = "sejour"
# A month with fewer stays says nothing: one more or one less would change its share.
FEWEST_STAYS = 30
# A month is low when it has less than this part of what is usual.
LOW = 0.5
# The smallest number that is written down.
SMALLEST = 11

_STAYS: LiteralString = """
create temp table stay_of on commit drop as
select distinct on (deposit.source, sejour.sejour_id)
    deposit.source, sejour.sejour_id, sejour.type_sejour as kind,
    date_trunc('month', sejour.date_debut)::date as month
from core.sejour join core.deposit using (deposit_id)
order by deposit.source, sejour.sejour_id, sejour.row_id desc
"""
_COUNTED: LiteralString = """
select stay_of.source, stay_of.kind, stay_of.month, count(*), count(seen.sejour_id)
from stay_of
left join (
    select distinct deposit.source, held.sejour_id
    from {} as held join core.deposit using (deposit_id)
    where held.sejour_id is not null
) as seen on seen.source = stay_of.source and seen.sejour_id = stay_of.sejour_id
group by stay_of.source, stay_of.kind, stay_of.month
"""
_ROWS: LiteralString = """
select deposit.source, count(*), count(*) filter (where held.sejour_id is null)
from {} as held join core.deposit using (deposit_id) group by deposit.source
"""


class Month(NamedTuple):
    """The stays of one type that began in a month, and those with a row of the table."""

    month: date
    stays: int
    seen: int

    @property
    def share(self) -> float:
        return self.seen / self.stays if self.stays else 0.0


@dataclass(frozen=True)
class Series:
    """A table, or the stays themselves, through the months of one source and one type of stay."""

    source: str
    kind: str
    table: str
    # Every month from the first to the last, whole: the one of the last extraction is not.
    months: tuple[Month, ...]

    def _level(self, month: Month) -> float:
        return month.stays if self.table == STAY else month.share

    @property
    def _judged(self) -> tuple[Month, ...]:
        if self.table == STAY:
            return self.months
        return tuple(month for month in self.months if month.stays >= FEWEST_STAYS)

    @property
    def usual(self) -> float | None:
        """The median of the months with something to show; None when nothing can be judged."""
        levels = [level for month in self._judged if (level := self._level(month)) > 0]
        if self.table == STAY:
            enough = bool(levels) and median(levels) >= FEWEST_STAYS
        else:
            enough = bool(levels) and sum(month.seen for month in self.months) >= SMALLEST
        return median(levels) if enough else None

    @property
    def since(self) -> date | None:
        """The first month at the usual level: a system put in use, or the first one extracted."""
        usual = self.usual
        if usual is None:
            return None
        return next(m.month for m in self._judged if self._level(m) >= LOW * usual)

    @property
    def low(self) -> tuple[date, ...]:
        """The months since then that hold less than half of what is usual."""
        usual, since = self.usual, self.since
        if usual is None or since is None:
            return ()
        return tuple(
            m.month for m in self._judged if m.month > since and self._level(m) < LOW * usual
        )


class Held(NamedTuple):
    """The rows of a table a source deposited, and those that name no stay."""

    rows: int
    without_stay: int


@dataclass(frozen=True)
class Completeness:
    # By source, the day of its last extraction.
    extracted_on: dict[str, date]
    # By source and table.
    held: dict[tuple[str, str], Held]
    series: tuple[Series, ...]


def _next(month: date) -> date:
    return date(month.year + month.month // 12, month.month % 12 + 1, 1)


def _whole(found: Iterable[Month], until: date) -> Iterator[Month]:
    """Every month between the first and the one before `until`, those without a stay too."""
    by_month = {one.month: one for one in found}
    month = min(by_month)
    while month < until:
        yield by_month.get(month, Month(month, 0, 0))
        month = _next(month)


def measure(connection: Connection) -> Completeness:
    """Reads the warehouse as it is at one moment; no deposit waits for it."""
    with connection.transaction():
        connection.execute("set transaction isolation level repeatable read")
        extracted_on = {
            str(source): day
            for source, day in connection.execute(
                "select source, max(extracted_at)::date from core.deposit group by source"
            )
        }
        connection.execute(_STAYS)
        connection.execute("analyze stay_of")
        held, series = {}, []
        for table in DURING_A_STAY:
            name = Identifier("core", table)
            for source, rows, without in connection.execute(SQL(_ROWS).format(name)):
                held[str(source), table] = Held(rows, without)
            counted = sorted(connection.execute(SQL(_COUNTED).format(name)).fetchall())
            for (source, kind), found in groupby(counted, key=lambda row: (row[0], row[1])):
                until = extracted_on[source].replace(day=1)
                months = tuple(_whole((Month(*row[2:]) for row in found), until))
                if table == DURING_A_STAY[0]:
                    series.append(Series(source, kind, STAY, months))
                if (source, table) in held:
                    series.append(Series(source, kind, table, months))
    order = (STAY, *DURING_A_STAY)
    series.sort(key=lambda one: (one.source, one.kind, order.index(one.table)))
    return Completeness(extracted_on, held, tuple(series))


def _number(count: int) -> str:
    return f"moins de {SMALLEST}" if 0 < count < SMALLEST else f"{count}"


def _months(months: Sequence[date]) -> str:
    """The months, and each run of them as its first and its last."""
    runs: list[list[date]] = []
    for month in months:
        if runs and _next(runs[-1][-1]) == month:
            runs[-1].append(month)
        else:
            runs.append([month])
    said = [
        f"{run[0]:%m/%Y}" if len(run) == 1 else f"de {run[0]:%m/%Y} à {run[-1]:%m/%Y}"
        for run in runs
    ]
    return ", ".join(said) or "aucun"


def _line(one: Series, total: int, seen: int) -> str:
    if one.table == STAY or not total:
        share = ""
    elif 0 < seen < SMALLEST:
        # A share of a number one knows is a number too.
        share = _number(seen)
    else:
        share = f"{100 * seen / total:.0f} %"
    usual, since = one.usual, one.since
    if usual is None or since is None:
        judged = "trop peu pour juger | |"
    else:
        level = f"{usual:.0f}" if one.table == STAY else f"{100 * usual:.0f} %"
        judged = f"{level} | {since:%m/%Y} | {_months(one.low)}"
    return f"| `{one.kind}` | `{one.table}` | {_number(total)} | {share} | {judged} |"


def render(found: Completeness) -> str:
    """The report in French, for the team that runs the warehouse and those of its sources."""
    lines = [
        "# Complétude de l'entrepôt",
        "",
        "Pour chaque source et chaque type de séjour : le nombre de séjours par mois, puis, pour "
        "chaque table, la part des séjours qui en ont au moins une ligne. La valeur habituelle est "
        f"la médiane des mois d'au moins {FEWEST_STAYS} séjours. Un mois est bas quand il en a "
        "moins de la moitié, une fois ce niveau atteint une première fois : c'est sans doute un "
        "trou dans ce que la source a extrait, à vérifier avec son équipe. Le mois de la dernière "
        "extraction, incomplet, n'est pas compté.",
        "",
        "Ce rapport dit ce qui est arrivé, non si c'est exact. Il ne contient aucune donnée "
        f"individuelle, et un effectif de moins de {SMALLEST} n'y est pas écrit.",
    ]
    for source, day in sorted(found.extracted_on.items()):
        mine = [one for one in found.series if one.source == source]
        lines += ["", f"## Source `{source}`", "", f"Dernière extraction : {day:%d/%m/%Y}."]
        absent = [table for table in DURING_A_STAY if (source, table) not in found.held]
        if absent:
            lines += ["", f"Aucune ligne de : {', '.join(f'`{table}`' for table in absent)}."]
        if mine:
            lines += [
                "",
                "| Type de séjour | Table | Séjours | Renseignés | Mois habituel | Depuis "
                "| Mois bas |",
                "| --- | --- | ---: | ---: | ---: | --- | --- |",
            ]
        for one in mine:
            total = sum(month.stays for month in one.months)
            lines.append(_line(one, total, sum(month.seen for month in one.months)))
        apart = [
            f"{_number(count.without_stay)} sur {_number(count.rows)} de `{table}`"
            for (whose, table), count in sorted(found.held.items())
            if whose == source and count.without_stay
        ]
        if apart:
            lines += ["", f"Lignes sans séjour, qui ne sont pas comptées ici : {', '.join(apart)}."]
    if not found.extracted_on:
        lines += ["", "Aucun dépôt n'a encore été chargé."]
    lines.append("")
    return "\n".join(lines)


COLUMNS = ("source", "type_sejour", "table", "mois", "sejours", "renseignes")


def _written(count: int) -> int | str:
    """Left empty when it is too small to be written; zero is not."""
    return "" if 0 < count < SMALLEST else count


def _numbers(found: Completeness) -> str:
    """Each month of each series, as comma-separated text."""
    written = io.StringIO(newline="")
    lines = csv.writer(written, lineterminator="\n")
    lines.writerow(COLUMNS)
    for one in found.series:
        for month in one.months:
            seen = month.stays if one.table == STAY else month.seen
            lines.writerow(
                (
                    one.source,
                    one.kind,
                    one.table,
                    f"{month.month:%Y-%m}",
                    _written(month.stays),
                    _written(seen),
                )
            )
    return written.getvalue()


def write(found: Completeness, folder: Path) -> None:
    """The report, and beside it the numbers of each month, for whoever draws them."""
    for name, text in (("completeness.md", render(found)), ("completeness.csv", _numbers(found))):
        new = folder / f".{name}.new"
        new.unlink(missing_ok=True)
        with os.fdopen(
            os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8"
        ) as file:
            file.write(text)
        new.replace(folder / name)
