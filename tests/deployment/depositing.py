"""Made-up patients, deposited as a source does, from its folder to the warehouse.

The lab alone does it: its inventory names a machine that plays a source
(`sends_made_up_deposits`). A site whose warehouse holds anyone names none,
and is observed without this trial.
"""

from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from eds.intake.dictionary import platform_dictionary
from eds.intake.example import write_example
from eds.intake.transit import ACCOUNT, QUIET
from eds.network.matrix import FlowMatrix, Zone
from eds.network.topology import Topology
from tests.deployment.directory import port_of

# The machine that plays a source, in the inventory.
SENDER = "sends_made_up_deposits"
PLAYBOOK = Path(__file__).with_name("deposit.yml")
DEPLOY = Path(__file__).parents[2] / "deploy"
PATIENTS = 20
# A deposit is taken a minute after its last change, when the timer next looks.
WAIT_SECONDS = int(QUIET.total_seconds()) + 240
ANSIBLE_SECONDS = WAIT_SECONDS + 300


@dataclass(frozen=True)
class DepositTrial:
    """What the door let a source do, and what became of what it deposited."""

    source: str
    # One the check accepts, and one it does not.
    right: str
    wrong: str
    # What the source tried besides depositing, and whether it could.
    tried: dict[str, Any]
    sent: dict[str, bool]
    reports: dict[str, dict[str, Any] | None]
    # What its folder still held at the end.
    left: list[str]


def _made_up(scratch: Path, now: datetime) -> tuple[str, str]:
    """Two deposits, named after this minute so that a later run's come after them."""
    names = []
    for step in (0, 1):
        number = 2 * (now.hour * 60 + now.minute) + step
        folder = write_example(
            scratch / f"made-{step}",
            platform_dictionary(),
            patients=PATIENTS,
            seed=1,
            extracted_at=now,
            number=number,
        )
        names.append(folder.name)
        folder.rename(scratch / "deposits" / folder.name)
    return names[0], names[1]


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
    right, wrong = _made_up(scratch, datetime.now(UTC).replace(microsecond=0))
    (scratch / "deposits" / wrong / "courrier.txt").write_text("made up", encoding="utf-8")
    out = scratch / "answers.json"
    variables = scratch / "request.json"
    variables.write_text(
        json.dumps(
            {
                "folder": str(scratch / "deposits"),
                "deposits": [right, wrong],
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
                senders[0],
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
    return DepositTrial(source=source, right=right, wrong=wrong, **answers)
