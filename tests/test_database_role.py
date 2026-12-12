"""The role that runs a host's database server, and how the zones' hosts use it."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape

from eds.database import DATABASES
from eds.network.matrix import Channel, Zone, platform_matrix
from tests.databases import Server

DEPLOY = Path(__file__).parents[1] / "deploy"
ROLE = DEPLOY / "roles" / "database"
# What the role of the restricted team's door says of itself.
DOOR = yaml.safe_load(
    (DEPLOY / "roles" / "reidentification" / "defaults" / "main.yml").read_text(encoding="utf-8")
)
# What each flow to a database ends in.
FLOWS = {
    "identities": Zone.NOMINATIVE,
    "warehouse-loading": Zone.WAREHOUSE,
    "project-extraction": Zone.WORKSPACES,
}


def read(path: Path) -> Any:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def written(name: str, **variables: Any) -> list[str]:
    """What a template of the role writes, comments and empty lines left out."""
    environment = Environment(
        loader=FileSystemLoader(ROLE / "templates"),
        undefined=StrictUndefined,
        trim_blocks=True,
        autoescape=select_autoescape(),
    )
    lines = environment.get_template(name).render(variables).splitlines()
    return [line for line in lines if line.strip() and not line.startswith("#")]


def settings(**more: Any) -> dict[str, str]:
    variables = {
        "database_listens": ["192.0.2.13"],
        "database_port": 5432,
        "database_tls": "/tls",
        "database_certificate": "/held",
        "database_settings": {},
    } | more
    pairs = (line.partition(" = ") for line in written("postgresql.conf.j2", **variables))
    return {name: value.strip("'") for name, _, value in pairs}


WAYS = {
    "database_ways": [
        {"database": "warehouse", "account": "eds_loading", "hosts": ["one", "two"]},
        {"database": "own", "account": "own", "hosts": ["one"], "address": "127.0.0.1"},
        {"database": "own", "account": "asks", "hosts": ["one"], "certificate": "a-service"},
    ],
    "hostvars": {
        "one": {"eds_blueprint_address": "192.0.2.12"},
        "two": {"eds_blueprint_address": "2001:db8::12"},
    },
}


def test_who_comes_in_is_its_administrator_from_its_host_or_shows_a_certificate() -> None:
    ways = [line.split() for line in written("pg_hba.conf.j2", **WAYS)]
    assert ways == [
        ["local", "all", "postgres", "peer"],
        *(
            ["hostssl", database, account, address, "cert", "map=eds_blueprint"]
            for database, account, address in (
                ("warehouse", "eds_loading", "192.0.2.12/32"),
                ("warehouse", "eds_loading", "2001:db8::12/128"),
                ("own", "own", "127.0.0.1/32"),
                ("own", "asks", "192.0.2.12/32"),
            )
        ),
    ]
    assert [line.split() for line in written("pg_ident.conf.j2", **WAYS)] == [
        ["eds_blueprint", "one", "eds_loading"],
        ["eds_blueprint", "two", "eds_loading"],
        ["eds_blueprint", "one", "own"],
        # The host's own certificate does not open this one.
        ["eds_blueprint", "a-service", "asks"],
    ]


def test_each_zones_database_is_the_one_the_product_makes() -> None:
    defaults = read(ROLE / "defaults" / "main.yml")
    zones = defaults["database_zones"]
    assert set(zones) == set(DATABASES)
    for zone, database in DATABASES.items():
        ways = zones[zone]["ways"]
        assert tuple(way["account"] for way in ways) == database.signs_in
        # The host of the zone that feeds this database, and no other.
        feeder = "{{ groups['" + database.fed_from + "'] | first }}"
        assert all(way["hosts"] == [feeder] for way in ways)
        assert {way["database"] for way in ways} == {zone}
        # It brings deposits in as its host, and asks for identities as a service of its own.
        own = {way["account"]: way.get("certificate") for way in ways}
        assert own.pop(database.fed_by) is None
        assert own == (
            {}
            if database.asked_by is None
            else {database.asked_by: DOOR["reidentification_account"]}
        )
        assert zones[zone]["host"] == f"{{{{ groups['{zone}'] | first }}}}"
        # The role names a zone's database after its zone.
        assert database.name == zone
    assert defaults["database_ways"] == "{{ database_zones[database_zone].ways }}"


def test_the_flow_matrix_lets_one_zone_reach_each_database() -> None:
    port = read(ROLE / "defaults" / "main.yml")["database_port"]
    flows = {flow.id: flow for flow in platform_matrix().flows if flow.port == port}
    assert set(flows) == set(FLOWS)
    for id_, zone in FLOWS.items():
        assert (flows[id_].source, flows[id_].destination) == (
            Zone(DATABASES[zone.value].fed_from),
            zone,
        )
        assert flows[id_].channel is Channel.TLS


def test_a_server_tells_the_journal_who_came_in_and_never_a_row() -> None:
    held = settings()
    assert held["log_destination"] == "syslog"
    assert held["log_connections"] == held["log_disconnections"] == "on"
    assert held["log_error_verbosity"] == "terse"
    assert held["log_min_error_statement"] == "panic"
    # Without these, a message of the server's could show what a statement was given.
    assert not {"log_statement", "log_parameter_max_length_on_error"} & set(held)


def test_a_server_lets_go_of_a_client_that_does_nothing() -> None:
    held = settings()
    assert re.fullmatch(r"[0-9]+min", held["idle_in_transaction_session_timeout"])
    assert int(held["tcp_keepalives_idle"]) > 0


def test_what_the_site_adds_comes_after_the_roles_own_settings() -> None:
    held = settings(database_settings={"work_mem": "128MB", "shared_buffers": "16GB"})
    assert list(held)[-2:] == ["shared_buffers", "work_mem"]
    assert held["work_mem"] == "128MB"


def test_postgresql_takes_every_setting(server: Server) -> None:
    """A name or a value it does not know would keep the server from starting."""
    with server.connect("postgres") as owner:
        for name, value in settings().items():
            held = owner.execute(
                "select vartype, enumvals from pg_settings where name = %s", [name]
            ).fetchone()
            assert held is not None, name
            if held[0] == "enum":
                assert value in held[1], name


def test_the_zones_databases_are_made_once_hosts_have_certificates_and_before_backups() -> None:
    plays = read(DEPLOY / "site.yml")
    at = {
        role: number
        for number, play in enumerate(plays)
        for role in play.get("roles", [])
        if isinstance(role, str)
    }
    enrolled = next(number for number, play in enumerate(plays) if "'host'" in str(play))
    assert enrolled < at["traces"] < at["database"] < at["backup"]
    assert plays[at["database"]]["hosts"] == "nominative[0]:warehouse[0]:workspaces[0]"


@pytest.mark.parametrize("file", ["server.yml", "main.yml", "describe.yml"])
def test_no_task_gives_an_account_a_password(file: str) -> None:
    assert "password" not in (ROLE / "tasks" / file).read_text(encoding="utf-8").lower()
