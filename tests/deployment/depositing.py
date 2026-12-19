"""Made-up patients, deposited as a source does, from its folder to the warehouse.

The lab alone does it: its inventory names a machine that plays a source
(`sends_made_up_deposits`). A site whose warehouse holds anyone names none,
and is observed without this trial.
"""

from __future__ import annotations

import csv
import json
import subprocess
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from eds.intake.deposit import read_manifest
from eds.intake.dictionary import (
    OPPOSES,
    OPPOSITION,
    PATIENT,
    STAY,
    WHO,
    platform_dictionary,
)
from eds.intake.example import seal, write_example
from eds.intake.transit import ACCOUNT, QUIET
from eds.network.matrix import FlowMatrix, Zone
from eds.network.topology import Topology
from tests.deployment.directory import port_of

# The machine that plays a source, in the inventory.
SENDER = "sends_made_up_deposits"
PLAYBOOK = Path(__file__).with_name("deposit.yml")
DEPLOY = Path(__file__).parents[2] / "deploy"
PATIENTS = 20
# The first of them, who opposes being in the warehouse once there.
OPPOSED = "IPP0000001"
# The one who asks, at the restricted team's door, to leave. That is for ever:
# each run gives them, and their stays, numbers nobody had before.
LEAVING = "IPP0000003"
# A patient's weight, as the dictionary codes it; how a stay ends that someone died in.
WEIGHT, DIED = "29463-7", "9"
# A deposit is taken a minute after its last change, when the timer next looks.
WAIT_SECONDS = int(QUIET.total_seconds()) + 240
ANSIBLE_SECONDS = WAIT_SECONDS + 300


@dataclass(frozen=True)
class DepositTrial:
    """What the door let a source do, and what became of what it deposited."""

    source: str
    # One the check accepts; the next, in which a patient opposes; one the check refuses.
    right: str
    opposing: str
    wrong: str
    # The number of the patient who then asks to leave (`reidentifying.py`).
    leaving: str
    # The most each patient weighed, who is alive and does not oppose: whom a study may look for.
    weights: dict[str, Decimal]
    # What the source tried besides depositing, and whether it could.
    tried: dict[str, Any]
    sent: dict[str, bool]
    reports: dict[str, dict[str, Any] | None]
    # What its folder still held at the end.
    left: list[str]


def _rows(folder: Path, table: str) -> list[dict[str, str]]:
    with (folder / f"{table}.csv").open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def _weights(folder: Path) -> dict[str, Decimal]:
    """What the files of a deposit say, read without the product."""
    dead = {row[WHO] for row in _rows(folder, PATIENT) if row["date_deces"]}
    dead |= {row[WHO] for row in _rows(folder, STAY) if row["mode_sortie"] == DIED}
    found: dict[str, Decimal] = {}
    for row in _rows(folder, "mesure"):
        if row["code_loinc"] == WEIGHT and row[WHO] not in dead | {OPPOSED}:
            found[row[WHO]] = max(found.get(row[WHO], Decimal(0)), Decimal(row["valeur"]))
    return found


def _oppose(folder: Path, now: datetime) -> None:
    """Adds to a deposit, as its source would, that one of its patients opposes."""
    said = read_manifest(folder)
    with (folder / f"{OPPOSITION}.csv").open("a", encoding="utf-8", newline="") as file:
        csv.writer(file, lineterminator="\n").writerow(
            (OPPOSED, OPPOSES, "guichet", now.date().isoformat())
        )
    rows = {table: held.rows for table, held in said.tables.items()}
    rows[OPPOSITION] += 1
    seal(folder, said.source, said.deposit, said.extracted_at, rows)


