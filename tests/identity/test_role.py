from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

from eds.network.matrix import Channel, platform_matrix
from eds.pki.policy import GROUPS, PROTOCOLS, TLS12_SUITES, TLS13_SUITES

DEPLOY = Path(__file__).parents[2] / "deploy"
ROLE = DEPLOY / "roles" / "identity"
SHA256 = re.compile(r"[0-9a-f]{64}")
# The groups of the policy, under the names the provider's Java machine takes.
CONFIGURED_AS = {"x25519": "X25519", "x448": "X448", "secp256r1": "prime256v1"}
# Ways into a database that no password opens.
WITHOUT_PASSWORD = {"peer", "cert"}


def read(path: Path) -> Any:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def template(name: str) -> str:
    return (ROLE / "templates" / name).read_text(encoding="utf-8")


def settings_of(text: str) -> dict[str, str]:
    """The settings of a `name = value` file, comments left out."""
    lines = [line for line in text.splitlines() if line.strip() and not line.startswith("#")]
    return {
        name.strip(): value.strip().strip("'")
        for name, _, value in (line.partition("=") for line in lines)
    }


def tasks_of(name: str) -> list[dict[str, Any]]:
    """Every task of a file of the role, those inside a block included."""
    found = []
    pending = list(read(ROLE / "tasks" / name))
    while pending:
        task = pending.pop(0)
        found.append(task)
        pending += task.get("block", [])
    return found


def test_the_provider_is_one_checked_archive() -> None:
    lock = read(DEPLOY / "roles" / "software" / "vars" / "main.yml")["software_lock"]
    locked = lock["keycloak"]
    assert set(locked["files"]) == {"all"}  # one archive serves every architecture
    assert SHA256.fullmatch(locked["files"]["all"]["sha256"])
    assert str(locked["version"]) in locked["files"]["all"]["url"]
    assert locked["archive"] == read(ROLE / "defaults" / "main.yml")["identity_home"]
    # Only what is unpacked says where: every other entry is a package.
    assert [name for name, entry in lock.items() if "archive" in entry] == ["keycloak"]


def test_people_reach_the_provider_by_the_flow_the_matrix_declares() -> None:
    flow = next(flow for flow in platform_matrix().flows if flow.id == "identity")
    defaults = read(ROLE / "defaults" / "main.yml")
    assert flow.channel is Channel.TLS
    assert (flow.destination, flow.port) == ("services", defaults["identity_port"])
    assert defaults["identity_host"] == "{{ groups['services'] | first }}"
    configuration = settings_of(template("keycloak.conf.j2"))
    assert configuration["https-port"] == "{{ identity_port }}"
    # It listens on the host's address and tells of its health on the loopback only.
    assert configuration["http-host"] == "{{ eds_blueprint_address }}"
    assert configuration["http-management-host"].startswith("127.")
    # One server, which opens no port to another.
    assert configuration["cache"] == "local"
    assert "http-enabled" not in configuration


def test_the_provider_speaks_within_the_tls_policy() -> None:
    defaults = read(ROLE / "defaults" / "main.yml")
    configuration = settings_of(template("keycloak.conf.j2"))
    assert set(configuration["https-protocols"].split(",")) == PROTOCOLS
    assert set(defaults["identity_tls_suites"]) <= TLS13_SUITES | set(TLS12_SUITES)
    assert set(defaults["identity_tls_suites"]) >= TLS13_SUITES
    assert {CONFIGURED_AS.get(name, name) for name in defaults["identity_tls_groups"]} <= GROUPS
    assert "-Djdk.tls.namedGroups={{ identity_tls_groups | join(',') }}" in template(
        "keycloak.service.j2"
    )


def test_no_password_opens_the_database() -> None:
    ways = [
        line.split()
        for line in template("pg_hba.conf.j2").splitlines()
        if line.strip() and not line.startswith("#")
    ]
    assert ways
    # The method is the word before a way's options, if it has any.
    assert {
        next(word for word in reversed(way) if "=" not in word) for way in ways
    } <= WITHOUT_PASSWORD
    assert all(way[0] in {"local", "hostssl"} for way in ways)
    database = settings_of(template("postgresql.conf.j2"))
    assert database["listen_addresses"].startswith("127.")
    assert database["ssl"] == "on"
    # The provider checks the database's certificate, and shows the host's own.
    reached = settings_of(template("keycloak.conf.j2"))
    assert "sslmode=verify-ca" in reached["db-url"]
    assert "sslcert=" in reached["db-url"]
    assert not {"db-password", "db-password-file"} & set(reached)
    asked = [
        word
        for task in tasks_of("database.yml")
        for word in task.get("ansible.builtin.command", {}).get("argv", [])
    ]
    created = [word for word in asked if "create role" in word]
    assert created
    assert not any("password" in word.lower() for word in created)


def test_the_provider_runs_under_its_own_account_with_one_privilege() -> None:
    unit = template("keycloak.service.j2")
    assert re.search(r"^User=\{\{ identity_account \}\}$", unit, re.MULTILINE)
    assert re.search(r"^NoNewPrivileges=true$", unit, re.MULTILINE)
    assert re.findall(r"^CapabilityBoundingSet=(.*)$", unit, re.MULTILINE) == [
        "CAP_NET_BIND_SERVICE"
    ]
    assert re.search(r"^ProtectSystem=strict$", unit, re.MULTILINE)
    assert re.findall(r"^ReadWritePaths=(.*)$", unit, re.MULTILINE) == ["{{ identity_state }}"]


