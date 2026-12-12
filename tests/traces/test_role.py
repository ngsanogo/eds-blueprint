from __future__ import annotations

import re
import ssl
from pathlib import Path
from typing import Any

import yaml

from eds.backup.save import LONGEST_DAYS
from eds.network.matrix import Channel, Zone, platform_matrix
from eds.pki.emergency import EMERGENCY_PUBLIC_KEY, create_emergency_key
from eds.pki.policy import GROUPS, suite_conforms
from eds.traces import purge, review
from eds.traces.purge import retention

DEPLOY = Path(__file__).parents[2] / "deploy"
ROLE = DEPLOY / "roles" / "traces"
# The groups of the policy, under the names OpenSSL's configuration takes.
CONFIGURED_AS = {"P-256": "prime256v1", "P-384": "secp384r1", "P-521": "secp521r1"}


def defaults() -> dict[str, Any]:
    read: dict[str, Any] = yaml.safe_load(
        (ROLE / "defaults" / "main.yml").read_text(encoding="utf-8")
    )
    return read


def test_the_collector_is_where_the_matrix_sends_traces() -> None:
    flow = {flow.id: flow for flow in platform_matrix().flows}["traces"]
    assert flow.channel is Channel.TLS
    assert (flow.source, flow.destination) == ("platform", Zone.SERVICES)
    settings = defaults()
    assert settings["traces_port"] == flow.port
    assert "groups['services']" in settings["traces_collector"]
    # The collector lets in the hosts of every zone.
    assert all(f"'{zone.value}'" in settings["traces_senders"] for zone in Zone)


def test_traces_travel_within_the_tls_policy() -> None:
    tls = defaults()["traces_tls"]
    assert tls["MinProtocol"] == "TLSv1.2"
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.set_ciphers(tls["CipherString"])
    before_tls13 = {
        cipher["name"] for cipher in context.get_ciphers() if cipher["protocol"] != "TLSv1.3"
    }
    assert before_tls13
    assert all(suite_conforms("TLSv1.2", suite) for suite in before_tls13)
    assert {CONFIGURED_AS.get(name, name) for name in tls["Groups"].split(":")} <= GROUPS


def test_the_role_installs_the_purge_the_product_proves() -> None:
    settings = defaults()
    source = settings["traces_tool_source"].replace("{{ playbook_dir }}", str(DEPLOY))
    assert Path(source).resolve() == Path(purge.__file__).resolve()
    days, copies = settings["traces_retention_days"], settings["traces_copies_days"]
    assert retention(days, copies) == days


def test_the_purge_counts_the_copies_the_backups_keep() -> None:
    """A trace's copy outlives it by what a backup lives on the storage, and no more."""
    assert defaults()["traces_copies_days"] == LONGEST_DAYS


def test_the_role_installs_the_review_the_product_proves() -> None:
    settings = defaults()
    source = settings["traces_review_tool_source"].replace("{{ playbook_dir }}", str(DEPLOY))
    assert Path(source).resolve() == Path(review.__file__).resolve()
    # Every week or every month, as the review itself allows: at least every two months.
    assert set(settings["traces_review_calendar"]) == set(review.EVERY)
    assert settings["traces_review_every"] in review.EVERY
    assert settings["traces_review_settings"] == str(review.SETTINGS)


def test_the_review_is_set_within_what_it_accepts(tmp_path: Path) -> None:
    """The role's settings, with the site's hosts, are taken by the review as they are."""
    settings = defaults()
    template = (ROLE / "templates" / "trace-review.json.j2").read_text(encoding="utf-8")
    named = set(re.findall(r'^\s*"(\w+)":', template, flags=re.MULTILINE))
    raw = {
        "store": settings["traces_store"],
        "reports": settings["traces_review_store"],
        "collector": "svc",
        "hosts": {"192.0.2.11": "svc"},
        "working_hours": settings["traces_review_working_hours"],
        "failures": settings["traces_review_failures"],
        "volumes": settings["traces_review_volumes"],
        "late_minutes": settings["traces_review_late_minutes"],
        "emergency_authorities": [create_emergency_key(tmp_path, b"made up").read_text()],
    }
    assert named == set(raw)
    taken = review.settings_from(raw)
    assert (taken.failures, taken.zone.key) == (5, "Europe/Paris")
    # The key the offline authority writes is the one the role hands to the review.
    assert settings["traces_review_emergency_key"].endswith(f"/{EMERGENCY_PUBLIC_KEY}")
    assert len(taken.emergency) == 1


def test_the_review_reads_the_traces_writes_its_reports_and_reaches_no_one() -> None:
    unit = (ROLE / "templates" / "eds-blueprint-traces-review.service.j2").read_text(
        encoding="utf-8"
    )
    lines = set(unit.splitlines())
    assert {
        "NoNewPrivileges=true",
        "CapabilityBoundingSet=",
        "ProtectSystem=strict",
        "ReadOnlyPaths={{ traces_store }}",
        "ReadWritePaths={{ traces_review_store }}",
        "PrivateNetwork=true",
        "UMask=0077",
    } <= lines
    assert "--every {{ traces_review_every }}" in unit
    assert [line for line in lines if line.startswith("ReadWritePaths=")] == [
        "ReadWritePaths={{ traces_review_store }}"
    ]


def test_the_reports_are_purged_with_the_traces_they_quote() -> None:
    assert "traces_review_store" in defaults()["traces_stores"]


def test_the_collector_takes_up_the_certificate_a_deployment_gives_its_host() -> None:
    """The one its services read at their start had expired; a renewal would come a day later."""
    enrolment = (DEPLOY / "roles" / "pki" / "tasks" / "host.yml").read_text(encoding="utf-8")
    assert enrolment.index("pki_host_enrolled: ") < enrolment.index("when: pki_host_enrolled\n")
    (collector,) = (
        task["block"]
        for task in yaml.safe_load((ROLE / "tasks" / "main.yml").read_text(encoding="utf-8"))
        if task["name"] == "Restart the collector when its certificate is renewed"
    )
    (taken_up,) = (task for task in collector if "pki_host_enrolled" in str(task.get("when")))
    assert taken_up["changed_when"] is True
    assert taken_up["notify"] == "Restart the trace service"
    sessions = (ROLE / "tasks" / "sessions.yml").read_text(encoding="utf-8")
    assert re.search(r"'reloaded' if [^}]*or pki_host_enrolled \| default\(false\)", sessions)
