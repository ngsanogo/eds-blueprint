"""A file is refused for an identifier, an individual line, or a small count."""

from __future__ import annotations

from psycopg import Connection

from tests.databases import Server

_NOTE = "Ces contrôles ne suffisent pas à établir que le fichier est anonyme."


def _screen(
    connection: Connection,
    payload: str,
    *,
    quasi: tuple[str, ...] = (),
    threshold: int = 10,
    k: int = 10,
) -> tuple[list[str], int, bool]:
    row = connection.execute(
        "select reasons, nrows, classes from airlock.classify(%s, %s, %s, %s)",
        [payload, list(quasi), threshold, k],
    ).fetchone()
    assert row is not None
    return list(row[0]), int(row[1]), bool(row[2])


def test_an_identifier_a_person_key_and_a_small_count_are_refused(server: Server) -> None:
    name = server.make("workspaces")
    with server.connect(name) as connection:
        assert "ID" in _screen(connection, "nom\nx\n")[0]
        assert "ROW" in _screen(connection, "person_id\n1\n")[0]
        assert _screen(connection, "effectif\n3\n")[0] == ["SMALL"]


def test_an_aggregate_above_the_threshold_passes(server: Server) -> None:
    name = server.make("workspaces")
    with server.connect(name) as connection:
        reasons, rows, _classes = _screen(connection, "effectif,annee\n12,2020\n15,2021\n")
        assert reasons == []
        assert rows == 2


def test_a_name_is_refused_and_does_not_enter_the_report(server: Server) -> None:
    name = server.make("workspaces")
    with server.connect(name) as connection:
        reasons, _rows, _classes = _screen(connection, "nom,effectif\nada,12\n")
        assert "ID" in reasons
        assert "ada" not in reasons


def test_a_person_key_is_an_individual_line(server: Server) -> None:
    name = server.make("workspaces")
    with server.connect(name) as connection:
        assert "ROW" in _screen(connection, "person_id,effectif\n1,20\n")[0]


def test_a_small_count_is_refused(server: Server) -> None:
    name = server.make("workspaces")
    with server.connect(name) as connection:
        assert _screen(connection, "effectif\n3\n12\n")[0] == ["SMALL"]


def test_a_semicolon_table_is_read_as_columns(server: Server) -> None:
    name = server.make("workspaces")
    with server.connect(name) as connection:
        reasons, _rows, _classes = _screen(connection, "nom;effectif\nada;12\n")
        assert "ID" in reasons


def test_a_class_is_weighed_by_its_count(server: Server) -> None:
    name = server.make("workspaces")
    with server.connect(name) as connection:
        wide = "annee,sexe,effectif\n1980,f,12\n"
        assert _screen(connection, wide, quasi=("annee", "sexe"), k=10)[0] == []
        narrow = "annee,sexe,effectif\n1980,f,12\n1981,m,1\n"
        assert "CLASS" in _screen(connection, narrow, quasi=("annee", "sexe"), k=2)[0]


def test_a_small_class_is_refused_when_quasi_identifiers_are_named(server: Server) -> None:
    name = server.make("workspaces")
    with server.connect(name) as connection:
        payload = "annee,sexe,effectif\n1980,f,12\n1981,m,1\n"
        assert "CLASS" in _screen(connection, payload, quasi=("annee", "sexe"), k=2)[0]


def test_an_address_or_a_long_number_in_a_cell_is_an_identifier(server: Server) -> None:
    name = server.make("workspaces")
    with server.connect(name) as connection:
        assert "ID" in _screen(connection, "note\nperson@example.org\n")[0]
        assert "ID" in _screen(connection, "valeur\n123456789012345\n")[0]


def test_a_file_over_the_limit_is_refused_whole(server: Server) -> None:
    name = server.make("workspaces")
    with server.connect(name) as connection:
        assert _screen(connection, "a" * 1_000_001)[0] == ["SIZE"]


def test_the_report_says_the_checks_are_not_anonymity(server: Server) -> None:
    name = server.make("workspaces")
    with server.connect(name) as connection:
        connection.execute("select study.open('cardio')")
        connection.execute("select study.admit('cardio', 'ada', '2027-06-01')")
        connection.execute("set session authorization eds_m_ada")
        row = connection.execute(
            "select out_report from airlock.submit('cardio', %s, '{}', 10, 10)",
            ["effectif,annee\n12,2020\n"],
        ).fetchone()
        assert row is not None
        assert _NOTE in row[0]
        assert "2020" not in row[0]
