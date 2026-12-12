"""Does in the warehouse what people who exercise their rights asked for.

The register of requests (`eds.nominative.requests`) says what: two people of
the restricted team saw the request, and one of them had it carried out. That
team's door does not reach the warehouse: this does, on the same host, under
the account that loads deposits, every minute.

Whoever asks for their data gets a copy of all the warehouse holds about
them, which waits for the team until the request is closed. Whoever asks to
leave was written down as opposing it: they are forgotten in both zones, as
they would be if a source had said so, and no later deposit brings them back.
Whoever asks to be used no more stays, and no study reads a row of theirs
until they ask to be used again.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import datetime, timedelta

from psycopg import Error

from eds.intake.answers import Answers
from eds.intake.dictionary import Dictionary
from eds.intake.service import Connect, what_failed
from eds.intake.transit import BusyError, Places, Said, alone
from eds.nominative.correspondence import forget_opposed, wishes
from eds.nominative.requests import Claim, ToDo, carried_out, to_carry_out
from eds.warehouse.loading import settle
from eds.warehouse.person import about

# How long a run waits for a deposit to be loaded, before it leaves it to the next.
LONGEST_WAIT = timedelta(seconds=45)
# How long a copy that could not be made waits before another try, which reads it all again.
TRIED_AGAIN_AFTER = timedelta(hours=1)
# What the journal says of whom a request names, once it is done.
DONE = {
    Claim.ERASURE: "is in the warehouse no more",
    Claim.RESTRICTION: "is kept in the warehouse, and shown to nobody",
    Claim.RESTRICTION_END: "is shown in the warehouse again",
}


def answer_rights(
    places: Places,
    answers: Answers,
    dictionary: Dictionary,
    connect: Connect,
    clock: Callable[[], datetime],
) -> Iterator[Said]:
    """Does what is left to do, and destroys the copies nobody has a use for any more."""
    try:
        with connect("nominative") as nominative:
            asked = to_carry_out(nominative)
        copies = [one for one in asked if one.claim is Claim.ACCESS]
        answers.sweep({one.request for one in copies})
        for request in sorted(answers.requests() - {one.request for one in copies}):
            answers.drop(request)
            yield Said(f"request {request} is closed: the copy made for it is destroyed")
        if changes := [one for one in asked if one.claim is not Claim.ACCESS]:
            yield from _change(changes, places, connect)
        for one in copies:
            yield from _copy(one, answers, dictionary, connect, clock())
    except Error as error:
        yield Said(f"people's rights are not answered: {what_failed(error)}", failed=True)
    except OSError as error:
        yield Said(f"people's rights are not answered: {_why(error)}", failed=True)


def _change(asked: list[ToDo], places: Places, connect: Connect) -> Iterator[Said]:
    """Has the warehouse forget, withhold or show again whom these requests name."""
    try:
        with (
            alone(places, LONGEST_WAIT),
            connect("nominative") as nominative,
            connect("warehouse") as warehouse,
        ):
            # Each step is there for the next run to find, should this one stop: who opposes is
            # forgotten here, then there, and the request is done once both have.
            forget_opposed(nominative)
            settle(wishes(nominative), warehouse)
            for one in asked:
                carried_out(nominative, one.request)
                yield Said(f"request {one.request}: whom it names {DONE[one.claim]}")
    except BusyError as busy:
        yield Said(f"people's rights wait for the next run: {busy}")


def _copy(
    asked: ToDo, answers: Answers, dictionary: Dictionary, connect: Connect, now: datetime
) -> Iterator[Said]:
    """Makes a copy that is missing, beside the deposits: they do not wait for it.

    It reads the warehouse as it was at one moment. It is made again when the
    host started since, when an upgrade writes it another way, and when
    someone it is about is in the warehouse no more: the one that is there
    goes first, whatever becomes of the next.
    """
    there = answers.people(asked.request) == asked.pseudonyms
    if there and asked.done:
        return
    if not there:
        answers.drop(asked.request)
        failed_at = answers.failed_at(asked.request)
        if failed_at is not None and now < failed_at + TRIED_AGAIN_AFTER:
            return
        try:
            with (
                connect("warehouse") as warehouse,
                about(warehouse, dictionary, asked.pseudonyms) as copy,
            ):
                answers.write(asked.request, now, copy)
        except OSError as error:
            # The others have theirs all the same.
            answers.failed(asked.request, now)
            yield Said(f"request {asked.request} is not answered: {_why(error)}", failed=True)
            return
    # Asked again: to make a copy may take longer than a connection is kept for nothing.
    with connect("nominative") as nominative:
        carried_out(nominative, asked.request)
    yield Said(f"request {asked.request}: a copy about {len(asked.pseudonyms)} people is ready")


def _why(error: OSError) -> str:
    return error.strerror or type(error).__name__
