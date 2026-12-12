"""What deployment does to let administrators in, read from the roles themselves (ADR 15)."""

from __future__ import annotations

import re
import ssl
from pathlib import Path
from typing import Any

import yaml

from eds.administration.administrators import CLIENT, GROUP, PROFILE, PROVISIONER
from eds.identity.realm import REALM
from eds.network.matrix import Channel, Zone, platform_matrix
from eds.pki.policy import suite_conforms

DEPLOY = Path(__file__).parents[2] / "deploy"
ROLES = DEPLOY / "roles"
FLOWS = {flow.id: flow for flow in platform_matrix().flows}


def read(path: Path) -> Any:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def defaults(role: str) -> dict[str, Any]:
    found: dict[str, Any] = read(ROLES / role / "defaults" / "main.yml")
    return found


def template(role: str, name: str) -> str:
    return (ROLES / role / "templates" / name).read_text(encoding="utf-8")


def settings(text: str) -> list[tuple[str, str]]:
    """The `Keyword value` lines of an sshd or sudoers file, comments and templating left out."""
    found = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith(("#", "{%")):
            continue
        keyword, _, value = line.partition(" ")
        found.append((keyword, value.strip()))
    return found


def tasks(role: str, name: str = "main.yml") -> list[dict[str, Any]]:
    found = []
    pending = list(read(ROLES / role / "tasks" / name))
    while pending:
        task = pending.pop(0)
        found.append(task)
        pending[0:0] = task.get("block", [])
    return found


SSHD = dict(settings(template("administration", "sshd.conf.j2")))
SUDOERS = template("administration", "sudoers.j2")
STORE = template("traces", "sessions.conf.j2")
HELD = template("traces", "sessions-held.conf.j2")


def ini(text: str) -> dict[str, str]:
    return {
        name.strip(): value.strip()
        for name, _, value in (
            line.partition("=")
            for line in text.splitlines()
            if "=" in line and not line.startswith("#")
        )
    }


def test_only_a_certificate_opens_a_server() -> None:
    assert SSHD["AuthenticationMethods"] == "publickey"
    assert SSHD["AuthorizedKeysFile"] == "none"
    assert SSHD["AuthorizedPrincipalsFile"] == "none"  # the certificate must name the account
    assert SSHD["TrustedUserCAKeys"] == "{{ administration_trusted }}"
    for door in (
        "PasswordAuthentication",
        "KbdInteractiveAuthentication",
        "HostbasedAuthentication",
        "GSSAPIAuthentication",
        "PermitEmptyPasswords",
        "PermitRootLogin",
    ):
        assert SSHD[door] == "no", door


def test_only_declared_administrators_get_in() -> None:
    assert SSHD["AllowGroups"] == "{{ administration_access.group }}"
    # Who gets in is the group's affair: `AllowUsers` names places, never people.
    allowed = re.findall(r"^AllowUsers (.*)$", template("administration", "sshd.conf.j2"), re.M)
    assert len(allowed) == 2
    assert all("'^', '*@'" in places for places in allowed)
    # Who came in, with which certificate, reaches the journal.
    assert SSHD["LogLevel"] == "VERBOSE"


def test_nothing_travels_with_a_session_but_its_terminal() -> None:
    for travelling in (
        "AllowAgentForwarding",
        "X11Forwarding",
        "PermitTunnel",
        "AllowStreamLocalForwarding",
        "GatewayPorts",
        "PermitUserEnvironment",
        "PermitUserRC",
    ):
        assert SSHD[travelling] == "no", travelling


def test_the_bastion_lets_in_from_workstations_and_the_servers_from_the_bastion_alone() -> None:
    """A second wall behind the filtering: sshd itself refuses whoever comes from elsewhere,
    whatever certificate they show."""
    text = template("administration", "sshd.conf.j2")
    bastion, _, others = text.partition("{% else %}")
    wanted = (
        "AllowUsers {{ administration_access.%s | map('regex_replace', '^', '*@') | join(' ') }}"
    )
    assert wanted % "workstations" in bastion
    assert wanted % "bastions" in others
    assert "workstations" not in others


def test_the_bastion_lets_a_hop_to_the_ssh_port_of_platform_hosts_alone() -> None:
    text = template("administration", "sshd.conf.j2")
    bastion, _, others = text.partition("{% else %}")
    assert "{% if administration_bastion %}" in bastion
    assert "AllowTcpForwarding local" in bastion
    assert re.search(r"PermitOpen .*administration_platform.*':22'", bastion, re.DOTALL)
    assert "DisableForwarding yes" in others
    assert "administration_platform" not in others
    hop = FLOWS["administration"]
    assert (hop.source, hop.destination, hop.port) == (Zone.ADMIN, "platform", 22)
    assert defaults("administration")["administration_bastion"] == (
        "{{ inventory_hostname in groups['admin'] }}"
    )


