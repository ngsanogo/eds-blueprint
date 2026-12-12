"""The two databases a deposit goes to, and what each then holds."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from psycopg.sql import SQL, Identifier

from eds.intake.pseudonymise import PseudonymisedDeposit, pseudonymise
from eds.nominative.correspondence import forgotten
from eds.nominative.keys import Keys
from eds.nominative.requests import Named, Purpose
from eds.warehouse.loading import Loaded, forget, load
from tests.databases import Server, ask
from tests.intake.deposits import CHECKED, Deposit
from tests.nominative.asking import look_up
from tests.warehouse.vocabulary import write_vocabulary


class Zones:
    """The two databases, and what the service of the intake zone does with them."""

    def __init__(self, server: Server) -> None:
        self.keys = Keys.draw()
        names = {zone: server.make(zone) for zone in ("nominative", "warehouse")}
        self.intake = server.connect(names["nominative"], "eds_pseudonymisation")
        self.team = server.connect(names["nominative"], "eds_reidentification")
        self.nominative = server.connect(names["nominative"])
        self.loader = server.connect(names["warehouse"], "eds_loading")
        self.warehouse = server.connect(names["warehouse"])
        write_vocabulary(self.warehouse)

    def close(self) -> None:
        for one in (self.intake, self.team, self.nominative, self.loader, self.warehouse):
            one.close()

    def take_out(self, deposit: Deposit, at: datetime = CHECKED) -> PseudonymisedDeposit:
        return pseudonymise(deposit.check(at), self.intake, self.keys)

    def load(self, deposit: Deposit, at: datetime = CHECKED) -> Loaded:
        given = self.take_out(deposit, at)
        forget(forgotten(self.intake), self.loader)
        return load(given, self.loader)

    def known(self, who: str) -> str | None:
        """The pseudonym of a patient of the hospital, if they have one."""
        found = look_up(
            self.team,
            self.keys,
            Purpose.EXERCISE_OF_RIGHTS,
            people=[Named("hopital-exemple", who)],
        )
        return found[0].pseudonym if found else None

    def holds(self, schema: str) -> dict[str, list[dict[str, Any]]]:
        """Every row of a schema of the warehouse, by table."""
        tables = ask(
            self.warehouse, "select tablename from pg_tables where schemaname = %s", schema
        )
        return {
            str(table): [
                row[0]
                for row in self.warehouse.execute(
                    SQL("select to_jsonb(held) from {} as held").format(Identifier(schema, table))
                ).fetchall()
            ]
            for (table,) in tables
        }

    def number(self, pseudonym: str) -> int | None:
        found = ask(
            self.warehouse,
            "select person_id from core.person where pseudonym = decode(%s, 'hex')",
            pseudonym,
        )
        return int(found[0][0]) if found else None
