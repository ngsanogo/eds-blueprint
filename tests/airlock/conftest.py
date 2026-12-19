"""A project with two members, and people who decide on what leaves it."""

from __future__ import annotations

from collections.abc import Callable, Iterator

import pytest
from psycopg import Connection

from eds.projects import spaces
from tests.databases import Server

PROJECT = "cardio"
MEMBER, COLLEAGUE = "camille.exemple", "dominique-exemple"
VERIFIER = "alex.exemple"
SERVICE = "eds_airlock"


def account(member: str, project: str = PROJECT) -> str:
    """Whose session it is, and for which project."""
    return f"eds_m_{project}/{member}"


type Open = Callable[[str | None], Connection]


@pytest.fixture
def workspaces(server: Server) -> Iterator[Open]:
    """Opens the database as one of its accounts, or as its owner."""
    name = server.make("workspaces")
    opened: list[Connection] = []

    def connect(role: str | None) -> Connection:
        opened.append(server.connect(name, role=role))
        return opened[-1]

    feeding = connect("eds_extraction")
    spaces.open_space(feeding, PROJECT)
    for member in (MEMBER, COLLEAGUE):
        spaces.admit(feeding, PROJECT, member)
    yield connect
    # The server's other databases know these accounts too.
    with server.connect(name) as owner:
        for project, space in spaces.held(owner).items():
            for member in space.members:
                spaces.dismiss(owner, project, member)
            spaces.close_space(owner, project)
    for connection in opened:
        connection.close()


@pytest.fixture
def member(workspaces: Open) -> Connection:
    """The session of someone who works in the project."""
    return workspaces(account(MEMBER))


@pytest.fixture
def service(workspaces: Open) -> Connection:
    """What speaks for the people who decide."""
    return workspaces(SERVICE)
