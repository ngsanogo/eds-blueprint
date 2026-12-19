"""What the deployment tells the warehouse's host about projects and their workspaces."""

from __future__ import annotations

from datetime import time
from pathlib import Path

import psycopg
from psycopg import Connection

from eds.compliance.model import Model
from eds.database import DATABASES
from eds.intake.settings import Server

CONNECT_SECONDS = 10


class Settings(Model):
    """`projects.json`, which the role `workspaces` writes."""

    # The site's own file.
    projects: Path
    workspaces: Server
    # When the copies of the day before are old (UTC).
    nightly: time


def reach(server: Server, credentials: Path) -> Connection:
    """Signs in to the workspaces' database with the host's certificate, over TLS alone."""
    database = DATABASES["workspaces"]
    return psycopg.connect(
        host=server.host,
        port=server.port,
        dbname=database.name,
        user=database.fed_by,
        sslmode="verify-full",
        sslrootcert=str(credentials / "root_ca.crt"),
        sslcert=str(credentials / "host.crt"),
        sslkey=str(credentials / "host.key"),
        connect_timeout=CONNECT_SECONDS,
        # Whoever holds what the service needs does not keep it from the rest.
        options="-c lock_timeout=1min",
        # A server that stops answering is given up on after a minute; one that
        # works for an hour on a long statement is not.
        keepalives_idle=30,
        keepalives_interval=10,
        keepalives_count=3,
        autocommit=True,
    )