def _renumber(folder: Path, run: str) -> str:
    """Gives the patient who leaves numbers of this run; returns theirs."""
    said = read_manifest(folder)
    stays = [row["sejour_id"] for row in _rows(folder, STAY) if row[WHO] == LEAVING]
    renamed = {one: f"{one}-{run}" for one in (LEAVING, *stays)}
    for table in said.tables:
        path = folder / f"{table}.csv"
        with path.open(encoding="utf-8", newline="") as file:
            rows = [[renamed.get(value, value) for value in row] for row in csv.reader(file)]
        with path.open("w", encoding="utf-8", newline="") as file:
            csv.writer(file, lineterminator="\n").writerows(rows)
    rows_of = {table: held.rows for table, held in said.tables.items()}
    seal(folder, said.source, said.deposit, said.extracted_at, rows_of)
    return renamed[LEAVING]


def _made_up(scratch: Path, now: datetime) -> tuple[tuple[str, ...], str]:
    """The deposits, and who of them leaves.

    They are named after this minute, so that a later run's come after them.
    """
    names, leaving = [], ""
    for step in range(3):
        number = 3 * (now.hour * 60 + now.minute) + step
        folder = write_example(
            scratch / f"made-{step}",
            platform_dictionary(),
            patients=PATIENTS,
            seed=1,
            extracted_at=now,
            number=number,
        )
        leaving = _renumber(folder, f"{now:%Y%m%d%H%M%S}")
        names.append(folder.name)
        folder.rename(scratch / "deposits" / folder.name)
    return tuple(names), leaving


def try_deposit(
    inventory: Path,
    listed: dict[str, Any],
    topology: Topology,
    matrix: FlowMatrix,
    scratch: Path,
) -> DepositTrial | None:
    """Deposits made-up patients, when the inventory names a machine to do it from."""
    hostvars: dict[str, dict[str, Any]] = listed.get("_meta", {}).get("hostvars", {})
    senders = sorted(name for name, held in hostvars.items() if held.get(SENDER))
    if not senders:
        return None
    source: str = hostvars[senders[0]][SENDER]["source"]
    (scratch / "deposits").mkdir()
    now = datetime.now(UTC).replace(microsecond=0)
    (right, opposing, wrong), leaving = _made_up(scratch, now)
    _oppose(scratch / "deposits" / opposing, now)
    (scratch / "deposits" / wrong / "courrier.txt").write_text("made up", encoding="utf-8")
    out = scratch / "answers.json"
    variables = scratch / "request.json"
    variables.write_text(
        json.dumps(
            {
                "sender": senders[0],
                "warehouse": topology.in_zone(Zone.WAREHOUSE)[0].name,
                "folder": str(scratch / "deposits"),
                "deposits": [right, opposing, wrong],
                "door": {
                    "address": str(topology.in_zone(Zone.INTAKE)[0].address),
                    "port": port_of(matrix, "deposits"),
                    "account": f"{ACCOUNT}{source}",
                },
                "wait": WAIT_SECONDS,
                "out": str(out),
            }
        ),
        encoding="utf-8",
    )
    try:
        done = subprocess.run(  # noqa: S603 - a fixed tool, arguments passed as a list
            [
                str(Path(sys.executable).with_name("ansible-playbook")),
                "--inventory",
                str(inventory.resolve()),
                "--limit",
                f"{senders[0]},{topology.in_zone(Zone.WAREHOUSE)[0].name}",
                "--extra-vars",
                f"@{variables}",
                str(PLAYBOOK),
            ],
            cwd=DEPLOY,
            capture_output=True,
            text=True,
            check=False,
            timeout=ANSIBLE_SECONDS,
        )
    except subprocess.TimeoutExpired:
        pytest.fail(f"{senders[0]} did not deposit in {ANSIBLE_SECONDS} s", pytrace=False)
    if done.returncode != 0:
        pytest.fail(f"{senders[0]} could not deposit:\n{done.stdout}", pytrace=False)
    answers = json.loads(out.read_text(encoding="utf-8"))
    return DepositTrial(
        source=source,
        right=right,
        opposing=opposing,
        wrong=wrong,
        leaving=leaving,
        weights=_weights(scratch / "deposits" / opposing),
        **answers,
    )
