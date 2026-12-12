"""A PostgreSQL server for the tests, and a database of its own for each test.

The platform's SQL is tried on the server it is written for, never on an
imitation. The server runs in a container started once per session under a
name of its own, so that two runs at once do not meet.
"""

from __future__ import annotations

import os
import secrets
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, LiteralString

import pytest
from psycopg import Connection, connect, sql

from eds.database import migrate

COMPOSE = Path(__file__).with_name("compose.yaml")
STARTS_WITHIN_SECONDS = 180


class Server:
    """The running server, and the databases made on it."""

    def __init__(self, port: int, password: str) -> None:
        self.port = port
        self.password = password
        self._made = 0

    def connect(self, database: str, role: str | None = None) -> Connection:
        """As the server's owner or, with `role`, with the rights of that account alone."""
        connection = connect(
            host="127.0.0.1",
            port=self.port,
            user="postgres",
            password=self.password,
            dbname=database,
            connect_timeout=10,
            autocommit=True,
        )
        if role is not None:
            connection.execute(sql.SQL("set session authorization {}").format(sql.Identifier(role)))
        return connection

    def make(self, package: str) -> str:
        """A new database with the tables of `package`; returns its name."""
        self._made += 1
        name = f"test_{self._made}"
        with self.connect("postgres") as owner:
            owner.execute(sql.SQL("create database {}").format(sql.Identifier(name)))
        with self.connect(name) as owner:
            migrate(owner, package)
        return name


def ask(
    connection: Connection, question: LiteralString, *values: Any, **names: str
) -> list[tuple[Any, ...]]:
    """The rows that answer; each `{name}` is a table or a column, with its schema or without."""
    query = sql.SQL(question).format(
        **{name: sql.Identifier(*value.split(".")) for name, value in names.items()}
    )
    return connection.execute(query, values or None).fetchall()


@contextmanager
def _running() -> Iterator[Server]:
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
        yield Server(int(run("port", "postgres", "5432").rpartition(":")[2]), password)
    finally:
        run("down", "--volumes", "--timeout", "0")


@pytest.fixture(scope="session")
def server() -> Iterator[Server]:
    with _running() as running:
        yield running