def test_administrators_act_as_root_and_what_their_terminal_shows_is_recorded() -> None:
    rules = [
        line
        for line in SUDOERS.splitlines()
        if line and not line.startswith(("#", "Defaults", "{%"))
    ]
    assert rules == ["%{{ administration_access.group }} ALL=(ALL:ALL) NOPASSWD: ALL"]
    flags = {
        flag.strip()
        for keyword, value in settings(SUDOERS)
        if keyword == "Defaults"
        for flag in value.split(",")
    }
    assert {"log_ttyout", "log_exit_status", "use_pty"} <= flags
    # Following a command's own commands makes sudo refuse those a program
    # starts once it has closed the descriptors it inherited, as Python does.
    assert not flags & {"log_subcmds", "intercept"}
    assert "intercept_type" not in SUDOERS
    # What they type is never recorded: a password typed in a session would be.
    assert {"!log_ttyin", "!log_stdin", "!log_stdout", "!log_stderr"} <= flags
    assert not flags & {
        "log_ttyin",
        "log_stdin",
        "log_stdout",
        "log_stderr",
        "log_input",
        "log_output",
    }
    # No session runs unrecorded: sudo refuses when it cannot record.
    assert "ignore_iolog_errors" not in SUDOERS


def test_sudo_sends_to_the_collector_first_and_holds_on_the_host_when_it_cannot() -> None:
    servers = re.search(r'Defaults log_servers = "([^"]+)"', SUDOERS)
    assert servers is not None
    # sudo tries the last server first.
    assert servers[1] == "{{ administration_held }} {{ administration_sessions }}(tls)"
    settings_ = defaults("administration")
    traces = defaults("traces")
    sessions = FLOWS["sessions"]
    assert (sessions.source, sessions.destination, sessions.channel) == (
        "platform",
        Zone.SERVICES,
        Channel.TLS,
    )
    assert settings_["administration_sessions"].endswith(f":{sessions.port}")
    assert traces["traces_sessions_port"] == sessions.port
    assert settings_["administration_held"] == f"127.0.0.1:{traces['traces_held_port']}"
    assert "Defaults log_server_verify" in SUDOERS
    assert "log_server_peer_cert = {{ administration_certificate }}/host.crt" in SUDOERS


def test_the_store_lets_in_hosts_of_the_authority_only() -> None:
    store = ini(STORE)
    assert store["listen_address"] == "{{ eds_blueprint_address }}:{{ traces_sessions_port }}(tls)"
    assert store["tls_checkpeer"] == store["tls_verify"] == "true"
    assert store["tls_cacert"] == "{{ traces_sessions_authorities }}"
    assert store["iolog_mode"] == "0600"
    assert store["iolog_dir"] == "{{ traces_sessions_store }}/%{hostname}/%Y-%m-%d"
    assert store["iolog_file"].startswith("%{user}-")


def test_the_store_speaks_within_the_tls_policy() -> None:
    traces = defaults("traces")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.set_ciphers(":".join(traces["traces_sessions_tls12"]))
    before_tls13 = {
        cipher["name"] for cipher in context.get_ciphers() if cipher["protocol"] != "TLSv1.3"
    }
    assert before_tls13
    assert all(suite_conforms("TLSv1.2", suite) for suite in before_tls13)


def test_the_store_refuses_a_certificate_while_the_session_opens() -> None:
    """sudo turns to the sessions its host holds then, and not once it believes the session open."""
    limits = ini(template("traces", "sessions-tls.cnf.j2"))
    assert limits["MinProtocol"] == limits["MaxProtocol"] == "TLSv1.2"
    unit = template("traces", "eds-blueprint-sessions.service.j2")
    assert "Environment=OPENSSL_CONF={{ traces_sessions_unit.tls }}\n" in unit
    (given,) = (
        task["vars"]["traces_sessions_unit"]
        for task in tasks("traces", "sessions.yml")
        if task["name"] == "Install the store's service"
    )
    assert given["tls"] == "{{ traces_sessions_tls }}"


def test_a_host_holds_sessions_on_its_loopback_alone_and_says_so() -> None:
    held = ini(HELD)
    assert held["listen_address"] == "127.0.0.1:{{ traces_held_port }}"
    assert "tls" not in held["listen_address"]
    assert held["iolog_dir"] == "{{ traces_held_store }}/%{hostname}/%Y-%m-%d"
    assert held["log_type"] == "syslog"


def test_every_store_is_purged_with_the_traces_retention() -> None:
    traces = defaults("traces")
    for store in ("traces_store", "traces_sessions_store", "traces_held_store"):
        assert store in traces["traces_stores"]
    purge = template("traces", "eds-blueprint-traces-purge.service.j2")
    assert "{% for store in traces_stores %} --store {{ store }}{% endfor %}" in purge
    assert "--days {{ traces_retention_days }}" in purge


def test_the_store_reads_its_certificate_again_without_ending_sessions() -> None:
    unit = template("traces", "eds-blueprint-sessions.service.j2")
    assert "ExecReload=/bin/kill -HUP $MAINPID" in unit
    assert "CapabilityBoundingSet=\n" in unit
    renewed = "\n".join(str(task) for task in tasks("traces", "sessions.yml"))
    assert "try-reload-or-restart eds-blueprint-sessions.service" in renewed


