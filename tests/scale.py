"""How long the warehouse takes on a hospital's volume of made-up data, step by step.

Run by `make scale`, which says how many patients. A step that takes longer
than it may fails the run: what grows faster than the data shows there, and
not on a site. The limits hold for a machine of four processors and eight
gigabytes; they leave it three times what it needs, for they are there to
catch what changes of nature, and not what varies from one machine to another.
"""

from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from datetime import time as time_of_day
from pathlib import Path

import yaml
from psycopg import Connection

from eds.intake.criteria import Criteria, Criterion, Event
from eds.intake.deposit import CheckedDeposit, check_deposit
from eds.intake.dictionary import platform_dictionary
from eds.intake.example import SOURCES, example_catalogue, write_example
from eds.intake.pseudonymise import pseudonymise
from eds.intake.sources import load_catalogue
from eds.nominative.correspondence import Forgotten, Pseudonym, leave
from eds.nominative.keys import Keys
from eds.nominative.renewal import lend, renew, take_back
from eds.projects.copying import copy_due
from eds.projects.declared import Projects
from eds.projects.keeping import keep
from eds.projects.tables import given_tables
from eds.warehouse import completeness
from eds.warehouse.loading import forget, load
from eds.warehouse.retention import purge
from eds.warehouse.selection import select
from tests.databases import Server, running
from tests.warehouse.conftest import rebuild
from tests.warehouse.vocabulary import write_vocabulary

EXTRACTED = datetime(2026, 11, 30, 22, tzinfo=UTC)
# The patients a hospital sees in a day, and the day before which a first purge takes all.
IN_A_DAY = 2000
OLDEST = date(2026, 3, 1)


