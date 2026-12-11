"""Counting the registry: how many points, and how much of them is delivered.

These are the figures the README publishes. They are computed here and
nowhere else, so that what is published can be checked against the registry
it describes.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from eds.compliance.model import LAST_PHASE, PointType, ProofScope, State
from eds.compliance.registry import Registry

TYPE_NAMES = {
    PointType.TECHNICAL: "Technical",
    PointType.MIXED: "Mixed",
    PointType.ORGANISATIONAL: "Organisational",
}
STATE_NAMES = {
    State.DELIVERED: "Delivered",
    State.PARTIAL: "Partly delivered",
    State.PLANNED: "Planned",
    State.SITE: "Site alone",
}


@dataclass(frozen=True)
class Tally:
    """Proofs a set of points names, and how many of them name a test."""

    points: int
    written: int
    declared: int


@dataclass(frozen=True)
class RegistryStats:
    title: str
    points: int
    by_type: dict[PointType, int]
    by_state: dict[State, int]
    by_type_and_state: dict[tuple[PointType, State], int]
    # Roadmap phases that hold a point, in order.
    by_phase: dict[int, Tally]
    by_scope: dict[ProofScope, Tally]
    # A proof named by several points counts once for each of them.
    proofs: Tally


def count(registry: Registry) -> RegistryStats:
    points = registry.points
    by_phase = {}
    for phase in range(LAST_PHASE + 1):
        in_phase = [point for point in points if point.phase == phase]
        if in_phase:
            proofs = [proof for point in in_phase for proof in point.proofs]
            written = sum(proof.test is not None for proof in proofs)
            by_phase[phase] = Tally(len(in_phase), written, len(proofs))

    every = [proof for point in points for proof in point.proofs]
    by_scope = {}
    for scope in ProofScope:
        in_scope = [proof for proof in every if proof.scope is scope]
        written = sum(proof.test is not None for proof in in_scope)
        by_scope[scope] = Tally(len(points), written, len(in_scope))

    by_type = Counter(point.type for point in points)
    by_state = Counter(point.state for point in points)
    by_type_and_state = Counter((point.type, point.state) for point in points)
    return RegistryStats(
        title=registry.framework.title,
        points=len(points),
        by_type={kind: by_type[kind] for kind in PointType},
        by_state={state: by_state[state] for state in State},
        by_type_and_state={
            (kind, state): by_type_and_state[(kind, state)] for kind in PointType for state in State
        },
        by_phase=by_phase,
        by_scope=by_scope,
        proofs=Tally(len(points), sum(proof.test is not None for proof in every), len(every)),
    )


def render_text(stats: RegistryStats) -> str:
    """The figures for a terminal."""
    lines = [f"{stats.title}: {stats.points} points", "", "By type"]
    lines += [f"  {kind.value:<16}{stats.by_type[kind]:>4}" for kind in PointType]
    lines += ["", "By state (what the proofs show is delivered today)"]
    lines += [f"  {state.value:<16}{stats.by_state[state]:>4}" for state in State]
    lines += ["", "By phase (points / proofs with a test / proofs declared)"]
    lines += [
        f"  phase {phase}{tally.points:>10}{tally.written:>6} /{tally.declared:>4}"
        for phase, tally in stats.by_phase.items()
    ]
    lines += ["", "Proofs by scope (with a test / declared)"]
    lines += [
        f"  {scope.value:<16}{tally.written:>4} /{tally.declared:>4}"
        for scope, tally in stats.by_scope.items()
    ]
    return "\n".join(lines) + "\n"


def render_markdown(stats: RegistryStats) -> str:
    """The figures as the README publishes them."""
    header = ["Type of point", "Points", *(STATE_NAMES[state] for state in State)]
    lines = [
        "| " + " | ".join(header) + " |",
        "| --- |" + " ---: |" * (len(header) - 1),
    ]
    for kind in PointType:
        cells = [stats.by_type[kind], *(stats.by_type_and_state[(kind, state)] for state in State)]
        lines.append(f"| {TYPE_NAMES[kind]} | " + " | ".join(str(cell) for cell in cells) + " |")
    totals = [stats.points, *(stats.by_state[state] for state in State)]
    lines.append("| **Total** | " + " | ".join(f"**{cell}**" for cell in totals) + " |")
    proofs = stats.proofs
    lines += [
        "",
        f"The registry names {proofs.declared} proofs: {proofs.written} name a test, "
        f"{proofs.declared - proofs.written} wait for theirs.",
    ]
    return "\n".join(lines) + "\n"
