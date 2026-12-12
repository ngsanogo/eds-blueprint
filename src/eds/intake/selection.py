"""Looks in the warehouse for the people a request describes by medical criteria.

The register of requests (`eds.nominative.requests`) holds the criteria. This
asks the warehouse who meets them, on the same host and under the same account
as what loads deposits, and gives their pseudonyms back. They are settled
then: the second person accepts or refuses those people, and not whoever will
meet the criteria one day.

It runs apart from what answers people's rights (`eds.intake.rights`): a
search may last minutes, and nobody's rights wait for it.
"""

from __future__ import annotations

from collections.abc import Iterator

from psycopg import Connection, Error
from psycopg.errors import LockNotAvailable, TransactionTimeout

from eds.intake.dictionary import Dictionary
from eds.intake.service import Connect, what_failed
from eds.intake.transit import Said
from eds.nominative.requests import MOST_PEOPLE, ToSelect, search_stopped, selected, to_select
from eds.warehouse.selection import LONGEST, select


def select_people(dictionary: Dictionary, connect: Connect) -> Iterator[Said]:
    """Answers each request that waits for its people, and says nothing of what it found."""
    try:
        with connect("nominative") as nominative:
            for one in to_select(nominative):
                yield _answer(nominative, dictionary, connect, one)
    except Error as error:
        yield Said(f"whom requests describe is not looked for: {what_failed(error)}", failed=True)


def _answer(
    nominative: Connection, dictionary: Dictionary, connect: Connect, one: ToSelect
) -> Said:
    """Answers one, for good: what cannot be found today is not looked for every minute.

    A fault of the warehouse is not an answer: the request waits for the next run, and the
    others do not wait for it.
    """
    if one.criteria is None:
        search_stopped(nominative, one.request)
        return Said(f"request {one.request}: its criteria cannot be read", failed=True)
    # A connection each: the server closes the one that a search held too long.
    with connect("warehouse") as warehouse:
        try:
            found = select(warehouse, dictionary, one.criteria, MOST_PEOPLE)
        except TransactionTimeout:
            search_stopped(nominative, one.request)
            return Said(
                f"request {one.request}: the search lasted more than {LONGEST}, and was stopped",
                failed=True,
            )
        except LockNotAvailable:
            return Said(f"request {one.request}: waits for the vocabulary being applied")
        except Error as error:
            return Said(
                f"request {one.request}: whom it describes is not looked for: {what_failed(error)}",
                failed=True,
            )
    selected(nominative, one.request, found.people, found.pseudonyms, found.codes)
    return Said(f"request {one.request}: whom it describes was looked for")