class Run:
    """One warehouse, its table of correspondence, and what each step took."""

    def __init__(self, server: Server, folder: Path, patients: int) -> None:
        self.server = server
        self.folder = folder
        self.patients = patients
        self.rows = 0
        self.late: list[str] = []
        self.keys = Keys.draw()
        self.dictionary = platform_dictionary()
        (folder / SOURCES).write_text(
            yaml.safe_dump(example_catalogue(self.dictionary)), encoding="utf-8"
        )
        self.catalogue = load_catalogue(folder / SOURCES, self.dictionary)
        self.names = {zone: server.make(zone) for zone in ("nominative", "warehouse", "workspaces")}
        with server.connect(self.names["warehouse"]) as owner:
            write_vocabulary(owner)

    @contextmanager
    def step(self, what: str, *, at_once: float, per_million: float = 0) -> Iterator[None]:
        """Times it, against what it may take: `per_million` seconds for a million rows held."""
        started = time.monotonic()
        yield
        took = time.monotonic() - started
        may = at_once + per_million * self.rows / 1e6
        sys.stdout.write(f"{what:40} {took:8.1f} s   of {may:8.1f}\n")
        sys.stdout.flush()
        if took > may:
            self.late.append(what)

    def nominative(self) -> Connection:
        return self.server.connect(self.names["nominative"], "eds_pseudonymisation")

    def warehouse(self) -> Connection:
        return self.server.connect(self.names["warehouse"], "eds_loading")

    def given(self, patients: int, seed: int, day: int) -> tuple[Path, datetime]:
        """What a source deposits that day."""
        out = self.folder / f"day-{day}"
        extracted = EXTRACTED + timedelta(days=day)
        return write_example(
            out, self.dictionary, patients=patients, seed=seed, extracted_at=extracted
        ), extracted + timedelta(hours=1)

    def checked(self, deposit: Path, received: datetime) -> CheckedDeposit:
        return check_deposit(deposit, self.dictionary, self.catalogue, received)

    def deposits(self) -> None:
        deposit, received = self.given(self.patients, 1, 0)
        self.rows = sum(1 for file in deposit.glob("*.csv") for _ in file.open("rb"))
        sys.stdout.write(f"{self.patients} patients, {self.rows} rows\n")
        with self.step("a first deposit: check", at_once=3, per_million=12):
            checked = self.checked(deposit, received)
        with self.nominative() as nominative, self.warehouse() as warehouse:
            with self.step("a first deposit: pseudonymise", at_once=3, per_million=5):
                given = pseudonymise(checked, nominative, self.keys)
            with self.step("a first deposit: load", at_once=5, per_million=60):
                load(given, warehouse)
            shutil.rmtree(deposit)
            for day in (1, 2):
                checked = self.checked(*self.given(min(IN_A_DAY, self.patients), 1 + day, day))
                with self.step(f"the deposit of day {day}", at_once=20, per_million=3):
                    load(pseudonymise(checked, nominative, self.keys), warehouse)

    def questions(self) -> None:
        criteria = Criteria(having=(Criterion(event=Event.DIAGNOSIS, codes=("E11",)),))
        with self.warehouse() as warehouse:
            with self.step("whom a study describes", at_once=2, per_million=1):
                select(warehouse, self.dictionary, criteria, 10_000)
            with self.step("how complete it is", at_once=2, per_million=1):
                completeness.measure(warehouse)
            ((someone,),) = warehouse.execute(
                "select encode(pseudonym, 'hex') from core.person order by pseudonym limit 1"
            ).fetchall()
            with self.step("someone leaves", at_once=2):
                forget(Forgotten((Pseudonym(someone),), ()), warehouse)

    def projects(self) -> None:
        """One that is given everything a project may be."""
        now = EXTRACTED + timedelta(days=2)
        declared = Projects.model_validate(
            {
                "projects": [
                    {
                        "id": "everything",
                        "title": "A made-up study of everyone",
                        "opinion": {
                            "reference": "MADE-UP",
                            "given_on": now.date(),
                            "favourable": True,
                        },
                        "ends_on": now.date() + timedelta(days=365),
                        "cohort": True,
                        "tables": {
                            name: {"columns": held.asked} for name, held in given_tables().items()
                        },
                        "members": [{"id": "someone"}],
                    }
                ]
            }
        )
        with (
            self.server.connect(self.names["warehouse"], "eds_projects") as warehouse,
            self.server.connect(self.names["workspaces"], "eds_extraction") as workspace,
        ):
            with self.step("a project opens", at_once=2):
                said = list(keep(warehouse, workspace, declared, now.date()))
            for what, when in (("first", now), ("next", now + timedelta(days=1))):
                with self.step(f"the {what} copy of a project", at_once=3, per_million=6):
                    said += copy_due(warehouse, workspace, lambda: declared, when, time_of_day(1))
            with self.step("a minute of the projects", at_once=2, per_million=0.5):
                said += keep(warehouse, workspace, declared, now.date())
        if failed := [line.text for line in said if line.failed]:
            raise RuntimeError("; ".join(failed))

    def nights(self) -> None:
        def leaves(gone: object) -> None:
            leave(nominative, gone)  # type: ignore[arg-type]

        with self.nominative() as nominative, self.warehouse() as warehouse:
            today = (EXTRACTED + timedelta(days=3)).date()
            with self.step("a night, nothing too old", at_once=2, per_million=1):
                purge(warehouse, date(1990, 1, 1), today, {}, [], leaves)
            with self.step("a night, two thirds too old", at_once=5, per_million=20):
                purge(warehouse, OLDEST, today, {}, [], leaves)

    def renewals(self) -> None:
        with (
            self.server.connect(self.names["warehouse"]) as warehouse,
            self.step("a new vocabulary", at_once=5, per_million=8),
        ):
            rebuild(warehouse)
        new = Keys.draw()
        with (
            self.server.connect(self.names["nominative"]) as owner,
            self.nominative() as nominative,
            self.step("new keys", at_once=2, per_million=3),
        ):
            lend(owner)
            renew(nominative, self.keys, new)
            take_back(owner)
        self.keys = new


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--patients", type=int, default=50_000)
    patients = parser.parse_args().patients
    with running() as server, tempfile.TemporaryDirectory() as folder:
        run = Run(server, Path(folder), patients)
        run.deposits()
        run.questions()
        run.projects()
        run.renewals()
        run.nights()
    for what in run.late:
        sys.stderr.write(f"{what}: longer than it may\n")
    return 1 if run.late else 0


if __name__ == "__main__":
    sys.exit(main())