def test_files_sudo_and_sshd_read_are_checked_before_they_are_installed() -> None:
    by_destination = {
        str(task.get("ansible.builtin.template", {}).get("dest")): task
        for task in tasks("administration") + tasks("administration", "door.yml")
        if "ansible.builtin.template" in task
    }
    sudoers = by_destination["{{ administration_sudoers }}"]["ansible.builtin.template"]
    assert sudoers["mode"] == "0440"
    assert sudoers["validate"] == "/usr/sbin/visudo -cf %s"
    door = [
        task["ansible.builtin.template"]
        for task in tasks("administration", "door.yml")
        if "ansible.builtin.template" in task
    ]
    assert len(door) == 2
    assert all(closing["validate"] == "/usr/sbin/sshd -t -f %s" for closing in door)


def test_the_door_closes_last_behind_the_bastion_first() -> None:
    main = [task["name"] for task in tasks("administration")]
    assert main[-1].startswith("Close the door")
    door = tasks("administration", "door.yml")
    closing = [task for task in door if "ansible.builtin.template" in task]
    assert closing[0]["when"] == "not administration_bastion"
    assert closing[1]["when"] == "administration_bastion"
    flush = next(number for number, task in enumerate(door) if "ansible.builtin.meta" in task)
    assert door.index(closing[0]) < flush < door.index(closing[1])
    plays = read(DEPLOY / "site.yml")
    assert "administration" in plays[-1].get("roles", [])


def test_every_server_trusts_the_authority_and_the_emergency_one() -> None:
    settings_ = defaults("administration")
    pki = defaults("pki")
    assert settings_["administration_authority_key"] == pki["pki_ssh_user_public_key"].replace(
        "{{ pki_etc }}", "/etc/step-ca"
    )
    assert settings_["administration_emergency_key"] == (
        "{{ pki_root_dir }}/" + pki["pki_emergency_public_key"]
    )


def test_the_authority_signs_ssh_certificates_for_the_administrator_profile_only() -> None:
    text = template("pki", "ca.json.j2")
    oidc = text[text.index('"type": "OIDC"') :]
    assert '"groups": {{ [pki_access.profile] | to_json }}' in oidc
    assert '"enableSSHCA": true' in oidc
    assert '"disableRenewal": true' in oidc
    # Nobody may ask for any name: an OIDC provisioner's admins can.
    assert '"admins"' not in text
    # Its tokens open no X.509 certificate, which every service of the platform trusts.
    assert '{{ fail "administrators are given SSH certificates only" }}' in oidc
    jwk = text[: text.index('"type": "OIDC"')]
    assert '"enableSSHCA": false' in jwk
    assert "/realms/{{ pki_identity_realm }}" in oidc
    assert defaults("pki")["pki_identity_realm"] == REALM
    assert (PROVISIONER, CLIENT, PROFILE, GROUP) == (
        "administrators",
        "eds-blueprint-ssh",
        "administrator",
        "eds-blueprint-administrators",
    )


def test_the_authority_starts_after_the_provider_answers() -> None:
    unit = template("pki", "step-ca.service.j2")
    assert re.search(r"^After=.*keycloak\.service", unit, re.MULTILINE)
    provider = template("identity", "keycloak.service.j2")
    assert "ExecStartPost=/usr/local/sbin/eds-blueprint-identity-ready" in provider
    ready = template("identity", "eds-blueprint-identity-ready.j2")
    assert "SECONDS = {{ identity_ready_seconds }}" in ready
    provider_tasks = read(ROLES / "pki" / "tasks" / "provider.yml")
    assert "failed to initialize OIDC provisioner" in str(provider_tasks)


def test_the_ssh_flows_people_start_are_declared() -> None:
    for flow, port in (("administrator-sign-in", 443), ("administrator-certificates", 8443)):
        declared = FLOWS[flow]
        assert (declared.source, declared.destination) == ("admin-workstations", Zone.SERVICES)
        assert (declared.port, declared.channel) == (port, Channel.TLS)


def test_once_an_administrator_deploys_nobody_else_may_act_as_root() -> None:
    """Rules others wrote, and Debian's group of those who may act as root, are emptied.

    Not before: until then, the account deploying is the one the hosts were
    installed with.
    """
    block = next(
        task
        for task in read(ROLES / "administration" / "tasks" / "main.yml")
        if task["name"] == "Take rights away from anyone else"
    )
    assert block["when"] == (
        "ansible_user | default('') in administration_access.administrators | map(attribute='name')"
    )
    found, removed, members, emptied = block["block"]
    assert found["ansible.builtin.find"]["paths"] == "/etc/sudoers.d"
    assert set(found["ansible.builtin.find"]["excludes"]) == {
        "{{ administration_sudoers | basename }}",
        "README",
    }
    assert removed["ansible.builtin.file"]["state"] == "absent"
    assert members["ansible.builtin.getent"]["key"] == "{{ administration_debian_group }}"
    assert emptied["ansible.builtin.command"]["argv"][:2] == ["gpasswd", "--delete"]
    assert defaults("administration")["administration_debian_group"] == "sudo"
    names = [task["name"] for task in tasks("administration")]
    assert names.index("Let administrators act as root, every session recorded") < names.index(
        "Take rights away from anyone else"
    )
