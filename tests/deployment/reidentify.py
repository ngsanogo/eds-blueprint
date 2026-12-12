"""Run on the intake zone's host, by the trial of the restricted team's door (`reidentifying.py`).

Asks the nominative zone's database, as the account of that door and with its
certificate, for what the door never asks: an identity without a request,
one somebody else asked for, one nobody accepted. Then opens a request and
takes it back, as whoever held that account could to leave no mark. Writes
one JSON answer, which holds no identity: how the database answered each.
"""

from __future__ import annotations

import json
import os
import pwd
import sys
from pathlib import Path
from typing import Any

import psycopg

CONNECT_SECONDS = 10
OPEN = "select count(*) from correspondence.consult(%s, %s, false)"


def reached(settings: dict[str, Any], account: str) -> psycopg.Connection:
    nominative = settings["nominative"]
    return psycopg.connect(
        host=nominative["host"],
        port=nominative["port"],
        dbname="nominative",
        user=account,
        sslmode="verify-full",
        sslrootcert=settings["root"],
        sslcert=settings["certificate"],
        sslkey=settings["key"],
        connect_timeout=CONNECT_SECONDS,
    )


def answered(nominative: psycopg.Connection, question: str, given: list[Any]) -> str | int:
    """How many rows the database gives, then takes back; or why it refuses."""
    try:
        row = nominative.execute(question.encode(), given).fetchone()
    except psycopg.Error as error:
        return error.sqlstate or type(error).__name__
    finally:
        nominative.rollback()
    return int(row[0]) if row else 0


def become(account: str) -> None:
    """Goes on as the service's system account, which reads its own certificate and no other."""
    held = pwd.getpwnam(account)
    os.initgroups(account, held.pw_gid)
    os.setgid(held.pw_gid)
    os.setuid(held.pw_uid)


def main() -> None:
    request = json.loads(sys.argv[1])
    become(request["runs_as"])
    settings = json.loads(Path(request["settings"]).read_text(encoding="utf-8"))
    asks, decides = request["asks"], request["decides"]
    accepted, refused = request["accepted"], request["refused"]
    with reached(settings, request["account"]) as nominative:
        said = {
            "reads the table": answered(
                nominative, "select count(identity) from correspondence.person", []
            ),
            "writes itself a request": answered(
                nominative,
                "update correspondence.request set accepted = true where number = %s "
                "returning number",
                [refused],
            ),
            "opens what was refused": answered(nominative, OPEN, [asks, refused]),
            "opens what another asked": answered(nominative, OPEN, [decides, accepted]),
            "opens, then takes it back": answered(nominative, OPEN, [asks, accepted]),
        }
    json.dump(said, sys.stdout)


if __name__ == "__main__":
    main()