def test_the_provider_restarts_with_its_database() -> None:
    unit = template("keycloak.service.j2")
    database = "{{ identity_database_service }}"
    assert re.findall(r"^Requires=(.*)$", unit, re.MULTILINE) == [database]
    assert database in re.findall(r"^After=(.*)$", unit, re.MULTILINE)[0]


def test_deployment_holds_no_secret_of_the_provider() -> None:
    defaults = read(ROLE / "defaults" / "main.yml")
    # Paths to the common-passwords list are not credentials.
    listed = {
        "identity_passwords_file",
        "identity_passwords_source",
        "identity_passwords_dir",
    }
    assert not [
        name
        for name in defaults
        if name not in listed and re.search(r"password|secret|token", name)
    ]
    tasks = tasks_of("realm.yml") + tasks_of("token.yml")
    created = next(task for task in tasks if "Create the deployment client" in task["name"])
    client = created["ansible.builtin.uri"]["body"]
    assert client["clientAuthenticatorType"] == "client-jwt"
    assert "secret" not in client
    # The account that registers the key is removed by the tasks that made it.
    names = [task["name"] for task in tasks]
    assert names.index("Remove them, this one last") > names.index(
        "Let the deployment client administer the provider"
    )


def test_common_passwords_and_renewal_are_installed() -> None:
    defaults = read(ROLE / "defaults" / "main.yml")
    main = "\n".join(str(task) for task in tasks_of("main.yml"))
    assert defaults["identity_passwords_file"] == "eds-blueprint.txt"
    assert "password-blacklists" in defaults["identity_passwords_dir"]
    assert "Install the list of commonly used passwords" in main
    assert "eds-blueprint-identity-renew.timer" in main
    assert defaults["identity_renew_settings"].endswith("/renew.json")
    assert (ROLE / "templates" / "renew.json.j2").is_file()
    assert (ROLE / "templates" / "eds-blueprint-identity-renew.timer.j2").is_file()
    wrapper = (ROLE / "templates" / "eds-blueprint-identity-renew.j2").read_text(encoding="utf-8")
    assert "--apply" in wrapper
    assert "--url" not in wrapper
    assert "--key" not in wrapper
    assert "Give identity managers the roles" in "\n".join(
        str(task) for task in tasks_of("realm.yml")
    )


def test_what_carries_a_token_or_a_key_stays_out_of_the_journal() -> None:
    """A task's arguments are written in the host's journal, hence in the trace store."""
    for file in ("realm.yml", "token.yml", "directory.yml", "vault.yml", "administrators.yml"):
        for task in tasks_of(file):
            carried = str({key: value for key, value in task.items() if key != "name"})
            if re.search(
                r"Authorization|client_secret|client_assertion|SECRET|rand|X-Vault-Token"
                r"|\{\{[^}]*(?:secrets_read|identity_given)",
                carried,
            ):
                if "block" in task:
                    continue
                assert task.get("no_log") is True, task["name"]


def test_the_provider_follows_what_it_needs() -> None:
    plays = [str(play) for play in read(DEPLOY / "site.yml")]

    def last(word: str) -> int:
        return max(number for number, play in enumerate(plays) if word in play)

    # Its certificate comes from the authority; its events go to the trace store.
    assert last("'identity'") > last("'tasks_from': 'host'")
    assert last("'identity'") > last("'traces'")
    # The authority asks it who signed in: once it answers, the authority is made to ask again.
    assert last("'tasks_from': 'provider'") > last("'identity'")
    renewed = "\n".join(str(task) for task in tasks_of("main.yml"))
    assert "eds-blueprint-certificate.service.d/identity.conf" in renewed


def test_the_provider_reads_the_directory_password_from_memory_and_trusts_the_sites_root() -> None:
    """The bind password is in the vault, in memory; the directory's root is the site's (ADR 17)."""
    defaults = read(ROLE / "defaults" / "main.yml")
    configuration = settings_of(template("keycloak.conf.j2"))
    assert configuration["vault"] == "file"
    assert configuration["vault-dir"] == "{{ identity_vault }}"
    assert defaults["identity_vault"].startswith("/run/")
    assert configuration["truststore-paths"] == "{{ identity_directory_trusted }}"
    vault = "\n".join(str(task) for task in tasks_of("vault.yml"))
    assert "tmpfiles.d" in vault
    assert "/dev/stdin" in vault  # never on a command line
    # The platform's own trust is not widened: only the directory's root is added.
    assert "root_ca" not in defaults["identity_directory_trusted"]


def test_the_provider_offers_a_server_only_what_the_policy_allows() -> None:
    unit = template("keycloak.service.j2")
    assert "-Djdk.tls.client.protocols={{ identity_directory.protocols | join(',') }}" in unit
    assert "-Djdk.tls.client.cipherSuites={{ identity_directory.suites | join(',') }}" in unit


def test_the_directory_is_read_after_the_realm_and_before_the_administrators() -> None:
    names = [str(task) for task in tasks_of("main.yml")]

    def at(word: str) -> int:
        return next(number for number, task in enumerate(names) if word in task)

    assert at("realm.yml") < at("directory.yml") < at("administrators.yml")
    assert at("vault.yml") < at("keycloak.service.j2")
    checked = "\n".join(str(task) for task in tasks_of("administrators.yml"))
    assert "federationLink" in checked
    unlock = str(read(DEPLOY / "unlock.yml"))
    assert "'tasks_from': 'vault'" in unlock
