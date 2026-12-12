"""The nominative zone and the warehouse share nothing, and each holds its part."""

from __future__ import annotations

from pathlib import Path

from psycopg import Connection

from eds.intake.pseudonymise import pseudonymise
from eds.nominative.keys import Keys
from eds.nominative.requests import Named, Purpose
from eds.warehouse.loading import load
from tests.databases import Server, ask
from tests.intake.deposits import Deposit
from tests.nominative.asking import look_up


def accounts(connection: Connection, *schemas: str) -> set[str]:
    """Who may enter one of these schemas, the server's owner aside."""
    rows = ask(
        connection,
        "select rolname from pg_roles where not rolsuper and rolname not like 'pg\\_%%' "
        "and exists (select from unnest(%s::text[]) as held (name) "
        "where has_schema_privilege(rolname, held.name, 'usage'))",
        list(schemas),
    )
    return {str(row[0]) for row in rows}


def holding(connection: Connection, text: str) -> bool:
    """Whether any table of the platform holds this text."""
    tables = ask(
        connection,
        "select schemaname || '.' || tablename from pg_tables "
        "where schemaname not in ('pg_catalog', 'information_schema')",
    )
    return any(
        ask(
            connection,
            "select 1 from {table} as held where strpos(row_to_json(held)::text, %s) > 0 limit 1",
            text,
            table=str(table),
        )
        for (table,) in tables
    )


def test_no_account_enters_both_zones(server: Server) -> None:
    with (
        server.connect(server.make("nominative")) as nominative,
        server.connect(server.make("warehouse")) as warehouse,
    ):
        identities = accounts(nominative, "correspondence")
        data = accounts(warehouse, "core", "omop")
        assert identities == {
            "eds_nominative_owner",
            "eds_pseudonymisation",
            "eds_reidentification",
            "eds_renewal",
        }
        assert data == {"eds_warehouse_owner", "eds_loading", "eds_reading", "eds_projects"}
        # Nor does one act as another.
        assert (
            ask(
                nominative,
                "select 1 from pg_auth_members where roleid::regrole::text = any(%s) "
                "or member::regrole::text = any(%s)",
                list(identities | data),
                list(identities | data),
            )
            == []
        )


def test_identities_go_to_the_nominative_zone_and_to_no_other(
    server: Server, tmp_path: Path
) -> None:
    deposit = Deposit(tmp_path / "out")
    keys = Keys.draw()
    zone, name = server.make("nominative"), server.make("warehouse")
    with server.connect(zone, "eds_pseudonymisation") as intake:
        given = pseudonymise(deposit.check(), intake, keys)
    with server.connect(name, "eds_loading") as loader:
        load(given, loader)
    someone = deposit.rows("patient")[0]
    with server.connect(zone, "eds_reidentification") as team:
        (found,) = look_up(
            team,
            keys,
            Purpose.EXERCISE_OF_RIGHTS,
            people=[Named("hopital-exemple", someone["patient_id"])],
        )
    assert found.identity["nom"] == someone["nom"]
    assert found.identity["date_naissance"] == someone["date_naissance"]
    with server.connect(zone) as nominative, server.connect(name) as warehouse:
        for row in deposit.rows("patient"):
            for field in ("patient_id", "nom", "date_naissance", "ins"):
                # A table of the warehouse holds none of them, nor does the other zone in clear.
                assert not row[field] or not holding(warehouse, row[field])
                assert not row[field] or not holding(nominative, row[field])
        # The pseudonym is what both know, and all that both know.
        assert holding(warehouse, found.pseudonym)
        assert holding(nominative, found.pseudonym)
        assert ask(warehouse, "select to_regnamespace('correspondence')") == [(None,)]
