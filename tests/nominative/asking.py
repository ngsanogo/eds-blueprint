"""Two members of the restricted team, who look someone up as the product has them do."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date

from psycopg import Connection

from eds.nominative.correspondence import Pseudonym
from eds.nominative.keys import Keys
from eds.nominative.requests import Claim, Named, Person, Purpose, ask, consult, decide

ASKS, DECIDES = "camille.exemple", "dominique.exemple"
# The day the hospital received a letter, before any test runs.
RECEIVED = date(2026, 11, 30)


def claim(
    team: Connection,
    keys: Keys,
    people: Iterable[Named],
    what: Claim = Claim.ACCESS,
    reference: str = "D-1",
) -> int:
    """Recorded for people who exercise their rights; nobody decided yet."""
    return ask(
        team,
        keys,
        ASKS,
        Purpose.EXERCISE_OF_RIGHTS,
        reference,
        people=people,
        claim=what,
        received_on=RECEIVED,
    )


def look_up(
    team: Connection,
    keys: Keys,
    purpose: Purpose,
    reference: str = "D-1",
    *,
    pseudonyms: Iterable[Pseudonym] = (),
    people: Iterable[Named] = (),
) -> tuple[Person, ...]:
    """Recorded by one, accepted by the other, opened by the first."""
    number = (
        claim(team, keys, people, reference=reference)
        if purpose is Purpose.EXERCISE_OF_RIGHTS
        else ask(team, keys, ASKS, purpose, reference, pseudonyms=pseudonyms)
    )
    decide(team, DECIDES, number, accepted=True)
    return consult(team, keys, ASKS, number)
