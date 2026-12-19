"""A PostgreSQL server for the tests, and a database of its own for each test.

The platform's SQL is tried on the server it is written for, never on an
imitation. The server runs in a container started once per session under a
name of its own, so that two runs at once do not meet. Tests that run in a
container themselves are told which server to use (`EDS_TEST_SERVER`).
"""

from __future__ import annotations

import os
import secrets
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, LiteralString

import pytest
from psycopg import Connection, connect, sql

from eds.database import DATABASES, prepare

COMPOSE = Path(__file__).with_name("compose.yaml")
STARTS_WITHIN_SECONDS = 180


class Server:
    """The running server, and the databases made on it."""

    def __init__(self, host: str, port: int, password: str) -> None:
        self.host = host
        self.port = port
        self.password = password
        self._made = 0

    def connect(self, database: str, role: str | None = None, options: str = "") -> Connection:
        """As the server's owner or, with `role`, with the rights of that account alone."""
        connection = connect(
            host=self.host,
            port=self.port,
            user="postgres",
            password=self.password,
            dbname=database,
            connect_timeout=10,
            options=options,
            autocommit=True,
        )
        if role is not None:
            connection.execute(sql.SQL("set session authorization {}").format(sql.Identifier(role)))
        return connection

    def make(self, zone: str) -> str:
        """A new database, made as a zone's host makes its own; returns its name."""
        self._made += 1
        wanted = DATABASES[zone]._replace(name=f"test_{self._made}")
        prepare(self.connect, wanted)
        return wanted.name

    def empty(self) -> str:
        """A new database that holds nothing; returns its name."""
        self._made += 1
        name = f"test_{self._made}"
        with self.connect("postgres") as owner:
            owner.execute(sql.SQL("create database {}").format(sql.Identifier(name)))
        return name

    def clear(self) -> None:
        """Drops every database made here, whoever still reads it."""
        with self.connect("postgres") as owner:
            for (name,) in owner.execute(
                "select datname from pg_database where datname like 'test\\_%'"
            ).fetchall():
                owner.execute(sql.SQL("drop database {} with (force)").format(sql.Identifier(name)))


def ask(
    connection: Connection, question: LiteralString, *values: Any, **names: str
) -> list[tuple[Any, ...]]:
    """The rows that answer; each `{name}` is a table or a column, with its schema or without."""
    query = sql.SQL(question).format(
        **{name: sql.Identifier(*value.split(".")) for name, value in names.items()}
    )
    return connection.execute(query, values or None).fetchall()


def waits(owner: Connection) -> None:
    """Returns once a session of this database waits for what another holds."""
    for _ in range(200):
        if ask(
            owner,
            "select 1 from pg_stat_activity "
            "where datname = current_database() and wait_event_type = 'Lock'",
        ):
            return
        time.sleep(0.05)
    raise AssertionError("no session waits for another")


@contextmanager
def running() -> Iterator[Server]:
    """A server of one's own, destroyed at the end; or the one the environment names."""
    given = os.environ.get("EDS_TEST_SERVER")
    if given is not None:
        yield Server(given, 5432, os.environ["EDS_TEST_PASSWORD"])
        return
    password = secrets.token_urlsafe(24)
    compose = [
        "docker",
        "compose",
        "--project-name",
        f"eds-blueprint-tests-{secrets.token_hex(4)}",
        "--file",
        str(COMPOSE),
    ]
    environment = os.environ | {"EDS_TEST_PASSWORD": password}

    def run(*arguments: str) -> str:
        done = subprocess.run(  # noqa: S603 - a fixed tool, arguments passed as a list
            [*compose, *arguments],
            env=environment,
            capture_output=True,
            text=True,
            check=False,
            timeout=STARTS_WITHIN_SECONDS,
        )
        if done.returncode != 0:
            # Never skipped: a proof that did not run is not a proof.
            pytest.fail(f"the tests' database server: {done.stderr}", pytrace=False)
        return done.stdout.strip()

    try:
        run("up", "--detach", "--wait")
        port = int(run("port", "postgres", "5432").rpartition(":")[2])
        yield Server("127.0.0.1", port, password)
    finally:
        run("down", "--volumes", "--timeout", "0")


@pytest.fixture(scope="session")
def _started() -> Iterator[Server]:
    with running() as started:
        yield started


@pytest.fixture
def server(_started: Server) -> Iterator[Server]:
    """The server, without the databases of the tests before: it holds them all in memory."""
    yield _started
    _started.clear()
