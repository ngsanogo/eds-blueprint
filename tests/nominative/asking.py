"""Two members of the restricted team, who look someone up as the product has them do."""

from __future__ import annotations

from collections.abc import Iterable

from psycopg import Connection

from eds.nominative.correspondence import Pseudonym
from eds.nominative.keys import Keys
from eds.nominative.requests import Named, Person, Purpose, ask, consult, decide

ASKS, DECIDES = "camille.exemple", "dominique.exemple"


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
    number = ask(team, keys, ASKS, purpose, reference, pseudonyms=pseudonyms, people=people)
    decide(team, DECIDES, number, accepted=True)
    return consult(team, keys, ASKS, number)
